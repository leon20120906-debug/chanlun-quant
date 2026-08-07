from chan_recursive_engine.pipeline.refinement_core import _merge_short_three_segment_aba_groups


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


def test_short_three_segment_aba_merge_mutates_into_single_group():
    seg_by_idx = {
        1: _seg(1, 1.0, 2.0),
        2: _seg(2, 2.0, 3.0),
        3: _seg(3, 3.0, 5.0),
        4: _seg(4, 5.0, 4.0),
        5: _seg(5, 4.0, 3.0),
        6: _seg(6, 3.0, 2.0),
        7: _seg(7, 2.0, 6.0),
        8: _seg(8, 6.0, 8.0),
        9: _seg(9, 8.0, 10.0),
    }

    groups, events = _merge_short_three_segment_aba_groups(
        groups=[
            _group("G1", "up", 1, 3),
            _group("G2", "down", 4, 6),
            _group("G3", "up", 7, 9),
        ],
        seg_by_idx=seg_by_idx,
        min_segment_count=99,
        normalize_merged_direction_to_net_displacement=True,
    )

    assert [(item["start_seg_idx"], item["end_seg_idx"], item["direction"]) for item in groups] == [
        (1, 9, "up")
    ]
    merged = groups[0]
    assert merged["stage2_completion_reason"] == "post_merge_short_aba_three_segment_groups"
    assert merged["post_merge_short_aba_three_segment_groups"] is True
    assert merged["merged_short_aba_group_count"] == 3
    assert merged["merged_short_aba_group_labels"] == ["G1", "G2", "G3"]
    assert len(events) == 1
    assert events[0]["merged_group_labels"] == ["G1", "G2", "G3"]
    assert events[0]["rule"] == "short_3_3_3_aba_directional_extreme_without_complex_center"
