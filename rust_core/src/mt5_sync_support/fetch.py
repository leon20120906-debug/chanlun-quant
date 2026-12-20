from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

DEFAULT_WINDOW_DAYS = 40
DEFAULT_OVERLAP_DAYS = 5
DEFAULT_FETCH_CHUNK_DAYS = 14
DEFAULT_INCREMENTAL_TAIL_L2 = 3
DEFAULT_INCREMENTAL_WARMUP_DAYS = 15

def build_date_windows(
    start_dt: datetime,
    end_dt_exclusive: datetime,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
    overlap_days: int = DEFAULT_OVERLAP_DAYS,
) -> list[tuple[datetime, datetime]]:
    """Exact copy of ver5 build_date_windows()."""
    if end_dt_exclusive <= start_dt:
        raise RuntimeError(f"invalid date range: {start_dt} -> {end_dt_exclusive}")

    span_days = max(1, int(window_days))
    overlap = max(0, int(overlap_days))
    windows: list[tuple[datetime, datetime]] = []
    cursor = start_dt

    while cursor < end_dt_exclusive:
        chunk_end = min(cursor + timedelta(days=span_days), end_dt_exclusive)
        windows.append((cursor, chunk_end))
        if chunk_end >= end_dt_exclusive:
            break
        rewind_days = min(overlap, max(0, span_days - 1))
        next_cursor = chunk_end - timedelta(days=rewind_days)
        if next_cursor <= cursor:
            next_cursor = chunk_end
        cursor = next_cursor

    return windows

def _parse_dt(text: Any) -> datetime | None:
    s = str(text or "").strip()
    normalized = s.replace("T", " ").replace("Z", "")
    for fmt in [
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d", "%Y.%m.%d",
    ]:
        try:
            parse_text = normalized[:19] if len(normalized) >= 19 else normalized
            return datetime.strptime(parse_text, fmt)
        except ValueError:
            continue
    return None

