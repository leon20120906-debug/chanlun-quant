from __future__ import annotations

import json
from datetime import datetime

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
VER5_SRC = ROOT.parents[1] / "delivery" / "src"
if str(VER5_SRC) not in sys.path:
    sys.path.append(str(VER5_SRC))

import pytest

from mt5_sync_support import job


def test_transition_cache_fallback_copies_old_raw_stub_files(tmp_path):
    symbol_dir = tmp_path / "EURUSD_KL_TYPE_K_1M"
    old_symbol_dir = tmp_path / "EURUSD_1M"
    symbol_dir.mkdir()
    old_symbol_dir.mkdir()
    (old_symbol_dir / "EURUSD_1M_combined_klines.json").write_text("{\"rows\": []}", encoding="utf-8")
    (old_symbol_dir / "EURUSD_1M_L2.json").write_text("{\"segments\": []}", encoding="utf-8")

    job._copy_transition_cache_if_needed(
        symbol="EURUSD",
        symbol_dir=symbol_dir,
        old_symbol_dir=old_symbol_dir,
        legacy_stub="EURUSD_KL_TYPE_K_1M",
        raw_stub="EURUSD_1M",
    )

    assert (symbol_dir / "EURUSD_KL_TYPE_K_1M_combined_klines.json").exists()
    assert (symbol_dir / "EURUSD_KL_TYPE_K_1M_L2_full.json").exists()


def test_resolve_symbol_fetch_plan_adds_cached_prefix_rows_for_incremental(tmp_path, monkeypatch):
    symbol_dir = tmp_path
    combined = symbol_dir / "EURUSD_KL_TYPE_K_1M_combined_klines.json"
    combined.write_text("{}", encoding="utf-8")
    (symbol_dir / "EURUSD_KL_TYPE_K_1M_cache_summary.json").write_text(
        json.dumps({"total_rows": 3}), encoding="utf-8"
    )

    def fake_run_cache_filter(*args, **kwargs):
        assert kwargs.get("before_dt") == datetime(2026, 1, 1)
        return [{"time": "2026-01-01 00:00:00"}]

    monkeypatch.setattr(job, "run_cache_filter", fake_run_cache_filter)

    plan = job._resolve_symbol_fetch_plan(
        args={},
        symbol_dir=symbol_dir,
        legacy_stub="EURUSD_KL_TYPE_K_1M",
        combined_klines_path=combined,
        previous_l2_segments=[
            {"t1": "2026-01-05 00:00:00"},
            {"t1": "2026-01-10 00:00:00"},
            {"t1": "2026-01-15 00:00:00"},
        ],
        start_dt=datetime(2026, 1, 1),
        end_dt_exclusive=datetime(2026, 2, 1),
        rust_bin="unused",
    )

    assert plan["mode"] == "incremental"
    assert plan["requested_replace_start_dt"] == datetime(2026, 1, 5)
    assert plan["cached_prefix_rows"] == [{"time": "2026-01-01 00:00:00"}]


def test_legacy_v1_generation_migrates_once_to_strict_v2_baseline(tmp_path):
    symbol_dir = tmp_path
    stub = "EURUSD_KL_TYPE_K_1M"
    combined = symbol_dir / f"{stub}_combined_klines.json"
    legacy_rows = [
        {"time": "2025-12-31 23:57:00", "open": 1, "high": 1, "low": 1, "close": 1},
        {"time": "2025-12-31 23:58:00", "open": 2, "high": 2, "low": 2, "close": 2},
        {"time": "2025-12-31 23:59:00", "open": 3, "high": 3, "low": 3, "close": 3},
    ]
    combined.write_text(
        json.dumps({"symbol": "EURUSD", "base_level": "1M", "rows": legacy_rows}),
        encoding="utf-8",
    )
    (symbol_dir / f"{stub}_generation.json").write_text(
        json.dumps(
            {
                "schema_version": "mt5_kline_cache_store_v1",
                "stub": stub,
                "generation": 1,
                "deltas": [],
                "base_file": combined.name,
                "row_count": len(legacy_rows),
            }
        ),
        encoding="utf-8",
    )
    (symbol_dir / f"{stub}_cache_summary.json").write_text(
        json.dumps({"symbol": "EURUSD", "base_level": "1M", "total_rows": len(legacy_rows)}),
        encoding="utf-8",
    )

    plan = job._resolve_symbol_fetch_plan(
        symbol="EURUSD",
        base_level="1M",
        args={},
        symbol_dir=symbol_dir,
        legacy_stub=stub,
        combined_klines_path=combined,
        previous_l2_segments=[
            {"t1": "2026-01-01 00:00:00"},
            {"t1": "2026-01-01 00:01:00"},
            {"t1": "2026-01-01 00:02:00"},
        ],
        start_dt=datetime(2026, 1, 1),
        end_dt_exclusive=datetime(2026, 1, 2),
        rust_bin="unused",
    )
    assert plan["mode"] == "incremental"
    assert plan["_legacy_generation_migration"] is True
    assert [row["time"] for row in plan["_raw_cached_prefix_rows"]] == [
        row["time"] for row in legacy_rows
    ]

    job._write_kline_cache_and_filter_analysis_rows(
        symbol="EURUSD",
        base_level="1M",
        legacy_stub=stub,
        symbol_dir=symbol_dir,
        combined_klines_path=combined,
        rust_bin="unused",
        incremental_plan=plan,
        all_chunk_rows=[
            [
                {"time": "2026-01-01 00:00:00", "open": 4, "high": 4, "low": 4, "close": 4},
                {"time": "2026-01-01 00:01:00", "open": 5, "high": 5, "low": 5, "close": 5},
                {"time": "2026-01-01 00:02:00", "open": 6, "high": 6, "low": 6, "close": 6},
            ]
        ],
    )
    generation = job.load_generation(symbol_dir, stub)
    assert generation is not None
    assert generation["schema_version"] == "mt5_kline_cache_store_v2"
    assert generation["row_count"] == 6
    assert plan["_logical_snapshot"].metrics["snapshot_load_mode"] == "full_strict_migration"


