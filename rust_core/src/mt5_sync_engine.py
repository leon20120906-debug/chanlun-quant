"""Periodic MT5 sync using the authoritative sidepath through L2."""
from __future__ import annotations

import json
import gzip
import multiprocessing as mp
import os
import re
import subprocess
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from mt5_sync_support.fetch import (
    DEFAULT_FETCH_CHUNK_DAYS,
    DEFAULT_INCREMENTAL_TAIL_L2,
    DEFAULT_INCREMENTAL_WARMUP_DAYS,
    DEFAULT_OVERLAP_DAYS,
    DEFAULT_WINDOW_DAYS,
    build_date_windows,
    fetch_mt5_klines_chunked,
    resolve_incremental_fetch_plan,
    _load_json_if_exists,
)
from mt5_sync_support.io import _write_json_atomic, load_config, resolve_mt5_files_dir
from mt5_sync_support.failure_classification import (
    classify_failure,
    cycle_failure_class,
    exception_failure_details,
)
from mt5_sync_support.frontier_waiting import MarketFrontierWaiting, validate_waiting_result
from mt5_sync_support.runtime_diagnostics import (
    worker_diagnostics, worker_output_log, read_job_progress, report_job_heartbeat, emit_progress,
)
from mt5_sync_support.display import (
    _continuity_issues,
    _stitch_segments,
    canonicalize_sidepath_root_l0_indices,
    normalize_sidepath_root_l0_segments,
)
from mt5_sync_support.stitching import stitch_frozen_completed_l0
from mt5_sync_support.higher_level import (
    _cache_proof_is_valid,
    _bsp_receipt_rules_are_current,
    canonical_market_input_revision,
    resolve_higher_level_engine,
    run_sidepath_high_level,
    _load_sidepath_state,
    _prepare_rule_change_rebaseline,
)
from mt5_sync_support.runtime_lock import SidepathRuntimeGuard
from chan_recursive_engine.production_api import (
    canonical_input_revision,
    mt5_sidepath_algorithm_revision,
)
from mt5_sync_support.job import (
    _copy_transition_cache_if_needed,
    _fetch_symbol_windows,
    _load_previous_display_segments,
    _parse_end_date,
    _parse_start_date,
    _resolve_symbol_fetch_plan,
    _run_symbol_rust_l0,
    _write_kline_cache_and_filter_analysis_rows,
)
from mt5_sync_support import job as sync_job
from mt5_sync_support.mt5_broker import (
    Mt5BrokerError,
    Mt5BrokerTerminalCallFailed,
    Mt5BrokerTimeout,
)

PHASE_ANALYSIS = 0
PHASE_FETCH = 1
PHASE_UNKNOWN = 2


def _analysis_elapsed_for_budget(
    *,
    carried_seconds: float,
    invocation_started: float,
    excluded_fetch_seconds: float,
    now: float | None = None,
) -> float:
    current = time.monotonic() if now is None else float(now)
    return float(carried_seconds) + max(
        0.0,
        current - float(invocation_started) - float(excluded_fetch_seconds),
    )


def _attach_search_checkpoint_progress(failure: dict[str, Any]) -> None:
    """Attach a small, deterministic continuation cursor to a failed row."""
    if not failure.get("resumable"):
        return
    checkpoint = Path(str(failure.get("checkpoint_path") or ""))
    progress_path = checkpoint / "progress.json.gz"
    exception_progress = {}
    if str(failure.get("checkpoint_identity") or ""):
        exception_progress = {
            "checkpoint_identity": str(failure.get("checkpoint_identity") or ""),
            "completed_work_count": int(
                failure.get("checkpoint_completed_work_count") or 0
            ),
            "cache_hits": 0,
            "work_key": "",
            "resume_cursor": str(failure.get("resume_cursor") or ""),
            "stage": str(failure.get("stage") or ""),
        }
    try:
        with gzip.open(progress_path, "rt", encoding="utf-8") as stream:
            raw = json.load(stream)
        if not isinstance(raw, Mapping) or not str(raw.get("checkpoint_identity") or ""):
            raise ValueError("checkpoint progress identity is missing")
        failure["checkpoint_progress"] = {
            "checkpoint_identity": str(raw.get("checkpoint_identity") or ""),
            "completed_work_count": int(raw.get("completed_work_count") or 0),
            "cache_hits": int(raw.get("cache_hits") or 0),
            "work_key": str(raw.get("work_key") or ""),
            "resume_cursor": str(raw.get("resume_cursor") or ""),
            "stage": str(raw.get("stage") or failure.get("stage") or ""),
        }
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        failure["checkpoint_progress_error"] = f"{type(exc).__name__}: {exc}"
        if exception_progress:
            failure["checkpoint_progress"] = exception_progress
        else:
            # A continuation without an authenticated cursor must never loop.
            failure["resumable"] = False
DEFAULT_STAGE_READ_TIMEOUT_SECONDS = 120.0
DEFAULT_FINAL_JOB_WALL_TIMEOUT_SECONDS = 1800.0


def phase_snapshot(_state: Any) -> dict[str, Any]:
    """Legacy fake seam has no shared phase state; use the phase Pipe."""
    return {
        "phase": PHASE_UNKNOWN,
        "generation": 0,
        "phase_started": time.monotonic(),
        "token": "",
        "sequence": 0,
        "analysis_accumulated": 0.0,
        "fetch_accumulated": 0.0,
    }
from mt5_sync_support.sync_receipt import (
    build_receipt,
    closed_tail_fingerprint,
    closed_tail_fingerprint_through,
    load_receipt,
    probe_window,
    receipt_path,
)
from mt5_sync_support.naming import _build_raw_stub, build_symbol_level_stub

DEFAULT_MAX_DEPTH = 2


def _try_sync_receipt_noop(
    *,
    args: dict,
    symbol: str,
    base_level: str,
    symbol_dir: Path,
    mt5_dir: Path,
    legacy_stub: str,
) -> dict[str, Any] | None:
    """Return a published hint without touching the large cache/state files.

    This is a conservative probe, not a cache authority.  A missing/corrupt
    receipt, changed algorithm, failed narrow fetch, changed closed-tail
    fingerprint, or changed publication stat always returns ``None`` so the
    normal causal path performs the full validation and repair.
    """
    probe_started = time.perf_counter()
    probe_timing: dict[str, float] = {
        "sync_probe_load": 0.0,
        "sync_probe_stats": 0.0,
        "sync_probe_fetch": 0.0,
        "sync_probe_fingerprint": 0.0,
        "sync_probe_initialize": 0.0,
        "sync_probe_symbol_select": 0.0,
        "sync_probe_query": 0.0,
        "sync_probe_shutdown": 0.0,
        "sync_receipt_finalize": 0.0,
    }
    if bool(args.get("_force_full")) or str(args.get("higher_level_engine", "sidepath")) != "sidepath":
        return None
    load_started = time.perf_counter()
    receipt = load_receipt(symbol_dir, legacy_stub)
    probe_timing["sync_probe_load"] = max(0.0, time.perf_counter() - load_started)
    if not receipt:
        return None
    if str(receipt.get("symbol") or "").upper() != str(symbol).upper():
        return None
    if str(receipt.get("base_level") or "").upper() != str(base_level).upper():
        return None
    algorithm_revision = mt5_sidepath_algorithm_revision()
    expected_revision = str(os.environ.get("CHAN_EXPECTED_ALGORITHM_REVISION") or "")
    if (str(receipt.get("algorithm_revision") or "") != algorithm_revision
            or (expected_revision and expected_revision != algorithm_revision)):
        return None
    if not _bsp_receipt_rules_are_current(receipt):
        return None
    stats = receipt.get("required_stats")
    if not isinstance(stats, dict):
        return None
    stats_started = time.perf_counter()
    try:
        for key, expected in stats.items():
            if not isinstance(expected, dict) or ":" not in str(key):
                return None
            scope, name = str(key).split(":", 1)
            root = mt5_dir if scope == "mt5" else symbol_dir
            try:
                current = (root / name).stat()
            except OSError:
                return None
            if int(current.st_size) != int(expected.get("size") or -1) or int(current.st_mtime_ns) != int(expected.get("mtime_ns") or -1):
                return None
    finally:
        probe_timing["sync_probe_stats"] = max(0.0, time.perf_counter() - stats_started)
    window = probe_window(
        receipt,
        base_level=base_level,
        end_dt_exclusive=_parse_end_date(args.get("end_date")),
    )
    if window is None:
        return None
    fetch_timings: dict[str, float] = {}
    fetch_started = time.perf_counter()
    fetch_client = args.get("_fetch_client")
    # One request/chunk keeps the probe's existing timeout budget independent
    # of the length of a trading gap.  Failure still falls through normally.
    probe_chunk_days = max(1, (window[1] - window[0]).days + 1)
    try:
        if fetch_client is not None:
            # ``probe_window`` is derived from persisted broker-normalized UTC
            # text.  The shared broker client deliberately preserves the
            # legacy contract where naive datetimes denote workstation-local
            # boundaries, so translate only this narrow receipt probe to
            # local-naive values representing the same UTC instants.  Normal
            # full/incremental fetch ranges keep their existing semantics.
            broker_start = window[0].astimezone().replace(tzinfo=None)
            broker_end = window[1].astimezone().replace(tzinfo=None)
            rows = fetch_client.fetch_rows(
                symbol,
                base_level,
                broker_start,
                broker_end,
                probe_chunk_days,
                request_id=f"{symbol}_{base_level}_probe",
                timeout_seconds=float(args.get("sync_probe_timeout_seconds", 8) or 8),
            )
            client_timings = getattr(fetch_client, "last_timings", {})
            if isinstance(client_timings, dict):
                fetch_timings.update(client_timings)
        else:
            try:
                rows = sync_job.fetch_mt5_klines_chunked(
                    symbol,
                    base_level,
                    window[0],
                    window[1],
                    probe_chunk_days,
                    chunk_timeout_seconds=float(args.get("sync_probe_timeout_seconds", 8) or 8),
                    timings=fetch_timings,
                )
            except TypeError as exc:
                # Historical embedding/fixture fetch seams may not expose the
                # optional timing keyword.  Never skip the real probe; retry the
                # exact same source call without instrumentation only for this
                # signature mismatch.
                if "timings" not in str(exc):
                    raise
                rows = sync_job.fetch_mt5_klines_chunked(
                    symbol,
                    base_level,
                    window[0],
                    window[1],
                    probe_chunk_days,
                    chunk_timeout_seconds=float(args.get("sync_probe_timeout_seconds", 8) or 8),
                )
    except Exception:
        return None
    finally:
        probe_timing["sync_probe_fetch"] = max(0.0, time.perf_counter() - fetch_started)
        for key in ("initialize", "symbol_select", "query", "shutdown"):
            probe_timing[f"sync_probe_{key}"] = float(fetch_timings.get(key) or 0.0)
        if fetch_client is not None:
            probe_timing.update(
                {
                    "fetch_queue_seconds": float(fetch_timings.get("fetch_queue_seconds") or 0.0),
                    "fetch_active_seconds": float(fetch_timings.get("fetch_active_seconds") or 0.0),
                    "fetch_attempt_count": float(fetch_timings.get("fetch_attempt_count") or 0.0),
                    "timeout_phase": str(fetch_timings.get("timeout_phase") or ""),
                    "broker_restart_count": float(getattr(fetch_client, "restart_count", 0) or 0),
                    "worker_pid": float(os.getpid()),
                }
            )
    fingerprint_started = time.perf_counter()
    try:
        fingerprint, latest, _, newer_closed = closed_tail_fingerprint_through(
            rows or [],
            base_level=base_level,
            through_time=receipt.get("latest_closed_time"),
        )
    except Exception:
        return None
    finally:
        probe_timing["sync_probe_fingerprint"] = max(
            0.0, time.perf_counter() - fingerprint_started
            )
    if newer_closed or not latest or fingerprint != str(receipt.get("closed_tail_fingerprint") or ""):
        return None
    hint = receipt.get("result_hint")
    if not isinstance(hint, dict):
        return None
    finalize_started = time.perf_counter()
    result = dict(hint)
    result.update(
        {
            "status": "ok",
            "ok": True,
            "high_level_engine_status": "cache_hit",
            "high_level_update_mode": "stable_noop",
            "high_level_current_bundle_source": "sync_receipt",
            "sync_receipt_fast_path": True,
            "sync_receipt_path": str(receipt_path(symbol_dir, legacy_stub)),
            "stable_cache_candidate": True,
            "rollback_snapshot_bytes_on_disk": 0,
            "rollback_snapshot_in_memory_bytes": 0,
            "rollback_snapshot_method_counts": {},
            "stage_timing": {
                **probe_timing,
                "sync_receipt_probe": max(
                    0.0, time.perf_counter() - probe_started
                ),
            },
        }
    )
    result["stage_timing"]["sync_receipt_finalize"] = max(
        0.0, time.perf_counter() - finalize_started
    )
    return result


def _verified_stable_sidepath_cache_candidate(
    *,
    previous_segments: dict[str, list[dict]],
    symbol: str,
    base_level: str,
    stub: str,
    symbol_dir: Path,
    mt5_dir: Path,
    merged_rows: Sequence[dict],
    previous_state: dict[str, Any] | None,
    proven_closed_revision: str = "",
) -> bool:
    """Prove a same-input sidepath cache hit before rerunning Rust.

    MT5/Rust may choose a different warm-up anchor on a second call even when
    the fetched Kline prefix is byte-identical.  Re-stitching that scratch L0
    can then manufacture a false historical mutation.  A cache hit is safe
    only when the authoritative state, current manifest, reconstructed bundle,
    and contract all bind to the same persisted input; otherwise the caller
    must continue through the normal Rust/incremental path.
    """
    if not previous_state or not previous_segments.get("L0"):
        return False
    audit_dir = symbol_dir / "sidepath_audit"
    current_input_revision = canonical_input_revision(previous_segments["L0"])
    current_market_revision = canonical_market_input_revision(
        merged_rows,
        base_level=base_level,
        rows_are_proven_closed=True,
        proven_closed_revision=proven_closed_revision,
    )
    proof_valid, official_manifest, current_state, _receipt = _cache_proof_is_valid(
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        audit_dir=audit_dir,
        stub=stub,
        current_input_revision=current_input_revision,
        current_market_input_revision=current_market_revision,
        # A new closed market bar requires fresh Rust-native terminal evidence
        # for the high-level observer.  Skip Rust only for the identical bound
        # market input; structural L0 equality alone is insufficient.
        require_market_input_revision=True,
        # Missing/corrupt publication files are repaired by the high-level
        # transactional republisher from the bound compact structure; they do
        # not justify rerunning Rust and risking a different tail seam.
        verify_required_files=False,
    )
    algorithm_revision = mt5_sidepath_algorithm_revision()
    return bool(
        proof_valid
        and str(official_manifest.get("algorithm_revision") or "")
        == algorithm_revision
        and str(current_state.get("algorithm_revision") or "")
        == algorithm_revision
    )


























