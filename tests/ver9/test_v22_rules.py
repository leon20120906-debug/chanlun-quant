"""V22 prefix-three endpoint admission and dynamic historical head anchor."""
from copy import deepcopy

import pytest

from chan_recursive_engine.pipeline.final_walk_audit import (
    _endpoint_audit,
    audit_final_same_level_walks,
)
from chan_recursive_engine.pipeline.l0_whole_priority import (
    LEFT_BOUNDARY_POLICY,
    REVERSE_ORIGIN_FAILURE,
    RULE_VERSION,
    build_candidates,
    classify_l0_whole_priority,
    normalize_source,
    _rightmost_origin_boundary,
)
from chan_recursive_engine.pipeline.same_level_recursive import (
    project_confirmed_walks_to_next_level,
)


LEVELS = ["L0", "L1", "L2", "L3"]
REVERSE_POINTS = [
    2903.29, 2914.31, 2909.63, 2921.47, 2912.91,
    2922.33, 2908.78, 2919.03, 2894.13, 2923.62,
]


def atoms(points, start=1):
    return normalize_source([
        {"idx": start + offset, "p1": first, "p2": second, "is_sure": True}
        for offset, (first, second) in enumerate(zip(points, points[1:]))
    ])


def edges(graph):
    return {
        (int(candidate["start_offset"]), int(candidate["end_offset"]))
        for options in graph.values()
        for candidate in options
    }


def fake_walk(rows, level):
    indices = [int(row["idx"]) for row in rows]
    return {
        "rule_version": RULE_VERSION,
        "base_level": level,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": rows,
        "final_units": [{
            "final_unit_id": 0,
            "unit_type": "walk",
            "direction": str(rows[0]["direction"]),
            "start_seg_idx": indices[0],
            "end_seg_idx": indices[-1],
            "segment_indices": indices,
            "segment_count": len(indices),
            "is_sure": True,
        }],
    }


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("sign", [1, -1])
def test_prefix3_channel_and_independent_audit(level, sign):
    rows = atoms([sign * value for value in [105, 115, 100, 120, 110, 130]])
    graph, _ = build_candidates(rows)
    candidate = next(
        candidate for candidate in graph[0] if int(candidate["end_offset"]) == 4
    )
    assert candidate["endpoint_admission_channel"] == "prefix3_origin_extension"
    assert candidate["prefix3_origin_extension_used"] is True
    assert candidate["prefix3_origin_extension_evidence"]["base3_old_rules_ok"] is True

    audit = audit_final_same_level_walks(fake_walk(deepcopy(rows), level))
    unit = audit["unit_audits"][0]
    assert audit["fail_count"] == 0
    assert unit["endpoint_audit"]["endpoint_admission_channel"] == "prefix3_origin_extension"
    assert unit["endpoint_audit"]["prefix3_origin_extension_used"] is True


@pytest.mark.parametrize("sign", [1, -1])
def test_prefix3_channel_rejects_later_origin_break_and_nonextreme_terminal(sign):
    later_break = atoms([
        sign * value for value in [105, 115, 100, 120, 95, 125, 110, 130]
    ])
    weak_terminal = atoms([
        sign * value for value in [105, 115, 100, 130, 110, 125]
    ])
    assert (0, 6) not in edges(build_candidates(later_break)[0])
    assert (0, 4) not in edges(build_candidates(weak_terminal)[0])


def test_existing_endpoint_channel_wins_over_prefix3_eligibility():
    rows = atoms([100, 90, 95, 80, 110, 70])
    candidate = next(
        candidate for candidate in build_candidates(rows)[0][0]
        if int(candidate["end_offset"]) == 4
    )
    assert candidate["endpoint_admission_channel"] == "last_segment_full_range"
    assert candidate["prefix3_origin_extension_used"] is False


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("sign", [1, -1])
def test_dynamic_head_relocation_repeats_from_shortest_witness(level, sign):
    rows = atoms([
        sign * value
        for value in [100, 90, 95, 80, 110, 70, 80, 60, 120, 50, 60, 40]
    ])
    payload = classify_l0_whole_priority(rows, base_level=level)
    evidence = payload["whole_priority_diagnostics"]["left_boundary_anchor"]
    assert evidence["relocation_count"] == 2
    assert [
        item["witness_segment_count"]
        for item in evidence["head_anchor_relocation_witness"]
    ] == [5, 5]
    assert evidence["head_anchor_original"]["seg_idx"] == 1
    assert evidence["head_anchor_relocated"]["seg_idx"] == 9
    assert evidence["historical_prefix_range"] == [1, 8]
    assert payload["final_units"][0]["unit_type"] == "historical_prefix_residual"
    assert payload["final_units"][0]["segment_indices"] == list(range(1, 9))
    assert payload["final_walks"][0]["segment_indices"] == [9, 10, 11]
    assert audit_final_same_level_walks(payload)["fail_count"] == 0


@pytest.mark.parametrize("sign", [1, -1])
def test_equal_origin_extreme_uses_rightmost_same_direction_boundary(sign):
    rows = atoms([
        sign * value
        for value in [100, 90, 95, 80, 110, 85, 110, 60, 70, 50]
    ])
    position, witness = _rightmost_origin_boundary(
        rows, {"start_offset": 0, "end_offset": 6}
    )
    assert position == 6
    assert witness["matching_same_direction_boundary_seg_indices"] == [5, 7]
    assert witness["selected_new_anchor_seg_idx"] == 7


