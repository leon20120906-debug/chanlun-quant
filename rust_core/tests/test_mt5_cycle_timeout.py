from __future__ import annotations

import os
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import sys as _sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in _sys.path:
    _sys.path.insert(0, str(SRC))

import mt5_sync_engine as engine
from mt5_sync_engine import _run_jobs_supervised


def _sleep_with_descendant(job: dict) -> dict:
    """Leave a real child process behind until the supervisor kills the tree."""
    if "worker_pid_path" in job:
        worker_pid_path = Path(job["worker_pid_path"])
        descendant_pid_path = Path(job["descendant_pid_path"])
        marker_path = Path(job["marker_path"])
    else:
        smoke_dir = Path(job["output_dir"]) / "timeout_smoke"
        smoke_dir.mkdir(parents=True, exist_ok=True)
        worker_pid_path = smoke_dir / "worker.pid"
        descendant_pid_path = smoke_dir / "descendant.pid"
        marker_path = smoke_dir / "descendant.marker"
    worker_pid_path.write_text(str(os.getpid()), encoding="utf-8")
    child_script = (
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8')\n"
        "Path(sys.argv[2]).write_text('alive', encoding='utf-8')\n"
        "time.sleep(60)\n"
    )
    subprocess.Popen(
        [sys.executable, "-c", child_script, str(descendant_pid_path), str(marker_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    time.sleep(60)
    return {"symbol": job["symbol"], "status": "ok"}


def _successful_worker(job: dict) -> dict:
    return {"symbol": job["symbol"], "status": "ok", "ok": True}


def _slow_successful_worker(job: dict) -> dict:
    time.sleep(0.15)
    return {"symbol": job["symbol"], "status": "ok", "ok": True}


def _mixed_worker(job: dict) -> dict:
    return _sleep_with_descendant(job) if job["symbol"] == "SLOW" else _successful_worker(job)


def _abrupt_or_success_worker(job: dict) -> dict:
    if job["symbol"] == "ABRUPT":
        os._exit(0)
    return _successful_worker(job)


def _pid_exists(pid: int) -> bool:
    if os.name == "nt":
        try:
            completed = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}"],
                check=False,
                capture_output=True,
                text=True,
                timeout=2,
            )
            return bool(re.search(rf"\b{pid}\b", completed.stdout or ""))
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _wait_for_file(path: Path, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.02)
    return path.exists()


def _wait_for_pid_gone(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_exists(pid):
            return True
        time.sleep(0.02)
    return not _pid_exists(pid)


def test_timeout_kills_worker_tree_and_releases_slot(tmp_path):
    worker_pid_path = tmp_path / "worker.pid"
    descendant_pid_path = tmp_path / "descendant.pid"
    marker_path = tmp_path / "descendant.marker"
    jobs = [
        {
            "symbol": "SLOW",
            "base_level": "1M",
            "worker_pid_path": str(worker_pid_path),
            "descendant_pid_path": str(descendant_pid_path),
            "marker_path": str(marker_path),
        },
        {"symbol": "FAST", "base_level": "1M"},
    ]

    results = _run_jobs_supervised(
        jobs,
        _mixed_worker,
        max_workers=1,
        timeout=2.0,
    )

    by_symbol = {row["symbol"]: row for row in results}
    assert by_symbol["SLOW"]["status"] == "failed"
    assert by_symbol["SLOW"]["timed_out"] is True
    assert by_symbol["SLOW"]["timeout_seconds"] == 2.0
    assert by_symbol["FAST"]["status"] == "ok"
    assert _wait_for_file(worker_pid_path)
    assert _wait_for_file(descendant_pid_path)
    assert _wait_for_file(marker_path)
    assert _wait_for_pid_gone(int(worker_pid_path.read_text(encoding="utf-8")))
    assert _wait_for_pid_gone(int(descendant_pid_path.read_text(encoding="utf-8")))


def test_abrupt_worker_without_payload_releases_slot():
    results = _run_jobs_supervised(
        [{"symbol": "ABRUPT", "base_level": "1M"}, {"symbol": "FAST", "base_level": "1M"}],
        _abrupt_or_success_worker,
        max_workers=1,
        timeout=5.0,
    )

    by_symbol = {row["symbol"]: row for row in results}
    assert by_symbol["ABRUPT"]["status"] == "failed"
    assert "without returning a result" in by_symbol["ABRUPT"]["error"]
    assert by_symbol["FAST"]["status"] == "ok"


def test_disabled_analysis_timeouts_allow_slow_router_worker_to_finish():
    results = _run_jobs_supervised(
        [{
            "symbol": "SLOW_OK",
            "base_level": "1M",
            "analysis_timeouts_enabled": False,
            "final_job_wall_timeout_seconds": 0.05,
        }],
        _slow_successful_worker,
        max_workers=1,
        timeout=0.05,
    )
    assert results[0]["status"] == "ok"
    assert results[0]["ok"] is True


def test_run_cycle_routes_positive_timeout_to_supervisor(tmp_path, monkeypatch):
    captured: dict = {}

    def fake_supervisor(jobs, worker_fn, max_workers, timeout):
        captured.update(
            jobs=jobs,
            worker_fn=worker_fn,
            max_workers=max_workers,
            timeout=timeout,
        )
        return [
            {
                "symbol": jobs[0]["symbol"],
                "base_level": jobs[0]["base_level"],
                "status": "failed",
                "timed_out": True,
                "timeout_seconds": timeout,
                "elapsed": timeout,
            }
        ]

    monkeypatch.setattr(engine, "_run_jobs_supervised", fake_supervisor)
    manifest = engine.run_cycle(
        symbols=["EURUSD"],
        base_levels=["1M"],
        output_dir=tmp_path / "out",
        mt5_dir=tmp_path / "mt5",
        rust_bin="unused",
        window_days=1,
        overlap_days=0,
        fetch_chunk_days=1,
        max_depth=2,
        start_date="2026-01-01",
        end_date="2026-01-02",
        max_workers=1,
        job_timeout_seconds=7,
    )

    assert captured["worker_fn"] is engine._mp_worker_safe
    assert captured["max_workers"] == 1
    assert captured["timeout"] == 7.0
    assert captured["jobs"][0]["symbol"] == "EURUSD"
    assert manifest["total_jobs"] == 1
    assert manifest["failed"] == 1
    assert manifest["results"][0]["timed_out"] is True


def test_run_cycle_timeout_smoke_continues_after_kill(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "_mp_worker_safe", _mixed_worker)
    progress_dir = tmp_path / "out" / "SLOW_KL_TYPE_K_1M"
    progress_dir.mkdir(parents=True)
    (progress_dir / "SLOW_KL_TYPE_K_1M_progress.json").write_text(
        json.dumps({"stage": "sidepath_l0_to_l4_start"}),
        encoding="utf-8",
    )
    manifest = engine.run_cycle(
        symbols=["SLOW", "FAST"],
        base_levels=["1M"],
        output_dir=tmp_path / "out",
        mt5_dir=tmp_path / "mt5",
        rust_bin="unused",
        window_days=1,
        overlap_days=0,
        fetch_chunk_days=1,
        max_depth=2,
        start_date="2026-01-01",
        end_date="2026-01-02",
        max_workers=1,
        job_timeout_seconds=2,
    )

    by_symbol = {row["symbol"]: row for row in manifest["results"]}
    assert manifest["total_jobs"] == 2
    assert by_symbol["SLOW"]["timed_out"] is True
    assert by_symbol["FAST"]["status"] == "ok"
    progress_path = next((tmp_path / "out").glob("**/*_progress.json"))
    progress = json.loads(progress_path.read_text(encoding="utf-8"))
    assert progress["stage"] == "timeout"
    assert progress["last_stage"] == "sidepath_l0_to_l4_start"
