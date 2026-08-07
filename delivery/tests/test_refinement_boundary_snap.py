from chan_recursive_engine.pipeline.refinement_core import (
    _boundary_pivot_value,
    _boundary_snap_guard_passed,
    _ranked_extreme_boundary_candidates,
    _select_extreme_boundary,
    _snap_group_boundaries_to_extremes,
)


def _seg(idx: int, p1: float, p2: float) -> dict:
    return {
        "idx": idx,
        "name": f"S{idx}",
        "direction": "up" if p2 >= p1 else "down",
        "p1": float(p1),
        "p2": float(p2),
        "low": float(min(p1, p2)),
        "high": float(max(p1, p2)),
    }


def test_boundary_pivot_uses_high_for_up_to_down_and_low_for_down_to_up():
    up_seg = _seg(1, 10.0, 14.0)
    down_seg = _seg(2, 15.0, 11.0)

    assert _boundary_pivot_value(
        left_seg=up_seg,
        right_seg=down_seg,
        left_direction="up",
        right_direction="down",
    ) == 15.0
    assert _boundary_pivot_value(
        left_seg=down_seg,
        right_seg=up_seg,
        left_direction="down",
        right_direction="up",
    ) == 10.0
    assert _boundary_pivot_value(
        left_seg=up_seg,
        right_seg=down_seg,
        left_direction="up",
        right_direction="up",
    ) is None


def test_ranked_boundary_candidates_prioritize_extreme_pivot_then_distance():
    left_group = {
        "label": "L",
        "direction": "up",
        "start_seg_idx": 1,
        "end_seg_idx": 5,
        "segment_count": 5,
    }
    right_group = {
        "label": "R",
        "direction": "down",
        "start_seg_idx": 6,
        "end_seg_idx": 10,
        "segment_count": 5,
    }
    seg_by_idx = {
        1: _seg(1, 1, 2),
        2: _seg(2, 2, 3),
        3: _seg(3, 3, 12),
        4: _seg(4, 4, 14),
        5: _seg(5, 5, 11),
        6: _seg(6, 13, 8),
        7: _seg(7, 12, 7),
        8: _seg(8, 10, 6),
        9: _seg(9, 9, 5),
        10: _seg(10, 8, 4),
    }

    candidates = _ranked_extreme_boundary_candidates(
        left_group=left_group,
        right_group=right_group,
        seg_by_idx=seg_by_idx,
        snap_window=2,
    )

    assert candidates[:2] == [4, 3]
    assert set(candidates) == {3, 4, 5, 6, 7}
    assert _select_extreme_boundary(
        left_group=left_group,
        right_group=right_group,
        seg_by_idx=seg_by_idx,
        snap_window=2,
    ) == 4


def test_boundary_snap_guard_modes_and_caps_are_stable():
    assert _boundary_snap_guard_passed(
        left_before=(1, 1, 3),
        right_before=(1, 1, 3),
        left_after=(0, 1, 3),
        right_after=(0, 1, 3),
        overlap_mode="zero",
        max_center_segment_count=3,
        chain_growth_guard=True,
    )
    assert not _boundary_snap_guard_passed(
        left_before=(1, 1, 3),
        right_before=(1, 1, 3),
        left_after=(1, 2, 3),
        right_after=(0, 1, 3),
        overlap_mode="non_increase",
        max_center_segment_count=3,
        chain_growth_guard=True,
    )
    assert not _boundary_snap_guard_passed(
        left_before=(1, 1, 3),
        right_before=(1, 1, 3),
        left_after=(0, 1, 4),
        right_after=(0, 1, 3),
        overlap_mode="zero",
        max_center_segment_count=3,
        chain_growth_guard=False,
    )


def test_snap_group_boundaries_to_extremes_mutates_adjacent_ranges_and_marks_payload():
    left_group = {
        "label": "L",
        "direction": "up",
        "start_seg_idx": 1,
        "end_seg_idx": 5,
        "segment_count": 5,
        "segment_indices": [1, 2, 3, 4, 5],
        "stage2_completion_reason": "initial",
    }
    right_group = {
        "label": "R",
        "direction": "down",
        "start_seg_idx": 6,
        "end_seg_idx": 10,
        "segment_count": 5,
        "segment_indices": [6, 7, 8, 9, 10],
        "stage2_completion_reason": "initial",
    }
    seg_by_idx = {
        1: _seg(1, 1, 2),
        2: _seg(2, 2, 3),
        3: _seg(3, 3, 12),
        4: _seg(4, 4, 14),
        5: _seg(5, 5, 11),
        6: _seg(6, 13, 8),
        7: _seg(7, 12, 7),
        8: _seg(8, 10, 6),
        9: _seg(9, 9, 5),
        10: _seg(10, 8, 4),
    }

    repaired, snapped_count = _snap_group_boundaries_to_extremes(
        groups=[left_group, right_group],
        seg_by_idx=seg_by_idx,
        snap_window=2,
        guard_enabled=False,
        guard_overlap_mode="delta",
        guard_max_center_segment_count=9,
        guard_chain_growth_guard=True,
    )

    assert snapped_count == 1
    assert [(item["start_seg_idx"], item["end_seg_idx"], item["segment_indices"]) for item in repaired] == [
        (1, 4, [1, 2, 3, 4]),
        (5, 10, [5, 6, 7, 8, 9, 10]),
    ]
    assert [item["stage2_completion_reason"] for item in repaired] == [
        "post_snap_boundary_extreme",
        "post_snap_boundary_extreme",
    ]
    assert [item["post_boundary_snap"] for item in repaired] == [True, True]