def test_relocation_boundary_uses_existing_source_continuity_tolerance():
    points = [100, 90, 95, 80, 110, 70, 80, 60]
    rows = atoms(points)
    rows[3]["p2"] = 110.0
    rows[4]["p1"] = 110.0 - 5e-11
    payload = classify_l0_whole_priority(rows)
    evidence = payload["whole_priority_diagnostics"]["left_boundary_anchor"]
    assert evidence["head_anchor_relocated"]["seg_idx"] == 5
    assert evidence["head_anchor_relocated"]["price"] == pytest.approx(110.0 - 5e-11)


def test_relocated_anchor_without_candidate_keeps_suffix_in_place():
    rows = atoms([100, 90, 95, 80, 110, 70])
    payload = classify_l0_whole_priority(rows)
    evidence = payload["whole_priority_diagnostics"]["left_boundary_anchor"]
    assert evidence["status"] == "relocated_anchor_has_no_complete_candidate"
    assert evidence["head_anchor_relocated"]["seg_idx"] == 5
    assert payload["final_units"][0]["segment_indices"] == [1, 2, 3, 4]
    assert payload["final_units"][1]["segment_indices"] == [5]
    assert payload["final_units"][1]["unit_type"] == "boundary_pending"


def test_reverse_hard_failure_is_not_used_to_move_head_anchor():
    rows = atoms(REVERSE_POINTS, 611)
    payload = classify_l0_whole_priority(rows)
    evidence = payload["whole_priority_diagnostics"]["left_boundary_anchor"]
    assert evidence["relocation_count"] == 0
    assert evidence["head_anchor_relocated"] is None
    assert any(
        item.get("range") == [611, 619]
        for item in payload["whole_priority_diagnostics"]["sample_reverse_origin_witnesses"]
    )
    assert REVERSE_ORIGIN_FAILURE in payload["whole_priority_diagnostics"]["candidate_rejection_counts"]


def test_internal_unconfirmed_source_cannot_be_crossed_by_relocation():
    rows = atoms([100, 90, 95, 80, 110, 70, 80, 60])
    rows[3]["is_sure"] = False
    payload = classify_l0_whole_priority(rows)
    evidence = payload["whole_priority_diagnostics"]["left_boundary_anchor"]
    assert evidence["head_anchor_relocation_witness"] == []
    assert evidence["head_anchor_relocated"] is None
    prefix = [
        unit for unit in payload["final_units"]
        if unit["unit_type"] == "historical_prefix_residual"
    ]
    assert not prefix or max(prefix[0]["segment_indices"]) < 4


@pytest.mark.parametrize("level", LEVELS)
def test_relocated_historical_prefix_is_not_formally_projected(level):
    rows = atoms([100, 90, 95, 80, 110, 70, 80, 60])
    payload = classify_l0_whole_priority(rows, base_level=level)
    output = project_confirmed_walks_to_next_level(
        level_payload=payload,
        input_segments=rows,
        input_level=level,
        output_level="L" + str(int(level[1:]) + 1),
    )
    formal = [row for row in output if row.get("is_sure") is True]
    assert formal
    assert min(
        index for row in formal for index in row["source_level_local_indices"]
    ) == 5


def test_strict_policy_keeps_old_endpoint_definition():
    rows = atoms([105, 115, 100, 120, 110, 130])
    graph, _ = build_candidates(rows, endpoint_policy="strict")
    assert (0, 4) not in edges(graph)
    payload = classify_l0_whole_priority(rows, endpoint_policy="strict")
    assert payload["rules"]["endpoint_policy"] == "strict"
    assert payload["rules"]["left_boundary_policy"] == LEFT_BOUNDARY_POLICY


def test_legacy_dir_only_endpoint_audit_does_not_require_v22_direction_field():
    points = [0, 10, 2, 12, 4, 14]
    rows = [
        {
            "idx": offset + 1,
            "p1": first,
            "p2": second,
            "low": min(first, second),
            "high": max(first, second),
            "dir": "UP" if second > first else "DOWN",
        }
        for offset, (first, second) in enumerate(zip(points, points[1:]))
    ]
    result = _endpoint_audit(
        {
            "direction": "up",
            "start_seg_idx": 1,
            "end_seg_idx": 5,
        },
        rows,
    )
    assert result["prefix3_origin_extension_used"] is False
    assert result["prefix3_origin_extension_audit"]["base3_old_rules_ok"] is False


def test_all_unconfirmed_input_remains_pending_not_historical_prefix():
    from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization
    from chan_recursive_engine.production_api import (
        build_official_sidepath_snapshot,
        prepare_official_same_level_bundle,
        validate_l0_to_l4_sidepath_bundle,
    )

    rows = atoms([100, 90, 95])
    for row in rows:
        row["is_sure"] = False
    for cold in (False, True):
        with use_cold_full_initialization(enabled=cold):
            payload = classify_l0_whole_priority(rows)
            bundle = prepare_official_same_level_bundle(
                build_official_sidepath_snapshot(rows, symbol="cold-empty", base_level="5M")
            )
        assert len(payload["final_units"]) == 1
        unit = payload["final_units"][0]
        assert unit["unit_type"] == "boundary_pending"
        assert "historical_prefix_range" not in unit
        assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True
        assert bundle["levels"]["L1"]["segments"] == []

    invalid_origin = atoms([100, 90, 110])
    for row in invalid_origin:
        row["is_sure"] = False
    with use_cold_full_initialization(enabled=True):
        blocked = classify_l0_whole_priority(invalid_origin)
    assert blocked["final_units"][0]["unit_type"] == "residual"
