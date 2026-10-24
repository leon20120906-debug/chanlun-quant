from __future__ import annotations

from datetime import datetime
from typing import Sequence

from mt5_sync_support.fetch import _parse_dt

def _segment_start_dt(seg: dict) -> datetime | None:
    return _parse_dt(seg.get("t1", ""))

def _segment_end_dt(seg: dict) -> datetime | None:
    return _parse_dt(seg.get("t2", ""))

def _dedupe_display_segments(segments: Sequence[dict]) -> list[dict]:
    deduped: list[dict] = []
    seen: set[tuple[str, str, str, str]] = set()
    for raw in segments:
        item = dict(raw)
        key = (
            str(item.get("t1") or ""), str(item.get("t2") or ""),
            str(item.get("p1") or ""), str(item.get("p2") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def normalize_sidepath_root_l0_segments(segments: Sequence[dict]) -> list[dict]:
    """Normalize a stitched root-L0 sequence for the authoritative sidepath.

    Full Rust runs may use zero-based ``idx`` values and ISO-like timestamps, while
    legacy cached display files may have no ``idx`` and dotted timestamps.  The
    sidepath contract needs one ordered root identity space, so rebuild only
    the identity/time fields and retain all business fields (prices,
    direction, and confirmation state) verbatim.
    """
    normalized: list[dict] = []
    for idx, raw in enumerate(segments):
        item = dict(raw)
        for field in ("t1", "t2"):
            parsed = _parse_dt(item.get(field))
            if parsed is None:
                raise ValueError(
                    f"sidepath root L0 segment {idx}: invalid {field} time {item.get(field)!r}"
                )
            item[field] = parsed.strftime("%Y-%m-%d %H:%M:%S")
        # The recursive state and all sidepath provenance use one-based root
        # identity.  Normalize Rust's zero-based display index at this single
        # boundary so dependency closure cannot drop root 0.
        item["idx"] = idx + 1
        item["name"] = f"seg{idx + 1}"
        normalized.append(item)
    return normalized


def canonicalize_sidepath_root_l0_indices(
    segments: Sequence[dict],
    klines: Sequence[dict],
) -> list[dict]:
    """Rebase Rust tail-local bar indices onto the current full Kline window.

    Rust emits ``begin_idx``/``end_idx`` relative to the slice supplied for an
    incremental run.  The stitched state and published L0 use one global
    coordinate space; timestamps are the stable join key.  A missing timestamp
    match is left untouched for legacy fixtures without a full Kline window.
    """
    time_to_index: dict[str, int] = {}
    for index, raw in enumerate(klines):
        if not isinstance(raw, dict):
            continue
        key = str(
            raw.get("time")
            or raw.get("datetime")
            or raw.get("timestamp")
            or ""
        ).strip()
        if key:
            time_to_index[key] = index
    output: list[dict] = []
    for raw in segments:
        item = dict(raw)
        start_key = str(item.get("t1") or "").strip()
        end_key = str(item.get("t2") or "").strip()
        if start_key in time_to_index:
            item["begin_idx"] = int(time_to_index[start_key])
        if end_key in time_to_index:
            item["end_idx"] = int(time_to_index[end_key])
        output.append(item)
    return output

def _stitch_segments(previous_segments: Sequence[dict], new_segments: Sequence[dict], replace_start_dt: datetime) -> list[dict]:
    """Compatibility stitch: replace by recomputed tail, preserve a bridge if needed."""
    if not new_segments:
        return [dict(item) for item in previous_segments]

    replace_tail = [
        dict(item) for item in new_segments
        if (_segment_end_dt(dict(item)) or datetime.min) >= replace_start_dt
    ]
    if not replace_tail:
        return [dict(item) for item in previous_segments]

    actual_replace_start = _segment_start_dt(replace_tail[0]) or replace_start_dt
    prefix = [
        dict(item) for item in previous_segments
        if (_segment_end_dt(dict(item)) or datetime.max) <= actual_replace_start
    ]

    if prefix and replace_tail:
        last_prefix = dict(prefix[-1])
        first_tail = dict(replace_tail[0])
        prefix_end_time = _segment_end_dt(last_prefix)
        tail_start_time = _segment_start_dt(first_tail)
        prefix_end_price = round(float(last_prefix.get("p2", 0.0) or 0.0), 8)
        tail_start_price = round(float(first_tail.get("p1", 0.0) or 0.0), 8)
        if prefix_end_time != tail_start_time or prefix_end_price != tail_start_price:
            bridge = None
            for raw_previous in previous_segments:
                candidate = dict(raw_previous)
                candidate_start_time = _segment_start_dt(candidate)
                candidate_end_time = _segment_end_dt(candidate)
                candidate_start_price = round(float(candidate.get("p1", 0.0) or 0.0), 8)
                if (
                    candidate_start_time == prefix_end_time
                    and candidate_start_price == prefix_end_price
                    and candidate_end_time is not None
                    and tail_start_time is not None
                    and candidate_end_time > tail_start_time
                ):
                    bridge = candidate
                    break
            if bridge is not None:
                bridge_end_time = _segment_end_dt(bridge)
                prefix.append(bridge)
                replace_tail = [
                    dict(item) for item in replace_tail
                    if bridge_end_time is None or (_segment_start_dt(dict(item)) or datetime.min) >= bridge_end_time
                ]
    return _dedupe_display_segments([*prefix, *replace_tail])

def _continuity_issues(segments: Sequence[dict]) -> list[dict]:
    issues: list[dict] = []
    prev: dict | None = None
    for idx, raw in enumerate(segments):
        cur = dict(raw)
        if prev is not None:
            prev_t2 = _segment_end_dt(prev)
            cur_t1 = _segment_start_dt(cur)
            prev_p2 = round(float(prev.get("p2", 0.0) or 0.0), 8)
            cur_p1 = round(float(cur.get("p1", 0.0) or 0.0), 8)
            if prev_t2 != cur_t1 or prev_p2 != cur_p1:
                issues.append({"index": idx, "previous_t2": str(prev.get("t2") or ""), "current_t1": str(cur.get("t1") or "")})
        prev = cur
    return issues


def stitch_frozen_completed_l0(previous_segments: Sequence[dict], new_segments: Sequence[dict]) -> list[dict]:
    """Keep confirmed L0 atoms and append the new frontier at their exact end."""
    frozen = [dict(row) for row in previous_segments if row.get("is_sure") is not False]
    if not frozen:
        return [dict(row) for row in new_segments]
    frontier_time = _segment_end_dt(frozen[-1])
    frontier_price = round(float(frozen[-1]["p2"]), 8)
    matches = [
        offset for offset, row in enumerate(new_segments)
        if _segment_start_dt(dict(row)) == frontier_time
        and round(float(row["p1"]), 8) == frontier_price
    ]
    if not matches:
        if all((_segment_end_dt(dict(row)) or datetime.max) <= frontier_time for row in new_segments):
            return frozen
        raise RuntimeError("frozen_l0_frontier_not_found_in_common_window")
    if len(matches) != 1:
        raise RuntimeError("frozen_l0_frontier_is_ambiguous")
    stitched = [*frozen, *[dict(row) for row in new_segments[matches[0]:]]]
    if _continuity_issues(stitched):
        raise RuntimeError("frozen_l0_frontier_continuity_failed")
    return stitched
