from __future__ import annotations

import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths

add_project_paths()

from a_share_scanner import fractal_bsp, l0_predictions
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION


def _stamp(index: int) -> str:
    start = datetime(2026, 10, 28, 9, 35)
    return (start + timedelta(minutes=5 * index)).strftime("%Y-%m-%d %H:%M:%S")


def _simple_fixture(direction: str) -> tuple[dict, dict, list[dict]]:
    down = direction == "down"
    p1, p2 = (12.0, 9.0) if down else (8.0, 11.0)
    atom = {
        "idx": 1, "direction": direction, "t1": _stamp(0), "t2": _stamp(2),
        "p1": p1, "p2": p2, "low": min(p1, p2), "high": max(p1, p2),
        "is_sure": False, "source_root_l0_segment_indices": [1],
    }
    unit = {
        "final_unit_id": 1, "completion_state": "forming",
        "unit_type": "boundary_pending", "is_sure": False,
        "boundary_pending_side": "suffix", "forming_kind": "raw_pending",
        "unresolved_reason": "rightmost_walk_still_forming", "direction": direction,
        "segment_indices": [1], "hard_structure_violations": [],
        "protected_structure_violations": [],
    }
    report = {"rule_version": RULE_VERSION, "segments": [atom], "final_units": [unit]}
    bundle = {"analysis_report": {"levels": [{"level": "L0", "payload": report}]}}
    raw = {**atom, "begin_idx": 0, "end_idx": 2}
    native = {
        **atom, "idx": 101, "begin_bar_idx": 0, "end_bar_idx": 2,
        "constituent_stroke_indices": [21, 22, 23],
    }
    rust = {
        "segments": [raw],
        "terminal_source": {"as_of_bar_time": _stamp(3), "segments": [native]},
    }
    if down:
        last = {"open": 9.5, "high": 10.0, "low": 9.0, "close": 9.5}
    else:
        last = {"open": 10.5, "high": 11.0, "low": 10.0, "close": 10.5}
    rows = [
        {"time": _stamp(i), "closed_at": _stamp(i), "open": 10.0,
         "high": 12.0, "low": 8.0, "close": 10.0, "volume": 100}
        for i in range(3)
    ]
    rows.append({"time": _stamp(3), "closed_at": _stamp(3), **last, "volume": 100})
    return bundle, rust, rows


def _mock_structure_gates(monkeypatch: pytest.MonkeyPatch, direction: str,
                          endpoint_index: int = 2,
                          endpoint_price: float | None = None) -> None:
    endpoint = {"time": _stamp(endpoint_index),
                "price": endpoint_price if endpoint_price is not None
                else 9.0 if direction == "down" else 11.0}

    def outer(**_: object) -> dict:
        return {
            "schema_version": fractal_bsp.OUTER_PROOF_SCHEMA,
            "rule": "authoritative_l0_current_front_complete_A_C_v1",
            "verified": True, "direction": direction, "terminal_atom_idx": 1,
            "movement_complete_required": False, "formal_completion": False,
            "source_anchor": {"segment_idx": 1, "t1": _stamp(0),
                              "p1": 12.0 if direction == "down" else 8.0},
            "endpoint": endpoint, "proof_revision": "fixture-outer-proof",
            "reasons": [],
        }

    def followup(*, family: str, **_: object) -> dict:
        return {
            "schema_version": fractal_bsp.STRUCTURE_PROOF_SCHEMA,
            "rule": "v40_authoritative_type_specific_current_return_v1",
            "verified": True, "family": family, "direction": direction,
            "side": "buy" if direction == "down" else "sell",
            "critical_atom_idx": 1, "critical_root_l0_segment_index": 1,
            "movement_complete_required": False, "formal_completion": False,
            "structure": {
                "first_anchor_event": {"event_id": "formal-first-anchor"},
                "first_extreme": 8.0 if direction == "down" else 12.0,
                "center_owner_unit_id": "center-owner",
                "center_zg": 8.5, "center_zd": 11.5,
            },
            "endpoint": endpoint, "proof_revision": f"fixture-{family}-proof",
            "reasons": [],
        }

    monkeypatch.setattr(fractal_bsp, "_outer_front_proof", outer)
    monkeypatch.setattr(fractal_bsp, "_v40_current_structure_proof", followup)
    monkeypatch.setattr(fractal_bsp, "_outer_proof_verified", lambda *_, **__: True)
    monkeypatch.setattr(fractal_bsp, "_structure_proof_verified", lambda *_, **__: True)
    monkeypatch.setattr(
        l0_predictions, "verify_parent_bound_internal_front",
        lambda **_: {"verified": False, "reasons": ["terminal_fractal_not_confirmed"]},
    )


