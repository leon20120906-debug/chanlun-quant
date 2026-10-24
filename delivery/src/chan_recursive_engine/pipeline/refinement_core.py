from __future__ import annotations

import re
from itertools import combinations
from typing import Any, Callable, Iterator, Mapping, Sequence

from ..analysis.pure_chan_split_decider import PureChanSplitDecider
from ..analysis.complex_group_split_classifier import classify_complex_group_split
from ..analysis.complex_group_stage2 import (
    L0TrendBlock,
    Stage2Center,
    Stage2GroupResult,
    split_complex_group_stage2,
)
from .group_box_flow import GroupBoxFlowGroup, inspect_upgrade_review_groups
from .refinement_utils import (
    FINALIZATION_POST_GROUP_RULE_ORDER,
    POST_OVERLAP_SINGLETON_NEXT_EXTREME_REBALANCE_RULE,
    PRE_PROJECTION_POST_GROUP_RULE_ORDER,
    SINGLETON_NEXT_EXTREME_MAX_CONSUMED_GROUPS,
    SINGLETON_ORIGINAL_EXTREME_REBALANCE_REASON,
    SINGLETON_WINDOW_DIRECTIONAL_EXTREME_REBALANCE_REASON,
    _StructuralRepairStrategy,
    _center_full_range,
    _center_segment_index_set,
    _clone_group,
    _directional_extreme_segment_candidates,
    _directional_extreme_value_for_range,
    _directional_extreme_value_for_segment,
    _direction_sequence_is_valid,
    _float,
    _has_center_full_overlap,
    _independent_overlap_pair_count,
    _int,
    _is_overlap_related_reason,
    _is_valid_odd_block,
    _net_displacement_direction_for_indices,
    _normalize_group_direction_to_net_displacement,
    _opposite_direction,
    _ordered_group_segment_indices,
    _projection_chain_label_base,
    _projection_chain_labels,
    _same_direction_extreme_value,
    _same_direction_group_pair,
    _segment_direction,
    _segment_price_range,
    _source_labels_from_groups,
    _valid_odd_trend_segment_count,
)
from .refinement_recursive_force import (
    _build_recursive_force_blocks,
    _choose_recursive_force_boundaries,
)
from .refinement_structural_strategies import (
    build_structural_repair_strategies,
    run_structural_repair_strategies,
)
from .refinement_singleton_rebalance import (
    _iter_singleton_next_rebalance_windows,
    _singleton_next_rebalance_boundary_candidates,
    _singleton_original_extreme_remains_group_extreme,
)
from .refinement_singleton_rebalance_orchestration import (
    _build_singleton_next_extreme_rebalance_candidate,
    _rebalance_singleton_with_next_directional_extreme_groups,
    _singleton_rebalance_complex_budget_allows,
)
from .refinement_short_aba_merge import _merge_short_three_segment_aba_groups
from .refinement_stage1 import (
    _build_stage1_features,
    _build_upgrade_review_for_groups,
    _default_stage1_prediction,
    _make_forced_stage2_result,
    _review_index,
    _summarize_group_complexity,
    _summarize_group_complexity_for_groups,
)
from .refinement_boundary_snap import (
    _boundary_pivot_value,
    _boundary_snap_guard_passed,
    _ranked_extreme_boundary_candidates,
    _select_extreme_boundary,
)
from .refinement_boundary_snap_orchestration import (
    _group_overlap_complexity,
    _snap_group_boundaries_to_extremes,
)
from .refinement_overlap_chain import (
    _apply_projection_overlap_repair_with_complex_guard,
    _repair_same_direction_overlap_chain,
    _repair_same_direction_overlap_pair,
    _repair_same_direction_overlap_projection_groups_fixpoint,
    _repair_same_direction_overlap_run,
)
from .refinement_projection_compression import _compress_same_direction_projection_groups_fixpoint
from .refinement_same_source_recut import (
    _recut_plain_same_direction_projection_runs,
    _recut_same_source_same_direction_projection_runs,
    _same_source_same_direction_recut_candidate,
)
from .refinement_overlap_repair import (
    _build_same_direction_overlap_repair_group,
    _center_pair_segment_span,
    _find_first_independent_overlapping_center_pair,
    _largest_center_segment_span,
    _select_same_direction_overlap_repair_boundaries,
)
from .refinement_projections import (
    _apply_projection_ports,
    _build_atomic_blocks,
    _diagnose_adjacent_same_direction_projection_groups,
    _merge_adjacent_same_direction_groups,
    _merge_two_same_direction_groups,
    _normalize_projection_logical_groups,
    _partition_signature,
    _rebuild_group_for_range,
    _segment_p2_points_for_span,
)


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


