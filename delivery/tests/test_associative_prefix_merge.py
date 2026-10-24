from __future__ import annotations

from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _merge_complex_split_head_with_previous,
)


def _seg(idx: int, p1: float, p2: float) -> dict:
    return {
        "idx": idx,
        "p1": p1,
        "p2": p2,
        "high": max(p1, p2),
        "low": min(p1, p2),
        "dir": "down" if p2 < p1 else "up",
    }


def _unit(*, label: str, start: int, end: int, direction: str, split_head: bool = False, layer: str = "stage1_original") -> dict:
    indices = list(range(start, end + 1))
    return {
        "final_unit_id": 0,
        "label": label,
        "source_layer": layer,
        "source_stage1_trend_ids": [0],
        "frozen": False,
        "unit_type": "walk",
        "start_seg_idx": start,
        "end_seg_idx": end,
        "segment_indices": indices,
        "segment_count": len(indices),
        "direction": direction,
        "is_complex_split_head": split_head,
    }


def test_merges_split_head_when_combined_keeps_down_extrema() -> None:
    segments = {
        1: _seg(1, 10.0, 8.0),
        2: _seg(2, 8.0, 9.0),
        3: _seg(3, 9.0, 7.0),
        4: _seg(4, 7.0, 6.0),
        5: _seg(5, 6.0, 6.5),
        6: _seg(6, 6.5, 3.0),
    }
    prev = _unit(label="P0", start=1, end=3, direction="down")
    head = _unit(label="C1.0", start=4, end=6, direction="down", split_head=True)
    units, repairs = _merge_complex_split_head_with_previous([prev, head], segments)

    assert len(units) == 1
    assert units[0]["start_seg_idx"] == 1
    assert units[0]["end_seg_idx"] == 6
    assert units[0]["direction"] == "down"
    assert units[0]["source_layer"] == "associative_prefix_merge"
    assert units[0]["unit_type"] == "walk"
    assert repairs and repairs[0]["repair_type"] == "associative_prefix_merge"


def test_snaps_previous_tail_into_split_head_when_swing_extrema_sit_on_the_join() -> None:
    segments = {
        1: _seg(1, 12.0, 10.0),
        2: _seg(2, 10.0, 7.0),
        3: _seg(3, 7.0, 8.0),
        4: _seg(4, 8.0, 7.5),
        5: _seg(5, 7.5, 9.0),
        6: _seg(6, 9.0, 8.5),
        7: _seg(7, 8.5, 11.0),
        8: _seg(8, 11.0, 13.0),
    }
    prev = _unit(label="P0", start=1, end=4, direction="down")
    head = _unit(label="C1.0", start=5, end=8, direction="up", split_head=True)
    units, repairs = _merge_complex_split_head_with_previous([prev, head], segments)

    assert [(u["start_seg_idx"], u["end_seg_idx"], u["direction"]) for u in units] == [
        (1, 2, "down"),
        (3, 8, "up"),
    ]
    assert units[1]["source_layer"] == "associative_prefix_merge"
    assert repairs and repairs[0]["repair_type"] == "associative_prefix_merge"


def test_does_not_merge_when_first_block_is_not_the_swing_end() -> None:
    segments = {
        1: _seg(1, 10.0, 8.0),
        2: _seg(2, 8.0, 9.0),
        3: _seg(3, 9.0, 6.0),
        4: _seg(4, 6.0, 7.0),
        5: _seg(5, 7.0, 6.5),
        6: _seg(6, 6.5, 6.8),
    }
    prev = _unit(label="P0", start=1, end=3, direction="down")
    head = _unit(label="C1.0", start=4, end=6, direction="up", split_head=True)
    units, repairs = _merge_complex_split_head_with_previous([prev, head], segments)

    assert [(u["start_seg_idx"], u["end_seg_idx"]) for u in units] == [(1, 3), (4, 6)]
    assert repairs == []
