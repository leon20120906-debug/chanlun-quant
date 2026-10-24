"""Bounded worker diagnostics; reporting never extends a job deadline."""
from __future__ import annotations

import sys
import threading
import traceback
import json
import os
from contextlib import contextmanager, redirect_stdout, redirect_stderr
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from .naming import build_symbol_level_stub


def read_job_progress(job: Mapping[str, Any], *, expected_pid: int | None = None) -> dict:
    try:
        stub = build_symbol_level_stub(str(job.get("symbol", "?")), str(job.get("base_level", "?")))
        path = Path(job["output_dir"]) / stub / f"{stub}_progress.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return {}
        if expected_pid is not None and payload.get("worker_pid") != expected_pid:
            return {}
        return payload
    except (OSError, ValueError, TypeError, KeyError):
        return {}


@contextmanager
def worker_diagnostics(job: dict):
    """Sample the worker's Python stack under the GIL; never unwind asynchronously."""
    stream = None
    sampler = None
    stop = threading.Event()
    try:
        stub = build_symbol_level_stub(str(job.get("symbol", "?")), str(job.get("base_level", "?")))
        logs = Path(job["output_dir"]) / "logs" / "workers"
        logs.mkdir(parents=True, exist_ok=True)
        name = f"{stub}_{datetime.now():%Y%m%d_%H%M%S_%f}_{os.getpid()}"
        stack_path = logs / f"{name}.stack.log"
        job["_diagnostic_stack_path"] = str(stack_path)
        job["_diagnostic_trace_path"] = str(logs / f"{name}.stages.jsonl")
        stream = stack_path.open("w", encoding="utf-8")
        stream.write(f"worker_pid={os.getpid()} symbol={job.get('symbol')} started={datetime.now().isoformat()}\n")
        stream.flush()
        interval = max(0.05, float(job.get("_diagnostic_stack_interval", 60)))
        worker_thread_id = threading.get_ident()

        def sample() -> None:
            try:
                while not stop.wait(interval):
                    frame = sys._current_frames().get(worker_thread_id)
                    if frame is None:
                        break
                    try:
                        stream.write(f"Snapshot {datetime.now().isoformat()}\n")
                        traceback.print_stack(frame, file=stream)
                        stream.flush()
                    finally:
                        del frame
            except Exception:
                pass
            finally:
                try:
                    stream.close()
                except OSError:
                    pass

        sampler = threading.Thread(target=sample, name="mt5-worker-stack-sampler", daemon=True)
        sampler.start()
    except Exception:
        # Diagnostics remain optional. The sampler owns the stream after start.
        if stream is not None and (sampler is None or sampler.ident is None):
            try:
                stream.close()
            except OSError:
                pass
        sampler = None
    try:
        yield
    finally:
        stop.set()
        if sampler is not None:
            sampler.join(timeout=0.5)


def report_job_heartbeat(record: dict, analysis_elapsed: float, budget: float, now: float) -> None:
    last = float(record.get("last_diagnostic_at") or record.get("started") or now)
    if now - last < 60:
        return
    record["last_diagnostic_at"] = now
    try:
        job = record["job"]
        pid = getattr(record.get("proc"), "pid", None)
        progress = read_job_progress(job, expected_pid=pid)
        stage = progress.get("stage") or str(record.get("phase") or "starting")
        print(
            f"[WORKER] {job.get('symbol')}/{job.get('base_level')} "
            f"stage={stage} analysis={analysis_elapsed:.0f}/{budget:g}s pid={pid}",
            flush=True,
        )
    except Exception:
        pass


def emit_progress(callback, event_type: str, job: Mapping[str, Any] | None = None, **fields) -> None:
    """Observers cannot change task results, RPCs or deadlines."""
    if not callable(callback):
        return
    try:
        job = job or {}
        callback({"type": event_type,
                  "job_id": str(job.get("_router_job_id") or job.get("job_id") or
                                f"{job.get('symbol', '?')}:{job.get('base_level', '?')}:0"),
                  "symbol": job.get("symbol", "?"), "base_level": job.get("base_level", "?"),
                  **fields})
    except Exception:
        pass


class _BestEffortLog:
    """Diagnostic disk failures must not turn a successful calculation into a failure."""
    def __init__(self, stream, fallback):
        self.stream, self.fallback = stream, fallback
        self.failed = False

    def write(self, text):
        try:
            if not self.failed:
                return self.stream.write(text)
        except (OSError, ValueError):
            self.failed = True
        try:
            return self.fallback.write(text)
        except (OSError, ValueError):
            return len(text)

    def flush(self):
        try:
            (self.fallback if self.failed else self.stream).flush()
        except (OSError, ValueError):
            self.failed = True

    def __getattr__(self, name):
        return getattr(self.fallback, name)


@contextmanager
def worker_output_log(job: Mapping[str, Any]):
    """Keep worker detail in its own file so children cannot overwrite the panel."""
    stream = None
    if job.get("_console_progress") and job.get("_diagnostic_trace_path"):
        try:
            path = Path(job["_diagnostic_trace_path"]).with_suffix(".output.log")
            stream = path.open("a", encoding="utf-8", buffering=1)
        except OSError:
            pass
    if stream is None:
        yield
        return
    try:
        sink = _BestEffortLog(stream, sys.stderr)
        with redirect_stdout(sink), redirect_stderr(sink):
            yield
    finally:
        try:
            stream.close()
        except OSError:
            pass


class ConsoleProgressFallback:
    """Keep the existing textual runner available if the optional UI is unavailable."""
    event = None

    def __init__(self, *args, **kwargs):
        pass

    @contextmanager
    def capture(self):
        yield

    def start(self):
        print("状态面板暂不可用，继续以普通日志显示运行过程。", flush=True)

    def phase(self, text):
        print(text, flush=True)

    def finish(self, manifest):
        pass

    def close(self):
        pass
