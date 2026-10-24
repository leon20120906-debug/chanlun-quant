from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from .refinement_projections import _rebuild_group_for_range
from .refinement_utils import (
    SINGLETON_NEXT_EXTREME_MAX_CONSUMED_GROUPS,
    SINGLETON_ORIGINAL_EXTREME_REBALANCE_REASON,
    SINGLETON_WINDOW_DIRECTIONAL_EXTREME_REBALANCE_REASON,
    _direction_sequence_is_valid,
    _directional_extreme_segment_candidates,
    _directional_extreme_value_for_range,
    _int,
    _projection_chain_label_base,
    _segment_direction,
    _source_labels_from_groups,
    _valid_odd_trend_segment_count,
)


ComplexGroupCounter = Callable[
    [Sequence[Mapping[str, Any]], Mapping[int, Mapping[str, Any]], int],
    int,
]


def _singleton_original_extreme_remains_group_extreme(
    *,
    singleton_extreme: float,
    start_seg_idx: int,
    end_seg_idx: int,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    direction: str,
) -> bool:
    range_extreme = _directional_extreme_value_for_range(
        start_seg_idx=int(start_seg_idx),
        end_seg_idx=int(end_seg_idx),
        seg_by_idx=seg_by_idx,
        direction=direction,
    )
    if range_extreme is None:
        return False
    if str(direction).strip().lower() == "down":
        return float(singleton_extreme) <= float(range_extreme)
    return float(singleton_extreme) >= float(range_extreme)

def _iter_singleton_next_rebalance_windows(
    *,
    ordered_groups: Sequence[Mapping[str, Any]],
    cursor: int,
    singleton_end: int,
) -> list[tuple[list[dict[str, Any]], int]]:
    windows: list[tuple[list[dict[str, Any]], int]] = []
    consumed_groups: list[dict[str, Any]] = [dict(ordered_groups[int(cursor)])]
    window_end = int(singleton_end)
    max_following_index = min(
        len(ordered_groups),
        int(cursor) + 1 + int(SINGLETON_NEXT_EXTREME_MAX_CONSUMED_GROUPS),
    )
    for lookahead_index in range(int(cursor) + 1, max_following_index):
        candidate_group = dict(ordered_groups[lookahead_index])
        candidate_start = _int(candidate_group.get("start_seg_idx"))
        candidate_end = _int(candidate_group.get("end_seg_idx"))
        if int(window_end) + 1 != int(candidate_start):
            break
        consumed_groups.append(candidate_group)
        window_end = int(candidate_end)
        if int(window_end) - int(_int(ordered_groups[int(cursor)].get("start_seg_idx"))) + 1 < 6:
            continue
        windows.append(([dict(group) for group in consumed_groups], int(window_end)))
    return windows

