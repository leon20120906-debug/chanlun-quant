from chan_recursive_engine.pipeline.refinement_core import (
    _build_singleton_next_extreme_rebalance_candidate,
    _rebalance_singleton_with_next_directional_extreme_groups,
    _singleton_next_rebalance_boundary_candidates,
)
from chan_recursive_engine.pipeline.refinement_utils import (
    SINGLETON_ORIGINAL_EXTREME_REBALANCE_REASON,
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


def _fixture():
    seg_by_idx = {
        1: _seg(1, 100.0, 90.0),
        2: _seg(2, 90.0, 94.0),
        3: _seg(3, 94.0, 91.0),
        4: _seg(4, 91.0, 96.0),
        5: _seg(5, 96.0, 92.0),
        6: _seg(6, 92.0, 98.0),
    }
    singleton = {
        "label": "G1",
        "direction": "down",
        "start_seg_idx": 1,
        "end_seg_idx": 1,
        "segment_count": 1,
        "segment_indices": [1],
        "source_labels": ["G1"],
        "stage2_completion_reason": "no_split_passthrough",
    }
    next_group = {
        "label": "G2",
        "direction": "up",
        "start_seg_idx": 2,
        "end_seg_idx": 6,
        "segment_count": 5,
        "segment_indices": [2, 3, 4, 5, 6],
        "source_labels": ["G2"],
    }
    return seg_by_idx, singleton, next_group


def test_singleton_rebalance_boundary_candidates_include_original_extreme_boundary():
    seg_by_idx, singleton, next_group = _fixture()

    candidates = _singleton_next_rebalance_boundary_candidates(
        singleton=singleton,
        next_group=next_group,
        singleton_extreme=90.0,
        window_end=6,
        seg_by_idx=seg_by_idx,
    )

    assert candidates[0] == (3, 90.0, SINGLETON_ORIGINAL_EXTREME_REBALANCE_REASON)


def test_singleton_rebalance_candidate_builds_odd_left_and_right_groups():
    seg_by_idx, singleton, next_group = _fixture()

    result = _build_singleton_next_extreme_rebalance_candidate(
        singleton=singleton,
        next_group=next_group,
        consumed_groups=[singleton, next_group],
        previous_group=None,
        following_group=None,
        singleton_extreme=90.0,
        boundary_seg_idx=3,
        window_end=6,
        extreme_value=90.0,
        rule=SINGLETON_ORIGINAL_EXTREME_REBALANCE_REASON,
        seg_by_idx=seg_by_idx,
        min_segment_count=3,
    )

    assert result is not None
    left_group, right_group, event = result
    assert (left_group["start_seg_idx"], left_group["end_seg_idx"]) == (1, 3)
    assert (right_group["start_seg_idx"], right_group["end_seg_idx"]) == (4, 6)
    assert left_group["singleton_next_extreme_role"] == "expanded_singleton"
    assert right_group["singleton_next_extreme_role"] == "remaining_next_group"
    assert event["rule"] == SINGLETON_ORIGINAL_EXTREME_REBALANCE_REASON
    assert event["left_segment_count"] == 3
    assert event["right_segment_count"] == 3


def test_singleton_rebalance_loop_mutates_stable_fixture_once():
    seg_by_idx, singleton, next_group = _fixture()

    groups, events = _rebalance_singleton_with_next_directional_extreme_groups(
        groups=[singleton, next_group],
        seg_by_idx=seg_by_idx,
        min_segment_count=3,
    )

    assert [(item["start_seg_idx"], item["end_seg_idx"]) for item in groups] == [(1, 3), (4, 6)]
    assert [item["stage2_completion_reason"] for item in groups] == [
        "singleton_next_extreme_rebalance",
        "singleton_next_extreme_rebalance",
    ]
    assert [item["singleton_next_extreme_role"] for item in groups] == [
        "expanded_singleton",
        "remaining_next_group",
    ]
    assert len(events) == 1
    assert events[0]["singleton_label"] == "G1"
    assert events[0]["next_label"] == "G2"
    assert events[0]["consumed_group_count"] == 2
