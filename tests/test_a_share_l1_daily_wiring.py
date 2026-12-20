from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner.l1_daily_signals import (  # noqa: E402
    build_l1_daily_signal_bundle,
    l1_formal_candidate_verified,
)
from a_share_scanner import l1_daily_signals  # noqa: E402
from chan_bsp.events import bsp_event_revision, source_fingerprint  # noqa: E402
from test_stock_internal_preconfirmation import _fixture as _internal_fixture  # noqa: E402


def _source(idx: int, t1: str, t2: str, p1: float, p2: float) -> dict:
    return {"idx": idx, "t1": t1, "t2": t2, "p1": p1, "p2": p2,
            "low": min(p1, p2), "high": max(p1, p2),
            "direction": "up" if p2 > p1 else "down", "is_sure": True}


def _fixture() -> tuple[dict, dict, dict, list[dict]]:
    raw = [
        _source(1, "2026-11-19 09:35:00", "2026-11-19 10:00:00", 9.0, 12.0),
        _source(2, "2026-11-19 10:00:00", "2026-11-19 10:30:00", 12.0, 10.8),
    ]
    leave_fp = source_fingerprint(raw[:1])
    critical_fp = source_fingerprint(raw[1:])
    l0 = [{**row, "source_root_l0_segment_indices": [row["idx"]]} for row in raw]
    l1 = [
        {"idx": 6, "t1": raw[0]["t1"], "t2": raw[0]["t2"],
         "p1": 9.0, "p2": 12.0, "low": 9.0, "high": 12.0,
         "direction": "up", "is_sure": True,
         "source_root_l0_segment_indices": [1]},
        {"idx": 7, "t1": raw[1]["t1"], "t2": raw[1]["t2"],
         "p1": 12.0, "p2": 10.8, "low": 10.8, "high": 12.0,
         "direction": "down", "is_sure": True,
         "source_root_l0_segment_indices": [2]},
    ]
    event = {
        "schema_version": "chan_bsp_event_v1", "event_id": "bsp-fixture-third-buy",
        "event_revision": "", "symbol": "SH.600000", "base_level": "5M",
        "target_level": "L1", "locator_level": "L0", "bsp_family": "third",
        "bsp_type": "third_buy", "bsp_code": "3B", "side": "buy",
        "state": "TRIGGERED", "analysis_state": "TRIGGERED", "formal_bsp": True,
        "event_time": raw[1]["t2"], "event_price": 10.8,
        "center": {"center_id": "c1", "level": "L1", "zd": 9.5, "zg": 10.0,
                   "source_fingerprint": "center-fixture"},
        "leave_leg": {"segment_idx": 6, "root_l0_segment_indices": [1],
                      "source_fingerprint": leave_fp},
        "critical_leg": {"segment_idx": 7, "direction": "down",
                         "root_l0_segment_indices": [2], "source_fingerprint": critical_fp},
        "structure_evidence": {"status": "MORPHOLOGY_CONFIRMED",
                               "rule": "first_leave_then_first_return_stays_outside_center"},
        "locator_confirmation": {
            "status": "CONFIRMED", "confirmation_id": "loc-fixture",
            "critical_parent_root_l0_indices": [2], "terminal_leg_segment_idx": 2,
            "nested_divergence_evidence": [{"level": "L0", "terminal_leg_segment_idx": 2,
                "macd_revision": "macd-fixture",
                "divergence": {"strict_macd_divergence": True}}],
        },
        "trigger": {"status": "TRIGGERED", "triggered_at": raw[1]["t2"]},
        "freshness": {"fresh": True, "age_minutes": 0.0},
        "actionability": {"status": "LOCAL_AUDIT_ONLY"},
        "revisions": {"bsp_rules_revision": "fixture"},
    }
    event["event_revision"] = bsp_event_revision(event)
    bundle = {"levels": {"L0": {"segments": l0}, "L1": {"segments": l1}},
              "centers_by_level": {"L1": []},
              "analysis_report": {"levels": [{"level": "L1", "payload": {"final_units": l1}}]}}
    rust_payload = {"segments": raw, "terminal_source": {"segments": [
        {**raw[1], "idx": 99, "begin_bar_idx": 5, "end_bar_idx": 8}],
        "strokes": [], "fractals": [], "as_of_bar_time": raw[1]["t2"]}}
    rows = [{"time": raw[1]["t2"], "open": 10.8, "high": 11.1,
             "low": 10.7, "close": 10.8, "volume": 100}]
    return event, bundle, rust_payload, rows


