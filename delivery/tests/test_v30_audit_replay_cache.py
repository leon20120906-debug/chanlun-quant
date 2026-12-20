from __future__ import annotations

import hashlib
import json
import marshal
import pytest
from contextlib import nullcontext
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path

from chan_recursive_engine.diagnostics.endpoint_quality import diagnose_endpoint_quality
from chan_recursive_engine.pipeline import final_walk_audit as audit
from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline import same_level_delivery as delivery
from chan_recursive_engine.pipeline.v26_tail_scope import (
    geometry,
    retained_source_edge_matches,
    use_cold_full_initialization,
)


def _without_timings(value, path=()):
    if isinstance(value, dict):
        return {
            key: _without_timings(item, (*path, key))
            for key, item in value.items()
            if key not in {"timings_ms", "elapsed_ms"}
            and not (
                len(path) == 3
                and path[0] == "levels"
                and path[2] == "authoritative_chain_evidence"
                and key == "revision"
            )
            and (*path, key)
            not in {
                ("manifest", "analysis_chain_evidence_revisions"),
                ("manifest", "revision"),
                ("mt5_generation", "manifest_revision"),
                ("mt5_generation", "revision"),
            }
        }
    if isinstance(value, list):
        return [
            _without_timings(item, (*path, index))
            for index, item in enumerate(value)
        ]
    return value


def _audit_cache_digest(cache):
    payload = {
        "binding": cache["binding"],
        "ordered_graphs": list(cache["graphs"].items()),
    }
    return hashlib.sha256(marshal.dumps(payload, 2)).hexdigest()


def _legacy_double_candidate_build(
    replay_rows,
    *,
    endpoint_policy,
    third_bsp_context,
    segment_by_idx,
    proof_cache,
    allow_reverse_origin_gate,
    candidate_builder,
    reverse_origin_filter,
):
    del allow_reverse_origin_gate, reverse_origin_filter
    selection, _ = candidate_builder(
        replay_rows,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
        _segment_by_idx=segment_by_idx,
        _v28_proof_cache=proof_cache,
    )
    raw, _ = candidate_builder(
        replay_rows,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
        _apply_reverse_origin_gate=False,
        _segment_by_idx=segment_by_idx,
        _v28_proof_cache=proof_cache,
    )
    return selection, raw


def _legacy_double_qualification(
    replay_rows,
    raw_graph,
    q0_graph,
    *,
    retained_local_edges,
    third_bsp_context,
    segment_by_idx,
    proof_cache,
    qualifier,
):
    natural = qualifier(
        replay_rows,
        raw_graph,
        q0_graph,
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
        proof_cache=proof_cache,
    )
    qualified = qualifier(
        replay_rows,
        raw_graph,
        q0_graph,
        retained_complete_edges=retained_local_edges,
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
        proof_cache=proof_cache,
    )
    return natural, qualified


