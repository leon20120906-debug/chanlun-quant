from __future__ import annotations

from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_movements


def _seg(idx: int, low: float, high: float, direction: str | None = None) -> dict:
    direction = direction or ("UP" if idx % 2 == 0 else "DOWN")
    p1, p2 = (low, high) if direction == "UP" else (high, low)
    return {
        "idx": idx,
        "begin_idx": idx,
        "end_idx": idx + 1,
        "t1": f"2026-01-01 00:{idx:02d}:00",
        "t2": f"2026-01-01 00:{idx + 1:02d}:00",
        "p1": p1,
        "p2": p2,
        "low": low,
        "high": high,
        "dir": direction,
        "is_sure": True,
    }


def test_terminal_solution_cache_reuses_identical_domain_without_sharing_mutable_output(
    monkeypatch,
) -> None:
    from chan_recursive_engine.pipeline import l0_movement_classifier as classifier

    calls = 0

    def fake_solver(**_kwargs):
        nonlocal calls
        calls += 1
        return {"blocks": [{"start_seg_idx": 1, "end_seg_idx": 3}]}

    monkeypatch.setattr(
        classifier,
        "_terminal_extreme_solution_for_domain",
        fake_solver,
    )
    classifier._TERMINAL_SOLUTION_CROSS_PREFIX_CACHE.clear()
    cache = {}
    kwargs = {
        "domain_segment_indices": [1, 2, 3],
        "segment_by_idx": {1: {}, 2: {}, 3: {}},
        "allowed_block_lengths": (3, 5),
        "preferred_first_direction": "up",
        "require_strict_long_endpoints": True,
        "max_output_blocks": 3,
    }

    first = classifier._cached_terminal_extreme_solution(cache, **kwargs)
    second = classifier._cached_terminal_extreme_solution({}, **kwargs)

    assert first == second
    assert first is not second
    assert first["blocks"] is not second["blocks"]
    assert calls == 1

    changed = {
        **kwargs,
        "segment_by_idx": {1: {"p2": 1.0}, 2: {}, 3: {}},
    }
    classifier._cached_terminal_extreme_solution({}, **changed)
    assert calls == 2


def test_fixed_center_labels_center_expansion_and_connector_without_cutting() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # fixed center [9, 10]
        _seg(3, 9.2, 9.8, "DOWN"),  # inside center
        _seg(4, 8.5, 9.5, "UP"),  # overlaps but expands below
        _seg(5, 10.5, 12.0, "UP"),  # outside, no takeover yet
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert payload["centers"][0]["zd"] == 9
    assert payload["centers"][0]["zg"] == 10
    assert [row["structure_type"] for row in payload["segments"]] == [
        "center",
        "center",
        "center",
        "center",
        "expansion",
        "connector",
    ]
    assert len(payload["movements"]) == 1
    assert payload["movements"][0]["end_reason"] == "tail_open"


def test_same_direction_non_overlap_center_extends_current_movement() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # old center [9, 10]
        _seg(3, 10.5, 12, "UP"),  # connector, still previous movement
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),  # new center [13, 14], above old zg
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert [m["segment_indices"] for m in payload["movements"]] == [[0, 1, 2, 3, 4, 5, 6]]
    assert payload["movements"][0]["center_ids"] == [0, 1]
    assert payload["movements"][0]["end_reason"] == "tail_open"
    assert payload["movements"][0]["trend_type"] == "uptrend"
    assert payload["segments"][3]["structure_type"] == "connector"
    assert payload["segments"][4]["movement_id"] == 0
    assert payload["segments"][4]["structure_type"] == "center"


def test_overlapping_new_center_is_expansion_not_takeover() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # old center [9, 10]
        _seg(3, 9.5, 12, "UP"),
        _seg(4, 9.2, 11.5, "DOWN"),
        _seg(5, 8.8, 11.2, "UP"),  # overlapping center, not externally above/below
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert len(payload["movements"]) == 1
    assert {row["structure_type"] for row in payload["segments"][3:]} == {"expansion"}
    assert not [event for event in payload["events"] if event["event_type"] == "external_center_takeover"]


def test_ge9_upgrade_is_event_but_not_movement_close() -> None:
    segments = [_seg(i, 8.5, 10.5) for i in range(9)]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert len(payload["movements"]) == 1
    assert payload["movements"][0]["end_reason"] == "tail_open"
    assert payload["events"][-1]["event_type"] == "center_upgrade"
    assert payload["events"][-1]["trigger_seg_idx"] == 8


