from copy import deepcopy

from chan_recursive_engine.pipeline.postfilter_recursive import (
    _terminal_structural_residual_scope,
    _try_direct_lower_completed_block_refinement,
)


def test_terminal_structure_failure_reaches_existing_v51_only_with_trusted_scope():
    # The complete issue set from the saved natural-gas L3 failure. These are
    # structural findings; they must reach the existing legal-block recovery.
    issues = [
        "confirmed_reverse_walk_breaks_origin",
        "entry_contains_complete_center",
        "forming_no_legal_role_frontier",
        "forming_walk_origin_not_directional_p1_p2_extreme",
        "no_hard_clean_structural_completion_path_in_source_closure",
        "unknown_forming_kind",
        "unresolved_atoms_are_not_a_forming_walk",
    ]
    entry = {"level": "L3", "payload": {
        "segments": [{"idx": 1, "is_sure": True, "low": 3.298, "high": 4.093,
            "p1": 3.298, "p2": 3.644, "t1": "2025-01-07 22:27:00",
            "t2": "2025-01-24 23:39:00", "source_final_unit_id": 1,
            "source_level_local_indices": [2, 3, 4],
            "source_root_l0_segment_indices": [39, 40, 41]}],
        "final_units": [{"final_unit_id": 0, "unit_type": "residual",
            "completion_state": "blocked", "source_layer": "ver9_boundary_pending",
            "start_seg_idx": 1, "end_seg_idx": 1, "segment_indices": [1]}],
    }}
    assessment = {"failed_contracts": ["no_internal_residual"], "audit_fail_count": 1,
        "failed_units": [{"final_unit_id": 0, "issue_types": issues}]}
    assert _terminal_structural_residual_scope(entry, assessment)["eligible"] is True

    # A copied overlap label cannot authorize a wider search. Both the
    # confirmed member proof and the protected cut have to be reconstructed.
    unverified = deepcopy(assessment)
    unverified["failed_units"][0]["issue_types"].append(
        "center_dd_gg_overlap_unabsorbable_pair_proof"
    )
    assert not _terminal_structural_residual_scope(entry, unverified)["eligible"]

    unknown = deepcopy(assessment)
    unknown["failed_units"][0]["issue_types"].append("source_binding_corrupted")
    assert _terminal_structural_residual_scope(entry, unknown)["eligible"] is False
    unconfirmed = deepcopy(entry)
    unconfirmed["payload"]["segments"][0]["is_sure"] = False
    assert _terminal_structural_residual_scope(unconfirmed, assessment)["eligible"] is False
    duplicate = deepcopy(entry)
    duplicate["payload"]["segments"][0]["source_root_l0_segment_indices"] = [39, 39]
    assert _terminal_structural_residual_scope(duplicate, assessment)["eligible"] is False

    recovery, report = _try_direct_lower_completed_block_refinement(
        entry["payload"]["segments"], child={"level": "L2"}, parent=entry,
        symbol="test", parent_residual_scope={"eligible": True})
    assert recovery is None
    assert report["reason"] == "lower_scope_is_not_verified_complete_and_unfrozen"
