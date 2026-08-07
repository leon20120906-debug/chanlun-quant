from chan_recursive_engine.pipeline.refinement_core import (
    STRUCTURAL_REPAIR_STRATEGIES,
    _run_structural_repair_strategies,
)
from chan_recursive_engine.pipeline.refinement_structural_strategies import (
    build_structural_repair_strategies,
    run_structural_repair_strategies,
)


def _identity_strategy(*, payload_key: str):
    def apply(*, groups, seg_by_idx, min_segment_count):
        return [dict(item) for item in groups], {payload_key: []}

    return apply


def _change_first_group_strategy(*, groups, seg_by_idx, min_segment_count):
    rows = [dict(item) for item in groups]
    rows[0]["end_seg_idx"] = int(rows[0]["end_seg_idx"]) + 1
    return rows, {"changed_ranges": True}


def test_structural_repair_strategy_order_is_stable():
    assert [strategy.name for strategy in STRUCTURAL_REPAIR_STRATEGIES] == [
        "compress_same_direction_projection_groups",
        "projection_overlap_repair",
        "post_overlap_singleton_rebalance",
        "same_source_same_direction_recut",
        "plain_same_direction_recut",
    ]


def test_structural_strategy_builder_and_runner_track_changes_and_payloads():
    strategies = build_structural_repair_strategies(
        compress_same_direction_projection_groups=_identity_strategy(payload_key="compress_events"),
        projection_overlap_repair=_change_first_group_strategy,
        post_overlap_singleton_rebalance=_identity_strategy(payload_key="rebalance_events"),
        same_source_same_direction_recut=_identity_strategy(payload_key="same_source_events"),
        plain_same_direction_recut=_identity_strategy(payload_key="plain_events"),
    )

    groups, payload = run_structural_repair_strategies(
        strategies=strategies,
        groups=[
            {"label": "G2", "start_seg_idx": 4, "end_seg_idx": 6},
            {"label": "G1", "start_seg_idx": 1, "end_seg_idx": 3},
        ],
        seg_by_idx={},
        min_segment_count=3,
    )

    assert [item["label"] for item in groups] == ["G1", "G2"]
    assert groups[0]["end_seg_idx"] == 4
    summaries = payload["structural_partition_repair_strategies"]
    assert summaries[0]["name"] == "compress_same_direction_projection_groups"
    assert summaries[0]["changed"] is False
    assert summaries[1]["name"] == "projection_overlap_repair"
    assert summaries[1]["changed"] is True
    assert payload["changed_ranges"] is True
    assert payload["compress_events"] == []


def test_core_structural_runner_compatibility_surface_returns_strategy_summary():
    groups, payload = _run_structural_repair_strategies(
        groups=[
            {"label": "G1", "direction": "up", "start_seg_idx": 1, "end_seg_idx": 3, "segment_indices": [1, 2, 3]},
        ],
        seg_by_idx={
            1: {"idx": 1, "direction": "up", "low": 1.0, "high": 2.0, "p1": 1.0, "p2": 2.0},
            2: {"idx": 2, "direction": "down", "low": 1.0, "high": 2.0, "p1": 2.0, "p2": 1.0},
            3: {"idx": 3, "direction": "up", "low": 1.0, "high": 2.0, "p1": 1.0, "p2": 2.0},
        },
        min_segment_count=3,
    )

    assert groups[0]["label"] == "G1"
    assert len(payload["structural_partition_repair_strategies"]) == len(STRUCTURAL_REPAIR_STRATEGIES)