def _process_symbol_unlocked(args: dict) -> dict:
    """Process one symbol using the V8 full or incremental flow."""
    # Match the supervisor's analysis clock: fetch phases do not consume the
    # analysis/search budget, while in-process full-recompute recursion keeps
    # the analysis already spent by the previous attempt.
    analysis_invocation_started = time.monotonic()
    analysis_elapsed_carried = float(
        args.get("_analysis_elapsed_carried_seconds") or 0.0
    )
    excluded_fetch_seconds = 0.0
    symbol = args["symbol"]
    base_level = args["base_level"]
    output_dir = Path(args["output_dir"])
    mt5_dir = Path(args["mt5_dir"])
    rust_bin = args["rust_bin"]
    window_days = args["window_days"]
    overlap_days = args["overlap_days"]
    fetch_chunk_days = args["fetch_chunk_days"]
    start_date = args["start_date"]
    end_date = args["end_date"]
    fetch_client = args.get("_fetch_client")

    def _emit_phase(phase: str, **extra: Any) -> None:
        sender = args.get("_phase_sender")
        if callable(sender):
            try:
                sender(str(phase), request_id=str(extra.get("request_id") or ""))
            except Exception:
                pass
            return
        # Compatibility path for legacy direct callers/tests.  Production
        # supervised workers use the parent/router duplex Pipe above.
        conn = args.get("_phase_conn")
        if conn is None:
            return
        payload = {
            "event": "phase",
            "phase": str(phase),
            "phase_started_monotonic": time.monotonic(),
            "symbol": symbol,
            "base_level": base_level,
            **extra,
        }
        try:
            conn.send(payload)
        except (EOFError, OSError, ValueError):
            pass

    _emit_phase("analysis")

    rust_timeout = args.get("rust_timeout_seconds", 300)
    higher_level_engine = resolve_higher_level_engine(args.get("higher_level_engine", "sidepath"))

    legacy_stub = build_symbol_level_stub(symbol, base_level)
    raw_stub = _build_raw_stub(symbol, base_level)
    symbol_dir = output_dir / legacy_stub
    symbol_dir.mkdir(parents=True, exist_ok=True)
    mt5_dir.mkdir(parents=True, exist_ok=True)
    old_symbol_dir = output_dir / raw_stub

    # Probe the small receipt before touching combined_klines, state, L0, or
    # the incremental fetch planner.  Any uncertainty falls through to the
    # existing full validation path below.
    probe_fetch_started = time.monotonic()
    _emit_phase("fetch", request_id=f"{symbol}_{base_level}_probe")
    try:
        receipt_noop = None
        runtime_guard = args.get("_sidepath_runtime_guard")
        if not isinstance(runtime_guard, SidepathRuntimeGuard) or not runtime_guard.recovery_happened:
            receipt_noop = _try_sync_receipt_noop(
                args=args,
                symbol=symbol,
                base_level=base_level,
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                legacy_stub=legacy_stub,
            )
    finally:
        _emit_phase("analysis")
        excluded_fetch_seconds += max(0.0, time.monotonic() - probe_fetch_started)
    if receipt_noop is not None:
        if fetch_client is not None:
            receipt_noop.setdefault("stage_timing", {}).update(
                {
                    "queued_seconds": float(args.get("_queued_seconds") or 0.0),
                    "analysis_seconds": 0.0,
                    "broker_restart_count": int(getattr(fetch_client, "restart_count", 0) or 0),
                    "worker_pid": int(os.getpid()),
                }
            )
        print(f"  [{symbol}] exact sync-receipt cache hit", flush=True)
        return receipt_noop

    started = time.monotonic()
    stage_timing: dict[str, float] = {}
    if higher_level_engine == "sidepath":
        stage_timing.update(
            {
                "sync_probe_load": 0.0,
                "sync_probe_stats": 0.0,
                "sync_probe_fetch": 0.0,
                "sync_probe_fingerprint": 0.0,
                "sync_probe_initialize": 0.0,
                "sync_probe_symbol_select": 0.0,
                "sync_probe_query": 0.0,
                "sync_probe_shutdown": 0.0,
                "sync_receipt_finalize": 0.0,
            }
        )
    if fetch_client is not None:
        stage_timing.update(
            {
                "queued_seconds": float(args.get("_queued_seconds") or 0.0),
                "analysis_seconds": 0.0,
                "fetch_queue_seconds": 0.0,
                "fetch_active_seconds": 0.0,
                "fetch_attempt_count": 0,
                "broker_restart_count": int(getattr(fetch_client, "restart_count", 0) or 0),
                "timeout_phase": "",
                "worker_pid": int(os.getpid()),
            }
        )
    progress_path = symbol_dir / f"{legacy_stub}_progress.json"
    mode = ""
    reason = ""
    rule_change_plan = None
    analysis_bars = None

    def _record_stage(stage: str, **extra: Any) -> None:
        payload = {
            "symbol": symbol,
            "base_level": base_level,
            "stage": stage,
            "worker_pid": os.getpid(),
            "stage_timing": dict(stage_timing),
            "mode": mode,
            "reason": reason,
            "rule_change_rebaseline": rule_change_plan is not None,
            "analysis_bars": analysis_bars,
            "diagnostic_stack_path": str(args.get("_diagnostic_stack_path") or ""),
            "diagnostic_trace_path": str(args.get("_diagnostic_trace_path") or ""),
            "elapsed": round(time.monotonic() - started, 1),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            **extra,
        }
        try:
            _write_json_atomic(progress_path, payload, ensure_ascii=False, indent=2)
            trace_path = args.get("_diagnostic_trace_path")
            if trace_path:
                with open(trace_path, "a", encoding="utf-8") as stream:
                    stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _time_stage(name: str, begin: float) -> None:
        elapsed = time.monotonic() - begin
        stage_timing[name] = round(elapsed, 1)
        _record_stage(name, stage_timing=stage_timing)

    def _analysis_elapsed_seconds() -> float:
        return _analysis_elapsed_for_budget(
            carried_seconds=analysis_elapsed_carried,
            invocation_started=analysis_invocation_started,
            excluded_fetch_seconds=excluded_fetch_seconds,
        )

    def _finalize_broker_timing() -> None:
        if fetch_client is None:
            return
        timings = getattr(fetch_client, "last_timings", {})
        if isinstance(timings, dict):
            for key in ("fetch_queue_seconds", "fetch_active_seconds", "stage_write_seconds"):
                value = timings.get(key)
                if isinstance(value, (int, float)):
                    stage_timing[key] = float(value)
            attempts = timings.get("fetch_attempt_count")
            if isinstance(attempts, (int, float)):
                stage_timing["fetch_attempt_count"] = int(attempts)
            stage_timing["timeout_phase"] = str(timings.get("timeout_phase") or "")
        stage_timing["broker_restart_count"] = int(getattr(fetch_client, "restart_count", 0) or 0)
        stage_timing["worker_pid"] = int(os.getpid())
        stage_timing["analysis_seconds"] = round(_analysis_elapsed_seconds(), 6)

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
        previous_sidepath_state = _load_sidepath_state(symbol_dir, legacy_stub)
        rule_change_plan = (
            _prepare_rule_change_rebaseline(
                symbol_dir=symbol_dir, mt5_dir=mt5_dir, stub=legacy_stub,
                previous_state=previous_sidepath_state,
            ) if higher_level_engine == "sidepath" else None
        )
        if rule_change_plan is not None:
            args["_force_full"] = True
            args["_force_full_reason"] = "rule_source_revision_changed_full_history"
            _record_stage("rule_change_rebaseline", **{
                key: value for key, value in rule_change_plan.items()
                if key != "verified_required_files"
            })
        previous_segments = _load_previous_display_segments(
            symbol_dir=symbol_dir,
            old_symbol_dir=old_symbol_dir,
            legacy_stub=legacy_stub,
            raw_stub=raw_stub,
            authoritative_sidepath=higher_level_engine == "sidepath",
            # Fetch planning only needs the compact L2 summary.  L0/L1 are
            # loaded once, after the cache snapshot is opened, so this cycle
            # does not reread or duplicate the display prefix.
            levels=("L2",),
        )

        stage_begin = time.monotonic()
        incremental_plan = _resolve_symbol_fetch_plan(
            symbol=symbol,
            base_level=base_level,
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
        if (
            os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() == "pending_only"
            and mode == "full"
            and rule_change_plan is None
            and (
                previous_segments["L2"]
                or previous_sidepath_state
                or any(path.exists() for path in (
                    symbol_dir / f"{legacy_stub}_L0_to_L4_sidepath_state.json",
                    symbol_dir / f"{legacy_stub}_L0_to_L4_manifest.json",
                    symbol_dir / f"{legacy_stub}_L0.json",
                    symbol_dir / "sidepath_audit" / f"{legacy_stub}_L0_to_L4_sidepath_full.json",
                ))
            )
        ):
            raise RuntimeError(f"pending_only_full_recompute_forbidden_with_existing_history:{reason}")
        fetch_start_dt_used = incremental_plan["fetch_start_dt"]
        print(f"  [{symbol}] {mode}, fetching...", flush=True)

        stage_begin = time.monotonic()
        fetch_budget_started = time.monotonic()
        _emit_phase("fetch", request_id=f"{symbol}_{base_level}_history")
        try:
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
                fetch_client=fetch_client,
            )
        finally:
            _emit_phase("analysis")
            excluded_fetch_seconds += max(0.0, time.monotonic() - fetch_budget_started)
        _time_stage("fetch", stage_begin)

        _record_stage("cache_analysis_start")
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
            performance_timing=stage_timing if higher_level_engine == "sidepath" else None,
        )
        # Incremental cache writes are append-only: the snapshot opened by the
        # writer is the sole logical current view for this cycle.  Do not
        # reread the compatibility file or allocate a second full dict list.
        logical_rows = incremental_plan.get("_logical_rows")
        if not isinstance(logical_rows, list):
            raise RuntimeError("logical cache snapshot missing after cache write")
        current_combined_rows = logical_rows
        analysis_bars = len(analysis_rows)
        _time_stage("cache_analysis", stage_begin)

        # The cache writer has already opened the sole logical Kline snapshot.
        # Load only the lower-level display prefixes needed for stitching and
        # stable-sidepath reuse; L2 was loaded above for planning and is not
        # read a second time here.
        previous_segments.update(_load_previous_display_segments(
            symbol_dir=symbol_dir,
            old_symbol_dir=old_symbol_dir,
            legacy_stub=legacy_stub,
            raw_stub=raw_stub,
            authoritative_sidepath=higher_level_engine == "sidepath",
            levels=("L0", "L1"),
        ))

        # If the exact combined Kline input is unchanged, probe the persisted
        # authoritative sidepath before asking Rust to choose a new warm-up
        # anchor.  Only a fully bound current bundle may take this shortcut;
        # any failed proof falls through to the normal Rust/incremental path.
        stable_cache_candidate = bool(
            higher_level_engine == "sidepath"
            and mode == "incremental"
            and bool(incremental_plan.get("_logical_input_unchanged"))
            and not (
                isinstance(args.get("_sidepath_runtime_guard"), SidepathRuntimeGuard)
                and args["_sidepath_runtime_guard"].recovery_happened
            )
            and _verified_stable_sidepath_cache_candidate(
                previous_segments=previous_segments,
                symbol=symbol,
                base_level=base_level,
                stub=legacy_stub,
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                merged_rows=merged_rows,
                previous_state=previous_sidepath_state,
                proven_closed_revision=str(
                    getattr(getattr(incremental_plan.get("_logical_snapshot"), "proof", None), "closed_merkle_revision", "") or ""
                ),
            )
        )
        stage_begin = time.monotonic()
        if stable_cache_candidate:
            segments = []
        else:
            _record_stage("rust_l0_start")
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
            if stable_cache_candidate:
                full_l0 = list(previous_segments["L0"])
            elif mode == "incremental":
                if os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() == "pending_only":
                    full_l0 = stitch_frozen_completed_l0(previous_segments["L0"], segments)
                else:
                    full_l0 = _stitch_segments(
                        previous_segments["L0"],
                        segments,
                        incremental_plan["requested_replace_start_dt"],
                    )
            else:
                full_l0 = list(segments)
            full_l0 = normalize_sidepath_root_l0_segments(full_l0)
            full_l0 = canonicalize_sidepath_root_l0_indices(
                full_l0,
                current_combined_rows,
            )
            l0_continuity = _continuity_issues(full_l0)
            if mode == "incremental" and l0_continuity:
                if os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() == "pending_only":
                    raise RuntimeError("pending_only_l0_seam_failed_no_full_recompute")
                print(
                    f"  [{symbol}] WARNING: L0 continuity gaps before sidepath; retrying full recompute",
                    flush=True,
                )
                args["_force_full"] = True
                args["_force_full_reason"] = "sidepath_l0_stitch_continuity_gap"
                args["_analysis_elapsed_carried_seconds"] = _analysis_elapsed_seconds()
                return _process_symbol_unlocked(args)

            _record_stage("sidepath_l0_to_l4_start")
            stage_begin = time.monotonic()
            def reload_native_history():
                from tempfile import TemporaryDirectory
                from mt5_sync_support.runtime import run_rust_l0
                with TemporaryDirectory(prefix=".native-", dir=symbol_dir) as scratch:
                    return run_rust_l0(merged_rows, Path(scratch) / "observer.csv",
                                       str(rust_bin), base_level=base_level, timeout_seconds=rust_timeout)

            high_level_result = run_sidepath_high_level(
                full_l0,
                symbol=symbol,
                base_level=base_level,
                stub=legacy_stub,
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                mode="sidepath",
                klines=merged_rows,
                terminal_source=getattr(segments, "terminal_source", None),
                _native_history_loader=reload_native_history if mode == "incremental" else None,
                update_mode=mode,
                force_full=bool(args.get("_force_full")),
                previous_state=previous_sidepath_state,
                rule_change_rebaseline=rule_change_plan is not None,
                kline_snapshot=incremental_plan.get("_logical_snapshot"),
                _closed_klines_proven=True,
                incremental_window_start=(
                    incremental_plan["common_window_start_dt"].strftime("%Y-%m-%d %H:%M:%S")
                    if incremental_plan.get("incremental_scope") == "pending_only"
                    else None
                ),
                _runtime_guard=args.get("_sidepath_runtime_guard"),
                _progress_callback=_record_stage,
                _search_runtime_options=(
                    None
                    if not bool(args.get("analysis_timeouts_enabled", True))
                    else {
                        "total_timeout_seconds": float(
                            args.get("sidepath_l0_to_l4_timeout_seconds") or 0.0
                        ),
                        "mode_budgets_seconds": {
                            "cold_full": float(
                                args.get("sidepath_cold_full_budget_seconds") or 0.0
                            ),
                            "rebaseline": float(
                                args.get("sidepath_rebaseline_budget_seconds") or 0.0
                            ),
                            "incremental": float(
                                args.get("sidepath_incremental_budget_seconds") or 0.0
                            ),
                        },
                        "postprocess_reserve_seconds": float(
                            args.get("sidepath_postprocess_reserve_seconds") or 0.0
                        ),
                        "job_analysis_timeout_seconds": float(
                            args.get("job_analysis_timeout_seconds") or 0.0
                        ),
                        "analysis_elapsed_seconds": _analysis_elapsed_seconds(),
                        "checkpoint_root": str(
                            args.get("sidepath_checkpoint_root")
                            or (output_dir / "_sidepath_search_checkpoints")
                        ),
                    }
                ),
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
            _finalize_broker_timing()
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
                    "local_live_bsp_json": str(published_paths.get("local:live_bsp") or ""),
                },
            }
            result = {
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
                # Preserve the authoritative same-level decision in the
                # adapter result.  The persisted manifest remains the source
                # of truth, but acceptance/embedding callers must be able to
                # distinguish an incremental plan that later fell back from
                # a genuinely published incremental/no-op outcome.
                "high_level_update_mode": str(high_level_result.get("update_mode") or ""),
                "high_level_requires_full_audit": bool(high_level_result.get("requires_full_audit")),
                "high_level_current_bundle_source": str(high_level_result.get("current_bundle_source") or ""),
                "high_level_rollback_method": str(high_level_result.get("rollback_method") or ""),
                "high_level_cache_proof": str(high_level_result.get("cache_proof") or ""),
                "rollback_snapshot_bytes_on_disk": int(
                    high_level_result.get("rollback_snapshot_bytes_on_disk") or 0
                ),
                "rollback_snapshot_in_memory_bytes": int(
                    high_level_result.get("rollback_snapshot_in_memory_bytes") or 0
                ),
                "rollback_snapshot_method_counts": dict(
                    high_level_result.get("rollback_snapshot_method_counts") or {}
                ),
                "high_level_incremental_diagnostics": dict(
                    high_level_result.get("incremental_diagnostics") or {}
                ),
                "incremental_common_window": {
                    "scope": str(incremental_plan.get("incremental_scope") or "legacy"),
                    "start": str(incremental_plan.get("common_window_start_dt") or ""),
                    "end_exclusive": str(incremental_plan.get("common_window_end_dt_exclusive") or ""),
                    "l2_anchor_count": int(incremental_plan.get("common_window_l2_segment_count") or 0),
                    "analysis_kline_count": len(analysis_rows),
                    "structural_warmup_days": int(incremental_plan.get("structural_warmup_days") or 0),
                },
                "sidepath_stage_timing": {
                    key: float(value)
                    for key, value in dict(
                        high_level_result.get("sidepath_stage_timing") or {}
                    ).items()
                    if isinstance(value, (int, float))
                },
                "contract_validation_calls": int(
                    high_level_result.get("contract_validation_calls") or 0
                ),
                "stable_cache_candidate": bool(stable_cache_candidate),
                "cache_snapshot_metrics": dict(
                    getattr(incremental_plan.get("_logical_snapshot"), "metrics", {}) or {}
                ),
                "high_level_engine_quality_gate": dict(high_level_result.get("quality_gate") or {}),
                "high_level_engine_published_count": len(high_level_result.get("published_paths") or {}),
                "official_signal_files": compatibility_manifest["files"],
                "auxiliary_status": signal_status,
                "auxiliary_failures": signal_failures,
                "continuity": {"L0": l0_continuity, "L1": [], "L2": [], "L3": [], "L4": []},
                "stage_timing": stage_timing,
                "elapsed": round(elapsed, 1),
            }
            # Persist only a small, stat-bound receipt after the authoritative
            # publication has committed.  The next exact no-op can validate
            # this object and probe the closed tail without reading the large
            # combined cache or recursive state.
            receipt_finalize_started = time.monotonic()
            try:
                manifest_payload = _load_json_if_exists(
                    symbol_dir / f"{legacy_stub}_L0_to_L4_manifest.json"
                ) or {}
                state_payload = _load_sidepath_state(symbol_dir, legacy_stub) or {}
                required_names: list[str] = []
                for key, raw_path in published_paths.items():
                    if key.endswith(":publication_receipt"):
                        continue
                    if ":" not in str(key):
                        continue
                    scope, _ = str(key).split(":", 1)
                    if scope not in {"local", "mt5", "state"}:
                        continue
                    name = Path(str(raw_path)).name
                    if scope == "state":
                        scope = "local"
                    required_names.append(f"{scope}:{name}")
                required_names.extend(
                    [
                        f"local:{legacy_stub}_L0_to_L4_manifest.json",
                        f"local:{legacy_stub}_L0_to_L4_sidepath_state.json",
                    ]
                )
                receipt = build_receipt(
                    symbol=symbol,
                    base_level=base_level,
                    stub=legacy_stub,
                    result=result,
                    # ``merged_rows`` is the proven-closed analysis return;
                    # receipt closure needs the complete persisted cache so
                    # the current final/open row is not mistaken for a later
                    # closed bar during the next narrow probe.
                    merged_rows=current_combined_rows,
                    proven_closed_rows=merged_rows,
                    algorithm_revision=str(manifest_payload.get("algorithm_revision") or mt5_sidepath_algorithm_revision()),
                    generation_revision=str(manifest_payload.get("generation_revision") or ""),
                    manifest_revision=str(manifest_payload.get("revision") or ""),
                    state_revision=str(state_payload.get("revision") or ""),
                    publication_revision=str(manifest_payload.get("revision") or ""),
                    symbol_dir=symbol_dir,
                    mt5_dir=mt5_dir,
                    required_names=sorted(set(required_names)),
                )
                _write_json_atomic(
                    receipt_path(symbol_dir, legacy_stub),
                    receipt,
                    ensure_ascii=False,
                    indent=2,
                )
                result["sync_receipt_path"] = str(receipt_path(symbol_dir, legacy_stub))
            except Exception as exc:
                # Receipt is an optimization hint only.  Never fail a
                # successful publication because it could not be recorded.
                result["sync_receipt_error"] = f"{type(exc).__name__}: {exc}"
            finally:
                stage_timing["sync_receipt_finalize"] = round(
                    max(0.0, time.monotonic() - receipt_finalize_started),
                    6,
                )
            return result

    except MarketFrontierWaiting as e:
        _record_stage("waiting", waiting_reason=e.waiting_reason,
                      waiting_evidence_path=e.waiting_evidence_path)
        return {
            "symbol": symbol, "base_level": base_level,
            "status": "waiting", "ok": False, "waiting": True,
            "fresh_analysis_completed": False, "mode": "incremental",
            "reason": e.waiting_reason, "waiting_reason": e.waiting_reason,
            "error": str(e), "exception_type": type(e).__name__,
            "failure_class": "market_frontier_blocked",
            "waiting_evidence_path": e.waiting_evidence_path,
            "waiting_evidence_revision": e.waiting_evidence_revision,
            "waiting_evidence_reused": e.waiting_evidence_reused,
            "retained_state_revision": e.retained_state_revision,
            "observed_market_input_revision": e.observed_market_input_revision,
            "bars": 0, "total_bars": 0,
            "higher_level_engine": "sidepath",
            "authoritative_higher_level_engine": "sidepath_same_level",
            "stage_timing": dict(stage_timing),
            "elapsed": round(time.monotonic() - started, 1),
        }
    except Exception as e:
        _record_stage("failed", error=str(e)[:500])
        failure = {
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
            "exception_type": type(e).__name__,
            "elapsed": round(time.monotonic() - started, 1),
        }
        failure["failure_class"] = classify_failure(
            e,
            exception_type=type(e).__name__,
            explicit_class=str(getattr(e, "failure_class", "") or ""),
        )
        failure.update(exception_failure_details(e))
        _attach_search_checkpoint_progress(failure)
        if type(e).__name__ in {"Mt5BrokerTimeout", "Mt5BrokerTerminalCallFailed", "Mt5BrokerStaleGeneration"}:
            failure.update({"broker_timeout": True, "timeout_phase": "fetch"})
        return failure


