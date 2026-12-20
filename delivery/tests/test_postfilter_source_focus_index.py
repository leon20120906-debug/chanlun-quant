"""One repair plan may index ordinary source reads without changing the fallback."""
from __future__ import annotations

from collections.abc import Mapping
import marshal
from pathlib import Path
import runpy

import pytest

from chan_recursive_engine.pipeline import postfilter_recursive as post


def _case():
    entry = {"payload": {
        "segments": [{"idx": value} for value in (1, 2, 3)],
        "final_units": [{"final_unit_id": 1, "unit_type": "walk",
                         "segment_indices": [1, 2, 3]}],
    }}
    assessment = {"failed_contracts": [], "failed_units": [{
        "final_unit_id": 1, "start_seg_idx": 1, "end_seg_idx": 3,
        "issue_types": ["endpoint_not_at_required_extremes"],
        "read_only_proof_segment_indices": [],
    }]}
    return entry, assessment


def _legacy_plan(monkeypatch, entry, assessment):
    with monkeypatch.context() as patch:
        patch.setattr(post, "_source_focus_index_for_plan", lambda *args: None)
        return post._repair_scope_plan(entry, assessment)


@pytest.mark.parametrize("source,first,second,start,end,expected", [
    ([0, 1, 2, 1, 3], [1, 3], [1, 2, 1, 3], 1, 3, True),
    ([0, 1, 2, 1, 3], [1, 2, 1, 3], [1, 3], 1, 3, False),
    ([False, True, 2, 1, 3], [True, 3], [1, 2, 1, 3], True, 3, True),
    ([3, 2, 1], [3, 2, 1], [], 3, 1, True),
    ([1, 2, 3], [1, 2, 3], [], 3, 1, False),
    ([1, 2, 3], [1, 2, 3], [], 0, 3, False),
    ([], [], [], 1, 3, False),
])
def test_last_source_position_first_unit_and_bool_int_semantics(
    monkeypatch, source, first, second, start, end, expected
):
    entry, assessment = _case()
    entry["payload"]["segments"] = [{"idx": value} for value in source]
    entry["payload"]["final_units"] = [
        {"final_unit_id": True, "unit_type": "walk", "segment_indices": first},
        {"final_unit_id": 1, "unit_type": "walk", "segment_indices": second},
    ]
    failure = assessment["failed_units"][0]
    failure.update(start_seg_idx=start, end_seg_idx=end, final_unit_id=True)
    before = marshal.dumps((entry, assessment), 2)
    index = post._source_focus_index_for_plan(entry, assessment)
    assert index is not None
    assert post._unit_has_complete_source_focus(entry, failure) is expected
    assert post._indexed_complete_source_focus(index, failure) is expected
    assert marshal.dumps(post._repair_scope_plan(entry, assessment), 2) == marshal.dumps(
        _legacy_plan(monkeypatch, entry, assessment), 2
    )
    assert marshal.dumps((entry, assessment), 2) == before


def test_all_scope_and_blocked_fields_and_order_are_preserved(monkeypatch):
    entry, assessment = _case()
    first = assessment["failed_units"][0]
    assessment["failed_contracts"] = ["coverage", "projection"]
    assessment["failed_units"] = [
        {**first, "issue_types": ["endpoint_not_at_required_extremes", "net_direction_mismatch"]},
        {**first, "issue_types": ["third_bsp"], "read_only_proof_segment_indices": [3, True, 2, 3]},
        {**first, "issue_types": ["third_bsp"]},
        {**first, "issue_types": ["source_binding_mismatch"]},
        {**first, "issue_types": ["not_a_known_issue"]},
        {**first, "start_seg_idx": 0},
    ]
    expected = _legacy_plan(monkeypatch, entry, assessment)
    actual = post._repair_scope_plan(entry, assessment)
    assert marshal.dumps(actual, 2) == marshal.dumps(expected, 2)
    assert len(actual["scopes"]) == 2
    assert len(actual["blocked_issues"]) == 5
    assert actual["scopes"][1]["read_only_proof_segment_indices"] == [3, 1, 2, 3]


def test_index_is_built_once_per_plan_and_never_survives_a_new_plan(monkeypatch):
    entry, assessment = _case()
    assessment["failed_units"] *= 4
    native = post._source_focus_index_for_plan
    indexes = []

    def build(*args):
        index = native(*args)
        indexes.append(index)
        return index

    monkeypatch.setattr(post, "_source_focus_index_for_plan", build)
    first = post._repair_scope_plan(entry, assessment)
    assert len(indexes) == 1 and indexes[0] is not None
    assert len(first["scopes"]) == 4
    entry["payload"]["segments"][1]["idx"] = 9
    second = post._repair_scope_plan(entry, assessment)
    assert len(indexes) == 2 and indexes[1] is not indexes[0]
    assert not second["scopes"] and len(second["blocked_issues"]) == 4


