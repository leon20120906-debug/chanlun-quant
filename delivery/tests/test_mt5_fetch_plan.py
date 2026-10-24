from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from chan_recursive_engine.mt5_sync.fetch_plan import build_date_windows, resolve_incremental_fetch_plan


def _parse(value):
    return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")


def test_build_date_windows_with_overlap():
    windows = build_date_windows(
        datetime(2026, 1, 1),
        datetime(2026, 1, 10),
        window_days=4,
        overlap_days=1,
    )
    assert windows == [
        (datetime(2026, 1, 1), datetime(2026, 1, 5)),
        (datetime(2026, 1, 4), datetime(2026, 1, 8)),
        (datetime(2026, 1, 7), datetime(2026, 1, 10)),
    ]


def test_build_date_windows_rejects_invalid_range():
    with pytest.raises(RuntimeError):
        build_date_windows(datetime(2026, 1, 2), datetime(2026, 1, 1), window_days=1, overlap_days=0)


def test_resolve_incremental_fetch_plan_falls_back_without_cache(tmp_path: Path):
    plan = resolve_incremental_fetch_plan(
        combined_klines_path=tmp_path / "missing.json",
        previous_l2_full_path=tmp_path / "missing_l2.json",
        requested_start_dt=datetime(2026, 1, 1),
        requested_end_dt_exclusive=datetime(2026, 2, 1),
        tail_l2_segment_count=3,
        warmup_days=15,
        load_json_if_exists=lambda path: None,
        load_payload_segments=lambda path: [],
        parse_segment_time_text=_parse,
    )
    assert plan["mode"] == "full"
    assert plan["reason"] == "missing_cache_or_not_enough_l2_segments"


def test_resolve_incremental_fetch_plan_uses_tail_l2_and_cached_prefix(tmp_path: Path):
    combined = {
        "rows": [
            {"time": "2026-01-01 00:00:00"},
            {"time": "2026-01-10 00:00:00"},
            {"time": "2026-01-20 00:00:00"},
        ]
    }
    l2 = [
        {"t1": "2026-01-05 00:00:00"},
        {"t1": "2026-01-15 00:00:00"},
        {"t1": "2026-01-25 00:00:00"},
    ]
    plan = resolve_incremental_fetch_plan(
        combined_klines_path=tmp_path / "combined.json",
        previous_l2_full_path=tmp_path / "l2.json",
        requested_start_dt=datetime(2026, 1, 1),
        requested_end_dt_exclusive=datetime(2026, 2, 1),
        tail_l2_segment_count=2,
        warmup_days=3,
        load_json_if_exists=lambda path: combined,
        load_payload_segments=lambda path: l2,
        parse_segment_time_text=_parse,
    )
    assert plan["mode"] == "incremental"
    assert plan["requested_replace_start_dt"] == datetime(2026, 1, 15)
    assert plan["fetch_start_dt"] == datetime(2026, 1, 12)
    assert [row["time"] for row in plan["cached_prefix_rows"]] == ["2026-01-01 00:00:00", "2026-01-10 00:00:00"]