@pytest.mark.parametrize(
    ("direction", "codes"),
    [("down", {"1B", "2B", "3B"}), ("up", {"1S", "2S", "3S"})],
)
def test_six_predictions_are_typed_watch_events_and_never_formal(
    monkeypatch: pytest.MonkeyPatch, direction: str, codes: set[str],
) -> None:
    bundle, rust, rows = _simple_fixture(direction)
    _mock_structure_gates(monkeypatch, direction)

    result = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3),
    )

    assert {event["bsp_code"] for event in result["events"]} == codes
    assert all(l0_predictions.prediction_event_verified(event) for event in result["events"])
    assert all(event["missing_confirmation"] == ["terminal_fractal_not_confirmed"]
               for event in result["events"])
    assert all(event["formal_bsp"] is False and event["signal_confirmed"] is False
               and event["candidate_bucket"] == "watch" for event in result["events"])
    for code in codes:
        assert result["diagnostics"]["per_code"][code]["active"] == 1
    forged = deepcopy(result["events"][0])
    forged["formal_bsp"] = True
    assert l0_predictions.prediction_event_verified(forged) is False


def test_prediction_lifecycle_is_strictly_invalidated_or_formally_ended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rust, rows = _simple_fixture("down")
    _mock_structure_gates(monkeypatch, "down")
    rows[-1]["low"] = 7.9
    invalidated = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3),
    )
    assert invalidated["events"] == []
    assert {event["state"] for event in invalidated["ended_events"]} == {"INVALIDATED"}
    assert all(l0_predictions.prediction_event_verified(event)
               for event in invalidated["ended_events"])

    bundle, rust, rows = _simple_fixture("down")
    formal = [{
        "event_id": "formal-1b", "bsp_code": "1B", "signal_confirmed": True,
        "formal_bsp": True, "event_time": _stamp(2), "event_price": 9.0,
        "critical_leg": {"root_l0_segment_indices": [1]},
    }]
    confirmed = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows, formal_signals=formal,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3),
    )
    assert "1B" not in {event["bsp_code"] for event in confirmed["events"]}
    ended = next(event for event in confirmed["ended_events"] if event["bsp_code"] == "1B")
    assert ended["state"] == "CONFIRMED"
    assert l0_predictions.prediction_event_verified(ended) is True
    assert confirmed["diagnostics"]["per_code"]["1B"]["formal"] == 1


def test_source_mismatch_cold_short_and_missing_first_anchor_do_not_fabricate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rust, rows = _simple_fixture("down")
    _mock_structure_gates(monkeypatch, "down")
    rust["segments"][0]["p2"] = 8.75
    rejected = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3),
    )
    assert rejected["events"] == []
    assert any("native_binding_invalid" in reason
               for reason in rejected["diagnostics"]["rejections"])

    bundle, rust, rows = _simple_fixture("down")
    bundle["analysis_report"]["levels"][0]["payload"]["final_units"][-1][
        "cold_short_pending_initialization"] = {"activated": True}
    cold = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3),
    )
    assert cold["events"] == []
    assert cold["diagnostics"]["rejections"] == [
        "cold_short_pending_prediction_forbidden"]

    # The real production second-class proof must report the missing formal
    # first anchor; it cannot synthesize an anchor for a prediction.
    monkeypatch.undo()
    proof = fractal_bsp._v40_current_structure_proof(
        family="second",
        report=bundle["analysis_report"]["levels"][0]["payload"],
        symbol="600000.SH", base_level="5M", first_class_anchors=[],
        cutoff=_stamp(3), terminal_atom_idx=1,
    )
    assert proof["verified"] is False
    assert proof["reasons"] == ["prior_formal_first_anchor_missing"]


