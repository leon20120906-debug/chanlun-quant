from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
VER5_SRC = ROOT.parents[1] / "delivery" / "src"
for path in (SRC, VER5_SRC):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import mt5_sync_engine
from mt5_sync_support import job


def _seg(idx: int, p1: float, p2: float) -> dict:
    return {
        "idx": idx,
        "name": f"seg{idx}",
        "t1": f"2026-01-01 00:0{idx - 1}:00",
        "p1": p1,
        "t2": f"2026-01-01 00:0{idx}:00",
        "p2": p2,
        "high": max(p1, p2),
        "low": min(p1, p2),
        "dir": "UP" if p2 > p1 else "DOWN",
        "is_sure": True,
    }


def _args(tmp_path: Path, mode: str) -> dict:
    return {
        "symbol": "EURUSD", "base_level": "1M",
        "output_dir": str(tmp_path / "local"), "mt5_dir": str(tmp_path / "mt5"),
        "rust_bin": "unused.exe", "window_days": 40, "overlap_days": 5,
        "fetch_chunk_days": 14, "max_depth": 2,
        "start_date": "2026-01-01", "end_date": "2026-01-02",
        "rust_timeout_seconds": 30, "fetch_chunk_timeout_seconds": 1,
        "auxiliary_enabled": False, "higher_level_engine": mode,
    }


def _patch_l0_pipeline(monkeypatch, l0_segments: list[dict]) -> None:
    rows = [
        {"time": "2026-01-01 00:00:00", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 1},
        {"time": "2026-01-01 00:01:00", "open": 2, "high": 2, "low": 1, "close": 1, "volume": 1},
    ]
    monkeypatch.setattr(job, "fetch_mt5_klines_chunked", lambda *a, **k: rows)
    monkeypatch.setattr(job, "run_cache_filter", lambda *a, **k: rows)
    monkeypatch.setattr(job, "run_rust_l0", lambda *a, **k: {"segments": l0_segments})


def test_authoritative_sidepath_skips_legacy_l1_l2_and_returns_l0_to_l4_counts(tmp_path, monkeypatch) -> None:
    l0 = [_seg(1, 1, 2), _seg(2, 2, 1), _seg(3, 1, 3)]
    _patch_l0_pipeline(monkeypatch, l0)
    monkeypatch.setattr(job, "run_python_l1l2", lambda *a, **k: (_ for _ in ()).throw(AssertionError("legacy must not run")))
    captured = {}

    def fake_sidepath(segments, **kwargs):
        captured["segments"] = list(segments)
        captured.update(kwargs)
        return {
            "status": "published", "counts": {"L0": 3, "L1": 1, "L2": 0, "L3": 0, "L4": 0},
            "manifest_path": str(tmp_path / "manifest.json"),
            "quality_gate": {"sidepath_core_stable": True},
                "published_paths": {
                    "local:L1": str(tmp_path / "L1.json"),
                    "local:bsp_events": str(tmp_path / "bsp_events.json"),
            },
            "signal_status": "ok",
            "signal_failures": {},
        }

    monkeypatch.setattr(mt5_sync_engine, "run_sidepath_high_level", fake_sidepath)
    result = mt5_sync_engine.process_symbol(_args(tmp_path, "sidepath"))

    assert result["status"] == "ok"
    assert result["ok"] is True
    assert [result[f"L{i}"] for i in range(5)] == [3, 1, 0, 0, 0]
    assert result["authoritative_higher_level_engine"] == "sidepath_same_level"
    assert result["auxiliary_status"] == "ok"
    assert captured["mode"] == "sidepath"
    assert "bsp_live_enabled" not in captured
    assert "ea_signal_enabled" not in captured
    # The final fetched row has no strictly later-row closure proof and is
    # excluded from both MACD/BSP and the online decision clock.
    assert len(captured["klines"]) == 1
    assert len(captured["segments"]) == 3
    assert result["manifest"]["actual_range"]["end"] == "2026-01-01 00:00:00"
    assert result["manifest"]["files"]["local_bsp_events_json"].endswith("bsp_events.json")
    assert {
        "kline_snapshot_load",
        "overlay_merge",
        "closed_view_build",
        "analysis_slice",
        "cache_generation_commit",
    } <= set(result["stage_timing"])
    assert result["contract_validation_calls"] == 0


def test_shadow_keeps_legacy_official_and_runs_sidepath_only_for_audit(tmp_path, monkeypatch) -> None:
    l0 = [_seg(1, 1, 2), _seg(2, 2, 1), _seg(3, 1, 3)]
    _patch_l0_pipeline(monkeypatch, l0)
    legacy_called = {"value": False}

    def fake_legacy(*args, **kwargs):
        legacy_called["value"] = True
        return {
            "l1_projection": {"final_l1_segments": [l0[0]]},
            "l2_projection": {"final_l2_segments": []},
            "segment_provenance": {},
        }

    monkeypatch.setattr(job, "run_python_l1l2", fake_legacy)
    monkeypatch.setattr(
        mt5_sync_engine,
        "run_sidepath_high_level",
        lambda *a, **k: {
            "status": "complete", "counts": {"L0": 3, "L1": 1, "L2": 0, "L3": 0, "L4": 0},
            "manifest_path": str(tmp_path / "shadow.json"), "quality_gate": {}, "published_paths": {},
        },
    )
    result = mt5_sync_engine.process_symbol(_args(tmp_path, "shadow"))
    assert result["status"] == "ok"
    assert legacy_called["value"] is True
    assert result["authoritative_higher_level_engine"] == "legacy"
    assert result["high_level_engine_status"] == "complete"
