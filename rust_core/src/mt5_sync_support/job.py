from __future__ import annotations

import shutil
import hashlib
import json
import time
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from mt5_sync_support.display import (
    _build_auxiliary_exports,
    _continuity_issues,
    _stitch_segments,
    build_display_payload,
    build_display_segments,
)
from mt5_sync_support.closed_bars import select_proven_closed_rows
from mt5_sync_support.fetch import (
    _parse_dt,
    _load_json_if_exists,
    _load_payload_segments_from_candidates,
    build_date_windows,
    fetch_mt5_klines_chunked,
    merge_kline_rows,
    resolve_incremental_fetch_plan,
)
from mt5_sync_support.io import _write_json_atomic
from mt5_sync_support.runtime import run_cache_filter, run_python_l1l2, run_rust_l0
from mt5_sync_support.kline_cache_store import (
    GENERATION_SCHEMA_VERSION,
    LEGACY_SCHEMA_VERSION,
    SCHEMA_VERSION,
    KlineCacheSnapshot,
    KlineOrderProof,
    append_delta,
    commit_full_baseline,
    load_generation,
    load_logical_snapshot,
    load_logical_rows,
    _validate_file_bindings,
    _validate_generation_identity,
)

def _parse_start_date(value: Any) -> datetime:
    text = str(value or "").strip()
    return datetime.strptime(text[:10], "%Y-%m-%d") if text else datetime.now() - timedelta(days=365)

def _parse_end_date(value: Any) -> datetime:
    text = str(value or "").strip()
    if text:
        return datetime.strptime(text[:10], "%Y-%m-%d")
    return datetime.now() + timedelta(days=1)


def _load_cached_prefix_rows(
    combined_klines_path: Path,
    *,
    before_dt: datetime,
    symbol_dir: Path | None = None,
    legacy_stub: str | None = None,
) -> list[dict]:
    """Load raw cached bars for merge; do not reuse the rounded analysis view."""
    if symbol_dir is not None and legacy_stub:
        rows = load_logical_rows(
            combined_klines_path,
            symbol_dir=symbol_dir,
            stub=legacy_stub,
            before_dt=before_dt,
        )
    else:
        payload = _load_json_if_exists(combined_klines_path) or {}
        rows = payload.get("rows") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return []
    prefix: list[dict] = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        parsed = _parse_dt(raw.get("time") or raw.get("datetime") or raw.get("timestamp"))
        if parsed is not None and parsed < before_dt:
            prefix.append(dict(raw))
    return prefix

def _copy_transition_cache_if_needed(
    *,
    symbol: str,
    symbol_dir: Path,
    old_symbol_dir: Path,
    legacy_stub: str,
    raw_stub: str,
) -> None:
    """Carry old raw-stub caches forward to the legacy/MQ5-compatible location."""
    combined_klines_path = symbol_dir / f"{legacy_stub}_combined_klines.json"
    l2_full_path = symbol_dir / f"{legacy_stub}_L2_full.json"
    if not combined_klines_path.exists():
        fallback_combined = old_symbol_dir / f"{raw_stub}_combined_klines.json"
        if fallback_combined.exists():
            print(f"  [{symbol}] Transition: using old raw-stub combined_klines from {fallback_combined}", flush=True)
            shutil.copy2(str(fallback_combined), str(combined_klines_path))
    if not l2_full_path.exists():
        l2_fallbacks = [
            old_symbol_dir / f"{raw_stub}_L2_full.json",
            old_symbol_dir / f"{raw_stub}_L2.json",
            symbol_dir / f"{legacy_stub}_L2.json",
        ]
        for fallback_l2 in l2_fallbacks:
            if fallback_l2.exists():
                print(f"  [{symbol}] Transition: using L2 cache from {fallback_l2}", flush=True)
                shutil.copy2(str(fallback_l2), str(l2_full_path))
                break

