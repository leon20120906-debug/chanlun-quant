from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()
from a_share_scanner import internal_divergence as gate
from a_share_scanner import native_end
from a_share_scanner.scanner import l0_recommendation_candidates
from chan_recursive_engine.production_api import canonical_revision


def _source(monkeypatch):
    start = datetime(2026, 10, 9, 9, 35)
    values = [10, 9.8, 9.4, 9, 9.1, 9.3, 9.5, 9.3, 9.1, 8.8, 8.9]
    rows = [{"time": (start + timedelta(minutes=5*i)).strftime("%Y-%m-%d %H:%M:%S"),
             "open": p, "close": p, "high": p, "low": p, "volume": 100} for i, p in enumerate(values)]
    strokes = [{"idx": idx, "t1": rows[left]["time"], "t2": rows[right]["time"],
                "p1": values[left], "p2": values[right], "direction": direction,
                "begin_bar_idx": left, "end_bar_idx": right, "end_klc_idx": right,
                "is_sure": True, "is_virtual": False}
               for idx, left, right, direction in [(41, 0, 3, "down"), (42, 3, 6, "up"), (43, 6, 9, "down")]]
    native = {"idx": 8, "t1": rows[0]["time"], "t2": rows[9]["time"], "p1": 10, "p2": 8.8,
              "direction": "down", "is_sure": True, "begin_bar_idx": 0, "end_bar_idx": 9,
              "constituent_stroke_indices": [41, 42, 43], "termination": {"all_constituent_strokes_sure": True}}
    raw = {**native, "begin_idx": 0, "end_idx": 9}
    payload = {"segments": [{}]*8+[raw], "terminal_source": {
        "as_of_bar_time": rows[-1]["time"], "segments": [native], "strokes": strokes,
        "fractals": [{"idx": 9, "type": "bottom", "confirmed": True, "formed_at_bar_idx": 10,
                      "formed_at_time": "deliberately_not_used", "right": {"raw_end_bar_idx": 10},
                      "middle": {"low": 8.8}}]}}
    atoms = [{**raw, "idx": 9, "source_root_l0_segment_indices": [9]}]
    event = {"event_time": rows[9]["time"], "event_price": 8.8,
             "critical_leg": {"root_l0_segment_indices": [9]}}
    metrics = {i: {"negative_area": area, "bar_count": 3, "macd_negative_peak_abs": area,
                   "dif_low": dif, "dea_low": dif, "macd_revision": "same-prefix"}
               for i, area, dif in [(1, 4, -2), (2, 1, -1)]}
    monkeypatch.setattr(gate, "build_segment_macd_metrics_by_idx", lambda **kwargs: metrics)
    return event, atoms, payload, rows, metrics


def _verify(parts):
    event, atoms, payload, rows, _ = parts
    return gate.verify_terminal_internal_divergence(event=event, source_atoms=atoms,
                                                   rust_payload=payload, klines=rows)


def test_fixed_native_abc_binds_root_position_and_close_label(monkeypatch):
    parts = _source(monkeypatch)
    proof = _verify(parts)
    assert proof["qualified"] is False
    assert proof["status"] == "INSUFFICIENT_EVIDENCE"
    assert proof["reasons"] == ["strict_internal_trend_structure_missing"]
    assert proof["stroke_exhaustion"]["qualified"] is True
    assert proof["strict_internal_structure_verified"] is False
    proof = proof["stroke_exhaustion"]
    assert proof["native_segment_idx"] == 8  # canonical root9, not native idx9
    assert proof["comparison_stroke_indices"] == [41, 43]
    assert proof["endpoint_fractal_evidence_time"] == parts[3][10]["time"]
    assert proof["first_discovered_at"] is None and proof["native_end_known_at"] is None
    assert proof["strict_lower_level_trend_claimed"] is False


@pytest.mark.parametrize("defect,reason", [
    ("missing", "internal_native_source_missing"),
    ("snapshot", "internal_source_snapshot_mismatch"),
    ("root", "internal_canonical_root_identity_mismatch"),
    ("duplicate", "internal_native_segment_binding_not_unique"),
    ("virtual", "internal_stroke_unconfirmed_or_virtual"),
    ("gap", "internal_stroke_members_not_contiguous"),
    ("bar_time", "internal_stroke_bar_time_mismatch"),
    ("price", "internal_stroke_bar_price_mismatch"),
    ("future_fractal", "internal_terminal_fractal_bar_binding_invalid"),
    ("macd_missing", "internal_macd_evidence_missing"),
    ("macd_nan", "internal_macd_evidence_missing"),
    ("area_only", "internal_terminal_stroke_not_divergent"),
])
def test_missing_or_unconfirmed_internal_source_fails_closed(monkeypatch, defect, reason):
    parts = _source(monkeypatch)
    event, atoms, payload, rows, metrics = parts
    terminal = payload["terminal_source"]
    if defect == "missing": payload.pop("terminal_source")
    elif defect == "snapshot": terminal["as_of_bar_time"] = rows[-2]["time"]
    elif defect == "root": atoms[0]["p2"] = 8.7
    elif defect == "duplicate": terminal["segments"].append(deepcopy(terminal["segments"][0]))
    elif defect == "virtual": terminal["strokes"][-1]["is_virtual"] = True
    elif defect == "gap": terminal["segments"][0]["constituent_stroke_indices"] = [41, 42, 44]
    elif defect == "bar_time": terminal["strokes"][-1]["t2"] = rows[8]["time"]
    elif defect == "price": terminal["strokes"][-1]["p2"] = 8.7
    elif defect == "future_fractal": terminal["fractals"][0]["formed_at_bar_idx"] = len(rows)
    elif defect == "macd_missing": metrics[2].pop("dif_low")
    elif defect == "macd_nan": metrics[2]["dif_low"] = float("nan")
    elif defect == "area_only": metrics[2].update(dif_low=-3, dea_low=-3)
    proof = _verify(parts)
    assert proof["qualified"] is False and proof["reasons"] == ["strict_internal_trend_structure_missing"]
    assert proof["diagnostic_reasons"] == [reason]
    assert proof["stroke_exhaustion"]["qualified"] is False


