from __future__ import annotations

from typing import Any, Mapping, Sequence

from .refinement_boundary_snap import (
    _boundary_snap_guard_passed,
    _ranked_extreme_boundary_candidates,
)
from .refinement_projections import _rebuild_group_for_range
from .refinement_stage1 import _build_upgrade_review_for_groups
from .refinement_utils import _int, _is_overlap_related_reason


def _group_overlap_complexity(
    *,
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[int, int, int]:
    review = _build_upgrade_review_for_groups(
        groups=[group],
        seg_by_idx=seg_by_idx,
        min_segment_count=1,
    )
    candidate = next(iter(review.get("review_candidates") or []), None)
    if candidate is None:
        return 0, 0, 0
    overlap_center_count = _int(candidate.get("overlap_center_count"))
    full_overlap_chain_length = _int(candidate.get("full_overlap_chain_length"))
    overlap_centers = list(candidate.get("overlap_centers") or [])
    max_center_segment_count = max((_int(item.get("segment_count")) for item in overlap_centers), default=0)
    return overlap_center_count, full_overlap_chain_length, max_center_segment_count


def _snap_group_boundaries_to_extremes(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    snap_window: int,
    guard_enabled: bool,
    guard_overlap_mode: str,
    guard_max_center_segment_count: int,
    guard_chain_growth_guard: bool,
) -> tuple[list[dict[str, Any]], int]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    if len(ordered) <= 1:
        return ordered, 0
    snapped_count = 0
    for pos in range(len(ordered) - 1):
        left = dict(ordered[pos])
        right = dict(ordered[pos + 1])
        left_reason = left.get("stage2_completion_reason")
        right_reason = right.get("stage2_completion_reason")
        effective_snap_window = max(1, int(snap_window))
        if (
            _is_overlap_related_reason(left_reason)
            or _is_overlap_related_reason(right_reason)
            or str(left.get("stage2_case") or "").strip().lower() == "has_center_without_gt9"
            or str(right.get("stage2_case") or "").strip().lower() == "has_center_without_gt9"
        ):
            effective_snap_window += 1
        candidate_boundaries = _ranked_extreme_boundary_candidates(
            left_group=left,
            right_group=right,
            seg_by_idx=seg_by_idx,
            snap_window=effective_snap_window,
        )
        if not candidate_boundaries:
            continue
        if int(candidate_boundaries[0]) == _int(left.get("end_seg_idx")):
            continue
        selected_boundary: int | None = None
        selected_rebuilt_left: dict[str, Any] | None = None
        selected_rebuilt_right: dict[str, Any] | None = None
        if not bool(guard_enabled):
            selected_boundary = int(candidate_boundaries[0])
        else:
            left_before = _group_overlap_complexity(group=left, seg_by_idx=seg_by_idx)
            right_before = _group_overlap_complexity(group=right, seg_by_idx=seg_by_idx)
            for candidate_boundary in candidate_boundaries:
                if int(candidate_boundary) == _int(left.get("end_seg_idx")):
                    continue
                rebuilt_left = _rebuild_group_for_range(
                    base_group=left,
                    start_seg_idx=_int(left.get("start_seg_idx")),
                    end_seg_idx=int(candidate_boundary),
                    seg_by_idx=seg_by_idx,
                )
                rebuilt_right = _rebuild_group_for_range(
                    base_group=right,
                    start_seg_idx=int(candidate_boundary) + 1,
                    end_seg_idx=_int(right.get("end_seg_idx")),
                    seg_by_idx=seg_by_idx,
                )
                if rebuilt_left is None or rebuilt_right is None:
                    continue
                left_after = _group_overlap_complexity(group=rebuilt_left, seg_by_idx=seg_by_idx)
                right_after = _group_overlap_complexity(group=rebuilt_right, seg_by_idx=seg_by_idx)
                if not _boundary_snap_guard_passed(
                    left_before=left_before,
                    right_before=right_before,
                    left_after=left_after,
                    right_after=right_after,
                    overlap_mode=guard_overlap_mode,
                    max_center_segment_count=guard_max_center_segment_count,
                    chain_growth_guard=guard_chain_growth_guard,
                ):
                    continue
                selected_boundary = int(candidate_boundary)
                selected_rebuilt_left = dict(rebuilt_left)
                selected_rebuilt_right = dict(rebuilt_right)
                break
        if selected_boundary is None:
            continue
        if selected_boundary == _int(left.get("end_seg_idx")):
            continue
        if selected_rebuilt_left is None or selected_rebuilt_right is None:
            rebuilt_left = _rebuild_group_for_range(
                base_group=left,
                start_seg_idx=_int(left.get("start_seg_idx")),
                end_seg_idx=int(selected_boundary),
                seg_by_idx=seg_by_idx,
            )
            rebuilt_right = _rebuild_group_for_range(
                base_group=right,
                start_seg_idx=int(selected_boundary) + 1,
                end_seg_idx=_int(right.get("end_seg_idx")),
                seg_by_idx=seg_by_idx,
            )
            if rebuilt_left is None or rebuilt_right is None:
                continue
            selected_rebuilt_left = dict(rebuilt_left)
            selected_rebuilt_right = dict(rebuilt_right)
        rebuilt_left = dict(selected_rebuilt_left)
        rebuilt_right = dict(selected_rebuilt_right)
        rebuilt_left["stage2_completion_reason"] = "post_snap_boundary_extreme"
        rebuilt_right["stage2_completion_reason"] = "post_snap_boundary_extreme"
        rebuilt_left["post_boundary_snap"] = True
        rebuilt_right["post_boundary_snap"] = True
        ordered[pos] = rebuilt_left
        ordered[pos + 1] = rebuilt_right
        snapped_count += 1
    return ordered, snapped_count


