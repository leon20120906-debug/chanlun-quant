from __future__ import annotations

import json
from pathlib import Path

from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_trends_from_centers


REPO_ROOT = Path(__file__).resolve().parents[2]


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


def _center_block(start_idx: int, low: float, high: float) -> list[dict]:
    return [
        _seg(start_idx, low, high),
        _seg(start_idx + 1, low + 0.5, high + 0.5),
        _seg(start_idx + 2, low - 0.5, high - 0.5),
        _seg(start_idx + 3, low + 0.8, high - 0.2),
    ]


def _payload_segments(payload: dict) -> list[dict]:
    if isinstance(payload.get("segments"), list):
        return payload["segments"]
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("segments"), list):
        return data["segments"]
    return []


def test_single_center_is_sideways_trend() -> None:
    payload = classify_l0_trends_from_centers(_center_block(0, 8, 12))

    assert payload["schema_version"] == "l0_center_trends_v1"
    assert payload["center_count"] == 1
    assert payload["center_link_count"] == 0
    assert payload["trend_count"] == 1
    assert payload["trends"][0]["trend_type"] == "sideways"
    assert payload["trends"][0]["sideways_type"] == "single_center_sideways"
    assert payload["trends"][0]["center_ids"] == [0]


def test_two_up_centers_are_pending_not_confirmed_by_default() -> None:
    payload = classify_l0_trends_from_centers([
        *_center_block(0, 8, 12),
        *_center_block(4, 14, 18),
    ])

    assert payload["center_count"] == 2
    assert payload["center_links"][0]["direction"] == "up"
    assert payload["trends"][0]["trend_type"] == "pending_up"
    assert payload["trends"][0]["direction"] == "up"
    assert payload["trends"][0]["is_confirmed"] is False
    assert payload["trends"][0]["center_ids"] == [0, 1]
    assert payload["trends"][0]["status"] == "pending"
    assert payload["trends"][0]["walk_type"] == "pending"


def test_terminal_pending_exit_is_split_to_unresolved_tail() -> None:
    payload = classify_l0_trends_from_centers([
        *_center_block(0, 8, 12),
        *_center_block(4, 14, 18),
        _seg(8, 19, 20),
        _seg(9, 20, 21),
    ])

    assert [trend["trend_type"] for trend in payload["trends"]] == ["pending_up", "unresolved_tail"]
    pending, tail = payload["trends"]
    assert pending["end_seg_idx"] == pending["confirmed_end_seg_idx"] == 7
    assert pending["tail_status"] == "unresolved_tail"
    assert tail["status"] == "unresolved"
    assert tail["walk_type"] == "unresolved"
    assert tail["start_seg_idx"] == 8
    assert tail["end_seg_idx"] == 9
    assert tail["source_trend_id"] == pending["trend_id"]


def test_pending_walk_does_not_absorb_long_center_evolution_between_two_centers() -> None:
    payload = classify_l0_trends_from_centers([
        *_center_block(0, 8, 12),
        _seg(4, 12.5, 13.0),
        _seg(5, 13.0, 13.5),
        _seg(6, 13.5, 14.0),
        *_center_block(7, 15, 19),
    ])

    pending = next(trend for trend in payload["l0_walks"] if trend["trend_type"] == "pending_up")
    unresolved = [trend for trend in payload["l0_walks"] if trend["trend_type"] == "unresolved_tail"]
    assert pending["status"] == "pending"
    assert not {4, 5}.intersection(set(pending["segment_indices"]))
    assert unresolved
    assert {4, 5}.issubset(set().union(*(set(trend["segment_indices"]) for trend in unresolved)))


def test_three_up_centers_form_confirmed_uptrend() -> None:
    payload = classify_l0_trends_from_centers([
        *_center_block(0, 8, 12),
        *_center_block(4, 14, 18),
        *_center_block(8, 20, 24),
    ])

    assert payload["center_count"] == 3
    assert [link["direction"] for link in payload["center_links"]] == ["up", "up"]
    assert payload["trend_count"] == 1
    assert payload["trends"][0]["trend_type"] == "uptrend"
    assert payload["trends"][0]["is_confirmed"] is True
    assert payload["trends"][0]["center_ids"] == [0, 1, 2]
    assert payload["candidate_l1_count"] == 0


