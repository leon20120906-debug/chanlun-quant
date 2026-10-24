from __future__ import annotations

import json
from pathlib import Path

from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_same_level_walks


REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = REPO_ROOT / "artifacts" / "l0_trend_visualization"
RUST_SYNC = REPO_ROOT / "rust_core" / "artifacts" / "mt5_sync"


def _load_segments(name: str) -> list[dict]:
    payload = json.loads((ARTIFACTS / name).read_text(encoding="utf-8"))
    return [dict(row) for row in payload["segments"]]


def _load_direct_l0_full_sample(symbol_dir: str, *, count: int = 500) -> list[dict]:
    """Load direct engine L0 output, not a side-path visualization export."""
    path = RUST_SYNC / symbol_dir / f"{symbol_dir}_L0_full.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [dict(row) for row in payload["segments"][:count]]


def _assert_final_invariants(payload: dict) -> None:
    policy = payload["final_assembly_policy"]
    assert policy["schema_version"] == "l0_same_level_final_assembly_v3"
    assert policy["parent_boundaries"] == "hard_frozen"
    assert "one_segment_residual_repartition" in policy["shared_solver_profiles"]
    assert "terminal_real_extreme" in policy["shared_solver_profiles"]
    assert "forward_one_group_endpoint_exception" in policy["shared_solver_profiles"]
    assert "internal_nonwalk_unit_self_repartition_via_shared_solver" in policy["ordered_rules"]
    assert "mark_unresolved_input_prefix_suffix_boundary_pending_without_l1" in policy["ordered_rules"]

    validation = payload["validation"]
    assert validation["is_valid_full_cover"] is True
    assert validation["missing_segment_indices"] == []
    assert validation["duplicate_segment_indices"] == []
    assert validation["even_unit_ids"] == []
    assert validation["same_direction_adjacent_pairs"] == []
    assert validation["final_residual_count"] == 0
    assert all(int(row["segment_count"]) >= 3 and int(row["segment_count"]) % 2 == 1 for row in payload["final_units"])

    l1 = payload["l1_confirmation"]
    assert l1["confirmed_l1_count"] == len(payload["final_units"])
    assert l1["candidate_l1_count"] == len(payload["final_units"])
    assert l1["validation"]["is_valid_confirmed_l1_sequence"] is True
    for l1_row, final_unit in zip(l1["confirmed_l1_segments"], payload["final_units"]):
        assert int(l1_row["begin_l0_seg_idx"]) == int(final_unit["start_seg_idx"])
        assert int(l1_row["end_l0_seg_idx"]) == int(final_unit["end_seg_idx"])


def _assert_residual_repartitions_use_shared_solver(payload: dict) -> None:
    """Guard against silently routing one-seg residuals back to a bespoke DP."""
    for repair in payload["final_assembly_repairs"]:
        if repair.get("repair_type") not in {
            "one_seg_residual_forward_rebalance",
            "one_seg_residual_backward_rebalance",
        }:
            continue
        # A later endpoint window may legally recompose the output range, so
        # the durable audit point is the repair record rather than current
        # final-unit range equality.
        assert repair.get("partition_profile") == "one_segment_residual_repartition"


def _assert_direct_l0_slice_has_no_internal_residual_or_fake_l1(payload: dict) -> None:
    """Input edges may be pending; internal residuals may not leak to L1."""
    validation = payload["validation"]
    assert validation["is_valid_full_cover"] is True
    assert validation["final_residual_count"] == 0
    assert validation["short_residual_unit_ids"] == []
    assert validation["same_direction_adjacent_pairs"] == []

    l1 = payload["l1_confirmation"]
    assert l1["confirmed_l1_count"] == validation["final_walk_count"]
    assert l1["unconfirmed_final_unit_count"] == validation["final_boundary_pending_count"]
    assert all(
        row.get("unit_type") == "boundary_pending"
        for row in l1["unconfirmed_final_units"]
    )
    assert l1["validation"]["is_valid_confirmed_l1_sequence"] is True


def test_default_500_same_level_golden_summary_and_invariants() -> None:
    payload = classify_l0_same_level_walks(
        _load_segments("l0_four_center_dedup_containment_midpoint_trends_500.json")
    )
    _assert_final_invariants(payload)
    _assert_residual_repartitions_use_shared_solver(payload)
    assert payload["validation"]["final_unit_count"] == 86
    assert payload["l1_confirmation"]["strict_pending_l1_count"] == 19


def test_eurusd_500_p21_gap_forward_endpoint_exception_chain() -> None:
    payload = classify_l0_same_level_walks(_load_segments("eurusd_l0_latest_500_segments.json"))
    _assert_final_invariants(payload)
    _assert_residual_repartitions_use_shared_solver(payload)
    assert payload["validation"]["final_unit_count"] == 98
    assert payload["l1_confirmation"]["strict_pending_l1_count"] == 27

    repairs = payload["final_assembly_repairs"]
    residual_repair = next(
        row
        for row in repairs
        if row.get("repair_type") == "one_seg_residual_backward_rebalance"
        and row.get("source_labels") == ["P21", "GAP102"]
    )
    assert residual_repair["source_range"] == [311, 318]
    assert residual_repair["replacement_ranges"] == [[311, 313], [314, 318]]

    forward_repair = next(
        row
        for row in repairs
        if row.get("repair_type") == "forward_endpoint_exception_recomposition"
        and row.get("source_labels") == ["P21..GAP102.B1", "P22.R0.G0"]
    )
    assert forward_repair["replacement_ranges"] == [[314, 316], [317, 321]]
    assert forward_repair["replacement_long_block_statuses"] == [
        "short_block",
        "first_segment_spans_full_range_terminal_exception",
    ]

    units_by_range = {
        (int(row["start_seg_idx"]), int(row["end_seg_idx"])): row
        for row in payload["final_units"]
    }
    assert units_by_range[(314, 316)]["source_layer"] == "forward_endpoint_exception_recomposition"
    assert units_by_range[(317, 321)]["forward_endpoint_exception_accepted"] is True


def test_nzdusd_direct_engine_l0_500_has_a_valid_l0_to_l1_chain() -> None:
    """A second instrument proves the final flow accepts raw L0-full schema."""
    payload = classify_l0_same_level_walks(
        _load_direct_l0_full_sample("NZDUSD_KL_TYPE_K_1M")
    )
    _assert_final_invariants(payload)
    _assert_residual_repartitions_use_shared_solver(payload)


def test_two_direct_engine_l0_2000_slices_keep_edges_pending_not_fake_l1() -> None:
    for symbol in ("EURUSD_KL_TYPE_K_1M", "NZDUSD_KL_TYPE_K_1M"):
        payload = classify_l0_same_level_walks(
            _load_direct_l0_full_sample(symbol, count=2000)
        )
        _assert_direct_l0_slice_has_no_internal_residual_or_fake_l1(payload)
