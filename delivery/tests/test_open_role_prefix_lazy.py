"""Regression tests for bounded member preparation and same-source suffix reuse."""
from __future__ import annotations

from copy import deepcopy
import random

import pytest

from chan_recursive_engine.pipeline import l0_role_prefix as role
from chan_recursive_engine.pipeline.internal_rebound_boundary import InternalReboundBoundaryGuard


def _rows(count=81):
    return [dict(idx=i + 1, p1=float(i % 2), p2=float(1 - i % 2),
                 low=0.0, high=1.0, is_sure=True,
                 direction="up" if i % 2 == 0 else "down",
                 t1=f"t{i:06}", t2=f"t{i + 1:06}") for i in range(count)]


def test_nine_index_does_not_materialize_unused_long_extension_chains(monkeypatch):
    calls = 0
    native = role.fixed_core_pair_envelope

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return native(*args, **kwargs)

    monkeypatch.setattr(role, "fixed_core_pair_envelope", counted)
    rows = _rows(501)
    index = role.V9OpenRolePrefixIndex(rows, preserve_non_extreme_front_members=True)
    assert calls <= 3 * len(rows)
    # Nine-member proof is already exact, while a later full query remains
    # capable of materializing every pair through the actual physical tail.
    assert index._nine_center(0, 10)
    chain = index._get_core_exts(1, "up")
    assert chain == tuple((end, 0.0, 1.0) for end in range(3, 501, 2))
    before = calls
    assert index._get_core_exts(1, "up") is chain
    assert calls == before


@pytest.mark.parametrize("preserve", [False, True])
@pytest.mark.parametrize("disjoint", [False, True])
def test_query_order_and_prior_full_extension_do_not_change_witnesses(preserve, disjoint):
    rows = _rows(55)
    options = dict(preserve_non_extreme_front_members=preserve,
                   require_disjoint_partial_core=disjoint)
    lazy = role.V9OpenRolePrefixIndex(rows, **options)
    eager = role.V9OpenRolePrefixIndex(rows, **options)
    for core in eager.cores:
        for direction in ("up", "down"):
            eager._get_core_exts(core, direction)
    ends = list(range(4, len(rows)))
    random.Random(69).shuffle(ends)
    for end in ends:
        assert lazy.witness(0, end) == eager.witness(0, end)
        assert lazy.witness(0, end) == role.V9OpenRolePrefixIndex(rows[:end+1], **options).witness()


def test_shared_rebound_index_matches_independent_suffixes_and_keeps_input():
    rng = random.Random(67)
    for trial in range(15):
        rows = _rows(45)
        price = 100.0
        for i, row in enumerate(rows):
            target = price + (1 if i % 2 == 0 else -1) * rng.choice([1.0, 2.0, 5.0, 9.0])
            row.update(p1=price, p2=target, low=min(price, target), high=max(price, target))
            price = target
        if trial % 3 == 0:
            rows[-3]["is_sure"] = False
        before = deepcopy(rows)
        guard = InternalReboundBoundaryGuard(rows)
        for start in reversed(range(len(rows))):
            expected = role.V9OpenRolePrefixIndex(rows[start:], preserve_non_extreme_front_members=True).witness()
            assert guard._open_role_suffix_is_legal(start, rows[start:]) == (expected is None)
        assert guard._open_role_index is not None
        assert rows == before


@pytest.mark.parametrize("bad", [None, float("nan"), 10**1000])
def test_unrelated_malformed_price_uses_original_suffix_path(bad):
    rows = _rows(20)
    rows[0]["low"] = bad
    guard = InternalReboundBoundaryGuard(rows)
    suffix = rows[3:]
    expected = role.V9OpenRolePrefixIndex(suffix, preserve_non_extreme_front_members=True).witness()
    assert guard._open_role_suffix_is_legal(3, suffix) == (expected is None)
    assert guard._open_role_index is None
