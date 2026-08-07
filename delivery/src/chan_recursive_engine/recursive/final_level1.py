from __future__ import annotations

from typing import Any, Mapping

from .final_level1_shapes import (
    _apply_adjacent_center_anchor_rules,
    _apply_trend_edge_extreme_rules,
    _build_shapes,
    _collect_center_regions,
    _collect_center_regions_from_layer,
    _choose_region_for_l1_segment,
    _merge_direction_switch_center_into_right_trend,
    _share_joint_extreme_between_adjacent_trends,
)
from .final_level1_replacement import (
    _build_current_center_replacement_lines,
    _build_l1_center_replacement_paths,
    _line_direction,
)
from .final_level1_segments import (
    _build_final_l1_segments,
    _build_final_level1_segment_records,
    _build_ranges_from_boundary_starts,
    _collect_adjacent_line_gap_records,
    _collect_adjacent_segment_gap_records,
    _infer_pivot_side,
    _make_segment_record,
    _pick_extreme_idx_near,
    _split_source_range,
)


def build_final_level1_bundle(payload: Mapping[str, Any]) -> dict[str, Any]:
    return build_final_promoted_bundle(payload, source_depth=0)


def build_final_promoted_bundle_from_layers(
    source_layer: Mapping[str, Any],
    promoted_layer: Mapping[str, Any],
) -> dict[str, Any]:
    l0_segments = {int(item["idx"]): item for item in source_layer["data"]["segments"]}
    l1_segments = sorted(
        [
            *promoted_layer["data"]["confirmed_segments"],
            *promoted_layer["data"]["preview_segments"],
        ],
        key=lambda item: (int(item["source_begin_idx"]), int(item["source_end_idx"])),
    )
    l1_segments_by_idx = {int(item["idx"]): item for item in l1_segments}

    center_regions = _collect_center_regions_from_layer(source_layer)
    shapes = _build_shapes(
        l1_segments,
        center_regions=center_regions,
        l0_segments=l0_segments,
    )
    _apply_adjacent_center_anchor_rules(shapes)
    _merge_direction_switch_center_into_right_trend(shapes)
    _apply_trend_edge_extreme_rules(shapes, l0_segments=l0_segments)

    visible_shapes = [item for item in shapes if not bool(item.get("merged_into_right_trend"))]
    _share_joint_extreme_between_adjacent_trends(visible_shapes)
    current_center_replacement_lines = _build_current_center_replacement_lines(visible_shapes)
    l1_center_replacement_paths = _build_l1_center_replacement_paths(visible_shapes)

    final_l1_segments, final_l1_segment_annotations = _build_final_level1_segment_records(
        visible_shapes,
        current_center_replacement_lines=current_center_replacement_lines,
        l1_center_replacement_paths=l1_center_replacement_paths,
        l0_segments=l0_segments,
        l1_segments_by_idx=l1_segments_by_idx,
    )
    adjacent_line_gaps = _collect_adjacent_segment_gap_records(final_l1_segments)
    boundaries = [
        {
            "boundary_id": idx,
            "prev_l1_idx": int(visible_shapes[idx]["l1_idx"]),
            "next_l1_idx": int(visible_shapes[idx + 1]["l1_idx"]),
            "prev_end_seg_idx": int(visible_shapes[idx]["end_idx"]),
            "next_begin_seg_idx": int(visible_shapes[idx + 1]["start_idx"]),
        }
        for idx in range(len(visible_shapes) - 1)
    ]

    bundle = {
        "source_level_id": source_layer.get("level_id"),
        "promoted_level_id": promoted_layer.get("level_id"),
        "source_depth": int(source_layer.get("depth", 0) or 0),
        "promoted_depth": int(promoted_layer.get("depth", 0) or 0),
        "workflow_path_used": promoted_layer["data"]["meta"].get("workflow_path_used"),
        "center_regions": center_regions,
        "shapes": shapes,
        "visible_shapes": visible_shapes,
        "boundaries": boundaries,
        "current_center_replacement_lines": current_center_replacement_lines,
        "l1_center_replacement_paths": l1_center_replacement_paths,
        "final_segments": final_l1_segments,
        "final_segment_annotations": final_l1_segment_annotations,
        "adjacent_segment_gap_count": len(adjacent_line_gaps),
        "adjacent_segment_gaps": adjacent_line_gaps,
        "final_l1_segments": final_l1_segments,
        "final_l1_segment_annotations": final_l1_segment_annotations,
        "adjacent_line_gap_count": len(adjacent_line_gaps),
        "adjacent_line_gaps": adjacent_line_gaps,
        "l0_segments": l0_segments,
        "l1_segments": l1_segments,
        "extreme_joint_rule": "adjacent_line_endpoint_share_extreme",
    }
    return bundle


def build_final_promoted_bundle(
    payload: Mapping[str, Any],
    *,
    source_depth: int = 0,
) -> dict[str, Any]:
    layers = list(payload.get("layers") or [])
    if len(layers) <= int(source_depth) + 1:
        raise RuntimeError(f"recursive payload has no promoted layer after depth {source_depth}")
    return build_final_promoted_bundle_from_layers(
        layers[int(source_depth)],
        layers[int(source_depth) + 1],
    )


__all__ = [
    "_apply_adjacent_center_anchor_rules",
    "_apply_trend_edge_extreme_rules",
    "_build_current_center_replacement_lines",
    "_build_final_l1_segments",
    "_build_l1_center_replacement_paths",
    "_collect_adjacent_line_gap_records",
    "_merge_direction_switch_center_into_right_trend",
    "_share_joint_extreme_between_adjacent_trends",
    "build_final_promoted_bundle",
    "build_final_promoted_bundle_from_layers",
    "build_final_level1_bundle",
]
