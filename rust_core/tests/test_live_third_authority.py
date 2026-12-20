"""Strict authority for a third-class point inside the current pending L2."""
from __future__ import annotations

from copy import deepcopy

import pytest

from chan_bsp.live_generator.expectations import _evaluate_third_bsp


def _leg(idx, a, b, p1, p2, *, sure=True, low=None, high=None):
    return {
        "idx": idx,
        "t1": f"2026-12-01 00:{a:02d}:00",
        "t2": f"2026-12-01 00:{b:02d}:00",
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2) if low is None else low,
        "high": max(p1, p2) if high is None else high,
        "direction": "up" if p2 > p1 else "down",
        "is_sure": sure,
    }


def _case(*, sell=False, touch=False):
    flip = (lambda value: 220.0 - value) if sell else (lambda value: value)
    rows = [
        _leg(1, 0, 5, flip(90), flip(108)),
        _leg(2, 5, 10, flip(108), flip(101)),
        _leg(3, 10, 15, flip(101), flip(107)),
        _leg(4, 15, 20, flip(107), flip(102)),
        _leg(5, 20, 25, flip(102), flip(118)),
    ]
    pull = 107 if touch else 108
    for i, row in enumerate(rows):
        row["source_root_l0_segment_indices"] = [100+i]
    active = _leg(6, 25, 35, flip(118), flip(pull), sure=False)
    lo = max(row["low"] for row in rows[1:4])
    hi = min(row["high"] for row in rows[1:4])
    dd = min(row["low"] for row in rows[1:4])
    gg = max(row["high"] for row in rows[1:4])
    center = {
        "name": "CURRENT_L1_CENTER",
        "start_seg_idx": 2,
        "end_seg_idx": 4,
        "segment_indices": [2, 3, 4],
        "core_segment_indices": [2, 3, 4],
        "connector_global_indices": [1],
        "leave_global_indices": [5],
        "leave_seg_idx": 5,
        "segment_count": 3,
        "zd": lo,
        "zg": hi,
        "dd": dd,
        "gg": gg,
        "is_sure": False,
        "watch_only": True,
        "center_fact_source": "complete_walk_role_parser_v2",
        "scope_rule": "rescan_from_scratch_inside_one_official_boundary_pending_parent",
        "lifecycle_state": "LIVE_TAIL_OPEN",
        "coordinate_lane": "watch",
        "parent_pending": True,
        "parent_is_sure": False,
        "parent_level": "L2",
        "source_level": "L1",
        "parent_segment_idx": 99,
        "parent_direction": "down" if sell else "up",
        "parent_source_level_local_indices": [1, 2, 3, 4, 5],
        "parent_scope_fingerprint": "sha256:current-parent",
        "parent_source_root_l0_segment_indices": list(range(100, 105)),
        "has_in_parent_leave": True,
        "leave_is_sure": True,
        "eligible_for_leave_based_bsp": False,
        "is_live_tail": True,
        "parent_is_global_last": True,
        "parent_reaches_child_tail": True,
        "terminal_child_is_sure": True,
        # This is a final-unit id, not the projected parent segment index.
        "parent_pending_unit_id": 123,
        "parent_pending_side": "suffix",
    }
    public_preview_fields = {
        "dd", "gg", "is_sure", "watch_only", "segment_count",
        "start_seg_idx",
        "end_seg_idx",
        "zd",
        "zg",
        "scope_rule",
        "lifecycle_state",
        "coordinate_lane",
        "parent_pending",
        "parent_is_sure",
        "parent_level",
        "source_level",
        "parent_segment_idx",
        "parent_direction",
        "parent_scope_fingerprint",
        "has_in_parent_leave",
        "leave_is_sure",
        "eligible_for_leave_based_bsp",
        "parent_source_level_local_indices",
        "parent_source_root_l0_segment_indices",
        "is_live_tail",
        "parent_is_global_last",
        "parent_reaches_child_tail",
        "terminal_child_is_sure",
        "parent_pending_unit_id",
        "parent_pending_side",
    }
    state = {
        "latest_time": active["t2"],
        "latest_price": active["p2"],
        "l1": {
            "scope_boundary": {
                "verified": True,
                "l2_index": 99,
                "start": rows[0]["t1"],
                "as_of": active["t2"],
                "l1_member_indices": [1, 2, 3, 4, 5, 6],
            },
            "scope_direction": "down" if sell else "up",
            "reference_center": center,
            "active_centers": [center],
            "recent_confirmed_segments": rows,
            "active_tail": active,
            "prior_third_bsp_on_reference_center": {},
        },
        "_mt5_l1_previews": [
            {key: deepcopy(value) for key, value in center.items()
             if key in public_preview_fields}
        ],
    }
    return state