def _load_previous_display_segments(
    *,
    symbol_dir: Path,
    old_symbol_dir: Path,
    legacy_stub: str,
    raw_stub: str,
    authoritative_sidepath: bool = False,
    levels: Sequence[str] = ("L0", "L1", "L2"),
) -> dict[str, list[dict]]:
    # The authoritative sidepath persists rich, one-based root identities
    # separately from the legacy display projection.  Reusing the latter on
    # an append drops direction/provenance fields and makes the state prefix
    # appear changed even when the closed L0 prefix is unchanged.  Prefer the
    # sidepath files only for the sidepath engine; retain the old candidates as
    # a compatibility fallback for legacy/shadow callers and transition data.
    sidepath_dir = symbol_dir / "sidepath_audit"
    sidepath_candidates = {
        level: sidepath_dir / f"{legacy_stub}_{level}_sidepath.json"
        for level in ("L0", "L1", "L2")
    }

    def candidates(level: str, *legacy_paths: Path) -> list[Path]:
        if authoritative_sidepath:
            return [sidepath_candidates[level], *legacy_paths]
        return list(legacy_paths)

    requested = {str(level).upper() for level in levels}
    return {
        "L0": _load_payload_segments_from_candidates(candidates(
            "L0",
            symbol_dir / f"{legacy_stub}_L0_full.json",
            old_symbol_dir / f"{raw_stub}_L0_full.json",
        )) if "L0" in requested else [],
        "L1": _load_payload_segments_from_candidates(candidates(
            "L1",
            symbol_dir / f"{legacy_stub}_L1_full.json",
            old_symbol_dir / f"{raw_stub}_L1_full.json",
        )) if "L1" in requested else [],
        "L2": _load_payload_segments_from_candidates(candidates(
            "L2",
            symbol_dir / f"{legacy_stub}_L2_full.json",
            old_symbol_dir / f"{raw_stub}_L2_full.json",
        )) if "L2" in requested else [],
    }


def _cache_generation_metadata_usable(
    *,
    symbol_dir: Path,
    legacy_stub: str,
    symbol: str,
    base_level: str,
    expected_row_count: int,
    combined_klines_path: Path,
) -> bool:
    """Validate only the small generation/proof header before fetching."""
    generation = load_generation(symbol_dir, legacy_stub)
    if not isinstance(generation, dict):
        return False
    if str(generation.get("schema_version") or "") != SCHEMA_VERSION:
        return False
    if str(generation.get("generation_schema_version") or "") != GENERATION_SCHEMA_VERSION:
        return False
    if str(generation.get("symbol") or "").upper() != str(symbol).upper():
        return False
    if str(generation.get("base_level") or "").upper() != str(base_level).upper():
        return False
    try:
        if int(generation.get("row_count") or 0) != int(expected_row_count):
            return False
        if int(dict(generation.get("order_proof") or {}).get("row_count") or 0) != int(expected_row_count):
            return False
    except (TypeError, ValueError):
        return False
    if not _validate_generation_identity(generation, symbol=symbol, base_level=base_level):
        return False
    valid_files, _metrics = _validate_file_bindings(
        generation,
        symbol_dir=symbol_dir,
        combined_path=combined_klines_path,
        stub=legacy_stub,
    )
    return bool(valid_files)