def test_third_buy_or_sell_marker_is_event_not_movement_close() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),
        {**_seg(3, 10.5, 12, "UP"), "bsp_type": "third_buy"},
    ]

    payload = classify_l0_movements(segments)

    assert len(payload["movements"]) == 1
    assert payload["movements"][0]["end_reason"] == "tail_open"
    assert payload["events"][-1]["event_type"] == "third_bsp"
    assert payload["events"][-1]["bsp_type"] == "third_buy"


def test_display_segment_contract_without_idx_high_low_is_supported() -> None:
    segments = [
        {"name": "seg1", "t1": "2026.01.01 00:00:00", "p1": 8, "t2": "2026.01.01 00:01:00", "p2": 11},
        {"name": "seg2", "t1": "2026.01.01 00:01:00", "p1": 12, "t2": "2026.01.01 00:02:00", "p2": 9},
        {"name": "seg3", "t1": "2026.01.01 00:02:00", "p1": 7, "t2": "2026.01.01 00:03:00", "p2": 10},
    ]

    payload = classify_l0_movements(segments)

    assert payload["center_count"] == 1
    assert payload["segments"][0]["idx"] == 1
    assert payload["centers"][0]["zd"] == 9
    assert payload["centers"][0]["zg"] == 10


def test_single_center_with_up_leave_is_sideways_walk_not_uptrend() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),
        _seg(3, 10.5, 12, "UP"),
    ]

    payload = classify_l0_movements(segments)

    assert payload["walks"][0]["trend_type"] == "sideways"
    assert payload["walks"][0]["leave_direction"] == "up"
    assert payload["movements"][0]["trend_type"] == "sideways"


def test_single_center_with_down_leave_is_sideways_walk_not_downtrend() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),
        _seg(3, 6, 8.5, "DOWN"),
    ]

    payload = classify_l0_movements(segments)

    assert payload["walks"][0]["trend_type"] == "sideways"
    assert payload["walks"][0]["leave_direction"] == "down"


def test_two_non_overlap_centers_moving_up_form_uptrend_walk() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert payload["walks"][0]["trend_type"] == "uptrend"
    assert payload["walks"][0]["movement_type"] == "trend"
    assert payload["walks"][0]["center_relation_summary"] == "same_direction_up_non_overlap"
    assert payload["walks"][0]["center_relations"][0]["relation"] == "up_non_overlap"


def test_strict_mode_requires_three_centers_for_trend_walk() -> None:
    two_center_segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),
    ]
    three_center_segments = [
        *two_center_segments,
        _seg(7, 14.5, 16, "UP"),
        _seg(8, 16, 19, "UP"),
        _seg(9, 17, 20, "DOWN"),
        _seg(10, 15, 18, "UP"),
    ]

    two_center_payload = classify_l0_movements(two_center_segments, trend_min_center_count=3)
    three_center_payload = classify_l0_movements(three_center_segments, trend_min_center_count=3)

    assert two_center_payload["walks"][0]["trend_type"] == "sideways"
    assert two_center_payload["walks"][0]["center_relation_summary"] == "same_direction_up_below_trend_threshold"
    assert three_center_payload["walks"][0]["trend_type"] == "uptrend"
    assert three_center_payload["walks"][0]["center_ids"] == [0, 1, 2]


def test_two_non_overlap_centers_moving_down_form_downtrend_walk() -> None:
    segments = [
        _seg(0, 9, 12, "UP"),
        _seg(1, 10, 13, "DOWN"),
        _seg(2, 8, 11, "UP"),
        _seg(3, 7, 8.5, "DOWN"),
        _seg(4, 4, 7, "DOWN"),
        _seg(5, 3, 6, "UP"),
        _seg(6, 2, 5, "DOWN"),
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert payload["walks"][0]["trend_type"] == "downtrend"
    assert payload["walks"][0]["movement_type"] == "trend"
    assert payload["walks"][0]["center_relation_summary"] == "same_direction_down_non_overlap"


def test_no_center_tail_is_incomplete_walk() -> None:
    segments = [
        _seg(0, 1, 2, "UP"),
        _seg(1, 3, 4, "UP"),
    ]

    payload = classify_l0_movements(segments)

    assert payload["walks"][0]["trend_type"] == "incomplete"
    assert payload["walks"][0]["movement_type"] == "transition"
    assert payload["movements"][0]["trend_type"] == "incomplete"


def test_direction_change_splits_walks_and_reuses_pivot_center() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # C0 [9, 10]
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),  # C1 [13, 14]
        _seg(7, 8, 12, "DOWN"),
        _seg(8, 7, 11, "UP"),
        _seg(9, 6, 10, "DOWN"),  # C2 [8, 10]
        _seg(10, 6, 7.8, "DOWN"),
        _seg(11, 5, 7, "UP"),
        _seg(12, 4, 6.5, "DOWN"),  # C3 [6, 6.5]
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert [walk["trend_type"] for walk in payload["walks"]] == ["uptrend", "downtrend"]
    assert [walk["center_ids"] for walk in payload["walks"]] == [[0, 1], [1, 2, 3]]
    assert payload["walks"][0]["center_relations"][0]["relation"] == "up_non_overlap"
    assert payload["walks"][1]["center_relations"][0]["relation"] == "down_non_overlap"
    assert [movement["center_ids"] for movement in payload["movements"]] == [[0, 1], [2, 3]]
    assert payload["movements"][0]["end_reason"] == "opposite_external_center_takeover_down"
    assert payload["movements"][0]["walk_ids"] == [0, 1]
    assert payload["movements"][0]["aggregate_trend_type"] == "uptrend"


