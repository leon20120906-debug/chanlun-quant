"""The native prefix result is independent of local offsets and eligibility."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from chan_recursive_engine.pipeline import confirmed_reverse_bsp_boundary as boundary
from chan_recursive_engine.pipeline.classifier_candidate_graph_cache import (
    classifier_bsp_prefix_matches, use_classifier_candidate_graph_cache,
)
from chan_recursive_engine.pipeline.native_prefix_selection_memo import NativePrefixSelectionMemo
from .test_confirmed_reverse_bsp_boundary import _classify, _rows, _unit


@pytest.fixture(autouse=True)
def _rules(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


def _case():
    rows = _rows()
    selected = _unit(_classify(rows[:15]), 1, 13)
    candidates = {0: [{"end_offset": 12, "third_bsp_events": selected["third_bsp_events"]}]}
    return rows, candidates


def _call(rows, candidates, start=0, **options):
    return boundary.confirmed_reverse_bsp_cuts(
        rows, candidates, window_start=start, level="L0", cold_scope=True,
        has_physical_suffix=False, **options,
    )


def test_same_native_prefix_reused_after_local_coordinate_shift():
    rows, candidates = _case()
    before = dict(rows[0], idx=0)
    shifted = {1: [dict(candidates[0][0], end_offset=13)]}
    with use_classifier_candidate_graph_cache(binding="offset-test"):
        assert _call(rows, candidates) == ((0, 13),)
        memo = classifier_bsp_prefix_matches()[boundary._NATIVE_SELECTION_MEMO_KEY]
        assert memo.stores == 1
        assert _call([before, *rows], shifted, start=1) == ((1, 14),)
        assert memo.stores == 1 and memo.hits == 1


def test_nested_v70_memo_does_not_hide_same_outcome_native_facts():
    rows, candidates = _case()
    before = dict(rows[0], idx=0)
    shifted = {1: [dict(candidates[0][0], end_offset=13)]}
    with use_classifier_candidate_graph_cache(binding="nested-v70-test"):
        with boundary.use_v70_bsp_prefix_memo({}):
            assert _call(rows, candidates) == ((0, 13),)
        cache = classifier_bsp_prefix_matches()[boundary._NATIVE_SELECTION_MEMO_KEY]
        with boundary.use_v70_bsp_prefix_memo({}):
            assert _call([before, *rows], shifted, start=1) == ((1, 14),)
        assert cache.stores == 1 and cache.hits == 1


def test_current_eligible_events_are_rechecked_even_after_native_hit():
    rows, candidates = _case()
    wrong = deepcopy(candidates)
    for event in wrong[0][0]["third_bsp_events"]:
        event["center_zd"] += 0.01
    with use_classifier_candidate_graph_cache(binding="eligible-test"):
        assert _call(rows, candidates) == ((0, 13),)
        assert _call(rows, wrong) == ()
        memo = classifier_bsp_prefix_matches()[boundary._NATIVE_SELECTION_MEMO_KEY]
        assert memo.stores == 1 and memo.hits == 1


def test_modified_source_cannot_borrow_a_previous_prefix_fact():
    rows, candidates = _case()
    with use_classifier_candidate_graph_cache(binding="changed-source-test"):
        assert _call(rows, candidates) == ((0, 13),)
        assert _call(_rows(touch=True), candidates) == ()
        memo = classifier_bsp_prefix_matches()[boundary._NATIVE_SELECTION_MEMO_KEY]
        assert memo.stores == 2 and memo.hits == 0


def test_native_callback_replacement_keeps_original_path(monkeypatch):
    rows, candidates = _case()
    native = boundary._selected_at_event
    calls = []

    def counted(*args):
        calls.append(1)
        return native(*args)

    monkeypatch.setattr(boundary, "_selected_at_event", counted)
    with use_classifier_candidate_graph_cache(binding="native-test"):
        assert _call(rows, candidates) == ((0, 13),)
        shifted = {1: [dict(candidates[0][0], end_offset=13)]}
        assert _call([dict(rows[0], idx=0), *rows], shifted, start=1) == ((1, 14),)
        assert len(calls) == 2
        assert boundary._NATIVE_SELECTION_MEMO_KEY not in classifier_bsp_prefix_matches()


def test_native_solver_replacement_keeps_original_path(monkeypatch):
    from chan_recursive_engine.pipeline import l0_whole_priority as classifier

    rows, candidates = _case()
    native = classifier._solve_whole_priority_rows
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return native(*args, **kwargs)

    monkeypatch.setattr(classifier, "_solve_whole_priority_rows", counted)
    with use_classifier_candidate_graph_cache(binding="native-solver-test"):
        assert _call(rows, candidates) == ((0, 13),)
        shifted = {1: [dict(candidates[0][0], end_offset=13)]}
        assert _call([dict(rows[0], idx=0), *rows], shifted, start=1) == ((1, 14),)
        assert len(calls) == 2
        assert boundary._NATIVE_SELECTION_MEMO_KEY not in classifier_bsp_prefix_matches()


def test_nested_source_types_are_part_of_the_native_input():
    rows, candidates = _case()
    rows[3]["source_metadata"] = {"checked": 1}
    changed = deepcopy(rows)
    changed[3]["source_metadata"]["checked"] = 1.0
    with use_classifier_candidate_graph_cache(binding="typed-source-test"):
        assert _call(rows, candidates) == ((0, 13),)
        assert _call(changed, candidates) == ((0, 13),)
        memo = classifier_bsp_prefix_matches()[boundary._NATIVE_SELECTION_MEMO_KEY]
        assert memo.stores == 2 and memo.hits == 0


def test_cloned_audit_store_has_independent_mutable_state():
    source_store = {}
    cache = NativePrefixSelectionMemo(source_store)
    signature = (object(),)
    owner = object()
    cache.bind(owner, signature)
    cache.put(("a",), (True, ((1, 13, ()),)))
    copied_store = dict(source_store)
    copied = cache.copy_for_store(copied_store)
    assert copied.get(("a",)) == cache.get(("a",))
    copied.put(("b",), (False, ()))
    copied.bind(object(), signature)
    assert cache.get(("a",)) is not None
    assert cache.get(("b",)) is None
    assert copied.entries is not cache.entries


def test_real_audit_context_does_not_borrow_or_mutate_producer_facts():
    from chan_recursive_engine.pipeline.final_walk_audit import (
        independent_bsp_prefix_matches, use_independent_audit_replay_cache,
        run_in_fresh_context_with_independent_audit_replay_cache,
    )

    rows, candidates = _case()
    shifted = {1: [dict(candidates[0][0], end_offset=13)]}
    shifted_rows = [dict(rows[0], idx=0), *rows]
    with use_classifier_candidate_graph_cache(binding="producer-auditor-test"):
        assert _call(rows, candidates) == ((0, 13),)
        producer = classifier_bsp_prefix_matches()[boundary._NATIVE_SELECTION_MEMO_KEY]
        with use_independent_audit_replay_cache(binding="independent-test"):
            assert _call(rows, candidates, independent_replay=True) == ((0, 13),)
            auditor = independent_bsp_prefix_matches()[boundary._NATIVE_SELECTION_MEMO_KEY]
            assert auditor is not producer
            assert auditor.stores == 1 and auditor.hits == 0

            def in_fresh_scope():
                assert _call(shifted_rows, shifted, start=1, independent_replay=True) == ((1, 14),)
                inner = independent_bsp_prefix_matches()[boundary._NATIVE_SELECTION_MEMO_KEY]
                assert inner is not auditor
                assert inner.store_owner is independent_bsp_prefix_matches()
                assert inner.hits == 1

            run_in_fresh_context_with_independent_audit_replay_cache(in_fresh_scope)
            assert auditor.stores == 1 and auditor.hits == 0
        assert producer.stores == 1 and producer.hits == 0


def test_frozen_mode_never_uses_native_selection_cache():
    from chan_recursive_engine.pipeline.v70_incremental_prefix import use_v70_prefix_context

    owner = SimpleNamespace(policy="legacy_compatible", allow_single_center_one_sided=True)
    store = {}
    with use_v70_prefix_context(owner, use_frozen_completions=False):
        memo = boundary._native_prefix_selection_cache(store, None, level="L0", one_sided=True)
        assert memo is not None
        memo.put(("test",), (True, ()))
    with use_v70_prefix_context(owner, use_frozen_completions=True):
        assert boundary._native_prefix_selection_cache(store, None, level="L0", one_sided=True) is None
    assert memo.get(("test",)) == (True, ())


def test_cache_eviction_and_owner_change_only_force_recomputation(monkeypatch):
    memo = NativePrefixSelectionMemo()
    monkeypatch.setattr(memo, "MAX_ENTRIES", 1)
    owner, signature = object(), (object(),)
    memo.bind(owner, signature)
    memo.put(("one",), (True, ()))
    memo.put(("two",), (False, ()))
    assert memo.get(("one",)) is None
    assert memo.get(("two",)) == (False, ())
    assert len(memo.entries) == 1 and memo.size <= memo.MAX_BYTES
    memo.bind(object(), signature)
    assert memo.get(("two",)) is None
