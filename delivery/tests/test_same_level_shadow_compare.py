from __future__ import annotations

from chan_recursive_engine.pipeline.same_level_shadow_compare import compare_level_segments


def test_shadow_compare_reports_exact_and_turning_endpoint_matches() -> None:
    rows = [
        {"t1": "a", "t2": "b", "p1": 1.0, "p2": 2.0, "direction": "up"},
        {"t1": "b", "t2": "c", "p1": 2.0, "p2": 1.5, "direction": "down"},
    ]
    report = compare_level_segments(rows, rows, level="L1")
    assert report["exact_segment_match_count"] == 2
    assert report["sidepath_exact_match_ratio"] == 1.0
    assert report["matched_turning_endpoint_count"] == 2
    assert report["sidepath_same_direction_adjacent_count"] == 0