def test_single_opposite_center_is_pending_not_confirmed_reversal() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # C0 [9, 10]
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),  # C1 [13, 14]
        _seg(7, 8, 12, "DOWN"),
        _seg(8, 7, 11, "UP"),
        _seg(9, 6, 10, "DOWN"),  # C2 [8, 10], opposite but unconfirmed
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert [movement["center_ids"] for movement in payload["movements"]] == [[0, 1, 2]]
    assert payload["movements"][0]["end_reason"] == "tail_open"
    assert payload["movements"][0]["trend_type"] == "sideways"
    assert payload["movements"][0]["center_relation_summary"] == "overlap_or_mixed_center_relations"


def test_opposite_pending_center_is_absorbed_when_original_direction_resumes() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # C0 [9, 10]
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),  # C1 [13, 14], uptrend confirmed
        _seg(7, 8, 12, "DOWN"),
        _seg(8, 7, 11, "UP"),
        _seg(9, 6, 10, "DOWN"),  # C2 [8, 10], opposite pending
        _seg(10, 14.5, 16, "UP"),
        _seg(11, 16, 19, "UP"),
        _seg(12, 17, 20, "DOWN"),
        _seg(13, 15, 18, "UP"),  # C3 [17, 18], original up resumes
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert [movement["center_ids"] for movement in payload["movements"]] == [[0, 1, 2, 3]]
    assert payload["movements"][0]["trend_type"] == "uptrend"
    assert payload["movements"][0]["center_relation_summary"] == "failed_opposite_reversal_absorbed_uptrend"
    assert payload["centers"][2]["reversal_status"] == "failed_pending_reversal"
    assert [event["event_type"] for event in payload["events"] if "reversal" in event["event_type"]] == [
        "failed_opposite_reversal_absorbed"
    ]


def test_three_same_direction_centers_stay_one_trend_walk() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # C0 [9, 10]
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),  # C1 [13, 14]
        _seg(7, 14.5, 16, "UP"),
        _seg(8, 16, 19, "UP"),
        _seg(9, 17, 20, "DOWN"),
        _seg(10, 15, 18, "UP"),  # C2 [17, 18]
    ]

    payload = classify_l0_movements(segments)

    assert payload["walk_count"] == 1
    assert payload["walks"][0]["trend_type"] == "uptrend"
    assert payload["walks"][0]["center_ids"] == [0, 1, 2]
    assert [relation["relation"] for relation in payload["walks"][0]["center_relations"]] == [
        "up_non_overlap",
        "up_non_overlap",
    ]


def test_trend_with_long_last_center_evolution_adds_sideways_tail_walk() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # C0 [9, 10]
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),  # C1 [13, 14]
        _seg(7, 12.5, 14.5, "DOWN"),
        _seg(8, 12.0, 15.0, "UP"),
        _seg(9, 12.8, 14.2, "DOWN"),
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert [walk["trend_type"] for walk in payload["walks"]] == ["uptrend", "sideways"]
    assert payload["walks"][0]["center_ids"] == [0, 1]
    assert payload["walks"][1]["center_ids"] == [1]
    assert payload["walks"][1]["role"] == "sideways_tail_after_trend"
    assert payload["walks"][1]["tail_start_seg_idx"] == 7
    trend_movement = next(movement for movement in payload["movements"] if movement["center_ids"] == [0, 1])
    assert trend_movement["walk_ids"] == [0, 1]
    assert trend_movement["aggregate_trend_type"] == "uptrend"


