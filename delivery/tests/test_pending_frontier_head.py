"""A frozen pending frontier must keep ordinary later-candidate admission."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from chan_recursive_engine.pipeline import same_level_recursive as recursive
from chan_recursive_engine.pipeline.l0_whole_priority import LEFT_BOUNDARY_POLICY


def _rows(prices, *, level):
    start = datetime(2026, 9, 11, 6, 50)
    times = [(start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")
             for i in range(len(prices))]
    return [
        {"idx": i + 1, "name": f"{level}.{i}", "t1": times[i], "t2": times[i + 1],
         "p1": a, "p2": b, "high": max(a, b), "low": min(a, b),
         "direction": "up" if b > a else "down", "is_sure": True,
         "source_root_l0_segment_indices": [i + 1],
         "source_level_local_indices": [i + 1]}
        for i, (a, b) in enumerate(zip(prices, prices[1:]))
    ]


def test_real_xau_frozen_frontier_keeps_nonextreme_start_candidate(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    # Actual failing L2 tail 117-122: the first up candidate starts above its low.
    source = _rows([4300.44, 4354.94, 4261.06, 4399.20, 4273.95, 4315.53, 4139.01], level="L2")
    entry = recursive._classify_recursive_level(
        source, symbol="XAUUSD", level_name="L2", fixed_classification_head=True,
    )
    payload = entry["payload"]
    assert entry["validation"]["no_internal_residual"]
    assert entry["validation"]["confirmed_plus_pending_exactly_covers_input"]
    assert [(u["unit_type"], u["start_seg_idx"], u["end_seg_idx"])
            for u in payload["final_units"]] == [("walk", 1, 3), ("boundary_pending", 4, 6)]
    assert not payload["final_units"][0]["hard_structure_violations"]
    proof = payload["final_units"][0]["completion_confirmation_witness"]
    assert proof["confirmation_root_range"] == [4, 6]
    assert proof["confirmation_root_natural_q0"] is True
    assert payload["fallback_repair"]["after_audit"]["fail_count"] == 0
    assert len(entry["next_segments"]) == 1
    assert entry["next_segments"][0]["is_sure"] is True
    assert payload["rules"]["left_boundary_policy"] == "pending_only_frozen_frontier_head"


@pytest.mark.parametrize("endpoint_policy,fixed", [("legacy_compatible", False), ("strict", True)])
def test_historical_and_strict_heads_keep_directional_start_gate(monkeypatch, endpoint_policy, fixed):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", endpoint_policy)
    source = _rows([4300.44, 4354.94, 4261.06, 4399.20, 4273.95, 4315.53, 4139.01], level="L2")
    entry = recursive._classify_recursive_level(
        source, symbol="XAUUSD", level_name="L2", fixed_classification_head=fixed,
    )
    assert entry["payload"]["rules"]["left_boundary_policy"] == LEFT_BOUNDARY_POLICY
    assert not any(u["unit_type"] == "walk" and u["start_seg_idx"] == 1
                   for u in entry["payload"]["final_units"])


def test_real_nzd_frozen_tail_runs_completion_solver_after_shape_solver_fails(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    # Actual Nov 6 NZDUSD root tail 5665-5672. The first three atoms have a
    # legal shape but no completion proof; the complete physical tail can
    # legally remain forming under the existing terminal gates.
    source = _rows(
        [0.56566, 0.56014, 0.56130, 0.55881, 0.55977,
         0.55906, 0.55966, 0.55557, 0.55590], level="L0",
    )
    for position, row in enumerate(source, start=1):
        row["source_root_l0_segment_indices"] = [5664 + position]
        row["is_sure"] = position <= 6
    original = deepcopy(source)
    entry = recursive._classify_recursive_level(
        source, symbol="NZDUSD", level_name="L0", fixed_classification_head=True,
    )
    payload = entry["payload"]
    assert payload["whole_priority_diagnostics"]["tail_window_optimization"][
        "baseline_solution_found"
    ] is False
    assert [(unit["unit_type"], unit["segment_indices"])
            for unit in payload["final_units"]] == [
        ("boundary_pending", list(range(1, 9))),
    ]
    pending = payload["final_units"][0]
    assert pending["completion_state"] == "forming"
    assert pending["is_sure"] is False
    assert pending["start_price"] == 0.56566
    assert pending["end_price"] == 0.55590
    assert payload["fallback_repair"]["after_audit"]["fail_count"] == 0
    assert entry["validation"]["no_internal_residual"] is True
    assert entry["validation"]["confirmed_plus_pending_exactly_covers_input"] is True
    assert entry["next_segments"] == []
    assert source == original


def test_legal_reverse_origin_break_confirms_a_without_promoting_b_to_strict_root(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    # Actual USDJPY L2 tail 107-114: reverse three has a nonextreme terminal;
    # its following up structure has only two atoms and cannot be a strict root.
    source = _rows([158.346, 159.387, 158.871, 160.385, 152.88, 159.027, 156.499, 158.442, 156.936], level="L2")
    entry = recursive._classify_recursive_level(
        source, symbol="USDJPY", level_name="L2", fixed_classification_head=True,
    )
    payload = entry["payload"]
    assert entry["validation"]["no_internal_residual"]
    assert entry["validation"]["confirmed_plus_pending_exactly_covers_input"]
    assert [
        (unit["unit_type"], unit["start_seg_idx"], unit["end_seg_idx"])
        for unit in payload["final_units"]
    ] == [("walk", 1, 3), ("boundary_pending", 4, 8)]

    completed, forming = payload["final_units"]
    witness = completed["completion_confirmation_witness"]
    assert completed["completion_state"] == "complete"
    assert completed["completion_evidence"] == "confirmed_legal_reverse_origin_break"
    assert completed["qualified_by_strict_successor"] is False
    assert witness["confirmation_channel"] == "confirmed_legal_reverse_origin_break"
    assert witness["completed_candidate_range"] == [1, 3]
    assert witness["reverse_structure_range"] == [4, 8]
    assert witness["confirmation_effective_seg_idx"] == 8
    assert witness["reverse_structure_terminal_is_directional_extreme"] is False
    assert witness["reverse_structure_endpoint_exception"]["passed"] is True
    assert witness["origin_break_evidence"] == {
        "comparison": "strict",
        "completed_direction": "up",
        "completed_origin_seg_idx": 1,
        "completed_origin_price": 158.346,
        "reverse_terminal_seg_idx": 8,
        "reverse_terminal_price": 156.936,
        "origin_strictly_broken": True,
    }
    assert not any(key.startswith("confirmation_root") for key in witness)
    assert "completion_chain_steps" not in witness

    assert forming["completion_state"] == "forming"
    assert forming["forming_kind"] == "formed_live"
    assert forming["direction"] == "down"
    assert forming["recursive_projection_blocked"] is True
    assert forming["is_sure"] is False
    assert len(entry["next_segments"]) == 1
    assert entry["next_segments"][0]["source_level_local_indices"] == [1, 2, 3]


@pytest.mark.parametrize("blocked_case", ["equal_origin", "unconfirmed_source"])
def test_reverse_origin_completion_requires_strict_break_and_confirmed_b(
    monkeypatch, blocked_case,
):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    prices = [158.346, 159.387, 158.871, 160.385, 152.88, 159.027, 156.499, 158.442, 156.936]
    if blocked_case == "equal_origin":
        prices[-1] = prices[0]
    source = _rows(prices, level="L2")
    if blocked_case == "unconfirmed_source":
        source[4]["is_sure"] = False
    entry = recursive._classify_recursive_level(
        source, symbol="USDJPY", level_name="L2", fixed_classification_head=True,
    )
    assert not any(
        (unit.get("completion_confirmation_witness") or {}).get(
            "confirmation_channel"
        ) == "confirmed_legal_reverse_origin_break"
        for unit in entry["payload"]["final_units"]
    )


@pytest.mark.parametrize(
    "ruleset,endpoint_policy",
    [("ver9", "strict"), ("ver8", "legacy_compatible")],
)
def test_reverse_origin_completion_channel_isolated_from_strict_and_ver8(
    monkeypatch, ruleset, endpoint_policy,
):
    monkeypatch.setenv("CHAN_L0_RULESET", ruleset)
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", endpoint_policy)
    source = _rows([158.346, 159.387, 158.871, 160.385, 152.88, 159.027, 156.499, 158.442, 156.936], level="L2")
    entry = recursive._classify_recursive_level(
        source, symbol="USDJPY", level_name="L2", fixed_classification_head=True,
    )
    assert not any(
        (unit.get("completion_confirmation_witness") or {}).get(
            "confirmation_channel"
        ) == "confirmed_legal_reverse_origin_break"
        for unit in entry["payload"]["final_units"]
    )


def test_reverse_origin_completion_coordinates_shift_for_stitch_projection_and_audit(
    monkeypatch,
):
    from chan_recursive_engine.pipeline import frozen_pending_incremental as frozen
    from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks

    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    # Saved USDJPY L2 tail 107-114 rebased to the pending-only local 1-8 domain.
    local_source = _rows(
        [
            158.346, 159.387, 158.871, 160.385, 152.88,
            159.027, 156.369, 158.501, 157.506,
        ],
        level="L2",
    )
    for position, row in enumerate(local_source, start=1):
        row["source_root_l0_segment_indices"] = [5000 + position]
    entry = recursive._classify_recursive_level(
        local_source,
        symbol="USDJPY",
        level_name="L2",
        fixed_classification_head=True,
    )
    local_payload = entry["payload"]
    local_witness = local_payload["final_units"][0][
        "completion_confirmation_witness"
    ]
    assert local_witness["confirmation_channel"] == (
        "confirmed_legal_reverse_origin_break"
    )

    # The live USDJPY witness currently has no serialized center members. Seed
    # its verified B-center member coordinates only to cover the explicit key.
    mapping_fixture = deepcopy(local_payload)
    mapping_fixture["final_units"][0]["completion_confirmation_witness"][
        "reverse_structure_endpoint_exception"
    ]["selected_center_member_indices"] = [5, 6, 7]
    shifted_mapping_fixture = frozen._shift_local_coordinates(
        mapping_fixture, 106,
    )
    mapped_exception = shifted_mapping_fixture["final_units"][0][
        "completion_confirmation_witness"
    ]["reverse_structure_endpoint_exception"]
    assert mapped_exception["selected_center_member_indices"] == [111, 112, 113]

    shifted_payload = frozen._shift_local_coordinates(local_payload, 106)
    absolute_source = deepcopy(local_source)
    for absolute_idx, row in enumerate(absolute_source, start=107):
        row["idx"] = absolute_idx
        row["name"] = f"L2.{absolute_idx - 1}"
    shifted_payload["segments"] = deepcopy(absolute_source)
    shifted_witness = shifted_payload["final_units"][0][
        "completion_confirmation_witness"
    ]
    shifted_exception = shifted_witness[
        "reverse_structure_endpoint_exception"
    ]
    assert shifted_witness["completed_candidate_range"] == [107, 109]
    assert shifted_witness["reverse_structure_range"] == [110, 114]
    assert shifted_witness["origin_break_evidence"][
        "completed_origin_seg_idx"
    ] == 107
    assert shifted_witness["origin_break_evidence"][
        "reverse_terminal_seg_idx"
    ] == 114
    assert shifted_exception["excluded_prefix_seg_indices"] == [110, 111, 112]
    assert shifted_exception["comparison_seg_indices"] == [114]
    assert shifted_exception["extreme_seg_indices"] == [114]
    assert shifted_witness["origin_break_evidence"][
        "completed_origin_price"
    ] == 158.346
    assert shifted_witness["origin_break_evidence"][
        "reverse_terminal_price"
    ] == 157.506
    assert [row["p1"] for row in shifted_payload["segments"]] == [
        row["p1"] for row in absolute_source
    ]
    assert [row["p2"] for row in shifted_payload["segments"]] == [
        row["p2"] for row in absolute_source
    ]
    assert [row["source_root_l0_segment_indices"] for row in shifted_payload["segments"]] == [
        row["source_root_l0_segment_indices"] for row in local_source
    ]

    projection = recursive.project_confirmed_walks_to_next_level(
        level_payload=shifted_payload,
        input_segments=absolute_source,
        input_level="L2",
        output_level="L3",
    )
    assert len(projection) == 1
    assert projection[0]["source_level_local_indices"] == [107, 108, 109]
    assert projection[0]["source_root_l0_segment_indices"] == [5001, 5002, 5003]
    independent_audit = audit_final_same_level_walks(shifted_payload)
    assert independent_audit["fail_count"] == 0


@pytest.mark.parametrize("historical_prefix_only", [False, True])
def test_pending_dispatch_without_completed_prefix_keeps_historical_head(monkeypatch, historical_prefix_only):
    from chan_recursive_engine.pipeline import frozen_pending_incremental as frozen
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    prices = [10, 15, 8 if historical_prefix_only else 12, 18, 14, 17, 11]
    source = _rows(prices, level="L0")
    if historical_prefix_only:
        source[0]["is_sure"] = False
    initial = recursive.classify_same_level_authoritative(
        source[:3], symbol="frontier", base_level="1M", algorithm_revision="frontier-test",
    )
    # Prepare a synthetic first pending baseline with no frozen walks.
    state = initial["next_state"]
    if historical_prefix_only:
        from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
        frozen._attach_migration_audit_coverage(
            state, {entry["level"]: audit_final_same_level_walks(entry["payload"])["unit_audits"]
                    for entry in initial["report"]["levels"]},
            revision_fn=recursive._revision,
        )
    state["processing_policy"] = frozen.PENDING_ONLY_POLICY
    state["revision"] = recursive._revision({
        k: v for k, v in state.items()
        if k != "revision" and k not in recursive._STATE_EPHEMERAL_BINDING_KEYS
    })
    initial_units = initial["report"]["levels"][0]["payload"]["final_units"]
    assert not any(unit["unit_type"] == "walk" for unit in initial_units)
    if historical_prefix_only:
        assert any(unit["unit_type"] == "historical_prefix_residual" for unit in initial_units)

    class CapturedHead(Exception):
        pass

    def capture_head(rows, *, symbol, level_name, fixed_classification_head):
        assert level_name == "L0"
        assert fixed_classification_head is False
        raise CapturedHead

    monkeypatch.setattr(recursive, "_classify_recursive_level", capture_head)
    with pytest.raises(CapturedHead):
        frozen.classify_frozen_pending_only(
            source, previous_state=initial["next_state"], symbol="frontier",
            base_level="1M", algorithm_revision="frontier-test", common_window_start=None,
        )


def test_new_materialized_level_keeps_historical_head(monkeypatch):
    from chan_recursive_engine.pipeline import frozen_pending_incremental as frozen
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    source = _rows([10, 15, 12, 18, 14, 17, 11], level="L0")
    initial = recursive.classify_same_level_authoritative(
        source[:3], symbol="new-level", base_level="1M", algorithm_revision="frontier-test",
    )
    # Prepare a synthetic first pending baseline with no frozen walks.
    state = initial["next_state"]
    state["processing_policy"] = frozen.PENDING_ONLY_POLICY
    state["revision"] = recursive._revision({
        k: v for k, v in state.items()
        if k != "revision" and k not in recursive._STATE_EPHEMERAL_BINDING_KEYS
    })
    assert "L1" not in initial["next_state"]["levels"]
    original = recursive._classify_recursive_level
    calls = []

    def capture_head(rows, *, symbol, level_name, fixed_classification_head):
        calls.append((level_name, fixed_classification_head))
        return original(rows, symbol=symbol, level_name=level_name,
                        fixed_classification_head=fixed_classification_head)

    monkeypatch.setattr(recursive, "_classify_recursive_level", capture_head)
    result = frozen.classify_frozen_pending_only(
        source, previous_state=initial["next_state"], symbol="new-level",
        base_level="1M", algorithm_revision="frontier-test", common_window_start=None,
    )
    assert calls == [("L0", False), ("L1", False)]
    assert result["report"]["levels"][1]["payload"]["rules"]["left_boundary_policy"] == LEFT_BOUNDARY_POLICY
