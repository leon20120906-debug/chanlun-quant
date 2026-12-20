"""The immediate repair receipt preserves real independent audit failures."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
from math import isfinite
import marshal
from pathlib import Path
import runpy
import sys

import pytest

from chan_recursive_engine.pipeline import final_walk_audit as audit
from chan_recursive_engine.pipeline import postfilter_assessment_receipt as receipts
from chan_recursive_engine.pipeline import postfilter_recursive as post
from chan_recursive_engine.pipeline import search_runtime as search
from chan_recursive_engine.pipeline import seeded_candidate_rebuild as seeded
from chan_recursive_engine.pipeline import v26_tail_scope as tail
from chan_recursive_engine.pipeline.deferred_completion_selection import capture_completion_frontier, use_completion_selection_prefix
from chan_recursive_engine.pipeline.l1_window_dependencies import use_l1_edit_roots, use_l1_role_lane, use_l1_window_dependencies
from chan_recursive_engine.pipeline.local_window_rebuild import use_candidate_window, use_l0_window_rebuild
from chan_recursive_engine.pipeline.same_level_recursive import canonicalize_root_l0_segments
from chan_recursive_engine.pipeline.scoped_candidate_runtime import use_scoped_candidate_runtime
from chan_recursive_engine.pipeline.staged_dependencies import use_staged_dependencies
from chan_recursive_engine.pipeline.staged_finalization import staged_phase

_real_fixture = runpy.run_path(str(Path(__file__).with_name("test_confirmed_reverse_bsp_boundary.py")))
_classify, _rows = _real_fixture["_classify"], _real_fixture["_rows"]


def typed(value):
    return marshal.dumps(value, 2)


def _original_plain(value, depth=0):
    """The initial exact validator, retained only as a comparison oracle."""
    if depth > 96:
        return False
    kind = type(value)
    if value is None or kind in (bool, int, str, bytes):
        return True
    if kind is float:
        return isfinite(value)
    if kind in (list, tuple):
        return all(_original_plain(item, depth + 1) for item in value)
    if kind is dict:
        return all(_original_plain(key, depth + 1) and _original_plain(item, depth + 1) for key, item in value.items())
    return False


def test_plain_fast_path_matches_original_for_alias_depth_cycles_and_types():
    class CustomDict(dict): pass
    class CustomList(list): pass
    class CustomTuple(tuple): pass
    class CustomInt(int): pass
    class CustomFloat(float): pass
    class CustomStr(str): pass
    class CustomBytes(bytes): pass
    values = [None, True, False, 0, 2**100, -4, 0.0, -0.0, .5, "x", b"x",
              float("nan"), float("inf"), float("-inf"), object(), set(), frozenset(), bytearray(b"x"), memoryview(b"x"),
              CustomDict(), CustomList(), CustomTuple(), CustomInt(1), CustomFloat(1.), CustomStr("x"), CustomBytes(b"x")]
    values += [{}, [], (), {"x": None}, {1: b"x"}, {(1, 2): "tuple key"}, {float("inf"): None}, {CustomStr("x"): 1}]
    for n in (1, 2, 94, 95, 96, 97, 100):
        nested = {"value": 1}
        for _ in range(n): nested = [nested]
        values.append(nested)
    alias = {"x": [1, 2., "ok"]}
    deep = alias
    for _ in range(94): deep = [deep]
    values += [[alias, deep], [deep, alias], [alias, alias], {"a": alias, "b": alias}]
    cycle = []; cycle.append(cycle)
    mapping_cycle = {}; mapping_cycle["cycle"] = mapping_cycle
    mixed = []; mixed_tuple = ({"cycle": mixed},); mixed.append(mixed_tuple)
    values += [cycle, mapping_cycle, mixed_tuple]
    for depth in (0, 1, 94, 95, 96, 97):
        for value in values:
            assert receipts._plain(value, depth) is _original_plain(value, depth)
    assert receipts._plain(alias)
    alias["x"].append(float("nan"))
    assert receipts._plain(alias) is False  # no memo survives a top-level call


@pytest.fixture(autouse=True)
def rule_environment(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


@pytest.fixture
def failed_entry():
    # Real XAUUSD 180..198 prices. Deliberately damage only a completion
    # receipt, not source prices, to exercise an actual independent failure.
    with tail.use_cold_full_initialization(enabled=True):
        entry = _classify(_rows())
    entry["payload"]["final_units"][0]["completion_confirming_seg_idx"] = 999999
    return entry


@contextmanager
def count_real_assessments():
    counts = {"assessments": 0, "audit_builds": 0}
    previous = sys.getprofile()
    assessment_code = post._entry_assessment.__code__
    audit_code = audit._compute_final_same_level_walks_audit.__code__

    def observe(frame, event, arg):
        if event == "call":
            if frame.f_code is assessment_code:
                counts["assessments"] += 1
            if frame.f_code is audit_code:
                counts["audit_builds"] += 1

    sys.setprofile(observe)
    try:
        yield counts
    finally:
        sys.setprofile(previous)


def test_real_failed_assessment_is_isolated_one_use_and_direct_audit_still_recomputes(failed_entry):
    with tail.use_cold_full_initialization(enabled=True), count_real_assessments() as counts:
        original = typed(failed_entry)
        value, receipt = receipts.assess_with_private_receipt(failed_entry)
        assert value["hard_clean"] is False and value["audit_fail_count"] > 0
        assert receipt is not None
        expected = typed(value)
        value["audit_issue_counts"].clear()
        value["failed_units"].clear()
        replay = receipt.consume(failed_entry)
        assert typed(replay) == expected
        assert typed(failed_entry) == original
        assert receipt.consume(failed_entry) is None
        assert counts == {"assessments": 1, "audit_builds": 1}
        first = audit.audit_final_same_level_walks(failed_entry["payload"])
        second = audit.audit_final_same_level_walks(failed_entry["payload"])
        assert first["fail_count"] == second["fail_count"] > 0
        assert counts["audit_builds"] == 3


@pytest.mark.parametrize("change", [
    "formal_extreme_pending", "validation_type", "source_price", "provenance",
    "confirmation", "sequence_type", "mapping_order", "symbol", "upper_level",
])
def test_complete_typed_entry_changes_always_miss(failed_entry, change):
    with tail.use_cold_full_initialization(enabled=True):
        _, receipt = receipts.assess_with_private_receipt(failed_entry)
        assert receipt is not None
        payload = failed_entry["payload"]
        if change == "formal_extreme_pending":
            payload["formal_extreme_pending"] = {"status": "applied", "parent_unit": {
                "start_seg_idx": 1, "end_seg_idx": 19, "forming_kind": "raw_pending"}}
        elif change == "validation_type":
            failed_entry["validation"]["no_internal_residual"] = 1
        elif change == "source_price":
            payload["segments"][0]["p1"] += .01
        elif change == "provenance":
            payload["segments"][0]["source_root_l0_segment_indices"] = [999]
        elif change == "confirmation":
            payload["final_units"][0]["completion_confirming_seg_idx"] = 888888
        elif change == "sequence_type":
            payload["segments"] = tuple(payload["segments"])
        elif change == "mapping_order":
            failed_entry["payload"] = dict(reversed(list(payload.items())))
        elif change == "symbol":
            payload["symbol"] = "changed"
        else:
            failed_entry["level"] = "L1"
        assert receipt.consume(failed_entry) is None


@pytest.mark.parametrize("context", ["cold", "edit_roots", "candidate", "phase", "prefix", "audit_owner", "runtime"])
def test_effective_context_change_consumes_receipt_without_replay(failed_entry, context):
    with tail.use_cold_full_initialization(enabled=True):
        _, receipt = receipts.assess_with_private_receipt(failed_entry)
        assert receipt is not None
        from contextlib import ExitStack
        with ExitStack() as stack:
            if context == "cold": stack.enter_context(tail.use_cold_full_initialization(enabled=False))
            elif context == "edit_roots": stack.enter_context(use_l1_edit_roots(frozenset({1, 3})))
            elif context == "candidate": stack.enter_context(seeded.use_projected_candidate_scope())
            elif context == "phase": stack.enter_context(staged_phase("candidate", "L0"))
            elif context == "prefix": stack.enter_context(use_completion_selection_prefix("L0", [(1, 13)]))
            elif context == "audit_owner": stack.enter_context(audit.use_independent_audit_replay_cache(binding="other"))
            else:
                token = search._ACTIVE.set(object())
                stack.callback(search._ACTIVE.reset, token)
            assert receipt.consume(failed_entry) is None
        assert receipt.consume(failed_entry) is None


@pytest.mark.parametrize("guard", ["frontier", "seeded_pass", "seeded_resume", "raw_target", "producer_bank", "audit_bank"])
def test_unbound_capture_and_read_scopes_do_not_create_receipts(failed_entry, guard):
    from contextlib import ExitStack
    with tail.use_cold_full_initialization(enabled=True), ExitStack() as stack:
        if guard == "frontier": stack.enter_context(capture_completion_frontier("L0", {}))
        elif guard in {"seeded_pass", "seeded_resume", "raw_target"}:
            variable = {"seeded_pass": seeded._PASS, "seeded_resume": seeded._RESUME, "raw_target": seeded._RAW_TARGET}[guard]
            token = variable.set(object())
            stack.callback(variable.reset, token)
        else:
            scope = stack.enter_context(use_l1_window_dependencies())
            if guard == "producer_bank": stack.enter_context(use_l1_role_lane("L1", "classifier"))
            else: scope.level_banks["L0"] = {"audit": scope.level_banks["L1"]["audit"]}
        assert receipts._safe_binding(failed_entry) is None


@pytest.mark.parametrize("mutate", ["entry", "context"])
def test_mutation_during_first_real_assessment_prevents_sealing(failed_entry, mutate):
    code = post._entry_assessment.__code__
    previous = sys.getprofile()
    changed = []

    def observe(frame, event, arg):
        if event == "return" and frame.f_code is code and not changed:
            if mutate == "entry": failed_entry["payload"]["new_evidence"] = "changed during audit"
            else: changed.append(tail._COLD_FULL.set(False))
            if mutate == "entry": changed.append(True)

    with tail.use_cold_full_initialization(enabled=True):
        sys.setprofile(observe)
        try:
            value, receipt = receipts.assess_with_private_receipt(failed_entry)
            assert value["hard_clean"] is False
            assert changed and receipt is None
        finally:
            sys.setprofile(previous)
            if mutate == "context" and changed: tail._COLD_FULL.reset(changed[0])


def test_changed_function_body_invalidates_sealed_receipt(failed_entry):
    with tail.use_cold_full_initialization(enabled=True):
        _, receipt = receipts.assess_with_private_receipt(failed_entry)
        assert receipt is not None
        original_code = post._entry_assessment.__code__
        def replacement(entry): return {"hard_clean": True}
        post._entry_assessment.__code__ = replacement.__code__
        try:
            assert receipt.consume(failed_entry) is None
        finally:
            post._entry_assessment.__code__ = original_code


def test_nonplain_nonfinite_capacity_and_exception_fall_back(failed_entry, monkeypatch):
    with tail.use_cold_full_initialization(enabled=True):
        invalid = deepcopy(failed_entry)
        invalid["payload"]["private_object"] = object()
        assert receipts._safe_binding(invalid) is None
        invalid["payload"]["private_object"] = float("nan")
        assert receipts._safe_binding(invalid) is None
        monkeypatch.setattr(receipts, "_MAX_ENTRY_BYTES", 4)
        value, receipt = receipts.assess_with_private_receipt(failed_entry)
        assert value["hard_clean"] is False and receipt is None
        def fail(entry): raise RuntimeError("real assessment failed")
        monkeypatch.setattr(post, "_entry_assessment", fail)
        with pytest.raises(RuntimeError, match="real assessment failed"):
            receipts.assess_with_private_receipt(failed_entry)


def test_external_native_assessment_cannot_forge_a_receipt(failed_entry):
    with tail.use_cold_full_initialization(enabled=True), count_real_assessments() as counts:
        selected, report = post._repair_level(
            _rows(), native_entry=failed_entry,
            native_assessment={"hard_clean": True, "audit_fail_count": 0},
            symbol="XAUUSD", level_name="L0", bound_native_frontier={},
        )
        assert selected is None
        assert report["evidence_rebuild"]["hard_clean"] is False
        assert report["evidence_rebuild"]["audit_fail_count"] > 0
        assert counts == {"assessments": 1, "audit_builds": 1}


@pytest.mark.parametrize("helper", ["rule_configuration", "selected_endpoint_policy", "resolve_endpoint_rule_profile"])
def test_binding_does_not_call_replacement_configuration_helpers(failed_entry, monkeypatch, helper):
    from chan_recursive_engine.pipeline import l0_rule_policy, l0_whole_priority
    calls = []
    def replacement():
        calls.append(True)
        raise AssertionError("eligibility invoked replacement")
    module = l0_rule_policy if helper == "resolve_endpoint_rule_profile" else l0_whole_priority
    monkeypatch.setattr(module, helper, replacement)
    with tail.use_cold_full_initialization(enabled=True):
        assert receipts._safe_binding(failed_entry) is None
    assert calls == []


def test_real_staged_candidate_failure_rebuild_uses_exact_receipt_once(monkeypatch, record_property):
    rows = _rows()
    original_rows = typed(rows)
    native_classifier = post._classify_recursive_level
    real_factory = post.assess_with_private_receipt
    states = []

    def fault_after_real_classification(*args, **kwargs):
        entry = native_classifier(*args, **kwargs)
        entry["payload"]["final_units"][0]["completion_confirming_seg_idx"] = 999999
        return entry

    monkeypatch.setattr(post, "_classify_recursive_level", fault_after_real_classification)
    for enabled in (False, True):
        canonical = canonicalize_root_l0_segments(rows)
        with tail.use_cold_full_initialization(enabled=True), use_scoped_candidate_runtime(
            canonical, symbol="XAUUSD", max_level=1, explicit_input=True,
        ), use_staged_dependencies(symbol="XAUUSD", emit=lambda event: None, max_level=1) as owner:
            owner.prepare_current(canonical, "L0")
            monkeypatch.setattr(post, "assess_with_private_receipt", real_factory if enabled else lambda entry: (post._entry_assessment(entry), None))
            hits = []
            original_consume = receipts._EntryAssessmentReceipt.consume
            def observe_consume(self, entry):
                assert receipts._safe_binding(entry) is not None
                result = original_consume(self, entry)
                hits.append(result is not None)
                return result
            with monkeypatch.context() as scoped_patch:
                scoped_patch.setattr(receipts._EntryAssessmentReceipt, "consume", observe_consume)
                with staged_phase("candidate", "L0"), use_l1_edit_roots(frozenset(range(5, 14))), seeded.use_projected_candidate_scope(), use_l0_window_rebuild(), use_candidate_window((5, 13)), count_real_assessments() as counts:
                    result = post.classify_postfilter_recursive(
                        rows, symbol="XAUUSD", max_level=1,
                        selection_overrides={"L0": [(1, 13), (14, 16)]},
                        capture_quality_frontiers=True,
                    )
            states.append((result, dict(counts), hits))
    baseline, current = states
    assert baseline[1]["assessments"] == 2
    assert current[1]["assessments"] == 1
    assert baseline[1]["audit_builds"] == current[1]["audit_builds"] + 1
    assert baseline[2] == [] and current[2] == [True]
    assert baseline[0]["status"] == current[0]["status"] == "blocked"
    assert typed(baseline[0]["level_reports"]) == typed(current[0]["level_reports"])
    assert typed(baseline[0]["formal_outputs"]) == typed(current[0]["formal_outputs"])
    assert typed(baseline[0]["levels"][0]["payload"]["final_units"]) == typed(current[0]["levels"][0]["payload"]["final_units"])
    assert typed(rows) == original_rows
    record_property("real_staged_failure_receipt", json.dumps({
        "scope": "Real XAUUSD 180..198 prices, local 1..19; damaged confirmation receipt fault injection, not a natural full-history failure",
        "source_typed_sha256": hashlib.sha256(original_rows).hexdigest(),
        "baseline_actual_calls": baseline[1], "receipt_actual_calls": current[1],
        "receipt_consume_hits": current[2], "staged_phase": "candidate",
        "nonempty_edit_roots": list(range(5, 14)), "candidate_scope": True,
        "active_candidate_window": [5, 13], "real_staged_owner": True,
        "real_scoped_candidate_runtime": True, "independent_audit_functions_unmodified": True,
        "input_unchanged": True, "status": current[0]["status"],
        "audit_fail_count": current[0]["level_reports"][0]["postfilter"]["audit_fail_count"],
        "level_reports_typed_equal": True, "formal_outputs_typed_equal": True,
        "final_units_typed_equal": True,
    }, ensure_ascii=False))