def test_real_v53_third_structure_and_native_binding_can_only_create_prediction() -> None:
    def leg(idx: int, direction: str, p1: float, p2: float, sure: bool = True) -> dict:
        return {
            "idx": idx, "direction": direction, "t1": _stamp(idx - 1),
            "t2": _stamp(idx), "p1": p1, "p2": p2,
            "low": min(p1, p2), "high": max(p1, p2), "is_sure": sure,
            "source_root_l0_segment_indices": [idx],
        }

    atoms = [
        leg(1, "down", 12.0, 9.0), leg(2, "up", 9.0, 11.0),
        leg(3, "down", 11.0, 10.0), leg(4, "up", 10.0, 13.0),
        leg(5, "down", 13.0, 11.5, False),
    ]
    center = {"center_id": "c1", "core_relative_offsets": [0, 1, 2],
              "member_relative_offsets": [0, 1, 2], "zd": 10.0, "zg": 11.0,
              "dd": 9.0, "gg": 12.0}
    role = {
        "valid": True, "walk_direction": "up", "segment_count": 4,
        "relative_offsets": [0, 1, 2, 3], "centers": [center],
        "segment_roles": [
            {"relative_offset": 0, "role": "center_member", "center_id": "c1"},
            {"relative_offset": 1, "role": "center_member", "center_id": "c1"},
            {"relative_offset": 2, "role": "center_member", "center_id": "c1"},
            {"relative_offset": 3, "role": "leave", "center_id": None},
        ],
        "hard_structure_violations": [], "protected_structure_violations": [],
        "candidate_selection": {"selected_interpretation_hard_clean": True},
    }
    previous = {"final_unit_id": 1, "completion_state": "complete",
                "unit_type": "completed", "direction": "up",
                "segment_indices": [1, 2, 3, 4],
                "l0_whole_priority_role_facts": role}
    current = {"final_unit_id": 2, "completion_state": "forming",
               "unit_type": "boundary_pending", "is_sure": False,
               "boundary_pending_side": "suffix", "forming_kind": "raw_pending",
               "unresolved_reason": "rightmost_walk_still_forming", "direction": "down",
               "segment_indices": [5], "hard_structure_violations": [],
               "protected_structure_violations": []}
    report = {"rule_version": RULE_VERSION, "segments": atoms,
              "final_units": [previous, current]}
    bundle = {"analysis_report": {"levels": [{"level": "L0", "payload": report}]}}
    raw = [{**atom, "begin_idx": idx - 1, "end_idx": idx}
           for idx, atom in enumerate(atoms, 1)]
    native = [{**raw_atom, "idx": 100 + idx,
               "begin_bar_idx": raw_atom["begin_idx"],
               "end_bar_idx": raw_atom["end_idx"],
               "constituent_stroke_indices": [idx * 10 + value for value in (1, 2, 3)]}
              for idx, raw_atom in enumerate(raw, 1)]
    rust = {"segments": raw,
            "terminal_source": {"as_of_bar_time": _stamp(6), "segments": native}}
    rows = [{"time": _stamp(i), "closed_at": _stamp(i), "open": 11.5,
             "high": 12.0, "low": 11.0, "close": 11.5, "volume": 100}
            for i in range(7)]

    result = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(6),
    )

    third = next(event for event in result["events"] if event["bsp_code"] == "3B")
    assert third["structure_proof"]["critical_return_is_sure"] is False
    assert third["internal_termination_verified"] is False
    assert third["formal_bsp"] is False and third["signal_confirmed"] is False
    assert l0_predictions.prediction_event_verified(third) is True
    assert result["diagnostics"]["per_code"]["2B"]["rejections"][
        "prior_formal_first_anchor_missing"] >= 1