def test_scoped_replay_reuses_independent_graph_and_preserves_complete_bundle(monkeypatch):
    source = Path(__file__).parent / "fixtures" / "same_level_l1_minor_endpoint_regression.json"
    rows = json.loads(source.read_text(encoding="utf-8"))["segments"][:200]
    original = audit._compute_v27_completion_audit_replay
    calls = []

    def observe(*args, **kwargs):
        calls.append(kwargs["base_level"])
        return original(*args, **kwargs)

    monkeypatch.setattr(audit, "_compute_v27_completion_audit_replay", observe)
    context = delivery.use_independent_audit_replay_cache
    monkeypatch.setattr(delivery, "use_independent_audit_replay_cache", lambda **kwargs: nullcontext())
    uncached = delivery.build_authoritative_l0_to_l4_outcome(rows, symbol="CACHE_PARITY")
    uncached_calls = len(calls)
    calls.clear()
    monkeypatch.setattr(delivery, "use_independent_audit_replay_cache", context)
    cached = delivery.build_authoritative_l0_to_l4_outcome(rows, symbol="CACHE_PARITY")
    assert len(calls) < uncached_calls
    assert _without_timings(cached["bundle"]) == _without_timings(uncached["bundle"])
    assert audit._AUDIT_REPLAY_CACHE.get() is None

    with audit.use_independent_audit_replay_cache(binding="diagnostic-parity"):
        for entry in cached["report"]["levels"]:
            audit.audit_final_same_level_walks(entry["payload"])
        outer = audit._AUDIT_REPLAY_CACHE.get()
        outer_digest = _audit_cache_digest(outer)
        warm_call_count = len(calls)
        normal = diagnose_endpoint_quality(cached)
        assert len(calls) == warm_call_count
        assert _audit_cache_digest(outer) == outer_digest

        tampered = deepcopy(cached)
        completed = next(
            unit
            for entry in tampered["report"]["levels"]
            for unit in entry["payload"]["final_units"]
            if unit.get("completion_state") == "complete"
        )
        completed["completion_confirming_seg_idx"] = 999999
        rejected = diagnose_endpoint_quality(tampered)
        assert len(calls) == warm_call_count
        assert _audit_cache_digest(outer) == outer_digest
        assert (
            rejected["summary"]["hard_failure_record_count"]
            > normal["summary"]["hard_failure_record_count"]
        )

    payload = cached["report"]["levels"][0]["payload"]
    segments = payload["segments"]
    segment_by_idx = {int(row["idx"]): row for row in segments}

    def compute(policy, retained=()):
        return audit._compute_v27_completion_audit_replay(
            segments,
            replay_start_seg_idx=int(segments[0]["idx"]),
            replay_end_seg_idx=int(segments[-1]["idx"]),
            domain_start_seg_idx=int(segments[0]["idx"]),
            endpoint_policy=policy,
            third_bsp_context=audit.L0ThirdBspContext(
                segments, protect_origin_prefix=policy == "legacy_compatible"
            ),
            retained_source_edges=retained,
            base_level="L0",
            segment_by_idx=segment_by_idx,
            enforce_directional_head=False,
        )

    for policy in ("legacy_compatible", "strict"):
        candidate_calls = 0
        qualification_calls = 0
        original_build = whole.build_candidates
        original_qualify = whole._v30_three_seg_strict_successor_qualified_graph

        def counted_build(*args, **kwargs):
            nonlocal candidate_calls
            candidate_calls += 1
            return original_build(*args, **kwargs)

        def counted_qualify(*args, **kwargs):
            nonlocal qualification_calls
            qualification_calls += 1
            return original_qualify(*args, **kwargs)

        with monkeypatch.context() as optimized_context:
            optimized_context.setattr(whole, "build_candidates", counted_build)
            optimized_context.setattr(
                whole,
                "_v30_three_seg_strict_successor_qualified_graph",
                counted_qualify,
            )
            optimized = compute(policy)
        assert candidate_calls == 1
        assert qualification_calls == 1

        with monkeypatch.context() as legacy_context:
            legacy_context.setattr(
                audit,
                "_build_v27_audit_candidate_graphs",
                _legacy_double_candidate_build,
            )
            legacy_context.setattr(
                audit,
                "_build_v30_audit_qualified_graphs",
                _legacy_double_qualification,
            )
            legacy = compute(policy)
        assert optimized == legacy

    selection, _ = whole.build_candidates(
        segments,
        endpoint_policy="legacy_compatible",
        third_bsp_context=audit.L0ThirdBspContext(
            segments, protect_origin_prefix=True
        ),
        apply_third_bsp_gate=True,
        _segment_by_idx=segment_by_idx,
    )
    retained_candidate = next(
        candidate
        for start, options in selection.items()
        for candidate in options
        if int(candidate["end_offset"]) + 1 < len(segments)
        and str(segments[int(candidate["end_offset"]) + 1]["direction"])
        != str(candidate["direction"])
        and not any(
            row.get("is_sure") is False
            for row in segments[int(start) : int(candidate["end_offset"]) + 1]
        )
    )
    retained_rows = segments[
        int(retained_candidate["start_offset"]) :
        int(retained_candidate["end_offset"]) + 1
    ]
    retained_edge = {
        "start_seg_idx": int(retained_rows[0]["idx"]),
        "end_seg_idx": int(retained_rows[-1]["idx"]),
        "direction": str(retained_candidate["direction"]),
        "baseline_start_seg_idx": int(retained_rows[0]["idx"]),
        "baseline_end_seg_idx": int(retained_rows[-1]["idx"]),
        "source_root_l0_segment_indices": [
            int(row["idx"]) for row in retained_rows
        ],
        "baseline_geometry": list(
            geometry(
                {
                    "t1": retained_rows[0]["t1"],
                    "p1": retained_rows[0]["p1"],
                    "t2": retained_rows[-1]["t2"],
                    "p2": retained_rows[-1]["p2"],
                    "is_sure": True,
                }
            )
        ),
        "original_target_window_root_start": int(retained_rows[-1]["idx"]) + 1,
        "original_target_window_start_seg_idx": int(retained_rows[-1]["idx"]) + 1,
    }
    assert retained_source_edge_matches(segments, retained_edge, "L0")
    retained_qualification_calls = 0
    original_qualify = whole._v30_three_seg_strict_successor_qualified_graph

    def counted_retained_qualify(*args, **kwargs):
        nonlocal retained_qualification_calls
        retained_qualification_calls += 1
        return original_qualify(*args, **kwargs)

    with monkeypatch.context() as retained_context:
        retained_context.setattr(
            whole,
            "_v30_three_seg_strict_successor_qualified_graph",
            counted_retained_qualify,
        )
        compute("legacy_compatible", [retained_edge])
    assert retained_qualification_calls == 2


