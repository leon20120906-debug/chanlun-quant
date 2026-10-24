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

from a_share_scanner import fractal_bsp, internal_trend_proof


def _stamp(index: int) -> str:
    start = datetime(2026, 10, 20, 9, 35)
    return (start + timedelta(minutes=5 * index)).strftime("%Y-%m-%d %H:%M:%S")


def _rows(count: int = 8) -> list[dict]:
    result = []
    for idx in range(count):
        result.append({
            "time": _stamp(idx), "closed_at": _stamp(idx),
            "open": 10.0, "high": 12.0, "low": 8.0,
            "close": 10.0, "volume": 100,
        })
    return result


def _derive_fixture(direction: str) -> tuple[dict, dict, list[dict]]:
    rows = _rows(3)
    down = direction == "down"
    p1, p2 = (12.0, 8.0) if down else (8.0, 12.0)
    atom = {
        "idx": 1, "direction": direction, "t1": rows[0]["time"],
        "t2": rows[1]["time"], "p1": p1, "p2": p2,
        "low": 8.0, "high": 12.0, "is_sure": False,
        "source_root_l0_segment_indices": [1], "begin_idx": 0, "end_idx": 1,
    }
    unit = {
        "final_unit_id": 7, "completion_state": "forming",
        "unit_type": "boundary_pending", "is_sure": False,
        "boundary_pending_side": "suffix", "forming_kind": "raw_pending",
        "unresolved_reason": "rightmost_walk_still_forming",
        "direction": direction, "segment_indices": [1],
    }
    bundle = {
        "analysis_report": {"levels": [{"level": "L0", "payload": {
            "rule_version": fractal_bsp.RULE_VERSION,
            "segments": [atom], "final_units": [unit],
        }}]},
    }
    native = {
        "idx": 11, "direction": direction, "t1": rows[0]["time"],
        "t2": rows[1]["time"], "p1": p1, "p2": p2,
        "begin_bar_idx": 0, "end_bar_idx": 1,
        "constituent_stroke_indices": [1, 2, 3, 4, 5], "is_sure": False,
    }
    raw = {**atom, "idx": 0}
    rust = {"segments": [raw], "terminal_source": {
        "as_of_bar_time": rows[-1]["time"], "segments": [native],
        "strokes": [], "fractals": [],
    }}
    return bundle, rust, rows


