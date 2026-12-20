"""The V69 prefilter may reject only impossible single-center role chains."""
from __future__ import annotations

from collections import UserDict
from copy import deepcopy
from datetime import datetime, timedelta
from itertools import product
import random

import pytest

from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _detect_complete_walk_internal_centers_v2,
)
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext


def rows_from_points(points, *, wick=0.0):
    origin = datetime(2025, 1, 1)
    return [
        {
            "idx": offset + 17,
            "p1": first, "p2": last,
            "low": min(first, last) - wick,
            "high": max(first, last) + wick,
            "direction": "up" if last > first else "down",
            "dir": "UP" if last > first else "DOWN",
            "is_sure": True,
            "t1": str(origin + timedelta(minutes=offset)),
            "t2": str(origin + timedelta(minutes=offset + 1)),
        }
        for offset, (first, last) in enumerate(zip(points, points[1:]))
    ]


def assert_retains_all_clean_single_roles(rows, *, failed_return):
    index = whole.V9NineRoleFeasibilityIndex(
        rows, allow_failed_breakout_return=failed_return,
    )
    # Query long before short as well: the member cache must not lend a
    # future external core to an earlier prefix, or borrow an earlier cap.
    ranges = [
        (start, end)
        for start in range(len(rows))
        for end in range(start + 4, len(rows), 2)
    ]
    for start, end in reversed(ranges):
        role = _detect_complete_walk_internal_centers_v2(
            rows[start:end + 1], policy="ver9",
            preserve_non_extreme_front_members=failed_return,
            interpretation_validator=lambda centers: (
                [] if len(centers) == 1 else ["requires_single_center"]
            ),
        )
        if (role.get("valid") and len(role.get("centers") or []) == 1
                and not role.get("protected_structure_violations")):
            assert index.single_center_role_may_exist(start, end), (start, end, role)
    for start, end in ranges:
        fresh = whole.V9NineRoleFeasibilityIndex(
            rows[start:end + 1], allow_failed_breakout_return=failed_return,
        )
        assert index.single_center_role_may_exist(start, end) == (
            fresh.single_center_role_may_exist(0, end - start)
        )


@pytest.mark.parametrize("failed_return", [False, True])
@pytest.mark.parametrize("sign", [-1, 1])
def test_exhaustive_short_alternating_inputs_keep_clean_roles(failed_return, sign):
    # 2**7 paths include equal-level touches, contained and displaced cores.
    for steps in product((1.0, 3.0), repeat=7):
        points = [0.0]
        for offset, step in enumerate(steps):
            points.append(points[-1] + sign * (-1 if offset % 2 else 1) * step)
        assert_retains_all_clean_single_roles(
            rows_from_points(points), failed_return=failed_return,
        )


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5, 6])
@pytest.mark.parametrize("failed_return", [False, True])
def test_random_longer_windows_and_internal_wicks(seed, failed_return):
    rng = random.Random(690200 + seed)
    points = [100.0]
    for offset in range(23):
        points.append(points[-1] + (1 if offset % 2 else -1) * rng.uniform(0.1, 12.0))
    assert_retains_all_clean_single_roles(
        rows_from_points(points, wick=(seed % 3) * 0.7),
        failed_return=failed_return,
    )


@pytest.mark.parametrize("sign", [-1, 1])
def test_obligatory_second_core_and_ninth_member_are_rejected(sign):
    two_centers = rows_from_points([sign * p for p in
        (0, 10, 5, 12, 8, 20, 16, 22, 18, 24)])
    nine_members = rows_from_points([sign * p for p in
        (0, 10, 2, 9, 3, 8, 4, 7, 3, 9, 2, 8, 3, 11)])
    for rows in (two_centers, nine_members):
        index = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=True)
        assert not index.single_center_role_may_exist(0, len(rows) - 1)
        assert_retains_all_clean_single_roles(rows, failed_return=True)


def test_earliest_core_nine_is_not_a_veto_on_later_first_core():
    rows = rows_from_points((0, 10, 2, 9, 3, 8, 4, 7, 3, 9, 2, 11))
    index = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=True)
    # The earliest core has nine members, but a later entry-legal first core
    # has seven.  V33 and the other gates must independently decide its fate.
    assert index.single_center_role_may_exist(0, len(rows) - 1)
    assert index._single_center_member_ends[(1, 10)] >= 1 + 8


@pytest.mark.parametrize("policy", ["legacy_compatible", "strict"])
@pytest.mark.parametrize("bsp", [False, True])
@pytest.mark.parametrize("bounded", [False, True])
def test_complete_candidate_graph_and_diagnostics_match_disabled_gate(
    monkeypatch, policy, bsp, bounded,
):
    points = [0.0]
    rng = random.Random(690233)
    for offset in range(65):
        points.append(points[-1] + (1 if offset % 2 else -1) * rng.uniform(0.1, 15.0))
    rows = whole.normalize_source(rows_from_points(points, wick=0.3))
    kwargs = dict(endpoint_policy=policy, apply_third_bsp_gate=bsp)
    if bounded:
        kwargs.update(_start_offsets=[0, 2, 8, 15, 32],
                      _end_limits={0: 40, 2: 30, 8: 55, 15: 35, 32: 61})
    actual = whole.build_candidates(rows, third_bsp_context=L0ThirdBspContext(rows), **kwargs)
    monkeypatch.setattr(whole.V9NineRoleFeasibilityIndex,
                        "single_center_role_may_exist", lambda *args: True)
    expected = whole.build_candidates(rows, third_bsp_context=L0ThirdBspContext(rows), **kwargs)
    assert actual == expected


@pytest.mark.parametrize("defect", ["mapping", "reversed", "gap", "conflicting_dir", "direction_type"])
def test_noncanonical_source_bypasses_new_shortcut(defect):
    rows = rows_from_points((0, 10, 5, 12, 8, 20, 16, 22, 18, 24))
    if defect == "mapping":
        rows[2] = UserDict(rows[2])
    elif defect == "reversed":
        rows.reverse()
    elif defect == "gap":
        rows[2]["idx"] += 100
    elif defect == "conflicting_dir":
        rows[2]["dir"] = "DOWN"
    elif defect == "direction_type":
        class Direction(str):
            pass
        rows[2]["direction"] = Direction(rows[2]["direction"])
    index = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=True)
    assert not index._single_center_source_safe
    assert index.single_center_role_may_exist(0, len(rows) - 1)


def test_non_alternating_directions_keep_parser_compatibility():
    rows = rows_from_points((0, 10, 5, 12, 8, 20, 16, 22, 18, 24))
    rows[2]["dir"], rows[2]["direction"] = "DOWN", "down"
    assert_retains_all_clean_single_roles(rows, failed_return=True)


def test_no_cross_source_cache_and_no_input_mutation():
    rows = rows_from_points((0, 10, 5, 12, 8, 20, 16, 22, 18, 24))
    before = deepcopy(rows)
    index = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=True)
    index.single_center_role_may_exist(0, len(rows) - 1)
    other = whole.V9NineRoleFeasibilityIndex(deepcopy(rows), allow_failed_breakout_return=True)
    assert other._single_center_member_ends == {}
    assert rows == before
