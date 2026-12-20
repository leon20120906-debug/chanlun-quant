"""Persistent local-only current-BSP monitor for the broker-owned M1 feed."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from typing import Mapping

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DELIVERY = ROOT.parent / "delivery" / "src"
sys.path[:0] = [str(SRC), str(DELIVERY)]

from local_desktop_alert import submit_windows_notice
# Import mt5_sync_support only after choosing the cycle source. Its package
# initializer imports the delivery engine through the transaction adapter.


_WORKER_EVALUATOR = None


def _worker_init(delivery_source: str) -> None:
    global _WORKER_EVALUATOR
    source = Path(delivery_source).resolve()
    if not (source / "chan_recursive_engine/production_api.py").is_file():
        raise ValueError("minute_monitor_delivery_source_invalid")
    sys.path[:] = [str(source)] + [entry for entry in sys.path if Path(entry).resolve() != DELIVERY.resolve()]
    from chan_recursive_engine import production_api
    expected = os.environ.get("MT5_MINUTE_EXPECTED_ALGORITHM")
    if (Path(production_api.__file__).resolve() != source / "chan_recursive_engine/production_api.py"
            or (expected and production_api.mt5_sidepath_algorithm_revision() != expected)):
        raise RuntimeError("minute_monitor_cycle_rule_mismatch")
    from mt5_sync_support.minute_signals import evaluate_minute
    _WORKER_EVALUATOR = evaluate_minute


def _worker_probe() -> dict[str, object]:
    if _WORKER_EVALUATOR is None:
        raise RuntimeError("minute_monitor_worker_not_initialized")
    return {
        "pid": os.getpid(),
        "rules_revision": str(getattr(_WORKER_EVALUATOR, "RULES_REVISION", "") or ""),
        "module": str(getattr(_WORKER_EVALUATOR, "__module__", "")),
    }


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    synchronize = 0x00100000
    handle = ctypes.windll.kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        return False
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x00000102
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _evaluate_path(job: Mapping[str, object]):
    path = Path(str(job["path"]))
    expected = (int(job["mtime_ns"]), int(job["size"]))
    packet = json.loads(path.read_text(encoding="utf-8-sig"))

    def current_guard() -> bool:
        try:
            stat = path.stat()
            return (stat.st_mtime_ns, stat.st_size) == expected
        except OSError:
            return False

    if _WORKER_EVALUATOR is None:
        raise RuntimeError("minute_monitor_worker_not_initialized")
    if not current_guard():
        # A queued job must not advance the cursor over a newer packet.
        return
    from mt5_sync_support.minute_monitor import process_packet
    return process_packet(
        packet=packet, symbol=str(job["symbol"]), state_root=Path(str(job["state_root"])),
        output_root=Path(str(job["output_root"])), work_root=Path(str(job["work_root"])),
        rust_bin=Path(str(job["rust_bin"])), evaluator=_WORKER_EVALUATOR,
        notifier=submit_windows_notice, notifications_enabled=bool(job["notifications_enabled"]),
        current_guard=current_guard,
        expected_session_id=str(job["session_id"]),
        initial_lookback_minutes=30,
    )


def _config(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict) or list(value.get("base_levels") or []) != ["1M"]:
        raise ValueError("minute_monitor_config_invalid")
    symbols = value.get("symbols")
    if not isinstance(symbols, list) or not symbols or len(symbols) != len(set(symbols)):
        raise ValueError("minute_monitor_symbols_invalid")
    return value


def run(*, config_path: Path, feed_root: Path, output_root: Path, state_root: Path,
        work_root: Path, rust_bin: Path, stop_path: Path, poll_seconds: float,
        notifications_enabled: bool, max_workers: int = 3,
        delivery_source: Path, ready_path: Path, launch_token: str = "",
        session_id: str = "", parent_pid: int = 0, mt5_files_dir: Path | None = None) -> int:
    config = _config(config_path)
    if not (delivery_source / "chan_recursive_engine/production_api.py").is_file():
        raise ValueError("minute_monitor_delivery_source_invalid")
    sys.path.insert(0, str(delivery_source.resolve()))
    from mt5_sync_support.minute_feed import packet_path
    state_root.mkdir(parents=True, exist_ok=True)
    work_root.mkdir(parents=True, exist_ok=True)
    workers = min(3, max(1, int(max_workers)))
    seen_files: dict[str, tuple[int, int]] = {}

    def job_for(symbol: str):
        path = packet_path(feed_root, symbol)
        if not path.is_file():
            return None
        stat = path.stat()
        signature = (stat.st_mtime_ns, stat.st_size)
        if seen_files.get(symbol) == signature:
            return None
        return {
            "path": str(path), "mtime_ns": signature[0], "size": signature[1],
            "symbol": symbol, "state_root": str(state_root), "output_root": str(output_root),
            "work_root": str(work_root), "rust_bin": str(rust_bin),
            "notifications_enabled": notifications_enabled,
            "session_id": session_id,
        }

    context = get_context("spawn")
    with ProcessPoolExecutor(
        max_workers=workers, mp_context=context, initializer=_worker_init,
        initargs=(str(delivery_source),),
    ) as pool:
        probe = pool.submit(_worker_probe).result(timeout=10)
        if not probe.get("pid") or not probe.get("rules_revision") or not probe.get("module"):
            raise RuntimeError("minute_monitor_worker_probe_invalid")
        ready_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = ready_path.with_suffix(".tmp")
        temporary.write_text(json.dumps({
            "schema": "chan_mt5_minute_monitor_ready_v1", "pid": os.getpid(),
            "delivery_source": str(delivery_source), "workers": workers,
            "launch_token": launch_token,
            "session_id": session_id,
            "parent_pid": parent_pid, "worker_probe": probe,
        }), encoding="utf-8")
        os.replace(temporary, ready_path)
        board = None
        if mt5_files_dir and config.get("mt5_display_enabled") is True:
            from mt5_sync_support.bsp_dashboard import BspDashboard
            board = BspDashboard(config["symbols"], state_root, output_root, mt5_files_dir,
                                 session_id, str(probe["rules_revision"]), feed_root=feed_root)
        running = {}
        failed = set()
        while not stop_path.exists() and _pid_alive(parent_pid):
            # Keep one writer per symbol. A slow symbol must not block the
            # next close of a different symbol when a worker is available.
            for symbol, (future, job) in list(running.items()):
                if not future.done():
                    continue
                del running[symbol]
                path = Path(str(job["path"]))
                try:
                    future.result()
                    failed.discard(symbol)
                    seen_files[symbol] = (int(job["mtime_ns"]), int(job["size"]))
                except Exception as exc:
                    failed.add(symbol)
                    failure = state_root / "failures" / (path.stem + ".json")
                    failure.parent.mkdir(parents=True, exist_ok=True)
                    temporary = failure.with_suffix(".tmp")
                    temporary.write_text(json.dumps({
                        "symbol": symbol, "error": f"{type(exc).__name__}: {exc}",
                        "recorded_utc": int(time.time()),
                    }, ensure_ascii=False), encoding="utf-8")
                    os.replace(temporary, failure)
            for symbol in config["symbols"]:
                if symbol not in running:
                    job = job_for(symbol)
                    if job is not None:
                        running[symbol] = (pool.submit(_evaluate_path, job), job)
            if board:
                board.refresh(failed=failed)
            time.sleep(max(0.1, float(poll_seconds)))
        if board:
            board.refresh(online=False)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--feed-root", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--work-root", required=True, type=Path)
    parser.add_argument("--rust-bin", required=True, type=Path)
    parser.add_argument("--delivery-source", required=True, type=Path)
    parser.add_argument("--stop-file", required=True, type=Path)
    parser.add_argument("--ready-file", required=True, type=Path)
    parser.add_argument("--launch-token", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--poll-seconds", type=float, default=0.5)
    parser.add_argument("--max-workers", type=int, default=3)
    parser.add_argument("--notifications", action="store_true")
    parser.add_argument("--mt5-files-dir", type=Path)
    args = parser.parse_args()
    parent_pid = int(os.environ.get("MT5_MINUTE_SCHEDULER_PID") or 0)
    if (os.environ.get("MT5_MINUTE_PARENT_RUN_MODE") != "periodic"
            or os.environ.get("MT5_MINUTE_LAUNCH_TOKEN") != args.launch_token
            or parent_pid <= 0):
        raise ValueError("minute_monitor_scheduler_proof_invalid")
    return run(
        config_path=args.config.resolve(), feed_root=args.feed_root.resolve(),
        output_root=args.output_root.resolve(), state_root=args.state_root.resolve(),
        work_root=args.work_root.resolve(), rust_bin=args.rust_bin.resolve(),
        stop_path=args.stop_file.resolve(), poll_seconds=args.poll_seconds,
        notifications_enabled=bool(args.notifications),
        max_workers=args.max_workers, delivery_source=args.delivery_source.resolve(),
        ready_path=args.ready_file.resolve(),
        launch_token=args.launch_token,
        session_id=args.session_id,
        parent_pid=parent_pid,
        mt5_files_dir=args.mt5_files_dir,
    )


if __name__ == "__main__":
    raise SystemExit(main())