def _load_json_if_exists(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = path.with_name(f"{path.name}.corrupt.{ts}")
        backup_text = str(backup)
        try:
            path.rename(backup)
        except OSError as rename_exc:
            backup_text = f"rename failed: {rename_exc}"
        print(
            f"  [CACHE] WARNING: corrupt JSON cache {path} — "
            f"{exc}. Backup: {backup_text}. Falling back to full recompute.",
            flush=True,
        )
        return None

def _load_payload_segments(path: Path) -> list[dict]:
    payload = _load_json_if_exists(path)
    if payload is None:
        return []
    segs = payload.get("segments", [])
    return [dict(s) for s in segs if isinstance(s, dict)]

def _load_payload_segments_from_candidates(paths: Sequence[Path]) -> list[dict]:
    for path in paths:
        segs = _load_payload_segments(path)
        if segs:
            return segs
    return []

def resolve_incremental_fetch_plan(
    *,
    cache_summary: dict | None,
    previous_l2_segments: list[dict],
    requested_start_dt: datetime,
    requested_end_dt_exclusive: datetime,
    tail_l2_segment_count: int = DEFAULT_INCREMENTAL_TAIL_L2,
    warmup_days: int = DEFAULT_INCREMENTAL_WARMUP_DAYS,
    initialization_state: str = "",
    fallback_anchor_segments: list[dict] | None = None,
    fallback_anchor_level: str = "",
) -> dict[str, Any]:
    """Compute incremental/full plan from pre-loaded summary + L2 — avoids loading 80MB combined_klines."""
    pending_only = os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() == "pending_only"
    if pending_only:
        tail_l2_segment_count = int(os.environ.get("CHAN_PENDING_WINDOW_L2_COUNT", "2"))
        if tail_l2_segment_count not in (1, 2):
            raise ValueError("pending_window_l2_count_must_be_1_or_2")
        # This is the shared structural window. Do not turn indicator warmup
        # into extra L0/L1/L2 structural input.
        warmup_days = 0
    cache_rows = int((cache_summary or {}).get("total_rows", 0))
    if cache_rows == 0:
        return {
            "mode": "full",
            "fetch_start_dt": requested_start_dt,
            "analysis_start_dt": requested_start_dt,
            "requested_replace_start_dt": requested_start_dt,
            "reason": "missing_cache",
            "initialization_state": str(initialization_state or "no_cache_no_formal"),
        }

    if initialization_state == "cache_only_no_formal":
        return {
            "mode": "recovery_full",
            "fetch_start_dt": requested_start_dt,
            "analysis_start_dt": requested_start_dt,
            "requested_replace_start_dt": requested_start_dt,
            "reason": "recover_unpublished_initialization_from_verified_market_cache",
            "initialization_state": initialization_state,
        }

    if pending_only:
        if not previous_l2_segments:
            anchors = [dict(row) for row in (fallback_anchor_segments or []) if isinstance(row, dict)]
            if initialization_state != "valid_formal_no_l2" or not anchors:
                raise ValueError("pending_common_window_requires_l2_anchor")
            requested_replace_start_dt = _parse_dt(anchors[-min(2, len(anchors))].get("t1"))
            if requested_replace_start_dt is None:
                raise ValueError("pending_common_window_fallback_anchor_time_invalid")
            fetch_start_dt = max(requested_start_dt, requested_replace_start_dt)
            return {
                "mode": "incremental",
                "fetch_start_dt": fetch_start_dt,
                "analysis_start_dt": fetch_start_dt,
                "requested_replace_start_dt": fetch_start_dt,
                "reason": "pending_only_shared_highest_available_level_window",
                "initialization_state": initialization_state,
                "incremental_scope": "pending_only",
                "common_window_start_dt": fetch_start_dt,
                "common_window_end_dt_exclusive": requested_end_dt_exclusive,
                "common_window_l2_segment_count": 0,
                "common_window_anchor_level": str(fallback_anchor_level),
                "common_window_anchor_count": min(2, len(anchors)),
                "common_window_levels": ["L0", "L1", "L2"],
                "structural_warmup_days": 0,
            }
        tail_l2_segment_count = min(tail_l2_segment_count, len(previous_l2_segments))

    if len(previous_l2_segments) < max(1, int(tail_l2_segment_count)):
        return {
            "mode": "full",
            "fetch_start_dt": requested_start_dt,
            "analysis_start_dt": requested_start_dt,
            "requested_replace_start_dt": requested_start_dt,
            "reason": "missing_cache_or_not_enough_l2_segments",
        }

    requested_replace_start_dt = _parse_dt(
        previous_l2_segments[-int(tail_l2_segment_count)]["t1"]
    )
    if requested_replace_start_dt is None:
        if pending_only:
            raise ValueError("pending_common_window_l2_time_invalid")
        return {
            "mode": "full",
            "fetch_start_dt": requested_start_dt,
            "analysis_start_dt": requested_start_dt,
            "requested_replace_start_dt": requested_start_dt,
            "reason": "unparseable_l2_time_full_rebuild",
        }

    fetch_start_dt = max(
        requested_start_dt,
        requested_replace_start_dt - timedelta(days=max(0, int(warmup_days))),
    )
    if fetch_start_dt >= requested_end_dt_exclusive:
        fetch_start_dt = max(requested_start_dt, requested_replace_start_dt)

    plan = {
        "mode": "incremental",
        "fetch_start_dt": fetch_start_dt,
        "analysis_start_dt": fetch_start_dt,
        "requested_replace_start_dt": requested_replace_start_dt,
        "reason": "tail_recompute_from_last_l2_segments",
        "initialization_state": str(initialization_state or "valid_formal_baseline"),
    }
    if pending_only:
        plan.update(
            requested_replace_start_dt=fetch_start_dt,
            incremental_scope="pending_only",
            common_window_start_dt=fetch_start_dt,
            common_window_end_dt_exclusive=requested_end_dt_exclusive,
            common_window_l2_segment_count=int(tail_l2_segment_count),
            common_window_levels=["L0", "L1", "L2"],
            structural_warmup_days=0,
            reason="pending_only_shared_l2_time_window",
        )
    return plan

def merge_kline_rows(chunks: Sequence[Sequence[dict]]) -> list[dict]:
    merged: dict[str, dict] = {}
    for rows in chunks:
        for row in rows:
            key = str(row.get("time") or "").strip()
            if not key:
                continue
            merged[key] = dict(row)
    return [merged[key] for key in sorted(merged.keys())]

def _mt5_copy_rates_range_timed(
    mt5, symbol: str, tf, start_dt: datetime, end_dt: datetime, timeout_seconds: float,
    *, timings: dict[str, float] | None = None,
) -> tuple[Any, bool]:
    """Call mt5.copy_rates_range with a thread-based timeout.
    Returns (result, timed_out) — timed_out=True if the call exceeded timeout_seconds.
    MT5 C-level I/O typically releases the GIL, so thread-based waiting works on Windows."""
    result_container: list = []
    exception_container: list = []
    done = threading.Event()
    started = time.perf_counter()

    def _call():
        try:
            result_container.append(mt5.copy_rates_range(symbol, tf, start_dt, end_dt))
        except Exception as exc:
            exception_container.append(exc)
        finally:
            done.set()

    t = threading.Thread(target=_call, daemon=True)
    t.start()
    finished = done.wait(timeout=max(1.0, float(timeout_seconds)))

    try:
        if not finished:
            return None, True  # timed out

        if exception_container:
            raise exception_container[0]
        return (result_container[0] if result_container else None), False
    finally:
        if isinstance(timings, dict):
            timings["query"] = float(timings.get("query") or 0.0) + max(
                0.0, time.perf_counter() - started
            )

def fetch_mt5_klines_chunked(
    symbol: str, base_level: str,
    start_dt: datetime, end_dt_exclusive: datetime,
    chunk_days: int = 14,
    chunk_timeout_seconds: float = 120,
    timings: dict[str, float] | None = None,
) -> list[dict]:
    """Fetch klines from MT5 in sub-chunks. Matches ver5 behavior."""
    import MetaTrader5 as mt5

    TIMEFRAME_MAP = {
        "1M": mt5.TIMEFRAME_M1, "5M": mt5.TIMEFRAME_M5,
        "15M": mt5.TIMEFRAME_M15, "30M": mt5.TIMEFRAME_M30,
        "60M": mt5.TIMEFRAME_H1, "1H": mt5.TIMEFRAME_H1,
        "4H": mt5.TIMEFRAME_H4, "1D": mt5.TIMEFRAME_D1,
    }

    tf = TIMEFRAME_MAP[str(base_level).strip().upper()]

    initialize_started = time.perf_counter()
    initialized = mt5.initialize()
    if isinstance(timings, dict):
        timings["initialize"] = max(0.0, time.perf_counter() - initialize_started)
    if not initialized:
        raise RuntimeError(f"MT5 init failed for {symbol}: {mt5.last_error()}")

    symbol_select_started = time.perf_counter()
    selected = mt5.symbol_select(symbol, True)
    if isinstance(timings, dict):
        timings["symbol_select"] = max(0.0, time.perf_counter() - symbol_select_started)
    if not selected:
        shutdown_started = time.perf_counter()
        mt5.shutdown()
        if isinstance(timings, dict):
            timings["shutdown"] = max(0.0, time.perf_counter() - shutdown_started)
        msg = f"MT5 symbol_select failed for {symbol}: {mt5.last_error()}"
        print(f"  [{symbol}] {msg}", flush=True)
        raise RuntimeError(msg)

    try:
        all_rows = []
        seen = set()
        failed_chunks: list[str] = []
        cursor = start_dt
        while cursor < end_dt_exclusive:
            chunk_end = min(cursor + timedelta(days=chunk_days), end_dt_exclusive)
            try:
                rates, timed_out = _mt5_copy_rates_range_timed(
                    mt5, symbol, tf, cursor, chunk_end, timeout_seconds=chunk_timeout_seconds,
                    timings=timings,
                )
            except Exception as e:
                msg = f"{cursor.strftime('%Y-%m-%d')}..{chunk_end.strftime('%Y-%m-%d')}: exception={e}"
                failed_chunks.append(msg)
                print(f"  [{symbol}] WARNING: MT5 chunk skipped: {msg}", flush=True)
                cursor = chunk_end
                continue
            if timed_out:
                msg = f"{cursor.strftime('%Y-%m-%d')}..{chunk_end.strftime('%Y-%m-%d')}: timed out after {chunk_timeout_seconds:.0f}s"
                failed_chunks.append(msg)
                print(f"  [{symbol}] WARNING: MT5 chunk skipped: {msg}", flush=True)
                cursor = chunk_end
                continue
            if rates is None:
                msg = f"{cursor.strftime('%Y-%m-%d')}..{chunk_end.strftime('%Y-%m-%d')}: err={mt5.last_error()}"
                failed_chunks.append(msg)
                print(f"  [{symbol}] WARNING: MT5 chunk skipped: {msg}", flush=True)
                cursor = chunk_end
                continue
            if len(rates) == 0:
                cursor = chunk_end
                continue
            chunk_begin_ts = int(cursor.timestamp())
            chunk_end_ts = int(chunk_end.timestamp())
            for raw in rates:
                ts = int(raw["time"])
                if ts < chunk_begin_ts or ts >= chunk_end_ts:
                    continue
                dt = datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
                if dt in seen:
                    continue
                seen.add(dt)
                try:
                    vol = float(raw["tick_volume"])
                except (KeyError, ValueError):
                    vol = float(raw.get("volume", 0)) if hasattr(raw, 'dtype') and "volume" in raw.dtype.names else 0.0
                all_rows.append({
                    "time": dt,
                    "open": float(raw["open"]), "high": float(raw["high"]),
                    "low": float(raw["low"]), "close": float(raw["close"]),
                    "volume": vol,
                })
            cursor = chunk_end
    finally:
        shutdown_started = time.perf_counter()
        mt5.shutdown()
        if isinstance(timings, dict):
            timings["shutdown"] = max(0.0, time.perf_counter() - shutdown_started)

    all_rows.sort(key=lambda r: r["time"])
    if not all_rows:
        detail = f"; failed_chunks={failed_chunks[:5]}" if failed_chunks else ""
        raise RuntimeError(
            f"No kline data for {symbol} on {base_level} in range "
            f"{start_dt.strftime('%Y-%m-%d')}..{end_dt_exclusive.strftime('%Y-%m-%d')}"
            f"{detail}"
        )
    if failed_chunks:
        print(f"  [{symbol}] WARNING: fetched {len(all_rows)} bars with {len(failed_chunks)} failed MT5 chunks", flush=True)
    return all_rows
