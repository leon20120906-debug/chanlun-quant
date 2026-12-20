from __future__ import annotations

import json
from collections import Counter
import os
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.l0_movement_classifier import (
    analyze_l0_preliminary_trend_complexity,
    assign_l0_midpoint_trend_extreme_boundaries,
    classify_l0_center_fluctuation_trends,
    classify_l0_center_zd_zg_movement_trends,
    build_l0_stage1_same_level_trends_after_upgrade_a,
    classify_l0_same_level_walks,
    confirm_l1_segments_from_l0_same_level_walks,
    split_l0_stage1_pending_ggdd_parent_trends,
    classify_l0_post_upgrade_a_split_ggdd_overlaps,
    classify_l0_stateful_center_preliminary_trends,
    classify_l0_internal_center_shapes,
    classify_l0_center_interval_trends,
    classify_l0_center_midpoint_trends,
    audit_l0_complex_center_simple_walk_splits,
    audit_l0_stage3_mixed_fragment_recomposition,
    audit_l0_stage4_non_frozen_third_bsp_recomposition,
    collapse_l0_centers_when_previous_contains_next,
    deduplicate_l0_centers_by_price_range,
    detect_all_l0_center_candidates,
    _detect_complete_walk_internal_centers,
    detect_l0_center_third_bsps,
    detect_l0_centers,
    detect_non_overlapping_l0_centers,
    normalize_l0_extreme_boundary_trends,
    refine_l0_preliminary_trends_with_main_complex_flow,
    refine_l0_preliminary_trends_with_frozen_parent_main_flow,
    refine_l0_preliminary_trends_with_monotonic_main_flow,
    rescan_l0_centers_within_preliminary_trends,
    split_l0_complex_internal_centers_by_fixed_edges,
    split_l0_preliminary_overlap_complex_trends,
    _walk_structure_violations,
)
from chan_recursive_engine.pipeline.same_level_recursive import (
    classify_same_level_recursive,
    project_confirmed_walks_to_next_level,
)
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks


REPO_ROOT = Path(__file__).resolve().parents[2]


def _seg(idx: int, low: float, high: float, direction: str | None = None) -> dict:
    direction = direction or ("UP" if idx % 2 == 0 else "DOWN")
    p1, p2 = (low, high) if direction == "UP" else (high, low)
    return {
        "idx": idx,
        "begin_idx": idx,
        "end_idx": idx + 1,
        "t1": f"2026-01-01 00:{idx:02d}:00",
        "t2": f"2026-01-01 00:{idx + 1:02d}:00",
        "p1": p1,
        "p2": p2,
        "low": low,
        "high": high,
        "dir": direction,
        "is_sure": True,
    }


def _payload_segments(payload: dict) -> list[dict]:
    if isinstance(payload.get("segments"), list):
        return payload["segments"]
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("segments"), list):
        return data["segments"]
    return []



def _raw_center(center_id: int, midpoint: float, start_pos: int) -> dict:
    return {
        "center_id": center_id,
        "start_pos": start_pos,
        "end_pos": start_pos + 3,
        "start_seg_idx": start_pos,
        "end_seg_idx": start_pos + 3,
        "segment_indices": [start_pos, start_pos + 1, start_pos + 2, start_pos + 3],
        "segment_count": 4,
        "zd": midpoint - 1,
        "zg": midpoint + 1,
    }


def test_center_midpoints_split_into_up_and_down_runs_with_shared_pivot() -> None:
    payload = classify_l0_center_midpoint_trends([
        _raw_center(0, 10, 0),
        _raw_center(1, 9, 1),
        _raw_center(2, 8, 2),
        _raw_center(3, 9, 3),
        _raw_center(4, 10, 4),
    ])

    assert [trend["direction"] for trend in payload["trends"]] == ["down", "up"]
    assert [trend["center_ids"] for trend in payload["trends"]] == [[0, 1, 2], [2, 3, 4]]
    assert payload["trends"][0]["end_center_id"] == payload["trends"][1]["start_center_id"] == 2


def test_equal_center_midpoints_do_not_create_a_new_direction() -> None:
    payload = classify_l0_center_midpoint_trends([
        _raw_center(0, 10, 0),
        _raw_center(1, 10, 1),
        _raw_center(2, 11, 2),
        _raw_center(3, 11, 3),
        _raw_center(4, 12, 4),
    ])

    assert payload["trend_count"] == 1
    assert payload["trends"][0]["direction"] == "up"
    assert payload["trends"][0]["center_ids"] == [0, 1, 2, 3, 4]


def test_center_interval_trends_require_full_non_overlap_for_direction() -> None:
    payload = classify_l0_center_interval_trends([
        {**_raw_center(0, 10, 0), "zd": 9, "zg": 11},
        {**_raw_center(1, 11, 1), "zd": 10, "zg": 12},
        {**_raw_center(2, 14, 2), "zd": 13, "zg": 15},
        {**_raw_center(3, 13, 3), "zd": 12, "zg": 14},
        {**_raw_center(4, 9, 4), "zd": 8, "zg": 10},
    ])

    assert payload["relation_counts"] == {"up": 1, "down": 1, "overlap": 2}
    assert [trend["direction"] for trend in payload["trends"]] == ["up", "down"]
    assert [trend["center_ids"] for trend in payload["trends"]] == [[0, 1, 2, 3], [3, 4]]


def test_center_interval_overlap_does_not_create_false_direction() -> None:
    payload = classify_l0_center_interval_trends([
        {**_raw_center(0, 10, 0), "zd": 9, "zg": 11},
        {**_raw_center(1, 11, 1), "zd": 10, "zg": 12},
        {**_raw_center(2, 10, 2), "zd": 8, "zg": 12},
    ])

    assert payload["trend_count"] == 0
    assert payload["relation_counts"] == {"up": 0, "down": 0, "overlap": 2}


def test_center_fluctuation_trends_use_dd_down_then_gg_up_priority() -> None:
    payload = classify_l0_center_fluctuation_trends([
        {**_raw_center(0, 10, 0), "range_low": 8, "range_high": 12},
        {**_raw_center(1, 11, 1), "range_low": 9, "range_high": 13},
        {**_raw_center(2, 12, 2), "range_low": 8, "range_high": 14},
        {**_raw_center(3, 9, 3), "range_low": 7, "range_high": 11},
    ])

    assert payload["relation_counts"] == {"up": 1, "down": 2, "neutral": 0}
    assert [trend["direction"] for trend in payload["trends"]] == ["up", "down"]
    assert [trend["center_ids"] for trend in payload["trends"]] == [[0, 1], [1, 2, 3]]


def test_center_zd_zg_movement_trends_use_zd_down_then_zg_up_priority() -> None:
    payload = classify_l0_center_zd_zg_movement_trends([
        {**_raw_center(0, 10, 0), "zd": 9, "zg": 11},
        {**_raw_center(1, 11, 1), "zd": 10, "zg": 12},
        {**_raw_center(2, 12, 2), "zd": 9, "zg": 13},
        {**_raw_center(3, 9, 3), "zd": 8, "zg": 10},
    ])

    assert payload["relation_counts"] == {"up": 1, "down": 2, "neutral": 0}
    assert [trend["direction"] for trend in payload["trends"]] == ["up", "down"]
    assert [trend["center_ids"] for trend in payload["trends"]] == [[0, 1], [1, 2, 3]]


def test_stateful_center_preliminary_trends_include_extended_centers() -> None:
    centers = [
        {**_raw_center(0, 10, 0), "segment_count": 7, "segment_indices": list(range(7)), "end_pos": 6, "end_seg_idx": 6},
        {**_raw_center(1, 11, 8), "segment_count": 10, "segment_indices": list(range(8, 18)), "end_pos": 17, "end_seg_idx": 17},
        {**_raw_center(2, 9, 19), "segment_count": 5, "segment_indices": list(range(19, 24)), "end_pos": 23, "end_seg_idx": 23},
    ]

    payload = classify_l0_stateful_center_preliminary_trends(centers)

    assert payload["center_count"] == 3
    assert payload["relation_counts"] == {"up": 1, "down": 1, "neutral": 0}
    assert [trend["direction"] for trend in payload["trends"]] == ["up", "down"]
    assert [trend["center_ids"] for trend in payload["trends"]] == [[0, 1], [1, 2]]


def test_stateful_center_preliminary_trends_skip_previous_center_contained_by_next() -> None:
    centers = [
        {**_raw_center(0, 10, 0), "zd": 9, "zg": 10},
        {**_raw_center(1, 12, 5), "zd": 11, "zg": 12},
        {**_raw_center(2, 12, 10), "zd": 10.5, "zg": 13},
    ]

    payload = classify_l0_stateful_center_preliminary_trends(centers)

    assert payload["trend_count"] == 1
    assert payload["trends"][0]["direction"] == "up"
    assert payload["trends"][0]["center_ids"] == [0, 1, 2]
    assert payload["relation_audit"][1] == {
        "current_center_id": 2,
        "comparison_center_id": 0,
        "skipped_contained_center_ids": [1],
        "direction": "up",
    }


def test_duplicate_center_price_ranges_keep_only_the_earliest_center() -> None:
    centers = [
        _raw_center(8, 10, 8),
        _raw_center(2, 10, 2),
        _raw_center(5, 12, 5),
        _raw_center(6, 12, 6),
    ]

    payload = deduplicate_l0_centers_by_price_range(centers)

    assert [center["center_id"] for center in payload["centers"]] == [2, 5]
    assert payload["duplicate_center_count"] == 2
    assert payload["removed_duplicate_center_ids"] == [6, 8]


def test_previous_center_containing_next_keeps_only_next_center() -> None:
    centers = [
        {**_raw_center(0, 10, 0), "zd": 8, "zg": 12},
        {**_raw_center(1, 10, 1), "zd": 9, "zg": 11},
        {**_raw_center(2, 14, 2), "zd": 13, "zg": 15},
    ]

    payload = collapse_l0_centers_when_previous_contains_next(centers)

    assert [center["center_id"] for center in payload["centers"]] == [1, 2]
    assert payload["removed_containing_center_ids"] == [0]


def test_previous_contains_next_collapse_rechecks_new_adjacent_pair() -> None:
    centers = [
        {**_raw_center(0, 10, 0), "zd": 6, "zg": 14},
        {**_raw_center(1, 10, 1), "zd": 7, "zg": 13},
        {**_raw_center(2, 10, 2), "zd": 8, "zg": 12},
    ]

    payload = collapse_l0_centers_when_previous_contains_next(centers)

    assert [center["center_id"] for center in payload["centers"]] == [2]
    assert payload["removed_containing_center_ids"] == [0, 1]


def test_down_trend_uses_start_center_highest_seg_and_end_center_lowest_seg() -> None:
    segments = [
        _seg(0, 8, 10),
        _seg(1, 9, 13),
        _seg(2, 8.5, 12),
        _seg(3, 9, 11),
        _seg(4, 5, 8),
        _seg(5, 3, 7),
        _seg(6, 4, 8),
        _seg(7, 4.5, 7.5),
    ]
    centers = [
        _raw_center(0, 10, 0),
        _raw_center(1, 6, 4),
    ]
    trends = [{"trend_id": 0, "direction": "down", "start_center_id": 0, "end_center_id": 1}]

    payload = assign_l0_midpoint_trend_extreme_boundaries(segments, centers, trends)

    trend = payload["trends"][0]
    assert trend["start_extreme_type"] == "high"
    assert trend["start_seg_idx"] == 1
    assert trend["start_price"] == 13
    assert trend["end_extreme_type"] == "low"
    assert trend["end_seg_idx"] == 5
    assert trend["end_price"] == 3
    assert trend["boundary_time_order_valid"] is True


def test_up_trend_uses_start_center_lowest_seg_and_end_center_highest_seg() -> None:
    segments = [
        _seg(0, 3, 8),
        _seg(1, 4, 7),
        _seg(2, 5, 9),
        _seg(3, 4.5, 8),
        _seg(4, 9, 12),
        _seg(5, 10, 15),
        _seg(6, 11, 14),
        _seg(7, 10, 13),
    ]
    centers = [
        _raw_center(0, 6, 0),
        _raw_center(1, 12, 4),
    ]
    trends = [{"trend_id": 0, "direction": "up", "start_center_id": 0, "end_center_id": 1}]

    trend = assign_l0_midpoint_trend_extreme_boundaries(segments, centers, trends)["trends"][0]

    assert trend["start_extreme_type"] == "low"
    assert trend["start_seg_idx"] == 0
    assert trend["start_price"] == 3
    assert trend["end_extreme_type"] == "high"
    assert trend["end_seg_idx"] == 5
    assert trend["end_price"] == 15
    assert trend["boundary_time_order_valid"] is True


def test_extreme_boundary_normalization_removes_reverse_and_merges_same_direction_overlap() -> None:
    trends = [
        {"trend_id": 12, "direction": "down", "start_point_pos": 131, "end_point_pos": 136, "start_price": 10, "end_price": 8},
        {"trend_id": 13, "direction": "up", "start_point_pos": 136, "end_point_pos": 137, "start_price": 8, "end_price": 9},
        {"trend_id": 14, "direction": "down", "start_point_pos": 137, "end_point_pos": 136, "start_price": 9, "end_price": 8},
        {"trend_id": 15, "direction": "up", "start_point_pos": 136, "end_point_pos": 143, "start_price": 8, "end_price": 12},
    ]

    payload = normalize_l0_extreme_boundary_trends(trends)

    assert payload["removed_reverse_trend_ids"] == [14]
    assert [trend["direction"] for trend in payload["trends"]] == ["down", "up"]
    assert payload["trends"][1]["source_trend_ids"] == [13, 15]
    assert payload["trends"][1]["start_point_pos"] == 136
    assert payload["trends"][1]["end_point_pos"] == 143


