"""Inherited completion/source guards under V63 whole-pending continuation.

The EUR fixture contains saved, already-confirmed source segments. Prefix tests
are source-list replays, not original OHLC/first-knowable-time simulations.
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest


os.environ.update(
    CHAN_L0_RULESET="ver9",
    CHAN_L0_ENDPOINT_POLICY="legacy_compatible",
    CHAN_INCREMENTAL_SCOPE="off",
)

from chan_recursive_engine import production_api
from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline import internal_rebound_boundary
from chan_recursive_engine.pipeline import successor_completion
from chan_recursive_engine.pipeline.same_level_recursive import (
    _STATE_EPHEMERAL_BINDING_KEYS,
    _classify_recursive_level,
    _revision,
    classify_same_level_recursive,
)
from chan_recursive_engine.pipeline.frozen_pending_incremental import (
    PENDING_ONLY_POLICY,
    _revalidate_frozen_dependencies,
)


FORMAL_RULE = "ver9_legal_whole_priority_v70_earlier_extreme_boundary"
EUR_PRICES = [
    1.03237, 1.03042, 1.03208, 1.03050, 1.03122, 1.02964,
    1.03077, 1.02829, 1.03168, 1.02961, 1.03037, 1.02955,
    1.03046, 1.02903, 1.03019, 1.02972, 1.03032, 1.02968,
    1.03008, 1.02917, 1.03029, 1.02930, 1.02970, 1.02805,
    1.03113, 1.02984, 1.03089,
]
EUR_TIMES = [
    "2025-01-08 21:29:00", "2025-01-09 02:34:00",
    "2025-01-09 05:11:00", "2025-01-09 06:12:00",
    "2025-01-09 07:18:00", "2025-01-09 08:14:00",
    "2025-01-09 08:50:00", "2025-01-09 10:04:00",
    "2025-01-09 11:18:00", "2025-01-09 13:20:00",
    "2025-01-09 13:52:00", "2025-01-09 14:41:00",
    "2025-01-09 17:29:00", "2025-01-09 18:35:00",
    "2025-01-09 20:47:00", "2025-01-09 21:59:00",
    "2025-01-09 22:44:00", "2025-01-10 00:00:00",
    "2025-01-10 01:02:00", "2025-01-10 02:32:00",
    "2025-01-10 05:14:00", "2025-01-10 06:42:00",
    "2025-01-10 07:23:00", "2025-01-10 09:00:00",
    "2025-01-10 10:41:00", "2025-01-10 11:03:00",
    "2025-01-10 14:32:00",
]


def _rows(prices: list[float], *, start: int = 1) -> list[dict]:
    origin = datetime(2025, 1, 1)
    rows: list[dict] = []
    for offset, (p1, p2) in enumerate(zip(prices, prices[1:])):
        t1 = origin + timedelta(minutes=offset)
        t2 = origin + timedelta(minutes=offset + 1)
        rows.append(
            {
                "idx": start + offset,
                "t1": t1.isoformat(sep=" "),
                "t2": t2.isoformat(sep=" "),
                "p1": p1,
                "p2": p2,
                "low": min(p1, p2),
                "high": max(p1, p2),
                "direction": "up" if p2 > p1 else "down",
                "is_sure": True,
            }
        )
    return rows


def _eur_rows() -> list[dict]:
    rows: list[dict] = []
    for offset, (p1, p2) in enumerate(zip(EUR_PRICES, EUR_PRICES[1:])):
        rows.append(
            {
                "idx": 70 + offset,
                "t1": EUR_TIMES[offset],
                "t2": EUR_TIMES[offset + 1],
                "p1": p1,
                "p2": p2,
                "low": min(p1, p2),
                "high": max(p1, p2),
                "direction": "up" if p2 > p1 else "down",
                "is_sure": True,
            }
        )
    return rows


def _physical_eur_rows() -> list[dict]:
    rows = _eur_rows()
    for physical_idx, row in enumerate(rows, start=1):
        row["idx"] = physical_idx
    return rows


def _pending_only_state(outcome: dict) -> dict:
    state = deepcopy(outcome["next_state"])
    report_by_level = {
        str(entry["level"]): entry
        for entry in outcome["report"]["levels"]
    }
    for level_name, level_state in state["levels"].items():
        report_entry = report_by_level[level_name]
        fallback = deepcopy(report_entry["payload"]["fallback_repair"])
        for audit_row in fallback["after_audit"].get("unit_audits", []):
            if (
                not audit_row.get("segment_indices")
                and audit_row.get("start_seg_idx") is not None
                and audit_row.get("end_seg_idx") is not None
            ):
                audit_row["segment_indices"] = list(
                    range(
                        int(audit_row["start_seg_idx"]),
                        int(audit_row["end_seg_idx"]) + 1,
                    )
                )
        level_state["fallback_repair"] = fallback
        level_state["audit"] = deepcopy(fallback["after_audit"])
    state["processing_policy"] = PENDING_ONLY_POLICY
    core = {
        key: value
        for key, value in state.items()
        if key != "revision" and key not in _STATE_EPHEMERAL_BINDING_KEYS
    }
    state["revision"] = _revision(core)
    return state


def _unit_summary(entry: dict) -> list[dict]:
    return [
        {
            "range": [unit["start_seg_idx"], unit["end_seg_idx"]],
            "type": unit["unit_type"],
            "state": unit["completion_state"],
            "confirmation": unit.get("completion_confirming_seg_idx"),
            "channel": (unit.get("completion_confirmation_witness") or {}).get(
                "confirmation_channel"
            ),
        }
        for unit in entry["payload"]["final_units"]
    ]


def test_v60_successor_chain_is_qualification_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    qualification_witness_count = 0
    successor_completion_call_count = 0
    original_v30 = whole._v30_three_seg_strict_successor_qualified_graph
    original_successor = successor_completion.build_successor_completion

    def capture_v30(*args, **kwargs):
        nonlocal qualification_witness_count
        result = original_v30(*args, **kwargs)
        qualification_witness_count += len(result[2])
        return result

    def capture_successor(*args, **kwargs):
        nonlocal successor_completion_call_count
        successor_completion_call_count += 1
        return original_successor(*args, **kwargs)

    monkeypatch.setattr(
        whole, "_v30_three_seg_strict_successor_qualified_graph", capture_v30
    )
    monkeypatch.setattr(
        successor_completion, "build_successor_completion", capture_successor
    )
    entry = _classify_recursive_level(
        _rows([10, 18, 14, 20, 10, 18, 15, 19, 16, 18, 12, 17, 11]),
        symbol="SYNTHETIC",
        level_name="L0",
    )
    channels = {
        (unit.get("completion_confirmation_witness") or {}).get(
            "confirmation_channel"
        )
        for unit in entry["payload"]["final_units"]
    }
    assert qualification_witness_count > 0
    assert successor_completion_call_count == 0
    assert "completed_successor_chain" not in channels
    assert "delayed_strict_successor_confirmation" not in channels


def test_v60_completion_channels_survive_whole_pending_continuation() -> None:
    entry = _classify_recursive_level(
        _eur_rows(),
        symbol="EURUSD",
        level_name="L0",
    )
    assert _unit_summary(entry) == [
        {"range": [70, 74], "type": "walk", "state": "complete", "confirmation": 77, "channel": "immediate_strict_reverse"},
        {"range": [75, 77], "type": "walk", "state": "complete", "confirmation": 80, "channel": "immediate_strict_reverse"},
        {"range": [78, 82], "type": "walk", "state": "complete", "confirmation": 85, "channel": "immediate_strict_reverse"},
        {"range": [83, 85], "type": "walk", "state": "complete", "confirmation": 91, "channel": "reverse_third_bsp_completion"},
        {"range": [86, 92], "type": "walk", "state": "complete", "confirmation": 93, "channel": "confirmed_reverse_atom_origin_break"},
        {"range": [93, 95], "type": "boundary_pending", "state": "forming", "confirmation": None, "channel": None},
    ]
    completed = [
        unit
        for unit in entry["payload"]["final_units"]
        if unit["unit_type"] == "walk"
    ]
    for unit in completed:
        witness = unit["completion_confirmation_witness"]
        assert witness["confirmation_effective_seg_idx"] == unit["completion_confirming_seg_idx"]
        assert witness["evidence_confirmation_asof_seg_idx"] >= witness["confirmation_effective_seg_idx"]
        if "boundary_decision_asof_seg_idx" in witness:
            assert witness["boundary_decision_asof_seg_idx"] >= witness["confirmation_effective_seg_idx"]

    payload = entry["payload"]
    assert not payload.get("formal_extreme_pending")
    assert not payload.get("final_unresolved_prefix_units")
    pending = payload["final_units"][-1]
    assert pending["segment_indices"] == [93, 94, 95]
    assert pending["direction"] == "up"
    assert pending["start_price"] == 1.02805
    assert pending["end_price"] == 1.03089
    assert pending.get("completion_effective_seg_idx") is None
    assert pending.get("completion_confirming_seg_idx") is None
    assert pending.get("completion_confirmation_witness") is None
    assert pending["recursive_projection_blocked"] is True
    assert pending["is_sure"] is False
    assert pending["frozen"] is False
    observation = payload["provisional_extreme_observation"]
    assert observation["status"] == "active"
    assert observation["formal_partition_unchanged"] is True
    assert observation["trigger_seg_idx"] == 94
    assert observation["coordinate_lane"] == "watch"
    assert observation["formal_completion"] is False
    assert observation["formal_projection"] is False
    assert observation["frozen"] is False
    assert observation["freeze_eligible"] is False
    assert entry["payload"]["provisional_extreme_observation_audit"]["fail_count"] == 0
    assert len(entry["formal_next_segments"]) == 5
    unresolved_sources = {93, 94, 95}
    assert all(
        not unresolved_sources.intersection(
            row.get("source_level_local_indices", [])
        )
        for row in entry["formal_next_segments"]
    )

    core = _classify_recursive_level(
        _eur_rows()[12:],
        symbol="EURUSD",
        level_name="L0",
    )
    first = core["payload"]["final_units"][0]
    assert [first["start_seg_idx"], first["end_seg_idx"]] == [82, 92]
    assert first["completion_confirmation_witness"]["confirmation_channel"] == (
        "same_direction_third_bsp_return_completion"
    )


def test_v63_production_api_source_contract_guards_and_evidence() -> None:
    rows = _eur_rows()
    outcome = production_api.build_authoritative_sidepath_outcome(
        rows,
        symbol="EURUSD",
        base_level="1M",
        force_full=True,
    )
    report = outcome["report"]
    l0_entry = report["levels"][0]
    assert not l0_entry["payload"].get("formal_extreme_pending")
    pending = l0_entry["payload"]["final_units"][-1]
    assert pending["unit_type"] == "boundary_pending"
    assert pending["segment_indices"] == [24, 25, 26]
    assert pending["direction"] == "up"
    assert pending["completion_state"] == "forming"
    observation = l0_entry["payload"]["provisional_extreme_observation"]
    assert observation["status"] == "active"
    assert observation["formal_partition_unchanged"] is True
    assert observation["trigger_seg_idx"] == 25
    assert outcome["bundle"]["analysis_report"]["levels"][0]["payload"][
        "final_units"
    ] == l0_entry["payload"]["final_units"]

    missing_time = [
        {key: value for key, value in row.items() if key not in {"t1", "t2"}}
        for row in rows
    ]
    rejected = production_api.build_authoritative_sidepath_outcome(
        missing_time,
        symbol="EURUSD_MISSING_TIME",
        base_level="1M",
        force_full=True,
    )
    rejected_observation = rejected["report"]["levels"][0]["payload"][
        "provisional_extreme_observation"
    ]
    assert rejected_observation["status"] == "rejected_source_contract"
    assert rejected_observation["reason"] == "observation_source_missing_explicit_field"
    assert rejected_observation["formal_completion"] is False
    assert rejected_observation["freeze_eligible"] is False
    assert not rejected["report"]["levels"][0]["payload"].get(
        "formal_extreme_pending"
    )

    # Canonicalization fills legacy envelopes; that cannot manufacture the
    # original explicit-source contract required by the observation layer.
    missing_low = [{key: value for key, value in row.items() if key != "low"} for row in rows]
    rejected_low = production_api.build_authoritative_sidepath_outcome(
        missing_low, symbol="EURUSD_MISSING_LOW", base_level="1M", force_full=True,
    )
    rejected_low_observation = rejected_low["report"]["levels"][0]["payload"][
        "provisional_extreme_observation"
    ]
    assert rejected_low_observation["status"] == "rejected_source_contract"
    assert rejected_low_observation["reason"] == "observation_source_missing_explicit_field"
    assert rejected_low_observation["formal_completion"] is False
    assert rejected_low_observation["freeze_eligible"] is False
    assert not rejected_low["report"]["levels"][0]["payload"].get(
        "formal_extreme_pending"
    )

    repo = Path(__file__).resolve().parents[2]
    guards = [
        repo / "rust_core" / "scripts" / "verify_mt5_runtime.py",
        repo / "rust_core" / "src" / "a_share_scanner" / "run_revision.py",
        repo / "rust_core" / "src" / "a_share_scanner" / "internal_trend_proof.py",
    ]
    assert whole.RULE_VERSION == FORMAL_RULE
    assert whole.PREVIOUS_RULE_VERSION.endswith(
        "v69_single_center_directional_endpoint"
    )
    assert all(FORMAL_RULE in path.read_text(encoding="utf-8") for path in guards)
    assert outcome["algorithm_revision"].startswith("sha256:")

    acceptance = os.environ.get("CODEX_ACCEPTANCE_DIR")
    if acceptance:
        target_root = Path(acceptance)
        artifacts = target_root if target_root.name == "artifacts" else target_root / "artifacts"
        artifacts.mkdir(parents=True, exist_ok=True)
        evidence = {
            "formal_module": str(Path(whole.__file__).resolve()),
            "rule_version": whole.RULE_VERSION,
            "previous_rule_version": whole.PREVIOUS_RULE_VERSION,
            "algorithm_revision": outcome["algorithm_revision"],
            "production_status": outcome["bundle"]["manifest"]["status"],
            "formal_summary": _unit_summary(l0_entry),
            "whole_pending_range": [pending["start_seg_idx"], pending["end_seg_idx"]],
            "whole_pending_direction": pending["direction"],
            "observation_status": observation["status"],
            "observation_formal_partition_unchanged": observation[
                "formal_partition_unchanged"
            ],
            "observation_authority": {
                key: observation[key]
                for key in ("formal_completion", "formal_projection", "frozen", "freeze_eligible")
            },
            "missing_time_observation_status": rejected_observation["status"],
            "missing_time_rejection": rejected_observation["reason"],
            "missing_low_observation_status": rejected_low_observation["status"],
            "missing_low_rejection": rejected_low_observation["reason"],
            "formal_l1_projection_count": len(l0_entry["formal_next_segments"]),
        }
        (artifacts / "formal_entry_evidence.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def test_v61_pending_only_revalidates_frozen_completion_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    rows = _physical_eur_rows()
    # This inherited guard test uses its explicitly constructed in-memory
    # baseline. The V63 test module separately exercises the real unpublished
    # baseline proof/migration path and JSON state round-trips.
    baseline_rows = deepcopy(rows[:24])
    baseline = production_api.build_authoritative_sidepath_outcome(
        baseline_rows, symbol="EURUSD", base_level="1M", force_full=True,
    )
    assert all(
        all(
            unit.get("unit_type") != "unresolved_prefix"
            for unit in entry["payload"]["final_units"]
        )
        for entry in baseline["report"]["levels"]
    )
    previous_state = _pending_only_state(baseline)
    original_state = deepcopy(previous_state)

    same_input = production_api.build_authoritative_sidepath_outcome(
        baseline_rows, symbol="EURUSD", base_level="1M",
        previous_state=previous_state,
    )
    appended = production_api.build_authoritative_sidepath_outcome(
        rows[:25], symbol="EURUSD", base_level="1M",
        previous_state=previous_state,
        builder=production_api.build_official_sidepath_snapshot,
    )
    assert previous_state == original_state

    changed = deepcopy(baseline_rows)
    changed[10]["p2"] = 1.02980
    changed[10]["low"] = min(changed[10]["p1"], changed[10]["p2"])
    changed[10]["high"] = max(changed[10]["p1"], changed[10]["p2"])
    changed[11]["p1"] = 1.02980
    changed[11]["low"] = min(changed[11]["p1"], changed[11]["p2"])
    changed[11]["high"] = max(changed[11]["p1"], changed[11]["p2"])
    with pytest.raises(RuntimeError, match="pending_only_frozen_input_changed"):
        production_api.build_authoritative_sidepath_outcome(
            changed, symbol="EURUSD", base_level="1M",
            previous_state=previous_state,
        )
    assert previous_state == original_state

    # Source 93 is outside the completed geometry but inside its confirmation
    # and independence-read dependency.  It must be protected separately from
    # the already frozen market atoms above.
    dependency_changed = deepcopy(baseline_rows)
    dependency_changed[-1]["p2"] = 1.03120
    dependency_changed[-1]["low"] = min(
        dependency_changed[-1]["p1"], dependency_changed[-1]["p2"]
    )
    dependency_changed[-1]["high"] = max(
        dependency_changed[-1]["p1"], dependency_changed[-1]["p2"]
    )
    with pytest.raises(RuntimeError, match="pending_only_frozen_dependency_changed"):
        production_api.build_authoritative_sidepath_outcome(
            dependency_changed, symbol="EURUSD", base_level="1M",
            previous_state=previous_state,
        )
    assert previous_state == original_state

    # A confirmed pullback no longer creates V62's compound tail, so the
    # resulting native pending remains usable on the next same-rule tick.
    repeated = production_api.build_authoritative_sidepath_outcome(
        rows[:25], symbol="EURUSD", base_level="1M",
        previous_state=appended["next_state"],
    )
    assert repeated["report"]["levels"][0]["payload"]["final_units"][-1][
        "segment_indices"
    ] == [24, 25]
    assert all(
        unit.get("unit_type") != "unresolved_prefix"
        for entry in repeated["report"]["levels"]
        for unit in entry["payload"]["final_units"]
    )

    for outcome, expected_market_frontier in ((same_input, 93), (appended, 94)):
        l0 = outcome["report"]["levels"][0]
        complete = l0["payload"]["final_units"][:2]
        assert [unit["completion_confirming_seg_idx"] + 69 for unit in complete] == [77, 80]
        audit_rows = {
            int(row["final_unit_id"]): row
            for row in l0["payload"]["fallback_repair"]["after_audit"]["unit_audits"]
        }
        for unit in complete:
            revalidation = audit_rows[int(unit["final_unit_id"])][
                "frozen_dependency_revalidation"
            ]
            assert revalidation["status"] == "pass"
            assert "dependency_segment_indices" not in revalidation
            assert revalidation["dependency_ranges"]
            assert revalidation["dependency_ranges"][-1][1] + 69 == (
                expected_market_frontier
            )
            assert revalidation["boundary_decision_asof_seg_idx"] + 69 == (
                expected_market_frontier
            )

    old_unconfirmed = deepcopy(rows[:25])
    old_unconfirmed[24]["is_sure"] = False
    old_unconfirmed[24]["p2"] = 1.02920
    old_unconfirmed[24]["low"] = min(
        old_unconfirmed[24]["p1"], old_unconfirmed[24]["p2"]
    )
    old_unconfirmed[24]["high"] = max(
        old_unconfirmed[24]["p1"], old_unconfirmed[24]["p2"]
    )
    unconfirmed_baseline = production_api.build_authoritative_sidepath_outcome(
        old_unconfirmed, symbol="EURUSD_CONFIRMING_94", base_level="1M",
        force_full=True,
    )
    assert all(
        all(
            unit.get("unit_type") != "unresolved_prefix"
            for unit in entry["payload"]["final_units"]
        )
        for entry in unconfirmed_baseline["report"]["levels"]
    )
    unconfirmed_state = _pending_only_state(unconfirmed_baseline)
    confirmed_94 = production_api.build_authoritative_sidepath_outcome(
        rows[:25], symbol="EURUSD_CONFIRMING_94", base_level="1M",
        previous_state=unconfirmed_state,
    )
    confirmed_l0 = confirmed_94["report"]["levels"][0]
    assert [
        unit["completion_confirming_seg_idx"] + 69
        for unit in confirmed_l0["payload"]["final_units"][:2]
    ] == [77, 80]
    confirmed_repeat = production_api.build_authoritative_sidepath_outcome(
        rows[:25],
        symbol="EURUSD_CONFIRMING_94",
        base_level="1M",
        previous_state=confirmed_94["next_state"],
    )
    assert confirmed_repeat["report"]["levels"][0]["payload"]["final_units"][-1][
        "segment_indices"
    ] == [24, 25]

    # Constructed control path only: prove that an absorption result blocks
    # reuse; this is not asserted to be a real EUR market counterexample.
    monkeypatch.setattr(
        internal_rebound_boundary.InternalReboundBoundaryGuard,
        "observation",
        lambda self, candidate, witness: {
            "policy": internal_rebound_boundary.POLICY,
            "boundary_decision_asof_seg_idx": 24,
        },
    )
    with pytest.raises(
        RuntimeError, match="pending_only_frozen_dependency_boundary_absorbed"
    ):
        production_api.build_authoritative_sidepath_outcome(
            baseline_rows, symbol="EURUSD", base_level="1M",
            previous_state=previous_state,
        )


@pytest.mark.parametrize(
    ("retrace_low", "decision_frontier", "keep_cut"),
    [(0.54418, 15, True), (0.54393, 15, False), (0.54418, 14, False)],
    ids=["strict_third_buy", "touches_center", "not_known_at_old_decision"],
)
def test_frozen_cut_checks_independent_cross_boundary_third_buy(
    retrace_low: float, decision_frontier: int, keep_cut: bool,
) -> None:
    prices = [
        0.55090, 0.54909, 0.55047, 0.54620, 0.54815, 0.54636,
        0.54753, 0.54646, 0.54793, 0.54436, 0.54602, 0.54317,
        0.54393, 0.54324, 0.54476, 0.54418, 0.54497,
    ]
    old_result = whole.classify_l0_whole_priority(_rows(prices[:-1]))
    frozen_unit = old_result["final_units"][0]
    witness = frozen_unit["completion_confirmation_witness"]
    assert (frozen_unit["start_seg_idx"], frozen_unit["end_seg_idx"]) == (1, 11)
    assert witness["confirmation_channel"] == "immediate_strict_reverse"
    assert witness["boundary_decision_asof_seg_idx"] == 15
    witness["boundary_decision_asof_seg_idx"] = decision_frontier
    witness["evidence_confirmation_asof_seg_idx"] = decision_frontier
    frozen_before = deepcopy(frozen_unit)
    rows = _rows([*prices[:15], retrace_low, prices[-1]])

    if not keep_cut:
        with pytest.raises(RuntimeError, match="pending_only_frozen_dependency_boundary_absorbed"):
            _revalidate_frozen_dependencies({}, [frozen_unit], rows[:-1], rows, level_name="L0")
        return

    checks = _revalidate_frozen_dependencies({}, [frozen_unit], rows[:-1], rows, level_name="L0")
    recheck = checks[frozen_unit["final_unit_id"]]
    third_buy = recheck["cross_boundary_reference_witness"]
    assert recheck["confirmation_effective_seg_idx"] == 14
    assert recheck["boundary_decision_asof_seg_idx"] == 16
    assert recheck["dependency_ranges"] == [[1, 16]]
    assert third_buy["completed_candidate_range"] == [1, 11]
    assert third_buy["confirm_seg_idx"] == 15
    assert third_buy["strict_observed_value"] > third_buy["strict_boundary_value"]
    assert frozen_unit == frozen_before


def test_v61_external_observation_marker_cannot_forge_source_fields() -> None:
    ordinary = production_api.build_official_sidepath_snapshot(
        _physical_eur_rows(), symbol="EURUSD_ORDINARY_SOURCE", base_level="1M",
    )
    assert ordinary["manifest"]["status"] == "ok"

    forged = []
    for row in _physical_eur_rows():
        candidate = {key: value for key, value in row.items() if key != "low"}
        candidate["_v60_observation_explicit_source_fields"] = sorted(row)
        forged.append(candidate)

    with pytest.raises(ValueError, match="observation_source_private_field_forbidden"):
        production_api.build_authoritative_sidepath_outcome(
            forged, symbol="EURUSD_FORGED_SOURCE", base_level="1M", force_full=True,
        )
    with pytest.raises(ValueError, match="observation_source_private_field_forbidden"):
        production_api.build_official_sidepath_snapshot(
            forged, symbol="EURUSD_FORGED_SOURCE", base_level="1M",
        )
    with pytest.raises(ValueError, match="observation_source_private_field_forbidden"):
        classify_same_level_recursive(
            forged, symbol="EURUSD_FORGED_SOURCE", max_level=4,
        )

    def mismatched_internal_builder(
        source_rows, *, symbol, base_level, report,
    ):
        changed_source = [
            {
                key: value
                for key, value in row.items()
                if key != "_v60_observation_explicit_source_fields"
            }
            for row in source_rows
        ]
        changed_source[-1]["p2"] = 1.02900
        changed_source[-1]["low"] = min(
            changed_source[-1]["p1"], changed_source[-1]["p2"]
        )
        changed_source[-1]["high"] = max(
            changed_source[-1]["p1"], changed_source[-1]["p2"]
        )
        return production_api.build_official_sidepath_snapshot(
            changed_source, symbol=symbol, base_level=base_level, report=report,
        )

    with pytest.raises(ValueError, match="observation_internal_source_binding_mismatch"):
        production_api.build_authoritative_sidepath_outcome(
            _physical_eur_rows(),
            symbol="EURUSD_INTERNAL_SOURCE_MISMATCH",
            base_level="1M",
            force_full=True,
            builder=mismatched_internal_builder,
        )