def test_three_down_centers_form_confirmed_downtrend() -> None:
    payload = classify_l0_trends_from_centers([
        *_center_block(0, 20, 24),
        *_center_block(4, 14, 18),
        *_center_block(8, 8, 12),
    ])

    assert [link["direction"] for link in payload["center_links"]] == ["down", "down"]
    assert payload["trend_count"] == 1
    assert payload["trends"][0]["trend_type"] == "downtrend"
    assert payload["trends"][0]["center_ids"] == [0, 1, 2]


def test_direction_change_splits_trends_and_reuses_pivot_center() -> None:
    payload = classify_l0_trends_from_centers(
        [
            *_center_block(0, 8, 12),
            *_center_block(4, 14, 18),
            *_center_block(8, 20, 24),
            *_center_block(12, 14, 18),
            *_center_block(16, 8, 12),
        ],
        min_trend_center_count=3,
    )

    assert [link["direction"] for link in payload["center_links"]] == ["up", "up", "down", "down"]
    assert [trend["trend_type"] for trend in payload["trends"]] == ["uptrend", "downtrend"]
    assert [trend["center_ids"] for trend in payload["trends"]] == [[0, 1, 2], [2, 3, 4]]
    assert [trend["walk_type"] for trend in payload["l0_walks"]] == ["up", "down"]
    assert payload["partition_walk_count"] == 2
    assert [partition["walk_type"] for partition in payload["partition_walks"]] == ["up", "down"]
    assert payload["split_points"][0]["split_type"] == "confirmed_reversal"



def test_partition_walks_are_non_overlapping_even_when_structure_walks_overlap() -> None:
    payload = classify_l0_trends_from_centers(
        [
            *_center_block(0, 8, 12),
            *_center_block(4, 14, 18),
            *_center_block(8, 20, 24),
            *_center_block(12, 14, 18),
            *_center_block(16, 8, 12),
        ],
        min_trend_center_count=3,
    )

    structure_ranges = [(walk["start_seg_idx"], walk["end_seg_idx"]) for walk in payload["l0_walks"]]
    partition_ranges = [(walk["start_seg_idx"], walk["end_seg_idx"]) for walk in payload["partition_walks"]]
    assert structure_ranges == [(0, 11), (8, 19)]
    assert partition_ranges == [(0, 11), (12, 19)]
    assigned: list[int] = []
    for partition in payload["partition_walks"]:
        assigned.extend(partition["segment_indices"])
    assert len(assigned) == len(set(assigned))
    assert payload["split_points"][0]["end_prev_seg_idx"] == 11
    assert payload["split_points"][0]["start_next_seg_idx"] == 12
    assert payload["split_points"][0]["pivot_center_id"] == 2
    assert payload["split_points"][0]["pivot_extreme_type"] == "high"
    assert payload["split_points"][0]["pivot_seg_idx"] in set(range(0, 20))
    assert payload["split_points"][0]["pivot_price"] is not None


def test_down_to_up_partition_split_uses_low_extreme() -> None:
    payload = classify_l0_trends_from_centers(
        [
            *_center_block(0, 20, 24),
            *_center_block(4, 14, 18),
            *_center_block(8, 8, 12),
            *_center_block(12, 14, 18),
            *_center_block(16, 20, 24),
        ],
        min_trend_center_count=3,
    )

    assert [walk["walk_type"] for walk in payload["partition_walks"]] == ["down", "up"]
    split = payload["split_points"][0]
    assert split["split_type"] == "confirmed_reversal"
    assert split["pivot_extreme_type"] == "low"
    assert split["pivot_price"] is not None


def test_partition_segments_are_annotated() -> None:
    payload = classify_l0_trends_from_centers([
        *_center_block(0, 8, 12),
        *_center_block(4, 14, 18),
    ])

    annotated = [row for row in payload["segments"] if row.get("partition_id") is not None]
    assert annotated
    assert all("partition_walk_type" in row for row in annotated)

def test_expansion_center_type_does_not_split_same_direction_trend() -> None:
    payload = classify_l0_trends_from_centers([
        *_center_block(0, 8, 12),
        _seg(4, 7, 11),  # expands C0 before a non-overlap C1 starts
        *_center_block(5, 14, 18),
        *_center_block(9, 20, 24),
    ])

    assert payload["centers"][0]["center_type"] == "expansion"
    assert [link["direction"] for link in payload["center_links"]] == ["up", "up"]
    assert payload["trends"][0]["trend_type"] == "uptrend"
    assert payload["trends"][0]["center_ids"] == [0, 1, 2]


