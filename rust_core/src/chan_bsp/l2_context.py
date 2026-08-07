"""L2 Chan-structure context for the L1 trading system.

The L2 trend regime comes from relationships between completed official L2
centers.  The containing L2 segment direction is deliberately kept separate:
it describes the current phase, not the trend itself.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence


def _rows(payload: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get(key) or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx"))
    except (TypeError, ValueError):
        return -1


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        return [int(value) for value in (row.get("source_root_l0_segment_indices") or [])]
    except (TypeError, ValueError):
        return []


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _confirmed_segment(row: Mapping[str, Any], cutoff: int) -> bool:
    roots = _roots(row)
    return bool(
        row.get("is_sure") is True
        and str(row.get("unit_type") or "").lower() != "boundary_pending"
        and roots
        and max(roots) <= int(cutoff)
    )


def _confirmed_center(
    center: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    cutoff: int,
) -> bool:
    try:
        indices = [int(value) for value in (center.get("segment_indices") or [])]
        start_idx = int(center.get("start_seg_idx"))
        end_idx = int(center.get("end_seg_idx"))
        zd, zg = float(center.get("zd")), float(center.get("zg"))
    except (TypeError, ValueError):
        return False
    if (
        len(indices) < 3
        or indices != list(range(indices[0], indices[-1] + 1))
        or indices[0] != start_idx
        or indices[-1] != end_idx
        or zd > zg
    ):
        return False
    members = [segment_by_idx.get(index) for index in indices]
    if any(member is None or not _confirmed_segment(member, cutoff) for member in members):
        return False
    directions = [_direction(member or {}) for member in members]
    return bool(
        all(direction in {"up", "down"} for direction in directions)
        and all(left != right for left, right in zip(directions, directions[1:]))
    )


def _center_relation(previous: Mapping[str, Any], current: Mapping[str, Any]) -> str:
    try:
        previous_zd, previous_zg = float(previous["zd"]), float(previous["zg"])
        current_zd, current_zg = float(current["zd"]), float(current["zg"])
    except (KeyError, TypeError, ValueError):
        return ""
    if current_zd > previous_zg:
        return "up"
    if current_zg < previous_zd:
        return "down"
    return "overlap"


def _containing_segment(
    rows: Sequence[Mapping[str, Any]], event_roots: set[int], cutoff: int
) -> Mapping[str, Any] | None:
    containing = [
        row
        for row in rows
        if event_roots
        and _roots(row)
        and max(_roots(row)) <= int(cutoff)
        and event_roots.issubset(set(_roots(row)))
    ]
    return min(containing, key=lambda row: len(_roots(row))) if containing else None


def _latest_center_group(centers: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for position, raw in enumerate(centers):
        center = dict(raw)
        parent = center.get("parent_trend_id")
        key = ("parent", str(parent)) if parent is not None else ("singleton", str(position))
        groups.setdefault(key, []).append(center)
    normalized = [
        sorted(group, key=lambda center: int(center.get("start_seg_idx") or -1))
        for group in groups.values()
    ]
    return max(
        normalized,
        key=lambda group: (int(group[-1].get("end_seg_idx") or -1), len(group)),
        default=[],
    )


def classify_l2_context(
    *,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    critical_root_l0_indices: Sequence[int],
    as_of_root_l0_idx: int,
    side: str,
    event_price: float | int | None = None,
) -> dict[str, Any]:
    """Return center-defined L2 regime plus segment-defined current phase."""
    segments = sorted(_rows(levels.get("L2"), "segments"), key=_idx)
    segment_by_idx = {_idx(row): row for row in segments}
    centers = [
        center
        for center in _rows(centers_by_level.get("L2"), "centers")
        if _confirmed_center(center, segment_by_idx, int(as_of_root_l0_idx))
    ]
    group = _latest_center_group(centers)
    relation = _center_relation(group[-2], group[-1]) if len(group) >= 2 else ""
    if relation == "up":
        trend_state, trend_direction = "UP_TREND", "up"
        trend_basis = "two_same_parent_non_overlapping_confirmed_centers"
    elif relation == "down":
        trend_state, trend_direction = "DOWN_TREND", "down"
        trend_basis = "two_same_parent_non_overlapping_confirmed_centers"
    elif group:
        trend_state, trend_direction = "CONSOLIDATION", ""
        trend_basis = "one_or_overlapping_confirmed_centers"
    else:
        trend_state, trend_direction = "UNCONFIRMED", ""
        trend_basis = "no_confirmed_official_l2_center"

    roots = {int(root) for root in critical_root_l0_indices}
    current = _containing_segment(segments, roots, int(as_of_root_l0_idx))
    current_direction = _direction(current or {})
    if trend_state == "UP_TREND":
        phase = "ADVANCE" if current_direction == "up" else "PULLBACK" if current_direction == "down" else "UNKNOWN"
    elif trend_state == "DOWN_TREND":
        phase = "DECLINE" if current_direction == "down" else "REBOUND" if current_direction == "up" else "UNKNOWN"
    elif trend_state == "CONSOLIDATION":
        phase = "OSCILLATION_UP" if current_direction == "up" else "OSCILLATION_DOWN" if current_direction == "down" else "UNKNOWN"
    else:
        phase = "UNKNOWN"

    expected_direction = "up" if str(side).lower() == "buy" else "down"
    relation_to_signal = (
        "aligned" if trend_direction == expected_direction
        else "opposed" if trend_direction in {"up", "down"}
        else "neutral"
    )
    latest = group[-1] if group else None
    position = "UNKNOWN"
    if latest is not None and event_price is not None:
        price, zd, zg = float(event_price), float(latest["zd"]), float(latest["zg"])
        position = "ABOVE_CENTER" if price > zg else "BELOW_CENTER" if price < zd else "INSIDE_CENTER"
    trend_adjustment = 15 if relation_to_signal == "aligned" else -15 if relation_to_signal == "opposed" else 0
    phase_adjustment = 5 if relation_to_signal == "aligned" and phase in {"PULLBACK", "REBOUND"} else 0
    pair = group[-2:] if len(group) >= 2 else group
    return {
        "level": "L2",
        "trend_state": trend_state,
        "trend_direction": trend_direction,
        "trend_basis": trend_basis,
        "confirmed_center_count": len(group),
        "reference_center_ids": [center.get("center_id", center.get("center_idx")) for center in pair],
        "reference_center_bounds": [
            {"zd": float(center["zd"]), "zg": float(center["zg"])} for center in pair
        ],
        "current_segment_idx": current.get("idx") if current is not None else None,
        "current_segment_direction": current_direction,
        "current_segment_root_l0_range": [min(_roots(current)), max(_roots(current))] if current is not None and _roots(current) else [],
        "phase": phase,
        "position_to_last_center": position,
        "relation_to_signal": relation_to_signal,
        "trend_risk_weight": 15,
        "phase_risk_weight": 5,
        "trend_adjustment": trend_adjustment,
        "phase_adjustment": phase_adjustment,
    }


__all__ = ["classify_l2_context"]