def test_l1_formal_signal_is_source_bound_and_l0_predictions_are_not_relabelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event, bundle, rust_payload, rows = _fixture()
    proof = {
        "verified": True,
        "qualified": True,
        "proof_revision": "proof-fixture",
        "root_l0_segment_index": 2,
        "native_parent_segment_idx": 99,
        "endpoint": {"time": event["event_time"], "price": event["event_price"]},
        "endpoint_fractal": {
            "confirmed": True,
            "type": "bottom",
            "formed_at_time": "2026-11-19 10:35:00",
            "evidence_time": "2026-11-19 10:35:00",
        },
    }
    monkeypatch.setattr(l1_daily_signals, "verify_parent_bound_internal_front", lambda **_kwargs: proof)
    monkeypatch.setattr(l1_daily_signals, "internal_front_proof_verified", lambda value, **_kwargs: value.get("verified") is True)
    monkeypatch.setattr(l1_daily_signals, "internal_front_preconfirmation_verified", lambda *_args, **_kwargs: False)
    projected = build_l1_daily_signal_bundle(
        event_bundle={"events": [event],
                      "prediction_signals": [{"target_level": "L0", "bsp_code": "1B"}]},
        bundle=bundle, rust_payload=rust_payload, klines=rows,
        reference_price=10.8, reference_time=rows[-1]["time"],
    )
    assert projected["prediction_signals"] == []
    assert len(projected["formal_signals"]) == 1
    formal = projected["formal_signals"][0]
    assert l1_formal_candidate_verified(formal, bundle=bundle)
    assert formal["target_level"] == "L1"
    assert formal["critical_leg"]["native_segment_idx"] == 99
    assert formal["target_price"] == 12.0
    assert formal["target_space_pct"] > 0
    assert formal["event_time"] == event["event_time"]
    assert formal["confirmation_time"] == "2026-11-19 10:35:00"
    assert formal["fractal_confirmation_time"] == "2026-11-19 10:35:00"
    assert formal["evidence_confirmation_time"] == "2026-11-19 10:35:00"
    assert formal["confirmation_time_basis"] == "LATER_OF_L1_TRIGGER_AND_ENDPOINT_FRACTAL_EVIDENCE"
    assert formal["confirmation_time_semantics"] == "SNAPSHOT_EVIDENCE_AVAILABLE_TIME_NOT_HISTORICAL_FIRST_DISCOVERY"
    assert formal["structural_target"]["selected_evidence"]["root_l0_segment_indices"] == [1]

    # scan_symbol adds presentation metadata before the batch aggregation
    # re-verifies every formal/near row.  Those fields must not change the
    # business revision or make a genuine candidate disappear.
    decorated = {
        **formal,
        "name": "fixture name",
        "side_label": "买",
        "bsp_label": "一买",
        "snapshot_evaluated_at": "2026-11-19T16:00:00+08:00",
    }
    assert l1_formal_candidate_verified(decorated, bundle=bundle)

    tampered = deepcopy(formal)
    tampered["source_event"]["critical_leg"]["root_l0_segment_indices"] = [1]
    assert not l1_formal_candidate_verified(tampered, bundle=bundle)

    forged_target = deepcopy(formal)
    forged_target["structural_target"]["selected_evidence"]["root_l0_segment_indices"] = [2]
    forged_target["structural_target"]["target_revision"] = l1_daily_signals._revision(
        {key: value for key, value in forged_target["structural_target"].items()
         if key != "target_revision"}
    )
    forged_target["candidate_revision"] = l1_daily_signals._revision(
        l1_daily_signals._candidate_revision_payload(forged_target)
    )
    assert not l1_formal_candidate_verified(forged_target, bundle=bundle)

    forged_space = deepcopy(formal)
    forged_space["structural_target"]["target_space_pct"] = 999.0
    forged_space["target_space_pct"] = 999.0
    forged_space["structural_target"]["target_revision"] = l1_daily_signals._revision(
        {key: value for key, value in forged_space["structural_target"].items()
         if key != "target_revision"}
    )
    forged_space["candidate_revision"] = l1_daily_signals._revision(
        l1_daily_signals._candidate_revision_payload(forged_space)
    )
    assert not l1_formal_candidate_verified(forged_space, bundle=bundle)

    forged_price = deepcopy(formal)
    evidence = forged_price["structural_target"]["selected_evidence"]
    evidence["value"] = 120.0
    evidence["p2"] = 120.0
    forged_price["structural_target"]["target_price"] = 120.0
    forged_price["target_price"] = 120.0
    forged_price["structural_target"]["target_revision"] = l1_daily_signals._revision(
        {key: value for key, value in forged_price["structural_target"].items()
         if key != "target_revision"}
    )
    forged_price["candidate_revision"] = l1_daily_signals._revision(
        l1_daily_signals._candidate_revision_payload(forged_price)
    )
    assert not l1_formal_candidate_verified(forged_price, bundle=bundle)

    forged_candidate_endpoint = deepcopy(formal)
    forged_candidate_endpoint["event_price"] = 123456.0
    forged_candidate_endpoint["event_time"] = "2026-11-19 14:55:00"
    forged_candidate_endpoint["candidate_revision"] = l1_daily_signals._revision(
        l1_daily_signals._candidate_revision_payload(forged_candidate_endpoint)
    )
    assert not l1_formal_candidate_verified(forged_candidate_endpoint, bundle=bundle)

    missing_fractal_time = deepcopy(formal)
    missing_fractal_time["internal_termination_proof"]["endpoint_fractal"]["evidence_time"] = None
    missing_fractal_time["candidate_revision"] = l1_daily_signals._revision(
        l1_daily_signals._candidate_revision_payload(missing_fractal_time)
    )
    assert not l1_formal_candidate_verified(missing_fractal_time, bundle=bundle)


