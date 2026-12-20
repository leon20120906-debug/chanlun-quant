from __future__ import annotations

from contextvars import Context
from dataclasses import replace

import pytest

from chan_recursive_engine.pipeline import l0_rule_policy, l0_whole_priority
from chan_recursive_engine.pipeline.classifier_candidate_graph_cache import (
    build_v54_dynamic_head_candidates,
    classifier_candidate_graph_cache_snapshot,
    use_classifier_candidate_graph_cache,
    use_v54_dynamic_head_graph_cache,
    v54_dynamic_head_graph_cache_snapshot,
)
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext


def _rows(size: int = 128) -> list[dict]:
    return [
        {
            "idx": position + 1,
            "direction": "up" if position % 2 == 0 else "down",
            "p1": float(position),
            "p2": float(position + 1),
            "low": float(position),
            "high": float(position + 1),
            "is_sure": True,
        }
        for position in range(size)
    ]


def _build(builder, rows, context, *, endpoint_policy="legacy_compatible"):
    return build_v54_dynamic_head_candidates(
        builder,
        rows,
        endpoint_policy=endpoint_policy,
        third_bsp_context=context,
        apply_third_bsp_gate=True,
    )


def test_hit_returns_fresh_clone_and_receipt_is_optional():
    rows = _rows()
    context = L0ThirdBspContext(rows, protect_origin_prefix=True)
    calls = []

    def builder(_rows, **_kwargs):
        calls.append(len(calls) + 1)
        return ({0: [{"call": calls[-1]}]}, {"call": calls[-1]})

    with use_classifier_candidate_graph_cache(binding="unit", metadata={}):
        assert "dynamic_head_graph_cache" not in classifier_candidate_graph_cache_snapshot()
        with use_v54_dynamic_head_graph_cache():
            first = _build(builder, rows, context)
            first[0][0][0]["call"] = 999
            second = _build(builder, rows, context)
            dedicated = v54_dynamic_head_graph_cache_snapshot()
            receipt = classifier_candidate_graph_cache_snapshot()
        assert "dynamic_head_graph_cache" not in classifier_candidate_graph_cache_snapshot()

    assert calls == [1]
    assert second[0][0][0]["call"] == 1
    assert dedicated["stats"]["hits"] == 1
    assert receipt["dynamic_head_graph_cache"] == dedicated
    assert v54_dynamic_head_graph_cache_snapshot()["active"] is False


@pytest.mark.parametrize("field", ["low", "high", "p1", "p2", "is_sure"])
def test_row_price_and_confirmation_changes_miss(field):
    rows = _rows()
    context = L0ThirdBspContext(rows)
    calls = []

    def builder(_rows, **_kwargs):
        calls.append(1)
        return ({}, {})

    with use_classifier_candidate_graph_cache(binding="unit", metadata={}):
        with use_v54_dynamic_head_graph_cache():
            _build(builder, rows, context)
            changed = [dict(row) for row in rows]
            changed[64][field] = (
                not changed[64][field]
                if field == "is_sure"
                else float(changed[64][field]) + 0.125
            )
            _build(builder, changed, context)
    assert len(calls) == 2


def test_context_and_complete_rule_profile_are_in_the_key(monkeypatch):
    rows = _rows()
    context = L0ThirdBspContext(rows)
    changed_context_rows = [dict(row) for row in rows]
    changed_context_rows[-1]["high"] += 0.25
    changed_context = L0ThirdBspContext(changed_context_rows)
    calls = []

    def builder(_rows, **_kwargs):
        calls.append(1)
        return ({}, {})

    original_resolver = l0_rule_policy.resolve_endpoint_rule_profile
    with use_classifier_candidate_graph_cache(binding="unit", metadata={}):
        with use_v54_dynamic_head_graph_cache():
            _build(builder, rows, context)
            _build(builder, rows, changed_context)
            monkeypatch.setattr(
                l0_rule_policy,
                "resolve_endpoint_rule_profile",
                lambda policy: replace(
                    original_resolver(policy), prefer_long_forming_tail=False
                ),
            )
            _build(builder, rows, context)
    assert len(calls) == 3


def test_two_entry_limit_and_actual_compressed_byte_rejection():
    rows = _rows()
    context = L0ThirdBspContext(rows)
    calls = []

    def builder(_rows, **_kwargs):
        calls.append(1)
        return ({0: [{"payload": bytes([len(calls)]) * 2048}]}, {})

    with use_classifier_candidate_graph_cache(binding="unit", metadata={}):
        with use_v54_dynamic_head_graph_cache() as owner:
            assert owner is not None
            for offset in range(3):
                changed = [dict(row) for row in rows]
                changed[-1]["high"] += offset / 1000
                _build(builder, changed, context)
            assert owner.scope._max_entries == 2
            assert owner.scope._max_serialized_bytes == 32 * 1024 * 1024
            assert len(owner.scope.entries) == 2
            assert all(entry.compressed for entry in owner.scope.entries.values())

            owner.scope.clear()
            owner.scope._max_serialized_bytes = 1
            computes_before = len(calls)
            oversized_before = owner.scope.stats["oversized"]
            _build(builder, rows, context)
            _build(builder, rows, context)
            assert len(calls) == computes_before + 2
            assert not owner.scope.entries
            assert owner.scope.serialized_bytes == 0
            assert owner.scope.stats["oversized"] == oversized_before + 2


def test_unowned_small_strict_ver8_and_fresh_context_calls_bypass(monkeypatch):
    rows = _rows()
    context = L0ThirdBspContext(rows)
    calls = []

    def builder(_rows, **_kwargs):
        calls.append(1)
        return ({}, {})

    _build(builder, rows, context)
    with use_v54_dynamic_head_graph_cache() as missing_owner:
        assert missing_owner is None
        _build(builder, rows, context)
    with use_classifier_candidate_graph_cache(binding="unit", metadata={}):
        with use_v54_dynamic_head_graph_cache():
            _build(builder, rows[:127], L0ThirdBspContext(rows[:127]))
            _build(builder, rows, context, endpoint_policy="strict")
            monkeypatch.setenv(l0_whole_priority.RULESET_ENV, "ver8")
            _build(builder, rows, context)
            monkeypatch.setenv(l0_whole_priority.RULESET_ENV, "ver9")
            _build(builder, rows, context)
            Context().run(_build, builder, rows, context)
            _build(builder, rows, context)
    # The last ordinary call hits; the fresh Context has no owner and computes.
    assert len(calls) == 7


def test_compute_exception_is_not_cached_and_owner_resets():
    rows = _rows()
    context = L0ThirdBspContext(rows)
    attempts = []

    def builder(_rows, **_kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("expected")
        return ({}, {})

    with use_classifier_candidate_graph_cache(binding="unit", metadata={}):
        with pytest.raises(RuntimeError, match="expected"):
            with use_v54_dynamic_head_graph_cache():
                _build(builder, rows, context)
        assert v54_dynamic_head_graph_cache_snapshot()["active"] is False
        with use_v54_dynamic_head_graph_cache():
            _build(builder, rows, context)
    assert len(attempts) == 2