def _resolve_symbol_fetch_plan(
    *,
    symbol: str = "",
    base_level: str = "1M",
    args: dict,
    symbol_dir: Path,
    legacy_stub: str,
    combined_klines_path: Path,
    previous_l2_segments: list[dict],
    start_dt: datetime,
    end_dt_exclusive: datetime,
    rust_bin: str,
) -> dict[str, Any]:
    if bool(args.get("_force_full")):
        return {
            "mode": "full",
            "fetch_start_dt": start_dt,
            "analysis_start_dt": start_dt,
            "requested_replace_start_dt": start_dt,
            "reason": str(args.get("_force_full_reason") or "forced_full_rebuild"),
            "cached_prefix_rows": [],
        }

    summary_path = symbol_dir / f"{legacy_stub}_cache_summary.json"
    cache_summary: dict | None = _load_json_if_exists(summary_path)
    if cache_summary is None and combined_klines_path.exists():
        try:
            run_cache_filter(combined_klines_path, rust_bin, symbol_dir, timeout_seconds=30, summary_path=summary_path)
            cache_summary = _load_json_if_exists(summary_path)
        except Exception:
            cache_summary = None

    plan = resolve_incremental_fetch_plan(
        cache_summary=cache_summary,
        previous_l2_segments=previous_l2_segments,
        requested_start_dt=start_dt,
        requested_end_dt_exclusive=end_dt_exclusive,
    )
    if plan["mode"] == "incremental":
        # A valid v2 generation is enough for planning.  The logical snapshot
        # is opened exactly once after fetch; planning must not read the
        # 60–100MB combined file just to build an overlap prefix.
        expected_rows = int(cache_summary.get("total_rows") or 0)
        if _cache_generation_metadata_usable(
            symbol_dir=symbol_dir,
            legacy_stub=legacy_stub,
            symbol=str(symbol or cache_summary.get("symbol") or legacy_stub.split("_KL_TYPE_", 1)[0]),
            base_level=str(base_level or cache_summary.get("base_level") or "1M"),
            expected_row_count=expected_rows,
            combined_klines_path=combined_klines_path,
        ):
            cached_prefix = []
            raw_cached_prefix = []
            plan["_cache_snapshot_ready"] = True
        else:
            # Legacy v1 caches retain the old compatibility behavior until
            # their next full commit.  This branch is intentionally absent for
            # a corrupt/mismatched v2 generation, which must force full mode.
            generation = load_generation(symbol_dir, legacy_stub)
            generation_schema = str((generation or {}).get("schema_version") or "")
            prior_v2_manifest = bool(
                generation_schema == SCHEMA_VERSION
                and not str((generation or {}).get("manifest_sha256") or "")
            )
            if generation is not None and generation_schema != LEGACY_SCHEMA_VERSION and not prior_v2_manifest:
                return {
                    "mode": "full",
                    "fetch_start_dt": start_dt,
                    "analysis_start_dt": start_dt,
                    "requested_replace_start_dt": start_dt,
                    "reason": "cache_generation_proof_invalid",
                    "cached_prefix_rows": [],
                    "_raw_cached_prefix_rows": [],
                }
            # A production v1 generation (or a pre-manifest v2 cache) is a
            # valid migration source, not a
            # trusted v2 snapshot.  Read its raw prefix once, merge the fetched
            # suffix, then commit one strict v2 baseline.
            plan["_legacy_generation_migration"] = True
            raw_cached_prefix = _load_cached_prefix_rows(
                combined_klines_path,
                before_dt=plan["fetch_start_dt"],
                symbol_dir=symbol_dir,
                legacy_stub=legacy_stub,
            )
            if not raw_cached_prefix:
                try:
                    filtered = run_cache_filter(
                        combined_klines_path,
                        rust_bin,
                        symbol_dir,
                        timeout_seconds=30,
                        before_dt=plan["fetch_start_dt"],
                        summary_path=summary_path,
                    )
                    if isinstance(filtered, list):
                        raw_cached_prefix = [
                            dict(row) for row in filtered if isinstance(row, Mapping)
                        ]
                except Exception:
                    pass
            cached_prefix = list(raw_cached_prefix)
    else:
        cached_prefix = []
        raw_cached_prefix = []
    plan["cached_prefix_rows"] = cached_prefix
    plan["_raw_cached_prefix_rows"] = raw_cached_prefix
    return plan