def test_l1_near_requires_real_internal_front_with_only_endpoint_fractal_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    atom, rust_payload, rows = _internal_fixture(monkeypatch)
    critical_fp = source_fingerprint([atom])
    l1 = {
        **atom,
        "idx": 7,
        "is_sure": True,
        "source_root_l0_segment_indices": [1],
    }
    bundle = {
        "levels": {"L0": {"segments": [atom]}, "L1": {"segments": [l1]}},
        "centers_by_level": {"L1": []},
    }
    event = {
        "schema_version": "chan_bsp_event_v1", "event_id": "bsp-near-first-buy",
        "event_revision": "", "symbol": "SH.600001", "base_level": "5M",
        "target_level": "L1", "locator_level": "L0", "bsp_family": "first",
        "bsp_type": "first_buy", "bsp_code": "1B", "side": "buy",
        "state": "TRIGGERED", "analysis_state": "TRIGGERED", "formal_bsp": True,
        "event_time": atom["t2"], "event_price": atom["p2"],
        "critical_leg": {"segment_idx": 7, "direction": "down",
                         "root_l0_segment_indices": [1],
                         "source_fingerprint": critical_fp},
        "structural_candidate": {"center_count_minimum": 2},
        "structure_evidence": {"status": "MORPHOLOGY_CONFIRMED"},
        "locator_confirmation": {"status": "CONFIRMED", "confirmation_id": "loc-near",
            "critical_parent_root_l0_indices": [1], "terminal_leg_segment_idx": 1,
            "nested_divergence_evidence": [{"level": "L0", "terminal_leg_segment_idx": 1,
                "macd_revision": "macd-v1",
                "divergence": {"strict_macd_divergence": True}}]},
        "trigger": {"status": "TRIGGERED", "triggered_at": atom["t2"]},
        "freshness": {"fresh": True},
        "actionability": {"status": "LOCAL_AUDIT_ONLY"},
        "revisions": {"bsp_rules_revision": "fixture"},
    }
    event["event_revision"] = bsp_event_revision(event)
    projected = build_l1_daily_signal_bundle(
        event_bundle={"events": [event]}, bundle=bundle,
        rust_payload=rust_payload, klines=rows,
        reference_price=rows[-1]["close"], reference_time=rows[-1]["time"],
    )
    assert projected["formal_signals"] == []
    assert len(projected["prediction_signals"]) == 1
    near = projected["prediction_signals"][0]
    assert near["prediction_readiness"] == "ENDPOINT_FRACTAL_PENDING"
    assert near["missing_confirmation"] == ["internal_front_terminal_fractal_missing"]
    assert l1_daily_signals.l1_near_candidate_verified(near)
    decorated_near = {
        **near,
        "name": "fixture name",
        "side_label": "买",
        "bsp_label": "一买",
        "snapshot_evaluated_at": "2026-11-19T16:00:00+08:00",
    }
    assert l1_daily_signals.l1_near_candidate_verified(decorated_near)

    broken = deepcopy(event)
    broken["locator_confirmation"]["critical_parent_root_l0_indices"] = [2]
    broken["event_revision"] = bsp_event_revision(broken)
    rejected = build_l1_daily_signal_bundle(
        event_bundle={"events": [broken]}, bundle=bundle,
        rust_payload=rust_payload, klines=rows,
        reference_price=rows[-1]["close"], reference_time=rows[-1]["time"],
    )
    assert rejected["prediction_signals"] == []

    wrong_endpoint = deepcopy(event)
    wrong_endpoint["event_price"] = 123456.0
    wrong_endpoint["event_revision"] = bsp_event_revision(wrong_endpoint)
    endpoint_rejected = build_l1_daily_signal_bundle(
        event_bundle={"events": [wrong_endpoint]}, bundle=bundle,
        rust_payload=rust_payload, klines=rows,
        reference_price=rows[-1]["close"], reference_time=rows[-1]["time"],
    )
    assert endpoint_rejected["formal_signals"] == []
    assert endpoint_rejected["prediction_signals"] == []

    forged_near = deepcopy(near)
    forged_near["source_event"] = wrong_endpoint
    forged_near["event_revision"] = wrong_endpoint["event_revision"]
    forged_near["candidate_revision"] = l1_daily_signals._revision(
        l1_daily_signals._candidate_revision_payload(forged_near)
    )
    assert not l1_daily_signals.l1_near_candidate_verified(forged_near)


