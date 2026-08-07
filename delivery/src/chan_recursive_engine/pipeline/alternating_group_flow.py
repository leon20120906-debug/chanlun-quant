from __future__ import annotations

from typing import Any, Mapping

from ..levels import compute_level0_from_klines
from .complex_group_refinement_flow import (
    refine_groups_with_stage1_stage2,
    refine_groups_with_stage1_stage2_recursive,
)
from .group_box_flow import run_group_box_flow
from .group_mark_flow import build_group_mark_preview_payload
from .l1_segment_projection import build_l1_segments_from_groups, build_l2_segments_from_groups
from .segment_provenance import build_pipeline_segment_provenance


def run_alternating_group_flow_from_segments(
    *,
    source_segments: list[Mapping[str, Any]],
    ab_min_run_len: int = 1,
    ab_confirm_opposite_len: int = 1,
    connect_group_gaps: bool = True,
    mark_connected_groups: bool = True,
    enable_singleton_contained_merge: bool = True,
    enable_adjacent_same_direction_merge: bool = True,
) -> dict[str, Any]:
    ordered_segments = sorted(source_segments, key=lambda item: int(item["idx"]))
    preview = build_group_mark_preview_payload(
        l0_segments=ordered_segments,
        ab_min_run_len=max(int(ab_min_run_len), 1),
        ab_confirm_opposite_len=max(int(ab_confirm_opposite_len), 1),
        connect_group_gaps=bool(connect_group_gaps),
        mark_connected_groups=bool(mark_connected_groups),
    )
    seg_by_idx = {int(seg["idx"]): seg for seg in ordered_segments}
    flow = run_group_box_flow(
        render_marks=list(preview.get("render_marks") or []),
        seg_by_idx=seg_by_idx,
        enable_singleton_contained_merge=bool(enable_singleton_contained_merge),
        enable_adjacent_same_direction_merge=bool(enable_adjacent_same_direction_merge),
    )
    return {
        "source_segment_count": len(ordered_segments),
        "preview": {k: v for k, v in preview.items() if k != "_derived"},
        "group_box_flow": flow,
    }