def test_replay_cache_binds_all_sources_policy_and_domain_and_expires(monkeypatch):
    rows = [{"idx": 1, "p1": 1.0, "p2": 2.0, "is_sure": True}]
    calls = []

    def compute(*args, **kwargs):
        calls.append(kwargs["base_level"])
        return {"serial": len(calls)}

    monkeypatch.setattr(audit, "_compute_v27_completion_audit_replay", compute)

    def replay(source=rows, **overrides):
        return audit._build_v27_completion_audit_replay(
            source,
            replay_start_seg_idx=1,
            replay_end_seg_idx=None,
            domain_start_seg_idx=overrides.get("domain_start_seg_idx", 1),
            endpoint_policy=overrides.get("endpoint_policy", "legacy_compatible"),
            third_bsp_context=audit.L0ThirdBspContext(
                source,
                protect_origin_prefix=overrides.get(
                    "protect_origin_prefix", False
                ),
            ),
            retained_source_edges=overrides.get("retained_source_edges", []),
            base_level="L0",
            segment_by_idx={row["idx"]: row for row in source},
        )

    with audit.use_independent_audit_replay_cache(binding="source-and-baseline"):
        assert replay() == replay()
        assert len(calls) == 1
        replay(protect_origin_prefix=True)
        assert len(calls) == 2
        replay([{**rows[0], "is_sure": False}])
        replay([{**rows[0], "p2": 3.0}])
        replay(endpoint_policy="strict")
        replay(domain_start_seg_idx=2)
        replay(retained_source_edges=[{"baseline_revision": "changed"}])
        assert len(calls) == 7

        caller_only = ContextVar("caller_only", default="fresh-default")
        caller_only.set("must-not-leak")
        outer = audit._AUDIT_REPLAY_CACHE.get()
        outer_keys = list(outer["graphs"])

        def isolated_replay():
            assert caller_only.get() == "fresh-default"
            assert audit._AUDIT_REPLAY_CACHE.get() is not outer
            return replay([{**rows[0], "p2": 4.0}])

        audit.run_in_fresh_context_with_independent_audit_replay_cache(
            isolated_replay
        )
        assert len(calls) == 8
        assert list(outer["graphs"]) == outer_keys
    replay()
    assert len(calls) == 9