def test_long_first_center_evolution_before_non_overlap_centers_adds_sideways_head_walk() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # C0 [9, 10]
        _seg(3, 8.5, 10.5, "DOWN"),
        _seg(4, 8.8, 10.8, "UP"),
        _seg(5, 9.1, 10.4, "DOWN"),
        _seg(6, 10.5, 12, "UP"),
        _seg(7, 12, 15, "UP"),
        _seg(8, 13, 16, "DOWN"),
        _seg(9, 11, 14, "UP"),  # C1 [13, 14]
        _seg(10, 14.5, 16, "UP"),
        _seg(11, 16, 19, "UP"),
        _seg(12, 17, 20, "DOWN"),
        _seg(13, 15, 18, "UP"),  # C2 [17, 18]
    ]

    payload = classify_l0_movements(segments)

    assert [walk["trend_type"] for walk in payload["walks"]] == ["sideways", "uptrend"]
    assert payload["walks"][0]["center_ids"] == [0]
    assert payload["walks"][0]["role"] == "sideways_head_before_trend"
    assert payload["walks"][0]["head_end_seg_idx"] == 6
    assert payload["walks"][1]["center_ids"] == [0, 1, 2]
    trend_movement = next(movement for movement in payload["movements"] if movement["center_ids"] == [0, 1, 2])
    assert trend_movement["walk_ids"] == [0, 1]
    assert trend_movement["aggregate_trend_type"] == "uptrend"


def test_walks_are_projected_to_candidate_l1_segments_without_replacing_l1() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),  # C0 [9, 10]
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),  # C1 [13, 14]
        _seg(7, 14.5, 16, "UP"),
        _seg(8, 16, 19, "UP"),
        _seg(9, 17, 20, "DOWN"),
        _seg(10, 15, 18, "UP"),  # C2 [17, 18]
    ]

    payload = classify_l0_movements(segments)

    assert payload["candidate_l1_count"] == payload["walk_count"] == 1
    candidate = payload["candidate_l1_segments"][0]
    walk = payload["walks"][0]
    assert candidate["source"] == "l0_walk_projection"
    assert candidate["source_walk_id"] == walk["walk_id"]
    assert candidate["trend_type"] == "uptrend"
    assert candidate["begin_l0_seg_idx"] == walk["start_seg_idx"]
    assert candidate["end_l0_seg_idx"] == walk["end_seg_idx"]
    assert candidate["t1"] == segments[walk["start_seg_idx"]]["t1"]
    assert candidate["t2"] == segments[walk["end_seg_idx"]]["t2"]
    assert candidate["high"] == max(item["high"] for item in segments[walk["start_seg_idx"] : walk["end_seg_idx"] + 1])
    assert candidate["low"] == min(item["low"] for item in segments[walk["start_seg_idx"] : walk["end_seg_idx"] + 1])


def test_movements_are_projected_to_refined_candidate_l1_segments() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2)

    assert payload["candidate_l1_refined_count"] == payload["movement_count"] == 1
    refined = payload["candidate_l1_refined_segments"]
    assert [item["source"] for item in refined] == ["l0_movement_projection"]
    assert [item["source_movement_id"] for item in refined] == [0]
    assert refined[0]["begin_l0_seg_idx"] == 0
    assert refined[0]["end_l0_seg_idx"] == 6
    assert refined[0]["trend_type"] == "uptrend"
    assert refined[0]["aggregate_trend_type"] == "uptrend"


def test_recursive_projection_classifies_refined_candidates_as_next_level_sidecar() -> None:
    segments = [
        _seg(0, 8, 11, "UP"),
        _seg(1, 9, 12, "DOWN"),
        _seg(2, 7, 10, "UP"),
        _seg(3, 10.5, 12, "UP"),
        _seg(4, 12, 15, "UP"),
        _seg(5, 13, 16, "DOWN"),
        _seg(6, 11, 14, "UP"),
    ]

    payload = classify_l0_movements(segments, trend_min_center_count=2, recursive_projection_levels=2)

    assert "recursive_projection" in payload
    assert len(payload["recursive_projection"]) >= 1
    first_level = payload["recursive_projection"][0]
    assert first_level["level_index"] == 1
    assert first_level["input_segment_count"] == payload["candidate_l1_refined_count"]
    assert first_level["payload"]["segment_count"] == payload["candidate_l1_refined_count"]
    assert "recursive_projection" not in first_level["payload"]
