from __future__ import annotations

import json
import runpy
import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from a_share_scanner import l0_signals, l0_watch, workbench
from a_share_scanner import l0_event_evidence, l0_signal_state
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext


def _fixture(vertices):
    clock = datetime(2026, 9, 24, 9, 35)
    stamps = [(clock + timedelta(minutes=5 * idx)).strftime("%Y-%m-%d %H:%M:%S") for idx in range(len(vertices))]
    atoms = [{"idx": idx, "p1": left, "p2": right, "low": min(left, right), "high": max(left, right),
              "direction": "up" if right > left else "down", "t1": stamps[idx - 1], "t2": stamps[idx],
              "is_sure": True, "source_root_l0_segment_indices": [idx]}
             for idx, (left, right) in enumerate(zip(vertices, vertices[1:]), 1)]
    parent = {**atoms[0], "source_root_l0_segment_indices": list(range(1, len(atoms)))}
    bundle = {"levels": {"L0": {"segments": atoms}, "L1": {"segments": [parent]}},
              "centers_by_level": {"L0": []},
              "analysis_report": {"levels": [{"level": "L0", "payload": {"segments": atoms,
                  "final_units": [{"is_sure": True, "completion_state": "complete",
                                   "segment_indices": list(range(1, len(atoms))),
                                   "completion_confirming_seg_idx": len(atoms)}]}}]}}
    rows = [{"time": stamp, "closed_at": stamp, "open": 114, "high": 116, "low": 112,
             "close": 114, "volume": 100} for stamp in stamps]
    return bundle, rows


def _make_first_buy_unit_endpoint(bundle):
    atoms = bundle["levels"]["L0"]["segments"]
    bundle["levels"]["L1"]["segments"][0]["source_root_l0_segment_indices"] = list(range(1, 10))
    bundle["analysis_report"]["levels"][0]["payload"]["final_units"] = [
        {"final_unit_id": 0, "is_sure": True, "completion_state": "complete", "direction": "down",
         "start_seg_idx": 1, "end_seg_idx": 7, "segment_indices": list(range(1, 8)),
         "completion_confirming_seg_idx": 10},
        {"final_unit_id": 1, "is_sure": True, "completion_state": "complete", "direction": "down",
         "start_seg_idx": 8, "end_seg_idx": 9, "segment_indices": [8, 9],
         "completion_confirming_seg_idx": 10},
    ]
    assert atoms[6]["p2"] == 85


def _verified_internal_evidence(monkeypatch):
    # These tests isolate the pre-existing DD/endpoint/age/gap gates. The
    # native-source contract is exercised independently in its own module.
    monkeypatch.setattr(l0_signals.internal_divergence, "verify_terminal_internal_divergence",
                        lambda **kwargs: {"qualified": True, "rule": l0_signals.internal_divergence.RULE,
                                          "strict_internal_structure_verified": True,
                                          "strict_lower_level_trend_claimed": True, "reasons": []})
    monkeypatch.setattr(
        l0_signals.internal_divergence, "strict_internal_proof_verified",
        lambda proof: proof.get("qualified") is True,
    )


def _watch_fixture():
    bundle, rows = _fixture([120, 110, 116, 108, 112, 105, 109, 95, 101])
    atoms = bundle["levels"]["L0"]["segments"]
    bundle["analysis_report"]["levels"][0]["payload"]["final_units"] = [{
        "final_unit_id": 0,
        "unit_type": "boundary_pending",
        "completion_state": "forming",
        "direction": "down",
        "is_sure": False,
        "boundary_pending_side": "suffix",
        "forming_kind": "raw_pending",
        "unresolved_reason": "rightmost_walk_still_forming",
        "segment_indices": list(range(1, 9)),
        "start_seg_idx": 1,
        "end_seg_idx": 8,
        "forming_center_observations": [
            {"center_id": 1, "zd": 110, "zg": 116, "dd": 108, "gg": 120,
             "core_start_seg_idx": 1, "core_segment_indices": [1, 2, 3],
             "start_seg_idx": 1, "end_seg_idx": 3, "segment_indices": [1, 2, 3],
             "leave_seg_idx": 4},
            {"center_id": 2, "zd": 105, "zg": 109, "dd": 105, "gg": 112,
             "core_start_seg_idx": 4, "core_segment_indices": [4, 5, 6],
             "start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [4, 5, 6],
             "leave_seg_idx": 7},
        ],
    }]
    metrics = {
        3: {"segment_idx": 3, "segment_t1": atoms[2]["t1"], "segment_t2": atoms[2]["t2"],
            "source_root_l0_segment_indices": [3], "macd_revision": "sha256:watch-fixture",
            "negative_area": 10, "bar_count": 20},
        7: {"segment_idx": 7, "segment_t1": atoms[6]["t1"], "segment_t2": atoms[6]["t2"],
            "source_root_l0_segment_indices": [7], "macd_revision": "sha256:watch-fixture",
            "negative_area": 4, "bar_count": 20},
    }
    return bundle, rows, metrics


def _forming_authority_third_buy_fixture():
    bundle, rows = _fixture([110, 102, 108, 104, 120, 112])
    atoms = bundle["levels"]["L0"]["segments"]
    role = {
        "schema_version": "l0_complete_walk_internal_centers_v2",
        "valid": True,
        "segment_count": 5,
        "relative_offsets": [0, 1, 2, 3, 4],
        "direction": "up",
        "walk_direction": "up",
        "segment_roles": [
            {"relative_offset": 0, "role": "center_member", "center_id": 0},
            {"relative_offset": 1, "role": "center_member", "center_id": 0},
            {"relative_offset": 2, "role": "center_member", "center_id": 0},
            {"relative_offset": 3, "role": "leave", "center_id": None},
            {"relative_offset": 4, "role": "leave", "center_id": None},
        ],
        "centers": [{
            "center_id": 0,
            "core_relative_offsets": [0, 1, 2],
            "extension_relative_offsets": [],
            "member_relative_offsets": [0, 1, 2],
            "zd": 104,
            "zg": 108,
            "dd": 102,
            "gg": 110,
            "member_count": 3,
        }],
        "connector_relative_offsets": [],
        "leave_relative_offsets": [3, 4],
        "terminal_leave_relative_offsets": [3, 4],
        "protected_structure_violations": [],
    }
    bundle["analysis_report"]["levels"][0]["payload"]["final_units"] = [{
        "final_unit_id": 0,
        "unit_type": "boundary_pending",
        "completion_state": "forming",
        "forming_kind": "formed_live",
        "direction": "up",
        "is_sure": False,
        "source_atoms_all_confirmed": True,
        "segment_indices": [1, 2, 3, 4, 5],
        "start_seg_idx": 1,
        "end_seg_idx": 5,
        "hard_structure_violations": [],
        "forming_complete_role_diagnostic": role,
    }]
    bundle["levels"]["L1"]["segments"] = []
    bundle["manifest"] = {
        "algorithm_revision": "sha256:b6d50283454f4fa3ea88aec25caca6bff6c59fb1a4d95a3694d52ef7a653ea95"
    }
    assert all(row["is_sure"] is True for row in atoms)
    return bundle, rows


