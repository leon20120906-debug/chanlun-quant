from __future__ import annotations

from copy import deepcopy

import pytest

from test_stock_internal_preconfirmation import _fixture
from a_share import run_daily_once as daily
from a_share_scanner import buy_chart_report, buy_notification_policy, fractal_bsp, l0_predictions


def _event(monkeypatch, *, confirmed_fractal: bool) -> dict:
    atom, rust, rows = _fixture(monkeypatch)
    if confirmed_fractal:
        rust["terminal_source"]["fractals"] = [{
            "idx": 5, "type": "bottom", "confirmed": True,
            "formed_at_bar_idx": 6, "right": {"raw_end_bar_idx": 6},
            "middle": {"low": 8.0},
        }]
    structure = {
        "schema_version": fractal_bsp.OUTER_PROOF_SCHEMA,
        "rule": "authoritative_l0_current_front_complete_A_C_v1",
        "verified": True, "direction": "down", "terminal_atom_idx": 1,
        "movement_complete_required": False, "formal_completion": False,
        "endpoint": {"time": atom["t2"], "price": atom["p2"]},
        "source_anchor": {"segment_idx": 1, "t1": atom["t1"], "p1": atom["p1"]},
        "proof_revision": "controlled-outer-proof",
    }
    # This test isolates the notification boundary; internal proof construction
    # and both validators remain real, using the adjacent controlled fixture.
    monkeypatch.setattr(fractal_bsp, "_outer_proof_verified", lambda *_args, **_kwargs: True)
    event, ended, rejection = l0_predictions._candidate(
        family="first", structure=structure, report={"segments": [atom]},
        rust_payload=rust, rows=rows, symbol="sz.000001", base_level="5M",
        max_age_bars=48, formal_signals=[], observed_at=rows[-1]["time"], previous={},
    )
    assert rejection is None and ended is None and event
    assert l0_predictions.prediction_event_verified(event)
    return event


@pytest.mark.parametrize("confirmed_fractal", [False, True])
def test_body_and_chart_share_only_confirmed_or_near_buys(monkeypatch, confirmed_fractal):
    near = _event(monkeypatch, confirmed_fractal=confirmed_fractal)
    assert buy_notification_policy.near_confirmation_buy_verified(near)
    assert near["formal_bsp"] is False and near["signal_confirmed"] is False
    expected_stage = "FORMAL_REGISTRATION_PENDING" if confirmed_fractal else "ENDPOINT_FRACTAL_PENDING"
    assert near["prediction_readiness"] == expected_stage

    early = deepcopy(near)
    early.update(symbol="sz.000002", prediction_readiness="INTERNAL_TERMINATION_PENDING")
    early["internal_termination_verified"] = False
    early["internal_termination_proof"] = {"verified": False, "reasons": ["internal_front_two_separated_centers_missing"]}
    early["missing_confirmation"] = ["internal_front_two_separated_centers_missing"]
    early["evidence_hash"] = l0_predictions.canonical_revision(l0_predictions._prediction_evidence_payload(early))
    assert l0_predictions.prediction_event_verified(early)
    formal = {"symbol": "sz.000003", "bsp_code": "3B", "side": "buy"}
    sell = {"symbol": "sh.600000", "bsp_code": "3S", "side": "sell"}
    original = [deepcopy(near), deepcopy(early)]
    message = daily.build_six_class_message(
        trade_date="2026-11-17", predictions=[near, early], formal_signals=[formal, sell], summary={},
    )
    assert near["symbol"] in message and formal["symbol"] in message
    assert early["symbol"] not in message and sell["symbol"] not in message
    assert "[1B] 临近确认 1｜正式 0" in message
    assert "待正式登记" in message if confirmed_fractal else "待底分型确认" in message
    scan = {
        "prediction_signals": [near, early], "formal_signals": [formal, sell],
        "results": [{"symbol": symbol, "ok": True} for symbol in [near["symbol"], early["symbol"], formal["symbol"]]],
    }
    chart = buy_chart_report._report_payload(scan, "2026-11-17")
    assert {stock["symbol"] for stock in chart["symbols"]} == {near["symbol"], formal["symbol"]}
    assert chart["notification_policy"] == buy_notification_policy.NOTIFICATION_POLICY
    assert scan["prediction_signals"] == original

    forged = deepcopy(early)
    forged["prediction_readiness"] = "ENDPOINT_FRACTAL_PENDING"
    forged["missing_confirmation"] = ["internal_front_terminal_fractal_missing"]
    forged["evidence_hash"] = l0_predictions.canonical_revision(l0_predictions._prediction_evidence_payload(forged))
    assert not buy_notification_policy.near_confirmation_buy_verified(forged)
    wrong_endpoint = deepcopy(near)
    wrong_endpoint["internal_termination_proof"]["root_l0_segment_index"] = 2
    assert not buy_notification_policy.near_confirmation_buy_verified(wrong_endpoint)
