"""Exact-once M1 feed written by the process that already owns MT5."""
from __future__ import annotations

import hashlib
import json
import math
import numbers
import os
import time
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable, Mapping, Sequence


SCHEMA = "chan_mt5_minute_feed_v1"
MAX_ROWS = 12_000
POLL_SECONDS = 0.25
POLL_BATCH_SIZE = 6
HISTORY_REFRESH_SECONDS = 15.0


def safe_symbol_token(symbol: str) -> str:
    raw = str(symbol or "").strip()
    if not raw:
        raise ValueError("minute_feed_symbol_empty")
    readable = "".join(ch if ch.isalnum() or ch in "_.-" else "_" for ch in raw)[:80]
    return f"{readable or 'symbol'}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:10]}"


def packet_path(root: str | Path, symbol: str) -> Path:
    return Path(root) / f"{safe_symbol_token(symbol)}.json"


def _json_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="wb", prefix=".minute-feed-", suffix=".tmp",
                                dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(_json_bytes(payload))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _row(raw: object) -> dict[str, Any] | None:
    def value(key: str, default: object = None) -> object:
        if isinstance(raw, Mapping):
            return raw.get(key, default)
        try:
            return raw[key]  # type: ignore[index]
        except (IndexError, KeyError, TypeError, ValueError):
            return default

    stamp = value("time")
    # MetaTrader5 returns numpy scalar fields.  numbers.Real covers np.int64
    # while keeping the same UTC conversion as the formal broker fetch path.
    if isinstance(stamp, numbers.Real):
        clock = datetime.utcfromtimestamp(int(stamp))
    else:
        text = str(stamp or "").replace("T", " ").replace("Z", "")
        try:
            clock = datetime.fromisoformat(text[:19])
        except ValueError:
            return None
    try:
        values = [float(value(k)) for k in ("open", "high", "low", "close")]
        volume = float(value("tick_volume", value("volume", 0)) or 0.0)
    except (TypeError, ValueError):
        return None
    if any(not math.isfinite(item) for item in (*values, volume)):
        return None
    return {
        "time": clock.strftime("%Y-%m-%d %H:%M:%S"),
        "open": values[0], "high": values[1], "low": values[2],
        "close": values[3], "volume": volume,
    }