def test_candidate_projection_cannot_bypass_internal_gate():
    event = {"bsp_code": "1B", "recommendation_status": "eligible", "candidate_bucket": "confirmed"}
    assert l0_recommendation_candidates({"recommendations": [event]}, symbol="sh.600000", name="test") == []
    event["internal_divergence"] = {"qualified": True, "status": "VERIFIED_NATIVE_STROKE_DIVERGENCE"}
    assert l0_recommendation_candidates({"recommendations": [event]}, symbol="sh.600000", name="test") == []


def test_authoritative_internal_trend_proof_requires_bound_bundle(monkeypatch):
    event, atoms, payload, rows, _ = _source(monkeypatch)
    proof = gate.verify_terminal_internal_divergence(
        event=event,
        source_atoms=atoms,
        rust_payload=payload,
        klines=rows,
        authoritative_bundle={},
    )
    assert proof["qualified"] is False
    assert proof["strict_lower_level_trend_claimed"] is False
    assert proof["strict_internal_structure_verified"] is False
    assert proof["reasons"] == ["internal_authoritative_bundle_missing"]
    assert gate.strict_internal_proof_verified(proof) is False


def test_projection_gate_requires_new_bound_proof_and_revision():
    trend = {
        "schema_version": "a_share_l0_internal_trend_proof_v1",
        "rule": "parent_bound_native_internal_trend_v1",
        "qualified": True,
        "proof_revision": "trend-revision",
        "native_end": {"confirmed": True},
    }
    material = {
        "schema_version": gate.PROOF_SCHEMA,
        "rule": gate.RULE,
        "qualified": True,
        "status": "VERIFIED_INTERNAL_TREND_DIVERGENCE",
        "internal_trend_proof_revision": "trend-revision",
        "native_end_confirmed": True,
    }
    proof = {
        **material,
        "strict_internal_structure_verified": True,
        "strict_lower_level_trend_claimed": True,
        "internal_trend_proof": trend,
        "verification_material": material,
        "proof_revision": canonical_revision(material),
    }
    assert gate.strict_internal_proof_verified(proof) is True
    proof["proof_revision"] = "legacy-qualified-flag"
    assert gate.strict_internal_proof_verified(proof) is False


def test_retained_feature_element_binds_historical_prefix_without_backdating():
    rows = [
        {"time": f"2026-10-19 09:{35 + 5*i:02d}:00", "high": 10-i, "low": 9-i}
        for i in range(5)
    ]
    stroke = {
        "idx": 39, "direction": "down", "begin_bar_idx": 0, "end_bar_idx": 4,
        "p1": 10, "p2": 5, "is_sure": True, "is_virtual": False,
    }
    element = {
        "start_index": 39, "end_index": 39, "time_begin": 0, "time_end": 2,
        "high": 10, "low": 7,
    }
    assert native_end._feature_element_binding_reason(
        element, lane_direction="up", stroke_ids=[39], last_evidence_stroke_idx=39,
        by_id={39: stroke}, rows=rows) is None
    assert native_end._feature_element_binding_reason(
        {**element, "low": 6.9}, lane_direction="up", stroke_ids=[39],
        last_evidence_stroke_idx=39, by_id={39: stroke}, rows=rows,
    ) == "native_end_feature_element_price_binding_invalid"
    assert native_end._feature_element_binding_reason(
        {**element, "time_end": 5}, lane_direction="up", stroke_ids=[39],
        last_evidence_stroke_idx=39, by_id={39: stroke}, rows=rows,
    ) == "native_end_feature_element_time_range_invalid"
    adverse = {**stroke, "p2": 8}
    assert native_end._feature_element_binding_reason(
        element, lane_direction="up", stroke_ids=[39], last_evidence_stroke_idx=39,
        by_id={39: adverse}, rows=rows,
    ) == "native_end_feature_retained_extension_not_favorable"
