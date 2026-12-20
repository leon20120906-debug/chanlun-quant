"""Read the explicitly selected MT5 M1 shadow feed; never contact a terminal."""
from __future__ import annotations

import json
import os
import re
import stat
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from shadow_replay_output import isolated_path


FEED_SCHEMA = "chan_close_feed_v1"
CHART_SCHEMA = "chan_close_chart_v1"
SEEN_SCHEMA = "chan_close_seen_v1"
BASE_LEVEL = "1M"
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")


def safe_file_token(symbol):
    if (not isinstance(symbol, str)
        or any(c in '<>"|?*' or unicodedata.category(c) in {"Cc", "Cs"} for c in symbol)):
        raise ValueError("mt5_close_symbol_contains_forbidden_characters")
    # ChanTrim strips ASCII <= 32. The control characters are rejected above.
    token = symbol.strip(" ").translate(str.maketrans(" '/\\:.", "______"))
    if not token or len((token + "_M1_chart.json").encode("utf-16-le")) // 2 > 255:
        raise ValueError("mt5_close_symbol_has_no_valid_file_token")
    return token


def market_time(value):
    """Parse the protocol's broker wall time, without inferring an UTC offset."""
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ValueError("mt5_close_market_time_invalid")
    return datetime.fromisoformat(value)


def is_utc_seconds(value):
    return type(value) is int and 0 <= value <= 253402300799  # Last second of year 9999.


def _check_entry(info, *, directory):
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("mt5_close_path_has_symlink_or_junction")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("mt5_close_directory_expected")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("mt5_close_path_must_be_a_single_regular_file")


