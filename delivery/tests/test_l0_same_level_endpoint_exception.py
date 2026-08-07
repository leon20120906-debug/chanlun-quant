from __future__ import annotations

from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _forward_recompose_endpoint_exception_units,
)


def _seg(idx: int, p1: float, p2: float) -> dict:
    return {
        "idx": idx,
        "begin_idx": idx,
        "end_idx": idx + 1,
        "t1": f"2026-01-01 00:{idx:02d}:00",
        "t2": f"2026-01-01 00:{idx + 1:02d}:00",
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "dir": "UP" if p2 >= p1 else "DOWN",
        "is_sure": True,
    }


def _unit(unit_id: int, start: int, end: int, direction: str, strict_score: int) -> dict:
    return {
        "final_unit_id": unit_id,
        "label": f"U{unit_id}",
        "source_layer": "one_seg_residual_backward_rebalance" if unit_id == 0 else "ggdd_frozen_split",
        "source_stage1_trend_ids": [unit_id],
        "frozen": unit_id == 1,
        "unit_type": "walk",
        "start_seg_idx": start,
        "end_seg_idx": end,
        "segment_indices": list(range(start, end + 1)),
        "segment_count": end - start + 1,
        "direction": direction,
        "strict_endpoint_extreme_score": strict_score,
        "strict_endpoint_extreme_level": "none_strict" if strict_score == 0 else "both_strict",
    }


def test_forward_exception_recomposition_accepts_first_segment_full_range_terminal_exception() -> None:
    # The old down(5) starts/ends away from its true extremes.  Recombining it
    # with the following up(3) yields down(3) + up(5).  The up(5)'s first
    # segment contains both the block low and high, so only its final endpoint
    # is allowed to be non-extreme under the narrow exception rule.
    rows = [
        _seg(0, 1.16124, 1.15908),
        _seg(1, 1.15908, 1.16028),
        _seg(2, 1.16028, 1.15874),
        _seg(3, 1.15874, 1.16191),
        _seg(4, 1.16191, 1.16052),
        _seg(5, 1.16052, 1.16161),
        _seg(6, 1.16161, 1.16096),
        _seg(7, 1.16096, 1.16145),
    ]
    repaired, repairs = _forward_recompose_endpoint_exception_units(
        [_unit(0, 0, 4, "down", 0), _unit(1, 5, 7, "up", 1)],
        segment_by_idx={row["idx"]: row for row in rows},
    )

    assert len(repairs) == 1
    assert [(row["start_seg_idx"], row["end_seg_idx"], row["segment_count"]) for row in repaired] == [
        (0, 2, 3),
        (3, 7, 5),
    ]
    assert repaired[0]["direction"] == "down"
    assert repaired[1]["direction"] == "up"
    assert repaired[1]["forward_endpoint_exception_accepted"] is True
    assert repaired[1]["forward_endpoint_exception_status"] == "first_segment_spans_full_range_terminal_exception"
    assert all(row["segment_count"] >= 3 and row["segment_count"] % 2 == 1 for row in repaired)