def test_extreme_boundary_normalization_keeps_larger_containing_same_direction_trend() -> None:
    trends = [
        {"trend_id": 1, "direction": "up", "start_point_pos": 10, "end_point_pos": 20, "start_price": 8, "end_price": 12},
        {"trend_id": 2, "direction": "up", "start_point_pos": 12, "end_point_pos": 15, "start_price": 9, "end_price": 10},
    ]

    payload = normalize_l0_extreme_boundary_trends(trends)

    assert payload["trend_count"] == 1
    assert payload["trends"][0]["start_point_pos"] == 10
    assert payload["trends"][0]["end_point_pos"] == 20
    assert payload["trends"][0]["source_trend_ids"] == [1, 2]


def test_extreme_boundary_normalization_merges_until_stable() -> None:
    trends = [
        {"trend_id": 1, "direction": "down", "start_point_pos": 10, "end_point_pos": 14, "start_price": 12, "end_price": 10},
        {"trend_id": 2, "direction": "down", "start_point_pos": 13, "end_point_pos": 18, "start_price": 11, "end_price": 9},
        {"trend_id": 3, "direction": "down", "start_point_pos": 17, "end_point_pos": 22, "start_price": 10, "end_price": 8},
    ]

    payload = normalize_l0_extreme_boundary_trends(trends)

    assert payload["trend_count"] == 1
    assert payload["trends"][0]["source_trend_ids"] == [1, 2, 3]
    assert payload["trends"][0]["start_point_pos"] == 10
    assert payload["trends"][0]["end_point_pos"] == 22


def test_rescan_centers_inside_up_preliminary_trend_requires_down_first_core_seg() -> None:
    segments = [
        _seg(0, 9, 13, "UP"),  # rejected: up trend center cannot start with UP seg
        _seg(1, 9, 13, "DOWN"),
        _seg(2, 7, 11, "UP"),
        _seg(3, 9.5, 14, "DOWN"),  # core => [9.5, 11]
        _seg(4, 10.5, 15),  # overlaps fixed center, extend
        _seg(5, 10.8, 16),  # overlaps fixed center, extend
        _seg(6, 20, 24),  # leaves center
        _seg(7, 21, 25, "DOWN"),
        _seg(8, 22, 26, "UP"),
        _seg(9, 22.5, 27, "DOWN"),  # next core => [22.5, 24]
    ]
    trends = [{
        "normalized_trend_id": 7,
        "direction": "up",
        "start_seg_idx": 0,
        "end_seg_idx": 9,
    }]

    payload = rescan_l0_centers_within_preliminary_trends(segments, trends)

    assert payload["center_count"] == 2
    first, second = payload["centers"]
    assert first["parent_trend_id"] == second["parent_trend_id"] == 7
    assert first["core_segment_indices"] == [1, 2, 3]
    assert first["extension_segment_indices"] == [4, 5]
    assert first["segment_indices"] == [1, 2, 3, 4, 5]
    assert (first["zd"], first["zg"]) == (9.5, 11)
    assert second["core_segment_indices"] == [7, 8, 9]


def test_rescan_centers_inside_down_preliminary_trend_requires_up_first_core_seg() -> None:
    segments = [
        _seg(0, 8, 12, "DOWN"),
        _seg(1, 9, 13, "UP"),
        _seg(2, 7, 11, "DOWN"),
        _seg(3, 9.5, 14, "UP"),
    ]
    trends = [{"normalized_trend_id": 0, "direction": "down", "start_seg_idx": 0, "end_seg_idx": 3}]

    center = rescan_l0_centers_within_preliminary_trends(segments, trends)["centers"][0]

    assert center["core_segment_indices"] == [1, 2, 3]


def test_rescan_center_first_seg_is_opposite_actual_parent_first_seg_not_parent_label() -> None:
    segments = [
        _seg(0, 8, 12, "DOWN"),  # actual parent first direction is DOWN
        _seg(1, 9, 13, "DOWN"),  # overlaps, but cannot start center
        _seg(2, 9, 12, "UP"),    # first valid opposite-direction center start
        _seg(3, 8, 11, "DOWN"),
        _seg(4, 9.5, 14, "UP"),
    ]
    trends = [{"normalized_trend_id": 0, "direction": "down", "start_seg_idx": 0, "end_seg_idx": 4}]

    payload = rescan_l0_centers_within_preliminary_trends(segments, trends, core_segment_count=3)

    assert payload["centers"][0]["core_segment_indices"] == [2, 3, 4]
    assert payload["parent_trend_centers"][0]["first_segment_direction"] == "down"
    assert (
        payload["rules"]["core_first_segment_direction"]
        == "candidate_first_seg_must_be_opposite_to_actual_first_seg_of_parent_trend"
    )


def test_rescan_centers_keeps_parent_scoped_centers_even_when_boundary_segments_are_shared() -> None:
    segments = [_seg(idx, 8, 12) for idx in range(10)]
    trends = [
        {"normalized_trend_id": 0, "direction": "down", "start_seg_idx": 0, "end_seg_idx": 5},
        {"normalized_trend_id": 1, "direction": "up", "start_seg_idx": 4, "end_seg_idx": 9},
    ]

    payload = rescan_l0_centers_within_preliminary_trends(segments, trends)

    assert payload["center_count"] == 2
    assert [row["parent_trend_id"] for row in payload["centers"]] == [0, 1]
    assert payload["removed_cross_parent_center_count"] == 0
    assert payload["removed_cross_parent_centers"] == []
    assert payload["parent_trend_centers"][0]["start_pos"] == 0
    assert payload["parent_trend_centers"][0]["end_pos"] == 5
    assert payload["parent_trend_centers"][1]["start_pos"] == 6
    assert payload["parent_trend_centers"][1]["end_pos"] == 9
    assert payload["centers"][1]["segment_indices"] == [7, 8, 9]


def test_rescan_centers_uses_non_overlapping_parent_intervals_before_center_detection() -> None:
    segments = [_seg(idx, 8, 12) for idx in range(8)]
    trends = [
        {"normalized_trend_id": 0, "direction": "down", "start_seg_idx": 0, "end_seg_idx": 4},
        {"normalized_trend_id": 1, "direction": "up", "start_seg_idx": 3, "end_seg_idx": 7},
    ]

    payload = rescan_l0_centers_within_preliminary_trends(segments, trends)

    parent_ranges = [(row["start_pos"], row["end_pos"]) for row in payload["parent_trend_centers"]]
    assert parent_ranges == [(0, 4), (5, 7)]
    used_by_parent: dict[int, set[int]] = {}
    for center in payload["centers"]:
        used_by_parent.setdefault(center["parent_trend_id"], set()).update(center["segment_indices"])
    assert used_by_parent.get(0, set()).isdisjoint(used_by_parent.get(1, set()))


def test_internal_center_shape_classifies_l0_and_upgrade_a_by_segment_count() -> None:
    payload = {
        "centers": [
            {"center_id": 0, "parent_trend_id": 0, "start_pos": 0, "end_pos": 7, "segment_count": 8, "zd": 9, "zg": 10},
            {"center_id": 1, "parent_trend_id": 0, "start_pos": 9, "end_pos": 17, "segment_count": 9, "zd": 12, "zg": 13},
        ],
        "parent_trend_centers": [{"parent_trend_id": 0, "center_ids": [0, 1]}],
    }

    result = classify_l0_internal_center_shapes(payload)

    assert [row["base_center_type"] for row in result["centers"]] == ["l0_center", "upgrade_center_a"]
    assert result["l0_center_count"] == 1
    assert result["upgrade_a_center_count"] == 1


def test_internal_center_shape_builds_upgrade_b_for_adjacent_price_overlap_only_within_parent() -> None:
    payload = {
        "segments": [
            _seg(0, 8, 12), _seg(1, 9, 11), _seg(2, 9, 11), _seg(3, 9, 11),
            _seg(4, 10.5, 14), _seg(5, 11, 13), _seg(6, 11, 13), _seg(7, 11, 13),
            _seg(8, 12.5, 15), _seg(9, 13, 14), _seg(10, 13, 14), _seg(11, 13, 14),
            _seg(12, 13, 16), _seg(13, 14, 15), _seg(14, 14, 15), _seg(15, 14, 15),
        ],
        "centers": [
            {"center_id": 0, "parent_trend_id": 0, "start_pos": 0, "end_pos": 3, "segment_count": 4, "segment_indices": [0, 1, 2, 3], "zd": 9, "zg": 11},
            {"center_id": 1, "parent_trend_id": 0, "start_pos": 4, "end_pos": 7, "segment_count": 4, "segment_indices": [4, 5, 6, 7], "zd": 11, "zg": 13},
            {"center_id": 2, "parent_trend_id": 0, "start_pos": 8, "end_pos": 11, "segment_count": 4, "segment_indices": [8, 9, 10, 11], "zd": 13, "zg": 14},
            {"center_id": 3, "parent_trend_id": 1, "start_pos": 12, "end_pos": 15, "segment_count": 4, "segment_indices": [12, 13, 14, 15], "zd": 14, "zg": 15},
        ],
        "parent_trend_centers": [
            {"parent_trend_id": 0, "center_ids": [0, 1, 2]},
            {"parent_trend_id": 1, "center_ids": [3]},
        ],
    }

    result = classify_l0_internal_center_shapes(payload)

    assert [(row["left_center_id"], row["right_center_id"]) for row in result["upgrade_b_pairs"]] == [(0, 1), (1, 2)]
    assert result["centers"][0]["dd"] == 8
    assert result["centers"][0]["gg"] == 12
    assert result["upgrade_b_pairs"][0]["overlap_dd"] == 10.5
    assert result["upgrade_b_pairs"][0]["overlap_gg"] == 12
    assert result["upgrade_b_group_count"] == 1
    assert result["upgrade_b_groups"][0]["center_ids"] == [0, 1, 2]
    assert result["centers"][3]["upgrade_b_group_ids"] == []


def test_internal_center_shape_uses_gg_dd_not_zd_zg_for_upgrade_b_overlap() -> None:
    payload = {
        "segments": [
            _seg(0, 8, 15), _seg(1, 9, 10), _seg(2, 9, 10),
            _seg(3, 12, 16), _seg(4, 12, 13), _seg(5, 12, 13),
        ],
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_pos": 0,
                "end_pos": 2,
                "segment_count": 3,
                "segment_indices": [0, 1, 2],
                "zd": 9,
                "zg": 10,
            },
            {
                "center_id": 1,
                "parent_trend_id": 0,
                "start_pos": 3,
                "end_pos": 5,
                "segment_count": 3,
                "segment_indices": [3, 4, 5],
                "zd": 12,
                "zg": 13,
            },
        ],
        "parent_trend_centers": [{"parent_trend_id": 0, "center_ids": [0, 1]}],
    }

    result = classify_l0_internal_center_shapes(payload)

    assert result["centers"][0]["zg"] < result["centers"][1]["zd"]
    assert result["centers"][0]["gg"] == 15
    assert result["centers"][1]["dd"] == 12
    assert result["upgrade_b_pair_count"] == 1
    assert result["upgrade_b_pairs"][0]["overlap_dd"] == 12
    assert result["upgrade_b_pairs"][0]["overlap_gg"] == 15


def test_post_upgrade_a_overlap_uses_split_blocks_before_adjacent_ggdd_scan() -> None:
    segments = [
        _seg(0, 0, 5, "UP"), _seg(1, 1, 4, "DOWN"), _seg(2, 1, 4, "UP"),
        _seg(3, 20, 25, "DOWN"), _seg(4, 21, 24, "UP"), _seg(5, 21, 24, "DOWN"),
        _seg(6, 40, 50, "UP"), _seg(7, 41, 49, "DOWN"), _seg(8, 41, 49, "UP"),
        _seg(9, 45, 55, "DOWN"), _seg(10, 46, 54, "UP"), _seg(11, 46, 54, "DOWN"),
    ]
    internal_payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_pos": 0,
                "end_pos": 8,
                "start_seg_idx": 0,
                "end_seg_idx": 8,
                "segment_count": 9,
                "segment_indices": list(range(0, 9)),
                "zd": 1,
                "zg": 49,
            },
            {
                "center_id": 1,
                "parent_trend_id": 0,
                "start_pos": 9,
                "end_pos": 11,
                "start_seg_idx": 9,
                "end_seg_idx": 11,
                "segment_count": 3,
                "segment_indices": [9, 10, 11],
                "zd": 46,
                "zg": 54,
            },
        ],
        "parent_trend_centers": [{"parent_trend_id": 0, "center_ids": [0, 1]}],
    }
    split_payload = {
        "complex_center_audits": [
            {
                "center_id": 0,
                "can_fully_split": True,
                "best_solutions": [
                    {
                        "blocks": [
                            {
                                "solution_block_id": 0,
                                "direction": "up",
                                "start_seg_idx": 0,
                                "end_seg_idx": 2,
                                "segment_indices": [0, 1, 2],
                                "pivot_windows": [{"segment_indices": [0, 1, 2], "zd": 1, "zg": 4}],
                            },
                            {
                                "solution_block_id": 1,
                                "direction": "down",
                                "start_seg_idx": 3,
                                "end_seg_idx": 5,
                                "segment_indices": [3, 4, 5],
                                "pivot_windows": [{"segment_indices": [3, 4, 5], "zd": 21, "zg": 24}],
                            },
                            {
                                "solution_block_id": 2,
                                "direction": "up",
                                "start_seg_idx": 6,
                                "end_seg_idx": 8,
                                "segment_indices": [6, 7, 8],
                                "pivot_windows": [{"segment_indices": [6, 7, 8], "zd": 41, "zg": 49}],
                            },
                        ]
                    }
                ],
            }
        ]
    }

    result = classify_l0_post_upgrade_a_split_ggdd_overlaps(internal_payload, split_payload)

    assert [(unit["unit_type"], unit["source_center_id"]) for unit in result["post_a_units"]] == [
        ("upgrade_a_split_block", 0),
        ("upgrade_a_split_block", 0),
        ("upgrade_a_split_block", 0),
        ("original_center", 1),
    ]
    assert result["post_a_unit_count"] == 4
    assert result["upgrade_b_pair_count"] == 1
    pair = result["upgrade_b_pairs"][0]
    left = result["post_a_units_by_id"][str(pair["left_unit_id"])]
    right = result["post_a_units_by_id"][str(pair["right_unit_id"])]
    assert left["source_center_id"] == 0
    assert left["source_block_id"] == 2
    assert right["source_center_id"] == 1
    assert pair["overlap_dd"] == 45
    assert pair["overlap_gg"] == 50