def _fetch_symbol_windows(
    *,
    symbol: str,
    base_level: str,
    mode: str,
    fetch_start_dt: datetime,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    window_days: int,
    overlap_days: int,
    fetch_chunk_days: int,
    fetch_chunk_timeout_seconds: float,
    record_stage,
    fetch_client=None,
) -> list[list[dict]]:
    if mode == "incremental":
        windows = [(fetch_start_dt, end_dt_exclusive)]
    else:
        windows = build_date_windows(start_dt, end_dt_exclusive, window_days=window_days, overlap_days=overlap_days)
    all_chunk_rows: list[list[dict]] = []
    broker_metrics: dict[str, float] = {
        "fetch_queue_seconds": 0.0,
        "fetch_active_seconds": 0.0,
        "fetch_attempt_count": 0.0,
        "stage_write_seconds": 0.0,
    }
    record_stage("fetch_start", mode=mode, window_count=len(windows), fetch_start=fetch_start_dt.strftime("%Y-%m-%d"))
    for wi, (window_start, window_end) in enumerate(windows):
        record_stage(
            "fetch_window",
            window_index=wi + 1,
            window_count=len(windows),
            window_start=window_start.strftime("%Y-%m-%d %H:%M:%S"),
            window_end=window_end.strftime("%Y-%m-%d %H:%M:%S"),
        )
        if fetch_client is None:
            rows = fetch_mt5_klines_chunked(
                symbol,
                base_level,
                window_start,
                window_end,
                fetch_chunk_days,
                chunk_timeout_seconds=fetch_chunk_timeout_seconds,
            )
        else:
            request_id = (
                f"{symbol}_{base_level}_{wi + 1}_"
                f"{window_start.strftime('%Y%m%d%H%M%S')}"
            )
            rows = fetch_client.fetch_rows(
                symbol,
                base_level,
                window_start,
                window_end,
                fetch_chunk_days,
                request_id=request_id,
                timeout_seconds=fetch_chunk_timeout_seconds,
            )
            timings = getattr(fetch_client, "last_timings", {})
            if isinstance(timings, dict):
                for key in broker_metrics:
                    value = timings.get(key)
                    if isinstance(value, (int, float)):
                        broker_metrics[key] += float(value)
            record_stage(
                "fetch_window_result",
                window_index=wi + 1,
                fetch_queue_seconds=float(broker_metrics["fetch_queue_seconds"]),
                fetch_active_seconds=float(broker_metrics["fetch_active_seconds"]),
                fetch_attempt_count=int(broker_metrics["fetch_attempt_count"]),
                timeout_phase=str(timings.get("timeout_phase") or "") if isinstance(timings, dict) else "",
            )
        all_chunk_rows.append(rows)
    if fetch_client is not None:
        # Keep an aggregate on the worker-local endpoint so process_symbol can
        # expose one cycle-level metric rather than only the final window.
        try:
            fetch_client.last_timings = dict(broker_metrics)
        except Exception:
            pass
    return all_chunk_rows

