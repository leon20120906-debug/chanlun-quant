"""Offline checks for the console display path; never connects to MT5."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import time
from pathlib import Path

import pytest

from mt5_sync_engine import _run_jobs_router
from mt5_sync_support.console_progress import ConsoleProgress, estimate_remaining_range, format_panel
from mt5_sync_support.naming import build_symbol_level_stub


def _panel(tmp_path, symbols=("A", "B", "C"), revision="r1"):
    return ConsoleProgress(list(symbols), ["1M"], output_dir=tmp_path,
                           cycle_index=1, max_workers=3, rule_revision=revision,
                           rule_version="ver9_legal_whole_priority_v33_test", log_path="test.log",
                           analysis_timeout=1800)


def _identity(symbol, index=0):
    return {"job_id": f"{symbol}:1M:{index}", "symbol": symbol, "base_level": "1M"}


def test_realtime_counts_terminal_idempotence_and_true_progress_age(tmp_path, monkeypatch):
    panel = _panel(tmp_path)
    render_calls = []
    monkeypatch.setattr(panel, "_render_once", lambda **kwargs: render_calls.append(kwargs))
    ids = [_identity(s, n) for n, s in enumerate(("A", "B", "C"))]
    panel.event({"type": "cycle_jobs", "jobs": ids})
    for row in ids:
        panel.event({"type": "job_started", **row, "worker_pid": 100, "started_monotonic": time.monotonic()})
    progress = {"type": "job_progress", **ids[2], "worker_pid": 100, "process_alive": True,
                "phase": "analysis", "progress": {"stage": "sidepath_authoritative_outcome",
                "updated_at": "2026-10-05 22:00:00", "mode": "incremental"}}
    panel.event(progress)
    first_update = panel.snapshot()["jobs"][2]["last_event_monotonic"]
    panel.event(progress)
    assert panel.snapshot()["jobs"][2]["last_event_monotonic"] == first_update
    done = {"type": "job_finished", **ids[0], "elapsed": 2,
            "result": {"status": "ok", "mode": "incremental", "high_level_update_mode": "stable_noop"}}
    panel.event(done)
    panel.event(done)
    panel.event({**progress, **ids[0]})
    panel.event({"type": "job_finished", **ids[1], "elapsed": 2,
                 "result": {"status": "failed", "error": "pending_only_current_audit_coverage_invalid:L0:2"}})
    state = panel.snapshot()
    assert state["counts"] == {"total": 3, "finished": 2, "success": 1, "failed": 1, "running": 1, "queued": 0}
    assert state["jobs"][0]["mode"] == "cache"
    assert not state["finished"]
    assert render_calls == [], "router callbacks must never synchronously render"
    assert state["phase_is_error"]


def test_eta_separates_modes_rules_and_includes_finalization(tmp_path):
    panel = _panel(tmp_path)
    assert not panel.snapshot()["eta"]["known"], "no tasks reported cannot mean zero time remaining"
    sample = {"kind": "job", "rule_revision": "r1", "symbol": "A", "base_level": "1M",
              "mode": "full", "elapsed": 100, "analysis_bars": 1000}
    history = {"samples": [sample, {**sample, "elapsed": 110},
               {"kind": "finalization", "rule_revision": "r1", "job_count": 1, "elapsed": 10},
               {"kind": "finalization", "rule_revision": "r1", "job_count": 1, "elapsed": 12}]}
    job = {"symbol": "A", "base_level": "1M", "state": "running", "mode": "full",
           "started_monotonic": 100.0, "elapsed": 20.0, "analysis_bars": 1000}
    def estimate(row, revision="r1", final=True, now=120.0):
        return estimate_remaining_range([row], history, rule_revision=revision, max_workers=3,
                                        finalization_pending=final, now_monotonic=now)
    assert not estimate({**job, "mode": "incremental"})["known"]
    assert not estimate(job, revision="other")["known"]
    assert estimate(job)["high"] > estimate(job, final=False)["high"]
    overdue = estimate({**job, "elapsed": 500}, now=600)
    assert overdue["known"] and overdue["high"] > overdue["low"] > 0
    final_jobs = [{**job, "state": "finished"}]
    start_final = estimate_remaining_range(final_jobs, history, rule_revision="r1", max_workers=3,
                                           finalization_pending=True, now_monotonic=600, finalization_elapsed=0)
    late_final = estimate_remaining_range(final_jobs, history, rule_revision="r1", max_workers=3,
                                          finalization_pending=True, now_monotonic=660, finalization_elapsed=60)
    assert late_final["low"] > 0 and late_final["high"] > start_final["high"]


def _local_worker(job):
    stub = build_symbol_level_stub(job["symbol"], "1M")
    folder = Path(job["output_dir"]) / stub
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stub}_progress.json").write_text(json.dumps({
        "worker_pid": os.getpid(), "stage": "sidepath_authoritative_outcome",
        "mode": "incremental", "updated_at": "2026-10-05 22:00:00",
    }), encoding="utf-8")
    print("worker detail must remain in its log", flush=True)
    time.sleep({"A": 1.5, "B": 0.2, "C": 0.5}[job["symbol"]])
    result = {"symbol": job["symbol"], "base_level": "1M", "mode": "incremental",
              "status": "failed" if job["symbol"] == "B" else "ok", "elapsed": 0.5}
    if job["symbol"] == "B":
        result["error"] = "test failure"
    if job["symbol"] == "C":
        result["high_level_update_mode"] = "stable_noop"
    return result


def test_three_real_local_workers_update_before_cycle_returns(tmp_path, monkeypatch):
    output = io.StringIO()
    monkeypatch.setattr(sys, "stdout", output)
    panel = _panel(tmp_path)
    jobs = [{"symbol": symbol, "base_level": "1M", "output_dir": str(tmp_path),
             "_console_progress": True} for symbol in ("A", "B", "C")]
    observed = []
    def receive(event):
        panel.event(event)
        if event["type"] == "job_finished":
            observed.append(panel.snapshot()["counts"])
    panel.start()
    try:
        results = _run_jobs_router(jobs, _local_worker, max_workers=3, timeout=20, progress_callback=receive)
        assert not panel.snapshot()["ended_with_failure"], "task completion is not cycle completion"
        panel.phase("本轮结束：存在失败")
    finally:
        panel.close()
    assert len(results) == 3
    assert any(row["finished"] < 3 and row["running"] > 0 for row in observed)
    final = panel.snapshot()
    assert final["counts"]["success"] == 2 and final["counts"]["failed"] == 1
    assert not final["finished"]
    assert "成功2" in output.getvalue() and "失败1" in output.getvalue()
    assert "\x1b" not in output.getvalue()
    assert "worker detail must remain in its log" not in output.getvalue()
    assert any("worker detail must remain" in p.read_text(encoding="utf-8")
               for p in (tmp_path / "logs/workers").glob("*.output.log"))


def _runner_module(monkeypatch):
    source = Path(__file__).resolve().parents[1] / "scripts/run_mt5_periodic_sync.py"
    monkeypatch.syspath_prepend(str(source.parent))
    spec = importlib.util.spec_from_file_location("console_runner_smoke", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("contract_fails", [False, True])
def test_runner_only_finishes_after_final_validation(tmp_path, monkeypatch, contract_fails):
    runner = _runner_module(monkeypatch)
    phases, calls, instances = [], [], []
    base = ConsoleProgress
    class TracedPanel(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            instances.append(self)
        def phase(self, text):
            phases.append(text)
            super().phase(text)
        def finish(self, manifest):
            calls.append("finish")
            super().finish(manifest)
    monkeypatch.setattr(runner, "ConsoleProgress", TracedPanel)
    cfg = json.loads((Path(__file__).resolve().parents[1] / "config/mt5_sync.18.json").read_text(encoding="utf-8"))
    cfg.update(symbols=["A"], output_dir=str(tmp_path / "output"), mt5_files_dir=str(tmp_path / "mt5"))
    monkeypatch.setattr(runner, "load_config", lambda _: cfg)
    class NoExternalLock:
        def __init__(self, *args): pass
        def acquire(self): return True
        def release(self): calls.append("released")
    monkeypatch.setattr(runner, "Mt5RuntimeLock", NoExternalLock)
    identity = _identity("A")
    def local_cycle(**kwargs):
        callback = kwargs["progress_callback"]
        callback({"type": "cycle_jobs", "jobs": [identity]})
        callback({"type": "job_started", **identity, "started_monotonic": time.monotonic()})
        result = {**identity, "status": "ok", "mode": "incremental", "elapsed": 1.0}
        callback({"type": "job_finished", **identity, "result": result, "elapsed": 1.0})
        return {"ok": 1, "failed": 0, "results": [result]}
    monkeypatch.setattr(runner, "run_cycle", local_cycle)
    def validate(*args, **kwargs):
        calls.append("validate")
        return (["test contract failure"] if contract_fails else []), {"complete_count": 1, "stub_count": 1}
    monkeypatch.setattr(runner, "validate_mt5_json_contracts", validate)
    monkeypatch.setattr(runner, "apply_signal_push_to_cycle_manifest", lambda **kwargs: None)
    monkeypatch.setattr(sys, "argv", ["runner", "--run-once"])
    for key in ("MT5_SYNC_READY_FILE", "MT5_SYNC_CYCLE_RESULT_FILE", "MT5_SYNC_SCHEDULER_CYCLE"):
        monkeypatch.delenv(key, raising=False)
    if contract_fails:
        with pytest.raises(RuntimeError, match="contract validation failed"):
            runner.main()
        assert "finish" not in calls
        assert any("校验失败" in text for text in phases)
        assert not instances[0].snapshot()["finished"]
        assert instances[0].snapshot()["ended_with_failure"]
        assert "本轮已结束" in format_panel(instances[0].snapshot())
    else:
        runner.main()
        assert calls.index("validate") < calls.index("finish")
        assert instances[0].snapshot()["finished"]
        assert (tmp_path / "output/logs/console_timing.json").is_file()
    assert calls[-1] == "released"


def test_capture_preserves_details_in_log_without_ansi(tmp_path, monkeypatch):
    runner = _runner_module(monkeypatch)
    console, log = io.StringIO(), io.StringIO()
    state = runner._TeeLogState(log, console)
    monkeypatch.setattr(sys, "stdout", runner._TeeTextIO(console, state))
    panel = _panel(tmp_path, ("A",))
    with panel.capture():
        print("private detail line")
        panel.start()
    panel.close()
    assert "private detail line" in log.getvalue()
    assert "private detail line" not in console.getvalue()
    assert "MT5" in console.getvalue()
    assert "\x1b" not in log.getvalue()


@pytest.mark.parametrize("tty", [True, False])
def test_render_does_not_append_panels_when_vt_is_unavailable(tmp_path, monkeypatch, tty):
    from mt5_sync_support import console_progress as ui
    class Console(io.StringIO):
        def isatty(self): return tty
    console = Console()
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(ConsoleProgress, "_enable_vt_if_needed", staticmethod(lambda stream: False))
    panel = _panel(tmp_path, ("A",))
    clock = [1000.0]
    monkeypatch.setattr(ui.time, "monotonic", lambda: clock[0])
    panel._started_monotonic = clock[0]
    panel._render_once(force=True)
    for second in range(1, 121):
        clock[0] = 1000.0 + second
        panel._dirty = True
        panel._render_once()
    text = console.getvalue()
    assert text.count("\n") <= (0 if tty else 3), "heartbeat must not append entire panels"
    assert "\x1b" not in text
    panel.close()
    assert "MT5" in console.getvalue()