class _GetDict(dict):
    def __init__(self, value, events, tag):
        super().__init__(value)
        self.events, self.tag = events, tag

    def get(self, key, default=None):
        self.events.append((self.tag, key))
        return super().get(key, default)


class _GetMapping(Mapping):
    def __init__(self, value, events):
        self.value, self.events = value, events

    def __iter__(self):
        return iter(self.value)

    def __len__(self):
        return len(self.value)

    def __getitem__(self, key):
        self.events.append(("mapping", key))
        return self.value[key]


def _unusual_case(where):
    entry, assessment = _case()
    events = []
    if where == "entry":
        entry = _GetDict(entry, events, where)
    elif where == "payload":
        entry["payload"] = _GetDict(entry["payload"], events, where)
    elif where == "row":
        entry["payload"]["segments"][0] = _GetDict({"idx": 1}, events, where)
    elif where == "unit":
        units = entry["payload"]["final_units"]
        units[0] = _GetDict(units[0], events, where)
    elif where == "failure":
        failures = assessment["failed_units"]
        failures[0] = _GetDict(failures[0], events, where)
    elif where == "assessment":
        assessment = _GetDict(assessment, events, where)
    elif where == "mapping":
        entry["payload"]["segments"][0] = _GetMapping({"idx": 1}, events)
    elif where == "sequence":
        class Rows(list):
            def __iter__(self):
                events.append("rows_iter")
                return super().__iter__()
        entry["payload"]["segments"] = Rows(entry["payload"]["segments"])
    elif where == "integer":
        class Index(int):
            def __int__(self):
                events.append("int")
                return super().__int__()
        entry["payload"]["segments"][0]["idx"] = Index(1)
    elif where == "key":
        class Key:
            def __hash__(self):
                return hash("idx")
            def __eq__(self, other):
                events.append(("key_eq", other))
                return other == "idx"
        entry["payload"]["segments"][0] = {Key(): 1}
    else:
        raise AssertionError(where)
    assessment["failed_units"] *= 2
    return entry, assessment, events


@pytest.mark.parametrize("where", [
    "entry", "payload", "row", "unit", "failure", "assessment", "mapping",
    "sequence", "integer", "key",
])
def test_custom_reads_retain_original_call_order_and_count(monkeypatch, where):
    old_entry, old_assessment, old_events = _unusual_case(where)
    expected = _legacy_plan(monkeypatch, old_entry, old_assessment)
    entry, assessment, events = _unusual_case(where)
    assert post._source_focus_index_for_plan(entry, assessment) is None
    assert events == []
    actual = post._repair_scope_plan(entry, assessment)
    assert marshal.dumps(actual, 2) == marshal.dumps(expected, 2)
    assert events == old_events


def test_later_issue_conversion_cannot_leave_a_stale_source_index(monkeypatch):
    def case():
        entry, assessment = _case()
        events = []
        class Issue:
            def __str__(self):
                events.append("str_later_issue")
                entry["payload"]["segments"][1]["idx"] = 9
                return "endpoint_not_at_required_extremes"
        assessment["failed_units"].append({
            **assessment["failed_units"][0], "issue_types": [Issue()]
        })
        return entry, assessment, events

    old_entry, old_assessment, old_events = case()
    expected = _legacy_plan(monkeypatch, old_entry, old_assessment)
    entry, assessment, events = case()
    assert post._source_focus_index_for_plan(entry, assessment) is None
    assert events == []
    actual = post._repair_scope_plan(entry, assessment)
    assert marshal.dumps(actual, 2) == marshal.dumps(expected, 2)
    assert len(actual["scopes"]) == 1 and len(actual["blocked_issues"]) == 1
    assert events == old_events == ["str_later_issue"]


@pytest.mark.parametrize("matches_before_bad_unit", [False, True])
def test_later_bad_unit_keeps_first_match_short_circuit_and_exception_timing(
    monkeypatch, matches_before_bad_unit
):
    def case():
        entry, assessment = _case()
        events = []
        class BadId:
            def __int__(self):
                events.append("bad_id_int")
                raise ValueError("original bad unit id")
        entry["payload"]["final_units"][0]["final_unit_id"] = 1 if matches_before_bad_unit else 2
        entry["payload"]["final_units"].append({"final_unit_id": BadId()})
        return entry, assessment, events

    def run(use_legacy):
        entry, assessment, events = case()
        assert post._source_focus_index_for_plan(entry, assessment) is None
        assert not events
        try:
            result = (_legacy_plan(monkeypatch, entry, assessment) if use_legacy
                      else post._repair_scope_plan(entry, assessment))
            return ("returned", marshal.dumps(result, 2), events)
        except ValueError as exc:
            return (type(exc).__name__, str(exc), events)

    assert run(False) == run(True)
    assert run(False)[2] == ([] if matches_before_bad_unit else ["bad_id_int"])


