from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
VER5_SRC = ROOT.parents[1] / "delivery" / "src"
if str(VER5_SRC) not in sys.path:
    sys.path.append(str(VER5_SRC))

import mt5_sync_engine
from mt5_sync_support import job


def _seg(name: str, t1: str, p1: float, t2: str, p2: float) -> dict:
    return {"name": name, "t1": t1, "p1": p1, "t2": t2, "p2": p2, "is_sure": True}


def test_process_symbol_full_mode_golden_outputs_without_mt5_or_rust(tmp_path, monkeypatch):
    rows = [
        {"time": "2026-01-01 00:00:00", "open": 1.0, "high": 1.2, "low": 0.9, "close": 1.1, "volume": 10},
        {"time": "2026-01-01 00:01:00", "open": 1.1, "high": 1.3, "low": 1.0, "close": 1.2, "volume": 11},
        {"time": "2026-01-01 00:02:00", "open": 1.2, "high": 1.4, "low": 1.1, "close": 1.3, "volume": 12},
    ]
    l0_segments = [
        _seg("seg1", "2026-01-01 00:00:00", 1.0, "2026-01-01 00:01:00", 1.2),
        _seg("seg2", "2026-01-01 00:01:00", 1.2, "2026-01-01 00:02:00", 1.1),
    ]
    l1_segments = [_seg("seg1", "2026-01-01 00:00:00", 1.0, "2026-01-01 00:02:00", 1.1)]

    monkeypatch.setattr(job, "fetch_mt5_klines_chunked", lambda *args, **kwargs: rows)
    monkeypatch.setattr(job, "run_cache_filter", lambda *args, **kwargs: rows)
    monkeypatch.setattr(job, "run_rust_l0", lambda *args, **kwargs: {"segments": l0_segments})
    monkeypatch.setattr(
        job,
        "run_python_l1l2",
        lambda *args, **kwargs: {
            "l1_projection": {"final_l1_segments": l1_segments},
            "l2_projection": {"final_l2_segments": []},
            "segment_provenance": {},
        },
    )

    result = mt5_sync_engine.process_symbol({
        "symbol": "EURUSD",
        "base_level": "1M",
        "output_dir": str(tmp_path / "local"),
        "mt5_dir": str(tmp_path / "mt5"),
        "rust_bin": "unused-seg-runner.exe",
        "window_days": 40,
        "overlap_days": 5,
        "fetch_chunk_days": 14,
        "max_depth": 2,
        "start_date": "2026-01-01",
        "end_date": "2026-01-02",
        "rust_timeout_seconds": 300,
        "fetch_chunk_timeout_seconds": 1,
        "auxiliary_enabled": False,
        "higher_level_engine": "legacy",
    })

    elapsed = result.pop("elapsed")
    assert 0.0 <= elapsed < 5.0
    stage_timing = result.pop("stage_timing")
    assert set(stage_timing) == {
        "plan",
        "fetch",
        "cache_analysis",
        "rust_l0",
        "python_l1l2",
        "stitch_display",
        "main_writes",
        "l0_movement_sidecar",
        "auxiliary_exports",
        "mt5_display_export",
    }
    assert all(0.0 <= float(value) < 5.0 for value in stage_timing.values())
    assert result == {
        "symbol": "EURUSD",
        "base_level": "1M",
        "status": "ok",
        "mode": "full",
        "fetch_start": "2026-01-01",
        "reason": "missing_cache",
            "bars": 2,
            "total_bars": 2,
        "L0": 2,
        "L1": 1,
        "L2": 0,
        "auxiliary_files": [],
        "mt5_display_file": True,
        "mt5_display_counts": {"L0": 2, "L1": 1, "L2": 0, "L1_centers": 0, "L2_centers": 0},
        "l0_movement_file": str(tmp_path / "local" / "EURUSD_KL_TYPE_K_1M" / "EURUSD_KL_TYPE_K_1M_L0_movements.json"),
        "l0_movement_status": "ok",
        "l0_movement_counts": {"segments": 2, "centers": 0, "movements": 1, "walks": 1, "candidate_l1": 1, "candidate_l1_refined": 1, "recursive_projection_levels": 1, "events": 0},
        "auxiliary_status": "disabled",
        "auxiliary_failures": {},
        "continuity": {"L0": [], "L1": [], "L2": []},
        "cache_snapshot_metrics": {
            "strict_validation": True,
            "loaded_rows": 3,
            "snapshot_load_mode": "full_strict",
            "parse_rows": 3,
            "overlap_rows": 0,
            "legacy_generation_migration": False,
            "full_dict_copy_count": 0,
            "logical_row_objects_reused": 3,
            "first_changed_ordinal": None,
        },
    }

    stub = "EURUSD_KL_TYPE_K_1M"
    local_symbol_dir = tmp_path / "local" / stub
    mt5_dir = tmp_path / "mt5"
    for suffix in ["L0", "L1", "L2", "combined", "L0_full", "L1_full", "L2_full", "combined_full"]:
        assert (local_symbol_dir / f"{stub}_{suffix}.json").exists()
        assert (mt5_dir / f"{stub}_{suffix}.json").exists()
    assert (local_symbol_dir / f"{stub}_L0_movements.json").exists()
    assert not (mt5_dir / f"{stub}_L0_movements.json").exists()

    l0_payload = json.loads((mt5_dir / f"{stub}_L0.json").read_text(encoding="utf-8"))
    assert l0_payload["segment_count"] == 2
    assert l0_payload["segments"] == [
        {"name": "seg1", "t1": "2026.01.01 00:00:00", "p1": 1.0, "t2": "2026.01.01 00:01:00", "p2": 1.2, "color": "red", "is_sure": True},
        {"name": "seg2", "t1": "2026.01.01 00:01:00", "p1": 1.2, "t2": "2026.01.01 00:02:00", "p2": 1.1, "color": "red", "is_sure": True},
    ]