def process_symbol(args: dict) -> dict:
    """Process one symbol with recovery/lock ownership at the read boundary."""

    resolve_higher_level_engine(args.get("higher_level_engine", "sidepath"))
    symbol = str(args["symbol"])
    base_level = str(args["base_level"])
    output_dir = Path(args["output_dir"])
    mt5_dir = Path(args["mt5_dir"])
    legacy_stub = build_symbol_level_stub(symbol, base_level)
    symbol_dir = output_dir / legacy_stub
    # Directory creation is not a state/cache read.  Establish the namespace
    # before scanning it, then keep the guard through all reads, outcome work,
    # and publication in the unlocked worker.
    symbol_dir.mkdir(parents=True, exist_ok=True)
    mt5_dir.mkdir(parents=True, exist_ok=True)
    guard = SidepathRuntimeGuard.create(symbol_dir, mt5_dir, legacy_stub)
    guard.acquire()
    primary_error: BaseException | None = None
    try:
        guard.recover_and_validate(
            symbol_dir,
            legacy_stub,
        )
        guarded_args = dict(args)
        guarded_args["_sidepath_runtime_guard"] = guard
        return _process_symbol_unlocked(guarded_args)
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        try:
            guard.release()
        except BaseException as release_error:
            if primary_error is not None:
                try:
                    primary_error.add_note(f"sidepath guard release failed: {release_error}")
                except Exception:
                    pass
            else:
                raise


# ============================================================
# MAIN CYCLE – compatibility ProcessPoolExecutor (no per-job kill)
# ============================================================

def _mp_worker_safe(job: dict) -> dict:
    """V8 worker: call process_symbol, return result. No Queue, no shared state."""
    try:
        return process_symbol(job)
    except Exception as e:
        failure = {
            "symbol": job.get("symbol", "?"),
            "base_level": job.get("base_level", "?"),
            "status": "failed",
            "ok": False,
            "error": str(e),
            "traceback": traceback.format_exc(),
            "exception_type": type(e).__name__,
            "elapsed": 0,
        }
        failure["failure_class"] = classify_failure(
            e,
            exception_type=type(e).__name__,
            explicit_class=str(getattr(e, "failure_class", "") or ""),
        )
        failure.update(exception_failure_details(e))
        _attach_search_checkpoint_progress(failure)
        if type(e).__name__ in {"Mt5BrokerTimeout", "Mt5BrokerTerminalCallFailed", "Mt5BrokerStaleGeneration"}:
            failure.update({"broker_timeout": True, "timeout_phase": "fetch"})
        return failure


def _supervised_worker_entry(
    worker_fn,
    job: dict,
    result_conn,
    phase_state,
    broker_channel=None,
    broker_required: bool = False,
    legacy_phase_conn=None,
) -> None:
    """Run one worker with shared phase state and an optional broker slot."""
    job["_phase_state"] = phase_state
    if legacy_phase_conn is not None:
        job["_phase_conn"] = legacy_phase_conn
        try:
            legacy_phase_conn.send({
                "event": "phase",
                "phase": "analysis",
                "phase_started_monotonic": time.monotonic(),
                "symbol": job.get("symbol", "?"),
                "base_level": job.get("base_level", "?"),
            })
        except (EOFError, OSError, ValueError):
            pass
    try:
        if broker_required:
            if not isinstance(broker_channel, (tuple, list)) or len(broker_channel) < 6:
                raise RuntimeError("broker queue channel is unavailable")
            from mt5_sync_support.mt5_broker import Mt5BrokerClient
            request_queue, response_queue, generation_state, slot, stage_root, cycle_id = broker_channel[:6]
            job["_fetch_client"] = Mt5BrokerClient(
                request_queue=request_queue,
                response_queue=response_queue,
                generation_state=generation_state,
                slot=int(slot),
                stage_root=stage_root,
                cycle_id=cycle_id,
                task_key=f"{job.get('symbol', '?')}:{job.get('base_level', '?')}",
                phase_state=phase_state,
                request_timeout_seconds=float(job.get("fetch_chunk_timeout_seconds", 120) or 120),
                restart_count=int(getattr(generation_state, "value", 0) or 0),
            )
        result = worker_fn(job)
        if not isinstance(result, dict):
            result = {
                "symbol": job.get("symbol", "?"),
                "base_level": job.get("base_level", "?"),
                "status": "failed",
                "ok": False,
                "error": "worker returned a non-dict result",
                "elapsed": 0,
            }
    except BaseException as exc:
        result = {
            "symbol": job.get("symbol", "?"),
            "base_level": job.get("base_level", "?"),
            "status": "failed",
            "ok": False,
            "error": str(exc),
            "traceback": traceback.format_exc(),
            "exception_type": type(exc).__name__,
            "elapsed": 0,
        }
        result["failure_class"] = classify_failure(
            exc,
            exception_type=type(exc).__name__,
            explicit_class=str(getattr(exc, "failure_class", "") or ""),
        )
        result.update(exception_failure_details(exc))
        _attach_search_checkpoint_progress(result)
        if type(exc).__name__ in {"Mt5BrokerTimeout", "Mt5BrokerTerminalCallFailed", "Mt5BrokerStaleGeneration"}:
            result.update({"broker_timeout": True, "timeout_phase": "fetch"})
    try:
        result_conn.send(result)
    except BaseException:
        # The parent may have timed out and closed its end of the pipe.
        pass
    finally:
        try:
            result_conn.close()
        except (OSError, ValueError):
            pass
        if legacy_phase_conn is not None:
            try:
                legacy_phase_conn.close()
            except (OSError, ValueError):
                pass

def _timeout_result(job: dict, timeout_seconds: float, elapsed: float, *, expected_pid: int | None = None) -> dict:
    message = f"job timed out after {timeout_seconds:g} seconds"
    progress = read_job_progress(job, expected_pid=expected_pid)
    result = {
        "symbol": job.get("symbol", "?"),
        "base_level": job.get("base_level", "?"),
        "status": "failed",
        "ok": False,
        "mode": "N/A",
        "fetch_start": "",
        "reason": message,
        "error": message,
        "timed_out": True,
        "failure_class": "timeout_or_budget",
        "exception_type": "TimeoutError",
        "last_stage": progress.get("stage", ""),
        "stage_timing": progress.get("stage_timing", {}),
        "sidepath_stage_timing": progress.get("sidepath_stage_timing", {}),
        "diagnostic_stack_path": progress.get("diagnostic_stack_path", ""),
        "diagnostic_trace_path": progress.get("diagnostic_trace_path", ""),
        "timeout_phase": "job",
        "timeout_seconds": timeout_seconds,
        "bars": 0,
        "total_bars": 0,
        "elapsed": round(elapsed, 1),
        "resumable": False,
    }
    result.update(_validated_timeout_checkpoint(job, progress))
    return result


