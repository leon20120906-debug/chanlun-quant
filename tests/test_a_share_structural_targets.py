from __future__ import annotations

from copy import deepcopy

import pytest

from a_share_scanner import fractal_bsp, l0_predictions
from a_share_scanner.structural_targets import (
    attach_structural_target,
    attached_structural_target_verified,
    derive_structural_target,
    structural_target_verified,
)


REFERENCE_TIME = "2026-11-03 15:00:00"


@pytest.fixture(autouse=True)
def _verified_source_stubs(monkeypatch):
    """Isolate target extraction/math behind the real verifier interfaces."""

    monkeypatch.setattr(
        l0_predictions,
        "prediction_event_verified",
        lambda event: event.get("_test_lane") == "prediction",
    )
    monkeypatch.setattr(
        fractal_bsp,
        "fractal_signal_verified",
        lambda event: event.get("_test_lane") == "formal",
    )


def _center(center_id, indices, *, dd, zd, zg, gg):
    return {
        "center_id": center_id,
        "core_segment_indices": indices[:3],
        "segment_indices": indices,
        "dd": dd,
        "zd": zd,
        "zg": zg,
        "gg": gg,
    }


def _event(code: str, *, lane: str = "prediction") -> dict:
    side = "buy" if code.endswith("B") else "sell"
    family = {"1": "first", "2": "second", "3": "third"}[code[0]]
    event = {
        "_test_lane": lane,
        "event_id": f"event-{code}",
        "event_revision": f"revision-{code}",
        "symbol": "sz.000001",
        "bsp_code": code,
        "bsp_family": family,
        "side": side,
        "event_time": "2026-11-03 14:30:00",
        "event_price": 8.0 if side == "buy" else 40.0,
        "current_price": 20.0 if side == "buy" else 30.0,
        "market_data_time": REFERENCE_TIME,
        "evidence_hash": f"unchanged-{code}",
    }
    if family == "first":
        final_center = _center(
            "actual-final", [11, 12, 13], dd=22.0, zd=24.0, zg=26.0, gg=28.0
        )
        proof = {
            "proof_revision": f"proof-{code}",
            "front_segment_indices": list(range(1, 14)),
            "centers": [
                _center("later-by-id-only", [1, 2, 3], dd=20.5, zd=21.0, zg=21.5, gg=29.5),
                final_center,
            ],
            "current_center_extreme_gate": {
                "center_id": final_center["center_id"],
                "boundary_name": "dd" if side == "buy" else "gg",
                "boundary_price": final_center["dd" if side == "buy" else "gg"],
                "operator": "<" if side == "buy" else ">",
            },
        }
    else:
        is_buy = side == "buy"
        proof = {
            "proof_revision": f"proof-{code}",
            "structure": {
                "departure_leg": {
                    "segment_idx": 34,
                    "root_l0_segment_indices": [34],
                    "direction": "up" if is_buy else "down",
                    "t1": "2026-11-01 10:00:00",
                    "t2": "2026-11-02 14:30:00",
                    "p1": 10.0 if is_buy else 20.0,
                    "p2": 25.0 if is_buy else 15.0,
                    "low": 10.0 if is_buy else 15.0,
                    "high": 25.0 if is_buy else 20.0,
                    "is_sure": True,
                }
            },
        }
    if lane == "prediction":
        event["structure_proof"] = proof
        event["signal_kind"] = "bsp_prediction"
    else:
        event["signal_kind"] = "divergence_fractal"
        event["confirmation_time"] = "2026-11-03 14:50:00"
        event["fractal_confirmation_time"] = "2026-11-03 14:45:00"
        event["signal_evidence"] = {
            "outer" if family == "first" else "structure": proof
        }
    return event