def _write_kline_cache_and_filter_analysis_rows(
    *,
    symbol: str,
    base_level: str,
    legacy_stub: str,
    symbol_dir: Path,
    combined_klines_path: Path,
    rust_bin: str,
    incremental_plan: dict[str, Any],
    all_chunk_rows: list[list[dict]],
    performance_timing: dict[str, float] | None = None,
) -> tuple[list[dict], list[dict]]:
    metrics: dict[str, float] = {
        "kline_snapshot_load": 0.0,
        "overlay_merge": 0.0,
        "closed_view_build": 0.0,
        "analysis_slice": 0.0,
        "cache_generation_commit": 0.0,
    }
    if isinstance(performance_timing, dict):
        performance_timing.update(metrics)

    def _record(name: str, started: float) -> None:
        elapsed = round(max(0.0, time.perf_counter() - started), 6)
        metrics[name] = elapsed
        if isinstance(performance_timing, dict):
            performance_timing[name] = elapsed

    fetched_rows = merge_kline_rows(all_chunk_rows)
    mode = str(incremental_plan.get("mode") or "full")
    snapshot: KlineCacheSnapshot | None = None
    previous_revision = ""
    changed_rows = 0
    if mode == "incremental" and bool(incremental_plan.get("_cache_snapshot_ready")):
        # One logical snapshot open after fetch.  Its v2 proof lets append
        # validate only overlap/suffix rows; no full strict parse is needed.
        snapshot_load_started = time.perf_counter()
        snapshot = load_logical_snapshot(
            combined_klines_path,
            symbol_dir=symbol_dir,
            stub=legacy_stub,
            symbol=symbol,
            base_level=base_level,
            strict=False,
        )
        _record("kline_snapshot_load", snapshot_load_started)
        if snapshot is None:
            raise RuntimeError("cache_generation_proof_invalid_requires_full_recompute")
        previous_revision = snapshot.proof.order_revision
        overlay_started = time.perf_counter()
        valid, reason, changed_rows = snapshot.merge_fetched_rows(fetched_rows)
        _record("overlay_merge", overlay_started)
        if not valid:
            raise RuntimeError(f"incremental_overlap_validation_failed:{reason}")
        logical_rows = snapshot.rows
        generation_commit_started = time.perf_counter()
        generation = append_delta(
            symbol_dir=symbol_dir,
            stub=legacy_stub,
            rows=fetched_rows,
            base_row_count=max(0, len(logical_rows) - len(fetched_rows)),
            symbol=symbol,
            base_level=base_level,
            logical_rows=logical_rows,
            time_keys=snapshot.time_keys,
            epoch_index=snapshot.epoch_index,
            first_changed_ordinal=snapshot.first_changed_ordinal,
        )
        _record("cache_generation_commit", generation_commit_started)
        proof = KlineOrderProof.from_mapping(generation.get("order_proof") or {})
        if proof is None:
            raise RuntimeError("incremental_generation_proof_missing")
        snapshot.proof = proof
        snapshot.generation = generation
        snapshot.strict_validated = False
        snapshot.metrics.update(
            {
                "strict_validation": False,
                "append_changed_rows": changed_rows,
                "append_overlap_validation": True,
                "first_changed_ordinal": snapshot.first_changed_ordinal,
            }
        )
    else:
        # Full mode is the only path that reads/validates a legacy prefix.
        cached_prefix = incremental_plan.get(
            "_raw_cached_prefix_rows",
            incremental_plan.get("cached_prefix_rows", []),
        )
        logical_rows = merge_kline_rows([cached_prefix, *all_chunk_rows])
        if not logical_rows:
            raise RuntimeError(f"no kline data for {symbol}")
        cache_payload = {
            "symbol": symbol,
            "base_level": base_level,
            "kline_count": len(logical_rows),
            "update_mode": mode,
            "rows": logical_rows,
        }
        generation_commit_started = time.perf_counter()
        generation = commit_full_baseline(
            combined_path=combined_klines_path,
            symbol_dir=symbol_dir,
            stub=legacy_stub,
            payload=cache_payload,
            rows=logical_rows,
        )
        _record("cache_generation_commit", generation_commit_started)
        proof = KlineOrderProof.from_mapping(generation.get("order_proof") or {})
        if proof is None:
            raise RuntimeError("full_generation_proof_missing")
        snapshot_load_started = time.perf_counter()
        snapshot = KlineCacheSnapshot(
            rows=logical_rows,
            proof=proof,
            generation=generation,
            strict_validated=True,
            time_keys=[str(value) for value in generation.get("_time_keys", [])],
            metrics={"strict_validation": True, "loaded_rows": len(logical_rows)},
            epoch_index=[int(value) for value in generation.get("_epoch_index", [])],
            time_index=[
                datetime.fromtimestamp(int(value) / 1_000_000, tz=timezone.utc).replace(tzinfo=None)
                for value in generation.get("_epoch_index", [])
            ],
        )
        _record("kline_snapshot_load", snapshot_load_started)
    if snapshot is None or not snapshot.rows:
        raise RuntimeError(f"no kline data for {symbol}")
    logical_rows = snapshot.rows
    closed_view_started = time.perf_counter()
    closed_rows = snapshot.closed_rows
    _record("closed_view_build", closed_view_started)
    if not closed_rows:
        raise RuntimeError(f"no proven closed kline data for {symbol}")
    analysis_start_dt = incremental_plan["analysis_start_dt"]
    analysis_cutoff = analysis_start_dt.strftime("%Y-%m-%d %H:%M:%S")
    analysis_slice_started = time.perf_counter()
    analysis_start_index = bisect_left(snapshot.time_keys, analysis_cutoff)
    analysis_rows = closed_rows[max(0, analysis_start_index) :]
    _record("analysis_slice", analysis_slice_started)
    if not analysis_rows:
        raise RuntimeError(f"no proven closed analysis kline data for {symbol}")
    _write_json_atomic(
        symbol_dir / f"{legacy_stub}_cache_summary.json",
        {
            "symbol": symbol,
            "base_level": base_level,
            "total_rows": len(logical_rows),
            "proven_closed_rows": len(closed_rows),
            "excluded_unproven_tail_rows": len(logical_rows) - len(closed_rows),
            "latest_kline_time": str(logical_rows[-1]["time"]) if logical_rows else None,
            "latest_closed_kline_time": str(closed_rows[-1]["time"]),
            "generation": generation.get("generation"),
            "cache_store": generation.get("schema_version"),
            "generation_epoch": generation.get("generation_epoch"),
            "generation_index": generation.get("generation_index"),
            "order_revision": snapshot.proof.order_revision,
            "closed_merkle_revision": snapshot.proof.closed_merkle_revision,
            "strict_validation": snapshot.strict_validated,
            "append_changed_rows": changed_rows,
        },
        ensure_ascii=False,
        indent=None,
    )
    incremental_plan["_logical_rows"] = logical_rows
    incremental_plan["_logical_snapshot"] = snapshot
    migrated_legacy_generation = bool(incremental_plan.get("_legacy_generation_migration"))
    full_strict_commit = mode != "incremental" or migrated_legacy_generation
    snapshot.metrics.update(
        {
            "snapshot_load_mode": (
                "full_strict_migration"
                if migrated_legacy_generation
                else ("append_overlap_suffix" if mode == "incremental" else "full_strict")
            ),
            "parse_rows": len(logical_rows) if full_strict_commit else 0,
            "overlap_rows": len(fetched_rows) if mode == "incremental" and not migrated_legacy_generation else 0,
            "legacy_generation_migration": migrated_legacy_generation,
            "full_dict_copy_count": 0,
            "logical_row_objects_reused": len(logical_rows),
            "first_changed_ordinal": snapshot.first_changed_ordinal,
            **(metrics if isinstance(performance_timing, dict) else {}),
        }
    )
    incremental_plan["_logical_input_unchanged"] = bool(
        previous_revision and previous_revision == snapshot.proof.order_revision and changed_rows == 0
    )
    return closed_rows, analysis_rows

