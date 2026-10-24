import pytest

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION,
    build_candidates,
    minimum_completed_prefix_path,
)
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level


def atoms(points):
    return [
        {
            "idx": index + 1,
            "p1": start,
            "p2": end,
            "low": min(start, end),
            "high": max(start, end),
            "direction": "up" if end > start else "down",
            "is_sure": True,
        }
        for index, (start, end) in enumerate(zip(points, points[1:]))
    ]


def walk_unit(rows):
    return {
        "final_unit_id": 0,
        "unit_type": "walk",
        "direction": rows[0]["direction"],
        "start_seg_idx": 1,
        "end_seg_idx": len(rows),
        "segment_count": len(rows),
        "segment_indices": list(range(1, len(rows) + 1)),
        "is_sure": True,
    }


CASES = {
    "both": [0, 10, 4, 9, 3, 12],
    "start_only": [0, 10, 4, 12, 3, 9],
    "end_only": [2, 10, 0, 8, 3, 12],
    "neither": [2, 10, 0, 12, 3, 9],
}


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize(
    "name,accepted,status",
    [
        ("both", True, "strict_both_endpoints"),
        ("start_only", False, "endpoint_extreme_violation"),
        ("end_only", False, "endpoint_extreme_violation"),
        ("neither", False, "endpoint_extreme_violation"),
    ],
)
def test_v20_five_segment_candidate_and_all_level_audits_agree(
    sign, name, accepted, status
):
    rows = atoms([sign * value for value in CASES[name]])
    graph, _ = build_candidates(rows, endpoint_policy="legacy_compatible")
    candidates = [
        candidate for candidate in graph.get(0, [])
        if int(candidate["end_offset"]) == 4
    ]
    assert bool(candidates) is accepted
    if candidates:
        assert candidates[0]["partition_endpoint_status"] == status

    for level in ("L0", "L1", "L2", "L3"):
        payload = {
            "base_level": level,
            "rule_version": RULE_VERSION,
            "rules": {"endpoint_policy": "legacy_compatible"},
            "segments": rows,
            "final_units": [walk_unit(rows)],
        }
        unit_audit = audit_final_same_level_walks(payload)["unit_audits"][0]
        assert unit_audit["endpoint_audit"]["status"] == status
        assert (
            "endpoint_not_at_required_extremes" not in unit_audit["issue_types"]
        ) is accepted


@pytest.mark.parametrize("sign", [1, -1])
def test_v20_three_segment_relaxation_and_explicit_strict_mode(sign):
    rows = atoms([sign * value for value in [2, 10, 0, 9]])
    default_graph, _ = build_candidates(rows, endpoint_policy="legacy_compatible")
    strict_graph, _ = build_candidates(rows, endpoint_policy="strict")
    assert any(candidate["end_offset"] == 2 for candidate in default_graph[0])
    assert not any(candidate["end_offset"] == 2 for candidate in strict_graph.get(0, []))

    payload = {
        "base_level": "L2",
        "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": rows,
        "final_units": [walk_unit(rows)],
    }
    audit = audit_final_same_level_walks(payload)["unit_audits"][0]
    assert audit["status"] == "pass"
    assert audit["endpoint_audit"]["status"] == "both_endpoint_extremes_soft_rank_only"
    payload["rules"]["endpoint_policy"] = "strict"
    strict_audit = audit_final_same_level_walks(payload)["unit_audits"][0]
    assert "endpoint_not_at_required_extremes" in strict_audit["issue_types"]


def test_v20_nonextreme_forming_start_is_not_irreversibly_blocked(
    monkeypatch,
):
    import chan_recursive_engine.pipeline.l0_whole_priority as whole_priority

    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setattr(
        whole_priority,
        "build_candidates",
        lambda *args, **kwargs: ({}, {}),
    )
    forming = _classify_recursive_level(
        atoms([2, 10, 0, 1, -1]), symbol="SYNTHETIC", level_name="L2"
    )
    assert [
        (unit["start_seg_idx"], unit["end_seg_idx"], unit["unit_type"])
        for unit in forming["payload"]["final_units"]
    ] == [(1, 4, "boundary_pending")]