def test_trend_boundary_splits_core_connector_and_exit_segments() -> None:
    payload = classify_l0_trends_from_centers([
        *_center_block(0, 8, 12),
        _seg(4, 13, 13.5),  # C0 leaves before C1
        *_center_block(5, 14, 18),
        _seg(9, 19, 19.5),  # C1 leaves before C2
        *_center_block(10, 20, 24),
        _seg(14, 25, 25.5),  # final center evolution / exit
    ])

    trend = payload["trends"][0]
    boundary = trend["boundary"]
    assert trend["trend_type"] == "uptrend"
    assert trend["start_seg_idx"] == 0
    assert trend["confirmed_end_seg_idx"] == 13
    assert trend["end_seg_idx"] == 14
    assert boundary["first_center_core_segment_indices"] == [0, 1, 2, 3]
    assert boundary["last_center_core_segment_indices"] == [10, 11, 12, 13]
    assert boundary["center_core_segment_indices"] == [0, 1, 2, 3, 5, 6, 7, 8, 10, 11, 12, 13]
    assert boundary["connector_segment_indices"] == [4, 9]
    assert boundary["exit_segment_indices"] == [14]
    assert trend["exit_status"] == "pending"
    assert payload["candidate_l1_count"] == 0


def test_trend_start_includes_detected_entry_before_first_center() -> None:
    payload = classify_l0_trends_from_centers([
        _seg(0, 6, 7.5),  # entry from below into C0, but not part of its overlap core
        *_center_block(1, 8, 12),
        *_center_block(5, 14, 18),
        *_center_block(9, 20, 24),
    ])

    trend = payload["trends"][0]
    assert trend["trend_type"] == "uptrend"
    assert trend["start_seg_idx"] == 0
    assert trend["boundary"]["entry_status"] == "detected"
    assert trend["boundary"]["entry_segment_indices"] == [0]


def test_pending_down_and_pending_reversal_are_distinguished() -> None:
    pending_down_payload = classify_l0_trends_from_centers([
        *_center_block(0, 20, 24),
        *_center_block(4, 14, 18),
    ])
    assert pending_down_payload["trends"][0]["trend_type"] == "pending_down"
    assert pending_down_payload["candidate_l1_count"] == 0

    reversal_payload = classify_l0_trends_from_centers(
        [
            *_center_block(0, 8, 12),
            *_center_block(4, 14, 18),
            *_center_block(8, 20, 24),
            *_center_block(12, 14, 18),
        ],
        min_trend_center_count=3,
    )
    assert [trend["trend_type"] for trend in reversal_payload["trends"]] == ["uptrend", "pending_reversal"]
    assert reversal_payload["candidate_l1_count"] == 0



def test_confirmed_trends_can_be_projected_when_explicitly_requested() -> None:
    payload = classify_l0_trends_from_centers(
        [
            *_center_block(0, 8, 12),
            *_center_block(4, 14, 18),
            *_center_block(8, 20, 24),
        ],
        project_candidate_l1=True,
    )

    assert payload["candidate_l1_count"] == 1
    assert payload["candidate_l1_segments"][0]["source_trend_id"] == payload["trends"][0]["trend_id"]
    assert payload["candidate_l1_segments"][0]["trend_type"] == "uptrend"
    assert payload["candidate_l1_segments"][0]["begin_l0_seg_idx"] == payload["trends"][0]["start_seg_idx"]
    assert payload["candidate_l1_segments"][0]["end_l0_seg_idx"] == payload["trends"][0]["confirmed_end_seg_idx"]

def test_pending_trends_can_be_projected_when_explicitly_requested() -> None:
    payload = classify_l0_trends_from_centers(
        [
            *_center_block(0, 8, 12),
            *_center_block(4, 14, 18),
        ],
        project_candidate_l1=True,
        include_pending_candidate_l1=True,
    )

    assert payload["trends"][0]["trend_type"] == "pending_up"
    assert payload["candidate_l1_count"] == 1
    assert payload["candidate_l1_segments"][0]["trend_type"] == "pending_up"
    assert payload["candidate_l1_segments"][0]["dir"] == "UP"


def test_candidate_l1_can_use_effective_end_policy() -> None:
    payload = classify_l0_trends_from_centers(
        [
            *_center_block(0, 8, 12),
            _seg(4, 13, 13.5),
            *_center_block(5, 14, 18),
            _seg(9, 19, 19.5),
            *_center_block(10, 20, 24),
            _seg(14, 25, 25.5),
        ],
        project_candidate_l1=True,
        candidate_l1_end_policy="effective",
    )

    trend = payload["trends"][0]
    candidate = payload["candidate_l1_segments"][0]
    assert candidate["projection_end_policy"] == "effective"
    assert candidate["end_l0_seg_idx"] == trend["end_seg_idx"] == 14


