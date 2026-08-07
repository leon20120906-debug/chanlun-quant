from __future__ import annotations

import shutil
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from mt5_sync_support.display import (
    _build_auxiliary_exports,
    _continuity_issues,
    _stitch_segments,
    build_display_payload,
    build_display_segments,
)
from mt5_sync_support.closed_bars import select_proven_closed_rows
from mt5_sync_support.fetch import (
    _load_json_if_exists,
    _load_payload_segments_from_candidates,
    build_date_windows,
    fetch_mt5_klines_chunked,
    merge_kline_rows,
    resolve_incremental_fetch_plan,
)
from mt5_sync_support.io import _write_json_atomic
from mt5_sync_support.runtime import run_cache_filter, run_python_l1l2, run_rust_l0

def _parse_start_date(value: Any) -> datetime:
    text = str(value or "").strip()
    return datetime.strptime(text[:10], "%Y-%m-%d") if text else datetime.now() - timedelta(days=365)

def _parse_end_date(value: Any) -> datetime:
    text = str(value or "").strip()
    if text:
        return datetime.strptime(text[:10], "%Y-%m-%d")
    return datetime.now() + timedelta(days=1)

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

def _load_previous_display_segments(*, symbol_dir: Path, old_symbol_dir: Path, legacy_stub: str, raw_stub: str) -> dict[str, list[dict]]:
    return {
        "L0": _load_payload_segments_from_candidates([
            symbol_dir / f"{legacy_stub}_L0_full.json",
            old_symbol_dir / f"{raw_stub}_L0_full.json",
        ]),
        "L1": _load_payload_segments_from_candidates([
            symbol_dir / f"{legacy_stub}_L1_full.json",
            old_symbol_dir / f"{raw_stub}_L1_full.json",
        ]),
        "L2": _load_payload_segments_from_candidates([
            symbol_dir / f"{legacy_stub}_L2_full.json",
            old_symbol_dir / f"{raw_stub}_L2_full.json",
        ]),
    }

def _resolve_symbol_fetch_plan(
    *,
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
        cached_prefix = run_cache_filter(
            combined_klines_path,
            rust_bin,
            symbol_dir,
            before_dt=plan["fetch_start_dt"],
            timeout_seconds=30,
        )
    else:
        cached_prefix = []
    plan["cached_prefix_rows"] = cached_prefix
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
) -> list[list[dict]]:
    if mode == "incremental":
        windows = [(fetch_start_dt, end_dt_exclusive)]
    else:
        windows = build_date_windows(start_dt, end_dt_exclusive, window_days=window_days, overlap_days=overlap_days)
    all_chunk_rows: list[list[dict]] = []
    record_stage("fetch_start", mode=mode, window_count=len(windows), fetch_start=fetch_start_dt.strftime("%Y-%m-%d"))
    for wi, (window_start, window_end) in enumerate(windows):
        record_stage(
            "fetch_window",
            window_index=wi + 1,
            window_count=len(windows),
            window_start=window_start.strftime("%Y-%m-%d %H:%M:%S"),
            window_end=window_end.strftime("%Y-%m-%d %H:%M:%S"),
        )
        rows = fetch_mt5_klines_chunked(
            symbol,
            base_level,
            window_start,
            window_end,
            fetch_chunk_days,
            chunk_timeout_seconds=fetch_chunk_timeout_seconds,
        )
        all_chunk_rows.append(rows)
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
) -> tuple[list[dict], list[dict]]:
    cached_prefix = incremental_plan.get("cached_prefix_rows", [])
    merged_rows = merge_kline_rows([cached_prefix, *all_chunk_rows])
    if not merged_rows:
        raise RuntimeError(f"no kline data for {symbol}")

    _write_json_atomic(
        combined_klines_path,
        {
            "symbol": symbol,
            "base_level": base_level,
            "kline_count": len(merged_rows),
            "update_mode": incremental_plan["mode"],
            "rows": merged_rows,
        },
        ensure_ascii=False,
        indent=None,
    )
    closed_rows = select_proven_closed_rows(merged_rows, base_level=base_level)
    if not closed_rows:
        raise RuntimeError(f"no proven closed kline data for {symbol}")
    analysis_rows = run_cache_filter(
        combined_klines_path,
        rust_bin,
        symbol_dir,
        since_dt=incremental_plan["analysis_start_dt"],
        timeout_seconds=30,
    )
    analysis_rows = select_proven_closed_rows(analysis_rows, base_level=base_level)
    if not analysis_rows:
        raise RuntimeError(f"no proven closed analysis kline data for {symbol}")
    _write_json_atomic(
        symbol_dir / f"{legacy_stub}_cache_summary.json",
        {
            "total_rows": len(merged_rows),
            "proven_closed_rows": len(closed_rows),
            "excluded_unproven_tail_rows": len(merged_rows) - len(closed_rows),
            "latest_kline_time": str(merged_rows[-1]["time"]) if merged_rows else None,
            "latest_closed_kline_time": str(closed_rows[-1]["time"]),
        },
        ensure_ascii=False,
        indent=None,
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
