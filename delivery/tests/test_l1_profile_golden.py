from __future__ import annotations

from chan_recursive_engine.signals.context import build_signal_context
from chan_recursive_engine.signals.l1_profile import (
    build_l1_path_profile,
    detect_l1_centers,
)


def _children() -> list[dict]:
    return [
        {"idx": 1, "name": "L1-1", "t1": "2026.01.01 09:00:00", "t2": "2026.01.01 09:10:00", "p1": 100, "p2": 90},
        {"idx": 2, "name": "L1-2", "t1": "2026.01.01 09:10:00", "t2": "2026.01.01 09:20:00", "p1": 90, "p2": 96},
        {"idx": 3, "name": "L1-3", "t1": "2026.01.01 09:20:00", "t2": "2026.01.01 09:30:00", "p1": 96, "p2": 92},
        {"idx": 4, "name": "L1-4", "t1": "2026.01.01 09:30:00", "t2": "2026.01.01 09:40:00", "p1": 92, "p2": 98},
        {"idx": 5, "name": "L1-5", "t1": "2026.01.01 09:40:00", "t2": "2026.01.01 09:50:00", "p1": 98, "p2": 88},
    ]


def _parent() -> dict:
    return {"idx": 1, "name": "L2-1", "t1": "2026.01.01 09:00:00", "t2": "2026.01.01 09:50:00", "p1": 100, "p2": 88}


def _macd() -> dict:
    return {
        1: {"negative_area": 10.0, "macd_negative_peak_abs": 4.0, "dif_low": -5.0, "dea_low": -4.0},
        5: {"negative_area": 4.0, "macd_negative_peak_abs": 2.0, "dif_low": -2.0, "dea_low": -1.5},
    }


def test_detect_l1_centers_golden_single_center_geometry():
    centers = [center.to_dict() for center in detect_l1_centers(_children(), parent_l2_dir="down")]

    assert centers == [
        {
            "center_idx": 1,
            "start_pos": 1,
            "end_pos": 3,
            "start_segment_idx": 2,
            "end_segment_idx": 4,
            "core_range": {"zd": 92.0, "zg": 96.0},
            "active_core_range": {"zd": 92.0, "zg": 96.0},
            "full_range": {"low": 90.0, "high": 98.0},
            "segment_count": 3,
            "segment_names": ["L1-2", "L1-3", "L1-4"],
        }
    ]


def test_build_l1_path_profile_golden_inside_center_watch():
    context = build_signal_context(
        symbol="EURUSD",
        base_level="1M",
        layers={"L1": _children(), "L2": [_parent()]},
        meta={"recent_l2_count": 1, "first_class_min_center_count": 0, "macd_area_by_l1_idx": _macd()},
    )

    profile = build_l1_path_profile(context).to_dict()

    assert {
        "expected_side": profile["expected_side"],
        "expected_bsp_type": profile["expected_bsp_type"],
        "status": profile["status"],
        "current_phase": profile["current_phase"],
        "center_count": profile["center_count"],
        "l1_current_dir": profile["l1_current_dir"],
        "center_edge_position": profile["center_edge_position"],
    } == {
        "expected_side": "sell",
        "expected_bsp_type": "center_upper_edge_sell",
        "status": "watching",
        "current_phase": "inside_center",
        "center_count": 1,
        "l1_current_dir": "down",
        "center_edge_position": "below_zd",
    }
    assert profile["expected_setups"] == [
        {
            "side": "sell",
            "setup_type": "center_upper_edge_sell",
            "status": "watching",
            "phase": "inside_center",
            "reference_center_idx": 1,
            "center_edge_position": "below_zd",
            "reason": "l1_latest_center_phase_setup",
            "priority": 40,
        }
    ]


def test_profile_helpers_do_not_expose_historical_bsp_scanners():
    from chan_recursive_engine import signals
    from chan_recursive_engine.signals import l0_profile, l1_profile

    for module, name in ((l0_profile, "scan_l0_bsp_history_for_parent"),
                         (l1_profile, "scan_l1_bsp_history_for_parent")):
        assert not hasattr(module, name)
        assert not hasattr(signals, name)
    assert not hasattr(signals, "analyze_l2_l1_l0_bsp_flow")
