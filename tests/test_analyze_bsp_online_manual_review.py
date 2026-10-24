from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "analyze_bsp_online_manual_review.py"


def test_online_manual_review_counts_fp_fn_future_and_latency(tmp_path: Path) -> None:
    review = {
        "schema_version": "chan_bsp_online_manual_review_v1",
        "machine_events": [
            {
                "signal_id": "a",
                "bsp_code": "3B",
                "anchor_time": "2026-01-01 09:00:00",
                "first_seen_time": "2026-01-01 09:01:00",
                "evidence_complete_time": "2026-01-01 09:02:00",
                "signal_time": "2026-01-01 09:03:00",
            },
            {"signal_id": "b", "bsp_code": "3S"},
            {"event_id": "c", "bsp_code": "1B", "is_backfilled": True},
        ],
        "annotations": {
            "0": {"verdict": "match", "note": ""},
            "1": {"verdict": "false_positive", "note": ""},
            "2": {"verdict": "future_function", "note": ""},
        },
        "missed_events": [{"bsp_code": "2B", "structure_time": "2026-01-01 09:04:00"}],
    }
    path = tmp_path / "review.json"
    output = tmp_path / "analysis.json"
    path.write_text(json.dumps(review), encoding="utf-8")

    completed = subprocess.run(
        [sys.executable, str(SCRIPT), str(path), "--output", str(output)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert completed.returncode == 0, completed.stderr
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "complete"
    assert result["counts"] == {
        "machine_events": 3,
        "reviewed": 3,
        "true_positive": 1,
        "false_positive": 1,
        "false_negative": 1,
        "future_function": 1,
        "wrong_time": 0,
    }
    assert result["precision"] == 0.333333
    assert result["recall"] == 0.5
    assert result["latencies"][0]["anchor_to_signal_minutes"] == 3.0


def test_online_manual_review_fails_closed_when_annotations_are_incomplete(tmp_path: Path) -> None:
    path = tmp_path / "review.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "chan_bsp_online_manual_review_v1",
                "machine_events": [{"signal_id": "a", "bsp_code": "3B"}],
                "annotations": {"0": {"verdict": ""}},
                "missed_events": [],
            }
        ),
        encoding="utf-8",
    )

    completed = subprocess.run(
        [sys.executable, str(SCRIPT), str(path)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert completed.returncode == 2
    assert "incomplete" in completed.stderr.lower()