def _proofs(direction: str) -> tuple[dict, dict]:
    price = 8.0 if direction == "down" else 12.0
    endpoint = {"time": _stamp(1), "price": price}
    outer_indices = [-5, -4, -3, -2, -1, 0, 1]
    outer_a = {
        "direction": direction, "t1": _stamp(-6), "t2": _stamp(-5),
        "p1": 12.0 if direction == "down" else 8.0,
        "p2": 9.0 if direction == "down" else 11.0,
        "low": 9.0 if direction == "down" else 8.0,
        "high": 12.0 if direction == "down" else 11.0,
        "source_atomic_segment_indices": [1],
    }
    outer_c = {
        "direction": direction, "t1": _stamp(0), "t2": _stamp(1),
        "p1": 11.0 if direction == "down" else 9.0, "p2": price,
        "low": 8.0 if direction == "down" else 9.0,
        "high": 11.0 if direction == "down" else 12.0,
        "source_atomic_segment_indices": [7],
    }
    previous_center = {"core_segment_indices": [1, 2, 3],
                       "segment_indices": [1, 2, 3],
                       "zd": 10.5 if direction == "down" else 8.5,
                       "zg": 11.0 if direction == "down" else 9.0,
                       "dd": 10.0 if direction == "down" else 8.0,
                       "gg": 11.5 if direction == "down" else 9.5}
    current_center = {"core_segment_indices": [4, 5, 6],
                      "segment_indices": [4, 5, 6],
                      "zd": 9.0 if direction == "down" else 10.0,
                      "zg": 9.5 if direction == "down" else 10.5,
                      "dd": 8.5 if direction == "down" else 9.5,
                      "gg": 10.0 if direction == "down" else 11.0}
    clean_role = {
        "valid": True, "walk_direction": direction, "segment_count": 7,
        "segment_roles": [], "centers": [previous_center, current_center],
        "protected_structure_violations": [], "hard_structure_violations": [],
        "candidate_selection": {"selected_interpretation_hard_clean": True},
    }
    outer_macd = {
        "available": True, "strict_macd_divergence": True,
        "macd_area_shrink": True, "histogram_area_shrink": True,
        "strength_method": "completed_leg_directional_macd_area_proxy",
    }
    outer = {
        "schema_version": fractal_bsp.OUTER_PROOF_SCHEMA,
        "rule": "authoritative_l0_current_front_complete_A_C_v1",
        "verified": True, "direction": direction,
        "front_segment_indices": outer_indices,
        "terminal_atom_idx": 1,
        "owner_unit": {"final_unit_id": 7},
        "centers": [previous_center, current_center],
        "complete_A": outer_a, "complete_C": outer_c,
        "complete_A_C_macd": outer_macd, "macd_revision": "macd-v1",
        "macd_method": "completed_leg_directional_macd_area_proxy",
        "directional_endpoint_extreme": {
            "source_segment_indices": [-5, -3, -1, 1],
            "endpoint_prices": ([11.0, 10.0, 9.0, 8.0] if direction == "down"
                                else [9.0, 10.0, 11.0, 12.0]),
            "selected_price": price, "comparison": "min" if direction == "down" else "max",
        },
        "current_center_extreme_gate": {
            "boundary_name": "dd" if direction == "down" else "gg",
            "boundary_price": current_center["dd" if direction == "down" else "gg"],
            "selected_price": price, "operator": "<" if direction == "down" else ">",
        },
        "role_evidence": clean_role,
        "full_front_candidate": {
            "direction": direction,
            "segment_indices": outer_indices,
            "hard_structure_violations": [], "protected_structure_violations": [],
        },
        "endpoint": endpoint,
    }
    fractal_type = "bottom" if direction == "down" else "top"
    internal = {
        "schema_version": internal_trend_proof.FRONT_PROOF_SCHEMA,
        "rule": internal_trend_proof.FRONT_PROOF_RULE,
        "verified": True, "qualified": True, "direction": direction,
        "root_l0_segment_index": 1, "native_parent_segment_idx": 11,
        "native_origin": {"begin_bar_idx": 0, "t1": _stamp(-4),
                          "p1": 12.0 if direction == "down" else 8.0,
                          "direction": direction},
        "native_constituent_stroke_indices": [1, 2, 3, 4, 5],
        "local_native_stroke_positions": [1, 2, 3, 4, 5],
        "centers": [
            {**previous_center, "core_segment_indices": [1, 2, 3],
             "segment_indices": [1, 2, 3]},
            {**current_center, "core_segment_indices": [3, 4, 5],
             "segment_indices": [3, 4, 5]},
        ],
        "complete_A": {**outer_a, "t1": _stamp(-4), "t2": _stamp(-3),
                       "source_atomic_segment_indices": [1]},
        "complete_C": {**outer_c, "source_atomic_segment_indices": [5]},
        "complete_A_local_positions": [1], "complete_C_local_positions": [5],
        "complete_A_C_macd": {"available": True, "strict_macd_divergence": True},
        "macd_revision": "macd-v1", "macd_method": "strict_segment_macd_divergence",
        "role_evidence": {**clean_role, "segment_count": 5},
        "full_front_candidate": {
            "direction": direction, "segment_indices": [1, 2, 3, 4, 5],
            "hard_structure_violations": [], "protected_structure_violations": [],
        },
        "endpoint": endpoint,
        "endpoint_fractal": {
            "type": fractal_type, "confirmed": True, "fractal_idx": 9,
            "middle_raw_end_bar_idx": 1, "formed_at_bar_idx": 2,
            "right_raw_end_bar_idx": 2, "formed_at_time": _stamp(2),
            "evidence_time": _stamp(2),
        },
    }
    outer["proof_revision"] = fractal_bsp._outer_proof_revision(outer)
    internal["proof_revision"] = internal_trend_proof.internal_front_proof_revision(
        internal)
    return outer, internal


