"""Differential checks against the unchanged full membership evidence builder."""
from __future__ import annotations

from copy import deepcopy
import math
import random

import pytest

from chan_recursive_engine.pipeline.fixed_core_member_continuity import (
    fixed_core_pair_envelope,
    fixed_core_pair_facts,
)


def _row(a, b, idx=1):
    return dict(idx=idx, p1=a, p2=b, low=min(a, b), high=max(a, b),
                t1=str(idx), t2=str(idx + 1), direction="up" if b > a else "down",
                is_sure=True)


def _reference(left, right, **kwargs):
    facts = fixed_core_pair_facts(left, right, **kwargs)
    return (facts["post_pair_member_dd"], facts["post_pair_member_gg"]) if facts["accepted"] else None


def _assert_same(left, right, **kwargs):
    original = deepcopy((left, right))
    expected = _reference(left, right, **kwargs)
    actual = fixed_core_pair_envelope(left, right, **kwargs)
    assert (actual is None) == (expected is None)
    if actual is not None:
        for result, oracle in zip(actual, expected):
            assert result.hex() == oracle.hex() or (math.isnan(result) and math.isnan(oracle))
    assert left == original[0] and right == original[1]
    return actual


def _arguments(**changes):
    return dict(zd=0.0, zg=10.0, member_dd=-3.0, member_gg=14.0,
                walk_direction="up", allow_failed_breakout_return=True, **changes)


def test_normal_membership_keeps_geometry_only_semantics():
    left, right = _row(2, 11), _row(11, 10, 2)
    for sure in (True, False, None, 0, 1):
        left["is_sure"] = right["is_sure"] = sure
        left["_v65_failed_breakout_missing_source_fields"] = ["low"]
        assert _assert_same(left, right, **_arguments()) == (-3.0, 14.0)
    for row in (left, right):
        del row["low"], row["high"], row["idx"], row["t1"], row["t2"]
    assert _assert_same(left, right, **_arguments()) == (-3.0, 14.0)


def test_failed_breakout_uses_frozen_envelope_and_inclusive_touches():
    left, right = _row(12, 15), _row(15, 10, 2)
    options = _arguments()
    options["member_gg"] = 12
    assert _assert_same(left, right, **options) == (-3.0, 15.0)
    options["member_gg"] = 11.999
    assert _assert_same(left, right, **options) is None
    options["member_gg"] = 14
    right["low"] = 10.0001
    assert _assert_same(left, right, **options) is None


@pytest.mark.parametrize("mirror", [False, True])
def test_failed_breakout_requires_exact_confirmation_and_explicit_fields(mirror):
    left, right = _row(12, 15), _row(15, 5, 2)
    options = _arguments()
    if mirror:
        left, right = _row(-12, -15), _row(-15, -5, 2)
        options.update(zd=-10, zg=0, member_dd=-14, member_gg=3, walk_direction="down")
    assert _assert_same(left, right, **options) is not None
    for position in (0, 1):
        for flag in (False, None, 0, 1, "true"):
            pair = deepcopy([left, right])
            pair[position]["is_sure"] = flag
            assert _assert_same(*pair, **options) is None
        for field in ("idx", "p1", "p2", "low", "high", "t1", "t2", "direction", "is_sure"):
            pair = deepcopy([left, right])
            pair[position]["_v60_observation_explicit_source_fields"] = [
                key for key in pair[position] if key != field
            ]
            assert _assert_same(*pair, **options) is None
        pair = deepcopy([left, right])
        pair[position]["_v65_failed_breakout_missing_source_fields"] = ["low"]
        assert _assert_same(*pair, **options) is None
    alias_left, alias_right = deepcopy(left), deepcopy(right)
    for row in (alias_left, alias_right):
        row["dir"] = row.pop("direction").upper()
        row["_v60_observation_explicit_source_fields"] = list(row)
    assert _assert_same(alias_left, alias_right, **options) is not None


def test_randomized_facts_projection_matches_without_mutating_source():
    rng = random.Random(690271)
    directions = ("up", "down", "UP", "invalid", "")
    for _ in range(5000):
        pair = [_row(rng.randint(-20, 20), rng.randint(-20, 20), idx + 1) for idx in range(2)]
        for row in pair:
            if rng.random() < 0.2:
                row.pop(rng.choice(("low", "high")), None)
            if rng.random() < 0.1:
                row[rng.choice(("low", "high"))] = None
            if rng.random() < 0.25:
                row["direction"] = rng.choice(directions)
            row["is_sure"] = rng.choice((True, True, False, None, 1))
            if rng.random() < 0.25:
                row["_v60_observation_explicit_source_fields"] = [
                    key for key in row if key != rng.choice(("low", "high", "direction", "unused"))
                ]
            if rng.random() < 0.1:
                row["_v65_failed_breakout_missing_source_fields"] = ["low"]
        lower, upper = sorted((rng.randint(-15, 15), rng.randint(-15, 15)))
        dd, gg = sorted((rng.randint(-20, 20), rng.randint(-20, 20)))
        _assert_same(*pair, zd=lower, zg=upper, member_dd=dd, member_gg=gg,
                     walk_direction=rng.choice(directions),
                     allow_failed_breakout_return=rng.choice((True, False)))


def test_role_interpreter_retains_complete_evidence_payload(monkeypatch):
    from chan_recursive_engine.pipeline import l0_movement_classifier as movement

    rng = random.Random(69029)
    for _ in range(60):
        size = rng.choice((11, 15, 21, 31))
        points = [100.0]
        for offset in range(size):
            points.append(points[-1] + (1 if offset % 2 == 0 else -1) * rng.randint(1, 10))
        rows = [_row(a, b, i + 1) for i, (a, b) in enumerate(zip(points, points[1:]))]
        options = dict(policy="ver9", protect_terminal_complete_center=rng.choice((True, False)),
                       preserve_non_extreme_front_members=rng.choice((True, False)))
        actual = movement._detect_complete_walk_internal_centers_v2(rows, **options)
        with monkeypatch.context() as context:
            context.setattr(movement, "fixed_core_pair_envelope", _reference)
            expected = movement._detect_complete_walk_internal_centers_v2(rows, **options)
        assert actual == expected