def test_post_upgrade_a_overlap_skips_pairs_inside_same_completed_upgrade_a_split() -> None:
    segments = [
        _seg(0, 0, 10, "UP"), _seg(1, 2, 8, "DOWN"), _seg(2, 2, 8, "UP"),
        _seg(3, 5, 15, "DOWN"), _seg(4, 6, 14, "UP"), _seg(5, 6, 14, "DOWN"),
        _seg(6, 14, 20, "UP"), _seg(7, 15, 19, "DOWN"), _seg(8, 15, 19, "UP"),
        _seg(9, 18, 25, "DOWN"), _seg(10, 19, 24, "UP"), _seg(11, 19, 24, "DOWN"),
    ]
    internal_payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_pos": 0,
                "end_pos": 8,
                "start_seg_idx": 0,
                "end_seg_idx": 8,
                "segment_count": 9,
                "segment_indices": list(range(0, 9)),
                "zd": 2,
                "zg": 19,
            },
            {
                "center_id": 1,
                "parent_trend_id": 0,
                "start_pos": 9,
                "end_pos": 11,
                "start_seg_idx": 9,
                "end_seg_idx": 11,
                "segment_count": 3,
                "segment_indices": [9, 10, 11],
                "zd": 19,
                "zg": 24,
            },
        ],
        "parent_trend_centers": [{"parent_trend_id": 0, "center_ids": [0, 1]}],
    }
    split_payload = {
        "complex_center_audits": [
            {
                "center_id": 0,
                "can_fully_split": True,
                "best_solutions": [
                    {
                        "blocks": [
                            {
                                "solution_block_id": 0,
                                "direction": "up",
                                "start_seg_idx": 0,
                                "end_seg_idx": 2,
                                "segment_indices": [0, 1, 2],
                                "pivot_windows": [{"segment_indices": [0, 1, 2], "zd": 2, "zg": 8}],
                            },
                            {
                                "solution_block_id": 1,
                                "direction": "down",
                                "start_seg_idx": 3,
                                "end_seg_idx": 5,
                                "segment_indices": [3, 4, 5],
                                "pivot_windows": [{"segment_indices": [3, 4, 5], "zd": 6, "zg": 14}],
                            },
                            {
                                "solution_block_id": 2,
                                "direction": "up",
                                "start_seg_idx": 6,
                                "end_seg_idx": 8,
                                "segment_indices": [6, 7, 8],
                                "pivot_windows": [{"segment_indices": [6, 7, 8], "zd": 15, "zg": 19}],
                            },
                        ]
                    }
                ],
            }
        ]
    }

    result = classify_l0_post_upgrade_a_split_ggdd_overlaps(internal_payload, split_payload)

    assert result["upgrade_b_pair_count"] == 1
    pair = result["upgrade_b_pairs"][0]
    assert pair["left_label"] == "C0.2"
    assert pair["right_label"] == "C1"
    assert pair["left_source_center_id"] == 0
    assert pair["right_source_center_id"] == 1
    assert result["upgrade_b_groups"][0]["unit_labels"] == ["C0.2", "C1"]


def test_stage1_same_level_trends_land_upgrade_a_splits_and_leave_overlap_parent_residual_pending() -> None:
    segments = [
        _seg(0, 0, 8, "UP"), _seg(1, 1, 7, "DOWN"), _seg(2, 1, 7, "UP"),
        _seg(3, 5, 10, "DOWN"), _seg(4, 5, 9, "UP"), _seg(5, 5, 9, "DOWN"),
        _seg(6, 20, 25, "UP"), _seg(7, 21, 24, "DOWN"), _seg(8, 21, 24, "UP"),
        _seg(9, 30, 35, "DOWN"), _seg(10, 31, 34, "UP"), _seg(11, 31, 34, "DOWN"),
        _seg(12, 40, 45, "UP"), _seg(13, 41, 44, "DOWN"), _seg(14, 41, 44, "UP"),
    ]
    internal_payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_pos": 0,
                "end_pos": 2,
                "start_seg_idx": 0,
                "end_seg_idx": 2,
                "segment_count": 3,
                "segment_indices": [0, 1, 2],
                "zd": 1,
                "zg": 7,
            },
            {
                "center_id": 1,
                "parent_trend_id": 0,
                "start_pos": 3,
                "end_pos": 5,
                "start_seg_idx": 3,
                "end_seg_idx": 5,
                "segment_count": 3,
                "segment_indices": [3, 4, 5],
                "zd": 5,
                "zg": 9,
            },
            {
                "center_id": 2,
                "parent_trend_id": 0,
                "start_pos": 6,
                "end_pos": 14,
                "start_seg_idx": 6,
                "end_seg_idx": 14,
                "segment_count": 9,
                "segment_indices": list(range(6, 15)),
                "zd": 21,
                "zg": 44,
            },
        ],
        "parent_trend_centers": [{"parent_trend_id": 0, "start_seg_idx": 0, "end_seg_idx": 14, "center_ids": [0, 1, 2]}],
    }
    split_payload = {
        "complex_center_audits": [
            {
                "center_id": 2,
                "can_fully_split": True,
                "best_solutions": [
                    {
                        "blocks": [
                            {"solution_block_id": 0, "direction": "up", "start_seg_idx": 6, "end_seg_idx": 8, "segment_indices": [6, 7, 8]},
                            {"solution_block_id": 1, "direction": "down", "start_seg_idx": 9, "end_seg_idx": 11, "segment_indices": [9, 10, 11]},
                            {"solution_block_id": 2, "direction": "up", "start_seg_idx": 12, "end_seg_idx": 14, "segment_indices": [12, 13, 14]},
                        ]
                    }
                ],
            }
        ]
    }

    result = build_l0_stage1_same_level_trends_after_upgrade_a(internal_payload, split_payload)

    assert [(row["source_type"], row["start_seg_idx"], row["end_seg_idx"]) for row in result["stage1_trends"]] == [
        ("parent_residual", 0, 5),
        ("upgrade_a_split", 6, 8),
        ("upgrade_a_split", 9, 11),
        ("upgrade_a_split", 12, 14),
    ]
    assert result["stage1_trend_count"] == 4
    assert result["upgrade_a_split_trend_count"] == 3
    assert result["parent_residual_trend_count"] == 1
    assert result["pending_ggdd_overlap_stage1_trend_count"] == 1
    pending = result["pending_ggdd_overlap_groups"][0]
    assert pending["stage1_trend_id"] == 0
    assert pending["unit_labels"] == ["C0", "C1"]


def test_stage1_rebalances_adjacent_upgrade_a_blocks_to_better_extreme_boundary() -> None:
    raw_ranges = [
        (1.02378, 1.02768, "DOWN"),
        (1.02378, 1.02545, "UP"),
        (1.02417, 1.02545, "DOWN"),
        (1.02417, 1.02653, "UP"),
        (1.02492, 1.02653, "DOWN"),
        (1.02492, 1.02645, "UP"),
        (1.02511, 1.02645, "DOWN"),
        (1.02511, 1.02627, "UP"),
        (1.02388, 1.02627, "DOWN"),
        (1.02388, 1.02545, "UP"),
        (1.02417, 1.02545, "DOWN"),
        (1.02417, 1.03036, "UP"),
        (1.02784, 1.03036, "DOWN"),
        (1.02784, 1.03079, "UP"),
        (1.02991, 1.03079, "DOWN"),
        (1.02991, 1.03043, "UP"),
        (1.02947, 1.03043, "DOWN"),
        (1.02947, 1.03045, "UP"),
        (1.02913, 1.03045, "DOWN"),
        (1.02913, 1.03164, "UP"),
        (1.02935, 1.03164, "DOWN"),
        (1.02935, 1.03134, "UP"),
        (1.02999, 1.03134, "DOWN"),
        (1.02999, 1.03118, "UP"),
        (1.02927, 1.03118, "DOWN"),
        (1.02927, 1.03537, "UP"),
    ]
    segments = [_seg(idx, low, high, direction) for idx, (low, high, direction) in enumerate(raw_ranges)]
    internal_payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 11,
                "parent_trend_id": 3,
                "start_seg_idx": 0,
                "end_seg_idx": 11,
                "segment_indices": list(range(0, 12)),
                "segment_count": 12,
                "zd": 1.02417,
                "zg": 1.02545,
            },
            {
                "center_id": 12,
                "parent_trend_id": 3,
                "start_seg_idx": 12,
                "end_seg_idx": 25,
                "segment_indices": list(range(12, 26)),
                "segment_count": 14,
                "zd": 1.02991,
                "zg": 1.03036,
            },
        ],
        "parent_trend_centers": [
            {
                "parent_trend_id": 3,
                "start_seg_idx": 0,
                "end_seg_idx": 25,
                "center_ids": [11, 12],
            }
        ],
    }
    split_payload = {
        "complex_center_audits": [
            {
                "center_id": 11,
                "can_fully_split": True,
                "best_solutions": [
                    {
                        "blocks": [
                            {"solution_block_id": 0, "start_seg_idx": 0, "end_seg_idx": 6, "segment_indices": list(range(0, 7)), "segment_count": 7, "direction": "down"},
                            {"solution_block_id": 1, "start_seg_idx": 7, "end_seg_idx": 11, "segment_indices": list(range(7, 12)), "segment_count": 5, "direction": "up"},
                        ]
                    }
                ],
            },
            {
                "center_id": 12,
                "can_fully_split": True,
                "best_solutions": [
                    {
                        "blocks": [
                            {"solution_block_id": 0, "start_seg_idx": 12, "end_seg_idx": 18, "segment_indices": list(range(12, 19)), "segment_count": 7, "direction": "down"},
                            {"solution_block_id": 1, "start_seg_idx": 19, "end_seg_idx": 25, "segment_indices": list(range(19, 26)), "segment_count": 7, "direction": "up"},
                        ]
                    }
                ],
            },
        ]
    }

    result = build_l0_stage1_same_level_trends_after_upgrade_a(internal_payload, split_payload)

    assert [(row["label"], row["start_seg_idx"], row["end_seg_idx"], row["segment_count"]) for row in result["stage1_trends"]] == [
        ("C11.0", 0, 6, 7),
        ("C11.1", 7, 11, 5),
        ("C12.0", 12, 18, 7),
        ("C12.1", 19, 25, 7),
    ]
    for row in result["stage1_trends"]:
        assert int(row["segment_count"]) >= 3 and int(row["segment_count"]) % 2 == 1
        assert _walk_structure_violations(row["segment_indices"], {int(seg["idx"]): seg for seg in segments}) == []


def test_stage1_splits_ordinary_up_parent_when_internal_center_has_third_sell() -> None:
    raw_ranges = [
        (1.03874, 1.04284, "UP"),
        (1.04184, 1.04284, "DOWN"),
        (1.04184, 1.04263, "UP"),
        (1.04211, 1.04263, "DOWN"),
        (1.04211, 1.04269, "UP"),
        (1.04169, 1.04269, "DOWN"),
        (1.04169, 1.04221, "UP"),
        (1.04013, 1.04221, "DOWN"),  # leaves below C24 ZD by endpoint
        (1.04013, 1.04114, "UP"),    # rebounds below C24 ZD: third sell
        (1.03896, 1.04114, "DOWN"),
        (1.03896, 1.04670, "UP"),
    ]
    segments = [_seg(idx, low, high, direction) for idx, (low, high, direction) in enumerate(raw_ranges)]
    internal_payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 24,
                "parent_trend_id": 13,
                "start_seg_idx": 1,
                "end_seg_idx": 7,
                "core_start_seg_idx": 1,
                "core_end_seg_idx": 3,
                "segment_indices": list(range(1, 8)),
                "segment_count": 7,
                "zd": 1.04211,
                "zg": 1.04263,
            }
        ],
        "parent_trend_centers": [
            {
                "parent_trend_id": 13,
                "direction": "up",
                "start_seg_idx": 0,
                "end_seg_idx": 10,
                "center_ids": [24],
            }
        ],
    }
    split_payload = {"complex_center_audits": []}

    result = build_l0_stage1_same_level_trends_after_upgrade_a(internal_payload, split_payload)

    assert [(row["source_type"], row["start_seg_idx"], row["end_seg_idx"], row["direction"]) for row in result["stage1_trends"]] == [
        ("third_bsp_refined", 0, 4, "up"),
        ("third_bsp_refined", 5, 7, "down"),
        ("third_bsp_refined", 8, 10, "up"),
    ]
    assert result["third_bsp_refined_trend_count"] == 3
    assert result["third_bsp_refinement_event_count"] == 1
    assert result["stage1_trends"][0]["third_bsp_trigger"]["bsp_type"] == "third_sell"
    assert result["stage1_trends"][0]["third_bsp_trigger"]["pivot_seg_idx"] == 8