def _completed_owner_adjacent_return_third_buy_fixture():
    bundle, rows = _fixture([110, 102, 108, 104, 120, 112, 125])
    role = {
        "schema_version": "l0_complete_walk_internal_centers_v2",
        "valid": True,
        "segment_count": 4,
        "relative_offsets": [0, 1, 2, 3],
        "direction": "up",
        "walk_direction": "up",
        "segment_roles": [
            {"relative_offset": 0, "role": "center_member", "center_id": 0},
            {"relative_offset": 1, "role": "center_member", "center_id": 0},
            {"relative_offset": 2, "role": "center_member", "center_id": 0},
            {"relative_offset": 3, "role": "leave", "center_id": None},
        ],
        "centers": [{
            "center_id": 0,
            "core_relative_offsets": [0, 1, 2],
            "extension_relative_offsets": [],
            "member_relative_offsets": [0, 1, 2],
            "zd": 104,
            "zg": 108,
            "dd": 102,
            "gg": 110,
            "member_count": 3,
        }],
        "connector_relative_offsets": [],
        "leave_relative_offsets": [3],
        "terminal_leave_relative_offsets": [3],
        "protected_structure_violations": [],
    }
    payload = bundle["analysis_report"]["levels"][0]["payload"]
    payload["final_units"] = [
        {
            "final_unit_id": 0,
            "unit_type": "walk",
            "completion_state": "complete",
            "direction": "up",
            "is_sure": True,
            "segment_indices": [1, 2, 3, 4],
            "start_seg_idx": 1,
            "end_seg_idx": 4,
            "hard_structure_violations": [],
            "protected_structure_violations": [],
            "l0_whole_priority_role_facts": role,
        },
        {
            "final_unit_id": 1,
            "unit_type": "boundary_pending",
            "completion_state": "forming",
            "direction": "down",
            "is_sure": False,
            "boundary_pending_side": "suffix",
            "forming_kind": "raw_pending",
            "unresolved_reason": "rightmost_walk_still_forming",
            "segment_indices": [5, 6],
            "start_seg_idx": 5,
            "end_seg_idx": 6,
            "hard_structure_violations": [],
            "protected_structure_violations": [],
        },
    ]
    payload["final_units"][0]["third_bsp_events"] = [
        L0ThirdBspContext(payload["segments"]).events_for_role_payload(
            candidate_rows=payload["segments"][:4], role_payload=role,
        )[0]
    ]
    bundle["levels"]["L1"]["segments"] = []
    bundle["manifest"] = {
        "algorithm_revision": "sha256:b6d50283454f4fa3ea88aec25caca6bff6c59fb1a4d95a3694d52ef7a653ea95"
    }
    return bundle, rows


def test_v40_role_event_confirms_before_whole_movement_and_preserves_age_and_ledger():
    bundle, rows = _forming_authority_third_buy_fixture()
    first = l0_signals.build_l0_signal_bundle(
        bundle=bundle,
        klines=rows,
        symbol="sh.600000",
        base_level="5M",
        expire_minutes=1_440,
        observed_at="2026-09-24T10:00:01+08:00",
    )
    event = next(row for row in first["events"] if row["bsp_code"] == "3B")
    assert event["stock_v40_event_evidence"]["unit_complete_required"] is False
    assert event["confirmation_time"] == rows[-1]["closed_at"]
    assert event["completion_evidence_time"] is None
    assert event["freshness"]["event_age_bars"] == 0
    assert event["freshness"]["confirmation_age_trading_minutes"] == 0
    assert event["legacy_screening_status"] == "eligible"
    assert event["recommendation_status"] == "historical_only"
    assert first["recommendations"] == []
    parent_scope = event["structural_candidate"]["parent_scope"]
    assert parent_scope["binding"] == "authoritative_v40_unit_role_provenance"
    assert parent_scope["completion_state"] == "forming"
    assert parent_scope["is_sure"] is False
    assert "final_parent_provenance" not in json.dumps(event)

    next_bar = {**rows[-1], "time": "2026-09-24 10:05:00", "closed_at": "2026-09-24 10:05:00"}
    # Extend the same real detector owner by one physical segment.  The
    # center/leave/return event is unchanged, so its first qualified time must
    # survive the authority-owner fingerprint and role revision changing.
    extended_bundle = deepcopy(bundle)
    next_atom = {
        "idx": 6, "p1": 112, "p2": 125, "low": 112, "high": 125,
        "direction": "up", "t1": rows[-1]["time"], "t2": next_bar["time"],
        "is_sure": True, "source_root_l0_segment_indices": [6],
    }
    extended_bundle["levels"]["L0"]["segments"].append(next_atom)
    payload = extended_bundle["analysis_report"]["levels"][0]["payload"]
    if payload["segments"] is not extended_bundle["levels"]["L0"]["segments"]:
        payload["segments"].append(deepcopy(next_atom))
    extended_unit = payload["final_units"][0]
    extended_unit["segment_indices"] = [1, 2, 3, 4, 5, 6]
    extended_unit["end_seg_idx"] = 6
    extended_role = extended_unit["forming_complete_role_diagnostic"]
    extended_role["segment_count"] = 6
    extended_role["relative_offsets"] = list(range(6))
    extended_role["segment_roles"].append(
        {"relative_offset": 5, "role": "leave", "center_id": None}
    )
    extended_role["leave_relative_offsets"] = [3, 4, 5]
    extended_role["terminal_leave_relative_offsets"] = [3, 4, 5]
    second = l0_signals.build_l0_signal_bundle(
        bundle=extended_bundle,
        klines=[*rows, next_bar],
        symbol="sh.600000",
        base_level="5M",
        expire_minutes=1_440,
        previous_signal_state=first["signal_state_proposal"],
        observed_at="2026-09-24T10:05:01+08:00",
    )
    retained = next(row for row in second["events"] if row["bsp_code"] == "3B")
    assert retained["first_observed_at"] == "2026-09-24T10:00:01+08:00"
    assert retained["freshness"]["event_age_bars"] == 1
    assert retained["freshness"]["confirmation_age_trading_minutes"] == 5
    assert second["signal_state_proposal"]["previous_prefix_verified"] is True

    later_rows = [*rows, next_bar]
    cursor = datetime.strptime(next_bar["time"], "%Y-%m-%d %H:%M:%S")
    for offset in range(1, 49):
        stamp = (cursor + timedelta(minutes=5 * offset)).strftime("%Y-%m-%d %H:%M:%S")
        later_rows.append({**next_bar, "time": stamp, "closed_at": stamp})
    aged = l0_signals.build_l0_signal_bundle(
        bundle=extended_bundle,
        klines=later_rows,
        symbol="sh.600000",
        base_level="5M",
        expire_minutes=1_440,
        previous_signal_state=second["signal_state_proposal"],
        observed_at="2026-09-24T14:05:01+08:00",
    )
    aged_event = next(row for row in aged["events"] if row["bsp_code"] == "3B")
    assert aged_event["freshness"]["event_age_bars"] == 49
    assert aged_event["recommendation_status"] == "aged_out"
    assert aged["recommendations"] == []

    rewritten = deepcopy([*rows, next_bar])
    rewritten[0]["close"] = float(rewritten[0]["close"]) + 0.01
    rebuilt = l0_signals.build_l0_signal_bundle(
        bundle=extended_bundle,
        klines=rewritten,
        symbol="sh.600000",
        base_level="5M",
        expire_minutes=1_440,
        previous_signal_state=second["signal_state_proposal"],
        observed_at="2026-09-24T10:06:01+08:00",
    )
    rebuilt_event = next(row for row in rebuilt["events"] if row["bsp_code"] == "3B")
    assert rebuilt["signal_state_proposal"]["previous_prefix_verified"] is False
    assert rebuilt_event["first_observed_at"] == "2026-09-24T10:06:01+08:00"