def test_prediction_rejects_future_or_unbound_native_and_rebuilds_invalidation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rust, rows = _simple_fixture("down")
    _mock_structure_gates(monkeypatch, "down")
    valid = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3))
    event = valid["events"][0]
    assert "bound_internal_termination_at_same_endpoint" in event["trigger_conditions"]

    forged_boundary = deepcopy(event)
    forged_boundary["invalidation"]["price"] = 999.0
    forged_boundary["evidence_hash"] = l0_predictions.canonical_revision(
        l0_predictions._prediction_evidence_payload(forged_boundary))
    assert l0_predictions.prediction_event_verified(forged_boundary) is False

    forged_stage = deepcopy(event)
    forged_stage["missing_confirmation"] = []
    forged_stage["prediction_readiness"] = "FORMAL_REGISTRATION_PENDING"
    forged_stage["evidence_hash"] = l0_predictions.canonical_revision(
        l0_predictions._prediction_evidence_payload(forged_stage))
    assert l0_predictions.prediction_event_verified(forged_stage) is False

    future = deepcopy(event)
    future_time = _stamp(10)
    future["event_time"] = future_time
    future["source_binding"]["endpoint_time"] = future_time
    future["source_binding"]["native_t2"] = future_time
    future["structure_proof"]["endpoint"]["time"] = future_time
    future["endpoint_revision"] = l0_predictions.canonical_revision({
        "time": future_time, "price": future["event_price"],
        "structure": future["structure_proof"],
    })
    future["state_record_id"] = l0_predictions._state_record_id(
        future["event_id"], future["endpoint_revision"])
    future["evidence_hash"] = l0_predictions.canonical_revision(
        l0_predictions._prediction_evidence_payload(future))
    assert l0_predictions.prediction_event_verified(future) is False

    bundle, rust, rows = _simple_fixture("down")
    _mock_structure_gates(monkeypatch, "down")
    rust["segments"][0]["end_idx"] = 99
    rust["terminal_source"]["segments"][0]["end_bar_idx"] = 99
    unbound = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3))
    assert unbound["events"] == []
    assert any("native_closed_row_binding_invalid" in reason
               for reason in unbound["diagnostics"]["rejections"])

    bundle, rust, rows = _simple_fixture("down")
    future_time = _stamp(10)
    atom = bundle["analysis_report"]["levels"][0]["payload"]["segments"][0]
    atom["t2"] = future_time
    rust["segments"][0]["t2"] = future_time
    rust["terminal_source"]["segments"][0]["t2"] = future_time
    _mock_structure_gates(monkeypatch, "down", endpoint_index=10)
    generated = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3))
    assert generated["events"] == []
    assert any("endpoint_invalid" in reason
               for reason in generated["diagnostics"]["rejections"])


