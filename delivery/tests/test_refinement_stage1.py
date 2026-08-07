from chan_recursive_engine.analysis.complex_group_stage2 import Stage2Center
from chan_recursive_engine.pipeline.refinement_core import (
    _build_recursive_force_blocks as core_build_recursive_force_blocks,
    _build_stage1_features as core_build_stage1_features,
    _build_upgrade_review_for_groups as core_build_upgrade_review_for_groups,
)
from chan_recursive_engine.pipeline.refinement_recursive_force import _build_recursive_force_blocks
from chan_recursive_engine.pipeline.refinement_stage1 import (
    _build_stage1_features,
    _build_upgrade_review_for_groups,
    _default_stage1_prediction,
    _review_index,
)


def test_refinement_stage1_helpers_keep_core_compatibility_imports():
    assert core_build_stage1_features is _build_stage1_features
    assert core_build_upgrade_review_for_groups is _build_upgrade_review_for_groups
    assert core_build_recursive_force_blocks is _build_recursive_force_blocks


def test_refinement_stage1_feature_payload_and_default_prediction_are_stable():
    raw_group = {
        "label": "G1",
        "segment_count": "5",
    }
    review_item = {
        "overlap_center_count": "2",
        "full_overlap_chain_length": "2",
        "overlap_centers": [
            {"segment_count": 3},
            {"segment_count": 5},
        ],
    }

    features = _build_stage1_features(raw_group=raw_group, review_item=review_item)

    assert features == {
        "group_label": "G1",
        "segment_count": 5,
        "overlap_center_count": 2,
        "max_overlap_center_length": 5,
        "full_overlap_chain_length": 2,
        "independent_overlap_pair_count": 0,
    }

    default_prediction = _default_stage1_prediction(raw_group, reason="not_in_review_candidates")
    assert default_prediction["group_label"] == "G1"
    assert default_prediction["predicted_decision"] == "no_split"
    assert default_prediction["detail_reason"] == "not_in_review_candidates"


def test_refinement_stage1_review_index_and_upgrade_review_use_numeric_ranges():
    upgrade_review = {
        "review_candidates": [
            {"label": " G1 ", "value": 1},
            {"label": "", "value": 2},
        ]
    }
    assert _review_index(upgrade_review) == {"G1": {"label": " G1 ", "value": 1}}

    groups = [
        {
            "label": "G1",
            "direction": "up",
            "segment_indices": [1, 2, 3],
            "source_labels": ["G1"],
        }
    ]
    seg_by_idx = {
        1: {"idx": 1, "direction": "down", "low": 90.0, "high": 100.0, "p1": 100.0, "p2": 90.0},
        2: {"idx": 2, "direction": "up", "low": 90.0, "high": 96.0, "p1": 90.0, "p2": 96.0},
        3: {"idx": 3, "direction": "down", "low": 92.0, "high": 96.0, "p1": 96.0, "p2": 92.0},
    }

    review = _build_upgrade_review_for_groups(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=1,
    )

    candidate = review["review_candidates"][0]
    assert candidate["label"] == "G1"
    assert candidate["price_low"] == 90.0
    assert candidate["price_high"] == 100.0


def test_refinement_recursive_force_blocks_keep_odd_non_overlapping_spans():
    blocks = _build_recursive_force_blocks(
        start_seg_idx=1,
        end_seg_idx=9,
        centers=[
            Stage2Center.from_mapping(
                {
                    "start_seg_idx": 2,
                    "end_seg_idx": 4,
                    "core_start_seg_idx": 2,
                    "core_end_seg_idx": 4,
                    "segment_indices": [2, 3, 4],
                    "core_segment_indices": [2, 3, 4],
                }
            ),
            Stage2Center.from_mapping(
                {
                    "start_seg_idx": 6,
                    "end_seg_idx": 8,
                    "core_start_seg_idx": 6,
                    "core_end_seg_idx": 8,
                    "segment_indices": [6, 7, 8],
                    "core_segment_indices": [6, 7, 8],
                }
            ),
        ],
    )

    assert [(block.start_seg_idx, block.end_seg_idx) for block in blocks] == [
        (1, 3),
        (4, 6),
        (7, 9),
    ]
    assert all((block.end_seg_idx - block.start_seg_idx + 1) % 2 == 1 for block in blocks)