def _singleton_next_rebalance_boundary_candidates(
    *,
    singleton: Mapping[str, Any],
    next_group: Mapping[str, Any],
    singleton_extreme: float,
    window_end: int,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[tuple[int, float, str]]:
    singleton_dir = str(singleton.get("direction") or "").strip().lower()
    singleton_start = _int(singleton.get("start_seg_idx"))
    next_start = _int(next_group.get("start_seg_idx"))
    candidates: list[tuple[int, float, str]] = []

    original_extreme_boundary = int(singleton_start) + 2
    if (
        original_extreme_boundary <= int(window_end)
        and _singleton_original_extreme_remains_group_extreme(
            singleton_extreme=float(singleton_extreme),
            start_seg_idx=int(singleton_start),
            end_seg_idx=int(original_extreme_boundary),
            seg_by_idx=seg_by_idx,
            direction=singleton_dir,
        )
    ):
        candidates.append(
            (
                int(original_extreme_boundary),
                float(singleton_extreme),
                SINGLETON_ORIGINAL_EXTREME_REBALANCE_REASON,
            )
        )

    window_group = _rebuild_group_for_range(
        base_group=next_group,
        start_seg_idx=int(next_start),
        end_seg_idx=int(window_end),
        seg_by_idx=seg_by_idx,
    )
    if window_group is None:
        return candidates

    for extreme_seg_idx, extreme_value in _directional_extreme_segment_candidates(
        group=window_group,
        seg_by_idx=seg_by_idx,
        direction=singleton_dir,
    ):
        candidates.append(
            (
                int(extreme_seg_idx),
                float(extreme_value),
                SINGLETON_WINDOW_DIRECTIONAL_EXTREME_REBALANCE_REASON,
            )
        )
    return candidates

def _singleton_rebalance_complex_budget_allows(
    *,
    singleton: Mapping[str, Any],
    consumed_groups: Sequence[Mapping[str, Any]],
    candidate_groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    complex_group_counter: ComplexGroupCounter,
) -> tuple[bool, int, int]:
    baseline_complex_group_count = complex_group_counter(
        [dict(group) for group in consumed_groups],
        seg_by_idx,
        min_segment_count,
    )
    candidate_complex_group_count = complex_group_counter(
        [dict(group) for group in candidate_groups],
        seg_by_idx,
        min_segment_count,
    )
    singleton_reason = str(singleton.get("stage2_completion_reason") or "").strip()
    if singleton_reason == "no_split_passthrough":
        return (
            int(candidate_complex_group_count) <= int(baseline_complex_group_count),
            int(baseline_complex_group_count),
            int(candidate_complex_group_count),
        )
    return (
        int(candidate_complex_group_count) == 0,
        int(baseline_complex_group_count),
        int(candidate_complex_group_count),
    )

def _build_singleton_next_extreme_rebalance_candidate(
    *,
    singleton: Mapping[str, Any],
    next_group: Mapping[str, Any],
    consumed_groups: Sequence[Mapping[str, Any]],
    previous_group: Mapping[str, Any] | None,
    following_group: Mapping[str, Any] | None,
    singleton_extreme: float,
    boundary_seg_idx: int,
    window_end: int,
    extreme_value: float,
    rule: str,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    complex_group_counter: ComplexGroupCounter,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    singleton_dir = str(singleton.get("direction") or "").strip().lower()
    next_dir = str(next_group.get("direction") or "").strip().lower()
    singleton_start = _int(singleton.get("start_seg_idx"))
    singleton_end = _int(singleton.get("end_seg_idx"))
    next_start = _int(next_group.get("start_seg_idx"))
    next_end = _int(next_group.get("end_seg_idx"))
    left_count = int(boundary_seg_idx) - int(singleton_start) + 1
    right_count = int(window_end) - int(boundary_seg_idx)
    if not (
        _valid_odd_trend_segment_count(left_count)
        and _valid_odd_trend_segment_count(right_count)
    ):
        return None

    rebuilt_left = _rebuild_group_for_range(
        base_group=singleton,
        start_seg_idx=singleton_start,
        end_seg_idx=int(boundary_seg_idx),
        seg_by_idx=seg_by_idx,
    )
    rebuilt_right = _rebuild_group_for_range(
        base_group=next_group,
        start_seg_idx=int(boundary_seg_idx) + 1,
        end_seg_idx=window_end,
        seg_by_idx=seg_by_idx,
    )
    if rebuilt_left is None or rebuilt_right is None:
        return None

    parent_labels = _source_labels_from_groups(consumed_groups)
    left_label_base = _projection_chain_label_base(singleton)
    right_label_base = _projection_chain_label_base(next_group)
    rebuilt_left["label"] = f"{left_label_base}_SNX_{singleton_start}_{int(boundary_seg_idx)}_L"
    rebuilt_right["label"] = f"{right_label_base}_SNX_{int(boundary_seg_idx) + 1}_{window_end}_R"
    rebuilt_left["direction"] = singleton_dir
    rebuilt_right["direction"] = _segment_direction(
        seg_by_idx.get(int(boundary_seg_idx) + 1) or {},
        str(rebuilt_right.get("direction") or next_dir),
    )
    rebuilt_left["source_labels"] = parent_labels
    rebuilt_right["source_labels"] = parent_labels
    rebuilt_left["stage2_completion_reason"] = "singleton_next_extreme_rebalance"
    rebuilt_right["stage2_completion_reason"] = "singleton_next_extreme_rebalance"
    rebuilt_left["singleton_next_extreme_rebalance"] = True
    rebuilt_right["singleton_next_extreme_rebalance"] = True
    rebuilt_left["singleton_next_extreme_role"] = "expanded_singleton"
    rebuilt_right["singleton_next_extreme_role"] = "remaining_next_group"

    sequence_for_check = [
        *([previous_group] if previous_group is not None else []),
        rebuilt_left,
        rebuilt_right,
        *([following_group] if following_group is not None else []),
    ]
    if not _direction_sequence_is_valid(groups=sequence_for_check):
        return None

    budget_ok, baseline_complex_group_count, candidate_complex_group_count = (
        _singleton_rebalance_complex_budget_allows(
            singleton=singleton,
            consumed_groups=consumed_groups,
            candidate_groups=[rebuilt_left, rebuilt_right],
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
                complex_group_counter=complex_group_counter,
        )
    )
    if not budget_ok:
        return None

    return (
        rebuilt_left,
        rebuilt_right,
        {
            "singleton_label": str(singleton.get("label") or ""),
            "next_label": str(next_group.get("label") or ""),
            "window_group_labels": [str(group.get("label") or "") for group in consumed_groups],
            "left_label": str(rebuilt_left.get("label") or ""),
            "right_label": str(rebuilt_right.get("label") or ""),
            "direction": singleton_dir,
            "next_direction": next_dir,
            "singleton_start_seg_idx": int(singleton_start),
            "singleton_end_seg_idx": int(singleton_end),
            "next_start_seg_idx": int(next_start),
            "next_end_seg_idx": int(next_end),
            "window_end_seg_idx": int(window_end),
            "extreme_seg_idx": int(boundary_seg_idx),
            "extreme_value": float(extreme_value),
            "singleton_extreme_value": float(singleton_extreme),
            "left_segment_count": int(left_count),
            "right_segment_count": int(right_count),
            "baseline_complex_group_count": int(baseline_complex_group_count),
            "candidate_complex_group_count": int(candidate_complex_group_count),
            "consumed_group_count": int(len(consumed_groups)),
            "lookahead_group_count": int(len(consumed_groups) - 1),
            "rule": str(rule),
        },
    )