def test_l1_first_buy_target_rebuilds_two_center_identity() -> None:
    atoms = [
        {**_source(idx, f"2026-11-19 0{idx}:00:00", f"2026-11-19 0{idx}:30:00",
                   9.0 + idx, 10.0 + idx),
         "source_root_l0_segment_indices": [idx]}
        for idx in range(1, 7)
    ]
    l1 = [{**row, "idx": idx - 1} for idx, row in enumerate(atoms, start=1)]
    previous = {
        "center_id": "previous", "start_seg_idx": 0, "end_seg_idx": 2,
        "segment_indices": [0, 1, 2], "core_segment_indices": [0, 1, 2],
        "parent_level": "L2", "parent_trend_id": "parent-a",
    }
    current = {
        "center_id": "current", "start_seg_idx": 3, "end_seg_idx": 5,
        "segment_indices": [3, 4, 5], "core_segment_indices": [3, 4, 5],
        "parent_level": "L2", "parent_trend_id": "parent-a",
        "dd": 13.0, "zd": 15.0, "zg": 14.0,
    }
    center_rows = atoms
    center_fp = source_fingerprint(center_rows)
    event = {
        "event_id": "first-target", "event_revision": "event-revision",
        "bsp_code": "1B", "side": "buy",
        "structural_candidate": {
            "previous_center_end_segment_idx": 2,
            "current_center_end_segment_idx": 5,
            "reference_center_source_fingerprint": center_fp,
            "reference_center_context_fingerprint": center_fp,
            "parent_scope": {"binding": "legacy_parent_trend_id", "level": "L2",
                             "parent_trend_id": "parent-a"},
        },
    }
    bundle = {
        "levels": {"L0": {"segments": atoms}, "L1": {"segments": l1}},
        "centers_by_level": {"L1": {"centers": [previous, current]}},
    }
    target = l1_daily_signals._target(
        event, bundle, reference_price=10.0,
        reference_time="2026-11-19 15:00:00",
    )
    assert target["status"] == "AVAILABLE"
    assert target["target_price"] == 13.0
    assert target["selected_evidence"]["field"] == "DD"
    assert target["selected_evidence"]["segment_indices"] == [3, 4, 5]
    assert l1_daily_signals._target_verified(target, event)

    forged = deepcopy(target)
    forged["selected_evidence"]["current_center_member_segments"][0]["low"] = 11.0
    forged["selected_evidence"]["value"] = 11.0
    forged["selected_evidence"]["field"] = "DD"
    forged["reference_candidates"][0]["price"] = 11.0
    forged["original_reference_levels"][0]["price"] = 11.0
    forged["target_price"] = 11.0
    forged["target_space_pct"] = 10.0
    forged["target_revision"] = l1_daily_signals._revision(
        {key: value for key, value in forged.items() if key != "target_revision"}
    )
    assert not l1_daily_signals._target_verified(forged, event)

    forged_core = deepcopy(target)
    forged_core["selected_evidence"]["current_center_core_segments"][0]["high"] = 12.5
    forged_core["selected_evidence"]["field"] = "ZG"
    forged_core["selected_evidence"]["value"] = 12.5
    forged_core["reference_candidates"][2]["price"] = 12.5
    forged_core["original_reference_levels"][2]["price"] = 12.5
    forged_core["target_price"] = 12.5
    forged_core["target_space_pct"] = 25.0
    forged_core["target_revision"] = l1_daily_signals._revision(
        {key: value for key, value in forged_core.items() if key != "target_revision"}
    )
    assert not l1_daily_signals._target_verified(forged_core, event)

    broken = deepcopy(event)
    broken["structural_candidate"]["reference_center_source_fingerprint"] = "sha256:wrong"
    unavailable = l1_daily_signals._target(
        broken, bundle, reference_price=10.0,
        reference_time="2026-11-19 15:00:00",
    )
    assert unavailable["status"] == "UNAVAILABLE"
    assert unavailable["unavailable_reason"] == "NO_VERIFIED_FORWARD_L1_REFERENCE"