def check_path(path, *, directory=False):
    """Check each lexical component, not just a resolved leaf."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("mt5_close_path_must_be_absolute_without_parent_hops")
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            return None
        _check_entry(info, directory=directory or entry != path)
    return info


def prepare_output(output, published_root, files_root):
    output = Path(output).absolute()
    check_path(output, directory=True)
    terminal = files_root.parent.parent if files_root.parent.name.casefold() == "mql5" else files_root
    output = isolated_path(output, published_root, files_root, terminal)
    if files_root.is_relative_to(output):
        raise ValueError("mt5_close_output_contains_the_feed")
    # The existing watcher writes nested state/outbox files. Don't reuse an
    # output tree with a link in it, including a leftover temporary file.
    if output.exists():
        todo = [output]
        while todo:
            for entry in todo.pop().iterdir():
                info = entry.lstat()
                directory = stat.S_ISDIR(info.st_mode)
                _check_entry(info, directory=directory)
                if directory:
                    todo.append(entry)
    return output


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("mt5_close_duplicate_json_key")
        result[key] = value
    return result


def read_json(path, *, opener=None):
    expected = check_path(path)
    if expected is None:
        raise FileNotFoundError(path)
    with open(path, encoding="utf-8-sig", opener=opener) as handle:
        opened = os.fstat(handle.fileno())
        _check_entry(opened, directory=False)
        if not os.path.samestat(expected, opened):
            raise FileNotFoundError("mt5_close_file_changed_during_open")
        value = json.load(handle, object_pairs_hook=_unique_keys)
        after = os.fstat(handle.fileno())
        if (opened.st_size, opened.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise FileNotFoundError("mt5_close_file_changed_during_read")
    return value


def atomic_write_json(path, payload, *, before_replace=None):
    check_path(path)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                prefix=".chan-close-", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            check_path(path)
            if before_replace is not None and not before_replace():
                return False
            try:
                os.replace(temporary, path)
                return True
            except PermissionError as exc:
                # The display reader may briefly have the previous chart open.
                if attempt == 4 or getattr(exc, "winerror", None) not in (5, 32, 33):
                    raise
                time.sleep(0.01 * 2**attempt)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Mt5CloseFeed:
    def __init__(self, files_root, symbol, *, normalize, opener=None):
        token = safe_file_token(symbol)
        self.symbol = symbol
        self.files_root = Path(files_root).absolute()
        check_path(self.files_root, directory=True)
        channel = self.files_root / "ChanCloseShadow"
        self.feed_path = channel / f"{token}_M1_feed.json"
        self.chart_path = channel / f"{token}_M1_chart.json"
        self.seen_path = channel / f"{token}_M1_seen.json"
        self.normalize = normalize
        self.opener = opener

    @property
    def binding(self):
        return {"schema": FEED_SCHEMA, "symbol": self.symbol, "base_level": BASE_LEVEL,
                "feed_path": str(self.feed_path), "chart_path": str(self.chart_path)}

    def read(self):
        packet = self._protocol_object(read_json(self.feed_path, opener=self.opener), FEED_SCHEMA)
        rows = packet.get("rows")
        start, proof, tick = (packet.get(field) for field in ("start", "proof_open", "server_tick"))
        exported = packet.get("exported_utc")
        if (not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows)
            or rows[0].get("time") != start or rows[-1].get("time") != proof
            or not is_utc_seconds(exported)):
            raise ValueError("mt5_close_feed_start_proof_or_export_invalid")
        market_time(tick)
        for row in rows:
            if market_time(row.get("time")).second:
                raise ValueError("mt5_close_feed_bar_not_aligned_to_m1")
        for row in rows[:-1]:
            if any(type(row.get(field)) not in (int, float)
                   for field in ("open", "high", "low", "close", "volume")):
                raise ValueError("mt5_close_feed_missing_numeric_ohlcv")
        # Deliberately discard all non-clock fields of the final, open bar.
        closed_and_proof = self.normalize([*rows[:-1], {"time": proof}], growing=True)
        return closed_and_proof, {
            "start": start, "proof_open": proof, "server_tick": tick, "exported_utc": exported,
        }

    def _protocol_object(self, value, schema):
        if not isinstance(value, dict) or value.get("schema") != schema:
            raise ValueError("mt5_close_protocol_schema_mismatch")
        if value.get("symbol") != self.symbol:
            raise ValueError("mt5_close_protocol_symbol_mismatch")
        if schema != SEEN_SCHEMA and value.get("base_level") != BASE_LEVEL:
            raise ValueError("mt5_close_protocol_level_mismatch")
        return value

    def read_chart(self):
        try:
            value = read_json(self.chart_path, opener=self.opener)
        except FileNotFoundError:
            return None
        chart = self._protocol_object(value, CHART_SCHEMA)
        market_time(chart.get("market_cutoff"))
        if (chart.get("formal_bsp") is not False or chart.get("execution_allowed") is not False
            or chart.get("status") != "ok" or not is_utc_seconds(chart.get("published_utc"))
            or not isinstance(chart.get("revision"), str) or not chart["revision"]
            or not isinstance(chart.get("markers"), list)):
            raise ValueError("mt5_close_chart_contract_invalid")
        return chart

    def read_seen(self):
        try:
            value = read_json(self.seen_path, opener=self.opener)
        except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
            return None
        seen = self._protocol_object(value, SEEN_SCHEMA)
        market_time(seen.get("market_cutoff"))
        count = seen.get("marker_count")
        if (not is_utc_seconds(seen.get("seen_utc")) or type(count) is not int or count < 0
            or not isinstance(seen.get("revision"), str) or not seen["revision"]
            or not isinstance(seen.get("chart_id"), str) or not seen["chart_id"]
            or not isinstance(seen.get("last_marker_id"), str)
            or bool(count) != bool(seen["last_marker_id"])):
            raise ValueError("mt5_close_seen_receipt_invalid")
        return seen

    @contextmanager
    def chart_writer(self):
        """One Python writer per actual chart filename, across output directories."""
        lock = self.chart_path.with_suffix(".lock")
        check_path(lock)
        with lock.open("a+b") as handle:
            _check_entry(os.fstat(handle.fileno()), directory=False)
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("mt5_close_chart_already_has_a_writer") from exc
            yield


def verified_feed_prefix(rows, packet, previous, digest):
    """Pin the entire verified feed, including bars before the fixed warmup."""
    count = len(rows) - 1
    if previous is not None:
        old_count = previous["closed_count"]
        if packet["start"] != previous["start"] or count < old_count:
            raise ValueError("mt5_close_feed_start_changed_or_rolled_back")
        if (packet["proof_open"] < previous["proof_open"]
            or rows[old_count]["time"] != previous["proof_open"]
            or digest(rows[:old_count]) != previous["closed_revision"]):
            raise ValueError("mt5_close_feed_verified_history_changed_or_rolled_back")
    if previous is not None and previous["closed_count"] == count:
        return previous
    return {"start": packet["start"], "proof_open": packet["proof_open"],
            "closed_count": count, "closed_revision": digest(rows[:-1])}