def _run_symbol_rust_l0(
    *,
    base_level: str,
    legacy_stub: str,
    symbol_dir: Path,
    rust_bin: str,
    rust_timeout: int,
    analysis_rows: list[dict],
) -> list[dict]:
    csv_path = symbol_dir / f"{legacy_stub}_klines.csv"
    rust_data = run_rust_l0(analysis_rows, csv_path, rust_bin, base_level=base_level, timeout_seconds=rust_timeout)
    return rust_data["segments"]


def _run_symbol_python_l1l2(
    *,
    symbol: str,
    base_level: str,
    max_depth: int,
    segments: list[dict],
) -> tuple[list[dict], list[dict], dict]:
    flow = run_python_l1l2(segments, symbol, base_level, max_depth)
    l1_segs = flow["l1_projection"]["final_l1_segments"]
    l2_segs = flow["l2_projection"]["final_l2_segments"]
    return l1_segs, l2_segs, flow

def _stitch_and_build_display_payloads(
    *,
    mode: str,
    incremental_plan: dict[str, Any],
    previous_segments: dict[str, list[dict]],
    l0_segments: list[dict],
    l1_segments: list[dict],
    l2_segments: list[dict],
) -> dict[str, Any]:
    if mode == "incremental":
        replace_start = incremental_plan["requested_replace_start_dt"]
        full_l0 = _stitch_segments(previous_segments["L0"], l0_segments, replace_start)
        full_l1 = _stitch_segments(previous_segments["L1"], l1_segments, replace_start)
        full_l2 = _stitch_segments(previous_segments["L2"], l2_segments, replace_start)
    else:
        full_l0 = list(l0_segments)
        full_l1 = list(l1_segments)
        full_l2 = list(l2_segments)

    continuity = {"L0": _continuity_issues(full_l0), "L1": _continuity_issues(full_l1), "L2": _continuity_issues(full_l2)}
    display_segments = {
        "L0": build_display_segments(full_l0),
        "L1": build_display_segments(full_l1),
        "L2": build_display_segments(full_l2),
    }
    display_payloads = {
        "L0_full": build_display_payload(full_l0),
        "L1_full": build_display_payload(full_l1),
        "L2_full": build_display_payload(full_l2),
        "combined_full": build_display_payload(full_l1),
        "L0": build_display_payload(full_l0),
        "L1": build_display_payload(full_l1),
        "L2": build_display_payload(full_l2),
        "combined": build_display_payload(full_l1),
    }
    return {
        "full_l0": full_l0,
        "full_l1": full_l1,
        "full_l2": full_l2,
        "continuity": continuity,
        "display_segments": display_segments,
        "display_payloads": display_payloads,
    }

