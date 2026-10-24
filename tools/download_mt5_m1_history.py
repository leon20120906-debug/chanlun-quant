from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


REPO_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_LOCK_PATH = REPO_ROOT / "rust_core" / "src" / "mt5_sync_support" / "runtime_lock.py"


def load_runtime_lock_class() -> type:
    module_name = "_chan_mt5_runtime_lock"
    spec = importlib.util.spec_from_file_location(module_name, RUNTIME_LOCK_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load MT5 runtime lock helper: {RUNTIME_LOCK_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module.Mt5RuntimeLock


Mt5RuntimeLock = load_runtime_lock_class()


DEFAULT_CONFIG = REPO_ROOT / "rust_core" / "config" / "mt5_sync.18.json"
DEFAULT_OUTPUT = REPO_ROOT / "artifacts" / "mt5_history_20210101"
DEFAULT_TERMINAL = Path(r"C:\Program Files\MT5 by FOREX.com Global CN\terminal64.exe")
CSV_COLUMNS = (
    "time_utc",
    "open",
    "high",
    "low",
    "close",
    "tick_volume",
    "spread",
    "real_volume",
)
RATE_FIELDS = ("time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume")
TRANSIENT_ERROR_CODES = {-10001, -10002, -10003, -10004, -10005}


def parse_utc(value: str) -> datetime:
    text = value.strip()
    if not text:
        raise argparse.ArgumentTypeError("UTC date/datetime must not be empty")
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid UTC date/datetime: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def utc_text(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def epoch_text(value: int | None) -> str | None:
    if value is None:
        return None
    return utc_text(datetime.fromtimestamp(value, timezone.utc))


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def file_fingerprint(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(block)
            digest.update(block)
    return size, digest.hexdigest()


def safe_file_stem(symbol: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", symbol).rstrip(" .")
    if not stem:
        raise ValueError(f"symbol has no safe filename characters: {symbol!r}")
    return stem


def chunks(start: datetime, end: datetime, days: int = 14) -> Iterable[tuple[int, datetime, datetime]]:
    cursor = start
    index = 0
    width = timedelta(days=days)
    while cursor < end:
        chunk_end = min(cursor + width, end)
        yield index, cursor, chunk_end
        cursor = chunk_end
        index += 1


def validate_rate(row: Any) -> tuple[int, tuple[str, ...]]:
    timestamp = int(row["time"])
    if timestamp < 0 or timestamp % 60 != 0:
        raise ValueError(f"non-M1 UTC timestamp: {timestamp}")

    prices = tuple(float(row[name]) for name in ("open", "high", "low", "close"))
    if any(not math.isfinite(value) or value < 0 for value in prices):
        raise ValueError(f"negative or non-finite OHLC at {epoch_text(timestamp)}: {prices!r}")
    open_price, high, low, close = prices
    if low > high or high < max(open_price, close) or low > min(open_price, close):
        raise ValueError(f"invalid OHLC at {epoch_text(timestamp)}: {prices!r}")

    volumes: list[int] = []
    for name in ("tick_volume", "spread", "real_volume"):
        numeric = float(row[name])
        if not math.isfinite(numeric) or numeric < 0 or not numeric.is_integer():
            raise ValueError(f"invalid {name} at {epoch_text(timestamp)}: {row[name]!r}")
        volumes.append(int(numeric))

    values = (
        epoch_text(timestamp) or "",
        repr(open_price),
        repr(high),
        repr(low),
        repr(close),
        str(volumes[0]),
        str(volumes[1]),
        str(volumes[2]),
    )
    return timestamp, values


def api_error(mt5: Any, *, chunk_start: datetime, chunk_end: datetime, attempt: int, exc: Exception | None) -> dict[str, Any]:
    try:
        code, message = mt5.last_error()
    except Exception as last_error_exc:
        code, message = None, f"last_error unavailable: {last_error_exc!r}"
    return {
        "kind": "copy_rates_range_none" if exc is None else "copy_rates_range_exception",
        "chunk_start": utc_text(chunk_start),
        "chunk_end_exclusive": utc_text(chunk_end),
        "attempt": attempt,
        "code": code,
        "message": str(message),
        "exception": repr(exc) if exc is not None else None,
        "transient": code in TRANSIENT_ERROR_CODES,
        "recovered": False,
    }


def fetch_chunk(mt5: Any, symbol: str, chunk_start: datetime, chunk_end: datetime, events: list[dict[str, Any]]) -> Any | None:
    for attempt in (1, 2):
        caught: Exception | None = None
        try:
            rates = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M1, chunk_start, chunk_end)
        except Exception as exc:  # MetaTrader5 can surface IPC failures as Python exceptions.
            rates = None
            caught = exc
        if rates is not None:
            if attempt == 2 and events:
                events[-1]["recovered"] = True
            return rates
        event = api_error(mt5, chunk_start=chunk_start, chunk_end=chunk_end, attempt=attempt, exc=caught)
        events.append(event)
        if attempt == 1 and event["transient"]:
            time.sleep(1.0)
            continue
        return None
    return None


def result_base(
    symbol: str,
    csv_path: Path,
    partial_path: Path,
    start: datetime,
    end: datetime,
    terminal_max_bars: int | None,
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "timeframe": "M1",
        "requested_start": utc_text(start),
        "requested_end_exclusive": utc_text(end),
        "status": "in_progress",
        "complete": False,
        "coverage": "in_progress",
        "full_requested_history": False,
        "no_data_reason": None,
        "csv_path": str(csv_path),
        "partial_path": str(partial_path),
        "actual_first": None,
        "actual_last": None,
        "row_count": 0,
        "bytes": 0,
        "sha256": None,
        "terminal_max_bars": terminal_max_bars,
        "chunks_attempted": 0,
        "chunks_completed": 0,
        "out_of_range_row_count": 0,
        "skipped_early_ranges": [],
        "empty_ranges": [],
        "gaps": [],
        "errors": [],
    }


def completed_output_matches(result: dict[str, Any], path: Path, start: datetime, end: datetime) -> bool:
    if result.get("status") not in {"complete", "complete_short_history", "skipped_existing_complete"}:
        return False
    if result.get("requested_start") != utc_text(start) or result.get("requested_end_exclusive") != utc_text(end):
        return False
    if not path.is_file():
        return False
    size, digest = file_fingerprint(path)
    return size == result.get("bytes") and digest == result.get("sha256")


def download_symbol(
    mt5: Any,
    symbol: str,
    output_dir: Path,
    start: datetime,
    end: datetime,
    terminal_max_bars: int | None,
) -> dict[str, Any]:
    stem = safe_file_stem(symbol)
    csv_path = output_dir / f"{stem}.M1.csv"
    partial_path = output_dir / f"{stem}.M1.csv.partial"
    result = result_base(symbol, csv_path, partial_path, start, end, terminal_max_bars)

    if csv_path.exists():
        result["status"] = "blocked_existing_output"
        result["errors"].append({"kind": "existing_output", "message": "existing CSV was preserved"})
        result["bytes"], result["sha256"] = file_fingerprint(csv_path)
        return result
    if partial_path.exists():
        result["status"] = "blocked_existing_partial"
        result["errors"].append({"kind": "existing_partial", "message": "existing partial CSV was preserved"})
        result["bytes"], result["sha256"] = file_fingerprint(partial_path)
        return result
    if not mt5.symbol_select(symbol, True):
        code, message = mt5.last_error()
        result["status"] = "incomplete"
        result["errors"].append({"kind": "symbol_select_failed", "code": code, "message": str(message)})
        return result

    total_chunks = math.ceil((end - start) / timedelta(days=14))
    first_timestamp: int | None = None
    last_timestamp: int | None = None
    row_count = 0
    failed = False

    with partial_path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for chunk_index, chunk_start, chunk_end in chunks(start, end):
            result["chunks_attempted"] += 1
            events: list[dict[str, Any]] = []
            rates = fetch_chunk(mt5, symbol, chunk_start, chunk_end, events)
            result["errors"].extend(events)
            if rates is None:
                failed = True
                break

            names = tuple(rates.dtype.names or ())
            missing_fields = [name for name in RATE_FIELDS if name not in names]
            if missing_fields:
                result["errors"].append({"kind": "missing_rate_fields", "fields": missing_fields})
                failed = True
                break

            chunk_start_epoch = int(chunk_start.timestamp())
            chunk_end_epoch = int(chunk_end.timestamp())
            raw_times = [int(row["time"]) for row in rates]
            accepted_in_chunk = 0
            for row in rates:
                timestamp = int(row["time"])
                if timestamp < chunk_start_epoch or timestamp >= chunk_end_epoch:
                    result["out_of_range_row_count"] += 1
                    continue
                try:
                    timestamp, values = validate_rate(row)
                except ValueError as exc:
                    result["errors"].append(
                        {
                            "kind": "invalid_rate",
                            "chunk_start": utc_text(chunk_start),
                            "chunk_end_exclusive": utc_text(chunk_end),
                            "message": str(exc),
                        }
                    )
                    failed = True
                    break
                if last_timestamp is not None:
                    if timestamp == last_timestamp:
                        continue
                    if timestamp < last_timestamp:
                        result["errors"].append(
                            {
                                "kind": "non_increasing_time",
                                "previous": epoch_text(last_timestamp),
                                "current": epoch_text(timestamp),
                            }
                        )
                        failed = True
                        break
                    if timestamp > last_timestamp + 60:
                        result["gaps"].append(
                            {
                                "after": epoch_text(last_timestamp),
                                "before": epoch_text(timestamp),
                                "missing_minutes": (timestamp - last_timestamp) // 60 - 1,
                            }
                        )
                writer.writerow(values)
                if first_timestamp is None:
                    first_timestamp = timestamp
                last_timestamp = timestamp
                row_count += 1
                accepted_in_chunk += 1
            if failed:
                break

            if accepted_in_chunk == 0:
                empty = {
                    "start": utc_text(chunk_start),
                    "end_exclusive": utc_text(chunk_end),
                    "raw_row_count": len(rates),
                    "raw_first": epoch_text(min(raw_times)) if raw_times else None,
                    "raw_last": epoch_text(max(raw_times)) if raw_times else None,
                }
                if first_timestamp is None:
                    result["skipped_early_ranges"].append(empty)
                else:
                    result["empty_ranges"].append(empty)
            result["chunks_completed"] += 1
            stream.flush()
            if (chunk_index + 1) % 20 == 0:
                print(
                    f"[{symbol}] chunks {chunk_index + 1}/{total_chunks}, rows={row_count}",
                    flush=True,
                )

    result["actual_first"] = epoch_text(first_timestamp)
    result["actual_last"] = epoch_text(last_timestamp)
    result["row_count"] = row_count
    result["bytes"], result["sha256"] = file_fingerprint(partial_path)
    if row_count == 0:
        result["status"] = "no_history"
        result["coverage"] = "no_history"
        result["no_data_reason"] = (
            "download_failed_before_any_in_range_bar"
            if failed
            else "no_in_range_bars_returned_for_requested_range"
        )
        return result
    if failed:
        result["status"] = "incomplete"
        result["coverage"] = "incomplete"
        return result

    partial_path.rename(csv_path)
    result["partial_path"] = None
    result["bytes"], result["sha256"] = file_fingerprint(csv_path)
    if result["empty_ranges"]:
        result["status"] = "coverage_unverified"
        result["coverage"] = "unverified_empty_ranges"
    elif result["skipped_early_ranges"]:
        result["status"] = "complete_short_history"
        result["coverage"] = "short_history"
        result["complete"] = True
    else:
        result["status"] = "complete"
        result["coverage"] = "full_requested_range"
        result["full_requested_history"] = True
        result["complete"] = True
    return result


def load_symbols(config_path: Path, requested: str | None) -> list[str]:
    with config_path.open("r", encoding="utf-8-sig") as stream:
        config = json.load(stream)
    configured = config.get("symbols")
    if not isinstance(configured, list) or not configured or not all(isinstance(item, str) and item for item in configured):
        raise ValueError(f"config has no valid symbols list: {config_path}")
    if requested is None:
        selected = list(configured)
    else:
        selected = [item.strip() for item in requested.split(",") if item.strip()]
        if not selected:
            raise ValueError("--symbols did not contain any symbols")
        unknown = [item for item in selected if item not in configured]
        if unknown:
            raise ValueError(f"--symbols contains entries absent from config: {unknown!r}")
    if len(selected) != len(set(selected)):
        raise ValueError("duplicate symbols are not allowed")
    stems = [safe_file_stem(symbol).casefold() for symbol in selected]
    if len(stems) != len(set(stems)):
        raise ValueError("selected symbols collide after Windows filename sanitisation")
    return selected


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Download configured MT5 M1 history to per-symbol CSV files.")
    value.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help=f"symbol config (default: {DEFAULT_CONFIG})")
    value.add_argument("--start", type=parse_utc, default=parse_utc("2021-01-01"), help="inclusive UTC date/datetime")
    value.add_argument("--end", type=parse_utc, help="exclusive UTC date/datetime; capped at the current UTC minute")
    value.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help=f"output directory (default: {DEFAULT_OUTPUT})")
    value.add_argument("--terminal", type=Path, default=DEFAULT_TERMINAL, help=f"terminal64.exe path (default: {DEFAULT_TERMINAL})")
    value.add_argument("--symbols", help="comma-separated configured symbols for a scoped run")
    return value


def main() -> int:
    args = parser().parse_args()
    current_minute = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    requested_end = args.end or current_minute
    effective_end = min(requested_end, current_minute)
    if args.start >= effective_end:
        raise ValueError("--start must be earlier than the effective exclusive --end")

    config_path = args.config.resolve()
    output_dir = args.output.resolve()
    terminal_path = args.terminal.resolve()
    symbols = load_symbols(config_path, args.symbols)
    if not terminal_path.is_file():
        raise FileNotFoundError(f"MT5 terminal not found: {terminal_path}")
    manifest_path = output_dir / "manifest.json"

    import MetaTrader5 as mt5

    lock = Mt5RuntimeLock(terminal_path.parent / "MQL5" / "Files")
    if not lock.acquire():
        raise RuntimeError("formal MT5 sync currently owns the project runtime lock")
    initialized = False
    any_incomplete = False
    manifest: dict[str, Any] | None = None
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        if manifest_path.exists():
            with manifest_path.open("r", encoding="utf-8") as stream:
                manifest = json.load(stream)
            expected = (utc_text(args.start), utc_text(effective_end))
            found = (manifest.get("requested_start"), manifest.get("requested_end_exclusive"))
            if found != expected:
                raise RuntimeError(f"existing manifest range {found!r} differs from requested range {expected!r}")
        else:
            manifest = {
                "schema_version": 1,
                "timeframe": "M1",
                "config_path": str(config_path),
                "terminal_path": str(terminal_path),
                "requested_start": utc_text(args.start),
                "requested_end_input": utc_text(requested_end),
                "requested_end_exclusive": utc_text(effective_end),
                "end_capped_to_current_minute": requested_end > current_minute,
                "created_at": utc_text(datetime.now(timezone.utc)),
                "updated_at": None,
                "status": "running",
                "symbols_requested": symbols,
                "terminal_max_bars": None,
                "terminal_data_path": None,
                "results": {},
            }

        manifest["symbols_requested"] = list(dict.fromkeys([*manifest.get("symbols_requested", []), *symbols]))
        manifest["status"] = "running"
        manifest.pop("fatal_error", None)
        if not mt5.initialize(path=str(terminal_path)):
            raise RuntimeError(f"MetaTrader5 initialize failed: {mt5.last_error()!r}")
        initialized = True
        terminal_info = mt5.terminal_info()
        terminal_max_bars = int(getattr(terminal_info, "maxbars", 0) or 0) or None
        terminal_data_path = getattr(terminal_info, "data_path", None)
        manifest["terminal_max_bars"] = terminal_max_bars
        manifest["terminal_data_path"] = str(terminal_data_path) if terminal_data_path else None

        for position, symbol in enumerate(symbols, start=1):
            stem = safe_file_stem(symbol)
            csv_path = output_dir / f"{stem}.M1.csv"
            previous = manifest["results"].get(symbol)
            if isinstance(previous, dict) and completed_output_matches(previous, csv_path, args.start, effective_end):
                previous["status"] = "skipped_existing_complete"
                print(f"[{position}/{len(symbols)}] {symbol}: existing complete CSV verified and preserved", flush=True)
                manifest["updated_at"] = utc_text(datetime.now(timezone.utc))
                atomic_write_json(manifest_path, manifest)
                continue

            manifest["results"][symbol] = result_base(
                symbol,
                csv_path,
                output_dir / f"{stem}.M1.csv.partial",
                args.start,
                effective_end,
                terminal_max_bars,
            )
            manifest["updated_at"] = utc_text(datetime.now(timezone.utc))
            atomic_write_json(manifest_path, manifest)
            print(f"[{position}/{len(symbols)}] {symbol}: starting", flush=True)
            result = download_symbol(mt5, symbol, output_dir, args.start, effective_end, terminal_max_bars)
            manifest["results"][symbol] = result
            manifest["updated_at"] = utc_text(datetime.now(timezone.utc))
            any_incomplete = any_incomplete or not result["complete"]
            atomic_write_json(manifest_path, manifest)
            print(
                f"[{position}/{len(symbols)}] {symbol}: {result['status']}, "
                f"rows={result['row_count']}, first={result['actual_first']}, last={result['actual_last']}",
                flush=True,
            )

        all_complete = all(
            bool(manifest["results"].get(symbol, {}).get("complete"))
            for symbol in manifest["symbols_requested"]
        )
        manifest["status"] = "complete" if all_complete else "partial"
        manifest["updated_at"] = utc_text(datetime.now(timezone.utc))
        atomic_write_json(manifest_path, manifest)
        return 0 if all_complete and not any_incomplete else 1
    except BaseException as exc:
        if manifest is not None:
            manifest["status"] = "failed"
            manifest["fatal_error"] = repr(exc)
            manifest["updated_at"] = utc_text(datetime.now(timezone.utc))
            atomic_write_json(manifest_path, manifest)
        raise
    finally:
        if initialized:
            mt5.shutdown()
        if lock.is_held:
            lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