def test_v40_terminal_third_bsp_can_cross_completed_owner_into_pending_tail():
    bundle, rows = _forming_authority_third_buy_fixture()
    payload = bundle["analysis_report"]["levels"][0]["payload"]
    atoms = payload["segments"]
    role = payload["final_units"][0]["forming_complete_role_diagnostic"]
    role_event = L0ThirdBspContext(atoms).events_for_role_payload(
        candidate_rows=atoms, role_payload=role,
    )[0]
    payload["final_units"] = [
        {
            "final_unit_id": 0, "unit_type": "completed", "completion_state": "complete",
            "direction": "up", "is_sure": True, "segment_indices": [1, 2, 3],
            "start_seg_idx": 1, "end_seg_idx": 3, "hard_structure_violations": [],
            "completion_evidence": "terminal_reverse_third_bsp_pending",
            "completion_confirmation_witness": {
                "policy": "terminal_reverse_third_bsp_pending",
                "confirmation_channel": "terminal_reverse_third_bsp_pending",
                "reverse_physical_tail_hard_gates_passed": True,
                "source_atoms_all_confirmed": True,
                "terminal_only_non_recursive": True,
                "eligible_for_rooted_completion": False,
                "third_bsp_role_frontier_range": [1, 5],
                "same_role_witness": role,
                "third_bsp_event": role_event,
            },
        },
        {
            "final_unit_id": 1, "unit_type": "boundary_pending", "completion_state": "forming",
            "direction": "down", "is_sure": False, "segment_indices": [4, 5],
            "start_seg_idx": 4, "end_seg_idx": 5,
        },
    ]
    events = l0_event_evidence.derive_v40_stock_events(
        bundle=bundle, klines=rows, common={
            "symbol": "sh.600000", "base_level": "5M", "target_level": "L0",
            "input_snapshot_mode": "current_live_snapshot",
            "structure_manifest_revision": "sha256:fixture",
            "algorithm_revision": bundle["manifest"]["algorithm_revision"],
        },
    )
    event = next(row for row in events if row["bsp_code"] == "3B")
    evidence = event["stock_v40_event_evidence"]
    assert evidence["projection_mode"] == "terminal_reverse_third_bsp_pending"
    assert evidence["parent_scope"]["owner_source_level_local_indices"] == [1, 2, 3]
    assert 5 in evidence["event_root_l0_segment_indices"]


def test_v40_completed_owner_projects_strict_adjacent_confirmed_return_from_next_owner():
    bundle, rows = _completed_owner_adjacent_return_third_buy_fixture()
    events = l0_event_evidence.derive_v40_stock_events(
        bundle=bundle, klines=rows, common={
            "symbol": "sh.600000", "base_level": "5M", "target_level": "L0",
            "input_snapshot_mode": "current_live_snapshot",
            "structure_manifest_revision": "sha256:fixture",
            "algorithm_revision": bundle["manifest"]["algorithm_revision"],
        },
    )
    event = next(row for row in events if row["bsp_code"] == "3B")
    evidence = event["stock_v40_event_evidence"]
    assert evidence["projection_mode"] == "unit_role_facts_adjacent_confirmed_return"
    assert evidence["authority_unit_root_l0_segment_indices"] == [1, 2, 3, 4]
    assert evidence["event_root_l0_segment_indices"] == [1, 2, 3, 4, 5]
    cross_owner = evidence["cross_owner_return_proof"]
    assert cross_owner["verified"] is True
    assert cross_owner["owner_end_seg_idx"] == 4
    assert cross_owner["return_seg_idx"] == 5
    assert cross_owner["next_owner_source_level_local_indices"] == [5, 6]


