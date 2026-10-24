from __future__ import annotations

import json
import os
import time
from pathlib import Path

from mt5_sync_engine import _run_jobs_router, _timeout_result, _mark_job_timeout_progress
from mt5_sync_support.naming import build_symbol_level_stub


def _diagnostic_worker(job):
    stub = build_symbol_level_stub(job["symbol"], job["base_level"])
    folder = Path(job["output_dir"]) / stub
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stub}_progress.json").write_text(json.dumps({
        "stage": "sidepath_authoritative_outcome",
        "worker_pid": os.getpid(),
        "diagnostic_stack_path": job["_diagnostic_stack_path"],
        "diagnostic_trace_path": job["_diagnostic_trace_path"],
    }), encoding="utf-8")
    if job["symbol"] == "SLOW":
        time.sleep(10)
    return {"symbol": job["symbol"], "base_level": "1M", "status": "ok", "ok": True}


def test_timeout_keeps_stack_and_substage_then_runs_next_job(tmp_path):
    jobs = [{"symbol": symbol, "base_level": "1M", "output_dir": str(tmp_path),
             "_diagnostic_stack_interval": 0.1} for symbol in ("SLOW", "NEXT")]
    results = _run_jobs_router(jobs, _diagnostic_worker, max_workers=1, timeout=2)
    by_symbol = {row["symbol"]: row for row in results}
    slow = by_symbol["SLOW"]
    assert slow["timeout_phase"] == "analysis"
    assert slow["last_stage"] == "sidepath_authoritative_outcome"
    assert "_diagnostic_worker" in Path(slow["diagnostic_stack_path"]).read_text(encoding="utf-8")
    progress = json.loads(next((tmp_path / "SLOW_KL_TYPE_K_1M").glob("*progress.json")).read_text())
    assert progress["stage"] == "timeout"
    assert progress["last_stage"] == "sidepath_authoritative_outcome"
    assert by_symbol["NEXT"]["status"] == "ok"


def test_timeout_ignores_progress_from_previous_worker(tmp_path):
    job = {"symbol": "OLD", "base_level": "1M", "output_dir": str(tmp_path)}
    stub = build_symbol_level_stub("OLD", "1M")
    folder = tmp_path / stub
    folder.mkdir()
    path = folder / f"{stub}_progress.json"
    path.write_text(json.dumps({"worker_pid": 111, "stage": "old_stage", "diagnostic_stack_path": "old.stack"}))
    result = _timeout_result(job, 2, 2, expected_pid=222)
    assert result["last_stage"] == ""
    assert result["diagnostic_stack_path"] == ""
    _mark_job_timeout_progress(job, 2, 2, expected_pid=222)
    assert json.loads(path.read_text())["last_stage"] == ""
