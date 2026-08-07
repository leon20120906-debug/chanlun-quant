from chan_recursive_engine.pipeline.refinement_core import (
    _apply_projection_overlap_repair_with_complex_guard,
    _apply_post_overlap_singleton_rebalance_rule,
    _find_first_independent_overlapping_center_pair,
    _repair_same_direction_overlap_chain,
    _select_same_direction_overlap_repair_boundaries,
)
import chan_recursive_engine.pipeline.refinement_overlap_chain as refinement_overlap_chain


def _seg(idx: int, p2: float, direction: str = "up") -> dict:
    return {
        "idx": idx,
        "name": f"S{idx}",
        "direction": direction,
        "p1": float(p2 - 1),
        "p2": float(p2),
        "low": float(min(p2 - 1, p2)),
        "high": float(max(p2 - 1, p2)),
    }


def test_overlap_center_pair_prefers_first_independent_full_overlap_pair():
    centers = [
        {
            "segment_indices": [1, 2, 3],
            "full_low": 90.0,
            "full_high": 100.0,
            "segment_count": 3,
        },
        {
            "segment_indices": [4, 5, 6],
            "full_low": 95.0,
            "full_high": 105.0,
            "segment_count": 3,
        },
        {
            "segment_indices": [2, 3, 4],
            "full_low": 80.0,
            "full_high": 85.0,
            "segment_count": 3,
        },
    ]

    pair = _find_first_independent_overlapping_center_pair(centers)

    assert pair is not None
    assert pair[0]["segment_indices"] == [1, 2, 3]
    assert pair[1]["segment_indices"] == [4, 5, 6]


def test_overlap_repair_boundary_selection_uses_center_span_and_directional_gain():
    seg_by_idx = {
        1: _seg(1, 100.0, "up"),
        2: _seg(2, 98.0, "up"),
        3: _seg(3, 95.0, "up"),
        4: _seg(4, 99.0, "up"),
        5: _seg(5, 93.0, "up"),
        6: _seg(6, 97.0, "up"),
        7: _seg(7, 92.0, "up"),
    }
    merged_group = {
        "label": "G",
        "direction": "up",
        "start_seg_idx": 1,
        "end_seg_idx": 7,
    }
    centers = [
        {"segment_indices": [2, 3, 4], "full_low": 90.0, "full_high": 100.0, "segment_count": 3},
        {"segment_indices": [5, 6], "full_low": 95.0, "full_high": 105.0, "segment_count": 2},
    ]

    selected = _select_same_direction_overlap_repair_boundaries(
        direction="up",
        merged_group=merged_group,
        centers=centers,
        matched_rule_ids={"S2_any_two_center_overlap"},
        seg_by_idx=seg_by_idx,
    )

    assert selected is not None
    assert selected["first_boundary"] == 4
    assert selected["second_boundary"] == 5
    assert selected["center_selection_rule"] == "S2_any_two_center_overlap"
    assert selected["center_span"] == [2, 6]
    assert selected["anchor_gain"] == 6.0


def test_projection_overlap_repair_guard_returns_payload_shape_for_stable_input():
    groups = [
        {"label": "G1", "direction": "up", "start_seg_idx": 1, "end_seg_idx": 3, "segment_indices": [1, 2, 3]},
        {"label": "G2", "direction": "down", "start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [4, 5, 6]},
    ]
    seg_by_idx = {idx: _seg(idx, 100.0 + idx, "up" if idx % 2 else "down") for idx in range(1, 7)}

    repaired, events, guard = _apply_projection_overlap_repair_with_complex_guard(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=3,
    )

    assert repaired == groups
    assert events == []
    assert guard == {
        "baseline_complex_group_count": 0,
        "repaired_complex_group_count": 0,
        "reverted_due_to_complex_reintroduced": False,
        "reverted_event_count": 0,
        "reverted_events": [],
    }


def test_post_overlap_singleton_rebalance_smoke_keeps_stable_input_unchanged():
    groups = [
        {"label": "G1", "direction": "up", "start_seg_idx": 1, "end_seg_idx": 3, "segment_indices": [1, 2, 3]},
        {"label": "G2", "direction": "down", "start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [4, 5, 6]},
    ]
    seg_by_idx = {idx: _seg(idx, 100.0 + idx, "up" if idx % 2 else "down") for idx in range(1, 7)}

    updated, events = _apply_post_overlap_singleton_rebalance_rule(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=3,
    )

    assert updated == groups
    assert events == []


def test_same_direction_overlap_chain_repair_mutates_into_three_alternating_groups(monkeypatch):
    seg_by_idx = {
        1: _seg(1, 100.0, "up"),
        2: _seg(2, 98.0, "up"),
        3: _seg(3, 95.0, "up"),
        4: _seg(4, 99.0, "up"),
        5: _seg(5, 93.0, "up"),
        6: _seg(6, 97.0, "up"),
        7: _seg(7, 92.0, "up"),
    }
    left = {
        "label": "G1",
        "direction": "up",
        "start_seg_idx": 1,
        "end_seg_idx": 3,
        "segment_count": 3,
        "segment_indices": [1, 2, 3],
        "source_labels": ["G1"],
    }
    right = {
        "label": "G2",
        "direction": "up",
        "start_seg_idx": 4,
        "end_seg_idx": 7,
        "segment_count": 4,
        "segment_indices": [4, 5, 6, 7],
        "source_labels": ["G2"],
    }

    def fake_review(*, groups, seg_by_idx, min_segment_count):
        merged = groups[0]
        return {
            "review_candidates": [
                {
                    "label": merged["label"],
                    "overlap_center_count": 2,
                    "full_overlap_chain_length": 2,
                    "overlap_centers": [
                        {"segment_indices": [2, 3, 4], "full_low": 90.0, "full_high": 100.0, "segment_count": 3},
                        {"segment_indices": [5, 6], "full_low": 95.0, "full_high": 105.0, "segment_count": 2},
                    ],
                }
            ]
        }

    monkeypatch.setattr(refinement_overlap_chain, "_build_upgrade_review_for_groups", fake_review)
    monkeypatch.setattr(
        refinement_overlap_chain,
        "classify_complex_group_split",
        lambda features: {
            "predicted_decision": "split",
            "matched_rules": [{"rule_id": "S2_any_two_center_overlap"}],
            "features": dict(features),
        },
    )
    monkeypatch.setattr(refinement_overlap_chain, "_complex_group_count_for_groups", lambda **kwargs: 0)

    result = _repair_same_direction_overlap_chain(
        chain_groups=[left, right],
        previous_group=None,
        next_group=None,
        seg_by_idx=seg_by_idx,
        min_segment_count=3,
        repair_scope="unit_test_chain",
    )

    assert result is not None
    repaired, event = result
    assert [(item["start_seg_idx"], item["end_seg_idx"], item["direction"]) for item in repaired] == [
        (1, 4, "up"),
        (5, 5, "down"),
        (6, 7, "up"),
    ]
    assert event["repair_scope"] == "unit_test_chain"
    assert event["center_selection_rule"] == "S2_any_two_center_overlap"
    assert event["first_boundary"] == 4
    assert event["second_boundary"] == 5
