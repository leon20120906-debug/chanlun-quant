from __future__ import annotations

from . import core as _core
from . import job as _job
from .signal_push import apply_signal_push_to_cycle_manifest as _apply_signal_push_to_cycle_manifest

globals().update({name: getattr(_core, name) for name in dir(_core) if not name.startswith("__")})
globals().update({name: getattr(_job, name) for name in dir(_job) if not name.startswith("__")})


def run_mt5_sync_cycle(
    *,
    symbols: Sequence[str],
    base_levels: Sequence[str],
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
    max_workers: int = DEFAULT_MAX_WORKERS,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_root)
    output_dir.mkdir(parents=True, exist_ok=True)
    resolved_mt5_files_dir = resolve_mt5_files_dir(mt5_files_dir)

    jobs: list[dict[str, Any]] = []
    for symbol in symbols:
        for base_level in base_levels:
            jobs.append(
                {
                    "symbol": str(symbol),
                    "base_level": str(base_level).upper(),
                    "start_date": str(start_date),
                    "end_date": str(end_date),
                    "output_root": str(output_dir),
                    "mt5_files_dir": str(resolved_mt5_files_dir),
                    "l0_input_path": str(l0_input_path) if l0_input_path is not None else "",
                    "window_days": int(window_days),
                    "overlap_days": int(overlap_days),
                    "fetch_chunk_days": int(fetch_chunk_days),
                    "max_depth": int(max_depth),
                    "recent_l2_segment_count": int(recent_l2_segment_count),
                    "incremental_enabled": bool(incremental_enabled),
                    "incremental_tail_l2_segment_count": int(incremental_tail_l2_segment_count),
                    "incremental_warmup_days": int(incremental_warmup_days),
                    "recursive_refinement_enabled": bool(recursive_refinement_enabled),
                }
            )

    started_at = datetime.now()
    results: list[dict[str, Any]] = []
    worker_count = min(max(1, int(max_workers)), len(jobs)) if jobs else 1

    if worker_count <= 1:
        for job in jobs:
            result = _run_mt5_symbol_level_job_safe(job)
            results.append(result)
            if progress_callback is not None:
                progress_callback(
                    {
                        "completed": int(len(results)),
                        "total": int(len(jobs)),
                        "success_count": int(sum(1 for item in results if item.get("ok"))),
                        "failure_count": int(sum(1 for item in results if not item.get("ok"))),
                        "result": result,
                    }
                )
    else:
        with ProcessPoolExecutor(max_workers=worker_count) as executor:
            futures = [executor.submit(_run_mt5_symbol_level_job_safe, job) for job in jobs]
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                if progress_callback is not None:
                    progress_callback(
                        {
                            "completed": int(len(results)),
                            "total": int(len(jobs)),
                            "success_count": int(sum(1 for item in results if item.get("ok"))),
                            "failure_count": int(sum(1 for item in results if not item.get("ok"))),
                            "result": result,
                        }
                    )

    success_results = [item for item in results if item.get("ok")]
    failure_results = [item for item in results if not item.get("ok")]
    finished_at = datetime.now()
    cycle_id = started_at.strftime("%Y%m%d_%H%M%S")
    cycle_manifest = {
        "flow": "mt5_periodic_sync_cycle",
        "cycle_id": cycle_id,
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_seconds": round((finished_at - started_at).total_seconds(), 3),
        "requested": {
            "symbols": [str(item) for item in symbols],
            "base_levels": [str(item).upper() for item in base_levels],
            "start_date": str(start_date),
            "end_date": str(end_date),
            "window_days": int(window_days),
            "overlap_days": int(overlap_days),
            "fetch_chunk_days": int(fetch_chunk_days),
            "max_depth": int(max_depth),
            "recent_l2_segment_count": int(recent_l2_segment_count),
            "incremental_enabled": bool(incremental_enabled),
            "incremental_tail_l2_segment_count": int(incremental_tail_l2_segment_count),
            "incremental_warmup_days": int(incremental_warmup_days),
            "recursive_refinement_enabled": bool(recursive_refinement_enabled),
            "max_workers": int(worker_count),
            "l0_input_path": str(l0_input_path or ""),
            "resolved_mt5_files_dir": str(resolved_mt5_files_dir),
        },
        "summary": {
            "job_count": int(len(jobs)),
            "success_count": int(len(success_results)),
            "failure_count": int(len(failure_results)),
        },
        "results": results,
    }
    cycle_manifest_path = output_dir / f"mt5_periodic_sync_cycle_{cycle_id}.json"
    latest_manifest_path = output_dir / "mt5_periodic_sync_cycle_latest.json"
    _write_json_atomic(cycle_manifest_path, cycle_manifest, ensure_ascii=False, indent=2)
    _write_json_atomic(latest_manifest_path, cycle_manifest, ensure_ascii=False, indent=2)
    cycle_manifest["manifest_path"] = str(cycle_manifest_path)
    cycle_manifest["latest_manifest_path"] = str(latest_manifest_path)
    return cycle_manifest
