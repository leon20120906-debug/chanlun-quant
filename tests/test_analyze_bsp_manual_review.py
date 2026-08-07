from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[1] / "scripts" / "analyze_bsp_manual_review.py"
SPEC = importlib.util.spec_from_file_location("analyze_bsp_manual_review", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _payload() -> dict:
    return {
        "schema_version": "chan_bsp_manual_review_v1",
        "source": {
            "symbol": "XAUUSD",
            "base_level": "1M",
            "as_of_root_l0_idx": 10,
            "snapshot_revision": "snapshot-1",
            "manifest_revision": "manifest-1",
            "generation_revision": "generation-1",
            "rules_revision": "rules-1",
        },
        "machine_events": [
            {
                "event_id": "event-1",
                "event_revision": "revision-1",
                "machine_bsp_code": "3B",
                "machine_confirmed": False,
                "structure_verdict": "match",
                "manual_bsp_code": "3B",
                "manual_structure_time": "2026-01-01 00:00:00",
                "manual_structure_price": 100.0,
                "confirmation_verdict": "match",
            },
            {
                "event_id": "event-2",
                "event_revision": "revision-2",
                "machine_bsp_code": "3S",
                "machine_confirmed": True,
                "machine_confirmation_time": "2026-01-01 00:03:00",
                "machine_confirmation_root": 9,
                "machine_confirmation_price": 103.0,
                "structure_verdict": "wrong_type",
                "manual_bsp_code": "2S",
                "manual_structure_time": "2026-01-01 00:01:00",
                "manual_structure_price": 101.0,
                "confirmation_verdict": "wrong_location",
                "manual_confirmation_time": "2026-01-01 00:02:00",
                "manual_confirmation_root": 8,
                "manual_confirmation_price": 102.0,
            },
            {
                "event_id": "event-3",
                "event_revision": "revision-3",
                "machine_bsp_code": "1B",
                "machine_confirmed": False,
                "structure_verdict": "false_positive",
                "manual_bsp_code": "NOT_BSP",
                "confirmation_verdict": "not_applicable",
            },
        ],
        "missed_events": [
            {"manual_bsp_code": "2B", "manual_event_time": "2026-01-01 00:00:00"}
        ],
    }


def test_agreement_metrics_separate_position_from_exact_type() -> None:
    report = MODULE.analyze_review(_payload())

    assert report["status"] == "COMPLETE"
    assert report["position_agreement"] == {
        "tp": 2,
        "fp": 1,
        "fn": 1,
        "precision": 0.666667,
        "recall": 0.666667,
    }
    assert report["exact_type_agreement"]["tp"] == 1
    assert report["exact_type_agreement"]["wrong_type"] == 1
    assert report["exact_type_agreement"]["precision"] == 0.333333
    assert report["confirmation_agreement"]["agreement_rate"] == 0.5


def test_incomplete_review_fails_closed() -> None:
    payload = _payload()
    payload["machine_events"][0]["structure_verdict"] = ""

    with pytest.raises(ValueError, match="incomplete"):
        MODULE.analyze_review(payload)

    assert MODULE.analyze_review(payload, allow_incomplete=True)["status"] == "INCOMPLETE"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("structure_verdict", "uncertain"),
        ("confirmation_verdict", "uncertain"),
        ("manual_bsp_code", "1S"),
    ],
)
def test_uncertain_or_contradictory_annotations_never_complete(field: str, value: str) -> None:
    payload = _payload()
    payload["machine_events"][0][field] = value

    with pytest.raises(ValueError, match="incomplete"):
        MODULE.analyze_review(payload)

    report = MODULE.analyze_review(payload, allow_incomplete=True)
    assert report["status"] == "INCOMPLETE"
    assert report["counts"]["validation_errors"]


@pytest.mark.parametrize("case", ["pending_should_not", "confirmed_should_confirm", "same_location"])
def test_confirmation_state_matrix_fails_closed(case: str) -> None:
    payload = _payload()
    if case == "pending_should_not":
        payload["machine_events"][0]["confirmation_verdict"] = "should_not_confirm"
    elif case == "confirmed_should_confirm":
        payload["machine_events"][1]["confirmation_verdict"] = "should_confirm"
    else:
        row = payload["machine_events"][1]
        row["manual_confirmation_time"] = row["machine_confirmation_time"]
        row["manual_confirmation_root"] = row["machine_confirmation_root"]
        row["manual_confirmation_price"] = row["machine_confirmation_price"]

    with pytest.raises(ValueError, match="incomplete"):
        MODULE.analyze_review(payload)

    assert MODULE.analyze_review(payload, allow_incomplete=True)["status"] == "INCOMPLETE"
