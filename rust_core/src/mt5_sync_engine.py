"""
ver6 periodic MT5 sync engine — EXACT ver5 behavior.
Full mode: multi-window overlapping fetch -> Rust L0 -> Python L1/L2
Incremental mode: cached klines + L2 warmup -> tail fetch -> stitch
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import subprocess
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from mt5_sync_support.fetch import (
    DEFAULT_FETCH_CHUNK_DAYS,
    DEFAULT_INCREMENTAL_TAIL_L2,
    DEFAULT_INCREMENTAL_WARMUP_DAYS,
    DEFAULT_OVERLAP_DAYS,
    DEFAULT_WINDOW_DAYS,
    build_date_windows,
    fetch_mt5_klines_chunked,
    resolve_incremental_fetch_plan,
)
from mt5_sync_support.io import _write_json_atomic, load_config, resolve_mt5_files_dir
from mt5_sync_support.display import (
    _continuity_issues,
    _stitch_segments,
    normalize_sidepath_root_l0_segments,
)
from mt5_sync_support.higher_level import resolve_higher_level_engine, run_sidepath_high_level
from mt5_sync_support.job import (
    _copy_transition_cache_if_needed,
    _fetch_symbol_windows,
    _load_previous_display_segments,
    _parse_end_date,
    _parse_start_date,
    _resolve_symbol_fetch_plan,
    _run_symbol_python_l1l2,
    _run_symbol_rust_l0,
    _stitch_and_build_display_payloads,
    _write_auxiliary_outputs,
    _write_l0_movement_sidecar,
    _write_kline_cache_and_filter_analysis_rows,
    _write_main_display_outputs,
    _write_mt5_display_output,
)
from mt5_sync_support.naming import _build_raw_stub, build_symbol_level_stub, legacy_level_token

DEFAULT_MAX_DEPTH = 2


























def process_symbol(args: dict) -> dict:
    """Process one symbol exactly like ver5: full or incremental."""
    symbol = args["symbol"]
    base_level = args["base_level"]
    output_dir = Path(args["output_dir"])
    mt5_dir = Path(args["mt5_dir"])
    rust_bin = args["rust_bin"]
    window_days = args["window_days"]
    overlap_days = args["overlap_days"]
    fetch_chunk_days = args["fetch_chunk_days"]
    max_depth = args["max_depth"]
    start_date = args["start_date"]
    end_date = args["end_date"]

    rust_timeout = args.get("rust_timeout_seconds", 300)
    auxiliary_enabled = bool(args.get("auxiliary_enabled", False))
    center_recent_l2_count = int(args.get("center_recent_l2_count", 10) or 10)
    mt5_display_enabled = bool(args.get("mt5_display_enabled", True))
    mt5_display_l0_recent_count = int(args.get("mt5_display_l0_recent_count", 500) or 0)
    mt5_display_l1_recent_count = int(args.get("mt5_display_l1_recent_count", 0) or 0)
    mt5_display_l2_recent_count = int(args.get("mt5_display_l2_recent_count", 0) or 0)
    mt5_display_center_recent_count = int(args.get("mt5_display_center_recent_count", 20) or 0)
    mt5_display_bsp_recent_count = int(args.get("mt5_display_bsp_recent_count", 5) or 0)
    higher_level_engine = resolve_higher_level_engine(args.get("higher_level_engine", "sidepath"))

    legacy_stub = build_symbol_level_stub(symbol, base_level)
    raw_stub = _build_raw_stub(symbol, base_level)
    symbol_dir = output_dir / legacy_stub
    symbol_dir.mkdir(parents=True, exist_ok=True)
    mt5_dir.mkdir(parents=True, exist_ok=True)
    old_symbol_dir = output_dir / raw_stub

    started = time.monotonic()
    stage_timing: dict[str, float] = {}
    progress_path = symbol_dir / f"{legacy_stub}_progress.json"

    def _record_stage(stage: str, **extra: Any) -> None:
        payload = {
            "symbol": symbol,
            "base_level": base_level,
            "stage": stage,
            "elapsed": round(time.monotonic() - started, 1),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            **extra,
        }
        try:
            _write_json_atomic(progress_path, payload, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _time_stage(name: str, begin: float) -> None:
        elapsed = time.monotonic() - begin
        stage_timing[name] = round(elapsed, 1)
        _record_stage(name, stage_timing=stage_timing)

    try:
        print(f"  [{symbol}] Starting..., legacy_stub={legacy_stub}", flush=True)
        _record_stage("start")

        start_dt = _parse_start_date(start_date)
        end_dt_exclusive = _parse_end_date(end_date)
        combined_klines_path = symbol_dir / f"{legacy_stub}_combined_klines.json"

        _copy_transition_cache_if_needed(
            symbol=symbol,
            symbol_dir=symbol_dir,
            old_symbol_dir=old_symbol_dir,
            legacy_stub=legacy_stub,
            raw_stub=raw_stub,
        )
        previous_segments = _load_previous_display_segments(
            symbol_dir=symbol_dir,
            old_symbol_dir=old_symbol_dir,
            legacy_stub=legacy_stub,
            raw_stub=raw_stub,
        )

        stage_begin = time.monotonic()
        incremental_plan = _resolve_symbol_fetch_plan(
            args=args,
            symbol_dir=symbol_dir,
            legacy_stub=legacy_stub,
            combined_klines_path=combined_klines_path,
            previous_l2_segments=previous_segments["L2"],
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            rust_bin=rust_bin,
        )
        _time_stage("plan", stage_begin)

        mode = incremental_plan["mode"]
        reason = incremental_plan.get("reason", "unknown")
        fetch_start_dt_used = incremental_plan["fetch_start_dt"]
        print(f"  [{symbol}] {mode}, fetching...", flush=True)

        stage_begin = time.monotonic()
        all_chunk_rows = _fetch_symbol_windows(
            symbol=symbol,
            base_level=base_level,
            mode=mode,
            fetch_start_dt=fetch_start_dt_used,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            window_days=window_days,
            overlap_days=overlap_days,
            fetch_chunk_days=fetch_chunk_days,
            fetch_chunk_timeout_seconds=args.get("fetch_chunk_timeout_seconds", 120),
            record_stage=_record_stage,
        )
        _time_stage("fetch", stage_begin)

        stage_begin = time.monotonic()
        merged_rows, analysis_rows = _write_kline_cache_and_filter_analysis_rows(
            symbol=symbol,
            base_level=base_level,
            legacy_stub=legacy_stub,
            symbol_dir=symbol_dir,
            combined_klines_path=combined_klines_path,
            rust_bin=rust_bin,
            incremental_plan=incremental_plan,
            all_chunk_rows=all_chunk_rows,
        )
        _time_stage("cache_analysis", stage_begin)

        stage_begin = time.monotonic()
        segments = _run_symbol_rust_l0(
            base_level=base_level,
            legacy_stub=legacy_stub,
            symbol_dir=symbol_dir,
            rust_bin=rust_bin,
            rust_timeout=rust_timeout,
            analysis_rows=analysis_rows,
        )
        _time_stage("rust_l0", stage_begin)

        # In authoritative sidepath mode the Rust-produced L0 atoms are the
        # only input to the same-level L0->L4 engine.  Do not run the legacy
        # L1/L2 classifier and then overwrite it: that would keep two business
        # truth sources alive inside one symbol job.
        if higher_level_engine == "sidepath":
            if mode == "incremental":
                full_l0 = _stitch_segments(
                    previous_segments["L0"],
                    segments,
                    incremental_plan["requested_replace_start_dt"],
                )
            else:
                full_l0 = list(segments)
            full_l0 = normalize_sidepath_root_l0_segments(full_l0)
            l0_continuity = _continuity_issues(full_l0)
            if mode == "incremental" and l0_continuity:
                print(
                    f"  [{symbol}] WARNING: L0 continuity gaps before sidepath; retrying full recompute",
                    flush=True,
                )
                args["_force_full"] = True
                args["_force_full_reason"] = "sidepath_l0_stitch_continuity_gap"
                return process_symbol(args)

            _record_stage("sidepath_l0_to_l4_start")
            stage_begin = time.monotonic()
            high_level_result = run_sidepath_high_level(
                full_l0,
                symbol=symbol,
                base_level=base_level,
                stub=legacy_stub,
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                mode="sidepath",
                klines=merged_rows,
                update_mode=mode,
                force_full=bool(args.get("_force_full")),
            )
            _time_stage("sidepath_l0_to_l4", stage_begin)
            counts = dict(high_level_result.get("counts") or {})
            signal_status = str(high_level_result.get("signal_status") or "ok")
            signal_failures = dict(high_level_result.get("signal_failures") or {})
            _record_stage(
                "complete",
                higher_level_engine="sidepath",
                authoritative_higher_level_engine="sidepath_same_level",
                counts=counts,
                signal_status=signal_status,
            )
            elapsed = time.monotonic() - started
            published_paths = dict(high_level_result.get("published_paths") or {})
            latest_market_time = ""
            if merged_rows:
                latest_row = dict(merged_rows[-1])
                latest_market_time = str(
                    latest_row.get("time")
                    or latest_row.get("datetime")
                    or latest_row.get("timestamp")
                    or ""
                )
            compatibility_manifest = {
                "symbol": symbol,
                "base_level": base_level,
                "actual_range": {"end": latest_market_time},
                "files": {
                    "local_bsp_events_json": str(published_paths.get("local:bsp_events") or ""),
                },
            }
            return {
                "symbol": symbol,
                "base_level": base_level,
                "status": "ok",
                "ok": True,
                "manifest": compatibility_manifest,
                "mode": incremental_plan["mode"],
                "fetch_start": fetch_start_dt_used.strftime("%Y-%m-%d"),
                "reason": reason,
                "bars": len(analysis_rows),
                "total_bars": len(merged_rows),
                "L0": int(counts.get("L0") or 0),
                "L1": int(counts.get("L1") or 0),
                "L2": int(counts.get("L2") or 0),
                "L3": int(counts.get("L3") or 0),
                "L4": int(counts.get("L4") or 0),
                "higher_level_engine": "sidepath",
                "authoritative_higher_level_engine": "sidepath_same_level",
                "high_level_engine_status": str(high_level_result.get("status") or "published"),
                "high_level_engine_manifest_path": str(high_level_result.get("manifest_path") or ""),
                "high_level_engine_quality_gate": dict(high_level_result.get("quality_gate") or {}),
                "high_level_engine_published_count": len(high_level_result.get("published_paths") or {}),
                "official_signal_files": compatibility_manifest["files"],
                "auxiliary_status": signal_status,
                "auxiliary_failures": signal_failures,
                "continuity": {"L0": l0_continuity, "L1": [], "L2": [], "L3": [], "L4": []},
                "stage_timing": stage_timing,
                "elapsed": round(elapsed, 1),
            }

        stage_begin = time.monotonic()
        l1_segs, l2_segs, flow = _run_symbol_python_l1l2(
            symbol=symbol,
            base_level=base_level,
            max_depth=max_depth,
            segments=segments,
        )
        _time_stage("python_l1l2", stage_begin)

        stage_begin = time.monotonic()
        display_bundle = _stitch_and_build_display_payloads(
            mode=mode,
            incremental_plan=incremental_plan,
            previous_segments=previous_segments,
            l0_segments=segments,
            l1_segments=l1_segs,
            l2_segments=l2_segs,
        )
        continuity = display_bundle["continuity"]
        if mode == "incremental" and any(continuity.values()):
            print(f"  [{symbol}] WARNING: continuity gaps after incremental stitch; retrying with full recompute", flush=True)
            args["_force_full"] = True
            args["_force_full_reason"] = "stitch_continuity_gap"
            return process_symbol(args)
        _time_stage("stitch_display", stage_begin)

        auxiliary_payloads: dict[str, dict] = {}
        auxiliary_failures: dict[str, str] = {}

        stage_begin = time.monotonic()
        local_paths = _write_main_display_outputs(
            symbol_dir=symbol_dir,
            mt5_dir=mt5_dir,
            legacy_stub=legacy_stub,
            display_payloads=display_bundle["display_payloads"],
        )
        _time_stage("main_writes", stage_begin)

        stage_begin = time.monotonic()
        l0_movement_payload = _write_l0_movement_sidecar(
            symbol=symbol,
            base_level=base_level,
            symbol_dir=symbol_dir,
            legacy_stub=legacy_stub,
            l0_segments=display_bundle["full_l0"],
            local_paths=local_paths,
            upgrade_segment_count=9,
        )
        _time_stage("l0_movement_sidecar", stage_begin)

        if auxiliary_enabled:
            stage_begin = time.monotonic()
            auxiliary_payloads, auxiliary_failures = _write_auxiliary_outputs(
                symbol=symbol,
                base_level=base_level,
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                legacy_stub=legacy_stub,
                display_segments=display_bundle["display_segments"],
                merged_rows=merged_rows,
                local_paths=local_paths,
                center_recent_l2_count=center_recent_l2_count,
            )
            _time_stage("auxiliary_exports", stage_begin)
        else:
            stage_timing["auxiliary_exports"] = 0.0

        mt5_display_payload: dict[str, Any] | None = None
        if mt5_display_enabled:
            stage_begin = time.monotonic()
            mt5_display_payload = _write_mt5_display_output(
                symbol=symbol,
                base_level=base_level,
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                legacy_stub=legacy_stub,
                display_payloads=display_bundle["display_payloads"],
                auxiliary_payloads=auxiliary_payloads,
                local_paths=local_paths,
                l0_recent_count=mt5_display_l0_recent_count,
                l1_recent_count=mt5_display_l1_recent_count,
                l2_recent_count=mt5_display_l2_recent_count,
                center_recent_count=mt5_display_center_recent_count,
                bsp_recent_count=mt5_display_bsp_recent_count,
            )
            _time_stage("mt5_display_export", stage_begin)
        else:
            stage_timing["mt5_display_export"] = 0.0

        high_level_result: dict[str, Any] | None = None
        if higher_level_engine == "shadow":
            _record_stage("sidepath_l0_to_l4_start")
            stage_begin = time.monotonic()
            high_level_result = run_sidepath_high_level(
                display_bundle["full_l0"],
                symbol=symbol,
                base_level=base_level,
                stub=legacy_stub,
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                mode="shadow",
            )
            _time_stage("sidepath_shadow", stage_begin)

        elapsed = time.monotonic() - started
        result = {
            "symbol": symbol,
            "base_level": base_level,
            "status": "ok",
            "mode": incremental_plan["mode"],
            "fetch_start": fetch_start_dt_used.strftime("%Y-%m-%d"),
            "reason": reason,
            "bars": len(analysis_rows),
            "total_bars": len(merged_rows),
            "L0": len(display_bundle["full_l0"]),
            "L1": len(display_bundle["full_l1"]),
            "L2": len(display_bundle["full_l2"]),
            "auxiliary_files": sorted(auxiliary_payloads.keys()),
            "mt5_display_file": bool(mt5_display_payload),
            "mt5_display_counts": dict(mt5_display_payload.get("counts") or {}) if mt5_display_payload else {},
            "l0_movement_file": str(local_paths.get("L0_movements") or ""),
            "l0_movement_status": str(l0_movement_payload.get("status") or "ok"),
            "l0_movement_counts": {
                "segments": int(l0_movement_payload.get("segment_count") or 0),
                "centers": int(l0_movement_payload.get("center_count") or 0),
                "movements": int(l0_movement_payload.get("movement_count") or 0),
                "walks": int(l0_movement_payload.get("walk_count") or 0),
                "candidate_l1": int(l0_movement_payload.get("candidate_l1_count") or 0),
                "candidate_l1_refined": int(l0_movement_payload.get("candidate_l1_refined_count") or 0),
                "recursive_projection_levels": int(len(l0_movement_payload.get("recursive_projection") or [])),
                "events": len(l0_movement_payload.get("events") or []),
            },
            "auxiliary_status": "disabled" if not auxiliary_enabled else ("warning" if auxiliary_failures else "ok"),
            "auxiliary_failures": auxiliary_failures,
            "continuity": continuity,
            "stage_timing": stage_timing,
            "elapsed": round(elapsed, 1),
        }
        if high_level_result is not None:
            result.update(
                {
                    "higher_level_engine": "shadow",
                    "authoritative_higher_level_engine": "legacy",
                    "high_level_engine_status": str(high_level_result.get("status") or "complete"),
                    "high_level_engine_manifest_path": str(high_level_result.get("manifest_path") or ""),
                    "high_level_engine_quality_gate": dict(high_level_result.get("quality_gate") or {}),
                    "high_level_engine_counts": dict(high_level_result.get("counts") or {}),
                }
            )
        return result
    except Exception as e:
        _record_stage("failed", error=str(e)[:500])
        return {
            "symbol": symbol,
            "base_level": base_level,
            "status": "failed",
            "ok": False,
            "mode": "N/A",
            "fetch_start": "",
            "reason": str(e)[:200],
            "bars": 0,
            "total_bars": 0,
            "error": str(e),
            "traceback": traceback.format_exc(),
            "elapsed": round(time.monotonic() - started, 1),
        }


# ============================================================
# MAIN CYCLE — ver5-style ProcessPoolExecutor (no per-job kill)
# ============================================================

def _mp_worker_safe(job: dict) -> dict:
    """ver5-style worker: call process_symbol, return result. No Queue, no shared state."""
    try:
        return process_symbol(job)
    except Exception as e:
        return {
            "symbol": job.get("symbol", "?"),
            "base_level": job.get("base_level", "?"),
            "status": "failed",
            "error": str(e),
            "traceback": traceback.format_exc(),
            "elapsed": 0,
        }


def _supervised_worker_entry(worker_fn, job: dict, result_conn) -> None:
    """Run one picklable worker and return a result through a one-way pipe."""
    try:
        result = worker_fn(job)
    except BaseException as exc:
        result = {
            "symbol": job.get("symbol", "?"),
            "base_level": job.get("base_level", "?"),
            "status": "failed",
            "ok": False,
            "error": str(exc),
            "traceback": traceback.format_exc(),
            "elapsed": 0,
        }
    try:
        result_conn.send(result)
    except BaseException:
        # The parent may have timed out and closed its end of the pipe.
        pass
    finally:
        result_conn.close()


def _timeout_result(job: dict, timeout_seconds: float, elapsed: float) -> dict:
    message = f"job timed out after {timeout_seconds:g} seconds"
    return {
        "symbol": job.get("symbol", "?"),
        "base_level": job.get("base_level", "?"),
        "status": "failed",
        "ok": False,
        "mode": "N/A",
        "fetch_start": "",
        "reason": message,
        "error": message,
        "timed_out": True,
        "timeout_seconds": timeout_seconds,
        "bars": 0,
        "total_bars": 0,
        "elapsed": round(elapsed, 1),
    }


def _mark_job_timeout_progress(job: dict, timeout_seconds: float, elapsed: float) -> None:
    """Persist timeout observability without requiring a live worker."""
    try:
        symbol = str(job.get("symbol", "?"))
        base_level = str(job.get("base_level", "?"))
        stub = build_symbol_level_stub(symbol, base_level)
        progress_path = Path(job["output_dir"]) / stub / f"{stub}_progress.json"
        payload: dict[str, Any] = {}
        if progress_path.exists():
            try:
                payload = json.loads(progress_path.read_text(encoding="utf-8"))
            except Exception:
                payload = {}
        previous_stage = payload.get("stage")
        payload.update(
            {
                "symbol": symbol,
                "base_level": base_level,
                "stage": "timeout",
                "last_stage": payload.get("last_stage") or previous_stage or "",
                "timeout_seconds": timeout_seconds,
                "elapsed": round(elapsed, 1),
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        _write_json_atomic(progress_path, payload, ensure_ascii=False, indent=2)
    except Exception:
        # Progress telemetry must never turn a controlled timeout into a cycle error.
        pass


def _terminate_process_tree(proc) -> None:
    """Best-effort bounded termination of a worker and all descendants."""
    pid = getattr(proc, "pid", None)
    if pid and os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                check=False,
                shell=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    if proc.is_alive():
        try:
            proc.terminate()
        except (OSError, ValueError):
            pass
    try:
        proc.join(timeout=1.0)
    except (OSError, ValueError):
        pass
    if proc.is_alive():
        try:
            proc.kill()
        except (AttributeError, OSError, ValueError):
            pass
        try:
            proc.join(timeout=1.0)
        except (OSError, ValueError):
            pass


def _run_jobs_supervised(
    jobs: Sequence[dict],
    worker_fn,
    max_workers: int,
    timeout: float,
) -> list[dict]:
    """Run jobs in independently killable spawn processes with bounded slots."""
    pending = list(jobs)
    if not pending:
        return []
    worker_count = min(max(1, int(max_workers)), len(pending))
    timeout_seconds = float(timeout)
    context = mp.get_context("spawn")
    active: dict[int, dict[str, Any]] = {}
    results: list[dict] = []

    def _failure(job: dict, error: str) -> dict:
        return {
            "symbol": job.get("symbol", "?"),
            "base_level": job.get("base_level", "?"),
            "status": "failed",
            "ok": False,
            "mode": "N/A",
            "fetch_start": "",
            "reason": error,
            "error": error,
            "bars": 0,
            "total_bars": 0,
            "elapsed": 0,
        }

    def _close_record(record: dict[str, Any]) -> None:
        conn = record["conn"]
        proc = record["proc"]
        try:
            conn.close()
        except (OSError, ValueError):
            pass
        try:
            proc.join(timeout=0.2)
        except (OSError, ValueError):
            pass
        if proc.is_alive():
            _terminate_process_tree(proc)
        try:
            proc.close()
        except (OSError, ValueError):
            pass

    def _start_jobs() -> None:
        while pending and len(active) < worker_count:
            job = pending.pop(0)
            parent_conn, child_conn = context.Pipe(duplex=False)
            proc = context.Process(
                target=_supervised_worker_entry,
                args=(worker_fn, job, child_conn),
            )
            proc_started = False
            try:
                proc.start()
                proc_started = True
                started = time.monotonic()
                child_conn.close()
                active[id(proc)] = {
                    "job": job,
                    "proc": proc,
                    "conn": parent_conn,
                    "started": started,
                }
            except KeyboardInterrupt:
                if proc_started:
                    _terminate_process_tree(proc)
                try:
                    parent_conn.close()
                    child_conn.close()
                except (OSError, ValueError):
                    pass
                raise
            except Exception as exc:
                if proc_started:
                    _terminate_process_tree(proc)
                try:
                    parent_conn.close()
                    child_conn.close()
                except (OSError, ValueError):
                    pass
                results.append(_failure(job, f"failed to start job: {exc}"))
                continue

    try:
        while pending or active:
            _start_jobs()
            made_progress = False
            now = time.monotonic()
            for token, record in list(active.items()):
                proc = record["proc"]
                conn = record["conn"]
                job = record["job"]
                received = False
                try:
                    has_result = conn.poll()
                except (OSError, ValueError):
                    has_result = False
                if has_result:
                    try:
                        result = conn.recv()
                        if not isinstance(result, dict):
                            result = _failure(job, "worker returned a non-dict result")
                    except (EOFError, OSError, ValueError) as exc:
                        result = _failure(job, f"worker result pipe failed: {exc}")
                    results.append(result)
                    received = True
                elif not proc.is_alive():
                    proc.join(timeout=0.2)
                    try:
                        has_result = conn.poll()
                    except (EOFError, OSError, ValueError):
                        # Abrupt worker exits can close the Windows anonymous
                        # pipe between the two poll calls (WinError 109).
                        has_result = False
                    if has_result:
                        try:
                            result = conn.recv()
                        except (EOFError, OSError, ValueError) as exc:
                            result = _failure(job, f"worker result pipe failed: {exc}")
                    else:
                        result = _failure(job, "worker exited without returning a result")
                    results.append(result)
                    received = True
                elif timeout_seconds > 0 and now - record["started"] >= timeout_seconds:
                    elapsed = now - record["started"]
                    _terminate_process_tree(proc)
                    _mark_job_timeout_progress(job, timeout_seconds, elapsed)
                    results.append(_timeout_result(job, timeout_seconds, elapsed))
                    received = True
                if received:
                    active.pop(token, None)
                    _close_record(record)
                    made_progress = True
            if active and not made_progress:
                time.sleep(0.02)
    finally:
        # This also handles KeyboardInterrupt and unexpected parent exceptions.
        for record in list(active.values()):
            _terminate_process_tree(record["proc"])
            _close_record(record)
        active.clear()
    return results


def run_cycle(
    symbols: list[str], base_levels: list[str],
    output_dir: Path, mt5_dir: Path, rust_bin: str,
    window_days: int, overlap_days: int, fetch_chunk_days: int,
    max_depth: int,
    start_date: str, end_date: str,
    max_workers: int,
    rust_timeout_seconds: int = 300,
    fetch_chunk_timeout_seconds: float = 120,
    job_timeout_seconds: int = 0,
    auxiliary_enabled: bool = False,
    center_recent_l2_count: int = 10,
    mt5_display_enabled: bool = True,
    mt5_display_l0_recent_count: int = 500,
    mt5_display_l1_recent_count: int = 0,
    mt5_display_l2_recent_count: int = 0,
    mt5_display_center_recent_count: int = 20,
    mt5_display_bsp_recent_count: int = 5,
    higher_level_engine: str = "sidepath",
) -> dict:
    jobs: list[dict] = []
    for symbol in symbols:
        for bl in base_levels:
            jobs.append({
                "symbol": symbol, "base_level": bl,
                "output_dir": str(output_dir), "mt5_dir": str(mt5_dir),
                "rust_bin": rust_bin,
                "window_days": window_days, "overlap_days": overlap_days,
                "fetch_chunk_days": fetch_chunk_days,
                "max_depth": max_depth,
                "start_date": start_date, "end_date": end_date,
                "rust_timeout_seconds": rust_timeout_seconds,
                "fetch_chunk_timeout_seconds": fetch_chunk_timeout_seconds,
                "auxiliary_enabled": auxiliary_enabled,
                "center_recent_l2_count": center_recent_l2_count,
                "mt5_display_enabled": mt5_display_enabled,
                "mt5_display_l0_recent_count": mt5_display_l0_recent_count,
                "mt5_display_l1_recent_count": mt5_display_l1_recent_count,
                "mt5_display_l2_recent_count": mt5_display_l2_recent_count,
                "mt5_display_center_recent_count": mt5_display_center_recent_count,
                "mt5_display_bsp_recent_count": mt5_display_bsp_recent_count,
                "higher_level_engine": resolve_higher_level_engine(higher_level_engine),
            })

    total = len(jobs)
    worker_count = min(max(1, int(max_workers)), max(1, total))
    results: list[dict] = []
    completed = 0

    if job_timeout_seconds > 0:
        results = _run_jobs_supervised(
            jobs,
            _mp_worker_safe,
            worker_count,
            float(job_timeout_seconds),
        )
    else:
        from concurrent.futures import ProcessPoolExecutor, as_completed
        with ProcessPoolExecutor(max_workers=worker_count) as executor:
            futures = [executor.submit(_mp_worker_safe, job) for job in jobs]
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                completed += 1

    ok = [r for r in results if r.get("status") == "ok"]
    fail = [r for r in results if r.get("status") != "ok"]
    total_bars = sum(r.get("bars", 0) for r in ok)
    total_elapsed = sum(r.get("elapsed", 0) for r in results)

    return {
        "flow": "ver7_mt5_sync",
        "higher_level_engine": resolve_higher_level_engine(higher_level_engine),
        "authoritative_higher_level_engine": (
            "sidepath_same_level" if resolve_higher_level_engine(higher_level_engine) == "sidepath" else "legacy"
        ),
        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_jobs": total, "ok": len(ok), "failed": len(fail),
        "total_bars": total_bars, "total_elapsed": round(total_elapsed, 1),
        "failed_jobs": fail,
        "results": results,
    }


# ============================================================
# REGRESSION: verify fetch_mt5_klines_chunked matches ver5 semantics
# (no probe, uses symbol_select, reports empty-range)
# ============================================================
def _regression_check_fetch_semantics() -> None:
    """Lightweight source-level regression: probe removed, symbol_select used."""
    import inspect
    src = inspect.getsource(fetch_mt5_klines_chunked)

    # MUST: use symbol_select (not symbol_info) as the gate before fetching
    assert "symbol_select" in src, (
        "REGRESSION: fetch_mt5_klines_chunked must use mt5.symbol_select() "
        "to match ver5 semantics"
    )
    assert "symbol_info" not in src, (
        "REGRESSION: fetch_mt5_klines_chunked must NOT use mt5.symbol_info(); "
        "use symbol_select() instead (ver5 compat)"
    )
    # MUST NOT: have a current-time/recent probe that rejects symbols prematurely
    assert "copy_rates_from" not in src, (
        "REGRESSION: fetch_mt5_klines_chunked must NOT probe with "
        "copy_rates_from(); symbols with no recent bar must still be "
        "allowed to fetch historical data (ver5 compat)"
    )
    # MUST: report when the range fetch yields no data
    assert "No kline data for" in src, (
        "REGRESSION: fetch_mt5_klines_chunked must raise a clear error "
        "when the requested range yields no kline data"
    )
    print("  [regression] fetch_mt5_klines_chunked semantics: OK (ver5-compatible)")


if __name__ == "__main__":
    _regression_check_fetch_semantics()