def _write_main_display_outputs(*, symbol_dir: Path, mt5_dir: Path, legacy_stub: str, display_payloads: dict[str, dict]) -> dict[str, Path]:
    local_paths: dict[str, Path] = {}
    for name, payload in display_payloads.items():
        local_paths[name] = _write_json_atomic(symbol_dir / f"{legacy_stub}_{name}.json", payload, ensure_ascii=False, indent=2)
    for name, payload in display_payloads.items():
        _write_json_atomic(mt5_dir / f"{legacy_stub}_{name}.json", payload, ensure_ascii=False, indent=2)
    return local_paths

def _write_auxiliary_outputs(
    *,
    symbol: str,
    base_level: str,
    symbol_dir: Path,
    mt5_dir: Path,
    legacy_stub: str,
    display_segments: dict[str, list[dict]],
    merged_rows: list[dict],
    local_paths: dict[str, Path],
    center_recent_l2_count: int,
) -> tuple[dict[str, dict], dict[str, str]]:
    auxiliary_payloads = _build_auxiliary_exports(
        symbol,
        base_level,
        display_segments,
        merged_rows,
        center_recent_l2_count=center_recent_l2_count,
    )
    auxiliary_failures = {
        name: str(payload.get("reason") or payload.get("status") or "error")
        for name, payload in auxiliary_payloads.items()
        if str(payload.get("status") or "ok").lower() in {"error", "source_error"}
    }
    if auxiliary_failures:
        print(f"  [{symbol}] WARNING: auxiliary MT5 exports failed: {auxiliary_failures}", flush=True)
    for name, payload in auxiliary_payloads.items():
        local_paths[name] = _write_json_atomic(symbol_dir / f"{legacy_stub}_{name}.json", payload, ensure_ascii=False, indent=2)
        _write_json_atomic(mt5_dir / f"{legacy_stub}_{name}.json", payload, ensure_ascii=False, indent=2)
    return auxiliary_payloads, auxiliary_failures


def _write_l0_movement_sidecar(
    *,
    symbol: str,
    base_level: str,
    symbol_dir: Path,
    legacy_stub: str,
    l0_segments: list[dict],
    local_paths: dict[str, Path],
    upgrade_segment_count: int = 9,
) -> dict[str, Any]:
    try:
        from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_movements

        payload = classify_l0_movements(
            l0_segments,
            symbol=symbol,
            base_level=base_level,
            upgrade_segment_count=upgrade_segment_count,
            recursive_projection_levels=1,
        )
        payload["status"] = "ok"
    except Exception as exc:
        payload = {
            "schema_version": "l0_movements_v1",
            "status": "error",
            "symbol": str(symbol),
            "base_level": str(base_level).upper(),
            "reason": str(exc)[:500],
            "segment_count": len(l0_segments),
            "center_count": 0,
            "movement_count": 0,
            "walk_count": 0,
            "candidate_l1_count": 0,
            "candidate_l1_refined_count": 0,
            "segments": [],
            "centers": [],
            "movements": [],
            "walks": [],
            "candidate_l1_segments": [],
            "candidate_l1_refined_segments": [],
            "recursive_projection": [],
            "events": [],
        }
    local_paths["L0_movements"] = _write_json_atomic(
        symbol_dir / f"{legacy_stub}_L0_movements.json",
        payload,
        ensure_ascii=False,
        indent=2,
    )
    return payload


