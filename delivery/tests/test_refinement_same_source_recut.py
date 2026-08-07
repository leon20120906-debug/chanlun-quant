from chan_recursive_engine.pipeline.refinement_core import _recut_same_source_same_direction_projection_runs


def _seg(idx: int, p1: float, p2: float) -> dict:
    return {
        "idx": idx,
        "name": f"S{idx}",
        "direction": "up" if p2 >= p1 else "down",
        "p1": float(p1),
        "p2": float(p2),
        "low": float(min(p1, p2)),
        "high": float(max(p1, p2)),
    }


def _group(label: str, direction: str, start: int, end: int, source_labels: list[str]) -> dict:
    return {
        "label": label,
        "direction": direction,
        "start_seg_idx": int(start),
        "end_seg_idx": int(end),
        "segment_count": int(end - start + 1),
        "segment_indices": list(range(int(start), int(end) + 1)),
        "source_labels": list(source_labels),
    }


def test_same_source_same_direction_recut_splits_run_into_alternating_blocks():
    seg_by_idx = {
        1: _seg(1, 1.0, 2.0),
        2: _seg(2, 2.0, 3.0),
        3: _seg(3, 3.0, 4.0),
        4: _seg(4, 4.0, 3.0),
        5: _seg(5, 3.0, 2.0),
        6: _seg(6, 2.0, 1.0),
        7: _seg(7, 1.0, 5.0),
        8: _seg(8, 5.0, 7.0),
        9: _seg(9, 7.0, 9.0),
    }

    groups, events = _recut_same_source_same_direction_projection_runs(
        groups=[
            _group("G1", "up", 1, 5, ["SRC", "G1"]),
            _group("G2", "up", 6, 9, ["SRC", "G2"]),
        ],
        seg_by_idx=seg_by_idx,
        min_segment_count=99,
    )

    assert [(item["start_seg_idx"], item["end_seg_idx"], item["direction"]) for item in groups] == [
        (1, 3, "up"),
        (4, 6, "down"),
        (7, 9, "up"),
    ]
    assert [item["stage2_completion_reason"] for item in groups] == [
        "same_source_same_direction_recut",
        "same_source_same_direction_recut",
        "same_source_same_direction_recut",
    ]
    assert len(events) == 1
    assert events[0]["rule"] == "same_source_same_direction_recut"
    assert events[0]["source_labels"] == ["SRC"]
    assert events[0]["partition_block_count"] == 3
    assert events[0]["new_ranges"] == [[1, 3], [4, 6], [7, 9]]
    assert events[0]["new_directions"] == ["up", "down", "up"]