def test_v47_raw_recheck_cache_is_exact_private_and_scope_bound():
    source = Path(__file__).parent / "fixtures" / "same_level_l1_minor_endpoint_regression.json"
    fixture_rows = json.loads(source.read_text(encoding="utf-8"))["segments"][:200]
    rows = whole.same_level_geometry_rows(
        whole.normalize_source(fixture_rows),
        base_level="L0",
        endpoint_policy="legacy_compatible",
    )
    rows_before = deepcopy(rows)

    def scope(values, *, protect=True):
        by_idx = {int(row["idx"]): row for row in values}
        third = audit.L0ThirdBspContext(
            values, protect_origin_prefix=protect
        )
        proof = whole._new_v28_endpoint_proof_cache(
            values,
            third_bsp_context=third,
            segment_by_idx=by_idx,
        )
        return third, by_idx, proof

    third, by_idx, proof = scope(rows)
    actual_calls = 0

    def actual_builder(*args, **kwargs):
        nonlocal actual_calls
        actual_calls += 1
        return whole.build_candidates(*args, **kwargs)

    def raw_call(
        values=rows,
        *,
        physical=None,
        third_context=third,
        index=by_idx,
        endpoint_proof=proof,
        starts=(0, 1, 2, 3, 4),
        retained=(),
        protect_head=True,
        builder=actual_builder,
    ):
        return audit._build_independent_audit_raw_candidates(
            values,
            endpoint_policy="legacy_compatible",
            third_bsp_context=third_context,
            start_offsets=starts,
            end_limits=None,
            segment_by_idx=index,
            proof_cache=endpoint_proof,
            candidate_builder=builder,
            physical_segments=values if physical is None else physical,
            base_level="L0",
            retained_source_edges=retained,
            domain_start_seg_idx=int(values[0]["idx"]),
            domain_end_seg_idx=int(values[-1]["idx"]),
            enforce_directional_head=protect_head,
        )

    with audit.use_independent_audit_replay_cache(binding="real-fixture"):
        first = raw_call()
        expected = deepcopy(first)
        assert actual_calls == 1
        graph = first[0]
        graph.setdefault(-999, []).append({"nested": {"pollution": True}})
        first[1]["pollution"] = {"nested": True}
        second = raw_call()
        assert actual_calls == 1
        assert second == expected
        assert second is not expected
        assert second[0] is not expected[0]
        assert rows == rows_before

    fake_calls = []

    def fake_builder(*args, **kwargs):
        fake_calls.append((args, kwargs))
        serial = len(fake_calls)
        return {0: [{"nested": {"serial": serial}}]}, {"serial": serial}

    def fake_call(
        values=rows,
        *,
        physical=None,
        third_context=third,
        index=by_idx,
        endpoint_proof=proof,
        starts=(0,),
        retained=(),
        protect_head=True,
    ):
        return raw_call(
            values,
            physical=physical,
            third_context=third_context,
            index=index,
            endpoint_proof=endpoint_proof,
            starts=starts,
            retained=retained,
            protect_head=protect_head,
            builder=fake_builder,
        )

    changed_price = deepcopy(rows)
    changed_price[0]["p2"] = float(changed_price[0]["p2"]) + 0.125
    price_third, price_by_idx, price_proof = scope(changed_price)
    changed_confirmation = deepcopy(rows)
    changed_confirmation[0]["is_sure"] = not bool(
        changed_confirmation[0].get("is_sure", True)
    )
    sure_third, sure_by_idx, sure_proof = scope(changed_confirmation)
    unprotected_third, unprotected_by_idx, unprotected_proof = scope(
        rows, protect=False
    )

    with audit.use_independent_audit_replay_cache(binding="exact-identity"):
        assert fake_call() == fake_call()
        assert len(fake_calls) == 1
        fake_call(
            changed_price,
            third_context=price_third,
            index=price_by_idx,
            endpoint_proof=price_proof,
        )
        fake_call(
            changed_confirmation,
            third_context=sure_third,
            index=sure_by_idx,
            endpoint_proof=sure_proof,
        )
        fake_call(
            third_context=unprotected_third,
            index=unprotected_by_idx,
            endpoint_proof=unprotected_proof,
        )
        fake_call(starts=(1,))
        fake_call(retained=({"start_seg_idx": 1, "end_seg_idx": 3},))
        fake_call(protect_head=False)
        assert len(fake_calls) == 7

        fake_call(physical=({"non_canonical": object()},))
        fake_call(physical=({"non_canonical": object()},))
        assert len(fake_calls) == 9

        outer = audit._AUDIT_REPLAY_CACHE.get()
        outer_raw = dict(outer["raw_graphs"])
        outer_bytes = int(outer["raw_graph_bytes"])

        def isolated_hit():
            inner = audit._AUDIT_REPLAY_CACHE.get()
            assert inner is not outer
            assert inner["raw_graphs"] is not outer["raw_graphs"]
            assert inner["raw_graph_bytes"] == outer_bytes
            result = fake_call()
            assert inner["raw_graph_bytes"] == outer_bytes
            return result

        audit.run_in_fresh_context_with_independent_audit_replay_cache(
            isolated_hit
        )
        assert len(fake_calls) == 9
        assert outer["raw_graphs"] == outer_raw
        assert outer["raw_graph_bytes"] == outer_bytes

        mismatched_third, mismatched_by_idx, mismatched_proof = scope(rows)
        fake_call(
            third_context=mismatched_third,
            index=mismatched_by_idx,
            endpoint_proof=proof,
        )
        fake_call(
            third_context=mismatched_third,
            index=mismatched_by_idx,
            endpoint_proof=proof,
        )
        assert len(fake_calls) == 11

        def failing_builder(*args, **kwargs):
            raise RuntimeError("candidate builder failure must escape")

        with pytest.raises(
            RuntimeError, match="candidate builder failure must escape"
        ):
            raw_call(builder=failing_builder)

    fake_call()
    fake_call()
    assert len(fake_calls) == 13