def test_pending_ggdd_parent_split_audit_only_splits_red_parent_trends_without_mutating_stage1() -> None:
    segments = [
        _seg(0, 0, 8, "UP"), _seg(1, 1, 7, "DOWN"), _seg(2, 1, 7, "UP"),
        _seg(3, 10, 18, "DOWN"), _seg(4, 11, 17, "UP"), _seg(5, 11, 17, "DOWN"),
        _seg(6, 20, 28, "UP"), _seg(7, 21, 27, "DOWN"), _seg(8, 21, 30, "UP"),
    ]
    internal_payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_seg_idx": 0,
                "end_seg_idx": 2,
                "segment_indices": [0, 1, 2],
                "segment_count": 3,
                "zd": 1,
                "zg": 7,
            },
            {
                "center_id": 1,
                "parent_trend_id": 0,
                "start_seg_idx": 3,
                "end_seg_idx": 5,
                "segment_indices": [3, 4, 5],
                "segment_count": 3,
                "zd": 11,
                "zg": 17,
            },
        ],
    }
    stage1_payload = {
        "segments": segments,
        "stage1_trends": [
            {
                "stage1_trend_id": 0,
                "parent_trend_id": 0,
                "source_type": "unchanged_parent",
                "label": "P0",
                "start_seg_idx": 0,
                "end_seg_idx": 8,
                "segment_indices": list(range(9)),
                "segment_count": 9,
                "direction": "up",
                "pending_ggdd_overlap_group_ids": [0],
            },
            {
                "stage1_trend_id": 1,
                "parent_trend_id": 0,
                "source_type": "third_bsp_refined",
                "label": "P0.B0",
                "start_seg_idx": 0,
                "end_seg_idx": 2,
                "segment_indices": [0, 1, 2],
                "segment_count": 3,
                "direction": "up",
                "pending_ggdd_overlap_group_ids": [1],
            },
        ],
        "pending_ggdd_overlap_groups": [
            {
                "pending_ggdd_overlap_group_id": 0,
                "stage1_trend_id": 0,
                "center_ids": [0, 1],
                "unit_labels": ["C0", "C1"],
            },
            {
                "pending_ggdd_overlap_group_id": 1,
                "stage1_trend_id": 1,
                "center_ids": [0, 1],
                "unit_labels": ["C0", "C1"],
            },
        ],
    }

    result = split_l0_stage1_pending_ggdd_parent_trends(internal_payload, stage1_payload)

    assert result["red_parent_trend_count"] == 1
    assert result["split_red_parent_trend_count"] == 1
    assert result["red_parent_splits"][0]["source_stage1_label"] == "P0"
    assert result["red_parent_splits"][0]["split_block_ranges"] == [[0, 2], [3, 5], [6, 8]]
    assert result["red_parent_splits"][0]["coverage_type"] == "full_bounded_ggdd_simple_walks"
    assert [row["stage1_trend_id"] for row in stage1_payload["stage1_trends"]] == [0, 1]


def test_pending_ggdd_parent_split_rejects_whole_swing_that_swallows_ggdd_overlap() -> None:
    raw_ranges = [
        (1.02230, 1.02673, "UP"),
        (1.02474, 1.02673, "DOWN"),
        (1.02474, 1.02729, "UP"),
        (1.02657, 1.02729, "DOWN"),
        (1.02657, 1.02742, "UP"),
        (1.02642, 1.02742, "DOWN"),
        (1.02642, 1.02822, "UP"),
        (1.02681, 1.02822, "DOWN"),
        (1.02681, 1.02994, "UP"),
        (1.02784, 1.02994, "DOWN"),
        (1.02784, 1.03024, "UP"),
        (1.02910, 1.03024, "DOWN"),
        (1.02910, 1.03052, "UP"),
        (1.02828, 1.03052, "DOWN"),
        (1.02828, 1.03094, "UP"),
        (1.02939, 1.03094, "DOWN"),
        (1.02939, 1.03176, "UP"),
        (1.03072, 1.03176, "DOWN"),
        (1.03072, 1.03429, "UP"),
        (1.03279, 1.03429, "DOWN"),
        (1.03279, 1.04320, "UP"),
        (1.03913, 1.04320, "DOWN"),
        (1.03913, 1.04358, "UP"),
    ]
    segments = [_seg(idx, low, high, direction) for idx, (low, high, direction) in enumerate(raw_ranges)]
    internal_payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 1,
                "start_seg_idx": 1,
                "end_seg_idx": 6,
                "segment_indices": list(range(1, 7)),
                "segment_count": 6,
                "zd": 1.02657,
                "zg": 1.02673,
            },
            {
                "center_id": 1,
                "parent_trend_id": 1,
                "start_seg_idx": 7,
                "end_seg_idx": 10,
                "segment_indices": list(range(7, 11)),
                "segment_count": 4,
                "zd": 1.02784,
                "zg": 1.02822,
            },
            {
                "center_id": 2,
                "parent_trend_id": 1,
                "start_seg_idx": 11,
                "end_seg_idx": 16,
                "segment_indices": list(range(11, 17)),
                "segment_count": 6,
                "zd": 1.02910,
                "zg": 1.03024,
            },
        ],
    }
    stage1_payload = {
        "segments": segments,
        "stage1_trends": [
            {
                "stage1_trend_id": 0,
                "parent_trend_id": 1,
                "source_type": "unchanged_parent",
                "label": "P1",
                "start_seg_idx": 0,
                "end_seg_idx": 22,
                "segment_indices": list(range(23)),
                "segment_count": 23,
                "direction": "up",
                "pending_ggdd_overlap_group_ids": [0],
            },
        ],
        "pending_ggdd_overlap_groups": [
            {
                "pending_ggdd_overlap_group_id": 0,
                "stage1_trend_id": 0,
                "center_ids": [0, 1, 2],
                "unit_labels": ["C0", "C1", "C2"],
            },
        ],
    }

    result = split_l0_stage1_pending_ggdd_parent_trends(internal_payload, stage1_payload)

    assert result["red_parent_splits"][0]["split_block_ranges"] == [[0, 6], [7, 9], [10, 20]]
    assert result["red_parent_splits"][0]["split_segment_counts"] == [7, 3, 11]
    assert all(
        count >= 3 and count % 2 == 1
        for count in result["red_parent_splits"][0]["split_segment_counts"]
    )
    assert result["red_parent_splits"][0]["coverage_type"] == "partial_bounded_ggdd_simple_walk_with_short_residual"
    assert result["red_parent_splits"][0]["uncovered_segment_indices"] == [21, 22]
    segment_by_idx = {int(seg["idx"]): seg for seg in segments}
    for block in result["red_parent_splits"][0]["split_blocks"]:
        assert int(block["segment_count"]) >= 3 and int(block["segment_count"]) % 2 == 1
        assert _walk_structure_violations(block["segment_indices"], segment_by_idx) == []


def test_pending_ggdd_parent_split_keeps_prefix_residual_when_extreme_swing_starts_later() -> None:
    raw_ranges = [
        (1.04025, 1.04237, "DOWN"),
        (1.04025, 1.04337, "UP"),
        (1.03859, 1.04337, "DOWN"),
        (1.03859, 1.03969, "UP"),
        (1.03545, 1.03969, "DOWN"),
        (1.03545, 1.03805, "UP"),
        (1.03610, 1.03805, "DOWN"),
        (1.03610, 1.03732, "UP"),
        (1.03490, 1.03732, "DOWN"),
        (1.03490, 1.03593, "UP"),
        (1.03384, 1.03593, "DOWN"),
        (1.03384, 1.03489, "UP"),
        (1.03432, 1.03489, "DOWN"),
        (1.03432, 1.03543, "UP"),
        (1.03457, 1.03543, "DOWN"),
        (1.03457, 1.03516, "UP"),
        (1.03469, 1.03516, "DOWN"),
        (1.03469, 1.03569, "UP"),
        (1.03096, 1.03569, "DOWN"),
        (1.03096, 1.03197, "UP"),
        (1.02801, 1.03197, "DOWN"),
    ]
    segments = [_seg(idx, low, high, direction) for idx, (low, high, direction) in enumerate(raw_ranges)]
    internal_payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 2,
                "start_seg_idx": 5,
                "end_seg_idx": 8,
                "segment_indices": list(range(5, 9)),
                "segment_count": 4,
                "zd": 1.03610,
                "zg": 1.03732,
            },
            {
                "center_id": 1,
                "parent_trend_id": 2,
                "start_seg_idx": 11,
                "end_seg_idx": 18,
                "segment_indices": list(range(11, 19)),
                "segment_count": 8,
                "zd": 1.03469,
                "zg": 1.03489,
            },
        ],
    }
    stage1_payload = {
        "segments": segments,
        "stage1_trends": [
            {
                "stage1_trend_id": 0,
                "parent_trend_id": 2,
                "source_type": "parent_residual",
                "label": "P2.R1",
                "start_seg_idx": 0,
                "end_seg_idx": 20,
                "segment_indices": list(range(21)),
                "segment_count": 21,
                "direction": "down",
                "pending_ggdd_overlap_group_ids": [0],
            },
        ],
        "pending_ggdd_overlap_groups": [
            {
                "pending_ggdd_overlap_group_id": 0,
                "stage1_trend_id": 0,
                "center_ids": [0, 1],
                "unit_labels": ["C0", "C1"],
            },
        ],
    }

    result = split_l0_stage1_pending_ggdd_parent_trends(internal_payload, stage1_payload)

    assert result["red_parent_splits"][0]["split_block_ranges"] == [[2, 4], [5, 7], [8, 10], [11, 17], [18, 20]]
    assert result["red_parent_splits"][0]["split_segment_counts"] == [3, 3, 3, 7, 3]
    segment_by_idx = {int(seg["idx"]): seg for seg in segments}
    for block in result["red_parent_splits"][0]["split_blocks"]:
        assert int(block["segment_count"]) >= 3 and int(block["segment_count"]) % 2 == 1
        assert _walk_structure_violations(block["segment_indices"], segment_by_idx) == []
    assert result["red_parent_splits"][0]["coverage_type"] == "partial_bounded_ggdd_simple_walk_with_short_residual"
    assert result["red_parent_splits"][0]["uncovered_segment_indices"] == [0, 1]


