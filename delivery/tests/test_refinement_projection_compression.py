from chan_recursive_engine.pipeline.refinement_core import _compress_same_direction_projection_groups_fixpoint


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


def _group(label: str, direction: str, start: int, end: int) -> dict:
    return {
        "label": label,
        "direction": direction,
        "start_seg_idx": int(start),
        "end_seg_idx": int(end),
        "segment_count": int(end - start + 1),
        "segment_indices": list(range(int(start), int(end) + 1)),
        "source_labels": [label],
    }


def test_compress_same_direction_projection_groups_fixpoint_merges_adjacent_run():
    seg_by_idx = {
        1: _seg(1, 1.0, 2.0),
        2: _seg(2, 2.0, 3.0),
        3: _seg(3, 3.0, 4.0),
        4: _seg(4, 4.0, 5.0),
        5: _seg(5, 5.0, 6.0),
        6: _seg(6, 6.0, 7.0),
    }

    groups, events = _compress_same_direction_projection_groups_fixpoint(
        groups=[
            _group("G1", "up", 1, 3),
            _group("G2", "up", 4, 6),
        ],
        seg_by_idx=seg_by_idx,
        min_segment_count=99,
    )

    assert [(item["start_seg_idx"], item["end_seg_idx"], item["direction"]) for item in groups] == [
        (1, 6, "up")
    ]
    merged = groups[0]
    assert merged["stage2_completion_reason"] == "resolved_same_direction_chain"
    assert merged["resolved_same_direction_chain"] is True
    assert merged["resolved_same_direction_chain_group_count"] == 2
    assert merged["resolved_same_direction_chain_labels"] == ["G1", "G2"]
    assert merged["source_labels"] == ["G1", "G2"]
    assert len(events) == 1
    assert events[0]["pass_index"] == 1
    assert events[0]["merged_group_count"] == 2
    assert events[0]["merged_labels"] == ["G1", "G2"]