def _validated_timeout_checkpoint(
    job: Mapping[str, Any], progress: Mapping[str, Any]
) -> dict[str, Any]:
    """Recover only completed, content-bound work from the timed-out worker."""
    runtime_progress = progress.get("search_runtime")
    if not isinstance(runtime_progress, Mapping):
        return {}
    identity = str(runtime_progress.get("checkpoint_identity") or "")
    resume_cursor = str(runtime_progress.get("resume_cursor") or "")
    try:
        completed = int(runtime_progress.get("completed_work_count") or 0)
    except (TypeError, ValueError):
        return {}
    if (
        re.fullmatch(r"[0-9a-f]{64}", identity) is None
        or completed <= 0
        or not resume_cursor.startswith(identity + ":")
    ):
        return {}
    checkpoint_root_text = str(job.get("sidepath_checkpoint_root") or "").strip()
    if not checkpoint_root_text:
        return {}
    try:
        from chan_recursive_engine.pipeline import search_runtime as runtime_module

        checkpoint_dir = runtime_module.validated_checkpoint_directory(
            checkpoint_root_text, identity
        )
        if checkpoint_dir is None or not checkpoint_dir.is_dir():
            return {}
        binding_path = checkpoint_dir / "binding.json.gz"
        stored_progress_path = checkpoint_dir / "progress.json.gz"
        binding = runtime_module._decode(runtime_module.SearchRuntime._read(binding_path))
        if not isinstance(binding, Mapping):
            return {}
        scope = binding.get("scope")
        if not isinstance(scope, Mapping):
            return {}
        if str(scope.get("symbol") or "") != str(job.get("symbol") or ""):
            return {}
        if str(scope.get("base_level") or "").upper() != str(
            job.get("base_level") or ""
        ).upper():
            return {}
        stored_progress = runtime_module.SearchRuntime._read(stored_progress_path)
        if not isinstance(stored_progress, Mapping):
            return {}
        if str(stored_progress.get("checkpoint_identity") or "") != identity:
            return {}
        stored_completed = int(stored_progress.get("completed_work_count") or 0)
        stored_cursor = str(stored_progress.get("resume_cursor") or "")
        if stored_completed < completed or not stored_cursor.startswith(identity + ":"):
            return {}
        completed_files = sum(
            1 for path in (checkpoint_dir / "work").glob("*.json.gz") if path.is_file()
        )
        if completed_files < completed:
            return {}
    except (OSError, ValueError, TypeError, json.JSONDecodeError, ImportError):
        return {}
    return {
        "resumable": True,
        "search_status": "incomplete",
        "checkpoint_path": str(checkpoint_dir),
        "checkpoint_identity": identity,
        "checkpoint_completed_work_count": completed,
        "resume_cursor": resume_cursor,
        "stage": str(runtime_progress.get("stage") or progress.get("stage") or ""),
        "checkpoint_progress": {
            "checkpoint_identity": identity,
            "completed_work_count": completed,
            "cache_hits": int(runtime_progress.get("cache_hits") or 0),
            "work_key": str(runtime_progress.get("work_key") or ""),
            "resume_cursor": resume_cursor,
            "stage": str(runtime_progress.get("stage") or progress.get("stage") or ""),
        },
    }