@pytest.mark.parametrize(
    ("direction", "code", "side"),
    [("down", "1B", "buy"), ("up", "1S", "sell")],
)
def test_three_layers_emit_formal_buy_and_sell(
    monkeypatch: pytest.MonkeyPatch, direction: str, code: str, side: str,
) -> None:
    bundle, rust, rows = _derive_fixture(direction)
    outer, internal = _proofs(direction)
    monkeypatch.setattr(fractal_bsp, "_outer_front_proof", lambda **_kwargs: outer)
    monkeypatch.setattr(
        fractal_bsp, "verify_parent_bound_internal_front", lambda **_kwargs: internal)

    payload = fractal_bsp.derive_fractal_bsp_events(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="300001.SZ", base_level="5M")

    assert len(payload["events"]) == 1
    event = payload["events"][0]
    assert (event["bsp_code"], event["side"]) == (code, side)
    assert event["formal_bsp"] is True
    assert event["formal_completion"] is False
    assert event["execution_claimed"] is False
    assert event["signal_kind"] == "divergence_fractal"
    assert event["fractal_confirmation_time"] == _stamp(2)
    assert fractal_bsp.fractal_signal_verified(event) is True
    tampered = {**event, "signal_evidence": {
        **event["signal_evidence"],
        "fractal": {**event["signal_evidence"]["fractal"], "formed_at_bar_idx": 1},
    }}
    assert fractal_bsp.fractal_signal_verified(tampered) is False


def test_missing_any_layer_or_wrong_owner_binding_emits_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rust, rows = _derive_fixture("down")
    outer, internal = _proofs("down")
    monkeypatch.setattr(fractal_bsp, "_outer_front_proof", lambda **_kwargs: {
        **outer, "verified": False, "reasons": ["outer_complete_A_C_not_divergent"]})
    monkeypatch.setattr(
        fractal_bsp, "verify_parent_bound_internal_front", lambda **_kwargs: internal)
    missing = fractal_bsp.derive_fractal_bsp_events(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="300001.SZ", base_level="5M")
    assert missing["events"] == []

    monkeypatch.setattr(fractal_bsp, "_outer_front_proof", lambda **_kwargs: outer)
    monkeypatch.setattr(
        fractal_bsp, "verify_parent_bound_internal_front", lambda **_kwargs: {
            **internal, "verified": False, "qualified": False,
            "reasons": ["internal_front_complete_A_C_not_divergent"],
        })
    missing_internal = fractal_bsp.derive_fractal_bsp_events(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="300001.SZ", base_level="5M")
    assert missing_internal["events"] == []

    wrong = {**rust, "segments": [{**rust["segments"][0], "p2": 7.5}]}
    monkeypatch.setattr(
        fractal_bsp, "verify_parent_bound_internal_front", lambda **_kwargs: internal)
    mismatched = fractal_bsp.derive_fractal_bsp_events(
        bundle=bundle, rust_payload=wrong, klines=rows,
        symbol="300001.SZ", base_level="5M")
    assert mismatched["events"] == []
    assert "native_raw_root_binding_invalid" in mismatched["diagnostics"]["rejections"]

    missing_rule, rust, rows = _derive_fixture("down")
    del missing_rule["analysis_report"]["levels"][0]["payload"]["rule_version"]
    strict_rule = fractal_bsp.derive_fractal_bsp_events(
        bundle=missing_rule, rust_payload=rust, klines=rows,
        symbol="300001.SZ", base_level="5M")
    assert strict_rule["events"] == []
    assert strict_rule["diagnostics"]["rejections"] == ["authoritative_rule_mismatch"]


