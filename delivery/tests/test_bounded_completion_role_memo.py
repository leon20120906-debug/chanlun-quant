"""Exact source binding and isolation for shared V64/V65/V66 role work."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline import formal_center_crossing_completion as completion
from chan_recursive_engine.pipeline import l1_window_dependencies as dependencies
from chan_recursive_engine.pipeline import search_runtime
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext


@pytest.fixture(autouse=True)
def _rules(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")


def _rows():
    path = Path(__file__).parent / "fixtures/v64_general_completion_cases.json"
    return json.loads(path.read_text(encoding="utf-8"))["cases"]["gold"]["segments"]


def _record_computations(monkeypatch):
    native = completion._compute_bounded_roles
    calls = []

    def compute(source, left, owner, track):
        calls.append((deepcopy(source), deepcopy(left), track))
        return native(source, left, owner, track)

    monkeypatch.setattr(completion, "_compute_bounded_roles", compute)
    return calls, native


def _select(rows, context, *, end=19):
    return completion._selected_bounded_roles(rows, 13, end, rows[13:18], context)


def test_repeated_source_reuses_exact_role_proof_and_returns_detached_values(monkeypatch):
    rows = _rows()
    owner = L0ThirdBspContext(rows, protect_origin_prefix=True)
    calls, native = _record_computations(monkeypatch)
    expected = native(rows[13:19], rows[13:18], owner, True)
    first = _select(rows, owner)
    assert first == expected
    first["centers"][0]["zd"] = -12345.0
    second = _select(deepcopy(rows), owner)
    assert second == expected
    assert len(calls) == 1


@pytest.mark.parametrize("before, after", [(True, 1), ([1], (1,)), (0.0, -0.0)])
def test_complete_typed_content_rebound_after_nested_mutation(monkeypatch, before, after):
    rows = _rows()
    rows[13]["extra_source_metadata"] = {"values": [before]}
    owner = L0ThirdBspContext(rows, protect_origin_prefix=True)
    calls, native = _record_computations(monkeypatch)
    _select(rows, owner)
    rows[13]["extra_source_metadata"]["values"][0] = after
    assert _select(rows, owner) == native(rows[13:19], rows[13:18], owner, True)
    assert len(calls) == 2


def test_prefix_length_and_confirmation_flags_are_part_of_identity(monkeypatch):
    rows = _rows()
    owner = L0ThirdBspContext(rows, protect_origin_prefix=True)
    calls, native = _record_computations(monkeypatch)
    _select(rows, owner)
    assert _select(rows, owner, end=20) == native(rows[13:20], rows[13:18], owner, True)
    rows[18]["is_sure"] = False
    assert _select(rows, owner) == native(rows[13:19], rows[13:18], owner, True)
    assert len(calls) == 3


def test_producer_and_independent_audit_contexts_do_not_share_results(monkeypatch):
    rows = _rows()
    producer = L0ThirdBspContext(rows, protect_origin_prefix=True)
    auditor = L0ThirdBspContext(rows, protect_origin_prefix=True)
    calls, _ = _record_computations(monkeypatch)
    assert _select(rows, producer) == _select(rows, auditor)
    assert len(calls) == 2
    assert producer._formal_center_bounded_role_memo is not auditor._formal_center_bounded_role_memo


def test_active_dependency_capture_keeps_every_original_evaluation(monkeypatch):
    rows = _rows()
    calls, _ = _record_computations(monkeypatch)
    with dependencies.use_l1_window_dependencies():
        with dependencies.use_l1_role_lane("L1", "classifier"):
            owner = L0ThirdBspContext(rows, protect_origin_prefix=True)
            assert owner._bsp_reads is not None
            with owner._bsp_reads.capture():
                assert _select(rows, owner) == _select(rows, owner)
            assert len(calls) == 2
            assert not hasattr(owner, "_formal_center_bounded_role_memo")
            assert calls[0][0] == rows[:19]
            assert calls[0][2] is True
            assert _select(rows, owner) == _select(rows, owner)
            assert len(calls) == 3


def test_checkpointed_search_keeps_every_original_evaluation(monkeypatch):
    rows = _rows()
    owner = L0ThirdBspContext(rows, protect_origin_prefix=True)
    calls, _ = _record_computations(monkeypatch)
    monkeypatch.setattr(search_runtime, "current_search_runtime", lambda: object())
    assert _select(rows, owner) == _select(rows, owner)
    assert len(calls) == 2
    assert not hasattr(owner, "_formal_center_bounded_role_memo")


def test_custom_source_values_use_original_path_without_positive_receipt(monkeypatch):
    class CustomInteger(int):
        pass

    rows = _rows()
    rows[13]["extra_source_metadata"] = CustomInteger(1)
    owner = L0ThirdBspContext(rows, protect_origin_prefix=True)
    calls, _ = _record_computations(monkeypatch)
    assert _select(rows, owner) == _select(rows, owner)
    assert len(calls) == 2
    assert not hasattr(owner, "_formal_center_bounded_role_memo")


def test_memo_has_a_finite_entry_bound_and_eviction_does_not_change_results(monkeypatch):
    rows = _rows()
    owner = L0ThirdBspContext(rows, protect_origin_prefix=True)
    calls, _ = _record_computations(monkeypatch)
    monkeypatch.setattr(completion, "_BOUNDED_ROLE_MAX_ENTRIES", 1)
    expected = _select(rows, owner)
    _select(rows, owner, end=20)
    assert _select(rows, owner) == expected
    assert len(calls) == 3
    memo = owner._formal_center_bounded_role_memo
    assert len(memo.entries) == 1
    assert memo.bytes <= completion._BOUNDED_ROLE_MAX_BYTES


def test_exceptions_are_not_cached(monkeypatch):
    rows = _rows()
    owner = L0ThirdBspContext(rows, protect_origin_prefix=True)
    native = completion._compute_bounded_roles
    attempts = 0

    def compute(*args):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("original parser failed")
        return native(*args)

    monkeypatch.setattr(completion, "_compute_bounded_roles", compute)
    with pytest.raises(RuntimeError, match="original parser failed"):
        _select(rows, owner)
    assert _select(rows, owner) == _select(rows, owner)
    assert attempts == 2
