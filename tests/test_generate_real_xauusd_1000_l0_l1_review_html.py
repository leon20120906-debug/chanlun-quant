from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[1] / "scripts" / "generate_real_xauusd_1000_l0_l1_review_html.py"
SPEC = importlib.util.spec_from_file_location("generate_real_xauusd_1000_l0_l1_review_html", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _raw_segment(name: str, index: int, *, up: bool = True) -> dict:
    p1, p2 = (100.0 + index, 101.0 + index) if up else (101.0 + index, 100.0 + index)
    return {
        "name": name,
        "t1": f"2026-01-01 00:{index:02d}:00",
        "p1": p1,
        "t2": f"2026-01-01 00:{index + 1:02d}:00",
        "p2": p2,
        "color": "green" if up else "red",
        "is_sure": True,
    }


def _audit_payload(*, direction: str = "up", pending: bool = False) -> dict:
    segments = []
    for idx in range(1, 4):
        # The endpoints are upward; the walk direction can intentionally be
        # reversed to exercise the audit's fail-closed mismatch accounting.
        segments.append(
            {
                "idx": idx,
                "p1": 100.0 + idx - 1,
                "p2": 101.0 + idx - 1,
                "high": 101.0 + idx - 1,
                "low": 100.0 + idx - 1,
                "t1": f"t{idx}",
                "t2": f"t{idx + 1}",
                "direction": "up",
            }
        )
    unit = {
        "final_unit_id": 0,
        "label": "U0",
        "unit_type": "boundary_pending" if pending else "walk",
        "start_seg_idx": 1,
        "end_seg_idx": 3,
        "segment_indices": [1, 2, 3],
        "segment_count": 3,
        "direction": direction,
    }
    return {
        "base_level": "L0",
        "segments": segments,
        "final_units": [unit],
    }


def test_missing_idx_normalization_is_source_order_zero_based() -> None:
    rows = MODULE._normalize_raw_l0(
        {"segments": [{"name": "a", "idx": 99}, {"name": "b"}]}
    )
    assert [row["idx"] for row in rows] == [0, 1]
    assert [row["source_original_idx"] for row in rows] == [0, 1]
    assert [row["source_original_name"] for row in rows] == ["a", "b"]


def test_less_than_requested_1000_fails_closed(tmp_path: Path) -> None:
    raw = tmp_path / "raw.json"
    klines = tmp_path / "klines.json"
    raw.write_text(json.dumps({"segments": [_raw_segment("a", 0)]}), encoding="utf-8")
    klines.write_text(json.dumps({"rows": [{"time": "t", "close": 1}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="only 1 segments"):
        MODULE.analyze(raw, klines, limit=1000)


def test_audit_counts_pending_direction_and_non_extreme_start() -> None:
    reversed_walk = MODULE.summarize_level_audit(
        "L1", _audit_payload(direction="down"), input_count=3
    )
    assert reversed_walk["direction_mismatch_count"] == 1
    # A three-segment walk starts away from the directional extreme in this
    # intentionally minimal fixture.
    assert reversed_walk["start_non_direction_extreme_3_count"] == 1

    pending = MODULE.summarize_level_audit(
        "L0", _audit_payload(direction="down", pending=True), input_count=3
    )
    assert pending["pending_count"] == 1
    assert pending["pending_direction_anomaly_count"] == 1


def test_html_has_dynamic_count_fonts_source_fields_and_controls() -> None:
    payload = {
        "input_l0_count": 1000,
        "source_global_root_range": [10, 1009],
        "selected_time_range": ["t0", "t1"],
        "continuity_gap_count": 0,
        "latest_kline_time": "t1",
        "source": {
            "kind": "real_broker_mt5_feed",
            "broker_terminal": None,
            "account_server": None,
            "requested_cutoff_utc": "2026-08-04",
            "raw_l0_path": "raw.json",
            "raw_l0_sha256": "sha256:raw",
            "klines_path": "klines.json",
            "klines_sha256": "sha256:kline",
        },
        "contract_validation": {"passed": True},
        "level_counts": {"L0": 1000, "L1": 11},
        "pending": {"L0": [], "L1": []},
        "audits": {},
        "l1_contract": {"formal_source_roots_contiguous": True},
        "anomaly_stats": {
            "start_non_direction_extreme_3_count": 2,
            "start_non_direction_extreme_ge5_count": 3,
            "formal_l1_direction_mismatch_count": 0,
            "pending_direction_anomaly_count": 0,
            "middle_severe_anomaly_count": 0,
        },
        "levels": {"L0": [], "L1": []},
    }
    rendered = MODULE.build_review_html(payload)
    assert "最近 1000 条真实 L0" in rendered
    assert 'data-window="1000"' in rendered
    assert 'data-window="300"' in rendered
    assert 'data-window="100"' in rendered
    assert 'data-level="L0"' in rendered and 'data-level="L1"' in rendered
    assert "楷体" in rendered
    assert "Times New Roman" in rendered
    assert "real_broker_mt5_feed" in rendered
    assert "raw.json" in rendered and "sha256:raw" in rendered
    assert "FOREX.com" not in rendered and "+03" not in rendered


def test_contract_failure_refuses_publication(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    raw = tmp_path / "raw.json"
    klines = tmp_path / "klines.json"
    rows = [_raw_segment(f"s{i}", i, up=(i % 2 == 0)) for i in range(1000)]
    start = datetime(2026, 1, 1)
    for i, row in enumerate(rows):
        row["t1"] = (start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")
        row["t2"] = (start + timedelta(minutes=i + 1)).strftime("%Y-%m-%d %H:%M:%S")
    raw.write_text(json.dumps({"segments": rows}), encoding="utf-8")
    klines.write_text(json.dumps({"rows": [{"time": "t", "close": 1}]}), encoding="utf-8")
    monkeypatch.setattr(MODULE, "build_l0_to_l4_delivery", lambda *a, **k: {})
    monkeypatch.setattr(
        MODULE,
        "validate_l0_to_l4_sidepath_bundle",
        lambda bundle: {"passed": False, "errors": ["fixture contract failure"]},
    )
    with pytest.raises(RuntimeError, match="contract failed"):
        MODULE.analyze(raw, klines, limit=1000)