def test_mixed_fragment_recomposition_matches_manual_p12_p14_without_touching_ggdd() -> None:
    raw_ranges = [
        (1.04933, 1.05326, "DOWN"),  # 230
        (1.04933, 1.05070, "UP"),
        (1.04784, 1.05070, "DOWN"),
        (1.04784, 1.04935, "UP"),
        (1.04270, 1.04935, "DOWN"),
        (1.04270, 1.04558, "UP"),
        (1.04239, 1.04558, "DOWN"),
        (1.04239, 1.04388, "UP"),
        (1.04251, 1.04388, "DOWN"),
        (1.04251, 1.04423, "UP"),
        (1.04186, 1.04423, "DOWN"),
        (1.04186, 1.04435, "UP"),
        (1.04133, 1.04435, "DOWN"),
        (1.04133, 1.04306, "UP"),
        (1.04204, 1.04306, "DOWN"),
        (1.04204, 1.04399, "UP"),
        (1.04204, 1.04399, "DOWN"),
        (1.04204, 1.04377, "UP"),
        (1.04218, 1.04377, "DOWN"),
        (1.04218, 1.04336, "UP"),
        (1.04239, 1.04336, "DOWN"),
        (1.04239, 1.04297, "UP"),
        (1.04262, 1.04297, "DOWN"),
        (1.04262, 1.04337, "UP"),
        (1.04252, 1.04337, "DOWN"),
        (1.04252, 1.04352, "UP"),
        (1.04306, 1.04352, "DOWN"),
        (1.04306, 1.04430, "UP"),
        (1.04127, 1.04430, "DOWN"),
        (1.04127, 1.04299, "UP"),
        (1.03941, 1.04299, "DOWN"),
        (1.03941, 1.04077, "UP"),
        (1.03930, 1.04077, "DOWN"),
        (1.03930, 1.04279, "UP"),
        (1.03874, 1.04279, "DOWN"),
        (1.03874, 1.04284, "UP"),
        (1.04184, 1.04284, "DOWN"),
        (1.04184, 1.04263, "UP"),
        (1.04211, 1.04263, "DOWN"),
        (1.04211, 1.04269, "UP"),
        (1.04169, 1.04269, "DOWN"),
        (1.04169, 1.04221, "UP"),
        (1.04013, 1.04221, "DOWN"),
        (1.04013, 1.04114, "UP"),
        (1.03896, 1.04114, "DOWN"),
        (1.03896, 1.04670, "UP"),
        (1.04185, 1.04670, "DOWN"),
        (1.04185, 1.04383, "UP"),
        (1.04087, 1.04383, "DOWN"),
        (1.04087, 1.04318, "UP"),
        (1.03816, 1.04318, "DOWN"),  # 280
    ]
    segments = [
        _seg(idx, low, high, direction)
        for idx, (low, high, direction) in zip(range(230, 281), raw_ranges)
    ]

    def trend(trend_id: int, label: str, source_type: str, start: int, end: int, direction: str, **extra: object) -> dict:
        return {
            "stage1_trend_id": trend_id,
            "parent_trend_id": int(extra.pop("parent_trend_id", 12)),
            "source_type": source_type,
            "source_center_id": extra.pop("source_center_id", None),
            "source_block_id": extra.pop("source_block_id", None),
            "label": label,
            "start_seg_idx": start,
            "end_seg_idx": end,
            "segment_indices": list(range(start, end + 1)),
            "segment_count": end - start + 1,
            "direction": direction,
            "pending_ggdd_overlap_group_ids": [],
            **extra,
        }

    stage3_payload = {
        "segments": segments,
        "red_parent_splits": [
            {
                "source_stage1_trend_id": 99,
                "source_stage1_label": "P1",
                "split_block_ranges": [[11, 13], [14, 16], [17, 23], [24, 26], [27, 33]],
            }
        ],
        "stage1_trends": [
            trend(0, "P12.R0", "parent_residual", 230, 234, "down"),
            trend(1, "C22.0", "upgrade_a_split", 235, 241, "up", source_center_id=22, source_block_id=0),
            trend(2, "C22.1", "upgrade_a_split", 242, 248, "down", source_center_id=22, source_block_id=1),
            trend(3, "C22.2", "upgrade_a_split", 249, 255, "up", source_center_id=22, source_block_id=2),
            trend(4, "C22.3", "upgrade_a_split", 256, 260, "down", source_center_id=22, source_block_id=3),
            trend(5, "P12.R1", "parent_residual", 261, 264, "down"),
            trend(6, "P13.B0", "third_bsp_refined", 265, 269, "up", parent_trend_id=13),
            trend(7, "P13.B1", "third_bsp_refined", 270, 272, "down", parent_trend_id=13),
            trend(8, "P13.B2", "third_bsp_refined", 273, 275, "up", parent_trend_id=13),
            trend(9, "P14.R0", "parent_residual", 276, 280, "down", parent_trend_id=14),
        ],
    }

    result = audit_l0_stage3_mixed_fragment_recomposition(stage3_payload)

    assert result["mixed_recomposition_count"] == 1
    row = result["mixed_recompositions"][0]
    assert row["split_block_ranges"] == [
        [230, 242],
        [243, 245],
        [246, 248],
        [249, 255],
        [256, 260],
        [261, 265],
        [266, 272],
        [273, 275],
        [276, 280],
    ]
    assert row["split_segment_counts"] == [13, 3, 3, 7, 5, 5, 7, 3, 5]
    assert all(
        count >= 3 and count % 2 == 1
        for count in row["split_segment_counts"]
    )
    segment_by_idx = {int(seg["idx"]): seg for seg in segments}
    for block in row["split_blocks"]:
        assert int(block["segment_count"]) >= 3 and int(block["segment_count"]) % 2 == 1
        assert _walk_structure_violations(block["segment_indices"], segment_by_idx) == []
    assert stage3_payload["red_parent_splits"][0]["split_block_ranges"] == [
        [11, 13],
        [14, 16],
        [17, 23],
        [24, 26],
        [27, 33],
    ]


def test_complex_internal_center_fixed_edge_split_partitions_only_ge9_centers() -> None:
    segments = [
        _seg(1, 8, 12, "UP"),    # below fixed [10, 20]
        _seg(2, 9, 11, "DOWN"),  # below
        _seg(3, 11, 19, "UP"),   # inside
        _seg(4, 18, 22, "DOWN"), # above
        _seg(5, 7, 23, "UP"),    # full span
        _seg(6, 17, 21, "DOWN"), # above
        _seg(7, 12, 18, "UP"),   # inside
        _seg(8, 6, 13, "DOWN"),  # below
        _seg(9, 7, 14, "UP"),    # below
    ]
    payload = {
        "centers": [
            {
                "center_id": 1,
                "local_center_id": 0,
                "parent_trend_id": 10,
                "zd": 10,
                "zg": 20,
                "start_seg_idx": 1,
                "end_seg_idx": 9,
                "segment_indices": list(range(1, 10)),
                "segment_count": 9,
            },
            {
                "center_id": 2,
                "local_center_id": 1,
                "parent_trend_id": 10,
                "zd": 30,
                "zg": 40,
                "start_seg_idx": 1,
                "end_seg_idx": 3,
                "segment_indices": [1, 2, 3],
                "segment_count": 3,
            },
        ],
        "parent_trend_centers": [{"parent_trend_id": 10, "center_ids": [1, 2]}],
        "segments": segments,
        "preliminary_trends": [{"normalized_trend_id": 10, "start_point_pos": 0, "end_point_pos": 9}],
    }

    result = split_l0_complex_internal_centers_by_fixed_edges(payload)

    assert result["source_center_count"] == 2
    assert result["complex_center_count"] == 1
    assert result["fine_block_count"] == 7
    split = result["complex_center_splits"][0]
    assert split["source_segment_indices"] == list(range(1, 10))
    assert [block["phase"] for block in split["fine_blocks"]] == [
        "below_zd",
        "inside_zd_zg",
        "above_zg",
        "span_zd_zg",
        "above_zg",
        "inside_zd_zg",
        "below_zd",
    ]
    assert [block["segment_indices"] for block in split["fine_blocks"]] == [
        [1, 2],
        [3],
        [4],
        [5],
        [6],
        [7],
        [8, 9],
    ]
    assert result["parent_trend_centers"] == payload["parent_trend_centers"]
    assert result["preliminary_trends"] == payload["preliminary_trends"]


def _nine_segment_upgrade_a_center_payload() -> dict:
    return {
        "segments": [
            _seg(0, 1, 9, "UP"),
            _seg(1, 2, 8, "DOWN"),
            _seg(2, 3, 7, "UP"),
            _seg(3, 10, 18, "DOWN"),
            _seg(4, 11, 17, "UP"),
            _seg(5, 12, 16, "DOWN"),
            _seg(6, 20, 28, "UP"),
            _seg(7, 21, 27, "DOWN"),
            _seg(8, 22, 26, "UP"),
        ],
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_seg_idx": 0,
                "end_seg_idx": 8,
                "segment_indices": list(range(9)),
                "segment_count": 9,
                "zd": 3,
                "zg": 7,
            }
        ],
    }


def test_complex_center_simple_walk_audit_splits_nine_segment_center() -> None:
    result = audit_l0_complex_center_simple_walk_splits(_nine_segment_upgrade_a_center_payload())

    audit = result["complex_center_audits"][0]
    assert audit["full_solution_count"] >= 1
    assert audit["best_solutions"][0]["block_ranges"] == [[0, 2], [3, 5], [6, 8]]
    assert audit["best_solutions"][0]["directions"] == ["up", "down", "up"]
    assert audit["best_solutions"][0]["segment_counts"] == [3, 3, 3]


def test_audit_has_no_nine_walk_or_escape_parent_exemption() -> None:
    from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks

    nine = _nine_segment_upgrade_a_center_payload()
    nine_report = audit_final_same_level_walks(
        {
            "base_level": "L0",
            "segments": nine["segments"],
            "final_units": [
                {
                    "final_unit_id": 0,
                    "unit_type": "walk",
                    "label": "NINE",
                    "source_layer": "stage1_original",
                    "start_seg_idx": 0,
                    "end_seg_idx": 8,
                    "segment_indices": list(range(9)),
                    "segment_count": 9,
                    "direction": "up",
                }
            ],
        }
    )
    nine_audit = nine_report["unit_audits"][0]
    assert nine_audit["status"] == "fail"
    assert nine_audit["segment_count"] == 9
    assert nine_audit["allowed_ggdd_single_segment_turn"] is False
    assert nine_audit["allowed_single_segment_turn"] is False

    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))
    payload = classify_l0_same_level_walks(source["segments"])
    report = audit_final_same_level_walks(payload)
    assert payload["kept_intact_red_parent_trends"] == []
    assert not any(
        str(row.get("source_layer") or "") == "ggdd_escape_keep"
        for row in payload["final_units"]
    )
    assert not any(
        (int(row["start_seg_idx"]), int(row["end_seg_idx"])) in {(37, 45), (443, 461)}
        for row in payload["final_units"]
    )
    assert report["unit_audits"]
    confirmed = payload["l1_confirmation"]["confirmed_l1_segments"]
    assert all(
        int(row["segment_count"]) >= 3
        and int(row["segment_count"]) % 2 == 1
        and not row.get("recursive_projection_blocked")
        for row in confirmed
    )


def test_complex_center_simple_walk_audit_can_still_force_three_blocks_when_nine_disallowed() -> None:
    result = audit_l0_complex_center_simple_walk_splits(
        _nine_segment_upgrade_a_center_payload(),
        allowed_block_lengths=(3, 5, 7),
    )

    audit = result["complex_center_audits"][0]
    assert audit["full_solution_count"] >= 1
    assert audit["best_solutions"][0]["block_ranges"] == [[0, 2], [3, 5], [6, 8]]
    assert audit["best_solutions"][0]["directions"] == ["up", "down", "up"]
    assert audit["best_solutions"][0]["segment_counts"] == [3, 3, 3]


def test_complex_center_simple_walk_audit_rejects_same_direction_neighbors() -> None:
    segments = [
        _seg(0, 1, 9, "UP"),
        _seg(1, 2, 8, "DOWN"),
        _seg(2, 3, 7, "UP"),
        _seg(3, 10, 18, "UP"),
        _seg(4, 11, 17, "DOWN"),
        _seg(5, 12, 16, "UP"),
    ]
    payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_seg_idx": 0,
                "end_seg_idx": 5,
                "segment_indices": list(range(6)),
                "segment_count": 6,
                "zd": 3,
                "zg": 7,
            }
        ],
    }

    result = audit_l0_complex_center_simple_walk_splits(
        payload,
        min_segment_count=6,
        allowed_block_lengths=(3,),
    )

    audit = result["complex_center_audits"][0]
    assert audit["legal_simple_walk_candidate_count"] == 2
    assert audit["full_solution_count"] == 0
    assert audit["unresolved_reason"] == "no_full_cover_with_alternating_directions"


def test_complex_center_simple_walk_audit_marks_strict_endpoint_extremes() -> None:
    segments = [
        _seg(0, 1, 3, "UP"),
        _seg(1, 2, 3, "DOWN"),
        _seg(2, 2, 5, "UP"),
    ]
    payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_seg_idx": 0,
                "end_seg_idx": 2,
                "segment_indices": [0, 1, 2],
                "segment_count": 3,
                "zd": 2,
                "zg": 3,
            }
        ],
    }

    result = audit_l0_complex_center_simple_walk_splits(payload, min_segment_count=3)

    block = result["complex_center_audits"][0]["best_solutions"][0]["blocks"][0]
    assert block["strict_start_endpoint_is_extreme"] is True
    assert block["strict_end_endpoint_is_extreme"] is True
    assert block["strict_endpoint_extreme_level"] == "both_strict"
    assert result["best_solution_strict_endpoint_both_count"] == 1


def test_complex_center_simple_walk_audit_prefers_source_domain_before_absorbing_short_prefix_gap() -> None:
    segments = [
        _seg(0, 0, 10, "DOWN"),
        _seg(1, 1, 9, "UP"),
        _seg(2, 2, 8, "DOWN"),
        _seg(3, 3, 7, "UP"),
        _seg(4, 11, 19, "DOWN"),
        _seg(5, 12, 18, "UP"),
        _seg(6, 13, 17, "DOWN"),
        _seg(7, 21, 29, "UP"),
        _seg(8, 22, 28, "DOWN"),
        _seg(9, 23, 27, "UP"),
    ]
    payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_seg_idx": 1,
                "end_seg_idx": 9,
                "segment_indices": list(range(1, 10)),
                "segment_count": 9,
                "zd": 3,
                "zg": 7,
            }
        ],
        "parent_trend_centers": [
            {
                "parent_trend_id": 0,
                "start_seg_idx": 0,
                "end_seg_idx": 9,
                "center_ids": [0],
            }
        ],
    }

    result = audit_l0_complex_center_simple_walk_splits(payload)

    audit = result["complex_center_audits"][0]
    assert audit["source_segment_indices"] == list(range(1, 10))
    assert audit["split_domain_segment_indices"] == list(range(1, 10))
    assert audit["absorbed_prefix_segment_indices"] == []
    assert audit["absorbed_suffix_segment_indices"] == []
    assert audit["short_gap_absorption_applied"] is False
    assert audit["short_gap_absorption_candidate_prefix_segment_indices"] == [0]
    assert audit["best_solutions"][0]["block_ranges"][0][0] == 1
    assert all(count in {3, 5, 7, 9} for count in audit["best_solutions"][0]["segment_counts"])