@pytest.mark.parametrize(
    ("code", "lane", "reference_price", "target_price", "space", "field", "direction"),
    [
        ("1B", "prediction", 20.0, 22.0, 10.0, "DD", "UPWARD_SPACE"),
        ("1S", "formal", 30.0, 28.0, 6.6667, "GG", "DOWNWARD_SPACE"),
        ("2B", "prediction", 20.0, 25.0, 25.0, "p2", "UPWARD_SPACE"),
        ("2S", "formal", 30.0, 15.0, 50.0, "p2", "DOWNWARD_SPACE"),
        ("3B", "prediction", 20.0, 25.0, 25.0, "p2", "UPWARD_SPACE"),
        ("3S", "formal", 30.0, 15.0, 50.0, "p2", "DOWNWARD_SPACE"),
    ],
)
def test_six_classes_use_verified_structure_and_current_price(
    code, lane, reference_price, target_price, space, field, direction
):
    source = _event(code, lane=lane)

    target = derive_structural_target(
        source, reference_price=reference_price, reference_time=REFERENCE_TIME
    )

    assert target["status"] == "AVAILABLE"
    assert target["target_price"] == target_price
    assert target["target_space_pct"] == space
    assert target["reference_price"] == reference_price
    assert target["reference_price"] != source["event_price"]
    assert target["selected_evidence"]["field"] == field
    assert target["space_direction"] == direction
    assert target["conditional_on_confirmation"] is (lane == "prediction")
    assert structural_target_verified(target, source_event=source)
    if code.startswith("1"):
        assert target["selected_evidence"]["center_id"] == "actual-final"
    else:
        assert "center_zg" not in target["selected_evidence"]
        assert "center_zd" not in target["selected_evidence"]


def test_first_buy_advances_only_within_actual_final_center():
    source = _event("1B")

    target = derive_structural_target(
        source, reference_price=23.0, reference_time=REFERENCE_TIME
    )

    assert target["target_price"] == 24.0
    assert target["selected_evidence"]["field"] == "ZD"
    assert [row["field"] for row in target["reference_candidates"]] == ["DD", "ZD", "ZG"]
    assert target["reference_candidates"][0]["passed_by_reference_price"] is True
    assert target["selected_evidence"]["center_id"] == "actual-final"


@pytest.mark.parametrize(
    ("code", "reference_price"),
    [("1B", 30.0), ("1S", 20.0), ("2B", 26.0), ("2S", 14.0)],
)
def test_no_positive_directional_space_is_unavailable(code, reference_price):
    target = derive_structural_target(
        _event(code), reference_price=reference_price, reference_time=REFERENCE_TIME
    )

    assert target["status"] == "UNAVAILABLE"
    assert target["target_price"] is None
    assert target["target_space_pct"] is None
    assert target["unavailable_reason"] == "NO_POSITIVE_DIRECTIONAL_SPACE"


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        (lambda leg: leg.__setitem__("is_sure", False), "DEPARTURE_LEG_NOT_CONFIRMED"),
        (
            lambda leg: leg.__setitem__("t2", "2026-11-04 09:30:00"),
            "DEPARTURE_LEG_AFTER_REFERENCE_TIME",
        ),
    ],
)
def test_unconfirmed_or_future_departure_is_rejected(mutation, reason):
    source = _event("3B")
    mutation(source["structure_proof"]["structure"]["departure_leg"])

    target = derive_structural_target(
        source, reference_price=20.0, reference_time=REFERENCE_TIME
    )

    assert target["status"] == "UNAVAILABLE"
    assert target["unavailable_reason"] == reason


@pytest.mark.parametrize(
    ("source", "reference_time", "reason"),
    [
        (_event("1B"), "2026-11-03 14:00:00", "REFERENCE_TIME_BEFORE_SOURCE_EVENT"),
        (_event("3B"), "2026-11-03 14:59:00", "REFERENCE_TIME_BEFORE_MARKET_DATA_TIME"),
        (
            _event("1S", lane="formal"),
            "2026-11-03 14:40:00",
            "REFERENCE_TIME_BEFORE_FORMAL_CONFIRMATION",
        ),
    ],
)
def test_reference_time_cannot_precede_market_evidence(source, reference_time, reason):
    source.pop("market_data_time", None) if source["_test_lane"] == "formal" else None

    target = derive_structural_target(
        source, reference_price=source["current_price"], reference_time=reference_time
    )

    assert target["status"] == "UNAVAILABLE"
    assert target["unavailable_reason"] == reason


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        (
            lambda proof: proof["centers"][-1].__setitem__(
                "segment_indices", [11, 13, 12]
            ),
            "FINAL_CENTER_TEMPORAL_IDENTITY_INVALID",
        ),
        (
            lambda proof: proof["centers"][-1].__setitem__(
                "segment_indices", [11, 12, 99]
            ),
            "FINAL_CENTER_FRONT_DOMAIN_INVALID",
        ),
        (
            lambda proof: proof["current_center_extreme_gate"].__setitem__(
                "center_id", "wrong-center"
            ),
            "FINAL_CENTER_GATE_MISMATCH",
        ),
    ],
)
def test_first_class_center_identity_cannot_redirect_target(mutation, reason):
    source = _event("1B")
    mutation(source["structure_proof"])

    target = derive_structural_target(
        source, reference_price=20.0, reference_time=REFERENCE_TIME
    )

    assert target["status"] == "UNAVAILABLE"
    assert target["unavailable_reason"] == reason