def test_cross_owner_proof_is_scoped_only_to_its_exact_stored_third_event(monkeypatch):
    bundle, rows = _completed_owner_adjacent_return_third_buy_fixture()
    payload = bundle["analysis_report"]["levels"][0]["payload"]
    cross_event = deepcopy(payload["final_units"][0]["third_bsp_events"][0])
    ordinary_event = {
        **deepcopy(cross_event),
        "leave_global_idx": 3,
        "leave_candidate_relative_offset": 2,
        "confirm_global_idx": 4,
        "confirm_candidate_relative_offset": 3,
        "confirmation_outside_candidate": False,
    }
    monkeypatch.setattr(
        L0ThirdBspContext,
        "events_for_role_payload",
        lambda self, **kwargs: [deepcopy(cross_event), deepcopy(ordinary_event)],
    )
    first_scopes = []
    third_scopes = []

    def capture_first(**kwargs):
        first_scopes.append(deepcopy(kwargs["authority_unit_scope"]))
        return []

    def capture_third(**kwargs):
        third_scopes.append({
            "scope": deepcopy(kwargs["authority_unit_scope"]),
            "event": deepcopy(kwargs["authority_role_events"][0]),
        })
        return []

    monkeypatch.setattr(l0_event_evidence.first_class, "detect_first_class_events", capture_first)
    monkeypatch.setattr(l0_event_evidence.third_class, "detect_third_class_events", capture_third)
    l0_event_evidence.derive_v40_stock_events(
        bundle=bundle, klines=rows, common={
            "symbol": "sh.600000", "base_level": "5M", "target_level": "L0",
            "input_snapshot_mode": "current_live_snapshot",
            "structure_manifest_revision": "sha256:fixture",
            "algorithm_revision": bundle["manifest"]["algorithm_revision"],
        },
    )
    assert len(first_scopes) == 1
    assert "cross_owner_return_proofs" not in first_scopes[0]
    assert len(third_scopes) == 2
    cross_scope = next(row["scope"] for row in third_scopes if row["event"] == cross_event)
    ordinary_scope = next(row["scope"] for row in third_scopes if row["event"] == ordinary_event)
    assert len(cross_scope["cross_owner_return_proofs"]) == 1
    assert cross_scope["cross_owner_return_proofs"][0]["event_binding"] == cross_event
    assert "cross_owner_return_proofs" not in ordinary_scope


@pytest.mark.parametrize(
    "mutation",
    [
        "unconfirmed_return",
        "hard_blocked_next_owner",
        "missing_next_owner",
        "duplicate_next_owner",
        "duplicate_return_source",
        "missing_stored_event",
        "mismatched_stored_event",
    ],
)
def test_v40_completed_owner_rejects_unproven_cross_owner_return(mutation):
    bundle, rows = _completed_owner_adjacent_return_third_buy_fixture()
    payload = bundle["analysis_report"]["levels"][0]["payload"]
    if mutation == "unconfirmed_return":
        payload["segments"][4]["is_sure"] = False
        bundle["levels"]["L0"]["segments"][4]["is_sure"] = False
    elif mutation == "hard_blocked_next_owner":
        payload["final_units"][1]["hard_structure_violations"] = ["fixture_block"]
    elif mutation == "missing_next_owner":
        payload["final_units"] = payload["final_units"][:1]
    elif mutation == "duplicate_next_owner":
        payload["final_units"].append({
            **deepcopy(payload["final_units"][1]),
            "final_unit_id": 2,
            "segment_indices": [5],
            "end_seg_idx": 5,
        })
    else:
        if mutation == "duplicate_return_source":
            payload["segments"][4]["source_root_l0_segment_indices"] = [5, 5]
            bundle["levels"]["L0"]["segments"][4]["source_root_l0_segment_indices"] = [5, 5]
        elif mutation == "missing_stored_event":
            payload["final_units"][0]["third_bsp_events"] = []
        else:
            payload["final_units"][0]["third_bsp_events"][0]["candidate_end_global_idx"] = 5
    events = l0_event_evidence.derive_v40_stock_events(
        bundle=bundle, klines=rows, common={
            "symbol": "sh.600000", "base_level": "5M", "target_level": "L0",
            "input_snapshot_mode": "current_live_snapshot",
            "structure_manifest_revision": "sha256:fixture",
            "algorithm_revision": bundle["manifest"]["algorithm_revision"],
        },
    )
    assert not [row for row in events if row["bsp_code"] == "3B"]


def test_signal_ledger_does_not_cross_replay_into_live_observation():
    bundle, rows = _forming_authority_third_buy_fixture()
    replayed = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M",
        expire_minutes=1_440, replay=True,
        observed_at="2026-09-24T10:00:01+08:00",
    )
    replay_event = next(row for row in replayed["events"] if row["bsp_code"] == "3B")
    assert replay_event["recommendation_status"] == "replay_only"
    live = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M",
        expire_minutes=1_440, replay=False,
        previous_signal_state=replayed["signal_state_proposal"],
        observed_at="2026-09-24T10:01:01+08:00",
    )
    live_event = next(row for row in live["events"] if row["bsp_code"] == "3B")
    assert live["signal_state_proposal"]["previous_prefix_verified"] is False
    assert live_event["first_observed_at"] == "2026-09-24T10:01:01+08:00"
    assert live_event["legacy_screening_status"] == "eligible"
    assert live_event["recommendation_status"] == "historical_only"
    assert live["recommendations"] == []