def test_failed_exit_is_marked_when_leave_returns_to_center_range() -> None:
    payload = classify_l0_trends_from_centers([
        _seg(0, 8, 11),
        _seg(1, 9, 12),
        _seg(2, 7, 10),
        _seg(3, 9.2, 10.2),  # C0 fixed [9.2, 10]
        _seg(4, 10.5, 11.2),  # leave upward
        _seg(5, 9.4, 10.4),  # returns / overlaps center range, exit failed
    ])

    trend = payload["trends"][0]
    assert trend["trend_type"] == "sideways"
    assert trend["sideways_type"] == "single_center_sideways"
    assert trend["exit_status"] == "failed"
    assert trend["boundary"]["exit_status"] == "failed"
    assert trend["boundary"]["exit_segment_indices"] == [4, 5]


def test_direction_change_boundary_confirms_at_pivot_center_core() -> None:
    payload = classify_l0_trends_from_centers(
        [
            *_center_block(0, 8, 12),
            *_center_block(4, 14, 18),
            *_center_block(8, 20, 24),
            _seg(12, 19, 19.5),
            *_center_block(13, 14, 18),
            *_center_block(17, 8, 12),
        ],
        min_trend_center_count=3,
    )

    uptrend, downtrend = payload["trends"]
    assert uptrend["center_ids"] == [0, 1, 2]
    assert downtrend["center_ids"] == [2, 3, 4]
    assert uptrend["confirmed_end_seg_idx"] == 11
    assert downtrend["start_seg_idx"] == 8
    assert downtrend["boundary"]["first_center_core_segment_indices"] == [8, 9, 10, 11]


def test_real_l0_full_samples_have_structurally_valid_center_trends() -> None:
    sample_paths = sorted((REPO_ROOT / "rust_core" / "artifacts" / "mt5_sync").glob("*/*_L0_full.json"))[:3]
    assert sample_paths

    for path in sample_paths:
        source = _payload_segments(json.loads(path.read_text(encoding="utf-8")))
        payload = classify_l0_trends_from_centers(source[:200])
        center_ids = {int(center["center_id"]) for center in payload["centers"]}
        link_ids = {int(link["link_id"]) for link in payload["center_links"]}

        assert payload["segment_count"] == len(source[:200])
        assert payload["center_count"] == len(payload["centers"])
        assert payload["center_link_count"] == len(payload["center_links"])
        assert payload["trend_count"] == len(payload["trends"])
        assert payload["partition_walk_count"] == len(payload["partition_walks"])
        assert payload["split_point_count"] == len(payload["split_points"])
        for split in payload["split_points"]:
            assert split["pivot_seg_idx"] is not None
            assert split["pivot_price"] is not None
            assert split["pivot_extreme_type"] in {"high", "low"}
        for link in payload["center_links"]:
            assert int(link["from_center_id"]) in center_ids
            assert int(link["to_center_id"]) in center_ids
            assert link["direction"] in {"up", "down"}
            assert int(link["start_seg_idx"]) <= int(link["end_seg_idx"])
        for trend in payload["trends"]:
            assert set(int(value) for value in trend["center_ids"]).issubset(center_ids)
            assert set(int(value) for value in trend["link_ids"]).issubset(link_ids)
            assert int(trend["start_seg_idx"]) <= int(trend["end_seg_idx"])
            assert int(trend["start_seg_idx"]) <= int(trend["confirmed_end_seg_idx"])
            assert int(trend["confirmed_end_seg_idx"]) <= int(trend["end_seg_idx"])
            if trend["trend_type"] == "unresolved_tail":
                assert trend["status"] == "unresolved"
                assert not trend["boundary"]["center_core_segment_indices"]
                assert trend["boundary"]["exit_segment_indices"]
            else:
                assert trend["boundary"]["center_core_segment_indices"]
        assigned: list[int] = []
        previous_end = None
        for partition in payload["partition_walks"]:
            assert int(partition["start_seg_idx"]) <= int(partition["end_seg_idx"])
            if previous_end is not None:
                assert int(partition["start_seg_idx"]) > previous_end
            previous_end = int(partition["end_seg_idx"])
            assigned.extend(int(value) for value in partition["segment_indices"])
        assert len(assigned) == len(set(assigned))