def _apply_pre_projection_post_group_rules(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    normalize_group_direction_to_endpoint_net_displacement: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    updated_groups, singleton_next_extreme_rebalance_events = (
        _rebalance_singleton_with_next_directional_extreme_groups(
            groups=groups,
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
        )
    )
    updated_groups, short_aba_merge_events = _merge_short_three_segment_aba_groups(
        groups=updated_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        normalize_merged_direction_to_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )
    return updated_groups, singleton_next_extreme_rebalance_events, short_aba_merge_events


def _apply_post_overlap_singleton_rebalance_rule(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    updated_groups, events = _rebalance_singleton_with_next_directional_extreme_groups(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    tagged_events: list[dict[str, Any]] = []
    for event in events:
        tagged = dict(event)
        tagged["rule_phase"] = POST_OVERLAP_SINGLETON_NEXT_EXTREME_REBALANCE_RULE
        tagged_events.append(tagged)
    return updated_groups, tagged_events


def _merge_projection_logical_same_direction_with_guard(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    enable_post_merge_same_direction: bool,
    normalize_group_direction_to_endpoint_net_displacement: bool,
) -> tuple[list[dict[str, Any]], int, bool]:
    baseline_groups = [dict(item) for item in groups]
    if not bool(enable_post_merge_same_direction):
        return baseline_groups, 0, False

    baseline_complex_group_count = _complex_group_count_for_groups(
        groups=baseline_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    merged_groups, final_merge_after_direction_normalize = _merge_adjacent_same_direction_groups(
        groups=baseline_groups,
        seg_by_idx=seg_by_idx,
        normalize_merged_direction_to_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )
    if bool(normalize_group_direction_to_endpoint_net_displacement):
        merged_groups = _normalize_group_direction_to_net_displacement(
            groups=merged_groups,
            seg_by_idx=seg_by_idx,
        )
    merged_complex_group_count = _complex_group_count_for_groups(
        groups=merged_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    if merged_complex_group_count <= baseline_complex_group_count:
        return merged_groups, int(final_merge_after_direction_normalize), False
    return baseline_groups, 0, True


def _apply_projection_pre_rules(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    normalize_group_direction_to_endpoint_net_displacement: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    return _apply_pre_projection_post_group_rules(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        normalize_group_direction_to_endpoint_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )


def _repair_strategy_compress_same_direction_projection_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    projection_groups, projection_same_direction_chain_events = _compress_same_direction_projection_groups_fixpoint(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    return projection_groups, {
        "projection_same_direction_chain_events": projection_same_direction_chain_events,
    }


def _repair_strategy_projection_overlap(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    (
        projection_groups,
        projection_same_direction_overlap_repair_events,
        projection_same_direction_overlap_repair_guard,
    ) = _apply_projection_overlap_repair_with_complex_guard(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    return projection_groups, {
        "projection_same_direction_overlap_repair_events": projection_same_direction_overlap_repair_events,
        "projection_same_direction_overlap_repair_guard": projection_same_direction_overlap_repair_guard,
    }


def _repair_strategy_post_overlap_singleton_rebalance(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    projection_groups, post_overlap_singleton_next_extreme_rebalance_events = (
        _apply_post_overlap_singleton_rebalance_rule(
            groups=groups,
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
        )
    )
    return projection_groups, {
        "post_overlap_singleton_next_extreme_rebalance_events": post_overlap_singleton_next_extreme_rebalance_events,
    }


def _repair_strategy_same_source_same_direction_recut(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    projection_groups, projection_same_source_same_direction_recut_events = (
        _recut_same_source_same_direction_projection_runs(
            groups=groups,
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
        )
    )
    return projection_groups, {
        "projection_same_source_same_direction_recut_events": projection_same_source_same_direction_recut_events,
    }


def _repair_strategy_plain_same_direction_recut(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    projection_groups, projection_plain_same_direction_recut_events = _recut_plain_same_direction_projection_runs(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    return projection_groups, {
        "projection_plain_same_direction_recut_events": projection_plain_same_direction_recut_events,
    }


STRUCTURAL_REPAIR_STRATEGIES = build_structural_repair_strategies(
    compress_same_direction_projection_groups=_repair_strategy_compress_same_direction_projection_groups,
    projection_overlap_repair=_repair_strategy_projection_overlap,
    post_overlap_singleton_rebalance=_repair_strategy_post_overlap_singleton_rebalance,
    same_source_same_direction_recut=_repair_strategy_same_source_same_direction_recut,
    plain_same_direction_recut=_repair_strategy_plain_same_direction_recut,
)


def _run_structural_repair_strategies(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    return run_structural_repair_strategies(
        strategies=STRUCTURAL_REPAIR_STRATEGIES,
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )


def _repair_structural_partition_before_projection(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    projection_groups, payload = _run_structural_repair_strategies(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    payload["structural_partition_repair_stage"] = "before_projection_ports"
    return projection_groups, payload


def _prepare_logical_partition_for_projection(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    enable_post_merge_same_direction: bool,
    normalize_group_direction_to_endpoint_net_displacement: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    logical_groups = _normalize_projection_logical_groups(
        groups=groups,
        seg_by_idx=seg_by_idx,
        normalize_group_direction_to_endpoint_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )
    (
        logical_groups,
        final_merge_after_direction_normalize,
        final_post_merge_reverted_due_to_complex_reintroduced,
    ) = _merge_projection_logical_same_direction_with_guard(
        groups=logical_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        enable_post_merge_same_direction=bool(enable_post_merge_same_direction),
        normalize_group_direction_to_endpoint_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )

    (
        logical_groups,
        singleton_next_extreme_rebalance_events,
        short_aba_merge_events,
    ) = _apply_projection_pre_rules(
        groups=logical_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        normalize_group_direction_to_endpoint_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )
    return logical_groups, {
        "final_merge_after_direction_normalize": int(final_merge_after_direction_normalize),
        "final_post_merge_reverted_due_to_complex_reintroduced": bool(
            final_post_merge_reverted_due_to_complex_reintroduced
        ),
        "singleton_next_extreme_rebalance_events": singleton_next_extreme_rebalance_events,
        "short_aba_merge_events": short_aba_merge_events,
        "logical_partition_stage": "before_structural_repair",
    }


def _project_structural_partition_without_boundary_changes(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    projection_groups, structural_repair_payload = _repair_structural_partition_before_projection(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    projection_same_direction_chain_events = list(
        structural_repair_payload.get("projection_same_direction_chain_events") or []
    )
    projection_same_direction_overlap_repair_events = list(
        structural_repair_payload.get("projection_same_direction_overlap_repair_events") or []
    )
    projection_same_direction_overlap_repair_guard = dict(
        structural_repair_payload.get("projection_same_direction_overlap_repair_guard") or {}
    )
    post_overlap_singleton_next_extreme_rebalance_events = list(
        structural_repair_payload.get("post_overlap_singleton_next_extreme_rebalance_events") or []
    )
    projection_same_source_same_direction_recut_events = list(
        structural_repair_payload.get("projection_same_source_same_direction_recut_events") or []
    )
    projection_plain_same_direction_recut_events = list(
        structural_repair_payload.get("projection_plain_same_direction_recut_events") or []
    )
    projection_groups, projection_extreme_port_events, projection_port_stitch_events = _apply_projection_ports(
        groups=projection_groups,
        seg_by_idx=seg_by_idx,
    )
    final_projection_same_direction_chain_events = _diagnose_adjacent_same_direction_projection_groups(
        groups=projection_groups,
    )
    projection_complex_groups, projection_simple_center_groups = _summarize_group_complexity_for_groups(
        groups=projection_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    return projection_groups, {
        "projection_same_direction_chain_events": projection_same_direction_chain_events,
        "projection_same_direction_overlap_repair_events": projection_same_direction_overlap_repair_events,
        "projection_same_direction_overlap_repair_guard": projection_same_direction_overlap_repair_guard,
        "post_overlap_singleton_next_extreme_rebalance_events": (
            post_overlap_singleton_next_extreme_rebalance_events
        ),
        "projection_extreme_port_events": projection_extreme_port_events,
        "projection_port_stitch_events": projection_port_stitch_events,
        "projection_same_source_same_direction_recut_events": projection_same_source_same_direction_recut_events,
        "projection_plain_same_direction_recut_events": projection_plain_same_direction_recut_events,
        "structural_repair_payload": structural_repair_payload,
        "final_projection_same_direction_chain_events": final_projection_same_direction_chain_events,
        "final_complex_groups": projection_complex_groups,
        "final_simple_center_groups": projection_simple_center_groups,
        "projection_stage": "ports_and_diagnostics_only",
    }


def _finalize_recursive_projection_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    enable_post_merge_same_direction: bool,
    normalize_group_direction_to_endpoint_net_displacement: bool,
) -> dict[str, Any]:
    logical_groups, logical_payload = _prepare_logical_partition_for_projection(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        enable_post_merge_same_direction=bool(enable_post_merge_same_direction),
        normalize_group_direction_to_endpoint_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )
    projection_groups, projection_payload = _project_structural_partition_without_boundary_changes(
        groups=logical_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    final_merge_after_direction_normalize = int(
        logical_payload.get("final_merge_after_direction_normalize") or 0
    )
    final_post_merge_reverted_due_to_complex_reintroduced = bool(
        logical_payload.get("final_post_merge_reverted_due_to_complex_reintroduced")
    )
    singleton_next_extreme_rebalance_events = list(
        logical_payload.get("singleton_next_extreme_rebalance_events") or []
    )
    short_aba_merge_events = list(logical_payload.get("short_aba_merge_events") or [])
    projection_same_direction_chain_events = list(
        projection_payload.get("projection_same_direction_chain_events") or []
    )
    projection_same_direction_overlap_repair_events = list(
        projection_payload.get("projection_same_direction_overlap_repair_events") or []
    )
    projection_same_direction_overlap_repair_guard = dict(
        projection_payload.get("projection_same_direction_overlap_repair_guard") or {}
    )
    post_overlap_singleton_next_extreme_rebalance_events = list(
        projection_payload.get("post_overlap_singleton_next_extreme_rebalance_events") or []
    )
    projection_extreme_port_events = list(projection_payload.get("projection_extreme_port_events") or [])
    projection_port_stitch_events = list(projection_payload.get("projection_port_stitch_events") or [])
    projection_same_source_same_direction_recut_events = list(
        projection_payload.get("projection_same_source_same_direction_recut_events") or []
    )
    structural_repair_payload = dict(projection_payload.get("structural_repair_payload") or {})
    final_projection_same_direction_chain_events = list(
        projection_payload.get("final_projection_same_direction_chain_events") or []
    )
    projection_complex_groups = list(projection_payload.get("final_complex_groups") or [])
    projection_simple_center_groups = list(projection_payload.get("final_simple_center_groups") or [])
    return {
        "logical_groups": logical_groups,
        "projection_groups": list(projection_groups),
        "final_complex_groups": projection_complex_groups,
        "final_simple_center_groups": projection_simple_center_groups,
        "final_post_merge_reverted_due_to_complex_reintroduced": bool(
            final_post_merge_reverted_due_to_complex_reintroduced
        ),
        "final_post_merge_same_direction_count_after_direction_normalize": int(
            final_merge_after_direction_normalize
        ),
        "projection_same_direction_chain_events": projection_same_direction_chain_events,
        "projection_same_direction_overlap_repair_events": projection_same_direction_overlap_repair_events,
        "projection_same_direction_overlap_repair_guard": projection_same_direction_overlap_repair_guard,
        "post_group_rule_order": list(FINALIZATION_POST_GROUP_RULE_ORDER),
        "short_aba_merge_events": short_aba_merge_events,
        "singleton_next_extreme_rebalance_events": singleton_next_extreme_rebalance_events,
        "post_overlap_singleton_next_extreme_rebalance_events": (
            post_overlap_singleton_next_extreme_rebalance_events
        ),
        "projection_extreme_port_events": projection_extreme_port_events,
        "projection_port_stitch_events": projection_port_stitch_events,
        "projection_same_source_same_direction_recut_events": projection_same_source_same_direction_recut_events,
        "logical_partition_payload": logical_payload,
        "structural_repair_payload": structural_repair_payload,
        "projection_payload": projection_payload,
        "final_projection_same_direction_chain_events": final_projection_same_direction_chain_events,
    }


def _post_process_refined_groups(
    *,
    refined_groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    enable_post_merge_same_direction: bool,
    enable_boundary_extreme_snap: bool,
    boundary_snap_window: int,
    boundary_snap_guard_enabled: bool,
    boundary_snap_guard_overlap_mode: str,
    boundary_snap_guard_max_center_segment_count: int,
    boundary_snap_guard_chain_growth_guard: bool,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    current_groups = sorted([dict(item) for item in refined_groups], key=lambda item: _int(item.get("start_seg_idx")))
    merge_count_before = 0
    merge_count_after = 0
    boundary_snap_count = 0

    if enable_post_merge_same_direction:
        current_groups, merge_count_before = _merge_adjacent_same_direction_groups(
            groups=current_groups,
            seg_by_idx=seg_by_idx,
        )
    if enable_boundary_extreme_snap:
        current_groups, boundary_snap_count = _snap_group_boundaries_to_extremes(
            groups=current_groups,
            seg_by_idx=seg_by_idx,
            snap_window=max(1, int(boundary_snap_window)),
            guard_enabled=bool(boundary_snap_guard_enabled),
            guard_overlap_mode=str(boundary_snap_guard_overlap_mode),
            guard_max_center_segment_count=max(1, int(boundary_snap_guard_max_center_segment_count)),
            guard_chain_growth_guard=bool(boundary_snap_guard_chain_growth_guard),
        )
    if enable_post_merge_same_direction:
        current_groups, merge_count_after = _merge_adjacent_same_direction_groups(
            groups=current_groups,
            seg_by_idx=seg_by_idx,
        )
    return current_groups, {
        "post_merge_same_direction_count_before_snap": int(merge_count_before),
        "post_boundary_snap_count": int(boundary_snap_count),
        "post_merge_same_direction_count_after_snap": int(merge_count_after),
    }


def convert_stage2_result_to_refined_groups(
    *,
    raw_group: Mapping[str, Any],
    stage2_result: Stage2GroupResult,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    raw_label = str(raw_group.get("label") or "")
    base_source_labels = [str(v) for v in list(raw_group.get("source_labels") or [])] or [raw_label]
    base_absorbed = [int(v) for v in list(raw_group.get("absorbed_singletons") or [])]
    blocks = list(stage2_result.blocks or [])

    if stage2_result.stage1_decision != "split" or len(blocks) <= 1:
        group = (
            _rebuild_group_for_range(
                base_group=raw_group,
                start_seg_idx=int(stage2_result.start_seg_idx),
                end_seg_idx=int(stage2_result.end_seg_idx),
                seg_by_idx=seg_by_idx,
            )
            or _clone_group(raw_group)
        )
        group.update(
            {
                "stage2_source_group_label": raw_label,
                "stage2_case": stage2_result.stage2_case,
                "stage2_completion_reason": blocks[0].completion_reason if blocks else "no_split_passthrough",
                "stage2_block_index": 1,
                "stage2_block_count": max(len(blocks), 1),
                "stage1_decision": stage2_result.stage1_decision,
            }
        )
        return [group]

    refined_groups: list[dict[str, Any]] = []
    for pos, block in enumerate(blocks, 1):
        segment_indices = list(range(int(block.start_seg_idx), int(block.end_seg_idx) + 1))
        source_indices = [idx for idx in segment_indices if idx in seg_by_idx]
        if not source_indices:
            continue
        first_seg = seg_by_idx[source_indices[0]]
        price_low, price_high = _segment_price_range(seg_by_idx, source_indices)
        refined_groups.append(
            {
                "label": f"{raw_label}_P{pos}",
                "direction": _segment_direction(first_seg, str(raw_group.get("direction") or "up")),
                "segment_indices": source_indices,
                "source_labels": list(base_source_labels),
                "absorbed_singletons": [idx for idx in base_absorbed if source_indices[0] <= idx <= source_indices[-1]],
                "start_seg_idx": source_indices[0],
                "end_seg_idx": source_indices[-1],
                "segment_count": len(source_indices),
                "price_low": float(price_low),
                "price_high": float(price_high),
                "stage2_source_group_label": raw_label,
                "stage2_case": stage2_result.stage2_case,
                "stage2_completion_reason": block.completion_reason,
                "stage2_block_index": pos,
                "stage2_block_count": len(blocks),
                "stage1_decision": stage2_result.stage1_decision,
            }
        )
    return refined_groups


def refine_groups_with_stage1_stage2(
    *,
    raw_groups: Sequence[Mapping[str, Any]],
    upgrade_review: Mapping[str, Any],
    source_segments: Sequence[Mapping[str, Any]],
    pass_index: int = 1,
    enable_recursive_force_split: bool = False,
    recursive_force_min_pass: int = 2,
    recursive_force_min_segment_count: int = 9,
    recursive_force_center_length_threshold: int = 7,
    recursive_force_overlap_center_count_threshold: int = 2,
    recursive_force_full_chain_length_threshold: int = 1,
    recursive_force_require_child_label: bool = True,
    enable_post_merge_same_direction: bool = True,
    enable_boundary_extreme_snap: bool = True,
    boundary_snap_window: int = 2,
    boundary_snap_guard_enabled: bool = True,
    boundary_snap_guard_overlap_mode: str = "delta",
    boundary_snap_guard_max_center_segment_count: int = 9,
    boundary_snap_guard_chain_growth_guard: bool = True,
    normalize_group_direction_to_endpoint_net_displacement: bool = True,
) -> dict[str, Any]:
    ordered_groups = sorted(raw_groups, key=lambda item: _int(item.get("start_seg_idx")))
    ordered_segments = sorted(source_segments, key=lambda item: _int(item.get("idx")))
    seg_by_idx = {_int(seg.get("idx")): dict(seg) for seg in ordered_segments}
    review_by_label = _review_index(upgrade_review)

    stage1_results: list[dict[str, Any]] = []
    group_results: list[Stage2GroupResult] = []
    refined_groups_for_l1: list[dict[str, Any]] = []
    split_group_count = 0
    effective_split_group_count = 0
    complex_groups, simple_center_groups = _summarize_group_complexity(
        groups=ordered_groups,
        review_by_label=review_by_label,
    )
    split_decider = PureChanSplitDecider(split_func=split_complex_group_stage2)

    for raw_group in ordered_groups:
        raw_label = str(raw_group.get("label") or "")
        review_item = review_by_label.get(raw_label)
        if review_item is None:
            stage1_prediction = _default_stage1_prediction(raw_group, reason="not_in_review_candidates")
            centers: list[Stage2Center] = []
        else:
            features = _build_stage1_features(raw_group=raw_group, review_item=review_item)
            stage1_prediction = classify_complex_group_split(features)
            stage1_prediction["detail_reason"] = "review_candidate"
            centers = [Stage2Center.from_mapping(item) for item in list(review_item.get("overlap_centers") or [])]
        stage1_split_requested = bool(enable_recursive_force_split) and str(
            stage1_prediction.get("predicted_decision") or ""
        ) == "split"
        stage1_prediction["recursive_force_split"] = False
        stage1_prediction["recursive_force_reason"] = ""
        stage1_prediction["recursive_force_partition_applied"] = False
        stage1_prediction["atomic_release_applied"] = False
        stage1_results.append(stage1_prediction)
        if stage1_prediction["predicted_decision"] == "split":
            split_group_count += 1

        start_seg_idx = _int(raw_group.get("start_seg_idx"))
        end_seg_idx = _int(raw_group.get("end_seg_idx"))
        group_segments = [seg_by_idx[idx] for idx in range(start_seg_idx, end_seg_idx + 1) if idx in seg_by_idx]
        if not group_segments:
            continue

        stage2_result = split_decider.decide(
            group_label=raw_label,
            segments=group_segments,
            centers=centers,
            stage1_decision=str(stage1_prediction.get("predicted_decision") or "no_split"),
            all_segments=ordered_segments,
        )
        if stage1_split_requested and len(stage2_result.blocks) <= 1:
            forced_blocks = _build_recursive_force_blocks(
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                centers=centers,
            )
            if len(forced_blocks) > 1:
                stage2_result = _make_forced_stage2_result(
                    base_result=stage2_result,
                    blocks=forced_blocks,
                    method="recursive_force",
                )
                stage1_prediction["recursive_force_split"] = True
                stage1_prediction["recursive_force_reason"] = "stage1_split_fallback"
                stage1_prediction["recursive_force_partition_applied"] = True
            else:
                atomic_blocks = _build_atomic_blocks(
                    start_seg_idx=start_seg_idx,
                    end_seg_idx=end_seg_idx,
                )
                if len(atomic_blocks) > 1:
                    stage2_result = _make_forced_stage2_result(
                        base_result=stage2_result,
                        blocks=atomic_blocks,
                        method="atomic_release",
                    )
                    stage1_prediction["atomic_release_applied"] = True
        group_results.append(stage2_result)

        converted = convert_stage2_result_to_refined_groups(
            raw_group=raw_group,
            stage2_result=stage2_result,
            seg_by_idx=seg_by_idx,
        )
        if stage2_result.stage1_decision == "split" and len(converted) > 1:
            effective_split_group_count += 1
        refined_groups_for_l1.extend(converted)

    refined_groups_for_l1, post_process_stats = _post_process_refined_groups(
        refined_groups=refined_groups_for_l1,
        seg_by_idx=seg_by_idx,
        enable_post_merge_same_direction=bool(enable_post_merge_same_direction),
        enable_boundary_extreme_snap=bool(enable_boundary_extreme_snap),
        boundary_snap_window=max(1, int(boundary_snap_window)),
        boundary_snap_guard_enabled=bool(boundary_snap_guard_enabled),
        boundary_snap_guard_overlap_mode=str(boundary_snap_guard_overlap_mode),
        boundary_snap_guard_max_center_segment_count=max(1, int(boundary_snap_guard_max_center_segment_count)),
        boundary_snap_guard_chain_growth_guard=bool(boundary_snap_guard_chain_growth_guard),
    )
    final_merge_after_direction_normalize = 0
    if bool(normalize_group_direction_to_endpoint_net_displacement):
        refined_groups_for_l1 = _normalize_group_direction_to_net_displacement(
            groups=refined_groups_for_l1,
            seg_by_idx=seg_by_idx,
        )
    if bool(enable_post_merge_same_direction):
        refined_groups_for_l1, final_merge_after_direction_normalize = _merge_adjacent_same_direction_groups(
            groups=refined_groups_for_l1,
            seg_by_idx=seg_by_idx,
            normalize_merged_direction_to_net_displacement=bool(
                normalize_group_direction_to_endpoint_net_displacement
            ),
        )
        if bool(normalize_group_direction_to_endpoint_net_displacement):
            refined_groups_for_l1 = _normalize_group_direction_to_net_displacement(
                groups=refined_groups_for_l1,
                seg_by_idx=seg_by_idx,
            )
    post_process_stats = dict(post_process_stats)
    (
        refined_groups_for_l1,
        singleton_next_extreme_rebalance_events,
        short_aba_merge_events,
    ) = _apply_pre_projection_post_group_rules(
        groups=refined_groups_for_l1,
        seg_by_idx=seg_by_idx,
        min_segment_count=9,
        normalize_group_direction_to_endpoint_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )
    post_process_stats["post_merge_same_direction_count_after_direction_normalize"] = int(
        final_merge_after_direction_normalize
    )
    post_process_stats["post_group_rule_order"] = list(PRE_PROJECTION_POST_GROUP_RULE_ORDER)
    post_process_stats["post_merge_short_aba_three_segment_count"] = int(len(short_aba_merge_events))
    post_process_stats["post_merge_short_aba_three_segment_events"] = short_aba_merge_events
    post_process_stats["post_rebalance_singleton_next_extreme_count"] = int(
        len(singleton_next_extreme_rebalance_events)
    )
    post_process_stats["post_rebalance_singleton_next_extreme_events"] = (
        singleton_next_extreme_rebalance_events
    )
    return {
        "enabled": True,
        "raw_group_count": len(ordered_groups),
        "reviewed_group_count": len(review_by_label),
        "split_group_count": split_group_count,
        "effective_split_group_count": effective_split_group_count,
        "complex_group_count": len(complex_groups),
        "simple_center_group_count": len(simple_center_groups),
        "complex_groups": complex_groups,
        "simple_center_groups": simple_center_groups,
        "refined_group_count": len(refined_groups_for_l1),
        "post_process_stats": post_process_stats,
        "stage1_results": stage1_results,
        "group_results": [item.to_dict() for item in group_results],
        "refined_groups_for_l1": refined_groups_for_l1,
    }


def refine_groups_with_stage1_stage2_recursive(
    *,
    raw_groups: Sequence[Mapping[str, Any]],
    upgrade_review: Mapping[str, Any],
    source_segments: Sequence[Mapping[str, Any]],
    max_passes: int = 6,
    no_change_break: bool = True,
    complex_not_decrease_break: bool = True,
    review_min_segment_count: int = 9,
    enable_recursive_force_split: bool = True,
    recursive_force_min_pass: int = 2,
    recursive_force_min_segment_count: int = 9,
    recursive_force_center_length_threshold: int = 7,
    recursive_force_overlap_center_count_threshold: int = 2,
    recursive_force_full_chain_length_threshold: int = 1,
    recursive_force_require_child_label: bool = True,
    enable_post_merge_same_direction: bool = True,
    enable_boundary_extreme_snap: bool = True,
    boundary_snap_window: int = 2,
    boundary_snap_guard_enabled: bool = True,
    boundary_snap_guard_overlap_mode: str = "delta",
    boundary_snap_guard_max_center_segment_count: int = 9,
    boundary_snap_guard_chain_growth_guard: bool = True,
    normalize_group_direction_to_endpoint_net_displacement: bool = True,
) -> dict[str, Any]:
    ordered_groups = sorted(raw_groups, key=lambda item: _int(item.get("start_seg_idx")))
    ordered_segments = sorted(source_segments, key=lambda item: _int(item.get("idx")))
    seg_by_idx = {_int(seg.get("idx")): dict(seg) for seg in ordered_segments}
    max_pass_count = max(int(max_passes), 1)
    min_segment_count = max(int(review_min_segment_count), 1)

    pass_results: list[dict[str, Any]] = []
    current_groups: list[Mapping[str, Any]] = list(ordered_groups)
    current_upgrade_review: Mapping[str, Any] = dict(upgrade_review)
    aggregate_split_group_count = 0
    aggregate_effective_split_group_count = 0
    stop_reason = "max_passes_reached"
    previous_complex_group_count: int | None = None

    for pass_index in range(1, max_pass_count + 1):
        input_signature = _partition_signature(current_groups)
        pass_payload = refine_groups_with_stage1_stage2(
            raw_groups=current_groups,
            upgrade_review=current_upgrade_review,
            source_segments=ordered_segments,
            pass_index=pass_index,
            enable_recursive_force_split=enable_recursive_force_split,
            recursive_force_min_pass=recursive_force_min_pass,
            recursive_force_min_segment_count=recursive_force_min_segment_count,
            recursive_force_center_length_threshold=recursive_force_center_length_threshold,
            recursive_force_overlap_center_count_threshold=recursive_force_overlap_center_count_threshold,
            recursive_force_full_chain_length_threshold=recursive_force_full_chain_length_threshold,
            recursive_force_require_child_label=recursive_force_require_child_label,
            enable_post_merge_same_direction=enable_post_merge_same_direction,
            enable_boundary_extreme_snap=enable_boundary_extreme_snap,
            boundary_snap_window=boundary_snap_window,
            boundary_snap_guard_enabled=boundary_snap_guard_enabled,
            boundary_snap_guard_overlap_mode=boundary_snap_guard_overlap_mode,
            boundary_snap_guard_max_center_segment_count=boundary_snap_guard_max_center_segment_count,
            boundary_snap_guard_chain_growth_guard=boundary_snap_guard_chain_growth_guard,
            normalize_group_direction_to_endpoint_net_displacement=False,
        )
        pass_payload["pass_index"] = pass_index
        pass_payload["input_partition_signature"] = list(input_signature)
        pass_results.append(pass_payload)

        aggregate_split_group_count += int(pass_payload.get("split_group_count") or 0)
        aggregate_effective_split_group_count += int(pass_payload.get("effective_split_group_count") or 0)

        next_groups = list(pass_payload.get("refined_groups_for_l1") or [])
        output_signature = _partition_signature(next_groups)
        pass_payload["output_partition_signature"] = list(output_signature)
        current_complex_group_count = int(pass_payload.get("complex_group_count") or 0)
        pass_payload["complex_group_count"] = int(current_complex_group_count)
        pass_payload["simple_center_group_count"] = int(pass_payload.get("simple_center_group_count") or 0)
        current_groups = next_groups
        if int(current_complex_group_count) == 0:
            stop_reason = "all_complex_groups_cleared"
            break
        if bool(no_change_break) and output_signature == input_signature:
            stop_reason = "no_change_break"
            break
        if (
            bool(complex_not_decrease_break)
            and previous_complex_group_count is not None
            and int(current_complex_group_count) >= int(previous_complex_group_count)
        ):
            stop_reason = "complex_not_decrease_break"
            break
        previous_complex_group_count = int(current_complex_group_count)
        current_upgrade_review = _build_upgrade_review_for_groups(
            groups=current_groups,
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
        )
    else:
        stop_reason = "max_passes_reached"

    final_payload = pass_results[-1] if pass_results else {
        "raw_group_count": len(ordered_groups),
        "reviewed_group_count": 0,
        "split_group_count": 0,
        "effective_split_group_count": 0,
        "refined_group_count": len(ordered_groups),
        "stage1_results": [],
        "group_results": [],
        "refined_groups_for_l1": list(ordered_groups),
    }

    stage1_results: list[dict[str, Any]] = []
    group_results: list[dict[str, Any]] = []
    for pass_payload in pass_results:
        stage1_results.extend(list(pass_payload.get("stage1_results") or []))
        group_results.extend(list(pass_payload.get("group_results") or []))
    finalization = _finalize_recursive_projection_groups(
        groups=list(final_payload.get("refined_groups_for_l1") or []),
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        enable_post_merge_same_direction=bool(enable_post_merge_same_direction),
        normalize_group_direction_to_endpoint_net_displacement=bool(
            normalize_group_direction_to_endpoint_net_displacement
        ),
    )
    final_projection_groups = list(finalization.get("projection_groups") or [])
    final_complex_groups = list(finalization.get("final_complex_groups") or [])
    final_simple_center_groups = list(finalization.get("final_simple_center_groups") or [])
    projection_same_direction_chain_events = list(finalization.get("projection_same_direction_chain_events") or [])
    projection_same_direction_overlap_repair_events = list(
        finalization.get("projection_same_direction_overlap_repair_events") or []
    )
    projection_same_direction_overlap_repair_guard = dict(
        finalization.get("projection_same_direction_overlap_repair_guard") or {}
    )
    short_aba_merge_events = list(finalization.get("short_aba_merge_events") or [])
    singleton_next_extreme_rebalance_events = list(
        finalization.get("singleton_next_extreme_rebalance_events") or []
    )
    post_overlap_singleton_next_extreme_rebalance_events = list(
        finalization.get("post_overlap_singleton_next_extreme_rebalance_events") or []
    )
    projection_extreme_port_events = list(finalization.get("projection_extreme_port_events") or [])
    projection_port_stitch_events = list(finalization.get("projection_port_stitch_events") or [])
    projection_same_source_same_direction_recut_events = list(
        finalization.get("projection_same_source_same_direction_recut_events") or []
    )
    final_projection_same_direction_chain_events = list(
        finalization.get("final_projection_same_direction_chain_events") or []
    )

    return {
        "enabled": True,
        "recursive_enabled": True,
        "max_passes": max_pass_count,
        "no_change_break": bool(no_change_break),
        "complex_not_decrease_break": bool(complex_not_decrease_break),
        "executed_pass_count": len(pass_results),
        "review_min_segment_count": min_segment_count,
        "initial_raw_group_count": len(ordered_groups),
        "final_group_count": len(final_projection_groups),
        "aggregate_split_group_count": int(aggregate_split_group_count),
        "aggregate_effective_split_group_count": int(aggregate_effective_split_group_count),
        "stop_reason": stop_reason,
        "enable_recursive_force_split": bool(enable_recursive_force_split),
        "recursive_force_min_pass": int(recursive_force_min_pass),
        "recursive_force_min_segment_count": int(recursive_force_min_segment_count),
        "recursive_force_center_length_threshold": int(recursive_force_center_length_threshold),
        "recursive_force_overlap_center_count_threshold": int(recursive_force_overlap_center_count_threshold),
        "recursive_force_full_chain_length_threshold": int(recursive_force_full_chain_length_threshold),
        "recursive_force_require_child_label": bool(recursive_force_require_child_label),
        "enable_post_merge_same_direction": bool(enable_post_merge_same_direction),
        "enable_boundary_extreme_snap": bool(enable_boundary_extreme_snap),
        "boundary_snap_window": int(boundary_snap_window),
        "boundary_snap_guard_enabled": bool(boundary_snap_guard_enabled),
        "boundary_snap_guard_overlap_mode": str(boundary_snap_guard_overlap_mode),
        "boundary_snap_guard_max_center_segment_count": int(max(1, int(boundary_snap_guard_max_center_segment_count))),
        "boundary_snap_guard_chain_growth_guard": bool(boundary_snap_guard_chain_growth_guard),
        "final_post_merge_reverted_due_to_complex_reintroduced": bool(
            finalization.get("final_post_merge_reverted_due_to_complex_reintroduced")
        ),
        "final_post_merge_same_direction_count_after_direction_normalize": int(
            finalization.get("final_post_merge_same_direction_count_after_direction_normalize") or 0
        ),
        "projection_same_direction_chain_compression_count": int(len(projection_same_direction_chain_events)),
        "projection_same_direction_chain_events": projection_same_direction_chain_events,
        "projection_same_direction_overlap_repair_count": int(len(projection_same_direction_overlap_repair_events)),
        "projection_same_direction_overlap_repair_events": projection_same_direction_overlap_repair_events,
        "projection_same_direction_overlap_repair_reverted_due_to_complex_reintroduced": bool(
            projection_same_direction_overlap_repair_guard.get("reverted_due_to_complex_reintroduced")
        ),
        "projection_same_direction_overlap_repair_guard": projection_same_direction_overlap_repair_guard,
        "post_group_rule_order": list(FINALIZATION_POST_GROUP_RULE_ORDER),
        "post_merge_short_aba_three_segment_count": int(len(short_aba_merge_events)),
        "post_merge_short_aba_three_segment_events": short_aba_merge_events,
        "post_rebalance_singleton_next_extreme_count": int(len(singleton_next_extreme_rebalance_events)),
        "post_rebalance_singleton_next_extreme_events": singleton_next_extreme_rebalance_events,
        "post_overlap_rebalance_singleton_next_extreme_count": int(
            len(post_overlap_singleton_next_extreme_rebalance_events)
        ),
        "post_overlap_rebalance_singleton_next_extreme_events": (
            post_overlap_singleton_next_extreme_rebalance_events
        ),
        "projection_extreme_port_adjustment_count": int(len(projection_extreme_port_events)),
        "projection_extreme_port_events": projection_extreme_port_events,
        "projection_port_stitch_count": int(len(projection_port_stitch_events)),
        "projection_port_stitch_events": projection_port_stitch_events,
        "projection_same_source_same_direction_recut_count": int(
            len(projection_same_source_same_direction_recut_events)
        ),
        "projection_same_source_same_direction_recut_events": projection_same_source_same_direction_recut_events,
        "final_projection_same_direction_chain_compression_count": int(
            len(final_projection_same_direction_chain_events)
        ),
        "final_projection_same_direction_chain_events": final_projection_same_direction_chain_events,
        "raw_group_count": int(final_payload.get("raw_group_count") or 0),
        "reviewed_group_count": int(final_payload.get("reviewed_group_count") or 0),
        "split_group_count": int(final_payload.get("split_group_count") or 0),
        "effective_split_group_count": int(final_payload.get("effective_split_group_count") or 0),
        "refined_group_count": int(len(final_projection_groups)),
        "final_complex_group_count": int(len(final_complex_groups)),
        "final_simple_center_group_count": int(len(final_simple_center_groups)),
        "final_complex_groups": final_complex_groups,
        "final_simple_center_groups": final_simple_center_groups,
        "pass_results": pass_results,
        "stage1_results": stage1_results,
        "group_results": group_results,
        "refined_groups_for_l1": final_projection_groups,
    }


def refine_l0_groups_with_stage1_stage2(
    *,
    raw_groups: Sequence[Mapping[str, Any]],
    upgrade_review: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    return refine_groups_with_stage1_stage2(
        raw_groups=raw_groups,
        upgrade_review=upgrade_review,
        source_segments=l0_segments,
    )


def refine_l0_groups_with_stage1_stage2_recursive(
    *,
    raw_groups: Sequence[Mapping[str, Any]],
    upgrade_review: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
    max_passes: int = 6,
    no_change_break: bool = True,
    complex_not_decrease_break: bool = True,
    review_min_segment_count: int = 9,
    enable_recursive_force_split: bool = True,
    recursive_force_min_pass: int = 2,
    recursive_force_min_segment_count: int = 9,
    recursive_force_center_length_threshold: int = 7,
    recursive_force_overlap_center_count_threshold: int = 2,
    recursive_force_full_chain_length_threshold: int = 1,
    recursive_force_require_child_label: bool = True,
    enable_post_merge_same_direction: bool = True,
    enable_boundary_extreme_snap: bool = True,
    boundary_snap_window: int = 2,
    boundary_snap_guard_enabled: bool = True,
    boundary_snap_guard_overlap_mode: str = "delta",
    boundary_snap_guard_max_center_segment_count: int = 9,
    boundary_snap_guard_chain_growth_guard: bool = True,
    normalize_group_direction_to_endpoint_net_displacement: bool = True,
) -> dict[str, Any]:
    return refine_groups_with_stage1_stage2_recursive(
        raw_groups=raw_groups,
        upgrade_review=upgrade_review,
        source_segments=l0_segments,
        max_passes=max_passes,
        no_change_break=no_change_break,
        complex_not_decrease_break=complex_not_decrease_break,
        review_min_segment_count=review_min_segment_count,
        enable_recursive_force_split=enable_recursive_force_split,
        recursive_force_min_pass=recursive_force_min_pass,
        recursive_force_min_segment_count=recursive_force_min_segment_count,
        recursive_force_center_length_threshold=recursive_force_center_length_threshold,
        recursive_force_overlap_center_count_threshold=recursive_force_overlap_center_count_threshold,
        recursive_force_full_chain_length_threshold=recursive_force_full_chain_length_threshold,
        recursive_force_require_child_label=recursive_force_require_child_label,
        enable_post_merge_same_direction=enable_post_merge_same_direction,
        enable_boundary_extreme_snap=enable_boundary_extreme_snap,
        boundary_snap_window=boundary_snap_window,
        boundary_snap_guard_enabled=boundary_snap_guard_enabled,
        boundary_snap_guard_overlap_mode=boundary_snap_guard_overlap_mode,
        boundary_snap_guard_max_center_segment_count=boundary_snap_guard_max_center_segment_count,
        boundary_snap_guard_chain_growth_guard=boundary_snap_guard_chain_growth_guard,
        normalize_group_direction_to_endpoint_net_displacement=normalize_group_direction_to_endpoint_net_displacement,
    )


__all__ = [
    "convert_stage2_result_to_refined_groups",
    "refine_groups_with_stage1_stage2",
    "refine_groups_with_stage1_stage2_recursive",
    "refine_l0_groups_with_stage1_stage2",
    "refine_l0_groups_with_stage1_stage2_recursive",
]