def test_complex_center_simple_walk_audit_absorbs_short_suffix_gap_when_source_already_splits() -> None:
    segments = [
        _seg(0, 1, 9, "UP"),
        _seg(1, 2, 8, "DOWN"),
        _seg(2, 3, 7, "UP"),
        _seg(3, 4, 6, "DOWN"),
        _seg(4, 3, 7, "UP"),
        _seg(5, 2, 8, "DOWN"),
        _seg(6, 1, 9, "UP"),
        _seg(7, 10, 18, "DOWN"),
        _seg(8, 11, 17, "UP"),
        _seg(9, 12, 16, "DOWN"),
        _seg(10, 13, 15, "UP"),
        _seg(11, 12, 16, "DOWN"),
        _seg(12, 11, 17, "UP"),
        _seg(13, 10, 18, "DOWN"),
    ]
    payload = {
        "segments": segments,
        "centers": [
            {
                "center_id": 0,
                "parent_trend_id": 0,
                "start_seg_idx": 0,
                "end_seg_idx": 11,
                "segment_indices": list(range(12)),
                "segment_count": 12,
                "zd": 3,
                "zg": 7,
            }
        ],
        "parent_trend_centers": [
            {
                "parent_trend_id": 0,
                "start_seg_idx": 0,
                "end_seg_idx": 13,
                "center_ids": [0],
            }
        ],
    }

    result = audit_l0_complex_center_simple_walk_splits(payload)

    audit = result["complex_center_audits"][0]
    assert audit["source_domain_can_fully_split"] is True
    assert audit["short_gap_absorption_candidate_suffix_segment_indices"] == [12, 13]
    assert audit["short_gap_absorption_applied"] is True
    assert audit["absorbed_suffix_segment_indices"] == [12, 13]
    assert audit["split_domain_segment_indices"] == list(range(14))
    assert audit["best_solutions"][0]["block_ranges"] == [[0, 6], [7, 13]]
    assert audit["best_solutions"][0]["segment_counts"] == [7, 7]


def test_all_raw_three_segment_centers_are_returned_without_merging() -> None:
    payload = detect_all_l0_center_candidates([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),    # window 0-2 => [9, 10]
        _seg(3, 9.5, 13),  # window 1-3 => [9.5, 10]
        _seg(4, 20, 21),   # windows containing this segment do not overlap
    ], core_segment_count=3)

    assert payload["schema_version"] == "l0_raw_centers_v1"
    assert payload["center_count"] == 2
    assert [center["segment_indices"] for center in payload["centers"]] == [[0, 1, 2], [1, 2, 3]]
    assert [(center["zd"], center["zg"]) for center in payload["centers"]] == [(9, 10), (9.5, 10)]


def test_raw_three_segment_center_detector_scans_every_window_in_time_order() -> None:
    payload = detect_all_l0_center_candidates([
        _seg(10, 8, 11),
        _seg(11, 9, 12),
        _seg(12, 7, 10),
        _seg(13, 9.5, 13),
        _seg(14, 9.7, 14),
    ], core_segment_count=3)

    assert payload["center_count"] == 3
    assert [center["center_id"] for center in payload["centers"]] == [0, 1, 2]
    assert [center["start_seg_idx"] for center in payload["centers"]] == [10, 11, 12]
    assert [row["center_candidate_ids"] for row in payload["segments"]] == [
        [0],
        [0, 1],
        [0, 1, 2],
        [1, 2],
        [2],
    ]


def test_raw_four_segment_center_detector_scans_every_window_without_merging() -> None:
    payload = detect_all_l0_center_candidates([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.5, 13),
        _seg(4, 9.7, 14),
    ], core_segment_count=4)

    assert payload["center_count"] == 2
    assert payload["rules"]["core_segment_count"] == 4
    assert [center["segment_indices"] for center in payload["centers"]] == [[0, 1, 2, 3], [1, 2, 3, 4]]
    assert [(center["zd"], center["zg"]) for center in payload["centers"]] == [(9.5, 10), (9.7, 10)]


def test_non_overlapping_center_detector_turns_long_oscillation_into_one_center() -> None:
    payload = detect_non_overlapping_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.5, 13),
        _seg(4, 9.7, 14),
        _seg(5, 20, 21),
    ])

    assert payload["center_count"] == 1
    assert payload["centers"][0]["core_segment_indices"] == [0, 1, 2, 3]
    assert payload["centers"][0]["extension_segment_indices"] == [4]
    assert payload["centers"][0]["segment_indices"] == [0, 1, 2, 3, 4]
    assert payload["centers"][0]["leave_seg_idx"] == 5
    assert payload["segments"][5]["center_id"] is None


def test_non_overlapping_center_detector_restarts_from_first_leave_segment() -> None:
    payload = detect_non_overlapping_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.5, 13),
        _seg(4, 20, 21),
        _seg(5, 20.2, 22),
        _seg(6, 19.8, 21.5),
        _seg(7, 20.5, 23),
    ])

    assert payload["center_count"] == 2
    assert payload["centers"][0]["segment_indices"] == [0, 1, 2, 3]
    assert payload["centers"][1]["segment_indices"] == [4, 5, 6, 7]
    memberships = [
        row["center_id"]
        for row in payload["segments"]
        if row["center_id"] is not None
    ]
    assert memberships == [0, 0, 0, 0, 1, 1, 1, 1]


def test_third_buy_is_first_pullback_that_stays_above_center_zg() -> None:
    segments = [
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.5, 13),
        _seg(4, 10.5, 12, "UP"),
        _seg(5, 10.8, 12, "DOWN"),
    ]
    centers = detect_all_l0_center_candidates(segments, core_segment_count=4)["centers"][:1]

    events = detect_l0_center_third_bsps(segments, centers)

    assert len(events) == 1
    assert events[0]["bsp_type"] == "third_buy"
    assert events[0]["center_id"] == 0
    assert events[0]["leave_seg_idx"] == 4
    assert events[0]["pivot_seg_idx"] == 5
    assert events[0]["pivot_price"] == 10.8


def test_third_sell_is_first_rebound_that_stays_below_center_zd() -> None:
    segments = [
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.5, 13),
        _seg(4, 6, 8.5, "DOWN"),
        _seg(5, 6, 8.8, "UP"),
    ]
    centers = detect_all_l0_center_candidates(segments, core_segment_count=4)["centers"][:1]

    events = detect_l0_center_third_bsps(segments, centers)

    assert len(events) == 1
    assert events[0]["bsp_type"] == "third_sell"
    assert events[0]["pivot_seg_idx"] == 5
    assert events[0]["pivot_price"] == 8.8


def test_return_into_center_is_not_third_buy_or_sell() -> None:
    segments = [
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.5, 13),
        _seg(4, 10.5, 12, "UP"),
        _seg(5, 9.8, 12, "DOWN"),
    ]
    centers = detect_all_l0_center_candidates(segments, core_segment_count=4)["centers"][:1]

    assert detect_l0_center_third_bsps(segments, centers) == []


def test_down_segment_endpoint_break_and_next_rebound_marks_third_sell() -> None:
    segments = [
        _seg(3, 1.03458, 1.03743, "UP"),
        _seg(4, 1.03594, 1.03743, "DOWN"),
        _seg(5, 1.03594, 1.03719, "UP"),
        _seg(6, 1.03455, 1.03719, "DOWN"),  # center ZD=1.03594
        _seg(7, 1.03455, 1.03696, "UP"),
        _seg(8, 1.03128, 1.03696, "DOWN"),  # endpoint breaks below ZD
        _seg(9, 1.03128, 1.03338, "UP"),    # rebound high remains below ZD
    ]
    centers = detect_all_l0_center_candidates(segments, core_segment_count=4)["centers"][:1]

    events = detect_l0_center_third_bsps(segments, centers)

    assert len(events) == 1
    assert events[0]["bsp_type"] == "third_sell"
    assert events[0]["leave_seg_idx"] == 8
    assert events[0]["pivot_seg_idx"] == 9
    assert events[0]["pivot_price"] == 1.03338
    assert events[0]["pivot_endpoint_pos"] == 7


def test_three_segment_center_never_produces_third_buy_or_sell() -> None:
    segments = [
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 6, 8.5, "DOWN"),
        _seg(4, 6, 8.8, "UP"),
    ]
    three_segment_centers = detect_all_l0_center_candidates(
        segments,
        core_segment_count=3,
    )["centers"][:1]

    assert detect_l0_center_third_bsps(segments, three_segment_centers) == []


def test_three_overlapping_segments_do_not_form_center_by_default() -> None:
    payload = detect_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
    ])

    assert payload["schema_version"] == "l0_centers_v1"
    assert payload["center_count"] == 0
    assert [row["center_role"] for row in payload["segments"]] == ["none", "none", "none"]


def test_four_overlapping_segments_form_one_center() -> None:
    payload = detect_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.2, 9.8),
    ])

    assert payload["center_count"] == 1
    assert payload["centers"][0]["zd"] == 9.2
    assert payload["centers"][0]["zg"] == 9.8
    assert payload["centers"][0]["core_segment_indices"] == [0, 1, 2, 3]
    assert payload["centers"][0]["center_type"] == "independent_center"
    assert payload["centers"][0]["merge_type"] == "new_center"
    assert [row["center_role"] for row in payload["segments"]] == ["core", "core", "core", "core"]


def test_center_zd_zg_are_fixed_and_expansion_is_recorded() -> None:
    payload = detect_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.2, 10.2),
        _seg(4, 8.5, 9.5),
    ])

    center = payload["centers"][0]
    assert center["zd"] == 9.2
    assert center["zg"] == 10
    assert center["inside_segment_indices"] == []
    assert center["expand_segment_indices"] == [4]
    assert [row["center_role"] for row in payload["segments"]] == ["core", "core", "core", "core", "expand"]


def test_overlapping_new_four_segment_window_does_not_create_new_center() -> None:
    payload = detect_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),  # center [9, 10]
        _seg(3, 9.2, 10.2),
        _seg(4, 9.5, 12),
        _seg(5, 9.2, 11.5),
        _seg(6, 8.8, 11.2),
        _seg(7, 9.6, 11.4),  # overlapping candidate, still overlaps old center
    ])

    assert payload["center_count"] == 1
    assert payload["centers"][0]["segment_indices"] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert payload["centers"][0]["relation_to_previous"] == "none"
    assert payload["centers"][0]["extension_candidate_count"] == 1
    assert payload["centers"][0]["extension_candidate_core_segment_indices"] == [[4, 5, 6, 7]]


def test_adjacent_center_with_price_range_overlap_extends_previous_center() -> None:
    payload = detect_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.2, 10.2),  # C0 fixed [9.2, 10]
        _seg(4, 9.8, 12.0),  # 连接 / 进入下中枢
        _seg(5, 11.0, 13.0),
        _seg(6, 10.8, 12.5),
        _seg(7, 10.6, 12.2),
        _seg(8, 11.2, 12.4),  # C1 [11, 12], 中枢区间不叠
    ])

    assert payload["center_count"] == 2
    assert payload["centers"][0]["segment_indices"] == [0, 1, 2, 3]
    assert payload["centers"][0]["zd"] == 9.2
    assert payload["centers"][1]["zd"] >= 11.0
    assert payload["centers"][1]["zg"] <= 12.2
    assert payload["centers"][0]["zg"] < payload["centers"][1]["zd"]


def test_up_non_overlap_four_segment_window_starts_new_center() -> None:
    payload = detect_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),  # C0 [9, 10]
        _seg(3, 9.2, 10.2),
        _seg(4, 10.4, 10.8),
        _seg(5, 12.5, 15),
        _seg(6, 13, 16),
        _seg(7, 12.8, 14),  # C1 [13, 14]
        _seg(8, 13.2, 14.2),
    ])

    assert payload["center_count"] == 2
    assert 4 not in payload["centers"][0]["segment_indices"]
    assert payload["centers"][1]["core_segment_indices"] == [5, 6, 7, 8]
    assert payload["centers"][1]["relation_to_previous"] == "up_non_overlap"
    assert payload["centers"][1]["direction_from_previous"] == "up"
    assert payload["centers"][1]["center_type"] == "independent_center"
    assert payload["centers"][1]["merge_type"] == "new_center"


def test_down_non_overlap_four_segment_window_starts_new_center() -> None:
    payload = detect_l0_centers([
        _seg(0, 9, 12),
        _seg(1, 10, 13),
        _seg(2, 8, 11),  # C0 [10, 11]
        _seg(3, 10.2, 10.8),
        _seg(4, 9.2, 9.6),
        _seg(5, 4, 7),
        _seg(6, 3, 6),
        _seg(7, 2, 5),  # C1 [4, 5]
        _seg(8, 3.5, 4.8),
    ])

    assert payload["center_count"] == 2
    assert 4 not in payload["centers"][0]["segment_indices"]
    assert payload["centers"][1]["relation_to_previous"] == "down_non_overlap"
    assert payload["centers"][1]["direction_from_previous"] == "down"


def test_one_or_two_leave_segments_do_not_create_new_center() -> None:
    payload = detect_l0_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.2, 10.2),
        _seg(4, 10.5, 12),
        _seg(5, 11.0, 12.5),
    ])

    assert payload["center_count"] == 1
    assert payload["centers"][0]["leave_segment_indices"] == [4, 5]
    assert [row["center_role"] for row in payload["segments"]] == ["core", "core", "core", "core", "leave", "leave"]
    assert payload["centers"][0]["center_type"] == "candidate"


def test_tail_without_any_four_segment_overlap_stays_none() -> None:
    payload = detect_l0_centers([
        _seg(0, 1, 2),
        _seg(1, 3, 4),
    ])

    assert payload["center_count"] == 0
    assert [row["center_role"] for row in payload["segments"]] == ["none", "none"]


