"""Same-frontier role reuse must preserve source-derived rebound decisions."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline import internal_rebound_boundary as rebound


class RecomputedGuard(rebound.InternalReboundBoundaryGuard):
    """Keep the original per-cut parser and hard-gate evaluation path."""

    def _role_memo_allowed(self) -> bool:
        return False


def _rows(prices):
    return [
        dict(idx=i + 1, p1=float(a), p2=float(b), low=float(min(a, b)),
             high=float(max(a, b)), direction="up" if b > a else "down",
             is_sure=True, t1=f"t{i:04}", t2=f"t{i + 1:04}")
        for i, (a, b) in enumerate(zip(prices, prices[1:]))
    ]


def _observe(guard, start, end, reverse_end):
    return guard.observation(
        {"start_offset": start, "end_offset": end},
        {"confirmation_channel": "immediate_strict_reverse",
         "reverse_structure_range": [guard.rows[end + 1]["idx"],
                                     guard.rows[reverse_end]["idx"]]},
    )


def _oscillation():
    return _rows([100, 110, 104, 108, 105, 109, 106, 111, 107, 112])


@pytest.mark.parametrize("mirror", [False, True])
def test_distinct_cuts_keep_independent_certificates_and_parse_main_once(monkeypatch, mirror):
    rows = _oscillation()
    if mirror:
        for row in rows:
            row.update(p1=-row["p1"], p2=-row["p2"],
                       low=-row["high"], high=-row["low"],
                       direction="down" if row["direction"] == "up" else "up")
    native = rebound._detect_complete_walk_internal_centers_v2
    calls = Counter()

    def counted(source, **kwargs):
        calls[(source[0]["idx"], source[-1]["idx"], bool(kwargs.get("_open_role_observation")))] += 1
        return native(source, **kwargs)

    monkeypatch.setattr(rebound, "_detect_complete_walk_internal_centers_v2", counted)
    cached = rebound.InternalReboundBoundaryGuard(rows)
    requests = [(0, 2, 5), (0, 2, 7), (0, 4, 7), (2, 4, 7)]
    actual = [_observe(cached, *args) for args in requests]
    cached_calls = dict(calls)
    assert all(value is not None for value in actual)
    assert cached_calls[(1, 9, True)] == 1
    # The same 6..8 reverse is parsed once although two main starts use it.
    assert cached_calls[(6, 8, False)] == 1
    calls.clear()
    recomputed = RecomputedGuard(rows)
    expected = [_observe(recomputed, *args) for args in requests]
    assert actual == expected
    assert calls[(1, 9, True)] == 3
    assert calls[(6, 8, False)] == 2
    assert actual[0]["main_candidate_range"] != actual[2]["main_candidate_range"]
    assert actual[0]["reverse_candidate_range"] != actual[1]["reverse_candidate_range"]


@pytest.mark.parametrize("case_name", ["aus", "eur_sep"])
def test_real_saved_source_cuts_match_per_cut_recomputation(case_name):
    cases = json.loads((Path(__file__).parent / "fixtures" /
                        "v70_earlier_extreme_real_cases.json").read_text(encoding="utf-8"))["cases"]
    rows = cases[case_name]
    before = deepcopy(rows)
    cached = rebound.InternalReboundBoundaryGuard(rows)
    recomputed = RecomputedGuard(rows)
    for start in range(len(rows) - 5):
        for end in range(start + 2, len(rows) - 3, 2):
            for reverse_end in range(end + 3, min(len(rows), end + 8), 2):
                assert _observe(cached, start, end, reverse_end) == _observe(
                    recomputed, start, end, reverse_end,
                ), (case_name, start, end, reverse_end)
    assert rows == before


@pytest.mark.parametrize("confirmed", [False, True])
def test_new_physical_or_confirmed_frontier_cannot_reuse_previous_main_roles(confirmed):
    rows = _oscillation()
    old = rebound.InternalReboundBoundaryGuard(rows)
    accepted = _observe(old, 0, 2, 5)
    assert accepted is not None
    future = _rows([112, 90])[0]
    future.update(idx=10, t1=rows[-1]["t2"], t2="t0010", is_sure=confirmed)
    physical = rows + [future]
    current = physical if confirmed else rows
    new = rebound.InternalReboundBoundaryGuard(current, physical_rows=physical)
    recomputed = RecomputedGuard(current, physical_rows=physical)
    assert _observe(new, 0, 2, 5) == _observe(recomputed, 0, 2, 5) is None
    assert _observe(old, 0, 2, 5) == accepted
    assert new._main_role_cache is not old._main_role_cache


def test_observation_mutation_does_not_poison_another_cut():
    rows = _oscillation()
    guard = rebound.InternalReboundBoundaryGuard(rows)
    first = _observe(guard, 0, 2, 5)
    assert first is not None
    first["joint_centers"][0]["members"].clear()
    first["reverse_role_assignment"][0]["role"] = "invalid"
    actual = _observe(guard, 0, 4, 7)
    expected = _observe(RecomputedGuard(rows), 0, 4, 7)
    assert actual == expected
