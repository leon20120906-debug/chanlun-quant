from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner import internal_trend_proof as proof_module  # noqa: E402
from a_share_scanner.l1_daily_signals import assess_l1_confirmation  # noqa: E402
from chan_bsp.events import bsp_event_revision, source_fingerprint  # noqa: E402
from test_stock_internal_preconfirmation import _fixture as internal_fixture  # noqa: E402


def _mirror_price(value: float) -> float:
    return 20.0 - float(value)


def _mirror_source(rust_payload: dict, atom: dict, rows: list[dict]) -> None:
    for row in rows:
        value = _mirror_price(row["close"])
        row.update(open=value, high=value, low=value, close=value)
    for row in [atom, *rust_payload["segments"],
                *rust_payload["terminal_source"]["segments"],
                *rust_payload["terminal_source"]["strokes"]]:
        row["p1"], row["p2"] = _mirror_price(row["p1"]), _mirror_price(row["p2"])
        row["direction"] = "up" if row["direction"] == "down" else "down"
        if "low" in row:
            row["low"], row["high"] = min(row["p1"], row["p2"]), max(row["p1"], row["p2"])


def _case(monkeypatch: pytest.MonkeyPatch, *, side: str) -> tuple[dict, dict, dict, list[dict]]:
    atom, rust_payload, rows = internal_fixture(monkeypatch)
    direction = "down" if side == "buy" else "up"
    code = "1B" if side == "buy" else "1S"
    if side == "sell":
        _mirror_source(rust_payload, atom, rows)

        class UpRoleContext:
            def __init__(self, _rows: object) -> None:
                pass

            def select_role_interpretation(self, *_args: object, **_kwargs: object) -> dict:
                return {
                    "valid": True, "walk_direction": "up", "segment_count": 5,
                    "segment_roles": [], "protected_structure_violations": [],
                    "hard_structure_violations": [],
                    "candidate_selection": {"selected_interpretation_hard_clean": True},
                }

        monkeypatch.setattr(proof_module, "L0ThirdBspContext", UpRoleContext)
        monkeypatch.setattr(proof_module, "role_centers", lambda _unit: [
            {"center_id": 1, "start_seg_idx": 2, "end_seg_idx": 2,
             "segment_indices": [2], "zd": 9.0, "zg": 10.0},
            {"center_id": 2, "start_seg_idx": 4, "end_seg_idx": 4,
             "segment_indices": [4], "zd": 10.5, "zg": 11.5},
        ])
    endpoint_key = "low" if side == "buy" else "high"
    endpoint_type = "bottom" if side == "buy" else "top"
    terminal_stroke = rust_payload["terminal_source"]["strokes"][-1]
    rust_payload["terminal_source"]["fractals"] = [{
        "idx": terminal_stroke["end_klc_idx"],
        "type": endpoint_type,
        "confirmed": True,
        "formed_at_bar_idx": 6,
        "middle": {endpoint_key: atom["p2"]},
        "right": {"raw_end_bar_idx": 6},
    }]
    atom["is_sure"] = True
    l1 = {**atom, "idx": 7, "is_sure": True}
    bundle = {
        "levels": {"L0": {"segments": [atom]}, "L1": {"segments": [l1]}},
        "centers_by_level": {"L1": []},
    }
    event = {
        "schema_version": "chan_bsp_event_v1",
        "event_id": f"shared-{code.lower()}",
        "event_revision": "",
        "symbol": "TEST",
        "base_level": "1M",
        "target_level": "L1",
        "locator_level": "L0",
        "bsp_family": "first",
        "bsp_code": code,
        "side": side,
        "analysis_state": "TRIGGERED",
        "formal_bsp": True,
        "event_time": atom["t2"],
        "event_price": atom["p2"],
        "critical_leg": {
            "segment_idx": 7,
            "direction": direction,
            "root_l0_segment_indices": [1],
            "source_fingerprint": source_fingerprint([atom]),
        },
        "structure_evidence": {"status": "MORPHOLOGY_CONFIRMED"},
        "locator_confirmation": {
            "status": "CONFIRMED",
            "critical_parent_root_l0_indices": [1],
            "terminal_leg_segment_idx": 1,
            "nested_divergence_evidence": [{
                "divergence": {"strict_macd_divergence": True},
            }],
        },
        "trigger": {"status": "TRIGGERED", "triggered_at": atom["t2"]},
        "freshness": {"fresh": True},
        "actionability": {"status": "LOCAL_AUDIT_ONLY"},
    }
    event["event_revision"] = bsp_event_revision(event)
    return event, bundle, rust_payload, rows


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_shared_l1_confirmation_proves_buy_and_sell_through_real_internal_front(
    monkeypatch: pytest.MonkeyPatch, side: str,
) -> None:
    event, bundle, rust_payload, rows = _case(monkeypatch, side=side)

    result = assess_l1_confirmation(event, bundle, rust_payload, rows)

    assert result["status"] == "formal"
    assert result["proof"]["direction"] == ("down" if side == "buy" else "up")
    assert result["confirmation"]["confirmation_time"] == rows[-1]["time"]


def test_shared_l1_confirmation_rejects_side_code_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event, bundle, rust_payload, rows = _case(monkeypatch, side="buy")
    event["side"] = "sell"
    event["event_revision"] = bsp_event_revision(event)

    result = assess_l1_confirmation(event, bundle, rust_payload, rows)

    assert result == {
        "status": "rejected",
        "reason": "l1_code_side_family_mismatch",
        "proof": None,
        "confirmation": None,
    }


def test_shared_l1_confirmation_marks_only_missing_endpoint_fractal_as_near(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event, bundle, rust_payload, rows = _case(monkeypatch, side="buy")
    rust_payload["terminal_source"]["fractals"] = []

    result = assess_l1_confirmation(event, bundle, rust_payload, rows)

    assert result["status"] == "near"
    assert result["reason"] == "internal_front_terminal_fractal_missing"
    assert result["confirmation"] is None