def test_final_audit_passing_receipt_is_exact_private_and_scope_bound(monkeypatch):
    source = (
        Path(__file__).parent
        / "fixtures"
        / "same_level_l1_minor_endpoint_regression.json"
    )
    rows = json.loads(source.read_text(encoding="utf-8"))["segments"][:200]
    with use_cold_full_initialization(enabled=True):
        outcome = delivery.build_authoritative_l0_to_l4_outcome(
            rows,
            symbol="AUDIT_RECEIPT_PARITY",
        )
    payload = deepcopy(outcome["report"]["levels"][0]["payload"])
    original = audit._compute_final_same_level_walks_audit
    uncached = original(deepcopy(payload))
    assert type(uncached["fail_count"]) is int
    assert uncached["fail_count"] == 0

    calls = []

    def observe(candidate_payload):
        calls.append(candidate_payload)
        return original(candidate_payload)

    monkeypatch.setattr(audit, "_compute_final_same_level_walks_audit", observe)
    with audit.use_independent_audit_replay_cache(binding="receipt-parity"):
        first = audit.audit_final_same_level_walks(deepcopy(payload))
        assert first == uncached
        assert len(calls) == 1
        cache = audit._AUDIT_REPLAY_CACHE.get()
        assert len(cache["receipts"]) == 1
        assert cache["receipt_bytes"] > 0
        assert all(type(value) is bytes for value in cache["receipts"].values())

        second = audit.audit_final_same_level_walks(deepcopy(payload))
        assert second == uncached
        assert len(calls) == 1

        first["unit_audits"][0]["issue_types"].append("caller_mutation")
        private_hit = audit.audit_final_same_level_walks(deepcopy(payload))
        assert private_hit == uncached
        assert len(calls) == 1

        declaration_changed = deepcopy(payload)
        declaration_changed["rules"]["completion_policy"] += (
            "+receipt_key_change"
        )
        declaration_result = audit.audit_final_same_level_walks(
            declaration_changed
        )
        assert declaration_result == uncached
        assert len(calls) == 2

        source_changed = deepcopy(payload)
        changed_p1 = float(source_changed["segments"][0]["p1"]) + 0.125
        source_changed["segments"][0]["p1"] = changed_p1
        source_result = audit.audit_final_same_level_walks(source_changed)
        assert source_result["segments"][0]["p1"] == changed_p1
        assert len(calls) == 3

        failing = deepcopy(payload)
        completed = next(
            unit
            for unit in failing["final_units"]
            if unit.get("completion_state") == "complete"
        )
        completed["completion_confirming_seg_idx"] = 999999
        failed_once = audit.audit_final_same_level_walks(failing)
        failed_twice = audit.audit_final_same_level_walks(deepcopy(failing))
        assert failed_once["fail_count"] > 0
        assert failed_twice == failed_once
        assert len(calls) == 5

        outer = audit._AUDIT_REPLAY_CACHE.get()
        outer_receipts = dict(outer["receipts"])
        outer_receipt_bytes = int(outer["receipt_bytes"])

        def isolated_miss():
            inner = audit._AUDIT_REPLAY_CACHE.get()
            assert inner is not outer
            assert inner["receipts"] is not outer["receipts"]
            isolated_payload = deepcopy(payload)
            isolated_payload["rules"]["receipt_test_declaration"] = {
                "fresh_context": True
            }
            result = audit.audit_final_same_level_walks(isolated_payload)
            assert result == uncached
            assert len(inner["receipts"]) == len(outer_receipts) + 1
            assert inner["receipt_bytes"] > outer_receipt_bytes

        audit.run_in_fresh_context_with_independent_audit_replay_cache(
            isolated_miss
        )
        assert len(calls) == 6
        assert outer["receipts"] == outer_receipts
        assert outer["receipt_bytes"] == outer_receipt_bytes

        with monkeypatch.context() as environment:
            environment.setattr(whole, "selected_l0_ruleset", lambda: "ver8")
            audit.audit_final_same_level_walks(deepcopy(payload))
        assert len(calls) == 7

    with audit.use_independent_audit_replay_cache(binding="receipt-other"):
        rebound = audit.audit_final_same_level_walks(deepcopy(payload))
        assert rebound == uncached
    assert len(calls) == 8

    def failing_audit(_payload):
        raise RuntimeError("real final audit failure must escape")

    monkeypatch.setattr(
        audit,
        "_compute_final_same_level_walks_audit",
        failing_audit,
    )
    with audit.use_independent_audit_replay_cache(binding="receipt-error"):
        with pytest.raises(RuntimeError, match="real final audit failure must escape"):
            audit.audit_final_same_level_walks(deepcopy(payload))

    shared_leaf = {"values": []}

    def shared_result_audit(_payload):
        return {
            "fail_count": 0,
            "left": shared_leaf,
            "right": shared_leaf,
        }

    monkeypatch.setattr(
        audit,
        "_compute_final_same_level_walks_audit",
        shared_result_audit,
    )
    with audit.use_independent_audit_replay_cache(binding="receipt-sharing"):
        shared_miss = audit.audit_final_same_level_walks(deepcopy(payload))
        assert shared_miss["left"] is shared_miss["right"]
        shared_hit = audit.audit_final_same_level_walks(deepcopy(payload))
        assert shared_hit["left"] is shared_hit["right"]
        assert shared_hit["left"] is not shared_miss["left"]
        shared_hit["left"]["values"].append("caller mutation")
        shared_private_hit = audit.audit_final_same_level_walks(
            deepcopy(payload)
        )
        assert shared_private_hit["left"] is shared_private_hit["right"]
        assert shared_private_hit["left"]["values"] == []

    from chan_recursive_engine.pipeline import deferred_completion_selection

    def receipt_key(value):
        return audit._final_same_level_audit_receipt_key(
            value,
            cache={"binding": "typed-cold-only"},
            audit_builder=shared_result_audit,
        )

    # Even if the shared scope helper accepts rebaselining, this fast path
    # remains restricted to the verified cold-full case.
    with monkeypatch.context() as scope_guard:
        scope_guard.setattr(
            deferred_completion_selection,
            "unpartitioned_full_history_scope",
            lambda _scope: True,
        )
        assert receipt_key(payload) is not None
        not_cold = deepcopy(payload)
        not_cold["whole_priority_diagnostics"]["tail_window_optimization"][
            "scope_evidence"
        ]["cold_full_initialization"] = False
        assert receipt_key(not_cold) is None
        rebaseline = deepcopy(payload)
        rebaseline["whole_priority_diagnostics"]["tail_window_optimization"][
            "scope_evidence"
        ]["rule_change_rebaseline"] = True
        assert receipt_key(rebaseline) is None

    integer_key = deepcopy(payload)
    integer_key["receipt_type_probe"] = {1: ["same"]}
    string_key = deepcopy(payload)
    string_key["receipt_type_probe"] = {"1": ["same"]}
    tuple_value = deepcopy(payload)
    tuple_value["receipt_type_probe"] = {"1": ("same",)}
    assert json.dumps(integer_key, sort_keys=True) == json.dumps(string_key, sort_keys=True)
    assert json.dumps(string_key, sort_keys=True) == json.dumps(tuple_value, sort_keys=True)
    assert len({receipt_key(integer_key), receipt_key(string_key), receipt_key(tuple_value)}) == 3

    detached_payload = json.loads(json.dumps(payload))
    detached_key = receipt_key(detached_payload)
    held_external_reference = detached_payload["segments"][0]
    assert receipt_key(detached_payload) == detached_key
    del held_external_reference
    assert receipt_key(detached_payload) == detached_key
