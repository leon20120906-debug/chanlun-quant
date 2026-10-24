from __future__ import annotations

from typing import Any, Mapping, Sequence

from .refinement_singleton_rebalance import (
    _build_singleton_next_extreme_rebalance_candidate as _build_singleton_next_extreme_rebalance_candidate_impl,
    _iter_singleton_next_rebalance_windows,
    _singleton_next_rebalance_boundary_candidates,
    _singleton_rebalance_complex_budget_allows as _singleton_rebalance_complex_budget_allows_impl,
)
from .refinement_stage1 import _summarize_group_complexity_for_groups
from .refinement_utils import _int, _same_direction_extreme_value


def _complex_group_count_for_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> int:
    complex_groups, _ = _summarize_group_complexity_for_groups(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    return int(len(complex_groups))


def _singleton_rebalance_complex_budget_allows(
    *,
    singleton: Mapping[str, Any],
    consumed_groups: Sequence[Mapping[str, Any]],
    candidate_groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[bool, int, int]:
    return _singleton_rebalance_complex_budget_allows_impl(
        singleton=singleton,
        consumed_groups=consumed_groups,
        candidate_groups=candidate_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        complex_group_counter=lambda candidate_groups_, seg_by_idx_, min_segment_count_: _complex_group_count_for_groups(
            groups=candidate_groups_,
            seg_by_idx=seg_by_idx_,
            min_segment_count=min_segment_count_,
        ),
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
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    return _build_singleton_next_extreme_rebalance_candidate_impl(
        singleton=singleton,
        next_group=next_group,
        consumed_groups=consumed_groups,
        previous_group=previous_group,
        following_group=following_group,
        singleton_extreme=singleton_extreme,
        boundary_seg_idx=boundary_seg_idx,
        window_end=window_end,
        extreme_value=extreme_value,
        rule=rule,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        complex_group_counter=lambda candidate_groups_, seg_by_idx_, min_segment_count_: _complex_group_count_for_groups(
            groups=candidate_groups_,
            seg_by_idx=seg_by_idx_,
            min_segment_count=min_segment_count_,
        ),
    )


def _rebalance_singleton_with_next_directional_extreme_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    rebalanced_groups: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    cursor = 0
    while cursor < len(ordered):
        if cursor + 1 >= len(ordered):
            rebalanced_groups.append(dict(ordered[cursor]))
            cursor += 1
            continue

        singleton = dict(ordered[cursor])
        next_group = dict(ordered[cursor + 1])
        singleton_dir = str(singleton.get("direction") or "").strip().lower()
        next_dir = str(next_group.get("direction") or "").strip().lower()
        singleton_start = _int(singleton.get("start_seg_idx"))
        singleton_end = _int(singleton.get("end_seg_idx"))
        next_start = _int(next_group.get("start_seg_idx"))
        next_end = _int(next_group.get("end_seg_idx"))

        can_consider = (
            _int(singleton.get("segment_count")) == 1
            and singleton_start == singleton_end
            and singleton_dir in {"up", "down"}
            and next_dir in {"up", "down"}
            and singleton_dir != next_dir
            and singleton_end + 1 == next_start
        )
        if not can_consider:
            rebalanced_groups.append(singleton)
            cursor += 1
            continue

        singleton_extreme = _same_direction_extreme_value(
            group=singleton,
            seg_by_idx=seg_by_idx,
            direction=singleton_dir,
        )
        if singleton_extreme is None:
            rebalanced_groups.append(singleton)
            cursor += 1
            continue

        selected: tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None = None
        selected_consumed_group_count = 0
        for consumed_groups, window_end in _iter_singleton_next_rebalance_windows(
            ordered_groups=ordered,
            cursor=cursor,
            singleton_end=singleton_end,
        ):
            for boundary_seg_idx, extreme_value, rule in _singleton_next_rebalance_boundary_candidates(
                singleton=singleton,
                next_group=next_group,
                singleton_extreme=float(singleton_extreme),
                window_end=int(window_end),
                seg_by_idx=seg_by_idx,
            ):
                following_index = cursor + len(consumed_groups)
                selected = _build_singleton_next_extreme_rebalance_candidate(
                    singleton=singleton,
                    next_group=next_group,
                    consumed_groups=consumed_groups,
                    previous_group=rebalanced_groups[-1] if rebalanced_groups else None,
                    following_group=ordered[following_index] if following_index < len(ordered) else None,
                    singleton_extreme=float(singleton_extreme),
                    window_end=int(window_end),
                    boundary_seg_idx=int(boundary_seg_idx),
                    extreme_value=float(extreme_value),
                    rule=str(rule),
                    seg_by_idx=seg_by_idx,
                    min_segment_count=min_segment_count,
                )
                if selected is not None:
                    selected_consumed_group_count = int(len(consumed_groups))
                    break
            if selected is not None:
                break

        if selected is None:
            rebalanced_groups.append(singleton)
            cursor += 1
            continue

        left_group, right_group, event = selected
        rebalanced_groups.extend([left_group, right_group])
        events.append(event)
        cursor += int(selected_consumed_group_count)

    return rebalanced_groups, events