def test_v20_keeps_non_endpoint_hard_gate():
    rows = atoms([80, 108, 98, 106, 100, 126, 110, 120, 107, 138])
    payload = {
        "base_level": "L0",
        "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": rows,
        "final_units": [walk_unit(rows)],
    }
    issues = audit_final_same_level_walks(payload)["unit_audits"][0]["issue_types"]
    assert "unresolved_upgrade_b_ggdd_overlap" in issues


AUSSIE_STABLE_DDGG_POINTS = [
    7773.0, 7722.0, 7919.0, 7801.0, 7934.0, 7881.0, 7962.0,
    7860.0, 7974.0, 7934.0, 8021.0, 7926.0, 8001.0, 7810.0,
    7974.0, 7881.0, 7981.0, 7705.0, 7756.0, 7139.0, 7401.0,
    7207.0, 7616.0, 7311.0, 7874.0, 7465.0, 7803.0,
]


def test_v20_even_tail_with_stable_ddgg_proof_is_blocked_and_audited(
    monkeypatch,
):
    import chan_recursive_engine.pipeline.l0_whole_priority as whole_priority

    rows = atoms(AUSSIE_STABLE_DDGG_POINTS)
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setattr(
        whole_priority,
        "build_candidates",
        lambda *args, **kwargs: ({}, {}),
    )
    result = _classify_recursive_level(
        rows, symbol="AUSSIE_DDGG", level_name="L1"
    )
    terminal = result["payload"]["final_units"][-1]
    assert terminal["unit_type"] == "residual"
    assert "center_dd_gg_overlap_unabsorbable_pair_proof" in (
        terminal["hard_structure_violations"]
    )
    witness = terminal["forming_unabsorbable_ddgg_witness"]
    assert witness["left_member_seg_indices"] == [4, 16]
    assert witness["right_member_seg_indices"] == [20, 24]
    assert witness["member_union_count"] == 18
    assert witness["required_end_seg_idx"] == 25

    forged_pending = {
        "final_unit_id": 0,
        "unit_type": "boundary_pending",
        "direction": rows[0]["direction"],
        "start_seg_idx": 1,
        "end_seg_idx": len(rows),
        "segment_count": len(rows),
        "segment_indices": list(range(1, len(rows) + 1)),
        "is_sure": True,
    }
    forged_payload = {
        "base_level": "L1",
        "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": rows,
        "final_units": [forged_pending],
    }
    forged_audit = audit_final_same_level_walks(forged_payload)[
        "unit_audits"
    ][0]
    assert forged_audit["status"] == "fail"
    assert "center_dd_gg_overlap_unabsorbable_pair_proof" in (
        forged_audit["issue_types"]
    )
    assert forged_audit["forming_unabsorbable_ddgg_witness"][
        "member_union_count"
    ] == 18


def graph_edge(start, end, direction):
    return {
        "start_offset": start,
        "end_offset": end - 1,
        "direction": direction,
        "strict_endpoint_extreme_score": 2,
    }


def test_v20_full_cover_beats_fewer_walks_with_pending_tail():
    graph = {
        0: [graph_edge(0, 3, "up"), graph_edge(0, 5, "up")],
        5: [graph_edge(5, 8, "down")],
    }
    path = minimum_completed_prefix_path(8, graph)
    assert path.edges == ((0, 5, True), (5, 8, True))
    assert path.unresolved_segment_count == 0
    assert path.walk_count == 2


def test_v24_pending_paths_finish_furthest_prefix_before_minimizing_walks():
    graph = {
        0: [graph_edge(0, 3, "up"), graph_edge(0, 5, "up")],
        3: [graph_edge(3, 6, "down")],
    }
    path = minimum_completed_prefix_path(8, graph)
    assert path.edges == ((0, 3, True), (3, 6, True), (6, 8, False))
    assert path.unresolved_segment_count == 2
    assert path.walk_count == 2


def test_v24_same_completed_prefix_still_prefers_fewer_walks():
    graph = {
        0: [graph_edge(0, 3, "up"), graph_edge(0, 6, "up")],
        3: [graph_edge(3, 6, "down")],
    }
    path = minimum_completed_prefix_path(8, graph)
    assert path.edges == ((0, 6, True), (6, 8, False))
    assert path.unresolved_segment_count == 2
    assert path.walk_count == 1
