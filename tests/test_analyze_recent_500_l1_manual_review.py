from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


SCRIPT = (
    Path(__file__).parents[1]
    / "scripts"
    / "analyze_recent_500_l1_manual_review.py"
)
SPEC = importlib.util.spec_from_file_location("analyze_recent_500_l1_manual_review", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _payload() -> dict:
    return {
        "schema_version": "recent500_l1_manual_review_v2",
        "reviewer": "manual-a",
        "source": {
            "symbol": "XAUUSD",
            "base_level": "1M",
            "root_max": 5483,
            "events": ["formal-1:r1", "formal-2:r2"],
        },
        "verdicts": [
            {"event_id": "formal-1", "verdict": "match", "note": ""},
            {"event_id": "formal-2", "verdict": "wrong_time", "note": "late"},
        ],
        "missed_points_raw": (
            "2026-07-01 01:00, 4000, 2B\n"
            "2026-07-02 02:00, 4100, 3S\n"
        ),
    }


def test_reports_formal_errors_and_missed_points() -> None:
    report = MODULE.analyze(_payload())

    assert report["status"] == "complete"
    assert report["counts"] == {
        "machine_events": 2,
        "formal_events": 2,
        "reviewed": 2,
        "match": 1,
        "wrong_type": 0,
        "false_positive": 0,
        "wrong_time": 1,
        "future_function": 0,
        "false_negative": 2,
    }
    assert report["position_agreement"]["precision"] == 0.5
    assert report["position_agreement"]["recall"] == 0.333333
    assert report["exact_type_agreement"]["precision"] == 0.5
    assert report["by_layer"] == {"formal": {"match": 1, "wrong_time": 1}}
    assert len(report["missed_points"]) == 2


@pytest.mark.parametrize("verdict", ["", "uncertain", "unknown"])
def test_fails_closed_when_any_row_is_not_decided(verdict: str) -> None:
    payload = _payload()
    payload["verdicts"][0]["verdict"] = verdict

    with pytest.raises(ValueError, match="incomplete"):
        MODULE.analyze(payload)