def _mark_job_timeout_progress(job: dict, timeout_seconds: float, elapsed: float, *, expected_pid: int | None = None) -> None:
    """Persist timeout observability without requiring a live worker."""
    try:
        symbol = str(job.get("symbol", "?"))
        base_level = str(job.get("base_level", "?"))
        stub = build_symbol_level_stub(symbol, base_level)
        progress_path = Path(job["output_dir"]) / stub / f"{stub}_progress.json"
        payload = read_job_progress(job, expected_pid=expected_pid)
        previous_stage = payload.get("stage")
        payload.update(
            {
                "symbol": symbol,
                "base_level": base_level,
                "stage": "timeout",
                "last_stage": payload.get("last_stage") or previous_stage or "",
                "timeout_seconds": timeout_seconds,
                "timeout_phase": "analysis",
                "elapsed": round(elapsed, 1),
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        _write_json_atomic(progress_path, payload, ensure_ascii=False, indent=2)
    except Exception:
        # Progress telemetry must never turn a controlled timeout into a cycle error.
        pass


def _process_alive(proc) -> bool:
    try:
        return bool(proc.is_alive())
    except (OSError, ValueError, AttributeError):
        return False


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
    if _process_alive(proc):
        try:
            proc.terminate()
        except (OSError, ValueError, AttributeError):
            pass
    try:
        proc.join(timeout=1.0)
    except (OSError, ValueError, AttributeError):
        pass
    if _process_alive(proc):
        try:
            proc.kill()
        except (AttributeError, OSError, ValueError):
            pass
        try:
            proc.join(timeout=1.0)
        except (OSError, ValueError, AttributeError):
            pass


def _run_jobs_supervised_legacy(
    jobs: Sequence[dict],
    worker_fn,
    max_workers: int,
    timeout: float,
    *,
    broker_supervisor=None,
) -> list[dict]:
    """Run bounded spawn workers with queue broker channels and atomic phases."""
    pending = list(jobs)
    if not pending:
        return []
    worker_count = min(max(1, int(max_workers)), len(pending))
    timeout_seconds = float(timeout)
    context = mp.get_context("spawn")
    active: dict[int, dict[str, Any]] = {}
    results: list[dict] = []
    restart_failure: dict[str, Any] = {"error": None}
    worker_channels_fn = getattr(broker_supervisor, "worker_channels", None) if broker_supervisor is not None else None
    broker_required = bool(broker_supervisor is not None and callable(worker_channels_fn))
    # Existing probes without queue channels retain a compatibility phase pipe;
    # real broker workers never use it.
    legacy_phase = bool(broker_supervisor is not None and not broker_required)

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
            "exception_type": "RuntimeError",
            "failure_class": classify_failure(error, exception_type="RuntimeError"),
        }

    def _close_record(record: dict[str, Any]) -> None:
        if record.get("_closed"):
            return
        record["_closed"] = True
        for key in ("conn", "phase_conn"):
            conn = record.get(key)
            if conn is not None:
                try:
                    conn.close()
                except (OSError, ValueError):
                    pass
        proc = record.get("proc")
        if proc is not None:
            try:
                proc.join(timeout=0.2)
            except (OSError, ValueError, AttributeError):
                pass
            if _process_alive(proc):
                _terminate_process_tree(proc)
            try:
                proc.close()
            except (OSError, ValueError, AttributeError):
                pass

    def _slot_for_new_job() -> int:
        used = {int(record.get("slot", -1)) for record in active.values()}
        for slot in range(worker_count):
            if slot not in used:
                return slot
        return len(used)

    def _start_jobs() -> None:
        while pending and len(active) < worker_count:
            job = pending.pop(0)
            queued_at = job.pop("_queued_at_monotonic", None)
            if isinstance(queued_at, (int, float)):
                job["_queued_seconds"] = max(0.0, time.monotonic() - float(queued_at))
            # Worker-local state/endpoint objects from an interrupted attempt
            # must never be reused across generations.
            job.pop("_phase_state", None)
            job.pop("_phase_conn", None)
            if broker_required:
                job.pop("_fetch_client", None)
            slot = _slot_for_new_job()
            generation = int(getattr(broker_supervisor, "generation", getattr(broker_supervisor, "restart_count", 0)) or 0) if broker_supervisor is not None else 0
            phase_state = None
            broker_channel = worker_channels_fn(slot) if broker_required else None
            parent_conn, child_conn = context.Pipe(duplex=False)
            phase_parent = phase_child = None
            if legacy_phase:
                phase_parent, phase_child = context.Pipe(duplex=False)
            proc = context.Process(
                target=_supervised_worker_entry,
                args=(worker_fn, job, child_conn, phase_state, broker_channel, broker_required, phase_child),
            )
            proc_started = False
            try:
                proc.start()
                proc_started = True
                child_conn.close()
                if phase_child is not None:
                    phase_child.close()
                started = time.monotonic()
                active[id(proc)] = {
                    "job": job,
                    "proc": proc,
                    "conn": parent_conn,
                    "phase_conn": phase_parent,
                    "phase_state": phase_state,
                    "slot": slot,
                    "task_key": f"{job.get('symbol', '?')}:{job.get('base_level', '?')}",
                    "started": started,
                    "phase": "analysis",
                    "phase_started": started,
                    "analysis_elapsed": 0.0,
                    "fetch_elapsed": 0.0,
                    "broker_deadline": None,
                    "broker_generation": generation,
                    # A malformed phase state must not spin forever.  Normal
                    # analysis timeout remains the primary deadline.
                    "wall_deadline": (
                        started + max(timeout_seconds * 2.0, timeout_seconds + 120.0, 120.0)
                        if bool(job.get("analysis_timeouts_enabled", True))
                        else None
                    ),
                }
            except KeyboardInterrupt:
                if proc_started:
                    _terminate_process_tree(proc)
                for conn in (parent_conn, child_conn, phase_parent, phase_child):
                    if conn is not None:
                        try:
                            conn.close()
                        except (OSError, ValueError):
                            pass
                raise
            except Exception as exc:
                if proc_started:
                    _terminate_process_tree(proc)
                for conn in (parent_conn, child_conn, phase_parent, phase_child):
                    if conn is not None:
                        try:
                            conn.close()
                        except (OSError, ValueError):
                            pass
                results.append(_failure(job, f"failed to start job: {exc}"))

    def _phase_name(code: int) -> str:
        return "fetch" if code == PHASE_FETCH else "unknown" if code == PHASE_UNKNOWN else "analysis"

    def _drain_legacy_phase(record: dict[str, Any], now: float) -> None:
        conn = record.get("phase_conn")
        if conn is None:
            return
        while True:
            try:
                if not conn.poll():
                    break
                event = conn.recv()
            except (EOFError, OSError, ValueError):
                break
            if not isinstance(event, dict) or event.get("event") != "phase":
                continue
            previous = str(record.get("phase") or "analysis")
            previous_started = float(record.get("phase_started") or now)
            if previous == "analysis":
                record["analysis_elapsed"] = float(record.get("analysis_elapsed") or 0.0) + max(0.0, now - previous_started)
            elif previous == "fetch":
                record["fetch_elapsed"] = float(record.get("fetch_elapsed") or 0.0) + max(0.0, now - previous_started)
            record["phase"] = str(event.get("phase") or "unknown")
            record["phase_started"] = float(event.get("phase_started_monotonic") or now)
            if event.get("request_id"):
                record["legacy_request_id"] = str(event["request_id"])

    def _refresh_phase(record: dict[str, Any], now: float) -> dict[str, Any]:
        _drain_legacy_phase(record, now)
        snap = phase_snapshot(record.get("phase_state"))
        if record.get("phase_conn") is None:
            record["phase"] = _phase_name(int(snap.get("phase", PHASE_UNKNOWN)))
            record["phase_started"] = float(snap.get("phase_started") or now)
            record["analysis_elapsed"] = float(snap.get("analysis_accumulated") or 0.0)
            record["fetch_elapsed"] = float(snap.get("fetch_accumulated") or 0.0)
        return snap

    def _analysis_elapsed(record: dict[str, Any], now: float) -> float:
        snap = _refresh_phase(record, now)
        elapsed = float(record.get("analysis_elapsed") or 0.0)
        if str(record.get("phase") or "analysis") == "analysis":
            elapsed += max(0.0, now - float(record.get("phase_started") or now))
        elif record.get("phase_conn") is None:
            elapsed = float(snap.get("analysis_accumulated") or 0.0)
        return elapsed

    def _event_matches(record: dict[str, Any], event: Mapping[str, Any]) -> bool:
        current_generation = int(getattr(broker_supervisor, "generation", getattr(broker_supervisor, "restart_count", 0)) or 0) if broker_supervisor is not None else 0
        if "generation" in event:
            try:
                if int(event.get("generation") or 0) != current_generation:
                    return False
            except (TypeError, ValueError):
                return False
        if "slot" in event:
            try:
                if int(event.get("slot") or 0) != int(record.get("slot", -1)):
                    return False
            except (TypeError, ValueError):
                return False
        request_id = str(event.get("request_id") or "")
        if request_id:
            snap = phase_snapshot(record.get("phase_state"))
            token = str(snap.get("token") or record.get("legacy_request_id") or "")
            if token and token != request_id:
                return False
        task_key = str(event.get("task_key") or "")
        if task_key and task_key != str(record.get("task_key") or ""):
            return False
        if event.get("symbol") and str(event.get("symbol")) != str(record["job"].get("symbol") or ""):
            return False
        if event.get("base_level") and str(event.get("base_level")) != str(record["job"].get("base_level") or ""):
            return False
        return True

    def _restart_and_requeue_fetch(event: Mapping[str, Any], reason: str, *, skip_token: int | None = None) -> bool:
        if broker_supervisor is None:
            return False
        affected = [
            (token, record) for token, record in list(active.items())
            if token != skip_token and str(record.get("phase") or "analysis") == "fetch" and _event_matches(record, event)
        ]
        # A broker session failure invalidates every in-flight fetch in this
        # generation, even if the terminal event carried only one request id.
        if not affected and str(event.get("event") or "") in {"terminal_call_failed", "broker_restart", "timeout"}:
            affected = [
                (token, record) for token, record in list(active.items())
                if token != skip_token and str(record.get("phase") or "analysis") == "fetch"
            ]
        try:
            new_client = broker_supervisor.restart()
        except Exception as exc:
            restart_failure["error"] = f"{type(exc).__name__}: {exc}"
            for token, record in affected:
                if token not in active:
                    continue
                active.pop(token, None)
                job = record["job"]
                _terminate_process_tree(record["proc"])
                _close_record(record)
                failure = _failure(job, f"broker restart failed: {type(exc).__name__}: {exc}")
                failure.update({"broker_timeout": True, "timeout_phase": "fetch", "broker_restart_count": int(getattr(broker_supervisor, "restart_count", 0) or 0)})
                results.append(failure)
            return bool(affected)
        # Legacy probes use a template endpoint; queue workers bind their slot
        # to the shared generation state at process start instead.
        if not broker_required:
            for pending_job in pending:
                pending_job["_fetch_client"] = new_client
        to_requeue: list[dict[str, Any]] = []
        for token, record in affected:
            if token not in active:
                continue
            active.pop(token, None)
            job = record["job"]
            _terminate_process_tree(record["proc"])
            _close_record(record)
            retries = int(job.get("_broker_retry_count") or 0)
            if retries < 1:
                job["_broker_retry_count"] = retries + 1
                if not broker_required:
                    job["_fetch_client"] = new_client
                to_requeue.append(job)
            else:
                failure = _failure(job, f"broker {reason} after one retry")
                fetch_elapsed = float(record.get("fetch_elapsed") or 0.0)
                if str(record.get("phase") or "") == "fetch":
                    fetch_elapsed += max(0.0, time.monotonic() - float(record.get("phase_started") or time.monotonic()))
                failure.update({
                    "broker_timeout": True,
                    "timeout_phase": "fetch",
                    "fetch_elapsed_seconds": round(fetch_elapsed, 6),
                    "broker_restart_count": int(getattr(broker_supervisor, "restart_count", 0) or 0),
                })
                results.append(failure)
        pending[0:0] = to_requeue
        return bool(affected)

    def _handle_worker_result(token: int, record: dict[str, Any], result: dict[str, Any]) -> tuple[bool, bool]:
        """Return (suppress_result, received)."""
        job = record["job"]
        suppress = False
        if broker_supervisor is not None and result.get("broker_timeout"):
            retries = int(job.get("_broker_retry_count") or 0)
            if retries < 1:
                restart_failure["error"] = None
                _restart_and_requeue_fetch(
                    {"event": "broker_restart", "symbol": job.get("symbol"), "base_level": job.get("base_level"), "slot": record.get("slot")},
                    "worker_reported_timeout",
                    skip_token=token,
                )
                if restart_failure.get("error"):
                    result["broker_restart_error"] = restart_failure["error"]
                    return False, True
                job["_broker_retry_count"] = retries + 1
                if not broker_required:
                    job["_fetch_client"] = getattr(broker_supervisor, "client", None)
                pending.insert(0, job)
                suppress = True
        return suppress, True

    try:
        while pending or active:
            _start_jobs()
            made_progress = False
            now = time.monotonic()
            for record in list(active.values()):
                _refresh_phase(record, now)
            if broker_supervisor is not None:
                poll_events = getattr(broker_supervisor, "poll_events", None)
                events = poll_events() if callable(poll_events) else []
                for event in events:
                    if not isinstance(event, Mapping):
                        continue
                    event_type = str(event.get("event") or "")
                    matching = [record for record in list(active.values()) if _event_matches(record, event)]
                    if event_type == "chunk_start":
                        deadline = event.get("deadline_monotonic")
                        if isinstance(deadline, (int, float)):
                            for record in matching:
                                _refresh_phase(record, now)
                                # Legacy probes do not carry the request token;
                                # their symbol/base event is the phase signal.
                                if legacy_phase and not event.get("request_id"):
                                    record["phase"] = "fetch"
                                    record["phase_started"] = now
                                if str(record.get("phase") or "") == "fetch":
                                    record["broker_deadline"] = float(deadline)
                    elif event_type in {"chunk_done", "request_done", "request_error", "stale_request"}:
                        for record in matching:
                            record["broker_deadline"] = None
                    elif event_type == "terminal_call_failed" and matching:
                        if _restart_and_requeue_fetch(event, "terminal_call_failed"):
                            made_progress = True
                            break
                if made_progress:
                    continue
            now = time.monotonic()
            if broker_supervisor is not None:
                deadline_record = None
                for token, record in list(active.items()):
                    if token not in active:
                        continue
                    _refresh_phase(record, now)
                    deadline = record.get("broker_deadline")
                    if isinstance(deadline, (int, float)) and now >= float(deadline) and str(record.get("phase") or "") == "fetch":
                        deadline_record = (token, record)
                        record["broker_deadline"] = None
                        break
                if deadline_record is not None:
                    token, record = deadline_record
                    if _restart_and_requeue_fetch({"event": "timeout", "slot": record.get("slot"), "symbol": record["job"].get("symbol"), "base_level": record["job"].get("base_level")}, "timeout"):
                        made_progress = True
                        continue
            for token, record in list(active.items()):
                if token not in active:
                    continue
                proc = record["proc"]
                conn = record["conn"]
                job = record["job"]
                now = time.monotonic()
                _refresh_phase(record, now)
                received = False
                result: dict[str, Any] | None = None
                try:
                    has_result = conn.poll()
                except (OSError, ValueError):
                    has_result = False
                if has_result:
                    try:
                        candidate = conn.recv()
                        result = candidate if isinstance(candidate, dict) else _failure(job, "worker returned a non-dict result")
                    except (EOFError, OSError, ValueError) as exc:
                        result = _failure(job, f"worker result pipe failed: {exc}")
                    received = True
                elif not _process_alive(proc):
                    try:
                        proc.join(timeout=0.2)
                    except (OSError, ValueError, AttributeError):
                        pass
                    try:
                        has_result = conn.poll()
                    except (EOFError, OSError, ValueError):
                        has_result = False
                    if has_result:
                        try:
                            candidate = conn.recv()
                            result = candidate if isinstance(candidate, dict) else _failure(job, "worker returned a non-dict result")
                        except (EOFError, OSError, ValueError) as exc:
                            result = _failure(job, f"worker result pipe failed: {exc}")
                    else:
                        result = _failure(job, "worker exited without returning a result")
                    received = True
                elif (
                    bool(job.get("analysis_timeouts_enabled", True))
                    and timeout_seconds > 0
                    and _analysis_elapsed(record, now) >= timeout_seconds
                ):
                    elapsed = _analysis_elapsed(record, now)
                    _terminate_process_tree(proc)
                    _mark_job_timeout_progress(job, timeout_seconds, elapsed)
                    result = _timeout_result(job, timeout_seconds, elapsed)
                    result["timeout_phase"] = "analysis"
                    result["analysis_elapsed"] = round(elapsed, 6)
                    received = True
                elif (
                    bool(job.get("analysis_timeouts_enabled", True))
                    and isinstance(record.get("wall_deadline"), (int, float))
                    and now >= float(record["wall_deadline"])
                ):
                    phase = str(record.get("phase") or "unknown")
                    result = _failure(job, f"worker exceeded bounded {phase} wall deadline")
                    result.update({"timed_out": True, "timeout_phase": phase, "elapsed": round(now - float(record.get("started") or now), 6)})
                    _terminate_process_tree(proc)
                    received = True
                if received and result is not None:
                    suppress, _ = _handle_worker_result(token, record, result)
                    if not suppress:
                        results.append(result)
                    active.pop(token, None)
                    _close_record(record)
                    made_progress = True
            if active and not made_progress:
                time.sleep(0.02)
    finally:
        for record in list(active.values()):
            _terminate_process_tree(record["proc"])
            _close_record(record)
        active.clear()
    return results


def _router_process_alive(proc) -> bool:
    try:
        return bool(proc.is_alive())
    except (OSError, ValueError, AttributeError):
        return False


def _router_worker_entry(
    worker_fn,
    job: dict,
    worker_conn,
    slot: int,
    broker_config: Mapping[str, Any] | None,
    broker_required: bool,
) -> None:
    """Worker endpoint: phase/fetch RPCs go only to the parent router."""
    sequence = 0

    def _send_phase(phase: str, *, request_id: str = "") -> None:
        nonlocal sequence
        sequence += 1
        payload = {
            "kind": "phase",
            "seq": sequence,
            "phase": str(phase),
            "request_id": str(request_id or ""),
            "timestamp_monotonic": time.monotonic(),
            "symbol": str(job.get("symbol") or "?"),
            "base_level": str(job.get("base_level") or "?"),
        }
        try:
            worker_conn.send(payload)
        except (EOFError, OSError, ConnectionError, ValueError):
            pass

    job["_phase_sender"] = _send_phase
    # Legacy test workers may still inspect this key; production process_symbol
    # takes _phase_sender first and never uses a shared phase object.
    job["_phase_conn"] = worker_conn
    _send_phase("analysis")
    try:
        if broker_required:
            if not isinstance(broker_config, Mapping):
                raise Mt5BrokerError("broker router unavailable; refusing direct MT5 fallback")
            from mt5_sync_support.mt5_broker import Mt5BrokerClient
            job["_fetch_client"] = Mt5BrokerClient(
                worker_conn=worker_conn,
                stage_root=str(broker_config["stage_root"]),
                cycle_id=str(broker_config["cycle_id"]),
                generation=int(broker_config["generation"]),
                slot=int(slot),
                task_key=f"{job.get('symbol', '?')}:{job.get('base_level', '?')}",
                phase_sender=_send_phase,
                request_timeout_seconds=float(job.get("fetch_chunk_timeout_seconds", broker_config.get("request_timeout_seconds", 120)) or 120),
                restart_count=int(broker_config.get("restart_count", 0) or 0),
            )
        with worker_diagnostics(job):
            with worker_output_log(job):
                result = worker_fn(job)
        if not isinstance(result, dict):
            result = {
                "symbol": job.get("symbol", "?"),
                "base_level": job.get("base_level", "?"),
                "status": "failed",
                "ok": False,
                "error": "worker returned a non-dict result",
                "exception_type": "RuntimeError",
                "failure_class": "unknown",
                "elapsed": 0,
            }
    except BaseException as exc:
        result = {
            "symbol": job.get("symbol", "?"),
            "base_level": job.get("base_level", "?"),
            "status": "failed",
            "ok": False,
            "error": str(exc),
            "traceback": traceback.format_exc(),
            "exception_type": type(exc).__name__,
            "failure_class": classify_failure(
                exc,
                exception_type=type(exc).__name__,
                explicit_class=str(getattr(exc, "failure_class", "") or ""),
            ),
            "elapsed": 0,
        }
        result.update(exception_failure_details(exc))
        _attach_search_checkpoint_progress(result)
        if type(exc).__name__ in {"Mt5BrokerTimeout", "Mt5BrokerTerminalCallFailed", "Mt5BrokerStaleGeneration"}:
            result.update({"broker_timeout": True, "timeout_phase": "fetch"})
    try:
        worker_conn.send({"kind": "result", "result": result})
    except (EOFError, OSError, ConnectionError, ValueError):
        pass
    finally:
        try:
            worker_conn.close()
        except Exception:
            pass


def _run_jobs_router(
    jobs: Sequence[dict],
    worker_fn,
    max_workers: int,
    timeout: float,
    *,
    broker_supervisor=None,
    progress_callback=None,
) -> list[dict]:
    """Parent router for worker RPCs and one generation-scoped broker Pipe."""
    pending_jobs = list(jobs)
    if not pending_jobs:
        return []
    # Give every router-owned job a stable identity before any worker starts.
    # Results are keyed by this value rather than by a symbol string because a
    # caller may submit the same symbol/level more than once while debugging.
    used_job_ids: set[str] = set()
    for index, job in enumerate(pending_jobs):
        candidate = str(
            job.get("job_id")
            or job.get("_router_job_id")
            or f"{job.get('symbol', '?')}:{job.get('base_level', '?')}:{index}"
        )
        if candidate in used_job_ids:
            candidate = f"{candidate}#{index}"
        used_job_ids.add(candidate)
        job["_router_job_id"] = candidate
    worker_count = min(max(1, int(max_workers)), len(pending_jobs))
    analysis_timeout = float(timeout)
    context = mp.get_context("spawn")
    active: dict[int, dict[str, Any]] = {}
    pending_rpcs: list[dict[str, Any]] = []
    broker_busy: dict[str, Any] | None = None
    results: list[dict[str, Any]] = []
    replied_rpc_ids: set[str] = set()
    broker_required = broker_supervisor is not None
    broker_config = broker_supervisor.router_channels() if broker_required and callable(getattr(broker_supervisor, "router_channels", None)) else None
    # The stage-read and final-wall clocks are parent-owned.  They are carried
    # on each job so the manifest exposes the exact values used for the cycle.
    stage_read_timeout_seconds = max(
        0.05,
        max(
            [
                float(job.get("stage_read_timeout_seconds") or DEFAULT_STAGE_READ_TIMEOUT_SECONDS)
                for job in pending_jobs
            ]
            or [DEFAULT_STAGE_READ_TIMEOUT_SECONDS]
        ),
    )
    enabled_final_wall_timeouts = [
        float(job.get("final_job_wall_timeout_seconds") or DEFAULT_FINAL_JOB_WALL_TIMEOUT_SECONDS)
        for job in pending_jobs
        if bool(job.get("analysis_timeouts_enabled", True))
    ]
    final_job_wall_timeout_seconds = (
        max(0.05, max(enabled_final_wall_timeouts))
        if enabled_final_wall_timeouts
        else 0.0
    )
    broker_fatal_error: str | None = None
    orphan_stage_paths: list[str] = []

    def _job_id(job: Mapping[str, Any]) -> str:
        return str(
            job.get("_router_job_id")
            or job.get("job_id")
            or f"{job.get('symbol', '?')}:{job.get('base_level', '?')}"
        )

    def _failure(job: Mapping[str, Any], error: str, *, timeout_phase: str = "") -> dict[str, Any]:
        payload = {
            "job_id": _job_id(job),
            "symbol": job.get("symbol", "?"),
            "base_level": job.get("base_level", "?"),
            "status": "failed",
            "ok": False,
            "mode": "N/A",
            "fetch_start": "",
            "reason": str(error),
            "error": str(error),
            "bars": 0,
            "total_bars": 0,
            "elapsed": 0,
            "exception_type": "TimeoutError" if timeout_phase else "RuntimeError",
        }
        if timeout_phase:
            payload.update({"timed_out": True, "timeout_phase": timeout_phase})
        payload["failure_class"] = classify_failure(
            error,
            exception_type=str(payload["exception_type"]),
            timed_out=bool(timeout_phase),
        )
        return payload

    def _normalise_result(record: Mapping[str, Any], result: Any) -> dict[str, Any]:
        if not isinstance(result, dict):
            result = _failure(record["job"], "worker returned a non-dict result")
        payload = dict(result)
        # The parent, not an untrusted worker payload, owns result identity.
        payload["job_id"] = _job_id(record["job"])
        return payload

    def _close_record(record: dict[str, Any]) -> None:
        if record.get("_closed"):
            return
        record["_closed"] = True
        conn = record.get("conn")
        if conn is not None:
            try:
                conn.close()
            except (OSError, ValueError):
                pass
        proc = record.get("proc")
        if proc is not None:
            try:
                proc.join(timeout=0.2)
            except (OSError, ValueError, AttributeError):
                pass
            if _router_process_alive(proc):
                _terminate_process_tree(proc)
            try:
                proc.close()
            except (OSError, ValueError, AttributeError):
                pass

    def _cleanup_stage_for_record(record: Mapping[str, Any]) -> None:
        """Record an opaque orphan path; never touch the filesystem here."""
        metadata = record.get("stage_read_rpc")
        if not isinstance(metadata, Mapping):
            return
        raw_path = str(metadata.get("stage_path") or "")
        if not raw_path:
            return
        if raw_path not in orphan_stage_paths:
            orphan_stage_paths.append(raw_path)

    def _free_slot() -> int:
        used = {int(record.get("slot", -1)) for record in active.values()}
        for slot in range(worker_count):
            if slot not in used:
                return slot
        return len(used)

    def _spawn_jobs() -> None:
        if broker_required and broker_fatal_error:
            return
        while pending_jobs and len(active) < worker_count:
            job = pending_jobs.pop(0)
            queued_at = job.pop("_queued_at_monotonic", None)
            if isinstance(queued_at, (int, float)):
                job["_queued_seconds"] = max(0.0, time.monotonic() - float(queued_at))
            for key in ("_phase_state", "_phase_conn", "_fetch_client", "_phase_sender"):
                job.pop(key, None)
            slot = _free_slot()
            parent_conn, child_conn = context.Pipe(duplex=True)
            proc = context.Process(
                target=_router_worker_entry,
                args=(worker_fn, job, child_conn, slot, broker_config, broker_required),
                name=f"mt5-analysis-{job.get('symbol', '?')}-{slot}",
            )
            started = time.monotonic()
            try:
                proc.start()
                child_conn.close()
                active[id(proc)] = {
                    "job": job,
                    "proc": proc,
                    "conn": parent_conn,
                    "slot": slot,
                    "token": id(proc),
                    "started": started,
                    "phase": "analysis",
                    "phase_started": started,
                    "analysis_elapsed": 0.0,
                    "fetch_elapsed": 0.0,
                    "stage_read_elapsed": 0.0,
                    "last_seq": 0,
                    "last_progress": started,
                    "phase_known": True,
                    "unknown_since": None,
                    "rpc": None,
                    "stage_read_rpc": None,
                    "stage_read_deadline": None,
                    "stage_read_active": False,
                    "terminal": False,
                    "hard_wall_deadline": (
                        started + final_job_wall_timeout_seconds
                        if bool(job.get("analysis_timeouts_enabled", True))
                        else None
                    ),
                }
                emit_progress(progress_callback, "job_started", job,
                              worker_pid=proc.pid, started_monotonic=started)
            except Exception as exc:
                try:
                    parent_conn.close(); child_conn.close(); proc.close()
                except Exception:
                    pass
                failure = _failure(job, f"failed to start job: {exc}")
                results.append(failure)
                emit_progress(progress_callback, "job_finished", job, result=failure, elapsed=0.0)

    def _mark_unknown(record: dict[str, Any], now: float | None = None) -> None:
        """Enter UNKNOWN once; repeated broken-pipe errors do not reset it."""
        timestamp = time.monotonic() if now is None else float(now)
        if record.get("unknown_since") is None:
            record["unknown_since"] = timestamp
        record["phase_known"] = False
        record["phase"] = "unknown"

    def _apply_phase(record: dict[str, Any], event: Mapping[str, Any]) -> None:
        try:
            seq = int(event.get("seq"))
            timestamp = float(event.get("timestamp_monotonic"))
        except (TypeError, ValueError):
            _mark_unknown(record)
            return
        if seq <= int(record.get("last_seq") or 0):
            return
        now = time.monotonic()
        previous_phase = str(record.get("phase") or "unknown")
        previous_started = float(record.get("phase_started") or now)
        event_time = max(previous_started, timestamp)
        elapsed = max(0.0, event_time - previous_started)
        if previous_phase == "analysis":
            record["analysis_elapsed"] = float(record.get("analysis_elapsed") or 0.0) + elapsed
        elif previous_phase == "fetch":
            record["fetch_elapsed"] = float(record.get("fetch_elapsed") or 0.0) + elapsed
        elif previous_phase == "stage_read":
            record["stage_read_elapsed"] = float(record.get("stage_read_elapsed") or 0.0) + elapsed
        if seq != int(record.get("last_seq") or 0) + 1:
            _mark_unknown(record, now)
        else:
            phase = str(event.get("phase") or "")
            if phase not in {"analysis", "fetch", "stage_read"}:
                _mark_unknown(record, now)
            else:
                record["phase_known"] = True
                record["phase"] = phase
                record["unknown_since"] = None
        record["phase_started"] = event_time
        record["last_seq"] = seq
        if record.get("phase_known"):
            record["last_progress"] = now
        if record["phase"] == "fetch" and event.get("request_id"):
            record["phase_request_id"] = str(event.get("request_id"))
        if record["phase"] == "stage_read":
            record["stage_read_active"] = True
        elif record["phase"] == "analysis" and record.get("stage_read_active"):
            # Only a strictly ordered analysis event clears the watchdog.
            record["stage_read_active"] = False
            record["stage_read_deadline"] = None
            record["stage_read_rpc"] = None

    def _analysis_elapsed(record: Mapping[str, Any], now: float) -> float:
        elapsed = float(record.get("analysis_elapsed") or 0.0)
        if str(record.get("phase") or "unknown") == "analysis":
            elapsed += max(0.0, now - float(record.get("phase_started") or now))
        return elapsed

    def _send_rpc_response(rpc: dict[str, Any], response: Mapping[str, Any]) -> None:
        rpc_id = str(rpc.get("rpc_id") or "")
        if not rpc_id or rpc_id in replied_rpc_ids:
            return
        replied_rpc_ids.add(rpc_id)
        record = rpc.get("record")
        if record is None or record.get("_closed"):
            return
        payload = {"kind": "broker_response", "rpc_id": rpc_id, **dict(response)}
        try:
            record["conn"].send(payload)
        except (EOFError, OSError, ConnectionError, ValueError):
            pass

    def _clear_rpc(rpc: dict[str, Any]) -> None:
        record = rpc.get("record")
        if record is not None and record.get("rpc") is rpc:
            record["rpc"] = None
        if broker_busy is rpc:
            # Nonlocal assignment is handled by callers; this helper only
            # clears the record binding.
            pass

    def _rpc_matches_record(rpc: Mapping[str, Any], record: Mapping[str, Any]) -> bool:
        if rpc.get("record") is record:
            return True
        token = str(record.get("token") or "")
        if token and str(rpc.get("worker_token") or "") == token:
            return True
        rpc_id = str(record.get("rpc_id") or "")
        return bool(rpc_id and rpc_id == str(rpc.get("rpc_id") or ""))

    def _detach_busy_rpc(busy: dict[str, Any]) -> None:
        """Atomically detach a failed generation before opening the breaker."""
        nonlocal broker_busy
        if broker_busy is busy:
            broker_busy = None
        busy["failed_generation"] = True
        record = busy.get("record")
        if record is not None and record.get("rpc") is busy:
            record["rpc"] = None
            record["rpc_id"] = ""
            record["failed_broker_generation"] = int(getattr(broker_supervisor, "generation", 0) or 0)

    def _revoke_record_rpc(record: dict[str, Any], reason: str) -> None:
        """Remove a worker's queued/busy RPC before its Pipe is closed.

        A busy request owns the broker's terminal C call.  It is never retried
        after its worker is finalized: the generation is hard-restarted first
        so an orphaned call cannot continue into the next FIFO request.
        """
        nonlocal broker_busy
        matched_pending = [rpc for rpc in list(pending_rpcs) if _rpc_matches_record(rpc, record)]
        if matched_pending:
            pending_rpcs[:] = [rpc for rpc in pending_rpcs if rpc not in matched_pending]
        busy = broker_busy if broker_busy is not None and _rpc_matches_record(broker_busy, record) else None
        if busy is not None:
            _detach_busy_rpc(busy)
            try:
                if broker_supervisor is not None and not busy.get("failed_generation_restart_attempted"):
                    busy["failed_generation_restart_attempted"] = True
                    broker_supervisor.restart()
            except Exception as exc:
                # The caller is already being finalized.  If this generation
                # cannot be replaced, trip the cycle breaker once; it will
                # finalize unrelated active workers through the same helper.
                try:
                    if broker_supervisor is not None:
                        broker_supervisor.stop(force=True)
                except Exception:
                    pass
                if not broker_fatal_error:
                    _trip_broker_fatal(
                        f"broker hard restart during {reason} failed: {type(exc).__name__}: {exc}"
                    )
            finally:
                broker_busy = None
        for rpc in matched_pending + ([busy] if busy is not None else []):
            rpc["revoked"] = True
        if record.get("rpc") is not None and _rpc_matches_record(record["rpc"], record):
            record["rpc"] = None
        record["rpc_id"] = ""

    def _finalize_once(record: dict[str, Any], result: Any, reason: str) -> bool:
        """Finalize one active worker exactly once on every terminal path."""
        if record.get("_finalized") or record.get("_finalizing"):
            return False
        record["_finalizing"] = True
        try:
            _revoke_record_rpc(record, reason)
            payload = _normalise_result(record, result)
            record["terminal"] = True
            record["result_received"] = str(reason) == "result" or bool(record.get("result_received"))
            record["final_reason"] = str(reason)
            results.append(payload)
            emit_progress(progress_callback, "job_finished", record["job"], result=payload,
                          elapsed=max(0.0, time.monotonic() - record["started"]))
            token = record.get("token")
            if token in active:
                active.pop(token, None)
            _cleanup_stage_for_record(record)
            # _revoke_record_rpc has cleared record.rpc before this close.
            _close_record(record)
            return True
        finally:
            record["_finalized"] = True
            record["_finalizing"] = False

    def _fail_all_rpcs(error: str, *, error_type: str = "Mt5BrokerError") -> None:
        nonlocal broker_busy
        all_rpcs: list[dict[str, Any]] = []
        if broker_busy is not None:
            all_rpcs.append(broker_busy)
        all_rpcs.extend(pending_rpcs)
        pending_rpcs.clear()
        seen: set[str] = set()
        for rpc in all_rpcs:
            rpc_id = str(rpc.get("rpc_id") or "")
            if rpc_id in seen:
                continue
            seen.add(rpc_id)
            _send_rpc_response(rpc, {
                "error_type": error_type,
                "error": error,
                "generation": int(getattr(broker_supervisor, "generation", 0) or 0),
                "request": dict(rpc.get("request") or {}),
                "broker_fatal": bool(broker_fatal_error),
                "broker_fatal_error": str(broker_fatal_error or ""),
                "final": True,
            })
            record = rpc.get("record")
            if record is not None and record.get("rpc") is rpc:
                record["rpc"] = None
        broker_busy = None

    def _canonical_request(rpc: dict[str, Any]) -> dict[str, Any]:
        request = dict(rpc["request"])
        attempt = int(rpc.get("attempt") or 0)
        generation = int(getattr(broker_supervisor, "generation", 0) or 0)
        nonce = str(request.get("nonce") or uuid.uuid4().hex)
        task_key = str(request.get("task_key") or f"{request.get('symbol', '?')}:{request.get('base_level', '?')}")
        slot = int(request.get("slot") or rpc["record"].get("slot") or 0)
        cycle_id = str(request.get("cycle_id") or "")
        request["op"] = "fetch"
        request["generation"] = generation
        request["attempt"] = attempt
        request["slot"] = slot
        request["task_key"] = task_key
        request["rpc_id"] = str(rpc["rpc_id"])
        request["request_id"] = f"{cycle_id}:{task_key}:attempt{attempt}:slot{slot}:{nonce}"
        # A retried RPC gets a fresh absolute deadline; the parent still caps
        # retries to one and never reuses the killed broker Pipe.
        timeout = max(0.05, float(request.get("chunk_timeout_seconds") or 120.0))
        span_seconds = max(1.0, float(request.get("end_epoch") or 0) - float(request.get("start_epoch") or 0))
        chunk_span = max(1.0, float(request.get("chunk_days") or 14) * 86400.0)
        chunk_count = max(1, int((span_seconds + chunk_span - 1) // chunk_span))
        request["deadline_monotonic"] = time.monotonic() + timeout * chunk_count
        request["queued_at_monotonic"] = time.monotonic()
        rpc["forwarded_request_id"] = request["request_id"]
        rpc["forwarded_generation"] = generation
        rpc["chunk_deadline"] = None
        rpc["outer_deadline"] = float(request["deadline_monotonic"])
        rpc["last_progress"] = time.monotonic()
        return request

    def _route_next() -> bool:
        nonlocal broker_busy
        if broker_supervisor is None or broker_fatal_error:
            return False
        if broker_busy is not None or not pending_rpcs:
            return False
        if not broker_supervisor.is_alive:
            try:
                # A supervisor with an existing dead Process represents an
                # abandoned generation.  Restart performs bounded cleanup,
                # closes the old Pipe, increments generation, and only then
                # starts the replacement.  ``start`` is reserved for the
                # first lazy bootstrap.
                if getattr(broker_supervisor, "process", None) is None:
                    broker_supervisor.start()
                else:
                    broker_supervisor.restart()
            except Exception as exc:
                _trip_broker_fatal(f"broker restart failed: {type(exc).__name__}: {exc}")
                return True
        rpc = pending_rpcs.pop(0)
        request = _canonical_request(rpc)
        try:
            broker_supervisor.submit(request)
        except Exception as exc:
            pending_rpcs.insert(0, rpc)
            _trip_broker_fatal(f"broker submit failed: {type(exc).__name__}: {exc}")
            return True
        broker_busy = rpc
        rpc["status_events"] = []
        # The worker must not apply its original local request deadline to
        # time spent in the parent's FIFO.  This start acknowledgement is
        # informational; the parent still owns the real chunk/outer clocks
        # and will always send a final broker_response on failure.
        record = rpc.get("record")
        if record is not None and not record.get("_closed"):
            try:
                record["conn"].send({
                    "kind": "broker_event",
                    "event": "rpc_started",
                    "rpc_id": str(rpc.get("rpc_id") or ""),
                    "request_id": str(request.get("request_id") or ""),
                    "generation": int(request.get("generation") or 0),
                    "slot": int(request.get("slot") or 0),
                    "attempt": int(request.get("attempt") or 0),
                })
            except (EOFError, OSError, ConnectionError, ValueError):
                pass
        return True

    def _restart_for_rpc_failure(
        reason: str,
        *,
        terminal: bool = False,
        retry_busy: bool = True,
    ) -> bool:
        nonlocal broker_busy
        busy = broker_busy
        try:
            # Terminal failure uses a join-only path: the child has already
            # closed its receive loop, so never send another shutdown frame.
            if terminal and callable(getattr(broker_supervisor, "restart_after_terminal", None)):
                broker_supervisor.restart_after_terminal()
            else:
                broker_supervisor.restart()
        except Exception as exc:
            if busy is not None:
                _detach_busy_rpc(busy)
            try:
                if broker_supervisor is not None:
                    broker_supervisor.stop(force=True)
            except Exception:
                pass
            _trip_broker_fatal(f"broker restart failed: {type(exc).__name__}: {exc}")
            return False
        broker_busy = None
        if busy is not None:
            if retry_busy:
                retries = int(busy.get("retry_count") or 0)
                if retries < 1:
                    busy["retry_count"] = retries + 1
                    busy["attempt"] = int(busy.get("attempt") or 0) + 1
                    pending_rpcs.insert(0, busy)
                else:
                    _send_rpc_response(busy, {
                        "error_type": Mt5BrokerTerminalCallFailed.__name__ if terminal else Mt5BrokerTimeout.__name__,
                        "error": f"broker {reason} after one retry",
                        "generation": int(getattr(broker_supervisor, "generation", 0) or 0),
                        "request": dict(busy.get("request") or {}),
                        "final": True,
                    })
                    record = busy.get("record")
                    if record is not None and record.get("rpc") is busy:
                        record["rpc"] = None
                        record["rpc_id"] = ""
                        _mark_unknown(record)
            else:
                # The worker is already gone.  Do not retry an RPC no caller
                # can receive, but keep all unrelated pending RPCs in memory.
                record = busy.get("record")
                if record is not None and record.get("rpc") is busy:
                    record["rpc"] = None
        return True

    def _trip_broker_fatal(error: str) -> None:
        """Open the cycle breaker and fail every remaining job exactly once."""
        nonlocal broker_fatal_error, broker_busy
        if broker_fatal_error:
            return
        broker_fatal_error = str(error)
        while pending_jobs:
            job = pending_jobs.pop(0)
            failure = _failure(job, broker_fatal_error)
            failure.update({"broker_fatal": True, "broker_fatal_error": broker_fatal_error})
            results.append(failure)
            emit_progress(progress_callback, "job_finished", job, result=failure, elapsed=0.0)
        for token, record in list(active.items()):
            if record.get("_finalized") or record.get("_finalizing"):
                continue
            failure = _failure(record["job"], broker_fatal_error)
            failure.update({"broker_fatal": True, "broker_fatal_error": broker_fatal_error})
            _finalize_once(record, failure, "broker_fatal")
        # Any RPC without an active worker is no longer deliverable.  Active
        # records normally clear these through finalize_once; this is the
        # defensive residue path for a partially-started worker.
        pending_rpcs.clear()
        broker_busy = None

    def _accept_worker_rpc(record: dict[str, Any], request: Mapping[str, Any]) -> None:
        if record.get("rpc") is not None:
            try:
                record["conn"].send({
                    "kind": "broker_response",
                    "rpc_id": str(request.get("rpc_id") or ""),
                    "error_type": Mt5BrokerError.__name__,
                    "error": "worker submitted more than one active fetch RPC",
                    "final": True,
                })
            except Exception:
                pass
            return
        rpc_id = str(request.get("rpc_id") or uuid.uuid4().hex)
        rpc = {
            "rpc_id": rpc_id,
            "request": dict(request),
            "record": record,
            "worker_token": str(record.get("token") or ""),
            "attempt": 0,
            "retry_count": 0,
            "created": time.monotonic(),
            "last_progress": time.monotonic(),
            "chunk_deadline": None,
            "outer_deadline": float(request.get("deadline_monotonic") or (
                time.monotonic() + max(0.05, (
                    analysis_timeout
                    if bool(record["job"].get("analysis_timeouts_enabled", True))
                    else float(record["job"].get("fetch_chunk_timeout_seconds") or 120.0)
                ))
            )),
        }
        record["rpc"] = rpc
        record["rpc_id"] = rpc_id
        record["phase"] = "fetch"
        record["phase_known"] = True
        pending_rpcs.append(rpc)
        try:
            record["conn"].send({
                "kind": "broker_event",
                "event": "rpc_queued",
                "rpc_id": rpc_id,
            })
        except (EOFError, OSError, ConnectionError, ValueError):
            pass

    def _handle_worker_message(record: dict[str, Any], message: Mapping[str, Any]) -> bool:
        kind = str(message.get("kind") or "")
        if kind == "phase":
            _apply_phase(record, message)
            return True
        if kind == "fetch_rpc":
            _accept_worker_rpc(record, message)
            return True
        if kind == "result":
            if record.get("_finalized") or record.get("_finalizing"):
                return True
            record["result_received"] = True
            record["unknown_since"] = None
            record["stage_read_active"] = False
            record["stage_read_deadline"] = None
            record["stage_read_rpc"] = None
            _finalize_once(record, message.get("result"), "result")
            return True
        return False

    try:
        # Start periodic quotes before checkpoint verification and cache-only
        # jobs. A deep fetch may otherwise arrive late or never be requested.
        if pending_jobs and getattr(broker_supervisor, "minute_feed_root", ""):
            try:
                broker_supervisor.start()
            except Exception as exc:
                _trip_broker_fatal(f"minute broker startup failed: {type(exc).__name__}: {exc}")
        while pending_jobs or active:
            _spawn_jobs()
            made_progress = False
            # Drain each worker's ordered phase/RPC/result stream.
            for token, record in list(active.items()):
                if token not in active:
                    continue
                conn = record["conn"]
                while True:
                    try:
                        if not conn.poll():
                            break
                        message = conn.recv()
                    except (EOFError, OSError, ConnectionError, ValueError):
                        _mark_unknown(record)
                        break
                    if isinstance(message, Mapping):
                        if _handle_worker_message(record, message):
                            made_progress = True
                            if str(message.get("kind") or "") == "result":
                                break
                # Structured result is terminal.  Remove/close the record now
                # so a deadline sweep in this same parent tick cannot append
                # a second timeout for the same job.
                if record.get("terminal"):
                    active.pop(token, None)
                    _close_record(record)
                    made_progress = True
                    continue
                # Result closes the worker after all fetch responses are read.
                if record.get("_closed"):
                    active.pop(token, None)
                    continue
                if not _router_process_alive(record["proc"]):
                    # Drain one last result payload if the process exited cleanly.
                    try:
                        while conn.poll():
                            message = conn.recv()
                            if isinstance(message, Mapping):
                                _handle_worker_message(record, message)
                    except (EOFError, OSError, ConnectionError, ValueError):
                        pass
                    if record.get("terminal"):
                        _finalize_once(record, _failure(record["job"], "worker exited after terminal response"), "worker_exit_after_terminal")
                        made_progress = True
                        continue
                    if record.get("rpc") is not None:
                        rpc = record["rpc"]
                        if broker_busy is rpc:
                            # A worker can die while its fetch RPC is still
                            # executing inside MT5.  Clearing the pointer
                            # would orphan that C call and allow the next RPC
                            # onto the same generation.  Discard the busy
                            # generation first; do not retry for a caller
                            # that no longer exists.
                            _restart_for_rpc_failure("worker_exited", retry_busy=False)
                    # A failed restart may already have tripped the cycle
                    # breaker and finalized this worker.  Check both the
                    # active token and the terminal marker before appending a
                    # worker-exit row, otherwise one job gets two failures.
                    if token not in active or record.get("_finalized"):
                        made_progress = True
                        continue
                    _finalize_once(record, _failure(record["job"], "worker exited without returning a result"), "worker_exit")
                    made_progress = True
            # Broker generation Pipe events/status are consumed only by parent.
            if broker_supervisor is not None:
                for message in broker_supervisor.poll_broker_messages():
                    if broker_busy is None:
                        continue
                    rpc = broker_busy
                    try:
                        msg_generation = int(message.get("generation") or 0)
                    except (TypeError, ValueError):
                        continue
                    if msg_generation != int(getattr(broker_supervisor, "generation", 0) or 0):
                        continue
                    if str(message.get("rpc_id") or "") != str(rpc.get("rpc_id") or ""):
                        continue
                    if str(message.get("request_id") or "") and str(message.get("request_id")) != str(rpc.get("forwarded_request_id") or ""):
                        continue
                    rpc["last_progress"] = time.monotonic()
                    record = rpc.get("record")
                    if record is not None:
                        record["last_progress"] = rpc["last_progress"]
                    kind = str(message.get("kind") or "")
                    if kind == "broker_event":
                        event_type = str(message.get("event") or "")
                        rpc.setdefault("status_events", []).append(event_type)
                        if event_type == "chunk_start" and isinstance(message.get("deadline_monotonic"), (int, float)):
                            rpc["chunk_deadline"] = float(message["deadline_monotonic"])
                        elif event_type == "chunk_done":
                            rpc["chunk_deadline"] = None
                        elif event_type == "error":
                            rpc["broker_error_event"] = dict(message)
                    elif kind == "broker_response" and message.get("final"):
                        terminal = bool(message.get("terminal")) or str(message.get("error_type") or "") == Mt5BrokerTerminalCallFailed.__name__
                        if message.get("error"):
                            if terminal:
                                _restart_for_rpc_failure("terminal_call_failed", terminal=True)
                            else:
                                _send_rpc_response(rpc, message)
                                if record is not None:
                                    record["rpc"] = None
                                broker_busy = None
                        else:
                            if record is not None:
                                # Keep the RPC identity attached while the
                                # worker validates the stage.  The broker is
                                # free for the next FIFO request, but this
                                # worker is now governed by a dedicated
                                # stage-read deadline rather than fetch or
                                # analysis timeout.
                                record["stage_read_rpc"] = {
                                    "rpc_id": str(rpc.get("rpc_id") or ""),
                                    "generation": int(message.get("generation") or getattr(broker_supervisor, "generation", 0) or 0),
                                    "request_id": str(message.get("request_id") or rpc.get("forwarded_request_id") or ""),
                                    "stage_path": str(message.get("stage_path") or ""),
                                }
                                record["stage_read_active"] = True
                                record["phase"] = "stage_read"
                                record["phase_known"] = True
                                record["phase_started"] = time.monotonic()
                                record["last_progress"] = record["phase_started"]
                                record["stage_read_deadline"] = record["phase_started"] + stage_read_timeout_seconds
                            _send_rpc_response(rpc, message)
                            if record is not None:
                                record["rpc"] = None
                            broker_busy = None
                        made_progress = True
            # A dead broker with an in-flight request means the generation Pipe
            # was lost; retry only that RPC and keep all other worker RPCs FIFO.
            if broker_supervisor is not None and broker_busy is not None and not broker_supervisor.is_alive:
                _restart_for_rpc_failure("pipe_closed")
                made_progress = True
            if broker_supervisor is not None:
                if broker_busy is not None:
                    rpc = broker_busy
                    now = time.monotonic()
                    deadline = rpc.get("chunk_deadline") or rpc.get("outer_deadline")
                    if isinstance(deadline, (int, float)) and now >= float(deadline):
                        _restart_for_rpc_failure("timeout")
                        made_progress = True
                if _route_next():
                    made_progress = True
            now = time.monotonic()
            for token, record in list(active.items()):
                if token not in active:
                    continue
                if progress_callback is None:
                    report_job_heartbeat(record, _analysis_elapsed(record, now), analysis_timeout, now)
                elif now - float(record.get("last_console_progress") or 0.0) >= 1.0:
                    record["last_console_progress"] = now
                    worker_pid = record["proc"].pid
                    emit_progress(
                        progress_callback, "job_progress", record["job"],
                        worker_pid=worker_pid, phase=record.get("phase"),
                        fetch_state=("active" if record.get("rpc") is not None and record.get("rpc") is broker_busy
                                     else "queued" if record.get("rpc") is not None else ""),
                        process_alive=_router_process_alive(record["proc"]),
                        analysis_elapsed=_analysis_elapsed(record, now),
                        elapsed=max(0.0, now - record["started"]),
                        progress=read_job_progress(record["job"], expected_pid=worker_pid),
                    )
                stage_deadline = record.get("stage_read_deadline")
                if isinstance(stage_deadline, (int, float)) and now >= float(stage_deadline):
                    timeout_result = _failure(record["job"], "stage read exceeded deadline", timeout_phase="stage_read")
                    timeout_result.update({
                        "stage_read_timeout_seconds": stage_read_timeout_seconds,
                        "stage_read_elapsed": round(max(0.0, now - float(record.get("stage_read_deadline") or now) + stage_read_timeout_seconds), 6),
                    })
                    _finalize_once(record, timeout_result, "stage_read_timeout")
                    made_progress = True
                    continue
                phase = str(record.get("phase") or "unknown")
                rpc_active = record.get("rpc") is not None
                # FETCH pending/busy is governed by the router FIFO plus the
                # broker chunk/outer deadline.  STAGE_READ and ANALYSIS have
                # their own explicit clocks.  The final wall is deliberately
                # restricted to UNKNOWN (or a phase with no active regulator)
                # and is measured from last_progress, never from spawn.
                monitored = (
                    rpc_active
                    or bool(record.get("stage_read_active"))
                    or phase == "analysis"
                    or phase == "stage_read"
                )
                if phase == "unknown" or not record.get("phase_known"):
                    wall_anchor = float(record.get("unknown_since") or record.get("last_progress") or now)
                else:
                    wall_anchor = float(record.get("last_progress") or now)
                timeouts_enabled = bool(
                    record["job"].get("analysis_timeouts_enabled", True)
                )
                if (
                    timeouts_enabled
                    and not monitored
                    and now - wall_anchor >= final_job_wall_timeout_seconds
                ):
                    timeout_result = _failure(record["job"], "job exceeded final wall deadline", timeout_phase="job_wall")
                    timeout_result.update({
                        "final_job_wall_timeout_seconds": final_job_wall_timeout_seconds,
                        "elapsed": round(max(0.0, now - float(record.get("started") or now)), 6),
                    })
                    _finalize_once(record, timeout_result, "job_wall_timeout")
                    made_progress = True
                    continue
                if (
                    timeouts_enabled
                    and phase == "analysis"
                    and analysis_timeout > 0
                    and _analysis_elapsed(record, now) >= analysis_timeout
                ):
                    elapsed = _analysis_elapsed(record, now)
                    worker_pid = record["proc"].pid
                    timeout_result = _timeout_result(record["job"], analysis_timeout, elapsed, expected_pid=worker_pid)
                    timeout_result.update({"timeout_phase": "analysis", "analysis_elapsed": round(elapsed, 6)})
                    _finalize_once(record, timeout_result, "analysis_timeout")
                    _mark_job_timeout_progress(record["job"], analysis_timeout, elapsed, expected_pid=worker_pid)
                    made_progress = True
                    continue
            if active and not made_progress:
                time.sleep(0.02)
    finally:
        for record in list(active.values()):
            if not record.get("_finalized"):
                _finalize_once(record, _failure(record["job"], "router stopped"), "router_stopped")
        active.clear()
        # There should be no busy RPC after every active record has gone
        # through finalize_once.  Clear defensive queue residue without ever
        # letting it be routed into a closed generation.
        pending_rpcs.clear()
        broker_busy = None
        if broker_supervisor is not None:
            setattr(broker_supervisor, "orphan_stage_paths", tuple(orphan_stage_paths))
    result_ids = [str(row.get("job_id") or "") for row in results]
    assert all(result_ids), "router results must carry a job_id"
    assert len(result_ids) == len(set(result_ids)), "router emitted duplicate job_id results"
    return results


def _run_jobs_supervised(
    jobs: Sequence[dict],
    worker_fn,
    max_workers: int,
    timeout: float,
    *,
    broker_supervisor=None,
    progress_callback=None,
) -> list[dict]:
    """Route real brokers through parent RPC; keep an explicit legacy fake seam."""
    if broker_supervisor is not None and callable(getattr(broker_supervisor, "router_channels", None)):
        return _run_jobs_router(jobs, worker_fn, max_workers, timeout, broker_supervisor=broker_supervisor, progress_callback=progress_callback)
    if broker_supervisor is None:
        return _run_jobs_router(jobs, worker_fn, max_workers, timeout, broker_supervisor=None, progress_callback=progress_callback)
    return _run_jobs_supervised_legacy(jobs, worker_fn, max_workers, timeout, broker_supervisor=broker_supervisor)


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
    higher_level_engine: str = "sidepath",
    broker_enabled: bool = False,
    stage_read_timeout_seconds: float = DEFAULT_STAGE_READ_TIMEOUT_SECONDS,
    final_job_wall_timeout_seconds: float = DEFAULT_FINAL_JOB_WALL_TIMEOUT_SECONDS,
    progress_callback=None,
    broker_mt5_files_dir: Path | None = None,
    broker_mt5_terminal_executable: Path | None = None,
    sidepath_l0_to_l4_timeout_seconds: float = 0.0,
    sidepath_cold_full_budget_seconds: float = 0.0,
    sidepath_rebaseline_budget_seconds: float = 0.0,
    sidepath_incremental_budget_seconds: float = 0.0,
    sidepath_postprocess_reserve_seconds: float = 0.0,
    sidepath_checkpoint_root: Path | None = None,
    analysis_timeouts_enabled: bool = True,
    result_callback=None,
    minute_feed_root: Path | None = None,
    minute_feed_session_id: str = "",
    retain_minute_broker: Callable[[Any], None] | None = None,
) -> dict:
    effective_job_timeout = (
        float(job_timeout_seconds or (600.0 if broker_enabled else 0.0))
        if analysis_timeouts_enabled
        else 0.0
    )
    effective_sidepath_timeout = (
        float(sidepath_l0_to_l4_timeout_seconds)
        if analysis_timeouts_enabled
        else 0.0
    )
    effective_cold_full_budget = (
        float(sidepath_cold_full_budget_seconds or sidepath_l0_to_l4_timeout_seconds)
        if analysis_timeouts_enabled
        else 0.0
    )
    effective_rebaseline_budget = (
        float(sidepath_rebaseline_budget_seconds or sidepath_l0_to_l4_timeout_seconds)
        if analysis_timeouts_enabled
        else 0.0
    )
    effective_incremental_budget = (
        float(sidepath_incremental_budget_seconds or sidepath_l0_to_l4_timeout_seconds)
        if analysis_timeouts_enabled
        else 0.0
    )
    effective_postprocess_reserve = (
        float(sidepath_postprocess_reserve_seconds)
        if analysis_timeouts_enabled
        else 0.0
    )
    effective_final_wall_timeout = (
        float(final_job_wall_timeout_seconds)
        if analysis_timeouts_enabled
        else 0.0
    )
    jobs: list[dict] = []
    configuration_failures: list[dict[str, Any]] = []
    seen_outputs: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        for bl in base_levels:
            raw_symbol = str(symbol)
            raw_base_level = str(bl)
            # Preserve the first caller-provided symbol spelling for MT5
            # lookup (e.g. ``EURUSDm``).  Deduplication is based only on the
            # resolved output identity below, not on an uppercased fetch key.
            job_symbol = raw_symbol.strip()
            canonical_symbol = job_symbol.casefold()
            canonical_base_level = raw_base_level.strip().upper()
            try:
                output_stub = build_symbol_level_stub(job_symbol, canonical_base_level)
                output_identity = str((Path(output_dir) / output_stub).resolve()).casefold()
            except Exception as exc:
                configuration_failures.append({
                    "symbol": raw_symbol,
                    "base_level": raw_base_level,
                    "configuration_failure": True,
                    "failure_class": "configuration",
                    "error": f"invalid symbol/base configuration: {exc}",
                    "aliases": [{"symbol": raw_symbol, "base_level": raw_base_level}],
                })
                continue
            alias = {"symbol": raw_symbol, "base_level": raw_base_level}
            first = seen_outputs.get(output_identity)
            if first is not None:
                first.setdefault("aliases", []).append(alias)
                configuration_failures.append({
                    "symbol": raw_symbol,
                    "base_level": raw_base_level,
                    "canonical_symbol": canonical_symbol,
                    "canonical_base_level": canonical_base_level,
                    "output_identity": output_identity,
                    "configuration_failure": True,
                    "failure_class": "configuration",
                    "duplicate_config": True,
                    "error": "configuration aliases resolve to an existing output identity",
                    "duplicate_of": {
                        "symbol": first["symbol"],
                        "base_level": first["canonical_base_level"],
                    },
                    "aliases": list(first.get("aliases") or []),
                })
                continue
            seen_outputs[output_identity] = {
                "canonical_symbol": canonical_symbol,
                "symbol": job_symbol,
                "canonical_base_level": canonical_base_level,
                "aliases": [alias],
            }
            jobs.append({
                "symbol": job_symbol, "base_level": canonical_base_level,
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
                "higher_level_engine": resolve_higher_level_engine(higher_level_engine),
                "stage_read_timeout_seconds": float(stage_read_timeout_seconds),
                "analysis_timeouts_enabled": bool(analysis_timeouts_enabled),
                "final_job_wall_timeout_seconds": effective_final_wall_timeout,
                "sidepath_l0_to_l4_timeout_seconds": effective_sidepath_timeout,
                "sidepath_cold_full_budget_seconds": effective_cold_full_budget,
                "sidepath_rebaseline_budget_seconds": effective_rebaseline_budget,
                "sidepath_incremental_budget_seconds": effective_incremental_budget,
                "sidepath_postprocess_reserve_seconds": effective_postprocess_reserve,
                "sidepath_checkpoint_root": str(sidepath_checkpoint_root or (Path(output_dir) / "_sidepath_search_checkpoints")),
                "job_analysis_timeout_seconds": effective_job_timeout,
            })

    for index, job in enumerate(jobs):
        job["_router_job_id"] = f"{job['symbol']}:{job['base_level']}:{index}"
        if progress_callback is not None:
            job["_console_progress"] = True
    emit_progress(progress_callback, "cycle_jobs", None,
                  jobs=[{"job_id": job["_router_job_id"], "symbol": job["symbol"],
                         "base_level": job["base_level"]} for job in jobs],
                  configuration_failures=configuration_failures)
    total_input = len(symbols) * len(base_levels)
    total = len(jobs)
    # MT5 I/O is serialized in the cycle broker; keep CPU analysis bounded so
    # worker fan-out cannot starve the terminal or the host.
    worker_count = min(3, max(1, int(max_workers)), max(1, total))
    results: list[dict] = []
    result_callback_outcomes: list[dict[str, Any]] = []
    result_callback_seen: set[str] = set()

    def _dispatch_completed_result(event: Mapping[str, Any]) -> None:
        if not callable(result_callback):
            return
        result = event.get("result")
        if not isinstance(result, Mapping):
            return
        identity = str(
            event.get("job_id")
            or f"{result.get('symbol', '?')}:{result.get('base_level', '?')}"
        )
        if identity in result_callback_seen:
            return
        result_callback_seen.add(identity)
        record: dict[str, Any] = {
            "job_id": identity,
            "symbol": result.get("symbol"),
            "base_level": result.get("base_level"),
            "status": result.get("status"),
        }
        try:
            callback_result = result_callback(result)
            if isinstance(callback_result, Mapping):
                record["callback_result"] = dict(callback_result)
            elif callback_result is not None:
                record["callback_result"] = callback_result
            record["callback_status"] = "completed"
        except Exception as exc:
            # Notification observers cannot turn a committed analysis into a
            # failed job. The periodic runner retains the original round-end
            # verification and records this callback failure for fallback.
            record["callback_status"] = "failed"
            record["callback_error"] = f"{type(exc).__name__}: {exc}"
        result_callback_outcomes.append(record)

    def _dispatch_progress(event: Mapping[str, Any]) -> None:
        if callable(progress_callback):
            progress_callback(event)
        if event.get("type") == "job_finished":
            _dispatch_completed_result(event)
    completed = 0
    broker_supervisor = None
    cleanup_status: dict[str, Any] = {}
    try:
        if broker_enabled and jobs:
            from mt5_sync_support.mt5_broker import Mt5BrokerSupervisor

            broker_supervisor = Mt5BrokerSupervisor(
                mt5_files_dir=broker_mt5_files_dir if broker_mt5_files_dir is not None else mt5_dir,
                mt5_terminal_executable=broker_mt5_terminal_executable,
                stage_root=output_dir / "_mt5_broker_stage",
                minute_feed_root=minute_feed_root,
                minute_feed_symbols=symbols,
                minute_feed_session_id=minute_feed_session_id,
            )
            for job in jobs:
                job["_queued_at_monotonic"] = time.monotonic()

        use_supervisor = broker_supervisor is not None or job_timeout_seconds > 0
        if use_supervisor:
            supervisor_kwargs = {}
            if progress_callback is not None or result_callback is not None:
                supervisor_kwargs["progress_callback"] = _dispatch_progress
            if broker_supervisor is not None:
                supervisor_kwargs["broker_supervisor"] = broker_supervisor
            timeout = effective_job_timeout
            results = _run_jobs_supervised(
                jobs,
                _mp_worker_safe,
                worker_count,
                timeout,
                **supervisor_kwargs,
            )
        else:
            from concurrent.futures import ProcessPoolExecutor, as_completed
            with ProcessPoolExecutor(max_workers=worker_count) as executor:
                futures = [executor.submit(_mp_worker_safe, job) for job in jobs]
                for future in as_completed(futures):
                    result = future.result()
                    results.append(result)
                    completed += 1
                    _dispatch_completed_result({
                        "job_id": str(result.get("_router_job_id") or
                                      f"{result.get('symbol', '?')}:{result.get('base_level', '?')}"),
                        "result": result,
                    })
                    emit_progress(progress_callback, "job_finished", result,
                                  result=result, elapsed=float(result.get("elapsed") or 0.0))
    finally:
        if broker_supervisor is not None:
            # A verified scheduler can keep this exact connection for the rest
            # interval. All other callers retain the single-round lifecycle.
            if minute_feed_root and retain_minute_broker is not None and broker_supervisor.is_alive:
                retain_minute_broker(broker_supervisor)
            else:
                broker_supervisor.stop()
            cleanup_status = broker_supervisor.cleanup_stage_files(
                orphan_paths=getattr(broker_supervisor, "orphan_stage_paths", ()),
            )

    for row in results:
        if row.get("status") == "waiting":
            try:
                validate_waiting_result(row, output_root=output_dir)
            except Exception as error:
                row.update(status="failed", waiting=False, ok=False,
                           error=str(error), exception_type=type(error).__name__,
                           failure_class="deterministic_contract")
    ok = [r for r in results if r.get("status") == "ok"]
    waiting = [r for r in results if r.get("status") == "waiting"]
    fail = [r for r in results if r.get("status") not in {"ok", "waiting"}]
    for row in fail:
        row["failure_class"] = classify_failure(
            row.get("error") or row.get("reason") or "",
            exception_type=str(row.get("exception_type") or ""),
            explicit_class=str(row.get("failure_class") or ""),
            timed_out=bool(row.get("timed_out")),
        )
        _attach_search_checkpoint_progress(row)
    runtime_failed = len(fail)
    configuration_failure_count = len(configuration_failures)
    failed_total = runtime_failed + configuration_failure_count
    assert len(ok) + len(waiting) + runtime_failed == total, "runtime result accounting must match executed_job_count"
    total_bars = sum(r.get("bars", 0) for r in ok)
    total_elapsed = sum(r.get("elapsed", 0) for r in results)
    broker_fatal_errors = sorted({
        str(r.get("broker_fatal_error") or "")
        for r in results
        if r.get("broker_fatal_error")
    })

    return {
        # Stable flow protocol ID retained for downstream consumers; the
        # historical ``ver7_mt5_sync`` value is a machine protocol name, not
        # the implementation version.
        "flow": "ver7_mt5_sync",
        "higher_level_engine": resolve_higher_level_engine(higher_level_engine),
        "authoritative_higher_level_engine": "sidepath_same_level",
        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_jobs": total,
        "total_input_configurations": total_input,
        "input_job_count": total_input,
        "executed_job_count": total,
        "ok": len(ok),
        "waiting": len(waiting),
        "waiting_jobs": waiting,
        "execution_status": "failed" if failed_total else ("completed_with_waiting" if waiting else "completed"),
        "all_analyses_passed": not failed_total and not waiting,
        "runtime_failed": runtime_failed,
        "configuration_failure_count": configuration_failure_count,
        "failed_total": failed_total,
        "failed": failed_total,
        "max_workers_effective": worker_count,
        "analysis_timeouts_enabled": bool(analysis_timeouts_enabled),
        "analysis_timeout_seconds": effective_job_timeout,
        "sidepath_l0_to_l4_timeout_seconds": effective_sidepath_timeout,
        "sidepath_mode_budgets_seconds": {
            "cold_full": effective_cold_full_budget,
            "rebaseline": effective_rebaseline_budget,
            "incremental": effective_incremental_budget,
            "postprocess_reserve": effective_postprocess_reserve,
        },
        "sidepath_checkpoint_root": str(sidepath_checkpoint_root or (Path(output_dir) / "_sidepath_search_checkpoints")),
        "stage_read_timeout_seconds": float(stage_read_timeout_seconds),
        "final_job_wall_timeout_seconds": effective_final_wall_timeout,
        "fetch_chunk_timeout_seconds": float(fetch_chunk_timeout_seconds),
        "broker_request_timeout_seconds": float(getattr(broker_supervisor, "request_timeout_seconds", fetch_chunk_timeout_seconds) or fetch_chunk_timeout_seconds),
        "broker_generation": int(getattr(broker_supervisor, "generation", 0) or 0),
        "broker_restarts": int(getattr(broker_supervisor, "restart_count", 0) or 0),
        "failsafe_policy": (
            "analysis_and_final_wall_timeouts_disabled;"
            "stage_read_deadline_after_success;fetch_deadline_from_broker_status_or_outer_request"
            if not analysis_timeouts_enabled
            else "analysis_timeout_only_for_analysis;stage_read_deadline_after_success;"
                 "fetch_deadline_from_broker_status_or_outer_request;"
                 "final_job_wall_deadline_from_last_progress_for_unknown_only"
        ),
        "configuration_failures": configuration_failures,
        "duplicate_configurations": [
            failure for failure in configuration_failures if failure.get("duplicate_config")
        ],
        "broker_fatal_error": broker_fatal_errors[0] if broker_fatal_errors else "",
        "broker_fatal_errors": broker_fatal_errors,
        "warnings": (["configuration aliases suppressed"] if configuration_failures else []),
        "total_bars": total_bars, "total_elapsed": round(total_elapsed, 1),
        "broker_enabled": bool(broker_enabled),
        "minute_feed": {
            "enabled": bool(broker_enabled and minute_feed_root),
            "root": str(minute_feed_root or ""),
            "symbol_count": len(symbols) if broker_enabled and minute_feed_root else 0,
            "session_id": str(minute_feed_session_id or "") if broker_enabled and minute_feed_root else "",
        },
        "broker_restart_count": int(getattr(broker_supervisor, "restart_count", 0) or 0),
        "cleanup": cleanup_status,
        "cleanup_timeout": bool(cleanup_status.get("cleanup_timeout")),
        "failed_jobs": fail + configuration_failures,
        "cycle_failure_class": cycle_failure_class(fail + configuration_failures) if failed_total else "",
        "results": results,
        "result_callback_outcomes": result_callback_outcomes,
    }


# ============================================================
# REGRESSION: preserve legacy-compatible fetch_mt5_klines_chunked semantics
# (no probe, uses symbol_select, reports empty-range)
# ============================================================
def _regression_check_fetch_semantics() -> None:
    """Lightweight source-level regression: probe removed, symbol_select used."""
    import inspect
    src = inspect.getsource(fetch_mt5_klines_chunked)

    # MUST: use symbol_select (not symbol_info) as the gate before fetching
    assert "symbol_select" in src, (
        "REGRESSION: fetch_mt5_klines_chunked must use mt5.symbol_select() "
        "to preserve the legacy-compatible semantics"
    )
    assert "symbol_info" not in src, (
        "REGRESSION: fetch_mt5_klines_chunked must NOT use mt5.symbol_info(); "
        "use symbol_select() instead (legacy compatibility)"
    )
    # MUST NOT: have a current-time/recent probe that rejects symbols prematurely
    assert "copy_rates_from" not in src, (
        "REGRESSION: fetch_mt5_klines_chunked must NOT probe with "
        "copy_rates_from(); symbols with no recent bar must still be "
        "allowed to fetch historical data (legacy compatibility)"
    )
    # MUST: report when the range fetch yields no data
    assert "No kline data for" in src, (
        "REGRESSION: fetch_mt5_klines_chunked must raise a clear error "
        "when the requested range yields no kline data"
    )
    print("  [regression] fetch_mt5_klines_chunked semantics: OK (legacy-compatible)")


if __name__ == "__main__":
    _regression_check_fetch_semantics()