def test_prediction_state_preserves_errors_withdraws_watch_and_versions_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rust, rows = _simple_fixture("down")
    _mock_structure_gates(monkeypatch, "down")
    baseline = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", observed_at=_stamp(3))

    bad_snapshot = deepcopy(rust)
    bad_snapshot["terminal_source"]["as_of_bar_time"] = _stamp(2)
    preserved = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=bad_snapshot, klines=rows,
        symbol="600000.SH", base_level="5M", previous_state=baseline["state_proposal"],
        observed_at=_stamp(4))
    assert preserved["state_proposal"] == baseline["state_proposal"]
    assert preserved["diagnostics"]["previous_state_preserved"] is True

    cold_bundle = deepcopy(bundle)
    cold_bundle["analysis_report"]["levels"][0]["payload"]["final_units"][-1][
        "cold_short_pending_initialization"] = {"activated": True}
    withdrawn = l0_predictions.derive_l0_predictions(
        bundle=cold_bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", previous_state=baseline["state_proposal"],
        observed_at=_stamp(4))
    assert withdrawn["events"] == []
    assert {event["state"] for event in withdrawn["ended_events"]} == {"WITHDRAWN"}
    assert len(withdrawn["state_proposal"]["records"]) == 3

    empty_bundle = deepcopy(bundle)
    empty_bundle["analysis_report"]["levels"][0]["payload"]["final_units"] = []
    no_units = l0_predictions.derive_l0_predictions(
        bundle=empty_bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", previous_state=baseline["state_proposal"],
        observed_at=_stamp(4))
    assert {event["state"] for event in no_units["ended_events"]} == {"WITHDRAWN"}

    expired = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", max_age_bars=0,
        observed_at=_stamp(3))
    assert {event["state"] for event in expired["ended_events"]} == {"EXPIRED"}
    old_record_ids = set(expired["state_proposal"]["records"])

    report_atom = bundle["analysis_report"]["levels"][0]["payload"]["segments"][0]
    report_atom["t2"] = _stamp(3)
    rust["segments"][0].update(t2=_stamp(3), end_idx=3)
    rust["terminal_source"]["segments"][0].update(t2=_stamp(3), end_bar_idx=3)
    _mock_structure_gates(monkeypatch, "down", endpoint_index=3)
    rediscovered = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="600000.SH", base_level="5M", previous_state=expired["state_proposal"],
        observed_at=_stamp(4))
    assert {event["bsp_code"] for event in rediscovered["events"]} == {"1B", "2B", "3B"}
    assert all(event["first_seen_at"] == _stamp(4) for event in rediscovered["events"])
    assert all(event["first_seen_event_time"] == _stamp(3)
               for event in rediscovered["events"])
    assert old_record_ids < set(rediscovered["state_proposal"]["records"])


def test_prediction_export_report_and_formal_gate_remain_separate(monkeypatch, tmp_path):
    import csv
    import json
    from a_share_scanner import scanner, report as reporting

    bundle, rust, rows = _simple_fixture("down")
    _mock_structure_gates(monkeypatch, "down")
    predictions = l0_predictions.derive_l0_predictions(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="sh.600000", base_level="5M", observed_at=_stamp(3))
    payload = {"predictions": predictions["events"], "recommendations": []}
    exported = scanner.l0_prediction_candidates(payload, symbol="sh.600000", name="样本股票")
    assert {event["bsp_code"] for event in exported} == {"1B", "2B", "3B"}
    assert scanner.l0_recommendation_candidates(payload, symbol="sh.600000", name="样本股票") == []
    scanner.validate_current_second_class_causal_outbox({"prediction_signals": exported})
    forged = deepcopy(next(event for event in exported if event["bsp_code"] == "2B"))
    forged["formal_bsp"] = True
    with pytest.raises(scanner.OfficialAnalysisError, match="requires_verified_online_causal_outbox"):
        scanner.validate_current_second_class_causal_outbox({"prediction_signals": [forged]})
    scan = {"recommendation_level": "L0", "include_bsp_codes": list(l0_predictions.LABELS),
            "prediction_signals": exported, "prediction_counts": {"1B": 1, "2B": 1, "3B": 1},
            "formal_signals": [], "candidates": [], "results": [
                {"ok": True, "symbol": "sh.600000", "l0_signal_bundle": {
                    "diagnostics": {"prediction_diagnostics": predictions["diagnostics"]}}}]}
    paths = reporting.write_daily_reports(scan=scan, output_dir=tmp_path, trade_date="2026-10-28")
    page = Path(paths["html"]).read_text(encoding="utf-8")
    assert 'data-six-class-predictions' in page and 'data-six-class-formal' in page
    assert '预测候选 · 3 条' in page and '正式确认 · 0 条' in page
    assert all(f'data-six-class="{code}"' in page for code in l0_predictions.LABELS)
    persisted = json.loads(Path(paths["predictions_json"]).read_text(encoding="utf-8"))
    assert {event["bsp_code"] for event in persisted["predictions"]} == {"1B", "2B", "3B"}
    with Path(paths["predictions_csv"]).open(encoding="utf-8-sig", newline="") as stream:
        assert len(list(csv.DictReader(stream))) == 3
