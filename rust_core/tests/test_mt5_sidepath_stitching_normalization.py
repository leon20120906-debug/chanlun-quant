from __future__ import annotations

import json
from pathlib import Path

import mt5_sync_engine
from mt5_sync_support import job
from mt5_sync_support.stitching import (
    canonicalize_sidepath_root_l0_indices,
    normalize_sidepath_root_l0_segments,
)


def test_normalize_sidepath_root_l0_rebuilds_identity_without_changing_business_fields() -> None:
    mixed = [
        {
            "idx": 4893,
            "name": "legacy-name",
            "t1": "2026.08.05 15:00:00",
            "t2": "2026.08.05 15:05:00",
            "p1": 1.1,
            "p2": 1.2,
            "dir": "UP",
            "is_sure": False,
            "color": "red",
        },
        {
            "idx": 0,
            "name": "seg1",
            "t1": "2026-08-05 15:05:00",
            "t2": "2026-08-05 15:10:00",
            "p1": 1.2,
            "p2": 1.0,
            "direction": "down",
            "is_sure": True,
            "high": 1.2,
            "low": 1.0,
        },
    ]

    normalized = normalize_sidepath_root_l0_segments(mixed)

    assert [row["idx"] for row in normalized] == [1, 2]
    assert [row["name"] for row in normalized] == ["seg1", "seg2"]
    assert normalized[0]["t1"] == "2026-08-05 15:00:00"
    assert normalized[0]["t2"] == "2026-08-05 15:05:00"
    assert normalized[1]["t1"] == "2026-08-05 15:05:00"
    assert normalized[1]["t2"] == "2026-08-05 15:10:00"
    assert normalized[0]["p1"] == 1.1 and normalized[0]["p2"] == 1.2
    assert normalized[0]["dir"] == "UP" and normalized[0]["is_sure"] is False
    assert normalized[1]["direction"] == "down" and normalized[1]["is_sure"] is True
    assert normalized[0]["color"] == "red"


def test_canonicalize_root_indices_uses_combined_times_and_preserves_missing() -> None:
    segments = [
        {
            "t1": "2026-08-05 15:00:00",
            "t2": "2026-08-05 15:05:00",
            "begin_idx": 99,
            "end_idx": 100,
        },
        {
            "t1": "2026-08-05 15:05:00",
            "t2": "2026-08-05 15:10:00",
            "begin_idx": 101,
            "end_idx": 102,
        },
    ]
    klines = [
        {"time": "2026-08-05 15:00:00"},
        # Duplicate timestamps follow the production merge rule: the last
        # row wins its canonical bar index.
        {"time": "2026-08-05 15:00:00"},
        {"time": "2026-08-05 15:10:00"},
    ]

    canonical = canonicalize_sidepath_root_l0_indices(segments, klines)

    assert canonical[0]["begin_idx"] == 1
    assert canonical[0]["end_idx"] == 100  # missing 15:05 remains unchanged
    assert canonical[1]["begin_idx"] == 101  # missing 15:05 remains unchanged
    assert canonical[1]["end_idx"] == 2


def test_process_symbol_normalizes_stitched_root_before_sidepath(tmp_path: Path, monkeypatch) -> None:
    stub = "EURUSD_KL_TYPE_K_1M"
    symbol_dir = tmp_path / "output" / stub
    symbol_dir.mkdir(parents=True)
    previous_l0 = [
        {
            "name": "legacy-name",
            "t1": "2026.01.01 00:00:00",
            "t2": "2026.01.01 00:01:00",
            "p1": 1.0,
            "p2": 1.1,
            "dir": "UP",
            "is_sure": False,
        }
    ]
    previous_l2 = [
        {
            "name": f"seg{i}",
            "t1": f"2026.01.01 00:0{i}:00",
            "t2": f"2026.01.01 00:0{i + 1}:00",
            "p1": 1.0,
            "p2": 1.1,
            "is_sure": True,
        }
        for i in range(3)
    ]
    for level, segments in (("L0", previous_l0), ("L1", []), ("L2", previous_l2)):
        (symbol_dir / f"{stub}_{level}_full.json").write_text(
            json.dumps({"segments": segments}), encoding="utf-8"
        )
    (symbol_dir / f"{stub}_combined_klines.json").write_text(
        json.dumps({"rows": [{"time": "2026-01-01 00:00:00"}]}), encoding="utf-8"
    )
    (symbol_dir / f"{stub}_cache_summary.json").write_text(
        json.dumps({"total_rows": 1}), encoding="utf-8"
    )

    rows = [
        {"time": "2026-01-01 00:00:00", "open": 1.0, "high": 1.1, "low": 1.0, "close": 1.05, "volume": 1},
        {"time": "2026-01-01 00:02:00", "open": 1.05, "high": 1.2, "low": 1.05, "close": 1.15, "volume": 1},
    ]
    new_l0 = [
        {
            "idx": 0,
            "name": "seg1",
            "t1": "2026-01-01 00:01:00",
            "t2": "2026-01-01 00:02:00",
            "p1": 1.1,
            "p2": 1.15,
            "dir": "UP",
            "is_sure": True,
        }
    ]
    monkeypatch.setattr(job, "fetch_mt5_klines_chunked", lambda *args, **kwargs: rows)
    monkeypatch.setattr(job, "run_cache_filter", lambda *args, **kwargs: rows)
    monkeypatch.setattr(job, "run_rust_l0", lambda *args, **kwargs: {"segments": new_l0})
    captured: dict = {}

    def fake_sidepath(segments, **kwargs):
        captured["segments"] = list(segments)
        return {
            "status": "published",
            "counts": {"L0": len(segments), "L1": 0, "L2": 0, "L3": 0, "L4": 0},
            "manifest_path": str(tmp_path / "manifest.json"),
            "quality_gate": {},
            "published_paths": {},
            "signal_status": "ok",
            "signal_failures": {},
        }

    monkeypatch.setattr(mt5_sync_engine, "run_sidepath_high_level", fake_sidepath)
    result = mt5_sync_engine.process_symbol(
        {
            "symbol": "EURUSD",
            "base_level": "1M",
            "output_dir": str(tmp_path / "output"),
            "mt5_dir": str(tmp_path / "mt5"),
            "rust_bin": "unused.exe",
            "window_days": 40,
            "overlap_days": 5,
            "fetch_chunk_days": 14,
            "max_depth": 2,
            "start_date": "2026-01-01",
            "end_date": "2026-01-02",
            "rust_timeout_seconds": 30,
            "fetch_chunk_timeout_seconds": 1,
            "auxiliary_enabled": False,
            "mt5_display_enabled": False,
            "higher_level_engine": "sidepath",
        }
    )

    assert result["status"] == "ok"
    assert [row["idx"] for row in captured["segments"]] == [1, 2]
    assert [row["name"] for row in captured["segments"]] == ["seg1", "seg2"]
    assert captured["segments"][0]["t1"] == "2026-01-01 00:00:00"
    assert captured["segments"][1]["t1"] == "2026-01-01 00:01:00"
    assert captured["segments"][0]["begin_idx"] == 0
    assert captured["segments"][1]["end_idx"] == 1