class MinuteFeedPublisher:
    """Poll the existing MT5 session without opening a second connection."""

    def __init__(self, root: str | Path, symbols: Sequence[str], *,
                 generation: int, session_id: str, max_rows: int = MAX_ROWS,
                 poll_seconds: float = POLL_SECONDS) -> None:
        self.root = Path(root)
        self.symbols = tuple(dict.fromkeys(str(s) for s in symbols if str(s)))
        self.generation = int(generation)
        self.session_id = str(session_id)
        self.max_rows = max(9000, min(MAX_ROWS, int(max_rows)))
        self.poll_seconds = max(0.2, float(poll_seconds))
        self.next_poll = 0.0
        self.rows: dict[str, dict[str, dict[str, Any]]] = {}
        self.proofs: dict[str, str] = {}
        self.server_ticks: dict[str, int] = {}
        self.revisions: dict[str, str] = {}
        self.history_refresh: dict[str, float] = {}
        self.poll_cursor = 0

    def observe(self, symbol: str, rows: Sequence[Mapping[str, Any]]) -> None:
        if symbol not in self.symbols:
            return
        target = self.rows.setdefault(symbol, {})
        for raw in rows:
            row = _row(raw)
            if row is None:
                raise ValueError("minute_feed_observed_row_invalid")
            target[row["time"]] = row
        self._trim(symbol)

    def due(self, now: float | None = None) -> bool:
        return float(now if now is not None else time.monotonic()) >= self.next_poll

    def poll(self, mt5: Any, *, now: float | None = None,
             yield_to_request: Callable[[], bool] | None = None) -> dict[str, str]:
        moment = float(now if now is not None else time.monotonic())
        if moment < self.next_poll:
            return {}
        self.next_poll = moment + self.poll_seconds
        status: dict[str, str] = {}
        timeframe = getattr(mt5, "TIMEFRAME_M1")
        if not self.symbols:
            return status
        count_symbols = min(POLL_BATCH_SIZE, len(self.symbols))
        for _ in range(count_symbols):
            if yield_to_request is not None and yield_to_request():
                break
            symbol = self.symbols[self.poll_cursor]
            self.poll_cursor = (self.poll_cursor + 1) % len(self.symbols)
            try:
                self._restore(symbol)
                # Check just the quote between bars. Keep periodic re-reads
                # for history revisions without serializing 12k rows per tick.
                if moment < self.history_refresh.get(symbol, 0):
                    tick = mt5.symbol_info_tick(symbol)
                    tick_seconds = int(getattr(tick, "time", 0) or 0)
                    if tick_seconds and tick_seconds // 60 == self.server_ticks[symbol] // 60:
                        status[symbol] = "unchanged"
                        continue
                if not mt5.symbol_select(symbol, True):
                    status[symbol] = "symbol_select_failed"
                    continue
                count = self.max_rows + 1 if len(self.rows.get(symbol, {})) < 800 else 257
                raw_rows = mt5.copy_rates_from_pos(symbol, timeframe, 0, count)
                if raw_rows is None or len(raw_rows) < 2:
                    status[symbol] = "no_closed_rows"
                    continue
                converted = [_row(raw) for raw in raw_rows]
                if len(converted) < 2 or any(row is None for row in converted):
                    status[symbol] = "invalid_rows"
                    continue
                converted = [dict(row) for row in converted if row is not None]
                converted.sort(key=lambda item: item["time"])
                tick = mt5.symbol_info_tick(symbol)
                tick_msc = getattr(tick, "time_msc", None) if tick is not None else None
                tick_seconds = (
                    int(tick_msc) // 1000 if isinstance(tick_msc, numbers.Real)
                    else int(getattr(tick, "time", 0) or 0) if tick is not None else 0
                )
                proof = converted[-1]["time"]
                if tick_seconds <= 0 or not 0 <= (
                    datetime.utcfromtimestamp(tick_seconds) - datetime.fromisoformat(proof)
                ).total_seconds() < 60:
                    status[symbol] = "awaiting_matching_quote"
                    continue
                closed = converted[:-1]
                self.observe(symbol, closed)
                self.proofs[symbol] = proof
                self.server_ticks[symbol] = tick_seconds
                changed = self._publish(symbol)
                self.history_refresh[symbol] = moment + HISTORY_REFRESH_SECONDS
                status[symbol] = "published" if changed else "unchanged"
            except Exception as exc:
                status[symbol] = f"{type(exc).__name__}:{exc}"
        return status

    def _restore(self, symbol: str) -> None:
        if symbol in self.rows:
            return
        path = packet_path(self.root, symbol)
        if not path.is_file():
            return
        try:
            packet = json.loads(path.read_text(encoding="utf-8-sig"))
            if packet.get("session_id") != self.session_id:
                return
            rows = validate_packet(packet, symbol=symbol, minimum_rows=2)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return
        self.observe(symbol, rows)
        self.proofs[symbol] = str(packet["proof_open"])
        self.server_ticks[symbol] = int(packet["server_tick_utc"])
        self.revisions[symbol] = str(packet["rows_revision"])

    def _trim(self, symbol: str) -> None:
        target = self.rows.get(symbol) or {}
        excess = len(target) - self.max_rows
        if excess > 0:
            for key in sorted(target)[:excess]:
                target.pop(key, None)

    def _publish(self, symbol: str) -> bool:
        rows = [self.rows[symbol][key] for key in sorted(self.rows.get(symbol, {}))]
        proof = self.proofs.get(symbol)
        if len(rows) < 2 or not proof or rows[-1]["time"] >= proof:
            return False
        payload_rows = _json_bytes(rows)
        revision = "sha256:" + hashlib.sha256(payload_rows).hexdigest()
        if self.revisions.get(symbol) == revision:
            return False
        packet = {
            "schema": SCHEMA, "symbol": symbol, "base_level": "1M",
            "session_id": self.session_id, "generation": self.generation,
            "proof_open": proof, "closed_count": len(rows),
            "first_close": rows[0]["time"], "last_close": rows[-1]["time"],
            "rows_revision": revision, "published_utc": int(time.time()),
            "server_tick_utc": int(self.server_ticks.get(symbol) or 0),
            "rows": rows,
        }
        packet["packet_revision"] = "sha256:" + hashlib.sha256(_json_bytes(packet)).hexdigest()
        _atomic_json(packet_path(self.root, symbol), packet)
        self.revisions[symbol] = revision
        return True


def validate_packet(packet: Mapping[str, Any], *, symbol: str | None = None,
                    minimum_rows: int = 800) -> list[dict[str, Any]]:
    if packet.get("schema") != SCHEMA or packet.get("base_level") != "1M":
        raise ValueError("minute_feed_schema_invalid")
    if symbol is not None and packet.get("symbol") != symbol:
        raise ValueError("minute_feed_symbol_mismatch")
    rows = packet.get("rows")
    if not isinstance(rows, list) or len(rows) < int(minimum_rows):
        raise ValueError("minute_feed_rows_insufficient")
    normalized = [_row(row) for row in rows]
    if any(row is None for row in normalized):
        raise ValueError("minute_feed_rows_invalid")
    result = [dict(row) for row in normalized if row is not None]
    clocks = [row["time"] for row in result]
    if clocks != sorted(set(clocks)) or clocks[0] != packet.get("first_close") or clocks[-1] != packet.get("last_close"):
        raise ValueError("minute_feed_rows_not_sorted_or_bound")
    proof = str(packet.get("proof_open") or "")
    if not proof or clocks[-1] >= proof:
        raise ValueError("minute_feed_proof_not_after_closed_prefix")
    if type(packet.get("server_tick_utc")) is not int or packet["server_tick_utc"] <= 0:
        raise ValueError("minute_feed_server_tick_invalid")
    revision = "sha256:" + hashlib.sha256(_json_bytes(result)).hexdigest()
    if revision != packet.get("rows_revision"):
        raise ValueError("minute_feed_rows_revision_mismatch")
    public = {key: value for key, value in packet.items() if key != "packet_revision"}
    expected_packet = "sha256:" + hashlib.sha256(_json_bytes(public)).hexdigest()
    if expected_packet != packet.get("packet_revision"):
        raise ValueError("minute_feed_packet_revision_mismatch")
    return result


__all__ = ["MAX_ROWS", "POLL_BATCH_SIZE", "MinuteFeedPublisher", "SCHEMA", "packet_path", "validate_packet"]
