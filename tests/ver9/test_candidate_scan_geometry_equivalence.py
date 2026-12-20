"""Exact equivalence of the call-local candidate geometry acceleration."""
from __future__ import annotations

from collections import UserDict
import copy
import math
import random

import pytest

from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _legal_simple_walk_candidate,
)


def rows_from_points(points, *, gap=1, wick=0.0):
    return [
        {
            "idx": 10 + gap * index,
            "p1": left,
            "p2": right,
            "low": min(left, right) - wick,
            "high": max(left, right) + wick,
            "dir": "UP" if right > left else "DOWN",
            "direction": "up" if right > left else "down",
            "is_sure": True,
            "t1": f"2025-01-01 00:{index:02}:00",
            "t2": f"2025-01-01 00:{index + 1:02}:00",
        }
        for index, (left, right) in enumerate(zip(points, points[1:]))
    ]


def prepared(rows):
    indices = [int(row["idx"]) for row in rows]
    by_idx = {int(row["idx"]): row for row in rows}
    vectors = whole._plain_row_primitive_vectors(rows)
    index = whole._plain_candidate_scan_index(rows, indices, by_idx, vectors)
    return indices, by_idx, index


@pytest.mark.parametrize("gap", [1, 3])
@pytest.mark.parametrize("wick", [0.0, 1e-11, 1e-10, 1.1e-10, 3.0])
def test_indexed_candidate_fields_match_general_source_scan(gap, wick):
    randomizer = random.Random(69017)
    point_sets = [
        [0.0, 3.0, 1.0, 4.0],
        [4.0, 1.0, 3.0, 0.0],
        [-0.0, 3.0, 0.0, 3.0, 0.0, 4.0],
        [0.0, 1.0, 1.0 - 1e-11, 1.0 + 1e-11, 0.0, 2.0],
        [0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
    ]
    for _ in range(12):
        points = [100.0]
        for position in range(21):
            points.append(points[-1] + (1 if position % 2 == 0 else -1)
                          * randomizer.uniform(0.25, 12.0))
        point_sets.append(points)
    for points in point_sets:
        rows = rows_from_points(points, gap=gap, wick=wick)
        indices, by_idx, index = prepared(rows)
        assert index is not None
        for start in range(len(rows)):
            for count in range(3, len(rows) - start + 1, 2):
                stop = start + count
                original = _legal_simple_walk_candidate(
                    {"center_id": 2, "parent_trend_id": 7},
                    indices, by_idx, start, count,
                )
                accelerated = _legal_simple_walk_candidate(
                    {"center_id": 2, "parent_trend_id": 7},
                    indices, by_idx, start, count,
                    _prepared_geometry=(index,
                        min(row["low"] for row in rows[start:stop]),
                        max(row["high"] for row in rows[start:stop])),
                )
                if original is None:
                    assert accelerated is None
                else:
                    # The production caller drops this one diagnostic list.
                    assert accelerated.pop("pivot_windows") == []
                    original.pop("pivot_windows")
                    assert accelerated == original


@pytest.mark.parametrize("kind", ["nan", "infinity", "missing", "none",
    "numeric_string", "bool", "mapping", "lookup_copy", "duplicate_idx"])
def test_unproved_input_uses_original_candidate_path(kind):
    rows = rows_from_points([0.0, 3.0, 1.0, 4.0, 2.0, 5.0])
    if kind == "nan":
        rows[2]["high"] = math.nan
    elif kind == "infinity":
        rows[2]["high"] = math.inf
    elif kind == "missing":
        del rows[2]["high"]
    elif kind == "none":
        rows[2]["high"] = None
    elif kind == "numeric_string":
        rows[2]["high"] = "4.0"
    elif kind == "bool":
        rows[2]["low"] = False
    elif kind == "mapping":
        rows[2] = UserDict(rows[2])
    elif kind == "duplicate_idx":
        rows[2]["idx"] = rows[1]["idx"]
    indices, by_idx, index = prepared(rows)
    if kind == "lookup_copy":
        by_idx = copy.deepcopy(by_idx)
        index = whole._plain_candidate_scan_index(
            rows, indices, by_idx, whole._plain_row_primitive_vectors(rows))
    assert index is None


@pytest.mark.parametrize("policy", ["legacy_compatible", "strict"])
@pytest.mark.parametrize("bounds", [False, True])
@pytest.mark.parametrize("nine", [False, True])
def test_entire_candidate_graph_and_diagnostics_match_slow_path(
    monkeypatch, policy, bounds, nine,
):
    randomizer = random.Random(69023)
    points = [0.0]
    for position in range(37):
        points.append(points[-1] + (1 if position % 2 == 0 else -1)
                      * randomizer.uniform(0.3, 8.0))
    rows = whole.normalize_source(rows_from_points(points, wick=1e-11))
    arguments = {"endpoint_policy": policy, "use_nine_shortcut": nine}
    if bounds:
        arguments.update(_start_offsets=[0, 1, 4, 9, 20],
                         _end_limits={0: 12, 1: 20, 4: 24, 9: 30, 20: 36})
    expected = whole.build_candidates(rows, **arguments)
    monkeypatch.setattr(whole, "_plain_candidate_scan_index", lambda *args: None)
    monkeypatch.setattr(whole, "_plain_one_sided_owner_extremes", lambda *args: None)
    monkeypatch.setattr(whole, "_plain_one_sided_source_contract_index", lambda *args: None)
    actual = whole.build_candidates(rows, **arguments)
    assert actual == expected


def test_prepared_candidate_preserves_bounds_and_mapping_identity():
    rows = rows_from_points([0.0, 3.0, 1.0, 4.0])
    indices, by_idx, index = prepared(rows)
    for start, count in [(-1, 3), (0, 1), (0, 2), (0, 4), (1, 3), (2, 5)]:
        assert _legal_simple_walk_candidate(
            {"center_id": -1}, indices, by_idx, start, count,
            _prepared_geometry=(index, 0.0, 4.0),
        ) == _legal_simple_walk_candidate(
            {"center_id": -1}, indices, by_idx, start, count,
        )
    copied_mapping = copy.deepcopy(by_idx)
    assert _legal_simple_walk_candidate(
        {"center_id": -1}, indices, copied_mapping, 0, 3,
        _prepared_geometry=(index, 0.0, 4.0),
    ) == _legal_simple_walk_candidate(
        {"center_id": -1}, indices, copied_mapping, 0, 3,
    )


@pytest.mark.parametrize("defect", ["none", "unconfirmed", "missing_time",
    "reverse_time", "undeclared_source", "missing_source", "index_gap",
    "price_gap", "outside_range_defects"])
def test_one_sided_source_proof_matches_every_original_fact(defect):
    rows = rows_from_points([0.0, 9.0, 3.0, 8.0, 2.0, 7.0,
                             1.0, 6.0, -1.0, 5.0, -2.0, 4.0])
    if defect == "unconfirmed":
        rows[3]["is_sure"] = False
    elif defect == "missing_time":
        del rows[3]["t2"]
    elif defect == "reverse_time":
        rows[3]["t1"], rows[3]["t2"] = rows[3]["t2"], rows[3]["t1"]
    elif defect == "undeclared_source":
        rows[3]["_v60_observation_explicit_source_fields"] = ["idx", "p1", "p2"]
    elif defect == "missing_source":
        rows[3]["_v65_failed_breakout_missing_source_fields"] = ["t1"]
    elif defect == "index_gap":
        rows[3]["idx"] += 100
    elif defect == "price_gap":
        rows[3]["p1"] += 1e-8
    elif defect == "outside_range_defects":
        rows[0]["is_sure"] = False
        rows[-1]["t2"] = ""
    vectors = whole._plain_row_primitive_vectors(rows)
    index = whole._plain_one_sided_source_contract_index(rows, vectors)
    assert index is not None
    lookup = {row["idx"]: row for row in rows}
    for start in range(len(rows)):
        for count in range(5, len(rows) - start + 1, 2):
            end = start + count - 1
            chunk = rows[start:end + 1]
            candidate = {
                "start_offset": start, "end_offset": end,
                "direction": chunk[0]["direction"],
                "segment_indices": [row["idx"] for row in chunk],
            }
            reference = whole._single_center_one_sided_directional_endpoint_facts(
                rows, candidate, segment_by_idx=lookup,
            )
            accelerated = whole._single_center_one_sided_directional_endpoint_facts(
                rows, candidate, segment_by_idx=lookup,
                _source_geometry=(index,
                    min(row["low"] for row in chunk),
                    max(row["high"] for row in chunk),
                    min(min(row["p1"], row["p2"]) for row in chunk),
                    max(max(row["p1"], row["p2"]) for row in chunk)),
            )
            assert accelerated == reference


def test_source_contract_index_is_bound_to_original_domain():
    rows = rows_from_points([0.0, 8.0, 3.0, 9.0, 2.0, 7.0])
    index = whole._plain_one_sided_source_contract_index(
        rows, whole._plain_row_primitive_vectors(rows))
    changed = copy.deepcopy(rows)
    changed[2]["is_sure"] = False
    candidate = {"start_offset": 0, "end_offset": 4,
        "direction": "up", "segment_indices": [row["idx"] for row in changed]}
    assert whole._single_center_one_sided_directional_endpoint_facts(
        changed, candidate, _source_geometry=(index, 0.0, 9.0, 0.0, 9.0),
    ) == whole._single_center_one_sided_directional_endpoint_facts(changed, candidate)