@pytest.mark.parametrize("change", [
    "missing_start", "bad_start", "string_ids", "non_mapping_row",
    "missing_unit_id", "non_walk", "none_actual", "tuple_inputs",
])
def test_nonstandard_and_incomplete_inputs_match_original(monkeypatch, change):
    entry, assessment = _case()
    failure = assessment["failed_units"][0]
    if change == "missing_start":
        del failure["start_seg_idx"]
    elif change == "bad_start":
        failure["start_seg_idx"] = "not an index"
    elif change == "string_ids":
        failure["final_unit_id"] = "1"
        entry["payload"]["final_units"][0]["final_unit_id"] = "1"
    elif change == "non_mapping_row":
        entry["payload"]["segments"].insert(1, 7)
    elif change == "missing_unit_id":
        del entry["payload"]["final_units"][0]["final_unit_id"]
        failure["final_unit_id"] = -1
    elif change == "non_walk":
        entry["payload"]["final_units"][0]["unit_type"] = "boundary_pending"
    elif change == "none_actual":
        entry["payload"]["final_units"][0]["segment_indices"] = None
    elif change == "tuple_inputs":
        entry["payload"]["segments"] = tuple(entry["payload"]["segments"])
        entry["payload"]["final_units"] = tuple(entry["payload"]["final_units"])
        assessment["failed_units"] = tuple(assessment["failed_units"])
    before = marshal.dumps((entry, assessment), 2)
    def run(legacy):
        try:
            result = (_legacy_plan(monkeypatch, entry, assessment) if legacy
                      else post._repair_scope_plan(entry, assessment))
            return "returned", marshal.dumps(result, 2)
        except (KeyError, TypeError, ValueError) as exc:
            return type(exc).__name__, str(exc)
    assert run(False) == run(True)
    assert marshal.dumps((entry, assessment), 2) == before


def test_no_failures_do_not_read_entry(monkeypatch):
    entry = _GetDict({}, [], "entry")
    assessment = {"failed_units": [], "failed_contracts": []}
    assert post._repair_scope_plan(entry, assessment) == _legacy_plan(monkeypatch, entry, assessment)
    assert entry.events == []


def test_real_independent_failure_keeps_the_complete_plan(monkeypatch):
    from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization

    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    fixture = runpy.run_path(str(Path(__file__).with_name("test_confirmed_reverse_bsp_boundary.py")))
    # Real 19-source XAU prices with only the confirmation receipt damaged;
    # this is fault injection, not a naturally failing full-history candidate.
    with use_cold_full_initialization(enabled=True):
        entry = fixture["_classify"](fixture["_rows"]())
    entry["payload"]["final_units"][0]["completion_confirming_seg_idx"] = 999999
    assessment = post._entry_assessment(entry)
    assert assessment["audit_fail_count"] > 0
    assert post._source_focus_index_for_plan(entry, assessment) is not None
    before = marshal.dumps((entry, assessment), 2)
    assert marshal.dumps(post._repair_scope_plan(entry, assessment), 2) == marshal.dumps(
        _legacy_plan(monkeypatch, entry, assessment), 2
    )
    assert marshal.dumps((entry, assessment), 2) == before


@pytest.mark.parametrize("name", ["_unit_has_complete_source_focus", "_issue_scope_class"])
def test_replaced_functions_keep_their_original_calls_and_source_mutations(monkeypatch, name):
    original = getattr(post, name)
    def run(legacy):
        entry, assessment = _case()
        assessment["failed_units"] *= 2
        events = []
        if name == "_unit_has_complete_source_focus":
            def replacement(entry, failure):
                events.append("focus")
                return False
        else:
            def replacement(issue):
                events.append("issue")
                if len(events) == 2:
                    entry["payload"]["segments"][1]["idx"] = 9
                return original(issue)
        with monkeypatch.context() as patch:
            patch.setattr(post, name, replacement)
            assert post._source_focus_index_for_plan(entry, assessment) is None
            assert not events
            result = (_legacy_plan(monkeypatch, entry, assessment) if legacy
                      else post._repair_scope_plan(entry, assessment))
        return marshal.dumps(result, 2), events, marshal.dumps(entry, 2)
    assert run(False) == run(True)


