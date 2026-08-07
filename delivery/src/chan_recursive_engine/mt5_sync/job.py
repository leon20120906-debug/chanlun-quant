from __future__ import annotations

from . import core as _core

globals().update({name: getattr(_core, name) for name in dir(_core) if not name.startswith("__")})


def run_mt5_symbol_level_job(
    *,
    symbol: str,
    base_level: str,
    start_date: str,
    end_date: str,
    output_root: str | Path,
    mt5_files_dir: str | Path,
    l0_input_path: str | Path | None = None,
    window_days: int = DEFAULT_WINDOW_DAYS,
    overlap_days: int = DEFAULT_WINDOW_OVERLAP_DAYS,
    fetch_chunk_days: int = DEFAULT_FETCH_CHUNK_DAYS,
    max_depth: int = DEFAULT_MAX_DEPTH,
    recent_l2_segment_count: int = DEFAULT_RECENT_L2_SEGMENT_COUNT,
    incremental_enabled: bool = DEFAULT_INCREMENTAL_ENABLED,
    incremental_tail_l2_segment_count: int = DEFAULT_INCREMENTAL_TAIL_L2_SEGMENT_COUNT,
    incremental_warmup_days: int = DEFAULT_INCREMENTAL_WARMUP_DAYS,
    recursive_refinement_enabled: bool = DEFAULT_RECURSIVE_REFINEMENT_ENABLED,
    fetch_klines_func: Callable[..., list[dict[str, Any]]] | None = None,
    _recovery_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    MT5_COPY_WARNINGS.clear()
    job_started_at = datetime.now()
    job_started_mono = time.monotonic()
    symbol_text = str(symbol).strip()
    base_level_text = str(base_level).strip().upper()
    if not symbol_text:
        raise RuntimeError("symbol is required")

    start_dt = _parse_date(str(start_date))
    end_dt_exclusive = _resolve_end_date(str(end_date))
    if end_dt_exclusive <= start_dt:
        raise RuntimeError(f"invalid date range: {start_dt} -> {end_dt_exclusive}")

    output_dir = Path(output_root)
    mt5_dir = Path(mt5_files_dir)
    stub = build_symbol_level_stub(symbol_text, base_level_text)
    work_dir = output_dir / stub
    chunks_dir = work_dir / "chunks"
    fetcher = fetch_klines_func or fetch_mt5_klines_chunked
    combined_klines_path = work_dir / f"{stub}_combined_klines.json"
    local_paths = {
        "L0": work_dir / f"{stub}_L0.json",
        "L1": work_dir / f"{stub}_L1.json",
        "L2": work_dir / f"{stub}_L2.json",
        "L0_full": work_dir / f"{stub}_L0_full.json",
        "L1_full": work_dir / f"{stub}_L1_full.json",
        "L2_full": work_dir / f"{stub}_L2_full.json",
        "combined": work_dir / f"{stub}_combined.json",
        "combined_full": work_dir / f"{stub}_combined_full.json",
    }
    provenance_paths = {
        "segment_provenance": work_dir / f"{stub}_segment_provenance.json",
        "L1_groups": work_dir / f"{stub}_L1_groups.json",
        "L2_groups": work_dir / f"{stub}_L2_groups.json",
        "bsp_flow": work_dir / f"{stub}_bsp_flow.json",
        "ea_signal": work_dir / f"{stub}_ea_signal.json",
        "centers": work_dir / f"{stub}_centers.json",
        "L1_centers": work_dir / f"{stub}_L1_centers.json",
        "L2_centers": work_dir / f"{stub}_L2_centers.json",
        "L0_movements": work_dir / f"{stub}_L0_movements.json",
    }
    mt5_paths = {
        "L0": mt5_dir / f"{stub}_L0.json",
        "L1": mt5_dir / f"{stub}_L1.json",
        "L2": mt5_dir / f"{stub}_L2.json",
        "L0_full": mt5_dir / f"{stub}_L0_full.json",
        "L1_full": mt5_dir / f"{stub}_L1_full.json",
        "L2_full": mt5_dir / f"{stub}_L2_full.json",
        "combined": mt5_dir / f"{stub}_combined.json",
        "combined_full": mt5_dir / f"{stub}_combined_full.json",
        "bsp_flow": mt5_dir / f"{stub}_bsp_flow.json",
        "ea_signal": mt5_dir / f"{stub}_ea_signal.json",
        "centers": mt5_dir / f"{stub}_centers.json",
        "L1_centers": mt5_dir / f"{stub}_L1_centers.json",
        "L2_centers": mt5_dir / f"{stub}_L2_centers.json",
    }

    work_dir.mkdir(parents=True, exist_ok=True)
    mt5_dir.mkdir(parents=True, exist_ok=True)
    chunks_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_existing_chunk_files(chunks_dir, stub)

    incremental_plan = (
        _resolve_incremental_fetch_plan(
            combined_klines_path=combined_klines_path,
            previous_l2_full_path=local_paths["L2"],
            requested_start_dt=start_dt,
            requested_end_dt_exclusive=end_dt_exclusive,
            tail_l2_segment_count=int(incremental_tail_l2_segment_count),
            warmup_days=int(incremental_warmup_days),
        )
        if bool(incremental_enabled)
        else {
            "mode": "full",
            "cached_rows": [],
            "fetch_start_dt": start_dt,
            "analysis_start_dt": start_dt,
            "requested_replace_start_dt": start_dt,
            "reason": "incremental_disabled",
        }
    )
    fetch_start_dt = incremental_plan["fetch_start_dt"]
    analysis_start_dt = incremental_plan["analysis_start_dt"]
    requested_replace_start_dt = incremental_plan["requested_replace_start_dt"]
    previous_full_segments = {
        "L0": _load_payload_segments(local_paths["L0_full"]),
        "L1": _load_payload_segments(local_paths["L1_full"]),
        "L2": _load_payload_segments(local_paths["L2"]),
    }

    if str(incremental_plan.get("mode")) == "incremental":
        windows = [(fetch_start_dt, end_dt_exclusive)]
    else:
        windows = build_date_windows(
            start_dt,
            end_dt_exclusive,
            window_days=int(window_days),
            overlap_days=int(overlap_days),
        )

    all_chunk_rows: list[list[dict[str, Any]]] = []
    chunk_manifest_items: list[dict[str, Any]] = []
    for chunk_index, (window_start, window_end) in enumerate(windows, start=1):
        rows = fetcher(
            symbol=symbol_text,
            base_level=base_level_text,
            start_dt=window_start,
            end_dt_exclusive=window_end,
            chunk_days=int(fetch_chunk_days),
        )
        chunk_path = chunks_dir / (
            f"{stub}_chunk_{chunk_index:03d}_{window_start.strftime('%Y%m%d')}_{window_end.strftime('%Y%m%d')}.json"
        )
        chunk_payload = {
            "symbol": symbol_text,
            "base_level": base_level_text,
            "chunk_index": int(chunk_index),
            "range": {
                "start": window_start.strftime("%Y-%m-%d"),
                "end_exclusive": window_end.strftime("%Y-%m-%d"),
            },
            "kline_count": int(len(rows)),
            "rows": rows,
        }
        _write_json_atomic(chunk_path, chunk_payload, ensure_ascii=False, indent=2)
        all_chunk_rows.append(list(rows))
        chunk_manifest_items.append(
            {
                "chunk_index": int(chunk_index),
                "range": {
                    "start": window_start.strftime("%Y-%m-%d"),
                    "end_exclusive": window_end.strftime("%Y-%m-%d"),
                },
                "kline_count": int(len(rows)),
                "path": str(chunk_path),
            }
        )

    cached_prefix_rows = list(incremental_plan.get("cached_prefix_rows") or [])
    merged_rows = merge_kline_rows([cached_prefix_rows, *all_chunk_rows])
    if not merged_rows:
        raise RuntimeError(f"no kline data fetched for {symbol_text} {base_level_text}")
    combined_klines_payload = {
        "symbol": symbol_text,
        "base_level": base_level_text,
        "requested_range": {
            "start": start_dt.strftime("%Y-%m-%d"),
            "end_exclusive": end_dt_exclusive.strftime("%Y-%m-%d"),
        },
        "actual_range": {
            "start": str(merged_rows[0]["time"]),
            "end": str(merged_rows[-1]["time"]),
        },
        "window_days": int(window_days),
        "overlap_days": int(overlap_days),
        "fetch_chunk_days": int(fetch_chunk_days),
        "chunk_count": int(len(chunk_manifest_items)),
        "kline_count": int(len(merged_rows)),
        "update_mode": str(incremental_plan.get("mode") or "full"),
        "analysis_start": analysis_start_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "chunks": chunk_manifest_items,
        "rows": merged_rows,
    }
    _write_json_atomic(combined_klines_path, combined_klines_payload, ensure_ascii=False, indent=2)

    analysis_rows = [
        dict(item)
        for item in merged_rows
        if _parse_segment_time_text(item.get("time")) >= analysis_start_dt
    ]
    normalized_rows = normalize_snapshot_rows(analysis_rows)
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 200000, min(500000, len(normalized_rows) * 4)))

    l0_input_text = str(l0_input_path or "").strip()
    if l0_input_text:
        l0_input_candidate = Path(l0_input_text)
        if l0_input_candidate.is_dir():
            matched = False
            for candidate_name in (
                f"{stub}_l0_segments.json",
                f"{stub}_L0.json",
                f"{stub}_l0.json",
            ):
                candidate_file = l0_input_candidate / candidate_name
                if candidate_file.exists():
                    l0_input_candidate = candidate_file
                    matched = True
                    break
            if not matched:
                raise FileNotFoundError(
                    f"no L0 input JSON found in directory {l0_input_candidate} for stub {stub}"
                )
        l0_input_file = l0_input_candidate
        if not l0_input_file.exists():
            raise FileNotFoundError(f"L0 input JSON not found: {l0_input_file}")
        l0_segments = _load_payload_segments(l0_input_file)
        if not l0_segments:
            raise RuntimeError(f"no L0 segments found in input JSON: {l0_input_file}")
        l0_payload_source = {
            "mode": "input_json",
            "path": str(l0_input_file.resolve()),
            "segment_count": int(len(l0_segments)),
        }
    else:
        level0 = compute_level0_from_klines(symbol=symbol_text, base_level=base_level_text, klines=normalized_rows)
        level0_payload = level0.to_dict()
        l0_segments = list(level0_payload["data"]["segments"])
        l0_payload_source = {
            "mode": "computed_level0",
            "segment_count": int(len(l0_segments)),
            "level0_stats": dict(level0.stats),
        }

    payload = run_alternating_group_flow_from_l0_segments(
        source_segments=l0_segments,
        ab_min_run_len=1,
        ab_confirm_opposite_len=1,
        connect_group_gaps=True,
        mark_connected_groups=True,
        enable_singleton_contained_merge=True,
        enable_adjacent_same_direction_merge=True,
        enable_recursive_refinement=bool(recursive_refinement_enabled),
        recursive_payload={
            "info": {
                "symbol": symbol_text,
                "base_level": base_level_text,
                "max_depth": int(max_depth),
            },
            "layers": [],
        },
    )

    derived = dict(payload.get("_derived") or {})
    l0_segments = list(derived.get("l0_segments") or [])
    l1_projection = dict(payload.get("l1_projection") or {})
    l1_segments = list(l1_projection.get("final_l1_segments") or [])
    l2_projection = dict(payload.get("l2_projection") or {})
    l2_segments = list(l2_projection.get("final_l2_segments") or [])
    recomputed_minimal_segments = {
        "L0": _build_mt5_display_segments(l0_segments),
        "L1": _build_mt5_display_segments(l1_segments),
        "L2": _build_mt5_display_segments(l2_segments),
    }
    stitched_full_segments: dict[str, list[dict[str, Any]]] = {}
    replace_starts: dict[str, str | None] = {}
    for layer in ("L0", "L1", "L2"):
        if str(incremental_plan.get("mode")) == "incremental" and previous_full_segments[layer]:
            stitched, actual_replace_start = _stitch_display_segments(
                previous_full_segments[layer],
                recomputed_minimal_segments[layer],
                requested_replace_start=requested_replace_start_dt,
            )
        else:
            stitched = list(recomputed_minimal_segments[layer])
            actual_replace_start = None
        stitched_full_segments[layer] = stitched
        replace_starts[layer] = (
            actual_replace_start.strftime("%Y-%m-%d %H:%M:%S") if actual_replace_start is not None else None
        )

    continuity_report = _build_continuity_report_by_layer(stitched_full_segments)
    if str(incremental_plan.get("mode")) == "incremental":
        previous_continuity_report = _build_continuity_report_by_layer(previous_full_segments)
        continuity_issue_layers = _new_continuity_issue_layers(continuity_report, previous_continuity_report)
        if continuity_issue_layers:
            return run_mt5_symbol_level_job(
                symbol=symbol_text,
                base_level=base_level_text,
                start_date=start_date,
                end_date=end_date,
                output_root=output_root,
                mt5_files_dir=mt5_files_dir,
                l0_input_path=l0_input_path,
                window_days=window_days,
                overlap_days=overlap_days,
                fetch_chunk_days=fetch_chunk_days,
                max_depth=max_depth,
                recent_l2_segment_count=recent_l2_segment_count,
                incremental_enabled=False,
                incremental_tail_l2_segment_count=incremental_tail_l2_segment_count,
                incremental_warmup_days=incremental_warmup_days,
                recursive_refinement_enabled=bool(recursive_refinement_enabled),
                fetch_klines_func=fetcher,
                _recovery_context={
                    "triggered": True,
                    "from_mode": "incremental",
                    "to_mode": "full",
                    "reason": "stitched_segment_continuity_gap",
                    "affected_layers": continuity_issue_layers,
                    "continuity_report": continuity_report,
                },
            )

    l0_movement_payload = classify_l0_movements(
        stitched_full_segments["L0"],
        symbol=symbol_text,
        base_level=base_level_text,
        upgrade_segment_count=9,
        recursive_projection_levels=1,
    )

    display_segments, display_payloads = _build_display_payloads_for_export(
        stitched_full_segments=stitched_full_segments,
    )
    display_l0_segments = list(display_segments["L0"])
    display_l1_segments = list(display_segments["L1"])
    segment_provenance, bsp_flow_payload, ea_signal_payload = _write_mt5_symbol_level_exports(
        symbol=symbol_text,
        base_level=base_level_text,
        update_mode=str(incremental_plan.get("mode") or "full"),
        payload=payload,
        local_paths=local_paths,
        provenance_paths=provenance_paths,
        mt5_paths=mt5_paths,
        display_segments=display_segments,
        display_payloads=display_payloads,
        merged_rows=merged_rows,
    )
    _write_json_atomic(provenance_paths["L0_movements"], l0_movement_payload, ensure_ascii=False, indent=2)

    job_finished_at = datetime.now()
    manifest = {
        "flow": "mt5_periodic_sync",
        "symbol": symbol_text,
        "base_level": base_level_text,
        "started_at": job_started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": job_finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_seconds": round(time.monotonic() - job_started_mono, 3),
        "requested_range": {
            "start": start_dt.strftime("%Y-%m-%d"),
            "end_exclusive": end_dt_exclusive.strftime("%Y-%m-%d"),
        },
        "actual_range": {
            "start": str(merged_rows[0]["time"]),
            "end": str(merged_rows[-1]["time"]),
        },
        "window_days": int(window_days),
        "overlap_days": int(overlap_days),
        "fetch_chunk_days": int(fetch_chunk_days),
        "max_depth": int(max_depth),
        "recent_l2_segment_count": int(recent_l2_segment_count),
        "incremental_enabled": bool(incremental_enabled),
        "incremental_tail_l2_segment_count": int(incremental_tail_l2_segment_count),
        "incremental_warmup_days": int(incremental_warmup_days),
        "recursive_refinement_enabled": bool(recursive_refinement_enabled),
        "chunk_count": int(len(chunk_manifest_items)),
        "kline_count": int(len(merged_rows)),
        "analysis_kline_count": int(len(analysis_rows)),
        "update_mode": str(incremental_plan.get("mode") or "full"),
        "l0_source": l0_payload_source,
        "segment_counts": {
            "L0_full": int(len(stitched_full_segments["L0"])),
            "L0_display": int(len(display_l0_segments)),
            "L1_full": int(len(stitched_full_segments["L1"])),
            "L1_display": int(len(display_l1_segments)),
            "L2_full": int(len(stitched_full_segments["L2"])),
        },
        "files": {
            "work_dir": str(work_dir),
            "chunks_dir": str(chunks_dir),
            "combined_klines_json": str(combined_klines_path),
            "local_l0_json": str(local_paths["L0"]),
            "local_l1_json": str(local_paths["L1"]),
            "local_l2_json": str(local_paths["L2"]),
            "local_l0_full_json": str(local_paths["L0_full"]),
            "local_l1_full_json": str(local_paths["L1_full"]),
            "local_l2_full_json": str(local_paths.get("L2_full", "")),
            "local_combined_json": str(local_paths["combined"]),
            "local_combined_full_json": str(local_paths["combined_full"]),
            "local_segment_provenance_json": str(provenance_paths["segment_provenance"]),
            "local_l1_groups_json": str(provenance_paths["L1_groups"]),
            "local_l2_groups_json": str(provenance_paths["L2_groups"]),
            "local_bsp_flow_json": str(provenance_paths["bsp_flow"]),
            "local_ea_signal_json": str(provenance_paths["ea_signal"]),
            "local_centers_json": str(provenance_paths.get("centers", "")),
            "local_l1_centers_json": str(provenance_paths.get("L1_centers", "")),
            "local_l2_centers_json": str(provenance_paths.get("L2_centers", "")),
            "local_l0_movements_json": str(provenance_paths.get("L0_movements", "")),
            "mt5_l0_json": str(mt5_paths["L0"]),
            "mt5_l1_json": str(mt5_paths["L1"]),
            "mt5_l2_json": str(mt5_paths["L2"]),
            "mt5_l0_full_json": str(mt5_paths["L0_full"]),
            "mt5_l1_full_json": str(mt5_paths["L1_full"]),
            "mt5_l2_full_json": str(mt5_paths.get("L2_full", "")),
            "mt5_combined_json": str(mt5_paths["combined"]),
            "mt5_combined_full_json": str(mt5_paths["combined_full"]),
            "mt5_bsp_flow_json": str(mt5_paths["bsp_flow"]),
            "mt5_ea_signal_json": str(mt5_paths["ea_signal"]),
            "mt5_centers_json": str(mt5_paths.get("centers", "")),
            "mt5_l1_centers_json": str(mt5_paths.get("L1_centers", "")),
            "mt5_l2_centers_json": str(mt5_paths.get("L2_centers", "")),
        },
        "incremental": {
            "mode": str(incremental_plan.get("mode") or "full"),
            "reason": str(incremental_plan.get("reason") or ""),
            "fetch_start": fetch_start_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "analysis_start": analysis_start_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "requested_replace_start": requested_replace_start_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "cached_row_count_before": int(len(incremental_plan.get("cached_rows") or [])),
            "cached_prefix_row_count": int(len(cached_prefix_rows)),
            "fetched_row_count": int(sum(len(rows) for rows in all_chunk_rows)),
            "replace_starts": replace_starts,
        },
        "display_window": {
            "enabled": False,
            "reason": "mt5_terminal_exports_full_layers",
        },
        "continuity": continuity_report,
        "l0_movements": {
            "status": "ok",
            "segment_count": int(l0_movement_payload.get("segment_count") or 0),
            "center_count": int(l0_movement_payload.get("center_count") or 0),
            "movement_count": int(l0_movement_payload.get("movement_count") or 0),
            "walk_count": int(l0_movement_payload.get("walk_count") or 0),
            "candidate_l1_count": int(l0_movement_payload.get("candidate_l1_count") or 0),
            "candidate_l1_refined_count": int(l0_movement_payload.get("candidate_l1_refined_count") or 0),
            "recursive_projection_level_count": int(len(l0_movement_payload.get("recursive_projection") or [])),
            "event_count": int(len(l0_movement_payload.get("events") or [])),
            "file": str(provenance_paths.get("L0_movements", "")),
        },
        "bsp_flow": {
            "status": str(bsp_flow_payload.get("status") or ""),
            "case_count": int(bsp_flow_payload.get("case_count") or 0),
            "selected_enter_count": int(
                dict(dict(bsp_flow_payload.get("selected_case") or {}).get("counts") or {}).get("enter") or 0
            ),
            "selected_prepare_count": int(
                dict(dict(bsp_flow_payload.get("selected_case") or {}).get("counts") or {}).get("prepare") or 0
            ),
            "selected_wait_count": int(
                dict(dict(bsp_flow_payload.get("selected_case") or {}).get("counts") or {}).get("wait") or 0
            ),
        },
        "ea_signal": {
            "status": str(ea_signal_payload.get("status") or ""),
            "signal_id": str(dict(ea_signal_payload.get("signal") or {}).get("signal_id") or ""),
            "side": str(dict(ea_signal_payload.get("signal") or {}).get("side") or ""),
            "action": str(dict(ea_signal_payload.get("signal") or {}).get("action") or ""),
        },
        "recovery": (
            dict(_recovery_context)
            if isinstance(_recovery_context, dict)
            else {"triggered": False}
        ),
        "mt5_copy": {
            "warning_count": int(len(MT5_COPY_WARNINGS)),
            "warnings": list(MT5_COPY_WARNINGS),
        },
        "revisions": {layer: str(payload_item["revision"]) for layer, payload_item in display_payloads.items()},
    }
    manifest_path = work_dir / f"{stub}_sync_manifest.json"
    _write_json_atomic(manifest_path, manifest, ensure_ascii=False, indent=2)
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def _run_mt5_symbol_level_job_safe(kwargs: dict[str, Any]) -> dict[str, Any]:
    symbol = str(kwargs.get("symbol") or "")
    base_level = str(kwargs.get("base_level") or "")
    started_at = datetime.now()
    started_mono = time.monotonic()
    try:
        manifest = run_mt5_symbol_level_job(**kwargs)
        return {
            "ok": True,
            "symbol": symbol,
            "base_level": base_level,
            "manifest": manifest,
            "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "duration_seconds": round(time.monotonic() - started_mono, 3),
        }
    except Exception as exc:
        return {
            "ok": False,
            "symbol": symbol,
            "base_level": base_level,
            "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "duration_seconds": round(time.monotonic() - started_mono, 3),
            "reason": str(exc),
            "traceback": traceback.format_exc(),
        }


