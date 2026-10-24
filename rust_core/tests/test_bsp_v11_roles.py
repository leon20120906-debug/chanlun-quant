from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from test_first_class_bsp_events import _bind_metrics, _downtrend_fixture, _run, _segment


def test_first_class_requires_confirmed_contiguous_leave_after_center():
    levels, centers, metrics = _downtrend_fixture()
    centers["L2"][1]["leave_seg_idx"] = None
    assert _run(levels, centers, metrics) == []

    levels, centers, metrics = _downtrend_fixture()
    levels["L2"]["segments"][6]["t1"] = "2026.01.01 11:00:00"
    assert _run(levels, centers, metrics) == []


def test_parent_boundary_center_may_bind_immediate_confirmed_next_leg():
    levels, centers, metrics = _downtrend_fixture()
    centers["L2"][1].update(
        {
            "leave_seg_idx": None,
            "lifecycle_state": "PARENT_BOUNDARY_NO_LEAVE",
        }
    )

    event = _run(levels, centers, metrics)[0]

    assert event["critical_leg"]["segment_idx"] == 7
    assert event["structural_candidate"]["current_center_end_segment_idx"] == 6
    assert event["structural_candidate"]["exit_leg"]["segment_idx"] == 7


def test_explicit_history_enumerates_nonterminal_adjacent_center_pair():
    levels, centers, metrics = _downtrend_fixture()
    levels["L2"]["segments"].extend(
        [
            _segment(9, "down", 88, 78, [25, 26, 27]),
            _segment(10, "up", 78, 82, [28, 29, 30]),
            _segment(11, "down", 82, 70, [31, 32, 33]),
        ]
    )
    levels["L0"]["segments"].extend(
        [
            _segment(25, "down", 88, 84, [25]),
            _segment(26, "up", 84, 86, [26]),
            _segment(27, "down", 86, 78, [27]),
            _segment(28, "up", 78, 80, [28]),
            _segment(29, "down", 80, 79, [29]),
            _segment(30, "up", 79, 82, [30]),
            _segment(31, "down", 82, 76, [31]),
            _segment(32, "up", 76, 78, [32]),
            _segment(33, "down", 78, 70, [33]),
        ]
    )
    centers["L2"].append(
        {
            "center_id": 3,
            "parent_trend_id": 5,
            "parent_direction": "down",
            "zd": 70.0,
            "zg": 80.0,
            "start_seg_idx": 8,
            "end_seg_idx": 10,
            "core_start_seg_idx": 8,
            "core_segment_indices": [8, 9, 10],
            "segment_indices": [8, 9, 10],
            "leave_seg_idx": 11,
        }
    )
    _bind_metrics(levels, metrics)

    assert _run(levels, centers, metrics, as_of_root_l0_idx=33) == []
    events = _run(
        levels,
        centers,
        metrics,
        as_of_root_l0_idx=33,
        enumerate_history=True,
    )

    assert [event["critical_leg"]["segment_idx"] for event in events] == [7]
    assert events[0]["structural_candidate"]["comparison_scope"] == (
        "all_adjacent_same_direction_non_overlapping_centers"
    )
