"""Private native-prefix graph reuse preserves every public candidate field."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from chan_recursive_engine.pipeline import confirmed_reverse_bsp_boundary as boundary
from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline.classifier_candidate_graph_cache import (
    classifier_candidate_graph_cache_active,
)
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext


def source():
    points = (0, 10, 5, 12, 8, 20, 16, 22, 18, 24, 13, 18, 10, 14, 7, 11)
    origin = datetime(2025, 1, 1)
    return whole.normalize_source([
        {"idx": i + 1, "p1": first, "p2": last,
         "low": min(first, last), "high": max(first, last),
         "dir": "UP" if last > first else "DOWN", "is_sure": True,
         "t1": str(origin + timedelta(minutes=i)),
         "t2": str(origin + timedelta(minutes=i + 1))}
        for i, (first, last) in enumerate(zip(points, points[1:]))
    ])


def arguments(rows):
    context = L0ThirdBspContext(rows, protect_origin_prefix=True)
    by_idx = {r["idx"]: r for r in rows}
    proof = whole._new_v28_endpoint_proof_cache(
        rows, third_bsp_context=context, segment_by_idx=by_idx,
    )
    return {"endpoint_policy": "legacy_compatible", "third_bsp_context": context,
            "apply_third_bsp_gate": True, "_segment_by_idx": by_idx,
            "_v28_proof_cache": proof}


@contextmanager
def native_prefix_cache():
    cache = boundary.PrefixReplayGraphCache()
    anchor_token = boundary._PREFIX_ANCHOR.set(())
    cache_token = boundary._PREFIX_GRAPH_CACHE.set(cache)
    try:
        yield cache
    finally:
        boundary._PREFIX_GRAPH_CACHE.reset(cache_token)
        boundary._PREFIX_ANCHOR.reset(anchor_token)
        cache.clear()


@pytest.mark.parametrize("raw_first", [False, True])
def test_raw_and_gated_graphs_share_only_one_scan_and_are_identical(raw_first):
    rows = source()
    expected_raw = whole._native_build_classifier_candidates(
        whole.build_candidates, rows, **arguments(rows), _apply_reverse_origin_gate=False,
    )
    expected_gated = whole._native_build_classifier_candidates(
        whole.build_candidates, rows, **arguments(rows),
    )
    args = arguments(rows)
    with native_prefix_cache() as cache:
        assert not classifier_candidate_graph_cache_active()
        order = (False, True) if raw_first else (True, False)
        for gated in order:
            actual = whole.build_classifier_candidates(
                whole.build_candidates, rows, **args, _apply_reverse_origin_gate=gated,
            )
            assert actual == (expected_gated if gated else expected_raw)
        assert cache.stats["stores"] == 1
        assert cache.stats["hits"] == 1
        assert not classifier_candidate_graph_cache_active()


def test_returned_graph_or_diagnostic_mutation_cannot_poison_raw():
    rows = source()
    args = arguments(rows)
    with native_prefix_cache() as cache:
        baseline = whole.build_classifier_candidates(
            whole.build_candidates, rows, **args, _apply_reverse_origin_gate=False,
        )
        expected = deepcopy(baseline)
        baseline[0].clear()
        baseline[1].clear()
        gated = whole.build_classifier_candidates(whole.build_candidates, rows, **args)
        gated[0].clear()
        gated[1].clear()
        restored = whole.build_classifier_candidates(
            whole.build_candidates, rows, **args, _apply_reverse_origin_gate=False,
        )
        assert restored == expected
        assert cache.stats["hits"] == 2


@pytest.mark.parametrize("change", ["domain", "time", "envelope", "confirmation", "provenance", "one_sided"])
def test_every_changed_source_or_policy_gets_a_fresh_graph(change):
    rows = source()
    with native_prefix_cache() as cache:
        whole.build_classifier_candidates(whole.build_candidates, rows, **arguments(rows))
        changed = deepcopy(rows)
        if change == "domain":
            changed = changed[2:]
        elif change == "time":
            changed[1]["t1"] += "Z"
        elif change == "envelope":
            changed[1]["high"] += 0.25
        elif change == "confirmation":
            changed[-1]["is_sure"] = False
        elif change == "provenance":
            changed[1]["source_root_l0_segment_indices"] = [100, 101]
        token = boundary._PREFIX_ALLOW_SINGLE_CENTER_ONE_SIDED_ENDPOINT.set(
            False if change == "one_sided" else None,
        )
        try:
            kwargs = arguments(changed)
            expected = whole._native_build_classifier_candidates(
                whole.build_candidates, changed, **arguments(changed),
            )
            actual = whole.build_classifier_candidates(whole.build_candidates, changed, **kwargs)
        finally:
            boundary._PREFIX_ALLOW_SINGLE_CENTER_ONE_SIDED_ENDPOINT.reset(token)
        assert actual == expected
        assert cache.stats["stores"] == 2


def test_bounded_call_and_mismatched_proof_binding_use_native_path():
    rows = source()
    with native_prefix_cache() as cache:
        actual = whole.build_classifier_candidates(
            whole.build_candidates, rows, **arguments(rows), _start_offsets=[0],
        )
        expected = whole._native_build_classifier_candidates(
            whole.build_candidates, rows, **arguments(rows), _start_offsets=[0],
        )
        assert actual == expected
        kwargs = arguments(rows)
        kwargs["_v28_proof_cache"] = arguments(rows)["_v28_proof_cache"]
        actual = whole.build_classifier_candidates(whole.build_candidates, rows, **kwargs)
        expected = whole._native_build_classifier_candidates(whole.build_candidates, rows, **kwargs)
        assert actual == expected
        assert cache.stats["stores"] == 0


def _ordered_value(value):
    """Compare container types and insertion order as well as every value."""
    if isinstance(value, dict):
        return (dict, tuple((_ordered_value(k), _ordered_value(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return (type(value), tuple(_ordered_value(item) for item in value))
    return (type(value), value)


@pytest.mark.parametrize("reordered", ["qualified", "strict", "raw"])
def test_completion_cache_preserves_original_graph_mapping_order(reordered):
    rows = source()
    args = arguments(rows)
    graph = whole._native_build_classifier_candidates(
        whole.build_candidates, rows, **args, _apply_reverse_origin_gate=False,
    )[0]
    call_args = {
        "third_bsp_context": args["third_bsp_context"],
        "segment_by_idx": args["_segment_by_idx"],
        "proof_cache": args["_v28_proof_cache"],
        "strict_confirmation_graph": deepcopy(graph),
        "raw_structure_graph": deepcopy(graph),
    }
    with native_prefix_cache() as cache:
        whole._cached_v27_completed_candidate_graph(
            rows, graph, cache_allowed=False, cache_stage="first", **call_args,
        )
        qualified = deepcopy(graph)
        if reordered == "qualified":
            qualified = dict(reversed(list(qualified.items())))
        else:
            key = "strict_confirmation_graph" if reordered == "strict" else "raw_structure_graph"
            call_args[key] = dict(reversed(list(call_args[key].items())))
        expected_sink, actual_sink = {}, {}
        expected = whole._v27_completed_candidate_graph(
            rows, qualified, **call_args, member_overlap_boundary_sink=expected_sink,
        )
        actual = whole._cached_v27_completed_candidate_graph(
            rows, qualified, cache_allowed=False, cache_stage="second", **call_args,
            member_overlap_boundary_sink=actual_sink,
        )
        assert _ordered_value(actual) == _ordered_value(expected)
        assert _ordered_value(actual_sink) == _ordered_value(expected_sink)
        assert cache.stats["hits"] == 0
        assert cache.stats["stores"] == 2


def test_shifted_raw_graph_mutation_cannot_change_retained_full_domain():
    rows = source()
    raw = whole._native_build_classifier_candidates(
        whole.build_candidates, rows, **arguments(rows), _apply_reverse_origin_gate=False,
    )[0]
    expected = deepcopy(raw)
    first = whole._slice_shifted_raw_candidates(raw, 1)
    candidate = next(options[0] for options in first.values() if options)
    candidate["segment_indices"][0] = -999
    candidate["injected"] = [False]
    first.clear()
    assert _ordered_value(raw) == _ordered_value(expected)
    assert _ordered_value(whole._slice_shifted_raw_candidates(raw, 1)) == _ordered_value(
        whole._slice_shifted_raw_candidates(expected, 1)
    )
