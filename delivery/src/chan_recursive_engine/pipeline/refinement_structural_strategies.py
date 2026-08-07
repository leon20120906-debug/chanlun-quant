from __future__ import annotations

from typing import Callable, Mapping, Sequence

from .refinement_utils import _StructuralRepairStrategy, _int


def build_structural_repair_strategies(
    *,
    compress_same_direction_projection_groups: Callable[
        [Sequence[Mapping[str, object]], Mapping[int, Mapping[str, object]], int],
        tuple[list[dict[str, object]], dict[str, object]],
    ],
    projection_overlap_repair: Callable[
        [Sequence[Mapping[str, object]], Mapping[int, Mapping[str, object]], int],
        tuple[list[dict[str, object]], dict[str, object]],
    ],
    post_overlap_singleton_rebalance: Callable[
        [Sequence[Mapping[str, object]], Mapping[int, Mapping[str, object]], int],
        tuple[list[dict[str, object]], dict[str, object]],
    ],
    same_source_same_direction_recut: Callable[
        [Sequence[Mapping[str, object]], Mapping[int, Mapping[str, object]], int],
        tuple[list[dict[str, object]], dict[str, object]],
    ],
    plain_same_direction_recut: Callable[
        [Sequence[Mapping[str, object]], Mapping[int, Mapping[str, object]], int],
        tuple[list[dict[str, object]], dict[str, object]],
    ],
) -> tuple[_StructuralRepairStrategy, ...]:
    return (
        _StructuralRepairStrategy(
            name="compress_same_direction_projection_groups",
            apply=compress_same_direction_projection_groups,
        ),
        _StructuralRepairStrategy(
            name="projection_overlap_repair",
            apply=projection_overlap_repair,
        ),
        _StructuralRepairStrategy(
            name="post_overlap_singleton_rebalance",
            apply=post_overlap_singleton_rebalance,
        ),
        _StructuralRepairStrategy(
            name="same_source_same_direction_recut",
            apply=same_source_same_direction_recut,
        ),
        _StructuralRepairStrategy(
            name="plain_same_direction_recut",
            apply=plain_same_direction_recut,
        ),
    )


def run_structural_repair_strategies(
    *,
    strategies: Sequence[_StructuralRepairStrategy],
    groups: Sequence[Mapping[str, object]],
    seg_by_idx: Mapping[int, Mapping[str, object]],
    min_segment_count: int,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    current_groups = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    payload: dict[str, object] = {"structural_partition_repair_strategies": []}
    strategy_summaries: list[dict[str, object]] = []
    for strategy in strategies:
        before_ranges = [
            (_int(item.get("start_seg_idx")), _int(item.get("end_seg_idx")))
            for item in current_groups
        ]
        current_groups, strategy_payload = strategy.apply(
            groups=current_groups,
            seg_by_idx=seg_by_idx,
            min_segment_count=int(min_segment_count),
        )
        after_ranges = [
            (_int(item.get("start_seg_idx")), _int(item.get("end_seg_idx")))
            for item in current_groups
        ]
        payload.update(strategy_payload)
        strategy_summaries.append(
            {
                "name": str(strategy.name),
                "changed": bool(before_ranges != after_ranges),
                "group_count_before": int(len(before_ranges)),
                "group_count_after": int(len(after_ranges)),
            }
        )
    payload["structural_partition_repair_strategies"] = strategy_summaries
    return current_groups, payload
