"""Incremental stitching must preserve independently replayable V32 proofs."""
from copy import deepcopy

from chan_recursive_engine.pipeline import frozen_pending_incremental as frozen
from chan_recursive_engine.pipeline import same_level_recursive as recursive


def test_real_sp500_new_completion_survives_global_projection_audit(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    # Saved failing tail: physical L0 5192-5199, 2026-10-05.
    prices = [7712.3, 7729.6, 7720.1, 7738.4, 7709.9, 7720.9, 7707.2, 7724.7, 7705.9]
    times = [
        "2026-10-02 21:27:00", "2026-10-02 23:06:00", "2026-10-02 23:51:00",
        "2026-10-05 04:42:00", "2026-10-05 08:35:00", "2026-10-05 09:17:00",
        "2026-10-05 10:24:00", "2026-10-05 11:28:00", "2026-10-05 11:48:00",
    ]
    offset = 5191
    local = [
        {"idx": i + 1, "name": f"seg{i + 1}", "t1": times[i], "t2": times[i + 1],
         "p1": a, "p2": b, "high": max(a, b), "low": min(a, b),
         "direction": "up" if b > a else "down", "is_sure": i < 6,
         "source_root_l0_segment_indices": [offset + i + 1],
         "source_level_local_indices": [i + 1]}
        for i, (a, b) in enumerate(zip(prices, prices[1:]))
    ]
    entry = recursive._classify_recursive_level(
        local, symbol="SP500", level_name="L0", fixed_classification_head=True,
    )
    payload = frozen._shift_local_coordinates(entry["payload"], offset)
    payload["final_units"] = frozen._shift_unit_ids(payload["final_units"], 729)
    source = frozen._shift_local_coordinates(local, offset)
    for i, row in enumerate(source, start=offset + 1):
        row["idx"] = i
    payload["segments"] = source
    audit = {}
    projected, units = recursive._project_confirmed_walks_to_next_level_with_snapshot(
        level_payload=payload, input_segments=source, input_level="L0",
        output_level="L1", projection_audit_sink=audit,
    )
    audit = frozen._materialize_projection_audit_segment_indices(audit, source, level_name="L0")
    frozen._require_current_walk_audit_coverage(audit, units, level_name="L0")
    assert audit["fail_count"] == 0
    assert len(projected) == 1 and projected[0]["is_sure"] is True
    assert projected[0]["source_final_unit_id"] == 729
    assert projected[0]["source_root_l0_segment_indices"] == [5192, 5193, 5194]
    proof = units[0]["completion_confirmation_witness"]
    assert proof["confirmation_root_range"] == [5195, 5197]
    assert proof["completion_chain_steps"][0]["range"] == [5195, 5197]


def test_nested_completion_and_qualification_ranges_shift_without_touching_provenance():
    proof = {
        "completed_candidate_range": [1, 3], "reverse_structure_range": [4, 6],
        "confirmation_root_range": [10, 12], "confirmation_effective_seg_idx": 12,
        "evidence_confirmation_asof_seg_idx": 12, "nested_confirmation_depth": 2,
        "completion_chain_steps": [
            {"range": [4, 6], "segment_count": 3, "role": "completed_immediate_successor"},
            {"range": [10, 12], "segment_count": 3, "role": "natural_q0_strict_terminal_root"},
        ],
    }
    payload = {
        "completion_confirmation_witness": proof,
        "three_seg_strict_successor_qualification_witness": {
            **deepcopy(proof), "qualified_candidate_range": [1, 3],
            "qualification_effective_seg_idx": 12,
        },
        "source_root_l0_segment_indices": [9000, 9001, 9002],
        "root_range": [9000, 9002], "unrelated": {"range": [1.25, 2.5]},
    }
    shifted = frozen._shift_local_coordinates(payload, 100)
    for key in ("completion_confirmation_witness", "three_seg_strict_successor_qualification_witness"):
        witness = shifted[key]
        assert witness["confirmation_root_range"] == [110, 112]
        assert [step["range"] for step in witness["completion_chain_steps"]] == [[104, 106], [110, 112]]
        assert [step["segment_count"] for step in witness["completion_chain_steps"]] == [3, 3]
        assert witness["confirmation_effective_seg_idx"] == 112
        assert witness["nested_confirmation_depth"] == 2
    assert shifted["three_seg_strict_successor_qualification_witness"]["qualification_effective_seg_idx"] == 112
    for key in ("source_root_l0_segment_indices", "root_range", "unrelated"):
        assert shifted[key] == payload[key]
    assert proof["confirmation_root_range"] == [10, 12]


def test_incremental_cross_boundary_reference_keeps_global_roots_and_protects_every_member():
    # A five-member observation with one extension pair. The root identities
    # belong to a lower level and already use that level's full-history indices.
    reference = {
        "completed_candidate_range": [1, 3],
        "reference_source_indices": [3, 4, 5, 6, 7],
        "reference_left_owned_indices": [3],
        "reference_right_owned_indices": [4, 5, 6, 7],
        "reference_extension_pairs": [{"segment_indices": [6, 7]}],
        "absorbed_direct_reverse_range": [4, 8],
        "leave_seg_idx": 8, "confirm_seg_idx": 9, "confirmation_effective_seg_idx": 9,
        "reference_root_l0_segment_indices": [203, 217, 222, 236, 240],
        "leave_root_l0_segment_indices": [247], "confirm_root_l0_segment_indices": [251],
    }
    shifted = frozen._shift_local_coordinates(reference, 100)
    assert shifted["confirm_seg_idx"] == 109
    assert shifted["reference_source_indices"] == [103, 104, 105, 106, 107]
    assert shifted["reference_left_owned_indices"] == [103]
    assert shifted["reference_right_owned_indices"] == [104, 105, 106, 107]
    assert shifted["reference_extension_pairs"][0]["segment_indices"] == [106, 107]
    assert shifted["absorbed_direct_reverse_range"] == [104, 108]
    for key in ("reference_root_l0_segment_indices", "leave_root_l0_segment_indices", "confirm_root_l0_segment_indices"):
        assert shifted[key] == reference[key]
    assert frozen._explicit_local_dependency_indices(shifted) == set(range(101, 110))

    released = frozen._shift_local_coordinates({
        "cross_boundary_reference_reservation_release": {
            "failed_retrace_seg_idx": 9, "absorbed_direct_reverse_range": [4, 8],
            "evidence_confirmation_asof_seg_idx": 9,
        }
    }, 100)
    assert released["cross_boundary_reference_reservation_release"]["failed_retrace_seg_idx"] == 109
    assert frozen._explicit_local_dependency_indices(released) == set(range(104, 110))