def _recent_items(items: list[dict], count: int) -> list[dict]:
    safe_count = int(count or 0)
    if safe_count <= 0:
        return list(items)
    return list(items[-safe_count:])


def _payload_segments(payload: dict[str, Any] | None) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    segments = payload.get("segments")
    return list(segments) if isinstance(segments, list) else []


def _payload_centers(payload: dict[str, Any] | None) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    centers = payload.get("centers")
    return list(centers) if isinstance(centers, list) else []


def _build_mt5_display_payload(
    *,
    symbol: str,
    base_level: str,
    display_payloads: dict[str, dict],
    auxiliary_payloads: dict[str, dict],
    l0_recent_count: int,
    l1_recent_count: int,
    l2_recent_count: int,
    center_recent_count: int,
    bsp_recent_count: int,
) -> dict[str, Any]:
    """Build one small MT5-facing display file.

    This is additive to the legacy split JSON files.  The goal is to make the
    primary MQ5 renderer read/parse one compact payload instead of several large
    files.  Count=0 means full history for that layer.
    """
    l0 = _recent_items(_payload_segments(display_payloads.get("L0")), l0_recent_count)
    l1 = _recent_items(_payload_segments(display_payloads.get("L1")), l1_recent_count)
    l2 = _recent_items(_payload_segments(display_payloads.get("L2")), l2_recent_count)
    l1_centers = _recent_items(_payload_centers(auxiliary_payloads.get("L1_centers")), center_recent_count)
    l2_centers = _recent_items(_payload_centers(auxiliary_payloads.get("L2_centers")), center_recent_count)

    body: dict[str, Any] = {
        "schema_version": "mt5_display_v1",
        "generated_at": datetime.now().strftime("%Y.%m.%d %H:%M:%S"),
        "symbol": str(symbol),
        "base_level": str(base_level),
        "limits": {
            "L0_recent_count": int(l0_recent_count or 0),
            "L1_recent_count": int(l1_recent_count or 0),
            "L2_recent_count": int(l2_recent_count or 0),
            "center_recent_count": int(center_recent_count or 0),
            "bsp_recent_count": 0,
        },
        "counts": {
            "L0": len(l0),
            "L1": len(l1),
            "L2": len(l2),
            "L1_centers": len(l1_centers),
            "L2_centers": len(l2_centers),
        },
        "segments": {"L0": l0, "L1": l1, "L2": l2},
        "centers": {"L1": l1_centers, "L2": l2_centers},
    }
    revision_source = json.dumps(
        {
            "segments": body["segments"],
            "centers": body["centers"],
            "limits": body["limits"],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    body["revision"] = "sha256:" + hashlib.sha256(revision_source.encode("utf-8")).hexdigest()
    return body


def _write_mt5_display_output(
    *,
    symbol: str,
    base_level: str,
    symbol_dir: Path,
    mt5_dir: Path,
    legacy_stub: str,
    display_payloads: dict[str, dict],
    auxiliary_payloads: dict[str, dict],
    local_paths: dict[str, Path],
    l0_recent_count: int,
    l1_recent_count: int,
    l2_recent_count: int,
    center_recent_count: int,
    bsp_recent_count: int,
) -> dict[str, Any]:
    payload = _build_mt5_display_payload(
        symbol=symbol,
        base_level=base_level,
        display_payloads=display_payloads,
        auxiliary_payloads=auxiliary_payloads,
        l0_recent_count=l0_recent_count,
        l1_recent_count=l1_recent_count,
        l2_recent_count=l2_recent_count,
        center_recent_count=center_recent_count,
        bsp_recent_count=bsp_recent_count,
    )
    local_paths["mt5_display"] = _write_json_atomic(
        symbol_dir / f"{legacy_stub}_mt5_display.json",
        payload,
        ensure_ascii=False,
        indent=None,
    )
    _write_json_atomic(
        mt5_dir / f"{legacy_stub}_mt5_display.json",
        payload,
        ensure_ascii=False,
        indent=None,
    )
    return payload