def test_signal_ledger_starts_only_when_first_buy_internal_proof_passes(monkeypatch):
    _verified_internal_evidence(monkeypatch)
    bundle, rows = _fixture([118, 110, 116, 96, 102, 92, 100, 85, 90, 87, 92])
    bundle["centers_by_level"]["L0"] = [
        {"center_id": 1, "parent_direction": "down", "zd": 110, "zg": 115,
         "dd": 96, "start_seg_idx": 1, "end_seg_idx": 3,
         "core_start_seg_idx": 1, "segment_indices": [1, 2, 3], "leave_seg_idx": 4,
         "parent_level": "L1", "parent_segment_idx": 1},
        {"center_id": 2, "parent_direction": "down", "zd": 96, "zg": 100,
         "dd": 92, "start_seg_idx": 4, "end_seg_idx": 6,
         "core_start_seg_idx": 4, "segment_indices": [4, 5, 6], "leave_seg_idx": 7,
         "parent_level": "L1", "parent_segment_idx": 1},
    ]
    _make_first_buy_unit_endpoint(bundle)
    atoms = bundle["levels"]["L0"]["segments"]
    metrics = {
        idx: {"segment_idx": idx, "segment_t1": atoms[idx - 1]["t1"],
              "segment_t2": atoms[idx - 1]["t2"],
              "source_root_l0_segment_indices": [idx], "macd_revision": "sha256:fixture",
              "negative_area": area, "bar_count": 20}
        for idx, area in ((3, 10), (7, 4))
    }
    monkeypatch.setattr(l0_signals, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    critical = atoms[6]
    projected = {
        "schema_version": "chan_bsp_event_v1", "event_id": "fixture-authority-1b",
        "bsp_family": "first", "bsp_type": "first_buy", "bsp_code": "1B",
        "side": "buy", "event_time": critical["t2"], "event_price": critical["p2"],
        "center": {
            "source_fingerprint": "sha256:center", "core_root_l0_segment_indices": [4, 5, 6],
            "zd": 96, "zg": 100,
        },
        "leave_leg": {**critical, "segment_idx": 7, "root_l0_segment_indices": [7],
                      "source_fingerprint": "sha256:leave"},
        "critical_leg": {**critical, "segment_idx": 7, "root_l0_segment_indices": [7],
                         "source_fingerprint": "sha256:critical"},
        "structural_candidate": {"current_center_end_segment_idx": 6},
        "invalidation": {"price": 84, "operator": "<"},
        "as_of": {"verified": True, "root_l0_idx": 10},
        "stock_v40_event_evidence": {
        "verified": True,
        "current_center": {"center_id": 2, "end_seg_idx": 6, "dd": 92},
            "authoritative_endpoint": {
                "unit_id": 0, "unit_direction": "down",
                "endpoint_root_l0_segment_indices": [7], "endpoint_time": critical["t2"],
                "endpoint_price": critical["p2"], "directional_extreme_p2": critical["p2"],
                "endpoint_is_directional_extreme_p2": True,
            },
        },
    }
    monkeypatch.setattr(
        l0_signals.l0_event_evidence, "derive_v40_stock_events",
        lambda **kwargs: [deepcopy(projected)],
    )
    proof_passes = {"value": False}

    def proof(**_kwargs):
        return {
            "qualified": proof_passes["value"], "rule": "fixture",
            "strict_internal_structure_verified": proof_passes["value"],
            "strict_lower_level_trend_claimed": proof_passes["value"],
            "reasons": [] if proof_passes["value"] else ["strict_internal_proof_missing"],
        }

    monkeypatch.setattr(
        l0_signals.internal_divergence, "verify_terminal_internal_divergence", proof,
    )
    failed = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1_440,
        observed_at="2026-09-24T10:00:01+08:00",
    )
    assert projected["event_id"] not in failed["signal_state_proposal"]["records"]
    rejected = next(
        row for row in failed["unconfirmed_events"]
        if row["event_id"] == projected["event_id"]
    )
    assert rejected["confirmation_time"] is None
    assert rejected["recommendation_status"] == "structural_rejected"
    assert rejected["stock_screening"]["reasons"] == ["strict_internal_proof_missing"]
    assert failed["funnel_counts"]["1B"]["internal_proof_failed"] == 1
    assert failed["diagnostics"]["rejection_reasons"][
        "1B:stock_screening:strict_internal_proof_missing"
    ] == 1

    proof_passes["value"] = True
    qualified = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1_440,
        previous_signal_state=failed["signal_state_proposal"],
        observed_at="2026-09-24T10:05:01+08:00",
    )
    event = next(row for row in qualified["events"] if row["event_id"] == projected["event_id"])
    assert event["first_observed_at"] == "2026-09-24T10:05:01+08:00"
    assert event["legacy_screening_status"] == "eligible"
    assert event["recommendation_status"] == "historical_only"
    assert qualified["recommendations"] == []


def test_signal_expiry_counts_closed_5m_bars_not_weekend_wall_time():
    rows = [
        {"time": "2026-10-16 15:00:00", "closed_at": "2026-10-16 15:00:00"},
        {"time": "2026-10-19 09:35:00", "closed_at": "2026-10-19 09:35:00"},
        {"time": "2026-10-19 09:40:00", "closed_at": "2026-10-19 09:40:00"},
    ]
    assert l0_signal_state.trading_minutes_since(
        rows, since="2026-10-16 15:00:00", until="2026-10-19 09:40:00"
    ) == 10


@pytest.mark.parametrize("case", ["historical_only", "invalidated", "expired", "forming"])
def test_direct_l0_third_buy_uses_completion_and_rejects_unusable_points(case):
    bundle, rows = _fixture([110, 102, 108, 104, 120, 112, 125])
    bundle["centers_by_level"]["L0"] = [{"center_id": 1, "zd": 104, "zg": 108,
        "start_seg_idx": 1, "end_seg_idx": 3, "segment_indices": [1, 2, 3], "core_segment_indices": [1, 2, 3],
        "leave_seg_idx": 4, "parent_level": "L1", "parent_segment_idx": 1, "is_sure": True}]
    if case == "invalidated":
        rows[-1]["low"] = 107
    elif case == "expired":
        rows.append({**rows[-1], "time": "2026-09-24 10:15:00", "closed_at": "2026-09-24 10:15:00"})
    elif case == "forming":
        bundle["levels"]["L0"]["segments"][4]["is_sure"] = False
    payload = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=4)
    if case == "forming":
        assert payload["events"] == []
        return
    event = payload["events"][0]
    assert event["target_level"] == "L0" and event["bsp_code"] == "3B"
    assert event["confirmation_time"] > event["event_time"]
    assert event["trigger"]["status"] == "NOT_EVALUATED" and event["execution_claimed"] is False
    assert event["formal_bsp"] is False and event["stock_l0_structure_candidate"] is True
    assert event["recommendation_status"] == case
    assert event["freshness"]["event_age_bars"] <= 48
    if case == "historical_only":
        assert "historical_morphology_confirmation_unverified" in event["freshness"]["reasons"]
    assert payload["recommendations"] == []