@pytest.mark.parametrize(("sell", "code"), [(False, "3B"), (True, "3S")])
def test_confirmed_selected_leave_allows_current_first_return_watch(sell, code):
    rows = _evaluate_third_bsp(_case(sell=sell), approved_centers=[])
    assert [(row["bsp_type"], row["stage"]) for row in rows] == [(code, "WATCH_ZONE")]
    evidence = rows[0]["anchor_evidence"]
    assert evidence["authority"] == "current_pending_l2_selected_confirmed_leave"
    assert evidence["leave_seg_idx"] == 5


@pytest.mark.parametrize(("sell", "code"), [(False, "3B"), (True, "3S")])
def test_current_first_return_touch_is_invalidated(sell, code):
    rows = _evaluate_third_bsp(_case(sell=sell, touch=True), approved_centers=[])
    assert [(row["bsp_type"], row["stage"]) for row in rows] == [(code, "INVALIDATED")]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("center_fact_source", "forming_walk_open_role_observation_v2"),
        ("parent_pending", False),
        ("parent_is_sure", True),
        ("parent_level", "L3"),
        ("source_level", "L0"),
        ("parent_segment_idx", 98),
        ("parent_direction", "down"),
        ("has_in_parent_leave", False),
        ("leave_is_sure", False),
        ("leave_global_indices", []),
        ("leave_global_indices", [5, 7]),
        ("connector_global_indices", []),
        ("connector_global_indices", [3]),
        ("parent_source_level_local_indices", [1, 2, 3, 4]),
        ("parent_scope_fingerprint", ""),
        ("parent_source_root_l0_segment_indices", []),
        ("parent_source_root_l0_segment_indices", [100, 102]),
        ("is_live_tail", False),
        ("parent_is_global_last", False),
        ("parent_reaches_child_tail", False),
        ("terminal_child_is_sure", False),
        ("parent_pending_unit_id", 98),
        ("parent_pending_side", "head"),
    ],
)
def test_incomplete_or_foreign_current_center_cannot_seed_third(field, value):
    state = _case()
    state["l1"]["reference_center"][field] = value
    assert _evaluate_third_bsp(state, approved_centers=[]) == []


@pytest.mark.parametrize("mutation", ["preview", "member", "leave_time", "leave_price", "leave_endpoint",
                                      "return_link", "root", "member_time"])
def test_tampered_selected_sources_cannot_seed_third(mutation):
    state = _case()
    center = state["l1"]["reference_center"]
    recent = state["l1"]["recent_confirmed_segments"]
    active = state["l1"]["active_tail"]
    if mutation == "preview":
        state["_mt5_l1_previews"][0]["parent_scope_fingerprint"] = "sha256:other"
    elif mutation == "member":
        recent[2]["is_sure"] = False
    elif mutation == "root":
        recent[1]["source_root_l0_segment_indices"] = [100]
    elif mutation == "member_time":
        recent[1]["t2"] = "2026-12-01 00:11:00"
    elif mutation == "leave_time":
        recent[4]["t1"] = "2026-12-01 00:21:00"
    elif mutation == "leave_price":
        recent[4]["p1"] = 103.0
    elif mutation == "leave_endpoint":
        recent[4]["high"] = 119.0
    elif mutation == "return_link":
        active["t1"] = "2026-12-01 00:26:00"
    assert _evaluate_third_bsp(state, approved_centers=[]) == []


def test_active_unconfirmed_departure_is_only_an_observation():
    state = _case()
    center = state["l1"]["reference_center"]
    state["l1"]["recent_confirmed_segments"] = state["l1"]["recent_confirmed_segments"][:-1]
    state["l1"]["active_tail"] = state["l1"]["recent_confirmed_segments"][-1] | {
        "idx": 5,
        "is_sure": False,
    }
    center["leave_global_indices"] = []
    center["has_in_parent_leave"] = False
    center["leave_is_sure"] = None
    assert _evaluate_third_bsp(state, approved_centers=[]) == []


def test_prior_selected_third_does_not_restart_on_later_return():
    state = _case()
    state["l1"]["prior_third_bsp_on_reference_center"] = {"prior_type": "3B"}
    assert _evaluate_third_bsp(state, approved_centers=[]) == []
