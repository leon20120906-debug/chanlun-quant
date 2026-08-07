"""Time parsing and segment/kline window selection for BSP analysis."""
from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from typing import Any, Mapping, Sequence


@lru_cache(maxsize=200_000)
def _parse_dt_text(text: str) -> datetime | None:
    if not text:
        return None
    for fmt in (
        "%Y.%m.%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    return _parse_dt_text(text)


def _integer_indices(value: Any) -> list[int]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    result: list[int] = []
    for item in value:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return result


def _root_l0_indices(segment: Mapping[str, Any]) -> list[int]:
    return _integer_indices(segment.get("source_root_l0_segment_indices"))


def _optional_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def select_child_segments_inside_parent(
    children: Sequence[Mapping[str, Any]],
    parent: Mapping[str, Any],
) -> dict[str, Any]:
    """Select structural children, preferring official root-L0 provenance.

    Time containment is retained only for legacy payloads that do not carry
    same-level provenance.  Once the parent has root-L0 provenance, a child
    without matching provenance is not allowed into the interval-nesting
    window merely because its timestamps overlap.
    """
    parent_roots = _root_l0_indices(parent)
    if parent_roots:
        parent_root_set = set(parent_roots)
        expected_child_indices = _integer_indices(parent.get("source_level_local_indices"))
        expected_child_set = set(expected_child_indices)
        parent_start = parse_dt(parent.get("t1"))
        parent_end = parse_dt(parent.get("t2"))
        parent_lo = min(parent_start, parent_end) if parent_start is not None and parent_end is not None else None
        parent_hi = max(parent_start, parent_end) if parent_start is not None and parent_end is not None else None
        selected: list[dict[str, Any]] = []
        excluded = 0
        time_conflict_count = 0
        for raw in children:
            child = dict(raw)
            child_roots = _root_l0_indices(child)
            child_idx = _optional_int(child.get("idx"))
            roots_match = bool(child_roots) and set(child_roots).issubset(parent_root_set)
            direct_index_match = not expected_child_set or child_idx in expected_child_set
            child_start = parse_dt(child.get("t1"))
            child_end = parse_dt(child.get("t2"))
            time_consistent = True
            if parent_lo is not None and parent_hi is not None and child_start is not None and child_end is not None:
                time_consistent = min(child_start, child_end) >= parent_lo and max(child_start, child_end) <= parent_hi
            if roots_match and direct_index_match and time_consistent:
                selected.append(child)
            else:
                excluded += 1
                if roots_match and direct_index_match and not time_consistent:
                    time_conflict_count += 1
        if expected_child_indices:
            selected_by_idx = {_optional_int(child.get("idx")): child for child in selected}
            selected = [selected_by_idx[idx] for idx in expected_child_indices if idx in selected_by_idx]
        else:
            selected.sort(key=lambda child: min(_root_l0_indices(child), default=10**18))
        selected_indices = [_optional_int(child.get("idx")) for child in selected]
        missing_child_indices = [idx for idx in expected_child_indices if idx not in selected_indices]
        root_groups = [_root_l0_indices(child) for child in selected]
        root_union = {idx for group in root_groups for idx in group}
        roots_non_overlapping = sum(len(set(group)) for group in root_groups) == len(root_union)
        roots_monotonic = all(
            max(left) < min(right)
            for left, right in zip(root_groups, root_groups[1:])
            if left and right
        )
        coverage_complete = bool(selected) and not missing_child_indices and root_union == parent_root_set
        coverage_complete = coverage_complete and roots_non_overlapping and roots_monotonic and not time_conflict_count
        return {
            "segments": selected,
            "mode": "source_root_l0_provenance",
            "parent_root_l0_segment_indices": parent_roots,
            "child_root_l0_segment_indices": sorted(root_union),
            "excluded_by_provenance_count": int(excluded),
            "missing_child_indices": missing_child_indices,
            "coverage_complete": bool(coverage_complete),
            "roots_non_overlapping": bool(roots_non_overlapping),
            "roots_monotonic": bool(roots_monotonic),
            "time_conflict_count": int(time_conflict_count),
            "time_fallback_used": False,
        }

    parent_start = parse_dt(parent.get("t1"))
    parent_end = parse_dt(parent.get("t2"))
    if parent_start is None or parent_end is None:
        return {
            "segments": [],
            "mode": "time_containment_fallback",
            "parent_root_l0_segment_indices": [],
            "child_root_l0_segment_indices": [],
            "excluded_by_provenance_count": 0,
            "missing_child_indices": [],
            "coverage_complete": False,
            "roots_non_overlapping": True,
            "roots_monotonic": True,
            "time_conflict_count": 0,
            "time_fallback_used": True,
        }
    lo, hi = min(parent_start, parent_end), max(parent_start, parent_end)
    selected: list[dict[str, Any]] = []
    for raw in children:
        child = dict(raw)
        c_start = parse_dt(child.get("t1"))
        c_end = parse_dt(child.get("t2"))
        if c_start is None or c_end is None:
            continue
        if min(c_start, c_end) >= lo and max(c_start, c_end) <= hi:
            selected.append(child)
    return {
        "segments": selected,
        "mode": "time_containment_fallback",
        "parent_root_l0_segment_indices": [],
        "child_root_l0_segment_indices": sorted(
            {idx for child in selected for idx in _root_l0_indices(child)}
        ),
        "excluded_by_provenance_count": 0,
        "missing_child_indices": [],
        "coverage_complete": False,
        "roots_non_overlapping": True,
        "roots_monotonic": True,
        "time_conflict_count": 0,
        "time_fallback_used": True,
    }


def child_segments_inside_parent(children: Sequence[Mapping[str, Any]], parent: Mapping[str, Any]) -> list[dict[str, Any]]:
    return list(select_child_segments_inside_parent(children, parent)["segments"])


def latest_row_time(klines: Sequence[Mapping[str, Any]]) -> datetime | None:
    for raw in reversed(klines):
        dt = parse_dt(dict(raw).get("time"))
        if dt is not None:
            return dt
    return None


def select_klines_for_recent_segments(
    klines: Sequence[Mapping[str, Any]],
    segments: Sequence[Mapping[str, Any]],
    *,
    warmup_bars: int = 3000,
) -> list[Mapping[str, Any]]:
    """Select only the recent kline window needed by live BSP MACD metrics."""
    if not klines or not segments:
        return list(klines)

    starts: list[datetime] = []
    ends: list[datetime] = []
    for segment in segments:
        t1 = parse_dt(dict(segment).get("t1"))
        t2 = parse_dt(dict(segment).get("t2"))
        if t1 is None or t2 is None:
            continue
        starts.append(min(t1, t2))
        ends.append(max(t1, t2))

    if not starts or not ends:
        return list(klines)

    window_start = min(starts)
    window_end = max(ends)
    first_idx = 0
    last_idx = len(klines) - 1
    for idx in range(len(klines) - 1, -1, -1):
        row_dt = parse_dt(dict(klines[idx]).get("time"))
        if row_dt is not None and row_dt <= window_end:
            last_idx = idx
            break

    # Live BSP only needs recent windows.  The old forward scan parsed hundreds
    # of thousands of historical kline timestamps before reaching recent L2/L1
    # segments.  Walk backwards from the selected end instead.
    for idx in range(last_idx, -1, -1):
        row_dt = parse_dt(dict(klines[idx]).get("time"))
        if row_dt is not None and row_dt < window_start:
            first_idx = idx + 1
            break

    left = max(0, first_idx - max(0, int(warmup_bars)))
    right = min(len(klines), last_idx + 1)
    if left >= right:
        return list(klines)
    return list(klines[left:right])


def is_live_signal_fresh(time_text: str, latest_dt: datetime | None, expire_minutes: int) -> bool:
    event_dt = parse_dt(time_text)
    if event_dt is None or latest_dt is None:
        return False
    age_seconds = abs((latest_dt - event_dt).total_seconds())
    return age_seconds <= max(0, int(expire_minutes)) * 60
