from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _levels(*, unconfirmed_l1: bool = False, broken_l2: bool = False):
    l2_terminal_roots = [700] if broken_l2 else [7, 8, 9]
    return {
        "L3": {
            "segments": [
                {
                    "idx": 4,
                    "name": "L3-4",
                    "dir": "DOWN",
                    "source_level": "L2",
                    "source_level_local_indices": [16, 17, 18],
                    "source_root_l0_segment_indices": list(range(1, 10)),
                }
            ]
        },
        "L2": {
            "segments": [
                {"idx": 16, "name": "L2-16", "dir": "DOWN", "source_root_l0_segment_indices": [1, 2, 3]},
                {"idx": 17, "name": "L2-17", "dir": "UP", "source_root_l0_segment_indices": [4, 5, 6]},
                {
                    "idx": 18,
                    "name": "L2-18",
                    "dir": "DOWN",
                    "source_level": "L1",
                    "source_level_local_indices": [96, 97, 98],
                    "source_root_l0_segment_indices": l2_terminal_roots,
                },
            ]
        },
        "L1": {
            "segments": [
                {"idx": 96, "name": "L1-96", "dir": "DOWN", "source_root_l0_segment_indices": [7]},
                {"idx": 97, "name": "L1-97", "dir": "UP", "source_root_l0_segment_indices": [8]},
                {
                    "idx": 98,
                    "name": "L1-98",
                    "dir": "DOWN",
                    "is_sure": not unconfirmed_l1,
                    "source_level": "L0",
                    "source_level_local_indices": [9],
                    "source_root_l0_segment_indices": [9],
                },
            ]
        },
        "L0": {
            "segments": [
                {"idx": 9, "name": "L0-9", "dir": "DOWN", "source_root_l0_segment_indices": [9]},
            ]
        },
    }


def test_build_terminal_interval_nesting_path_follows_official_provenance_to_l0():
    from chan_bsp.interval_nesting import build_terminal_interval_nesting_path

    result = build_terminal_interval_nesting_path(
        levels=_levels(),
        target_level="L3",
        target_segment_idx=4,
        side="buy",
        locator_level="L0",
        as_of_root_l0_idx=9,
        input_snapshot_mode="prefix_recomputed",
    )

    assert result["status"] == "ready_for_confirmation"
    assert result["ready_for_confirmation"] is True
    assert [step["level"] for step in result["confirmation_path"]] == ["L3", "L2", "L1", "L0"]
    assert [step["segment_idx"] for step in result["confirmation_path"]] == [4, 18, 98, 9]
    assert [step["root_l0_segment_indices"] for step in result["confirmation_path"]] == [
        list(range(1, 10)),
        [7, 8, 9],
        [9],
        [9],
    ]
    assert result["expected_terminal_direction"] == "down"
    assert result["side_aligned"] is True


def test_build_terminal_interval_nesting_path_rejects_broken_root_provenance():
    from chan_bsp.interval_nesting import build_terminal_interval_nesting_path

    result = build_terminal_interval_nesting_path(
        levels=_levels(broken_l2=True),
        target_level="L3",
        target_segment_idx=4,
        side="buy",
        as_of_root_l0_idx=9,
        input_snapshot_mode="prefix_recomputed",
    )

    assert result["status"] == "incomplete_provenance"
    assert result["ready_for_confirmation"] is False
    assert result["failure_level"] == "L2"


def test_build_terminal_interval_nesting_path_rejects_partial_child_coverage():
    from chan_bsp.interval_nesting import build_terminal_interval_nesting_path

    levels = _levels()
    levels["L2"]["segments"][0]["source_root_l0_segment_indices"] = [1]
    result = build_terminal_interval_nesting_path(
        levels=levels,
        target_level="L3",
        target_segment_idx=4,
        side="buy",
        as_of_root_l0_idx=9,
        input_snapshot_mode="prefix_recomputed",
    )

    assert result["status"] == "incomplete_provenance"
    assert result["failure_level"] == "L2"


def test_build_terminal_interval_nesting_path_does_not_accept_explicitly_unconfirmed_leg():
    from chan_bsp.interval_nesting import build_terminal_interval_nesting_path

    result = build_terminal_interval_nesting_path(
        levels=_levels(unconfirmed_l1=True),
        target_level="L3",
        target_segment_idx=4,
        side="buy",
        as_of_root_l0_idx=9,
        input_snapshot_mode="prefix_recomputed",
    )

    assert result["status"] == "unconfirmed_structure"
    assert result["ready_for_confirmation"] is False
    assert result["explicitly_unconfirmed_levels"] == ["L1"]


def test_build_terminal_interval_nesting_path_rejects_final_snapshot_newer_than_cutoff():
    from chan_bsp.interval_nesting import build_terminal_interval_nesting_path

    levels = _levels()
    levels["L0"]["segments"].append(
        {"idx": 10, "name": "L0-10-future", "dir": "UP", "source_root_l0_segment_indices": [10]}
    )
    result = build_terminal_interval_nesting_path(
        levels=levels,
        target_level="L3",
        target_segment_idx=4,
        side="buy",
        as_of_root_l0_idx=9,
        input_snapshot_mode="prefix_recomputed",
    )

    assert result["status"] == "unverified_as_of_snapshot"
    assert result["snapshot_max_root_l0_idx"] == 10
    assert result["ready_for_confirmation"] is False


def test_build_terminal_interval_nesting_path_requires_as_of_cutoff_for_trading_readiness():
    from chan_bsp.interval_nesting import build_terminal_interval_nesting_path

    result = build_terminal_interval_nesting_path(
        levels=_levels(),
        target_level="L3",
        target_segment_idx=4,
        side="buy",
    )

    assert result["status"] == "missing_as_of_cutoff"
    assert result["ready_for_confirmation"] is False


def test_provenance_selection_rejects_time_conflict_and_sorts_by_declared_child_order():
    from chan_bsp.time_window import select_child_segments_inside_parent

    parent = {
        "t1": "2026.01.01 09:00:00",
        "t2": "2026.01.01 09:30:00",
        "source_level_local_indices": [1, 2, 3],
        "source_root_l0_segment_indices": [101, 102, 103],
    }
    children = [
        {"idx": 3, "t1": "2026.01.01 09:20:00", "t2": "2026.01.01 09:30:00", "source_root_l0_segment_indices": [103]},
        {"idx": 2, "t1": "2026.01.01 10:00:00", "t2": "2026.01.01 10:10:00", "source_root_l0_segment_indices": [102]},
        {"idx": 1, "t1": "2026.01.01 09:00:00", "t2": "2026.01.01 09:10:00", "source_root_l0_segment_indices": [101]},
    ]

    result = select_child_segments_inside_parent(children, parent)

    assert [row["idx"] for row in result["segments"]] == [1, 3]
    assert result["coverage_complete"] is False
    assert result["time_conflict_count"] == 1