def test_projection_guard_rejects_tampered_macd_role_and_stale_proof_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rust, rows = _derive_fixture("down")
    outer, internal = _proofs("down")
    monkeypatch.setattr(fractal_bsp, "_outer_front_proof", lambda **_kwargs: outer)
    monkeypatch.setattr(
        fractal_bsp, "verify_parent_bound_internal_front", lambda **_kwargs: internal)
    payload = fractal_bsp.derive_fractal_bsp_events(
        bundle=bundle, rust_payload=rust, klines=rows,
        symbol="300001.SZ", base_level="5M")
    event = payload["events"][0]

    tampered_events = []
    outer_macd = deepcopy(event)
    outer_macd["signal_evidence"]["outer"]["complete_A_C_macd"][
        "strict_macd_divergence"] = False
    tampered_events.append(outer_macd)
    internal_macd = deepcopy(event)
    internal_macd["signal_evidence"]["internal"]["complete_A_C_macd"][
        "strict_macd_divergence"] = False
    tampered_events.append(internal_macd)
    outer_role = deepcopy(event)
    outer_role["signal_evidence"]["outer"]["role_evidence"][
        "protected_structure_violations"] = ["forged_conflict"]
    tampered_events.append(outer_role)
    internal_role = deepcopy(event)
    internal_role["signal_evidence"]["internal"]["role_evidence"][
        "protected_structure_violations"] = ["forged_conflict"]
    tampered_events.append(internal_role)
    outer_third_bsp = deepcopy(event)
    outer_third_bsp["signal_evidence"]["outer"]["full_front_candidate"][
        "third_bsp_return_events"] = [{"forged": True}]
    tampered_events.append(outer_third_bsp)
    internal_third_bsp = deepcopy(event)
    internal_third_bsp["signal_evidence"]["internal"]["full_front_candidate"][
        "third_bsp_boundary_violations"] = ["forged_conflict"]
    tampered_events.append(internal_third_bsp)
    stale_summary = deepcopy(event)
    stale_summary["signal_evidence"]["outer"]["complete_A"]["low"] = 9.25
    tampered_events.append(stale_summary)

    for tampered in tampered_events:
        tampered["signal_evidence"]["evidence_revision"] = (
            fractal_bsp._evidence_revision(tampered["signal_evidence"]))
        assert fractal_bsp.fractal_signal_verified(tampered) is False


def test_fictitious_internal_third_stroke_is_rejected_before_structure_claim() -> None:
    rows = _rows(8)
    directions = ["down", "up", "down", "up", "down"]
    points = [(12.0, 8.0), (8.0, 12.0), (12.0, 8.0), (8.0, 12.0), (12.0, 8.0)]
    strokes = []
    for idx, (direction, (p1, p2)) in enumerate(zip(directions, points), 1):
        stroke = {
            "idx": idx, "direction": direction, "t1": rows[idx - 1]["time"],
            "t2": rows[idx]["time"], "p1": p1, "p2": p2,
            "begin_bar_idx": idx - 1, "end_bar_idx": idx,
            "end_klc_idx": idx, "is_sure": idx < 5, "is_virtual": False,
        }
        strokes.append(stroke)
    strokes[2]["t2"] = _stamp(99)
    native = {
        "idx": 1, "direction": "down", "t1": rows[0]["time"],
        "t2": rows[5]["time"], "p1": 12.0, "p2": 8.0,
        "begin_bar_idx": 0, "end_bar_idx": 5,
        "constituent_stroke_indices": [1, 2, 3, 4, 5], "is_sure": False,
    }
    raw = {
        "idx": 0, "direction": "down", "t1": native["t1"], "t2": native["t2"],
        "p1": 12.0, "p2": 8.0, "begin_idx": 0, "end_idx": 5,
        "is_sure": False,
    }
    atom = {
        **raw, "idx": 1, "low": 8.0, "high": 12.0,
        "source_root_l0_segment_indices": [1],
    }
    rust = {"segments": [raw], "terminal_source": {
        "as_of_bar_time": rows[-1]["time"], "segments": [native],
        "strokes": strokes, "fractals": [],
    }}

    proof = internal_trend_proof.verify_parent_bound_internal_front(
        direction="down", root_l0_segment_index=1, source_atom=atom,
        rust_payload=rust, klines=rows)

    assert proof["verified"] is False
    assert proof["reasons"] == ["internal_front_stroke_bar_time_mismatch"]
    assert proof["source_is_sure_rewritten"] is False
