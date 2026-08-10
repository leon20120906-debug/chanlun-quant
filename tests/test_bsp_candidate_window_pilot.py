from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _segment(index: int, minute: int) -> dict:
    start = datetime(2026, 1, 1) + timedelta(minutes=minute)
    end = start + timedelta(minutes=1)
    return {
        "name": f"seg{index}",
        "t1": start.strftime("%Y.%m.%d %H:%M:%S"),
        "p1": 100.0,
        "t2": end.strftime("%Y.%m.%d %H:%M:%S"),
        "p2": 101.0,
        "color": "blue",
    }


def _event(code: str, event_id: str, minute: int, roots: list[int], **extra) -> dict:
    event_time = datetime(2026, 1, 1) + timedelta(minutes=minute)
    event_text = event_time.strftime("%Y-%m-%d %H:%M:%S")
    row = {
        "event_id": event_id,
        "event_revision": f"sha256:{event_id}",
        "bsp_code": code,
        "bsp_family": "first" if code[0] == "1" else "second",
        "event_time": event_text,
        "structure_time": event_text,
        "critical_leg": {"root_l0_segment_indices": roots},
        "as_of_root_l0_idx": max(roots),
    }
    row.update(extra)
    return row


def _rows(count: int = 200) -> list[dict]:
    return [
        {
            "time": (datetime(2026, 1, 1) + timedelta(minutes=index)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1.0,
        }
        for index in range(count)
    ]


def test_select_candidate_windows_prioritizes_eligible_positive_and_deduplicates() -> None:
    from run_bsp_candidate_window_pilot import select_candidate_windows

    segments = [_segment(index, index % 50) for index in range(80)]
    rows = _rows(200)
    anchor = _event("1B", "first", 50, [20])
    second = _event(
        "2B",
        "second",
        51,
        [21],
        anchor_first_event={"event_id": "first", "event_revision": "sha256:first"},
    )
    result = select_candidate_windows(
        l0_segments=segments,
        final_events=[anchor, second],
        kline_rows=rows,
        max_windows=2,
        warmup_bars=10,
        replay_bars=39,
        target_prefix=25,
        recent_l0_limit=500,
    )

    assert result["selection_status"] == "POSITIVE_TARGET_COVERAGE"
    assert result["selected_windows"][0]["selection_kind"] == "positive"
    assert len(result["selected_windows"]) <= 2
    ids = [row["window_id"] for row in result["selected_windows"]]
    assert len(ids) == len(set(ids))


def test_second_positive_requires_causal_anchor_span_within_40() -> None:
    from run_bsp_candidate_window_pilot import select_candidate_windows

    segments = [_segment(index, index % 50) for index in range(80)]
    rows = _rows(200)
    anchor = _event("1B", "first", 50, [10])
    second = _event(
        "2B",
        "second",
        91,
        [90],
        anchor_first_event={"event_id": "first", "event_revision": "sha256:first"},
    )
    result = select_candidate_windows(
        l0_segments=segments,
        final_events=[anchor, second],
        kline_rows=rows,
        max_windows=2,
        warmup_bars=10,
        replay_bars=39,
        target_prefix=25,
        recent_l0_limit=500,
    )

    assert result["positive_windows_selected"] == 1
    assert any(
        row["reason"] == "WINDOW_INELIGIBLE_CAUSAL_CONTEXT"
        for row in result["ineligible_candidates"]
    )
    assert all(row.get("event_id") != "second" for row in result["selected_windows"])


def test_no_positive_history_selects_at_most_two_nonoverlapping_negative_windows() -> None:
    from run_bsp_candidate_window_pilot import select_candidate_windows

    segments = [_segment(index, index * 20) for index in range(30)]
    result = select_candidate_windows(
        l0_segments=segments,
        final_events=[_event("3B", "history-third", 401, [20])],
        kline_rows=_rows(700),
        max_windows=2,
        warmup_bars=10,
        replay_bars=39,
        target_prefix=25,
    )

    assert result["selection_status"] == "NO_TARGET_COVERAGE"
    assert len(result["selected_windows"]) == 2
    assert [row["selection_kind"] for row in result["selected_windows"]].count(
        "hard_negative"
    ) == 1
    assert [row["selection_kind"] for row in result["selected_windows"]].count(
        "random_negative"
    ) == 1
    assert result["negative_mix_status"]["status"] == "COMPLETE"
    first, *rest = result["selected_windows"]
    for row in rest:
        assert row["start_row_index"] > first["end_row_index"] or row["end_row_index"] < first["start_row_index"]


def test_replay_report_contract_gate_is_fail_closed() -> None:
    from run_bsp_candidate_window_pilot import replay_report_contract_errors

    valid = {
        "status": "complete",
        "causal_status": "CAUSAL",
        "replay_mode": "causal-hybrid",
        "observation_count": 40,
        "future_function_violations": 0,
        "restart_idempotency_verified": True,
        "metadata": {
            "causal_status": "CAUSAL",
            "replay_mode": "causal-hybrid",
            "closure_proof": "strictly_later_source_row_exists",
            "excluded_unproven_tail_rows": 1,
            "source_kline_total": 41,
            "proven_closed_kline_total": 40,
            "selected_closed_row_count": 40,
            "selected_window_bars": 40,
        },
    }
    assert replay_report_contract_errors(valid) == []
    invalid = dict(valid)
    invalid["future_function_violations"] = 1
    assert replay_report_contract_errors(invalid)
    invalid = dict(valid)
    invalid["metadata"] = dict(valid["metadata"])
    invalid["metadata"]["closure_proof"] = "missing"
    assert replay_report_contract_errors(invalid)
    invalid = dict(valid)
    invalid["metadata"] = dict(valid["metadata"])
    invalid["metadata"]["status"] = "failed"
    assert "metadata_status_not_success" in replay_report_contract_errors(invalid)


def test_replay_timeout_kills_tree_and_waits_with_bounded_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from run_bsp_candidate_window_pilot import run_replay_subprocess

    class FakeProcess:
        pid = 42
        returncode = None

        def __init__(self) -> None:
            self.killed = False
            self.waited = False

        def poll(self):
            return None if not self.killed else -9

        def communicate(self, timeout=None):
            if not self.killed:
                from subprocess import TimeoutExpired

                raise TimeoutExpired("pilot", timeout)
            return "", ""

        def wait(self, timeout=None):
            self.waited = True
            self.returncode = -9
            return self.returncode

        def kill(self):
            self.killed = True
            self.returncode = -9

    process = FakeProcess()

    def fake_popen(command, **kwargs):
        assert kwargs.get("start_new_session") is not None or sys.platform.startswith("win")
        return process

    monkeypatch.setattr("run_bsp_candidate_window_pilot.terminate_process_tree", lambda value: value.kill())
    result = run_replay_subprocess(
        ["fake"],
        deadline=__import__("time").perf_counter() + 0.01,
        popen_factory=fake_popen,
    )
    assert result["status"] == "timeout"
    assert process.killed is True
    assert process.waited is True


def test_materialize_window_uses_only_klines_and_closure_sentinel(tmp_path: Path) -> None:
    from run_bsp_candidate_window_pilot import materialize_window

    rows = _rows(100)
    candidate = {
        "window_id": "window_01",
        "target_row_index": 30,
        "start_row_index": 10,
        "end_row_index": 49,
        "target_prefix": 25,
        "candidate_time": rows[30]["time"],
    }
    result = materialize_window(
        kline_rows=rows,
        candidate=candidate,
        output_dir=tmp_path,
    )
    payload = json.loads(Path(result["input_path"]).read_text(encoding="utf-8"))
    materialized = payload["rows"]
    assert len(materialized) == 41
    assert materialized[-1]["time"] != materialized[-2]["time"]
    assert result["closure_sentinel"] is True
    assert result["target_time"] == rows[30]["time"]
    assert all("bsp_code" not in row for row in materialized)


def test_render_index_html_uses_required_fonts_and_only_existing_links(tmp_path: Path) -> None:
    from run_bsp_candidate_window_pilot import render_index_html

    good = tmp_path / "window_01" / "online_manual_review.html"
    good.parent.mkdir()
    good.write_text("<html></html>", encoding="utf-8")
    html = render_index_html(
        output_dir=tmp_path,
        pilot_summary={"status": "complete", "windows": []},
        windows=[
            {"window_id": "window_01", "review_html": str(good), "status": "complete"},
            {"window_id": "window_02", "review_html": "", "status": "timeout"},
        ],
    )
    assert "KaiTi" in html
    assert "Times New Roman" in html
    assert "window_01/online_manual_review.html" in html.replace("\\", "/")
    assert "window_02/online_manual_review.html" not in html


def test_timeout_process_tree_uses_terminate_without_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    from run_bsp_candidate_window_pilot import terminate_process_tree

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "run_bsp_candidate_window_pilot.subprocess.run",
        lambda command, **kwargs: calls.append(list(command)),
    )

    class Process:
        pid = 123
        returncode = None

        def poll(self):
            return None

    terminate_process_tree(Process())
    assert calls
    assert calls[0][0].lower() == "taskkill"
    assert "/T" in calls[0]
