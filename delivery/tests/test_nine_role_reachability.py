"""Source-local suffix dynamic programming preserves the original role graph."""
from __future__ import annotations

from copy import deepcopy
import random

import pytest

from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline import nine_role_reachability as reachability
from chan_recursive_engine.pipeline import search_runtime


def _rows(count=220, seed=7011):
    rng = random.Random(seed)
    price = 100.0
    rows = []
    for i in range(count):
        target = price + (1 if i % 2 == 0 else -1) * rng.choice((0.1, 0.5, 1.0, 2.0, 10.0))
        rows.append(dict(
            idx=i + 1, p1=price, p2=target, low=min(price, target), high=max(price, target),
            direction="up" if target > price else "down", is_sure=True,
            t1=str(i), t2=str(i + 1),
        ))
        price = target
    return rows


def _uncached(rows, bridge):
    reference = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=bridge)
    reference._reachable_clean_role_chain = reference._reachable_clean_role_chain_uncached
    return reference


@pytest.mark.parametrize("bridge", [False, True])
@pytest.mark.parametrize("mirror", [False, True])
def test_same_end_suffixes_match_original_in_arbitrary_entry_order(bridge, mirror):
    rows = _rows()
    if mirror:
        for row in rows:
            row.update(p1=-row["p1"], p2=-row["p2"], low=-row["high"], high=-row["low"],
                       direction="down" if row["direction"] == "up" else "up")
    original = deepcopy(rows)
    fast = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=bridge)
    reference = _uncached(rows, bridge)
    windows = [(start, end) for end in range(65, len(rows), 7) for start in range(0, end - 8, 5)]
    random.Random(70).shuffle(windows)
    for start, end in windows + windows[::-1]:
        assert fast.has_nine_clean_role_interpretation(start, end) == reference.has_nine_clean_role_interpretation(start, end)
    assert fast._nine_role_reachability.stats["nodes_reused"] > 0
    assert rows == original


def test_repeat_query_does_not_recompute_suffix_nodes():
    fast = whole.V9NineRoleFeasibilityIndex(_rows(), allow_failed_breakout_return=True)
    expected = fast.has_nine_clean_role_interpretation(0, 190)
    memo = fast._nine_role_reachability
    before = memo.stats["nodes_computed"]
    assert before > 0
    for _ in range(10):
        assert fast.has_nine_clean_role_interpretation(0, 190) is expected
    assert memo.stats["nodes_computed"] == before
    assert memo.stats["nodes_reused"] > 0


def test_future_rows_and_different_owners_cannot_change_old_frontiers():
    rows = _rows()
    full = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=True)
    # Visit later ends first, then verify smaller historical windows against
    # independent indexes that cannot see the appended physical source.
    full.has_nine_clean_role_interpretation(0, len(rows) - 1)
    for end in (180, 120, 90, 170):
        prefix = _uncached(rows[:end + 1], True)
        for start in (0, 1, 4, 9, 17):
            assert full.has_nine_clean_role_interpretation(start, end) == prefix.has_nine_clean_role_interpretation(start, end)
    other = whole.V9NineRoleFeasibilityIndex(_rows(seed=7012), allow_failed_breakout_return=True)
    other.has_nine_clean_role_interpretation(0, 190)
    assert other._nine_role_reachability is not full._nine_role_reachability


def test_evicted_suffix_states_are_recomputed_without_changing_decisions(monkeypatch):
    monkeypatch.setattr(reachability, "_MAX_BYTES", 128)
    rows = _rows()
    fast = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=True)
    reference = _uncached(rows, True)
    windows = [(start, end) for end in range(90, 220, 7) for start in (0, 1, 5, 12)]
    for start, end in windows + windows[::-1]:
        assert fast.has_nine_clean_role_interpretation(start, end) == reference.has_nine_clean_role_interpretation(start, end)
        assert fast._nine_role_reachability.bytes <= 128
    assert fast._nine_role_reachability.stats["evictions"] > 0


def test_modified_predicate_keeps_its_original_exception(monkeypatch):
    fast = whole.V9NineRoleFeasibilityIndex(_rows(), allow_failed_breakout_return=True)
    fast.has_nine_clean_role_interpretation(0, 190)

    def fails(*args):
        raise RuntimeError("native predicate failure")

    monkeypatch.setattr(fast, "_candidate_member_end", fails)
    with pytest.raises(RuntimeError, match="native predicate failure"):
        fast.has_nine_clean_role_interpretation(0, 190)


def test_budgeted_queries_bypass_the_new_suffix_memo(monkeypatch):
    rows = _rows()
    reference = _uncached(rows, True)
    expected = reference.has_nine_clean_role_interpretation(0, 190)
    fast = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=True)
    monkeypatch.setattr(search_runtime, "current_search_runtime", lambda: object())
    assert fast.has_nine_clean_role_interpretation(0, 190) is expected
    assert not hasattr(fast, "_nine_role_reachability")


def test_full_candidate_payload_and_diagnostics_match_original_graph(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    rows = _rows(365)
    kwargs = dict(endpoint_policy="legacy_compatible", apply_third_bsp_gate=False,
                  _apply_reverse_origin_gate=False)
    actual = whole.build_candidates(rows, **kwargs)
    monkeypatch.setattr(whole.V9NineRoleFeasibilityIndex, "_reachable_clean_role_chain",
                        whole.V9NineRoleFeasibilityIndex._reachable_clean_role_chain_uncached)
    assert actual == whole.build_candidates(rows, **kwargs)