def test_real_l0_full_samples_have_structurally_valid_centers() -> None:
    sample_paths = sorted((REPO_ROOT / "rust_core" / "artifacts" / "mt5_sync").glob("*/*_L0_full.json"))[:3]
    if not sample_paths:
        pytest.skip("no direct *_L0_full.json fixtures are available in this checkout")

    for path in sample_paths:
        source = _payload_segments(json.loads(path.read_text(encoding="utf-8")))
        payload = detect_l0_centers(source)
        assert payload["segment_count"] == len(source)
        assert payload["center_count"] == len(payload["centers"])
        assert [center["center_id"] for center in payload["centers"]] == list(range(payload["center_count"]))
        for center in payload["centers"]:
            assert len(center["core_segment_indices"]) == 4
            assert center["zd"] <= center["zg"]
            assert set(center["core_segment_indices"]).issubset(set(center["segment_indices"]))


def test_real_500_preliminary_trends_can_be_rescanned_without_crossing_parent_boundaries() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_normalized_extreme_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))

    payload = rescan_l0_centers_within_preliminary_trends(source["segments"], source["trends"])
    parents = {row["parent_trend_id"]: row for row in payload["parent_trend_centers"]}
    segments = {int(row["idx"]): row for row in payload["segments"]}

    assert payload["parent_trend_count"] == len(source["trends"])
    assert payload["center_count"] > 0
    for center in payload["centers"]:
        parent = parents[center["parent_trend_id"]]
        assert parent["start_pos"] <= center["start_pos"] <= center["end_pos"] <= parent["end_pos"]
        assert len(center["core_segment_indices"]) == 3
        assert all(
            float(segments[idx]["low"]) <= float(center["zg"])
            and float(segments[idx]["high"]) >= float(center["zd"])
            for idx in center["extension_segment_indices"]
        )


def test_real_500_stateful_center_preliminary_baseline_is_stable() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))

    center_payload = detect_non_overlapping_l0_centers(source["segments"], core_segment_count=4)
    classified = classify_l0_stateful_center_preliminary_trends(center_payload["centers"])
    bounded = assign_l0_midpoint_trend_extreme_boundaries(
        center_payload["segments"],
        classified["centers"],
        classified["trends"],
    )
    normalized = normalize_l0_extreme_boundary_trends(bounded["trends"])
    memberships = Counter(
        segment_idx
        for center in center_payload["centers"]
        for segment_idx in center["segment_indices"]
    )
    assert center_payload["center_count"] == 48
    assert center_payload["center_count"] == len(center_payload["centers"])
    assert max(memberships.values()) == 1
    assert sum(classified["relation_counts"].values()) == center_payload["center_count"] - 1
    assert classified["trend_count"] == normalized["trend_count"]
    assert normalized["removed_reverse_trend_count"] == 0
    assert all(
        len(center["segment_indices"]) == int(center["segment_count"])
        and len(center["core_segment_indices"]) == 4
        and not set(center["segment_indices"]).intersection(center.get("leave_segment_indices") or [])
        for center in center_payload["centers"]
    )


def test_main_complex_flow_keeps_real_500_preliminary_parents_frozen() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_stateful_center_preliminary_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))

    payload = refine_l0_preliminary_trends_with_main_complex_flow(
        source["segments"],
        source["preliminary_trends"],
    )

    assert payload["parent_trend_count"] == 30
    assert payload["invalid_child_coverage_parent_count"] == 0
    assert payload["preliminary_trends"] == source["preliminary_trends"]
    for parent in payload["parent_refinements"]:
        assert parent["parent_unchanged"] is True
        assert [
            segment_idx
            for child in parent["final_child_groups"]
            for segment_idx in child["segment_indices"]
        ] == parent["parent_segment_indices"]


def test_complexity_analysis_only_keeps_real_500_preliminary_parents_frozen() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_stateful_center_preliminary_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))

    payload = analyze_l0_preliminary_trend_complexity(
        source["segments"],
        source["preliminary_trends"],
    )

    assert payload["parent_trend_count"] == 30
    assert payload["preliminary_trends"] == source["preliminary_trends"]
    assert payload["rules"]["stage2"] == "not_executed"
    assert payload["rules"]["recursive_refinement"] == "not_executed"
    assert sum(payload["case_counts"].values()) == 30
    for parent, original in zip(payload["parent_analyses"], source["preliminary_trends"]):
        assert parent["parent_unchanged"] is True
        assert parent["parent_start_point_pos"] == original["start_point_pos"]
        assert parent["parent_end_point_pos"] == original["end_point_pos"]
        assert parent["parent_segment_indices"] == list(
            range(int(original["start_point_pos"]) + 1, int(original["end_point_pos"]) + 1)
        )


def test_overlap_complex_stage2_splits_only_eligible_real_500_parents() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_stateful_center_preliminary_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))

    payload = split_l0_preliminary_overlap_complex_trends(
        source["segments"],
        source["preliminary_trends"],
    )

    assert payload["preliminary_trends"] == source["preliminary_trends"]
    assert payload["split_eligible_parent_count"] == 4
    assert payload["effective_split_parent_count"] == 4
    assert payload["invalid_child_coverage_parent_count"] == 0
    assert [
        row["parent_trend_id"]
        for row in payload["parent_splits"]
        if row["split_eligible"]
    ] == [1, 15, 23, 25]
    for parent, original in zip(payload["parent_splits"], source["preliminary_trends"]):
        assert parent["parent_unchanged"] is True
        assert parent["parent_start_point_pos"] == original["start_point_pos"]
        assert parent["parent_end_point_pos"] == original["end_point_pos"]
        assert [
            idx
            for block in parent["child_blocks"]
            for idx in block["segment_indices"]
        ] == parent["parent_segment_indices"]


def test_monotonic_main_flow_only_refines_real_500_frozen_parents() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_stateful_center_preliminary_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))

    payload = refine_l0_preliminary_trends_with_monotonic_main_flow(
        source["segments"],
        source["preliminary_trends"],
    )

    assert payload["preliminary_trends"] == source["preliminary_trends"]
    assert payload["parent_trend_count"] == 30
    assert payload["invalid_child_coverage_parent_count"] == 0
    assert payload["effective_refined_parent_count"] > 0
    for parent, original in zip(payload["parent_refinements"], source["preliminary_trends"]):
        assert parent["parent_unchanged"] is True
        assert parent["parent_start_point_pos"] == original["start_point_pos"]
        assert parent["parent_end_point_pos"] == original["end_point_pos"]
        assert [
            idx
            for child in parent["final_child_groups"]
            for idx in child["segment_indices"]
        ] == parent["parent_segment_indices"]
        if parent["final_child_group_count"] > 1:
            assert all(len(child["segment_indices"]) >= 3 for child in parent["final_child_groups"])
            assert all(len(child["segment_indices"]) % 2 == 1 for child in parent["final_child_groups"])


def test_full_main_flow_allows_internal_merges_but_keeps_real_500_parent_boundaries() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_stateful_center_preliminary_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))

    payload = refine_l0_preliminary_trends_with_frozen_parent_main_flow(
        source["segments"],
        source["preliminary_trends"],
    )

    assert payload["preliminary_trends"] == source["preliminary_trends"]
    assert payload["parent_trend_count"] == 30
    assert payload["invalid_main_flow_parent_count"] == 0
    assert payload["rules"]["internal_sibling_merge"] == "allowed"
    for parent, original in zip(payload["parent_refinements"], source["preliminary_trends"]):
        assert parent["parent_start_point_pos"] == original["start_point_pos"]
        assert parent["parent_end_point_pos"] == original["end_point_pos"]
        assert parent["all_children_inside_parent"] is True
        assert [
            idx
            for child in parent["final_child_groups"]
            for idx in child["segment_indices"]
        ] == parent["parent_segment_indices"]


def test_non_frozen_third_bsp_recomposition_matches_p22_p23_and_preserves_red_ggdd() -> None:
    raw_points = {
        382: (1.03850, 1.03164),
        383: (1.03164, 1.03527),
        384: (1.03527, 1.03374),
        385: (1.03374, 1.03818),
        386: (1.03818, 1.03496),
        387: (1.03496, 1.04291),
        388: (1.04291, 1.03838),
        389: (1.03838, 1.03969),
        390: (1.03969, 1.03801),
        391: (1.03801, 1.04377),
        392: (1.04377, 1.04299),
        393: (1.04299, 1.04394),
        394: (1.04394, 1.04096),
        395: (1.04096, 1.04282),
        396: (1.04282, 1.03747),
        397: (1.03747, 1.04446),
        398: (1.04446, 1.03723),
        399: (1.03723, 1.04682),
        400: (1.04682, 1.04554),
        401: (1.04554, 1.04663),
        402: (1.04663, 1.04533),
        403: (1.04533, 1.04634),
        404: (1.04634, 1.04465),
        405: (1.04465, 1.04872),
        406: (1.04872, 1.04564),
        407: (1.04564, 1.05134),
    }
    segments = [
        {
            "idx": idx,
            "begin_idx": idx,
            "end_idx": idx,
            "t1": f"2025-02-12 00:{idx % 60:02d}:00",
            "t2": f"2025-02-12 00:{(idx + 1) % 60:02d}:00",
            "p1": p1,
            "p2": p2,
            "high": max(p1, p2),
            "low": min(p1, p2),
            "dir": "UP" if p2 >= p1 else "DOWN",
        }
        for idx, (p1, p2) in raw_points.items()
    ]

    def trend(trend_id: int, label: str, source_type: str, start_idx: int, end_idx: int, direction: str) -> dict:
        return {
            "stage1_trend_id": trend_id,
            "parent_trend_id": 23,
            "source_type": source_type,
            "label": label,
            "start_seg_idx": start_idx,
            "end_seg_idx": end_idx,
            "segment_indices": list(range(start_idx, end_idx + 1)),
            "segment_count": end_idx - start_idx + 1,
            "start_price": raw_points.get(start_idx, (0.0, 0.0))[0],
            "end_price": raw_points.get(end_idx, (0.0, 0.0))[1],
            "direction": direction,
            "pending_ggdd_overlap_group_ids": [],
        }

    red_splits = [
        {
            "source_stage1_trend_id": 53,
            "source_stage1_label": "P21",
            "split_block_ranges": [[367, 371], [372, 374], [375, 381]],
        },
        {
            "source_stage1_trend_id": 60,
            "source_stage1_label": "P24.R0",
            "split_block_ranges": [[408, 412], [413, 415], [416, 422]],
        },
    ]
    stage4_payload = {
        "segments": segments,
        "red_parent_splits": red_splits,
        "mixed_recomposition": {"mixed_recompositions": []},
        "stage1_trends": [
            trend(53, "P21", "parent_residual", 375, 381, "up"),
            trend(54, "P22", "unchanged_parent", 382, 382, "down"),
            trend(55, "P23.B0", "third_bsp_refined", 383, 387, "up"),
            trend(56, "P23.B1", "third_bsp_refined", 388, 394, "down"),
            trend(57, "P23.B2", "third_bsp_refined", 395, 399, "up"),
            trend(58, "P23.B3", "third_bsp_refined", 400, 404, "down"),
            trend(59, "P23.B4", "third_bsp_refined", 405, 407, "up"),
            trend(60, "P24.R0", "parent_residual", 408, 422, "down"),
        ],
    }

    result = audit_l0_stage4_non_frozen_third_bsp_recomposition(stage4_payload)

    assert result["third_bsp_recomposition_count"] == 1
    row = result["third_bsp_recompositions"][0]
    assert row["source_stage1_labels"] == ["P22", "P23.B0", "P23.B1", "P23.B2", "P23.B3", "P23.B4"]
    assert row["split_block_ranges"] == [[382, 384], [385, 387], [388, 390], [391, 407]]
    assert row["split_segment_counts"] == [3, 3, 3, 17]
    assert row["split_directions"] == ["down", "up", "down", "up"]
    segment_by_idx = {int(seg["idx"]): seg for seg in segments}
    for block in row["split_blocks"]:
        assert int(block["segment_count"]) >= 3 and int(block["segment_count"]) % 2 == 1
        assert _walk_structure_violations(block["segment_indices"], segment_by_idx) == []
    assert stage4_payload["red_parent_splits"] == red_splits


def test_formal_l1_confirmation_rejects_singleton_and_even_source_walks() -> None:
    segments = [
        _seg(0, 0.0, 1.0, "UP"),
        _seg(1, 1.0, 0.0, "DOWN"),
        _seg(2, 0.0, 2.0, "UP"),
        _seg(3, 3.0, 6.0, "UP"),
        _seg(4, 4.0, 6.0, "DOWN"),
        _seg(5, 4.0, 8.0, "UP"),
    ]

    def walk(final_unit_id: int, indices: list[int], direction: str) -> dict:
        return {
            "final_unit_id": final_unit_id,
            "unit_type": "walk",
            "label": f"W{final_unit_id}",
            "start_seg_idx": indices[0],
            "end_seg_idx": indices[-1],
            "segment_indices": indices,
            "segment_count": len(indices),
            "direction": direction,
        }

    source_units = [
        walk(0, [0], "up"),
        walk(1, [1, 2], "up"),
        walk(2, [3, 4, 5], "up"),
    ]
    result = confirm_l1_segments_from_l0_same_level_walks(
        {"segments": segments, "final_units": source_units}
    )

    assert result["candidate_l1_count"] == 3
    # The invalid even walk is an interior hole, so confirmation must not
    # publish the otherwise-valid suffix through it.
    assert result["confirmed_l1_count"] == 0
    assert all(
        int(row["segment_count"]) >= 3 and int(row["segment_count"]) % 2 == 1
        for row in result["confirmed_l1_segments"]
    )
    assert {int(row["source_final_unit_id"]) for row in result["strict_pending_l1_segments"]} >= {0, 1}
    assert source_units[0]["recursive_projection_blocked"] is True
    assert source_units[1]["recursive_projection_blocked"] is True
    assert source_units[0]["is_sure"] is False
    assert source_units[1]["is_sure"] is False


