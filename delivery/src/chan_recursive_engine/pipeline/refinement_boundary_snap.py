from __future__ import annotations

from typing import Any, Mapping

from .refinement_utils import _float, _int, _segment_direction


def _boundary_pivot_value(
    *,
    left_seg: Mapping[str, Any],
    right_seg: Mapping[str, Any],
    left_direction: str,
    right_direction: str,
) -> float | None:
    left_high = max(_float(left_seg.get("high")), _float(left_seg.get("p1")), _float(left_seg.get("p2")))
    right_high = max(_float(right_seg.get("high")), _float(right_seg.get("p1")), _float(right_seg.get("p2")))
    left_low = min(_float(left_seg.get("low")), _float(left_seg.get("p1")), _float(left_seg.get("p2")))
    right_low = min(_float(right_seg.get("low")), _float(right_seg.get("p1")), _float(right_seg.get("p2")))
    if left_direction == "up" and right_direction == "down":
        return float(max(left_high, right_high))
    if left_direction == "down" and right_direction == "up":
        return float(min(left_low, right_low))
    return None

def _ranked_extreme_boundary_candidates(
    *,
    left_group: Mapping[str, Any],
    right_group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    snap_window: int,
) -> list[int]:
    left_start = _int(left_group.get("start_seg_idx"))
    left_end = _int(left_group.get("end_seg_idx"))
    right_start = _int(right_group.get("start_seg_idx"))
    right_end = _int(right_group.get("end_seg_idx"))
    if left_end + 1 != right_start:
        return []
    left_count = max(_int(left_group.get("segment_count")), left_end - left_start + 1)
    right_count = max(_int(right_group.get("segment_count")), right_end - right_start + 1)
    left_min = 3 if left_count >= 3 else 1
    right_min = 3 if right_count >= 3 else 1
    lower = max(left_start + left_min - 1, left_end - max(1, int(snap_window)))
    upper = min(right_end - right_min, left_end + max(1, int(snap_window)))
    if upper < lower:
        return []

    left_direction = str(left_group.get("direction") or "").strip().lower()
    right_direction = str(right_group.get("direction") or "").strip().lower()
    if left_direction not in {"up", "down"} or right_direction not in {"up", "down"} or left_direction == right_direction:
        return []
    left_anchor_seg = seg_by_idx.get(int(left_start))
    stable_left_direction = _segment_direction(left_anchor_seg or {}, left_direction)

    scored_candidates: list[tuple[int, float, int, int]] = []
    for boundary in range(int(lower), int(upper) + 1):
        left_seg = seg_by_idx.get(int(boundary))
        right_seg = seg_by_idx.get(int(boundary) + 1)
        if left_seg is None or right_seg is None:
            continue
        candidate_right_direction = _segment_direction(right_seg, right_direction)
        if candidate_right_direction == stable_left_direction:
            continue
        pivot = _boundary_pivot_value(
            left_seg=left_seg,
            right_seg=right_seg,
            left_direction=left_direction,
            right_direction=right_direction,
        )
        if pivot is None:
            continue
        left_high = max(_float(left_seg.get("high")), _float(left_seg.get("p1")), _float(left_seg.get("p2")))
        right_high = max(_float(right_seg.get("high")), _float(right_seg.get("p1")), _float(right_seg.get("p2")))
        left_low = min(_float(left_seg.get("low")), _float(left_seg.get("p1")), _float(left_seg.get("p2")))
        right_low = min(_float(right_seg.get("low")), _float(right_seg.get("p1")), _float(right_seg.get("p2")))
        pivot_side_match = (
            1
            if (left_direction == "up" and right_direction == "down" and left_high >= right_high)
            or (left_direction == "down" and right_direction == "up" and left_low <= right_low)
            else 0
        )
        scored_candidates.append(
            (
                int(boundary),
                float(pivot),
                int(pivot_side_match),
                abs(int(boundary) - int(left_end)),
            )
        )
    if not scored_candidates:
        return []
    if left_direction == "up" and right_direction == "down":
        ranked = sorted(scored_candidates, key=lambda item: (-item[1], -item[2], item[3], item[0]))
    else:
        ranked = sorted(scored_candidates, key=lambda item: (item[1], -item[2], item[3], item[0]))
    return [int(item[0]) for item in ranked]

def _select_extreme_boundary(
    *,
    left_group: Mapping[str, Any],
    right_group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    snap_window: int,
) -> int | None:
    candidates = _ranked_extreme_boundary_candidates(
        left_group=left_group,
        right_group=right_group,
        seg_by_idx=seg_by_idx,
        snap_window=snap_window,
    )
    if not candidates:
        return None
    return int(candidates[0])

def _boundary_snap_guard_passed(
    *,
    left_before: tuple[int, int, int],
    right_before: tuple[int, int, int],
    left_after: tuple[int, int, int],
    right_after: tuple[int, int, int],
    overlap_mode: str,
    max_center_segment_count: int,
    chain_growth_guard: bool,
) -> bool:
    normalized_mode = str(overlap_mode or "").strip().lower()
    if normalized_mode == "zero":
        overlap_ok = left_after[0] == 0 and right_after[0] == 0
    else:
        overlap_ok = left_after[0] <= left_before[0] and right_after[0] <= right_before[0]
    if not overlap_ok:
        return False
    if bool(chain_growth_guard) and (left_after[1] > left_before[1] or right_after[1] > right_before[1]):
        return False
    cap = max(int(max_center_segment_count), 1)
    if left_after[2] > cap or right_after[2] > cap:
        return False
    return True
