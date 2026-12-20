"""Compare indexed diagnostics with the complete original interval predicates."""
import copy
import itertools
import math
import random
from collections import UserDict

import pytest

from chan_recursive_engine.pipeline import l0_movement_classifier as classifier
from chan_recursive_engine.pipeline.role_interval_index import fixed_interval_role_relations


def original_flags(bounds):
    def overlap(left, right):
        return left[0] <= right[1] and right[0] <= left[1]

    def contains(outer, inner):
        return (outer[0] <= inner[0] and outer[1] >= inner[1]
                and (outer[0] < inner[0] or outer[1] > inner[1]))

    return (
        [any(overlap(current, other) and contains(other, current)
             for other in bounds[index + 1:]) for index, current in enumerate(bounds)],
        [any(overlap(current, other) and not contains(current, other) and not contains(other, current)
             for other in bounds[:index]) for index, current in enumerate(bounds)],
    )


def indexed(bounds):
    return fixed_interval_role_relations([{"zd": low, "zg": high} for low, high in bounds])


def test_exhaustive_small_intervals_include_touches_equal_edges_and_points():
    endpoints = [-1.0, -0.0, 0.0, 1.0]
    intervals = [(low, high) for low in endpoints for high in endpoints if low <= high]
    for bounds in itertools.product(intervals, repeat=3):
        assert indexed(bounds) == original_flags(bounds)
    assert indexed([]) == ([], [])


def test_floating_neighbors_duplicates_and_extreme_finite_values():
    points = [-1e300, -1.0, math.nextafter(0.0, -1.0), -0.0, 0.0,
              math.nextafter(0.0, 1.0), math.nextafter(1.0, 0.0), 1.0,
              math.nextafter(1.0, math.inf), 1e300]
    bounds = [(low, high) for low in points for high in points if low <= high]
    random.Random(69038).shuffle(bounds)
    bounds += bounds[:12]
    assert indexed(bounds) == original_flags(bounds)


def test_random_intervals_preserve_original_order_and_all_flags():
    randomizer = random.Random(69039)
    for count in [1, 7, 47, 48, 49, 90, 201, 501]:
        for _ in range(5):
            bounds = [tuple(sorted((randomizer.uniform(-1000, 1000),
                                    randomizer.uniform(-1000, 1000)))) for _ in range(count)]
            assert indexed(bounds) == original_flags(bounds)


@pytest.mark.parametrize("bad", [
    {"zd": math.nan, "zg": 2.0}, {"zd": 1.0, "zg": math.inf},
    {"zd": -math.inf, "zg": 1.0}, {"zd": 2.0, "zg": 1.0},
    {"zd": "1", "zg": 2.0}, {"zd": True, "zg": 2.0},
    {"zd": 1.0}, {"zd": None, "zg": 2.0},
    {"zd": 10**1000, "zg": 10**1001}, UserDict(zd=1.0, zg=2.0),
])
def test_unproved_intervals_request_the_original_scanner(bad):
    assert fixed_interval_role_relations([{"zd": 0.0, "zg": 3.0}, bad]) is None


@pytest.mark.parametrize("policy", ["legacy", "ver9"])
@pytest.mark.parametrize("protect", [False, True])
@pytest.mark.parametrize("preserve", [False, True])
def test_complete_role_parser_matches_original_scans(monkeypatch, policy, protect, preserve):
    randomizer = random.Random(69040)
    points = [100.0]
    for index in range(301):
        points.append(points[-1] + (1 if index % 2 == 0 else -1) * randomizer.uniform(0.1, 9.0))
    rows = [{"idx": index + 1, "p1": low, "p2": high,
             "low": min(low, high), "high": max(low, high),
             "direction": "up" if high > low else "down", "is_sure": True,
             "t1": f"{index:06}", "t2": f"{index + 1:06}"}
            for index, (low, high) in enumerate(zip(points, points[1:]))]
    source_copy = copy.deepcopy(rows)
    calls = []

    def tracked(candidates):
        calls.append(len(candidates))
        return fixed_interval_role_relations(candidates)

    monkeypatch.setattr(classifier, "fixed_interval_role_relations", tracked)
    arguments = dict(policy=policy, protect_terminal_complete_center=protect,
                     preserve_non_extreme_front_members=preserve)
    actual = classifier._detect_complete_walk_internal_centers_v2(rows, **arguments)
    assert calls and max(calls) >= 48
    monkeypatch.setattr(classifier, "fixed_interval_role_relations", lambda candidates: None)
    expected = classifier._detect_complete_walk_internal_centers_v2(rows, **arguments)
    assert actual == expected
    assert rows == source_copy
