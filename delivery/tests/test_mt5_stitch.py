from __future__ import annotations

from datetime import datetime

from chan_recursive_engine.mt5_sync.stitch import (
    build_continuity_report_by_layer,
    find_display_segment_continuity_gaps,
    new_continuity_issue_layers,
    stitch_display_segments,
)


def _parse(value):
    return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")


def _seg(t1, p1, t2, p2):
    return {"t1": t1, "p1": p1, "t2": t2, "p2": p2, "is_sure": True}


def test_find_display_segment_continuity_gaps_detects_time_or_price_break():
    segments = [
        _seg("2026-01-01 00:00:00", 1, "2026-01-01 00:01:00", 2),
        _seg("2026-01-01 00:02:00", 2, "2026-01-01 00:03:00", 3),
    ]
    gaps = find_display_segment_continuity_gaps(segments)
    assert len(gaps) == 1
    assert gaps[0]["current_t2"] == "2026-01-01 00:01:00"


def test_build_continuity_report_and_new_issue_layers():
    current = build_continuity_report_by_layer({"L0": [_seg("2026-01-01 00:00:00", 1, "2026-01-01 00:01:00", 2), _seg("2026-01-01 00:02:00", 2, "2026-01-01 00:03:00", 3)]})
    previous = build_continuity_report_by_layer({"L0": [_seg("2026-01-01 00:00:00", 1, "2026-01-01 00:01:00", 2), _seg("2026-01-01 00:01:00", 2, "2026-01-01 00:02:00", 3)]})
    assert current["L0"]["passed"] is False
    assert new_continuity_issue_layers(current, previous) == ["L0"]


def test_stitch_display_segments_replaces_tail_from_requested_window():
    previous = [
        _seg("2026-01-01 00:00:00", 1, "2026-01-01 00:01:00", 2),
        _seg("2026-01-01 00:01:00", 2, "2026-01-01 00:02:00", 3),
        _seg("2026-01-01 00:02:00", 3, "2026-01-01 00:03:00", 4),
    ]
    recomputed = [
        _seg("2026-01-01 00:01:00", 2, "2026-01-01 00:02:00", 30),
        _seg("2026-01-01 00:02:00", 30, "2026-01-01 00:03:00", 40),
    ]
    stitched, actual = stitch_display_segments(
        previous,
        recomputed,
        requested_replace_start=datetime(2026, 1, 1, 0, 2),
        parse_segment_time_text=_parse,
    )
    assert actual == datetime(2026, 1, 1, 0, 1)
    assert stitched[-1]["p2"] == 40