def test_attach_is_non_mutating_and_verification_recomputes_source_proof():
    source = _event("3B")
    original = deepcopy(source)

    attached = attach_structural_target(source)

    assert source == original
    assert "structural_target" not in source
    assert attached["evidence_hash"] == source["evidence_hash"]
    assert attached["current_price"] == attached["structural_target"]["reference_price"] == 20.0
    assert attached_structural_target_verified(attached, source_event=source)

    tampered_target = deepcopy(attached)
    tampered_target["structural_target"]["target_price"] = 99.0
    assert not attached_structural_target_verified(tampered_target, source_event=source)

    tampered_display = deepcopy(attached)
    tampered_display["current_price"] = 21.0
    assert not attached_structural_target_verified(tampered_display, source_event=source)

    tampered_source = deepcopy(source)
    tampered_source["structure_proof"]["structure"]["departure_leg"]["p2"] = 24.0
    tampered_source["structure_proof"]["structure"]["departure_leg"]["high"] = 24.0
    assert not attached_structural_target_verified(attached, source_event=tampered_source)

    mismatched = deepcopy(source)
    mismatched["event_revision"] = "different-revision"
    with pytest.raises(ValueError, match="binding mismatch"):
        attach_structural_target(source, source_event=mismatched)

    with pytest.raises(ValueError, match="current price mismatch"):
        attach_structural_target(
            source, reference_price=21.0, reference_time=REFERENCE_TIME
        )

    projected = dict(source, current_price=21.0)
    with pytest.raises(ValueError, match="current price mismatch"):
        attach_structural_target(
            projected, source_event=source, reference_price=20.0,
            reference_time=REFERENCE_TIME,
        )


def test_target_verifier_requires_real_source_price_or_explicit_reference():
    source = _event("1S", lane="formal")
    source.pop("current_price")
    source.pop("market_data_time")
    target = derive_structural_target(
        source, reference_price=30.0, reference_time=REFERENCE_TIME
    )

    assert target["status"] == "AVAILABLE"
    assert not structural_target_verified(target, source_event=source)
    assert structural_target_verified(
        target,
        source_event=source,
        reference_price=30.0,
        reference_time=REFERENCE_TIME,
    )

    priced_source = _event("1B")
    priced_target = derive_structural_target(
        priced_source, reference_price=20.0, reference_time=REFERENCE_TIME
    )
    priced_source["current_price"] = 21.0
    assert not structural_target_verified(priced_target, source_event=priced_source)


@pytest.mark.parametrize("bad_reference", [True, float("nan"), float("inf"), 0, -1])
def test_invalid_reference_prices_never_enter_financial_calculation(bad_reference):
    target = derive_structural_target(
        _event("1B"), reference_price=bad_reference, reference_time=REFERENCE_TIME
    )

    assert target["status"] == "UNAVAILABLE"
    assert target["target_price"] is None
    assert target["unavailable_reason"] == "REFERENCE_PRICE_INVALID"


@pytest.mark.parametrize("bad_p2", [True, float("nan"), float("inf"), 0, -1])
def test_invalid_departure_prices_are_rejected(bad_p2):
    source = _event("2B")
    source["structure_proof"]["structure"]["departure_leg"]["p2"] = bad_p2

    target = derive_structural_target(
        source, reference_price=20.0, reference_time=REFERENCE_TIME
    )

    assert target["status"] == "UNAVAILABLE"
    assert target["unavailable_reason"] == "DEPARTURE_LEG_PRICES_INVALID"


def test_finite_inputs_cannot_emit_infinite_space():
    source = _event("2B")
    leg = source["structure_proof"]["structure"]["departure_leg"]
    leg.update(p1=1.0, p2=1e308, low=1.0, high=1e308)

    target = derive_structural_target(
        source, reference_price=5e-324, reference_time=REFERENCE_TIME
    )

    assert target["status"] == "UNAVAILABLE"
    assert target["target_space_pct"] is None
    assert target["unavailable_reason"] == "TARGET_SPACE_NONFINITE"
