"""Prefix graph reuse must not grant broader scope or leak across decisions."""
from __future__ import annotations

import marshal
import weakref

import pytest

from chan_recursive_engine.pipeline import confirmed_reverse_bsp_boundary as boundary
from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline.classifier_candidate_graph_cache import (
    classifier_candidate_graph_cache_active,
    use_classifier_candidate_graph_cache,
)
from chan_recursive_engine.pipeline.search_runtime import run_in_isolated_search_scope


@pytest.mark.parametrize("anchor,cold,fixed", [((), True, False), ((1, 3), True, True), ((), False, True)])
def test_each_native_prefix_owns_a_fresh_cache_without_changing_business_arguments(monkeypatch, anchor, cold, fixed):
    owners = []

    def classify(rows, **kwargs):
        assert kwargs == {
            "base_level": "L1", "endpoint_policy": "legacy_compatible",
            "fixed_classification_head": fixed,
            "_allow_cold_short_pending_initialization": False,
            "_emit_completion_frontier": False,
            "_honor_completion_selection_prefix": False,
        }
        cache = boundary.prefix_replay_graph_cache()
        assert cache is not None
        assert cache.get(b"same-input") is None
        cache.put(b"same-input", {"rows": rows})
        owners.append(cache)
        return {"final_units": [{"rows": rows}]}

    monkeypatch.setattr(whole, "classify_l0_whole_priority", classify)
    rows = [{"idx": 1}]
    assert boundary.prefix_replay_graph_cache() is None
    first = boundary._selected_at_event(rows, "L1", anchor, cold)
    assert boundary._selected_at_event(rows, "L1", anchor, cold) == first
    assert owners[0] is not owners[1]
    assert all(not owner.entries and owner.bytes == 0 for owner in owners)
    assert boundary.prefix_replay_graph_cache() is None


def test_isolated_prefix_does_not_inherit_producer_cache_or_activate_a_generic_cache(monkeypatch):
    def classify(rows, **kwargs):
        assert boundary.prefix_replay_graph_cache() is not None
        assert not classifier_candidate_graph_cache_active()
        return {"final_units": []}

    monkeypatch.setattr(whole, "classify_l0_whole_priority", classify)
    with use_classifier_candidate_graph_cache(binding="outer-producer"):
        assert classifier_candidate_graph_cache_active()
        assert run_in_isolated_search_scope(
            "isolated-prefix", boundary._selected_at_event, [{"idx": 1}], "L0", (), True,
        ) == []
        assert classifier_candidate_graph_cache_active()


def test_nested_prefix_exception_restores_outer_owner_and_anchor(monkeypatch):
    owners = []

    def classify(rows, **kwargs):
        owner = boundary.prefix_replay_graph_cache()
        owners.append(owner)
        if len(owners) == 1:
            owner.put(b"outer", [1])
            with pytest.raises(RuntimeError, match="native failed"):
                boundary._selected_at_event(rows, "L0", (1, 3), True)
            assert boundary.prefix_replay_graph_cache() is owner
            assert owner.get(b"outer") == [1]
            assert boundary._PREFIX_ANCHOR.get() == ()
            return {"final_units": []}
        owner.put(b"inner", [2])
        raise RuntimeError("native failed")

    monkeypatch.setattr(whole, "classify_l0_whole_priority", classify)
    assert boundary._selected_at_event([{"idx": 1}], "L0", (), True) == []
    assert owners[0] is not owners[1]
    assert all(not owner.entries for owner in owners)
    assert boundary.prefix_replay_graph_cache() is None
    assert boundary._PREFIX_ANCHOR.get() is None


def test_budgeted_prefix_has_no_graph_cache(monkeypatch):
    monkeypatch.setattr(boundary, "current_search_runtime", lambda: object())

    def classify(rows, **kwargs):
        assert boundary.prefix_replay_graph_cache() is None
        assert kwargs["_emit_completion_frontier"] is False
        return {"final_units": []}

    monkeypatch.setattr(whole, "classify_l0_whole_priority", classify)
    assert boundary._selected_at_event([{"idx": 1}], "L0", (), True) == []
    assert boundary._PREFIX_GRAPH_CACHE.get() is None


def test_cached_graphs_are_detached_and_typed_keys_are_not_coalesced():
    cache = boundary.PrefixReplayGraphCache()
    values = [[True], [1], [1.0], [0.0], [-0.0], (1,)]
    for index, key_value in enumerate(values):
        value = {"candidate": [{"position": index}]}
        assert cache.put(marshal.dumps(key_value, 2), value)
        value["candidate"][0]["position"] = -1
    for index, key_value in enumerate(values):
        key = marshal.dumps(key_value, 2)
        fetched = cache.get(key)
        assert fetched == {"candidate": [{"position": index}]}
        fetched["candidate"][0]["position"] = -2
        assert cache.get(key) == {"candidate": [{"position": index}]}


def test_entry_and_combined_key_value_byte_bounds(monkeypatch):
    cache = boundary.PrefixReplayGraphCache()
    monkeypatch.setattr(boundary, "_PREFIX_GRAPH_CACHE_MAX_ENTRIES", 2)
    monkeypatch.setattr(boundary, "_PREFIX_GRAPH_CACHE_MAX_BYTES", 100)
    assert cache.put(b"a", [1])
    assert cache.put(b"b", [2])
    assert cache.get(b"a") == [1]
    assert cache.put(b"c", [3])
    assert cache.get(b"b") is None
    assert cache.get(b"a") == [1]
    assert cache.get(b"c") == [3]
    assert not cache.put(b"x" * 100, [4])
    assert cache.bytes == sum(len(key) + len(value) for key, value in cache.entries.items())
    assert cache.bytes <= 100
    assert cache.stats["evictions"] == 1
    assert cache.stats["oversized"] == 1


def test_unsupported_values_bypass_without_replacing_a_valid_entry():
    cache = boundary.PrefixReplayGraphCache()
    assert cache.put(b"value", {"ordinary": True})
    assert not cache.put(b"value", object())
    assert cache.get(b"value") == {"ordinary": True}
    assert cache.get(["unhashable"]) is None
    assert not cache.put(["unhashable"], {})


def test_callable_identity_is_retained_until_scope_cleanup():
    cache = boundary.PrefixReplayGraphCache()

    def terminal_allowed(start):
        return start > 0

    reference = weakref.ref(terminal_allowed)
    identity = cache.retain_identity(terminal_allowed)
    assert identity == id(terminal_allowed)
    assert cache.retain_identity(terminal_allowed) == identity
    del terminal_allowed
    assert reference() is not None
    cache.clear()
    assert reference() is None
