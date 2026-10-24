from __future__ import annotations

from itertools import combinations
from typing import Any, Mapping, Sequence

from .refinement_projections import _rebuild_group_for_range, _segment_p2_points_for_span
from .refinement_utils import (
    _center_segment_index_set,
    _has_center_full_overlap,
    _int,
)


def _find_first_independent_overlapping_center_pair(
    centers: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    ordered = sorted(
        [dict(center) for center in centers],
        key=lambda item: (
            _int(item.get("start_seg_idx"), _int(item.get("core_start_seg_idx"))),
            _int(item.get("end_seg_idx"), _int(item.get("core_end_seg_idx"))),
        ),
    )
    for left, right in combinations(ordered, 2):
        if not _center_segment_index_set(left).isdisjoint(_center_segment_index_set(right)):
            continue
        if _has_center_full_overlap(left, right):
            return left, right
    return None

def _center_pair_segment_span(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
) -> tuple[int, int] | None:
    indices = sorted(_center_segment_index_set(left) | _center_segment_index_set(right))
    if not indices:
        return None
    return int(indices[0]), int(indices[-1])

def _largest_center_segment_span(
    centers: Sequence[Mapping[str, Any]],
) -> tuple[tuple[int, int], dict[str, Any]] | None:
    best: tuple[int, int, int, dict[str, Any]] | None = None
    for raw_center in centers:
        center = dict(raw_center)
        indices = sorted(_center_segment_index_set(center))
        if not indices:
            continue
        start_seg_idx = int(indices[0])
        end_seg_idx = int(indices[-1])
        segment_count = max(_int(center.get("segment_count")), len(indices))
        score = (int(segment_count), int(end_seg_idx - start_seg_idx), -int(start_seg_idx))
        if best is None or score > (best[0], best[1], best[2]):
            best = (int(segment_count), int(end_seg_idx - start_seg_idx), -int(start_seg_idx), center)
    if best is None:
        return None
    center = dict(best[3])
    indices = sorted(_center_segment_index_set(center))
    return (int(indices[0]), int(indices[-1])), center

def _select_same_direction_overlap_repair_boundaries(
    *,
    direction: str,
    merged_group: Mapping[str, Any],
    centers: Sequence[Mapping[str, Any]],
    matched_rule_ids: set[str],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    center_pair = _find_first_independent_overlapping_center_pair(centers)
    center_selection_rule = ""
    selected_centers: list[dict[str, Any]] = []
    if center_pair is not None:
        center_span = _center_pair_segment_span(center_pair[0], center_pair[1])
        if center_span is None:
            return None
        center_selection_rule = "S2_any_two_center_overlap"
        selected_centers = [dict(center_pair[0]), dict(center_pair[1])]
    elif "S1_large_expanded_center" in matched_rule_ids:
        largest = _largest_center_segment_span(centers)
        if largest is None:
            return None
        center_span, selected_center = largest
        center_selection_rule = "S1_large_expanded_center"
        selected_centers = [dict(selected_center)]
    else:
        return None

    merged_start = _int(merged_group.get("start_seg_idx"))
    merged_end = _int(merged_group.get("end_seg_idx"))
    span_start = max(int(center_span[0]), merged_start)
    span_end = min(int(center_span[1]), merged_end)
    if span_end <= span_start:
        return None

    points = _segment_p2_points_for_span(
        start_seg_idx=span_start,
        end_seg_idx=span_end,
        seg_by_idx=seg_by_idx,
    )
    if len(points) < 2:
        return None

    normalized_direction = str(direction or "").strip().lower()
    best_pair: tuple[dict[str, Any], dict[str, Any]] | None = None
    best_gain = float("-inf")
    best_span = -1
    if normalized_direction == "down":
        best_low = dict(points[0])
        for point in points[1:]:
            gain = float(point["price"]) - float(best_low["price"])
            span = _int(point["anchor_seg_idx"]) - _int(best_low["anchor_seg_idx"])
            if gain > best_gain or (gain == best_gain and span > best_span):
                best_pair = (dict(best_low), dict(point))
                best_gain = float(gain)
                best_span = int(span)
            if float(point["price"]) < float(best_low["price"]):
                best_low = dict(point)
    elif normalized_direction == "up":
        best_high = dict(points[0])
        for point in points[1:]:
            gain = float(best_high["price"]) - float(point["price"])
            span = _int(point["anchor_seg_idx"]) - _int(best_high["anchor_seg_idx"])
            if gain > best_gain or (gain == best_gain and span > best_span):
                best_pair = (dict(best_high), dict(point))
                best_gain = float(gain)
                best_span = int(span)
            if float(point["price"]) > float(best_high["price"]):
                best_high = dict(point)
    else:
        return None

    if best_pair is None or best_gain <= 0:
        return None
    first_point, second_point = best_pair
    first_boundary = _int(first_point.get("anchor_seg_idx"))
    second_boundary = _int(second_point.get("anchor_seg_idx"))
    if not (merged_start <= first_boundary < second_boundary < merged_end):
        return None
    return {
        "first_boundary": int(first_boundary),
        "second_boundary": int(second_boundary),
        "first_anchor": dict(first_point),
        "second_anchor": dict(second_point),
        "selected_centers": selected_centers,
        "center_selection_rule": str(center_selection_rule),
        "center_span": [int(span_start), int(span_end)],
        "anchor_gain": float(best_gain),
    }

def _build_same_direction_overlap_repair_group(
    *,
    base_group: Mapping[str, Any],
    label: str,
    direction: str,
    start_seg_idx: int,
    end_seg_idx: int,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    parent_labels: Sequence[str],
    role: str,
) -> dict[str, Any] | None:
    group = _rebuild_group_for_range(
        base_group=base_group,
        start_seg_idx=int(start_seg_idx),
        end_seg_idx=int(end_seg_idx),
        seg_by_idx=seg_by_idx,
    )
    if group is None:
        return None
    group["label"] = str(label)
    group["direction"] = str(direction).strip().lower()
    group["source_labels"] = list(dict.fromkeys([str(item) for item in parent_labels if str(item)]))
    group["stage2_completion_reason"] = "same_direction_overlap_repair"
    group["same_direction_overlap_repair"] = True
    group["same_direction_overlap_repair_role"] = str(role)
    group["same_direction_overlap_repair_parent_labels"] = list(
        dict.fromkeys([str(item) for item in parent_labels if str(item)])
    )
    return group