@pytest.mark.parametrize("attribute", ["__code__", "__defaults__", "__kwdefaults__"])
def test_original_function_state_changes_disable_the_index(monkeypatch, attribute):
    entry, assessment = _case()
    original = post._unit_has_complete_source_focus
    def replacement(entry, failure):
        return False
    value = {"__code__": replacement.__code__, "__defaults__": (None,),
             "__kwdefaults__": {"unused": None}}[attribute]
    with monkeypatch.context() as patch:
        patch.setattr(original, attribute, value)
        assert not post._source_focus_functions_unchanged()
        assert post._source_focus_index_for_plan(entry, assessment) is None
        assert post._repair_scope_plan(entry, assessment) == _legacy_plan(monkeypatch, entry, assessment)


@pytest.mark.parametrize("name", [
    "_REBUILD_ONLY_ISSUE_MARKERS", "_LOCAL_STRUCTURE_ISSUES", "_BSP_OR_COMPLETION_ISSUE_MARKERS",
])
def test_unknown_marker_collection_is_not_speculatively_iterated(monkeypatch, name):
    def run(legacy):
        entry, assessment = _case()
        assessment["failed_units"][0]["issue_types"] = ["third_bsp"]
        events = []
        class Markers:
            def __iter__(self):
                events.append("iter")
                return iter(("third_bsp",))
            def __contains__(self, value):
                events.append(("contains", value))
                return False
        with monkeypatch.context() as patch:
            patch.setattr(post, name, Markers())
            assert not post._source_focus_functions_unchanged()
            assert post._source_focus_index_for_plan(entry, assessment) is None
            assert not events
            result = (_legacy_plan(monkeypatch, entry, assessment) if legacy
                      else post._repair_scope_plan(entry, assessment))
        return marshal.dumps(result, 2), events
    assert run(False) == run(True)


def test_temporary_classifier_replacement_invalidates_the_remaining_plan(monkeypatch):
    entry, assessment = _case()
    assessment["failed_units"] *= 3
    original_issue = post._issue_scope_class
    original_indexed = post._indexed_complete_source_focus
    indexed_calls = []
    def temporary_issue(issue):
        entry["payload"]["segments"][1]["idx"] = 9
        # A check only after this call would miss the temporary replacement.
        monkeypatch.setattr(post, "_issue_scope_class", original_issue)
        return original_issue(issue)
    def indexed(index, failure):
        indexed_calls.append(1)
        result = original_indexed(index, failure)
        monkeypatch.setattr(post, "_issue_scope_class", temporary_issue)
        return result
    monkeypatch.setattr(post, "_indexed_complete_source_focus", indexed)
    result = post._repair_scope_plan(entry, assessment)
    assert indexed_calls == [1]
    assert len(result["scopes"]) == 1 and len(result["blocked_issues"]) == 2
    assert post._issue_scope_class is original_issue


@pytest.mark.parametrize("location", ["failure_idx", "source_idx", "proof_idx", "actual_indices", "issue"])
def test_metaclass_equality_is_not_called_by_index_eligibility(monkeypatch, location):
    def case():
        entry, assessment = _case()
        events = []
        class Meta(type):
            def __eq__(self, other):
                events.append("metaclass_eq")
                raise AssertionError("type eligibility executed custom equality")
            __hash__ = type.__hash__
        class Number(metaclass=Meta):
            def __int__(self):
                events.append("int")
                return 1
            def __str__(self):
                events.append("str")
                return "endpoint_not_at_required_extremes"
        class Indices(metaclass=Meta):
            def __iter__(self):
                events.append("iter")
                return iter((1, 2, 3))
        if location == "failure_idx":
            assessment["failed_units"][0]["start_seg_idx"] = Number()
        elif location == "source_idx":
            entry["payload"]["segments"][0]["idx"] = Number()
        elif location == "proof_idx":
            assessment["failed_units"][0]["read_only_proof_segment_indices"] = [Number()]
        elif location == "actual_indices":
            entry["payload"]["final_units"][0]["segment_indices"] = Indices()
        else:
            assessment["failed_units"][0]["issue_types"] = [Number()]
        return entry, assessment, events
    def run(legacy):
        entry, assessment, events = case()
        assert post._source_focus_index_for_plan(entry, assessment) is None
        assert events == []
        result = (_legacy_plan(monkeypatch, entry, assessment) if legacy
                  else post._repair_scope_plan(entry, assessment))
        return marshal.dumps(result, 2), events
    assert run(False) == run(True)
