from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


def build_date_windows(
    start_dt: datetime,
    end_dt_exclusive: datetime,
    *,
    window_days: int,
    overlap_days: int,
) -> list[tuple[datetime, datetime]]:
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


def resolve_incremental_fetch_plan(
    *,
    combined_klines_path: Path,
    previous_l2_full_path: Path,
    requested_start_dt: datetime,
    requested_end_dt_exclusive: datetime,
    tail_l2_segment_count: int,
    warmup_days: int,
    load_json_if_exists: Callable[[Path], dict[str, Any] | None],
    load_payload_segments: Callable[[Path], list[dict[str, Any]]],
    parse_segment_time_text: Callable[[Any], datetime],
) -> dict[str, Any]:
    combined_payload = load_json_if_exists(combined_klines_path)
    previous_l2_segments = load_payload_segments(previous_l2_full_path)
    if combined_payload is None or len(previous_l2_segments) < max(1, int(tail_l2_segment_count)):
        return {
            "mode": "full",
            "cached_rows": [],
            "fetch_start_dt": requested_start_dt,
            "analysis_start_dt": requested_start_dt,
            "requested_replace_start_dt": requested_start_dt,
            "reason": "missing_cache_or_not_enough_l2_segments",
        }

    cached_rows_raw = combined_payload.get("rows")
    if not isinstance(cached_rows_raw, list) or not cached_rows_raw:
        return {
            "mode": "full",
            "cached_rows": [],
            "fetch_start_dt": requested_start_dt,
            "analysis_start_dt": requested_start_dt,
            "requested_replace_start_dt": requested_start_dt,
            "reason": "missing_cached_rows",
        }

    cached_rows = [dict(item) for item in cached_rows_raw if isinstance(item, dict)]
    requested_replace_start_dt = parse_segment_time_text(previous_l2_segments[-int(tail_l2_segment_count)]["t1"])
    fetch_start_dt = max(requested_start_dt, requested_replace_start_dt - timedelta(days=max(0, int(warmup_days))))
    if fetch_start_dt >= requested_end_dt_exclusive:
        fetch_start_dt = max(requested_start_dt, requested_replace_start_dt)

    cached_prefix_rows = [dict(item) for item in cached_rows if parse_segment_time_text(item.get("time")) < fetch_start_dt]
    return {
        "mode": "incremental",
        "cached_rows": cached_rows,
        "cached_prefix_rows": cached_prefix_rows,
        "fetch_start_dt": fetch_start_dt,
        "analysis_start_dt": fetch_start_dt,
        "requested_replace_start_dt": requested_replace_start_dt,
        "reason": "tail_recompute_from_last_l2_segments",
    }