def _build_layer_summary_from_recursive_payload(recursive_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    layer_summary: list[dict[str, Any]] = []
    for layer in recursive_payload.get("layers") or []:
        if not isinstance(layer, Mapping):
            continue
        stats = dict(layer.get("stats") or {})
        layer_summary.append(
            {
                "level_id": layer.get("level_id"),
                "depth": int(layer.get("depth") or 0),
                "source_level_id": layer.get("source_level_id"),
                "confirmed_segment_count": int(stats.get("confirmed_segment_count") or 0),
                "preview_segment_count": int(stats.get("preview_segment_count") or 0),
                "confirmed_zs_count": int(stats.get("confirmed_zs_count") or 0),
                "preview_zs_count": int(stats.get("preview_zs_count") or 0),
                "stop_reason": layer.get("stop_reason"),
            }
        )
    return layer_summary


def _run_complex_group_refinement(
    *,
    raw_groups: list[Mapping[str, Any]],
    upgrade_review: Mapping[str, Any],
    source_segments: list[Mapping[str, Any]],
    enable_recursive_refinement: bool,
    boundary_snap_guard_enabled: bool = True,
    boundary_snap_guard_overlap_mode: str = "delta",
    boundary_snap_guard_max_center_segment_count: int = 9,
    boundary_snap_guard_chain_growth_guard: bool = True,
) -> dict[str, Any]:
    if not bool(enable_recursive_refinement):
        return refine_groups_with_stage1_stage2(
            raw_groups=raw_groups,
            upgrade_review=upgrade_review,
            source_segments=source_segments,
            boundary_snap_guard_enabled=bool(boundary_snap_guard_enabled),
            boundary_snap_guard_overlap_mode=str(boundary_snap_guard_overlap_mode),
            boundary_snap_guard_max_center_segment_count=max(1, int(boundary_snap_guard_max_center_segment_count)),
            boundary_snap_guard_chain_growth_guard=bool(boundary_snap_guard_chain_growth_guard),
        )
    payload = refine_groups_with_stage1_stage2_recursive(
        raw_groups=raw_groups,
        upgrade_review=upgrade_review,
        source_segments=source_segments,
        boundary_snap_guard_enabled=bool(boundary_snap_guard_enabled),
        boundary_snap_guard_overlap_mode=str(boundary_snap_guard_overlap_mode),
        boundary_snap_guard_max_center_segment_count=max(1, int(boundary_snap_guard_max_center_segment_count)),
        boundary_snap_guard_chain_growth_guard=bool(boundary_snap_guard_chain_growth_guard),
    )
    # Backward-compatible counters for call sites/tests that compare against the
    # initial grouped input size on this level.
    payload["raw_group_count"] = int(len(raw_groups))
    payload["reviewed_group_count"] = int(len(list((upgrade_review or {}).get("review_candidates") or [])))
    payload["enabled"] = True
    return payload


def run_alternating_group_flow_from_l0_segments(
    *,
    source_segments: list[Mapping[str, Any]],
    ab_min_run_len: int = 1,
    ab_confirm_opposite_len: int = 1,
    connect_group_gaps: bool = True,
    mark_connected_groups: bool = True,
    enable_singleton_contained_merge: bool = True,
    enable_adjacent_same_direction_merge: bool = True,
    enable_recursive_refinement: bool = True,
    boundary_snap_guard_enabled: bool = True,
    boundary_snap_guard_overlap_mode: str = "delta",
    boundary_snap_guard_max_center_segment_count: int = 9,
    boundary_snap_guard_chain_growth_guard: bool = True,
    recursive_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ordered_segments = sorted(source_segments, key=lambda item: int(item["idx"]))
    l1_stage = run_alternating_group_flow_from_segments(
        source_segments=ordered_segments,
        ab_min_run_len=max(int(ab_min_run_len), 1),
        ab_confirm_opposite_len=max(int(ab_confirm_opposite_len), 1),
        connect_group_gaps=bool(connect_group_gaps),
        mark_connected_groups=bool(mark_connected_groups),
        enable_singleton_contained_merge=bool(enable_singleton_contained_merge),
        enable_adjacent_same_direction_merge=bool(enable_adjacent_same_direction_merge),
    )
    stage2_refinement = _run_complex_group_refinement(
        raw_groups=list(l1_stage["group_box_flow"]["groups_final"]),
        upgrade_review=dict((l1_stage["group_box_flow"] or {}).get("upgrade_review") or {}),
        source_segments=ordered_segments,
        enable_recursive_refinement=bool(enable_recursive_refinement),
        boundary_snap_guard_enabled=bool(boundary_snap_guard_enabled),
        boundary_snap_guard_overlap_mode=str(boundary_snap_guard_overlap_mode),
        boundary_snap_guard_max_center_segment_count=max(1, int(boundary_snap_guard_max_center_segment_count)),
        boundary_snap_guard_chain_growth_guard=bool(boundary_snap_guard_chain_growth_guard),
    )
    l1_projection = build_l1_segments_from_groups(
        groups=list(stage2_refinement["refined_groups_for_l1"]),
        l0_segments=ordered_segments,
    )
    l1_segments = list(l1_projection["final_l1_segments"])
    l2_stage = run_alternating_group_flow_from_segments(
        source_segments=l1_segments,
        ab_min_run_len=max(int(ab_min_run_len), 1),
        ab_confirm_opposite_len=max(int(ab_confirm_opposite_len), 1),
        connect_group_gaps=bool(connect_group_gaps),
        mark_connected_groups=bool(mark_connected_groups),
        enable_singleton_contained_merge=bool(enable_singleton_contained_merge),
        enable_adjacent_same_direction_merge=bool(enable_adjacent_same_direction_merge),
    ) if l1_segments else {
        "source_segment_count": 0,
        "preview": {},
        "group_box_flow": {
            "counts": {
                "initial_group_count": 0,
                "after_singleton_group_count": 0,
                "final_group_count": 0,
                "singleton_merge_event_count": 0,
                "same_direction_merge_event_count": 0,
            },
            "groups_initial": [],
            "groups_after_singleton": [],
            "groups_final": [],
            "singleton_merge_events": [],
            "same_direction_merge_events": [],
            "rules": {},
        },
    }
    l2_refinement = _run_complex_group_refinement(
        raw_groups=list(l2_stage["group_box_flow"]["groups_final"]),
        upgrade_review=dict((l2_stage["group_box_flow"] or {}).get("upgrade_review") or {}),
        source_segments=l1_segments,
        enable_recursive_refinement=bool(enable_recursive_refinement),
        boundary_snap_guard_enabled=bool(boundary_snap_guard_enabled),
        boundary_snap_guard_overlap_mode=str(boundary_snap_guard_overlap_mode),
        boundary_snap_guard_max_center_segment_count=max(1, int(boundary_snap_guard_max_center_segment_count)),
        boundary_snap_guard_chain_growth_guard=bool(boundary_snap_guard_chain_growth_guard),
    ) if l1_segments else {
        "enabled": True,
        "raw_group_count": 0,
        "reviewed_group_count": 0,
        "split_group_count": 0,
        "effective_split_group_count": 0,
        "refined_group_count": 0,
        "stage1_results": [],
        "group_results": [],
        "refined_groups_for_l1": [],
    }
    l2_projection = build_l2_segments_from_groups(
        groups=list(l2_refinement["refined_groups_for_l1"]),
        l1_segments=l1_segments,
    ) if l1_segments else {
        "source_group_count": 0,
        "final_l2_segment_count": 0,
        "final_l2_segments": [],
        "adjacent_segment_gap_count": 0,
        "adjacent_segment_gaps": [],
        "continuity_check_passed": True,
    }
    result = {
        "symbol": str((recursive_payload or {}).get("info", {}).get("symbol") or ""),
        "base_level": str((recursive_payload or {}).get("info", {}).get("base_level") or "").upper(),
        "max_depth": int((recursive_payload or {}).get("info", {}).get("max_depth") or 0),
        "l0_segment_count": len(ordered_segments),
        "layer_summary": _build_layer_summary_from_recursive_payload(recursive_payload) if recursive_payload else [],
        "preview": dict(l1_stage["preview"]),
        "group_box_flow": dict(l1_stage["group_box_flow"]),
        "enable_recursive_refinement": bool(enable_recursive_refinement),
        "stage2_refinement": stage2_refinement,
        "l1_projection": l1_projection,
        "l2_stage": l2_stage,
        "l2_refinement": l2_refinement,
        "l2_projection": l2_projection,
        "_derived": {
            "l0_segments": ordered_segments,
            "recursive_payload": dict(recursive_payload) if recursive_payload else None,
        },
    }
    result["segment_provenance"] = build_pipeline_segment_provenance(result)
    return result


def run_alternating_group_flow_from_klines(
    *,
    symbol: str,
    base_level: str,
    klines: list[dict[str, Any]] | list[Mapping[str, Any]],
    max_depth: int = 2,
    ab_min_run_len: int = 1,
    ab_confirm_opposite_len: int = 1,
    connect_group_gaps: bool = True,
    mark_connected_groups: bool = True,
    enable_singleton_contained_merge: bool = True,
    enable_adjacent_same_direction_merge: bool = True,
    enable_recursive_refinement: bool = True,
    boundary_snap_guard_enabled: bool = True,
    boundary_snap_guard_overlap_mode: str = "delta",
    boundary_snap_guard_max_center_segment_count: int = 9,
    boundary_snap_guard_chain_growth_guard: bool = True,
) -> dict[str, Any]:
    level0 = compute_level0_from_klines(
        symbol=str(symbol),
        base_level=str(base_level),
        klines=klines,
    )
    level0_payload = level0.data.to_dict()
    l0_segments = sorted(level0_payload["segments"], key=lambda item: int(item["idx"]))
    return run_alternating_group_flow_from_l0_segments(
        source_segments=l0_segments,
        ab_min_run_len=ab_min_run_len,
        ab_confirm_opposite_len=ab_confirm_opposite_len,
        connect_group_gaps=connect_group_gaps,
        mark_connected_groups=mark_connected_groups,
        enable_singleton_contained_merge=enable_singleton_contained_merge,
        enable_adjacent_same_direction_merge=enable_adjacent_same_direction_merge,
        enable_recursive_refinement=enable_recursive_refinement,
        boundary_snap_guard_enabled=boundary_snap_guard_enabled,
        boundary_snap_guard_overlap_mode=boundary_snap_guard_overlap_mode,
        boundary_snap_guard_max_center_segment_count=boundary_snap_guard_max_center_segment_count,
        boundary_snap_guard_chain_growth_guard=boundary_snap_guard_chain_growth_guard,
        recursive_payload={
            "info": {
                "symbol": str(symbol),
                "base_level": str(base_level).upper(),
                "max_depth": int(max_depth),
            },
            "layers": [
                {
                    "level_id": f"{str(base_level).upper()}:L0",
                    "depth": 0,
                    "source_level_id": None,
                    "stats": dict(level0.stats),
                    "data": level0_payload,
                }
            ],
        },
    )


__all__ = [
    "run_alternating_group_flow_from_segments",
    "run_alternating_group_flow_from_l0_segments",
    "run_alternating_group_flow_from_klines",
]