def test_forming_l0_first_buy_stays_in_revocable_watch_only(monkeypatch):
    bundle, rows, metrics = _watch_fixture()
    monkeypatch.setattr(l0_watch, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    watch = l0_watch.build_l0_watch_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M")
    assert len(watch["events"]) == 1
    event = watch["events"][0]
    assert event["analysis_lane"] == "stock_l0_watch"
    assert event["state"] == "WATCH" and event["recommendation_status"] == "watch_only"
    assert event["confirmation_time"] is None and event["formal_completion"] is False
    assert event["formal_bsp"] is False and event["execution_claimed"] is False
    assert event["evidence"]["below_center_dd"] is True
    assert "recommendations" not in watch

    blocked = deepcopy(bundle)
    blocked["analysis_report"]["levels"][0]["payload"]["final_units"][0][
        "hard_structure_violations"
    ] = ["confirmed_role_conflict"]
    assert l0_watch.build_l0_watch_bundle(
        bundle=blocked, klines=rows, symbol="sh.600000", base_level="5M")["events"] == []
    assert event["divergence_prediction"]["strict_internal_structure_verified"] is False
    stale_rows = [*rows, *[{**rows[-1], "time": "2026-09-25 15:00:00", "closed_at": "2026-09-25 15:00:00"} for _ in range(49)]]
    assert l0_watch.build_l0_watch_bundle(
        bundle=bundle, klines=stale_rows, symbol="sh.600000", base_level="5M")["events"] == []


def test_l0_watch_state_preserves_real_first_seen_and_withdraws_causally(monkeypatch):
    bundle, rows, metrics = _watch_fixture()
    monkeypatch.setattr(l0_watch, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    watch = l0_watch.build_l0_watch_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M")
    revision = "sha256:watch-strategy"
    state1, public1 = l0_watch.reconcile_watch_state(
        {}, watch, confirmed=[], rows=rows, strategy_revision=revision,
        observed_at="2026-09-24 10:20:01")
    event_id = watch["events"][0]["event_id"]
    assert public1["events"][0]["first_seen_at"] == "2026-09-24 10:20:01"

    state_same, public_same = l0_watch.reconcile_watch_state(
        state1, watch, confirmed=[], rows=rows, strategy_revision=revision,
        observed_at="2026-09-24 10:21:01")
    assert public_same["events"][0]["first_seen_at"] == "2026-09-24 10:20:01"
    assert state_same["previous_prefix_verified"] is True
    assert state_same["records"][event_id]["transition_count"] == 1

    next_time = (datetime.strptime(rows[-1]["time"], "%Y-%m-%d %H:%M:%S")
                 + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    appended = [*rows, {**rows[-1], "time": next_time, "closed_at": next_time}]
    state_append, public_append = l0_watch.reconcile_watch_state(
        state_same, watch, confirmed=[], rows=appended, strategy_revision=revision,
        observed_at="2026-09-24 10:25:01")
    assert public_append["events"][0]["first_seen_at"] == "2026-09-24 10:20:01"
    assert state_append["previous_prefix_verified"] is True

    rewritten = deepcopy(appended)
    rewritten[0]["close"] = float(rewritten[0]["close"]) + 0.01
    rebuilt_watch = l0_watch.build_l0_watch_bundle(
        bundle=bundle, klines=rewritten, symbol="sh.600000", base_level="5M")
    rebuilt, public_rebuilt = l0_watch.reconcile_watch_state(
        state_append, rebuilt_watch, confirmed=[], rows=rewritten, strategy_revision=revision,
        observed_at="2026-09-24 10:26:01")
    assert rebuilt["previous_prefix_verified"] is False
    assert public_rebuilt["events"][0]["first_seen_at"] == "2026-09-24 10:26:01"

    withdrawn, _public = l0_watch.reconcile_watch_state(
        state_append, {**watch, "events": []}, confirmed=[], rows=appended,
        strategy_revision=revision, observed_at="2026-09-24 10:27:01")
    assert withdrawn["records"][event_id]["state"] == "WITHDRAWN"
    assert withdrawn["records"][event_id]["transitions"][-1]["kind"] == "WITHDRAWN"

    moved_watch = deepcopy(watch)
    moved_watch["events"][0]["event_time"] = next_time
    moved_watch["events"][0]["event_price"] = 94.5
    moved, moved_public = l0_watch.reconcile_watch_state(
        state_append, moved_watch, confirmed=[], rows=appended,
        strategy_revision=revision, observed_at="2026-09-24 10:28:01")
    assert moved_public["events"][0]["first_seen_event_price"] == 95
    transition = moved["records"][event_id]["transitions"][-1]
    assert transition["kind"] == "ENDPOINT_UPDATED" and transition["market_time"] == next_time
    assert transition["previous_endpoint"]["price"] == 95
    assert transition["current_endpoint"]["price"] == 94.5

    reappeared, reappeared_public = l0_watch.reconcile_watch_state(
        withdrawn, moved_watch, confirmed=[], rows=appended,
        strategy_revision=revision, observed_at="2026-09-24 10:29:01")
    assert reappeared_public["events"][0]["first_seen_at"] == "2026-09-24 10:20:01"
    assert [t["kind"] for t in reappeared["records"][event_id]["transitions"]] == [
        "FIRST_SEEN", "WITHDRAWN", "REAPPEARED"]

    broken_time = (datetime.strptime(next_time, "%Y-%m-%d %H:%M:%S")
                   + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    broken_rows = [*rows, {**rows[-1], "time": broken_time, "closed_at": broken_time, "low": 94}]
    invalidated, _public = l0_watch.reconcile_watch_state(
        state1, {**watch, "events": []}, confirmed=[], rows=broken_rows,
        strategy_revision=revision, observed_at="2026-09-24 10:30:01")
    assert invalidated["records"][event_id]["state"] == "INVALIDATED"
    assert invalidated["records"][event_id]["invalidated_at"] == broken_time
    assert invalidated["records"][event_id]["transitions"][-1]["kind"] == "INVALIDATED"


def test_direct_l0_first_and_second_buy_reuse_bound_macd_and_anchor(monkeypatch):
    _verified_internal_evidence(monkeypatch)
    bundle, rows = _fixture([118, 110, 116, 96, 102, 92, 100, 85, 90, 87, 92])
    bundle["centers_by_level"]["L0"] = [
        {"center_id": 1, "parent_direction": "down", "zd": 110, "zg": 115, "start_seg_idx": 1,
         "end_seg_idx": 3, "core_start_seg_idx": 1, "segment_indices": [1, 2, 3], "leave_seg_idx": 4,
         "parent_level": "L1", "parent_segment_idx": 1},
        {"center_id": 2, "parent_direction": "down", "zd": 96, "zg": 100, "start_seg_idx": 4,
         "end_seg_idx": 6, "core_start_seg_idx": 4, "segment_indices": [4, 5, 6], "leave_seg_idx": 7,
         "dd": 92, "gg": 102, "parent_level": "L1", "parent_segment_idx": 1}]
    _make_first_buy_unit_endpoint(bundle)
    atoms = bundle["levels"]["L0"]["segments"]
    metrics = {idx: {"segment_idx": idx, "segment_t1": atoms[idx - 1]["t1"], "segment_t2": atoms[idx - 1]["t2"],
                     "source_root_l0_segment_indices": [idx], "macd_revision": "sha256:fixture", "negative_area": area,
                     "bar_count": 20} for idx, area in [(3, 10), (7, 4)]}
    monkeypatch.setattr(l0_signals, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    payload = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=30)
    assert {event["bsp_code"] for event in payload["events"]} >= {"1B", "2B"}
    assert all(event["target_level"] == "L0" for event in payload["events"])
    assert all(event["stock_screening"]["qualified"] is True for event in payload["events"]
               if event["bsp_code"] in {"1B", "2B"})
    # The historical second-class anchor also needs a completed source proof.
    bundle["levels"]["L1"]["segments"][0]["source_root_l0_segment_indices"].append(10)
    blocked = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=30)
    assert not ({"1B", "2B"} & {event["bsp_code"] for event in blocked["events"]})


def test_stock_first_buy_rejects_dd_nonbreak_and_second_buy_bad_anchor(monkeypatch):
    _verified_internal_evidence(monkeypatch)
    bundle, rows = _fixture([118, 110, 116, 96, 102, 92, 100, 85, 90, 87, 92])
    bundle["centers_by_level"]["L0"] = [
        {"center_id": 1, "parent_direction": "down", "zd": 110, "zg": 115, "dd": 96, "gg": 118,
         "start_seg_idx": 1, "end_seg_idx": 3, "core_start_seg_idx": 1,
         "segment_indices": [1, 2, 3], "leave_seg_idx": 4, "parent_level": "L1", "parent_segment_idx": 1},
        {"center_id": 2, "parent_direction": "down", "zd": 96, "zg": 100, "dd": 84, "gg": 102,
         "start_seg_idx": 4, "end_seg_idx": 6, "core_start_seg_idx": 4,
         "segment_indices": [4, 5, 6], "leave_seg_idx": 7, "parent_level": "L1", "parent_segment_idx": 1},
    ]
    _make_first_buy_unit_endpoint(bundle)
    atoms = bundle["levels"]["L0"]["segments"]
    metrics = {idx: {"segment_idx": idx, "segment_t1": atoms[idx - 1]["t1"],
                     "segment_t2": atoms[idx - 1]["t2"], "source_root_l0_segment_indices": [idx],
                     "macd_revision": "sha256:fixture", "negative_area": area, "bar_count": 20}
               for idx, area in [(3, 10), (7, 4)]}
    monkeypatch.setattr(l0_signals, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    payload = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=30)
    screened = {event["bsp_code"]: event for event in payload["events"] if event["bsp_code"] in {"1B", "2B"}}
    assert screened["1B"]["recommendation_status"] == "structural_rejected"
    assert screened["1B"]["stock_screening"]["reasons"] == ["event_price_not_below_current_center_dd"]
    assert screened["2B"]["recommendation_status"] == "structural_rejected"
    assert screened["2B"]["stock_screening"]["reasons"] == ["anchor_first_buy_failed_stock_screening"]
    assert not ({"1B", "2B"} & {event["bsp_code"] for event in payload["recommendations"]})


def test_stock_first_buy_missing_native_evidence_is_history_not_confirmed(monkeypatch):
    bundle, rows = _fixture([118, 110, 116, 96, 102, 92, 100, 85, 90, 87, 92])
    bundle["centers_by_level"]["L0"] = [
        {"center_id": 1, "parent_direction": "down", "zd": 110, "zg": 115, "dd": 96,
         "start_seg_idx": 1, "end_seg_idx": 3, "core_start_seg_idx": 1,
         "segment_indices": [1, 2, 3], "leave_seg_idx": 4, "parent_level": "L1", "parent_segment_idx": 1},
        {"center_id": 2, "parent_direction": "down", "zd": 96, "zg": 100, "dd": 92,
         "start_seg_idx": 4, "end_seg_idx": 6, "core_start_seg_idx": 4,
         "segment_indices": [4, 5, 6], "leave_seg_idx": 7, "parent_level": "L1", "parent_segment_idx": 1},
    ]
    _make_first_buy_unit_endpoint(bundle)
    atoms = bundle["levels"]["L0"]["segments"]
    metrics = {idx: {"segment_idx": idx, "segment_t1": atoms[idx-1]["t1"], "segment_t2": atoms[idx-1]["t2"],
                     "source_root_l0_segment_indices": [idx], "negative_area": area, "bar_count": 20,
                     "macd_revision": "fixture"} for idx, area in [(3, 10), (7, 4)]}
    monkeypatch.setattr(l0_signals, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    payload = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=30)
    first = next(event for event in payload["events"] if event["bsp_code"] == "1B")
    assert first["stock_screening"]["reasons"] == ["strict_internal_trend_structure_missing"]
    assert first["internal_divergence"]["diagnostic_reasons"] == ["internal_native_source_missing"]
    assert first["state"] == "INTERNAL_DIVERGENCE_NOT_CONFIRMED"
    assert first["analysis_state"] == "HISTORICAL_MORPHOLOGY_ONLY"
    assert first["candidate_bucket"] == "rejected"
    assert first["recommendation_status"] == "structural_rejected"
    assert not ({"1B", "2B"} & {event["bsp_code"] for event in payload["recommendations"]})


def test_stock_first_buy_must_be_authoritative_v33_unit_endpoint(monkeypatch):
    _verified_internal_evidence(monkeypatch)
    bundle, rows = _fixture([118, 110, 116, 96, 102, 92, 100, 85, 90, 87, 92])
    bundle["centers_by_level"]["L0"] = [
        {"center_id": 1, "parent_direction": "down", "zd": 110, "zg": 115, "dd": 96, "gg": 118,
         "start_seg_idx": 1, "end_seg_idx": 3, "core_start_seg_idx": 1,
         "segment_indices": [1, 2, 3], "leave_seg_idx": 4, "parent_level": "L1", "parent_segment_idx": 1},
        {"center_id": 2, "parent_direction": "down", "zd": 96, "zg": 100, "dd": 92, "gg": 102,
         "start_seg_idx": 4, "end_seg_idx": 6, "core_start_seg_idx": 4,
         "segment_indices": [4, 5, 6], "leave_seg_idx": 7, "parent_level": "L1", "parent_segment_idx": 1},
    ]
    atoms = bundle["levels"]["L0"]["segments"]
    metrics = {idx: {"segment_idx": idx, "segment_t1": atoms[idx - 1]["t1"],
                     "segment_t2": atoms[idx - 1]["t2"], "source_root_l0_segment_indices": [idx],
                     "macd_revision": "sha256:fixture", "negative_area": area, "bar_count": 20}
               for idx, area in [(3, 10), (7, 4)]}
    monkeypatch.setattr(l0_signals, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    payload = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=30)
    first = next(event for event in payload["events"] if event["bsp_code"] == "1B")
    assert first["recommendation_status"] == "structural_rejected"
    assert "critical_root_not_completed_unit_endpoint" in first["stock_screening"]["reasons"]


def test_stock_first_buy_uses_event_bar_age_even_when_v33_confirmation_is_fresh(monkeypatch):
    _verified_internal_evidence(monkeypatch)
    bundle, rows = _fixture([118, 110, 116, 96, 102, 92, 100, 85, 90, 87, 92])
    bundle["centers_by_level"]["L0"] = [
        {"center_id": 1, "parent_direction": "down", "zd": 110, "zg": 115, "dd": 96, "gg": 118,
         "start_seg_idx": 1, "end_seg_idx": 3, "core_start_seg_idx": 1,
         "segment_indices": [1, 2, 3], "leave_seg_idx": 4, "parent_level": "L1", "parent_segment_idx": 1},
        {"center_id": 2, "parent_direction": "down", "zd": 96, "zg": 100, "dd": 92, "gg": 102,
         "start_seg_idx": 4, "end_seg_idx": 6, "core_start_seg_idx": 4,
         "segment_indices": [4, 5, 6], "leave_seg_idx": 7, "parent_level": "L1", "parent_segment_idx": 1},
    ]
    _make_first_buy_unit_endpoint(bundle)
    atoms = bundle["levels"]["L0"]["segments"]
    metrics = {idx: {"segment_idx": idx, "segment_t1": atoms[idx - 1]["t1"],
                     "segment_t2": atoms[idx - 1]["t2"], "source_root_l0_segment_indices": [idx],
                     "macd_revision": "sha256:fixture", "negative_area": area, "bar_count": 20}
               for idx, area in [(3, 10), (7, 4)]}
    monkeypatch.setattr(l0_signals, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    last = datetime.strptime(rows[-1]["time"], "%Y-%m-%d %H:%M:%S")
    for offset in range(1, 61):
        stamp = (last + timedelta(minutes=5 * offset)).strftime("%Y-%m-%d %H:%M:%S")
        rows.append({**rows[-1], "time": stamp, "closed_at": stamp})
    atoms[9]["t2"] = rows[-1]["time"]
    payload = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=30)
    first = next(event for event in payload["events"] if event["bsp_code"] == "1B")
    assert first["freshness"]["confirmation_age_minutes"] == 0
    assert first["freshness"]["event_age_bars"] > 48
    assert first["recommendation_status"] == "aged_out"


def test_stock_first_buy_entry_gap_is_displayed_and_optional_policy_can_reject(monkeypatch):
    _verified_internal_evidence(monkeypatch)
    bundle, rows = _fixture([118, 110, 116, 96, 102, 92, 100, 85, 90, 87, 92])
    bundle["centers_by_level"]["L0"] = [
        {"center_id": 1, "parent_direction": "down", "zd": 110, "zg": 115, "dd": 96, "gg": 118,
         "start_seg_idx": 1, "end_seg_idx": 3, "core_start_seg_idx": 1,
         "segment_indices": [1, 2, 3], "leave_seg_idx": 4, "parent_level": "L1", "parent_segment_idx": 1},
        {"center_id": 2, "parent_direction": "down", "zd": 96, "zg": 100, "dd": 92, "gg": 102,
         "start_seg_idx": 4, "end_seg_idx": 6, "core_start_seg_idx": 4,
         "segment_indices": [4, 5, 6], "leave_seg_idx": 7, "parent_level": "L1", "parent_segment_idx": 1},
    ]
    _make_first_buy_unit_endpoint(bundle)
    atoms = bundle["levels"]["L0"]["segments"]
    metrics = {idx: {"segment_idx": idx, "segment_t1": atoms[idx - 1]["t1"],
                     "segment_t2": atoms[idx - 1]["t2"], "source_root_l0_segment_indices": [idx],
                     "macd_revision": "sha256:fixture", "negative_area": area, "bar_count": 20}
               for idx, area in [(3, 10), (7, 4)]}
    monkeypatch.setattr(l0_signals, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    default = l0_signals.build_l0_signal_bundle(
        bundle=deepcopy(bundle), klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=30)
    default_first = next(event for event in default["events"] if event["bsp_code"] == "1B")
    assert default["screening_policy"]["max_entry_gap_pct"] is None
    assert default_first["freshness"]["entry_gap_pct"] > 5
    assert default_first["recommendation_status"] == "historical_only"
    from a_share_scanner.scanner import l0_recommendation_candidates
    projected = l0_recommendation_candidates(default, symbol="sh.600000", name="fixture")
    first_candidate = next(event for event in projected if event["bsp_code"] == "1B")
    assert first_candidate["entry_gap_pct"] == default_first["freshness"]["entry_gap_pct"]
    assert first_candidate["current_price"] == rows[-1]["close"]
    limited = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=30,
        screening_policy={"max_event_age_bars": 48, "max_entry_gap_pct": 5})
    limited_first = next(event for event in limited["events"] if event["bsp_code"] == "1B")
    assert limited_first["recommendation_status"] == "price_too_far"
    assert limited_first["freshness"]["max_entry_gap_pct"] == 5.0


def test_l0_daily_recommendations_do_not_merge_high_level_history():
    entry = runpy.run_path(str(ROOT / "scripts/a_share/run_daily_recommendation.py"))
    candidate = {"target_level": "L0", "event_id": "eligible-l0"}
    rows = entry["_merge_historical_candidates"](
        {"recommendation_level": "L0", "candidates": [candidate]},
        ledger_rows=[{"target_level": "L1", "event_id": "old-l1", "analysis_lane": "historical_morphology"}],
        proposal={"events": [{"target_level": "L2", "event_id": "old-l2", "raw": {"target_level": "L2"}}]})
    assert rows == [candidate]


def test_saved_stock_5m_v33_offline_path(tmp_path):
    config = workbench.load_workbench_config()
    config.update(output_root=str(tmp_path / "output"), state_root=str(tmp_path / "state"), recommendation_level="L0")
    scan = workbench.run_workbench_scan(["sh.600000"], config, refresh=False, as_of="2026-09-24 15:00:00")
    assert scan["success_count"] == 1, scan["results"]
    snapshot = json.loads((tmp_path / "output/stocks/sh_600000/latest.json").read_text(encoding="utf-8"))
    assert snapshot["rule_version"] == workbench.l0_whole_priority.RULE_VERSION
    assert snapshot["contract_validation"]["passed"] is True
    assert snapshot["recommendation_level"] == "L0" and snapshot["kline_count"] > 800
    assert all(event["target_level"] == "L0" for event in snapshot["l0_signal_bundle"]["events"])
    assert scan["recommendations"] == []  # A historical cutoff never becomes a current recommendation.
    print(json.dumps({"saved_stock": "sh.600000", "bars": snapshot["kline_count"],
                      "rule_version": snapshot["rule_version"], "level_counts": snapshot["level_counts"],
                      "l0_event_count": len(snapshot["l0_signal_bundle"]["events"]),
                      "report": str(tmp_path / "output/stocks/sh_600000/report.html")}, ensure_ascii=False))