def test_same_level_walks_unified_pipeline_preserves_confirmed_real_500_effects() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))

    payload = classify_l0_same_level_walks(source["segments"])

    red_by_label = {
        str(row["source_stage1_label"]): [
            [int(block["start_seg_idx"]), int(block["end_seg_idx"]), int(block["segment_count"]), str(block["direction"])]
            for block in row.get("split_blocks") or []
        ]
        for row in payload["red_parent_splits"]
    }
    for blocks in red_by_label.values():
        assert all(count >= 3 and count % 2 == 1 for _, _, count, _ in blocks)
    assert payload["kept_intact_red_parent_trends"] == []

    # Third-BSP recomposition is data-dependent; validate any emitted blocks
    # with the same structural predicate instead of locking a historical case.
    third_rows = payload["third_bsp_recomposition"]["third_bsp_recompositions"]
    segment_by_idx = {int(segment["idx"]): segment for segment in payload["segments"]}
    for row in third_rows:
        for block in row.get("split_blocks") or []:
            assert int(block["segment_count"]) >= 3
            assert int(block["segment_count"]) % 2 == 1
            assert _walk_structure_violations(block["segment_indices"], segment_by_idx) == []

    validation = payload["validation"]
    assert validation["is_valid_full_cover"] is True
    assert validation["all_known_segments_covered"] is True
    assert validation["no_duplicate_segment_coverage"] is True
    assert payload["final_walks"]
    ordered_final_units = sorted(
        payload["final_units"],
        key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])),
    )
    assert [
        (left["label"], right["label"])
        for left, right in zip(ordered_final_units, ordered_final_units[1:])
        if int(left["end_seg_idx"]) + 1 == int(right["start_seg_idx"])
        and str(left["direction"]) == str(right["direction"])
    ] == []
    assert not any(
        (int(row["start_seg_idx"]), int(row["end_seg_idx"])) in {(37, 45), (443, 461)}
        for row in payload["final_units"]
    )
    walks = [row for row in payload["final_units"] if row.get("unit_type") == "walk"]
    blocked_walks = [row for row in walks if row.get("recursive_projection_blocked")]
    eligible_walks = [row for row in walks if not row.get("recursive_projection_blocked")]
    assert all(
        int(row["segment_count"]) >= 3
        and int(row["segment_count"]) % 2 == 1
        and _walk_structure_violations(row["segment_indices"], segment_by_idx) == []
        for row in eligible_walks
    )
    assert blocked_walks
    assert all(
        int(row["segment_count"]) >= 3
        and int(row["segment_count"]) % 2 == 1
        for row in blocked_walks
    )
    assert not any(
        str(row.get("source_layer") or "") == "ggdd_escape_keep"
        for row in payload["final_units"]
    )

    l1 = payload["l1_confirmation"]
    pending = [row for row in payload["final_units"] if row.get("unit_type") == "boundary_pending"]
    assert l1["candidate_l1_count"] == len(walks)
    assert l1["confirmed_l1_count"] == len(l1["confirmed_l1_segments"])
    blocked_source_ids = {
        int(row["final_unit_id"])
        for row in blocked_walks
    }
    confirmed_source_ids = {
        int(row["source_final_unit_id"])
        for row in l1["confirmed_l1_segments"]
    }
    assert blocked_source_ids.isdisjoint(confirmed_source_ids)
    # The raw classifier result still has an interior blocked walk.  L1
    # confirmation is all-or-nothing for that input slice, so valid-looking
    # walks on either side remain candidates/pending rather than being
    # published through the hole.
    assert l1["confirmed_l1_count"] == 0
    assert all(
        row.get("recursive_projection_blocked") is True
        for row in l1["candidate_l1_segments"]
    )
    assert all(
        int(row["segment_count"]) >= 3
        and int(row["segment_count"]) % 2 == 1
        and not row.get("recursive_projection_blocked")
        and not row.get("structure_violations")
        and str(row.get("source_layer") or "") != "ggdd_escape_keep"
        for row in l1["confirmed_l1_segments"]
    )
    assert l1["unconfirmed_final_unit_count"] == len(pending)
    assert l1["strict_pending_l1_count"] > 0
    if blocked_walks or pending:
        assert l1["validation"]["is_valid_confirmed_l1_sequence"] is False
    else:
        assert l1["validation"]["is_valid_confirmed_l1_sequence"] is True
    if pending:
        assert l1["validation"]["confirmed_full_l0_coverage"] is False
    else:
        assert l1["validation"]["confirmed_full_l0_coverage"] is True
    assert l1["validation"]["confirmed_no_duplicate_l0_coverage"] is True
    assert l1["validation"]["confirmed_no_unknown_l0_segments"] is True
    assert all(row["confirmation_status"] == "accepted_from_l0_same_level_split" for row in payload["confirmed_l1_segments"])


def test_real_500_recursive_projector_skips_blocked_walks_stably() -> None:
    source_path = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))
    payload = classify_l0_same_level_walks(source["segments"])

    def project_once(current_payload: dict) -> list[dict]:
        return project_confirmed_walks_to_next_level(
            level_payload=current_payload,
            input_segments=current_payload["segments"],
            input_level="L0",
            output_level="L1",
        )

    # The raw classifier output contains an internal blocked walk.  The
    # projector must withhold both sides instead of publishing through it.
    assert project_once(payload) == []
    assert project_once(payload) == []

    repaired = repair_final_same_level_walks(payload)
    repaired_payload = {
        "base_level": "L0",
        "segments": repaired["segments"],
        "final_units": repaired["final_units"],
    }
    first = project_once(repaired_payload)
    second = project_once(repaired_payload)
    formal = [row for row in first if row.get("is_sure") is not False]
    assert formal

    source_units = {
        int(row["final_unit_id"]): row
        for row in repaired_payload["final_units"]
        if row.get("final_unit_id") is not None
    }
    segment_by_idx = {int(row["idx"]): row for row in repaired_payload["segments"]}
    for row in formal:
        assert row.get("recursive_projection_blocked") is not True
        source_unit = source_units[int(row["source_final_unit_id"])]
        source_indices = [int(value) for value in source_unit["segment_indices"]]
        assert len(source_indices) >= 3 and len(source_indices) % 2 == 1
        assert all(right == left + 1 for left, right in zip(source_indices, source_indices[1:]))
        assert _walk_structure_violations(source_indices, segment_by_idx) == []
        assert source_unit.get("recursive_projection_blocked") is not True

    def signature(rows: list[dict]) -> list[tuple]:
        return [
            (
                int(row["idx"]),
                int(row["source_final_unit_id"]),
                tuple(int(value) for value in row.get("source_level_local_indices") or []),
                int(row["segment_count"]),
                str(row["direction"]),
                bool(row.get("is_sure")),
            )
            for row in rows
        ]

    assert signature(first) == signature(second)


def test_real_mt5_window_5326_5340_member_ddgg_overlap_is_blocked_before_l1() -> None:
    source_path = Path(os.environ.get("MT5_FILES_DIR") or Path(__file__).resolve().parents[2] / "artifacts" / "mt5_sync_v24" / "XAUUSD_KL_TYPE_K_1M") / "XAUUSD_KL_TYPE_K_1M_L0.json"
    if not source_path.exists():
        pytest.skip("real MT5 L0 source is not available in this environment")
    source = json.loads(source_path.read_text(encoding="utf-8-sig"))
    raw_segments = source.get("segments") if isinstance(source, dict) else None
    assert isinstance(raw_segments, list)
    segments = []
    for position, row in enumerate(raw_segments, start=1):
        assert isinstance(row, dict)
        segment = dict(row)
        segment["idx"] = position
        segments.append(segment)

    report = classify_same_level_recursive(segments, symbol="XAUUSD", max_level=1)
    level = report["levels"][0]
    payload = level["payload"]
    target = next(
        (
            unit
            for unit in payload["final_units"]
            if int(unit.get("start_seg_idx", -1)) == 5326
            and int(unit.get("end_seg_idx", -1)) == 5340
        ),
        None,
    )
    # The old whole-swing walk is no longer admitted.  The L0 repair DP must
    # select a legal odd partition instead of carrying that blocked 15-seg
    # candidate into formal L1.
    assert target is None
    formal_ids = {
        int(row["source_final_unit_id"])
        for row in level.get("formal_next_segments") or []
    }

    legal_ranges = {
        (5234, 5240),
        (5319, 5325),
        (5608, 5616),
        (5640, 5646),
        (5702, 5710),
    }
    units_by_range = {
        (
            int(unit.get("start_seg_idx", -1)),
            int(unit.get("end_seg_idx", -1)),
        ): unit
        for unit in payload["final_units"]
    }
    for start_idx, end_idx in legal_ranges:
        legal = units_by_range[(start_idx, end_idx)]
        assert legal.get("recursive_projection_blocked") is not True
        assert int(legal["final_unit_id"]) in formal_ids

    audit = audit_final_same_level_walks(payload)
    assert all(
        int(row.get("start_seg_idx", -1)) != 5326
        or int(row.get("end_seg_idx", -1)) != 5340
        for row in audit["unit_audits"]
    )


def test_complete_walk_internal_center_roles_match_manual_five_red_ranges() -> None:
    """The audit-only role pass must keep connectors/leaves out of DD/GG."""
    source_path = Path(os.environ.get("MT5_FILES_DIR") or Path(__file__).resolve().parents[2] / "artifacts" / "mt5_sync_v24" / "XAUUSD_KL_TYPE_K_1M") / "XAUUSD_KL_TYPE_K_1M_L0.json"
    manual_path = REPO_ROOT / "rengong" / "xauusd_l0_three_walk_dispute_annotations_v2.json"
    if not source_path.exists() or not manual_path.exists():
        pytest.skip("real L0 source and role annotations are required")

    raw_source = json.loads(source_path.read_text(encoding="utf-8-sig"))
    source_segments = []
    for position, raw_row in enumerate(raw_source["segments"], start=1):
        row = dict(raw_row)
        row["idx"] = position
        source_segments.append(row)
    manual_payload = json.loads(manual_path.read_text(encoding="utf-8-sig"))
    by_range: dict[tuple[int, int], dict] = {}
    for annotation in manual_payload["cases"]:
        start, end = (int(value) for value in annotation["disputed_range"])
        by_range.setdefault((start, end), annotation)

    expected_ranges = {
        (3739, 3745),
        (3840, 3848),
        (4263, 4269),
        (4868, 4876),
        (4891, 4899),
    }
    assert expected_ranges.issubset(by_range)

    for start, end in sorted(expected_ranges):
        annotation = by_range[(start, end)]
        rows = source_segments[start - 1 : end]
        result = _detect_complete_walk_internal_centers(rows)

        assert result["valid"] is True
        assert result["relative_offsets"] == list(range(end - start + 1))
        observed_roles = [
            (
                int(role["relative_offset"]),
                str(role["role"]),
                role.get("center_id"),
            )
            for role in result["segment_roles"]
        ]
        expected_roles = [
            (
                int(role["global_idx"]) - start,
                str(role["role"]),
                role.get("center_id"),
            )
            for role in annotation["segment_roles"]
        ]
        assert observed_roles == expected_roles

        assert len(result["centers"]) == 1
        expected_center = annotation["manual_centers"][0]
        center = result["centers"][0]
        assert center["core_relative_offsets"] == [
            int(value) - start for value in expected_center["member_global_indices"]
        ]
        assert center["extension_relative_offsets"] == [
            int(value) - start for value in expected_center["extension_global_indices"]
        ]
        assert all("idx" not in role and "global_idx" not in role for role in result["segment_roles"])
        assert all("idx" not in center and "global_idx" not in center for center in result["centers"])

        segment_by_idx = {int(row["idx"]): row for row in rows}
        explicit_center = {
            "center_id": 0,
            "member_global_indices": [
                start + int(value) for value in center["core_relative_offsets"]
            ],
            "extension_global_indices": [
                start + int(value) for value in center["extension_relative_offsets"]
            ],
        }
        assert _walk_structure_violations(
            list(range(start, end + 1)),
            segment_by_idx,
            source_centers=[explicit_center],
        ) == []


def test_complete_walk_internal_center_roles_ignore_provenance_metadata() -> None:
    source_path = Path(os.environ.get("MT5_FILES_DIR") or Path(__file__).resolve().parents[2] / "artifacts" / "mt5_sync_v24" / "XAUUSD_KL_TYPE_K_1M") / "XAUUSD_KL_TYPE_K_1M_L0.json"
    if not source_path.exists():
        pytest.skip("real MT5 L0 source is not available in this environment")

    raw_source = json.loads(source_path.read_text(encoding="utf-8-sig"))
    source_segments = []
    for position, raw_row in enumerate(raw_source["segments"], start=1):
        row = dict(raw_row)
        row["idx"] = position
        source_segments.append(row)

    red_ranges = [
        (3739, 3745),
        (3840, 3848),
        (4263, 4269),
        (4868, 4876),
        (4891, 4899),
    ]
    for start, end in red_ranges:
        rows = source_segments[start - 1 : end]
        tagged_rows = [
            {
                **row,
                "source_level": "L0",
                "source": "recursive_same_level_confirmed_walk",
            }
            for row in rows
        ]
        assert _detect_complete_walk_internal_centers(rows) == _detect_complete_walk_internal_centers(tagged_rows)
