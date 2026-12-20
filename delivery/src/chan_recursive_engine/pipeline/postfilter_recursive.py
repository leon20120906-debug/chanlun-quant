"""Production native-first recursive classification with hard-failure repair.

This module performs one canonical classification per level without the V53
global R2/R3 search when the production dispatcher has proved a complete,
unfrozen cold or rule-change-rebaseline scope.
Only an independently reconstructed hard audit/recursive-contract failure may
open the classifier-owned, current-graph path alternatives for that level.
Endpoint quality proofs are reported but never trigger or rank a repair.
"""
from __future__ import annotations

from contextlib import ExitStack
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import json
import math
from numbers import Real
from typing import Any, Callable, Mapping, Sequence

from .deferred_completion_selection import (
    active_completion_selection_prefix,
    capture_completion_frontier,
    use_completion_selection_prefix,
)
from .final_walk_audit import audit_final_same_level_walks
from .real_endpoint_selection import prove_entry_completed_endpoints
from .recursive_deferred_refinement import (
    cold_unfrozen_selection_allowed,
    try_cold_completed_block_refinement,
)
from .same_level_recursive import (
    _V60_OBSERVATION_EXPLICIT_FIELDS,
    _classify_recursive_level as _native_classify_recursive_level,
    canonicalize_root_l0_segments,
)
from .postfilter_level_memo import active_postfilter_level_memo
from .postfilter_assessment_receipt import (
    _EntryAssessmentReceipt,
    assess_with_private_receipt,
)


POLICY_VERSION = "v54_native_then_typed_terminal_residual_postfilter_v1"
_SUFFIX_EXECUTION_SINK: ContextVar[dict[str, Any] | None] = ContextVar(
    "postfilter_suffix_execution_sink", default=None
)


def _classify_recursive_level(
    current_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    level_name: str,
    _memoize_native: bool = False,
    _memo_frontier: dict[str, Any] | None = None,
    _memo_token_sink: list[tuple[str, bytes, str] | None] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    sink = _SUFFIX_EXECUTION_SINK.get()
    normalized_level = str(level_name).upper()
    if sink is not None:
        sink.setdefault("classifier_calls", []).append(normalized_level)

    memo = active_postfilter_level_memo() if _memoize_native else None
    capture_requested = _memo_frontier is not None

    def compute() -> dict[str, Any]:
        if sink is not None:
            sink.setdefault("full_classifier_computes", []).append(
                normalized_level
            )
        captured: dict[str, Any] = {}
        with ExitStack() as stack:
            if capture_requested:
                stack.enter_context(
                    capture_completion_frontier(normalized_level, captured)
                )
            entry = _native_classify_recursive_level(
                current_segments,
                symbol=symbol,
                level_name=level_name,
                **kwargs,
            )
        return {"entry": entry, "frontier": captured}

    if memo is None:
        product = compute()
        token = None
    else:
        from .l0_whole_priority import RULE_VERSION, selected_endpoint_policy, selected_l0_ruleset
        from .v26_tail_scope import tail_scope_memo_binding

        product, token = memo.execute(
            level=normalized_level,
            identity={
                "policy_version": POLICY_VERSION,
                "classifier_rule_version": RULE_VERSION,
                "ruleset": selected_l0_ruleset(),
                "endpoint_policy": selected_endpoint_policy(),
                "tail_scope": tail_scope_memo_binding(),
                "symbol": str(symbol),
                "level_name": normalized_level,
                "current_segments": list(current_segments),
                "selection_prefix": active_completion_selection_prefix(
                    normalized_level
                ),
                "capture_frontier": bool(capture_requested),
                "classifier_kwargs": kwargs,
            },
            compute=compute,
        )
    if _memo_token_sink is not None:
        _memo_token_sink.append(token)
    if capture_requested:
        _memo_frontier.clear()
        _memo_frontier.update(product.get("frontier") or {})
    return product["entry"]
_REQUIRED_CONTRACTS = (
    "no_internal_residual",
    "pending_only_at_physical_right",
    "no_internal_pending_gap",
    "confirmed_plus_pending_exactly_covers_input",
    "no_even_confirmed_unit",
    "no_same_direction_adjacent_walk",
    "l1_projection_sequence_valid",
    "projected_count_matches_final_walks",
    "projected_direction_matches_source_walk",
    "only_edge_nonprojectable_walks",
)

_LOCAL_STRUCTURE_ISSUES = frozenset(
    {
        "walk_segment_count_lt_3",
        "walk_segment_count_even",
        "center_segment_count_gte_9",
        "entry_contains_complete_center",
        "inter_center_connector_contains_complete_center",
        "terminal_leave_contains_complete_center",
        "connector_only_walk_contains_complete_center",
        "center_dd_gg_overlap",
        "forming_no_legal_role_frontier",
        "later_center_overlaps_initial_extreme_segment",
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "illegal_segment_count",
        "first_last_segment_direction_mismatch",
        "net_direction_mismatch",
        "left_boundary_start_not_directional_extreme",
        "endpoint_not_at_required_extremes",
        "endpoint_not_at_relative_terminal_extreme",
        "forming_walk_origin_not_directional_p1_p2_extreme",
    }
)


def _quality_frontier_revision(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()
_BSP_OR_COMPLETION_ISSUE_MARKERS = (
    "third_bsp",
    "completion_confirmation",
    "reverse_origin",
    "confirmed_reverse_walk_breaks_origin",
    "terminal_pending_reverse_confirmation",
)
_REBUILD_ONLY_ISSUE_MARKERS = (
    "source",
    "unconfirmed",
    "not_contiguous",
    "unknown",
    "index",
    "binding",
    "unverifiable",
    "witness_mismatch",
    "evidence_mismatch",
    "evidence_invalid",
    "diagnostic_contract_invalid",
)
_PROOF_INDEX_KEYS = frozenset(
    {
        "segment_indices",
        "source_segment_indices",
        "source_candidate_global_indices",
        "source_center_core_global_indices",
        "member_segment_indices",
        "leave_segment_indices",
        "waiting_segment_indices",
        "reverse_structure_range",
        "confirmation_root_range",
    }
)


def _collect_proof_indices(
    value: Any,
    *,
    valid_indices: frozenset[int],
    parent_key: str = "",
) -> set[int]:
    """Extract only explicit source-index witnesses from audit evidence."""
    found: set[int] = set()
    if isinstance(value, Mapping):
        for raw_key, child in value.items():
            key = str(raw_key)
            found.update(
                _collect_proof_indices(
                    child,
                    valid_indices=valid_indices,
                    parent_key=key,
                )
            )
        return found
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for child in value:
            found.update(
                _collect_proof_indices(
                    child,
                    valid_indices=valid_indices,
                    parent_key=parent_key,
                )
            )
        return found
    key_is_source_index = (
        parent_key in _PROOF_INDEX_KEYS
        or parent_key.endswith("_seg_idx")
        or parent_key.endswith("_global_idx")
    )
    if key_is_source_index and isinstance(value, int) and value in valid_indices:
        found.add(int(value))
    return found


try:
    from ._candidate_binding import proof_positions as _proof_positions
except (ImportError, OSError):
    _proof_positions = None
_NATIVE_COLLECT = (_collect_proof_indices, _collect_proof_indices.__code__, deepcopy)
_NATIVE_KEYS = _PROOF_INDEX_KEYS


def _read_proof_positions(failures, source_indices):
    # Only the private audit results are read. The source membership test
    # still uses the exact indices from this entry, including any holes.
    if (_proof_positions is None or _collect_proof_indices is not _NATIVE_COLLECT[0]
            or _collect_proof_indices.__code__ is not _NATIVE_COLLECT[1]
            or deepcopy is not _NATIVE_COLLECT[2] or _PROOF_INDEX_KEYS is not _NATIVE_KEYS
            or type(failures) is not list or not 8 <= len(failures) <= 16384
            or not all(type(i) is int for i in source_indices)
            or not all(type(t) is dict and all(type(k) is str for k in t) for t in failures)):
        return None
    # The five outer keys are not themselves index keys. A tuple of the
    # original five subtrees therefore has exactly the same leaf semantics.
    evidence = [(row.get("centers"), row.get("third_bsp_events"),
                 row.get("third_bsp_return_events"), row.get("reverse_origin_audit"),
                 row.get("v27_completion_confirmation_audit")) for row in failures]
    index_lists = _proof_positions(evidence, tuple(_PROOF_INDEX_KEYS))
    if index_lists is None:
        return None
    return [[idx for idx in indices if idx in source_indices] for indices in index_lists]


def _entry_assessment(entry: Mapping[str, Any]) -> dict[str, Any]:
    audit = audit_final_same_level_walks(entry["payload"])
    source_indices = frozenset(
        int(row["idx"])
        for row in (entry.get("payload") or {}).get("segments") or []
        if isinstance(row, Mapping) and isinstance(row.get("idx"), int)
    )
    validation = dict(entry.get("validation") or {})
    failed_contracts = [
        name for name in _REQUIRED_CONTRACTS if validation.get(name) is not True
    ]
    failed_units = []
    failures = audit.get("failed_units") or []
    positions = _read_proof_positions(failures, source_indices)
    for number, row in enumerate(failures):
        if positions is None:
            scope_evidence = {
                "centers": deepcopy(row.get("centers") or []),
                "third_bsp_events": deepcopy(row.get("third_bsp_events") or []),
                "third_bsp_return_events": deepcopy(
                    row.get("third_bsp_return_events") or []
                ),
                "reverse_origin_audit": deepcopy(row.get("reverse_origin_audit") or {}),
                "completion_confirmation_audit": deepcopy(
                    row.get("v27_completion_confirmation_audit") or {}
                ),
            }
            indices = sorted(_collect_proof_indices(scope_evidence, valid_indices=source_indices))
        else:
            indices = positions[number]
        failed_units.append({
            "final_unit_id": int(row.get("final_unit_id", -1)),
            "start_seg_idx": int(row.get("start_seg_idx", -1)),
            "end_seg_idx": int(row.get("end_seg_idx", -1)),
            "direction": str(row.get("direction") or ""),
            "issue_types": [str(value) for value in row.get("issue_types") or []],
            "read_only_proof_segment_indices": indices,
        })
    quality = prove_entry_completed_endpoints(entry)
    return {
        "hard_clean": int(audit.get("fail_count") or 0) == 0 and not failed_contracts,
        "audit_fail_count": int(audit.get("fail_count") or 0),
        "audit_issue_counts": dict(audit.get("issue_counts") or {}),
        "failed_units": failed_units,
        "failed_contracts": failed_contracts,
        "endpoint_quality": {
            "completed_walk_count": int(quality.get("completed_walk_count") or 0),
            "strict_same_level_failure_count": int(
                quality.get("strict_same_level_failure_count") or 0
            ),
            "strict_full_source_failure_count": int(
                quality.get("strict_full_source_failure_count") or 0
            ),
            "quality_only_never_triggers_reclassification": True,
        },
    }


def _completed_prefix(entry: Mapping[str, Any]) -> tuple[tuple[int, int], ...]:
    return tuple(
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in (entry.get("payload") or {}).get("final_units") or []
        if row.get("unit_type") == "walk"
        and row.get("completion_state") == "complete"
    )


def _frontier_selected_prefix(frontier: Mapping[str, Any]) -> tuple[tuple[int, int], ...]:
    return tuple(
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in frontier.get("selected_path") or []
        if row.get("is_walk") is True
    )


def _alternative_prefix(raw: Mapping[str, Any]) -> tuple[tuple[int, int], ...]:
    result: list[tuple[int, int]] = []
    pending_seen = False
    for row in raw.get("path") or []:
        if row.get("is_walk") is not True:
            pending_seen = True
            continue
        if pending_seen:
            return ()
        result.append((int(row["start_seg_idx"]), int(row["end_seg_idx"])))
    return tuple(result)


def _changed_interval(
    before: Sequence[tuple[int, int]], after: Sequence[tuple[int, int]]
) -> tuple[int, int] | None:
    left = 0
    while left < min(len(before), len(after)) and before[left] == after[left]:
        left += 1
    if left == len(before) == len(after):
        return None
    right = 0
    while (
        right < len(before) - left
        and right < len(after) - left
        and before[len(before) - 1 - right] == after[len(after) - 1 - right]
    ):
        right += 1
    changed = [
        *before[left : len(before) - right if right else len(before)],
        *after[left : len(after) - right if right else len(after)],
    ]
    if not changed:
        return None
    return min(edge[0] for edge in changed), max(edge[1] for edge in changed)


def _entry_partition(entry: Mapping[str, Any]) -> tuple[tuple[Any, ...], ...]:
    return tuple(
        (
            int(row["start_seg_idx"]),
            int(row["end_seg_idx"]),
            str(row.get("unit_type") or ""),
            str(row.get("direction") or ""),
            str(row.get("completion_state") or ""),
            tuple(int(value) for value in row.get("segment_indices") or ()),
        )
        for row in (entry.get("payload") or {}).get("final_units") or []
    )


def _entry_changed_interval(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> tuple[int, int] | None:
    old = _entry_partition(before)
    new = _entry_partition(after)
    left = 0
    while left < min(len(old), len(new)) and old[left] == new[left]:
        left += 1
    if left == len(old) == len(new):
        return None
    right = 0
    while (
        right < len(old) - left
        and right < len(new) - left
        and old[len(old) - 1 - right] == new[len(new) - 1 - right]
    ):
        right += 1
    changed = [
        *old[left : len(old) - right if right else len(old)],
        *new[left : len(new) - right if right else len(new)],
    ]
    if not changed:
        return None
    return min(int(row[0]) for row in changed), max(int(row[1]) for row in changed)


def _issue_scope_class(issue: str) -> str:
    normalized = str(issue).lower()
    if any(marker in normalized for marker in _REBUILD_ONLY_ISSUE_MARKERS):
        return "same_source_rebuild_only"
    if normalized in _LOCAL_STRUCTURE_ISSUES:
        return "local_structure"
    if any(marker in normalized for marker in _BSP_OR_COMPLETION_ISSUE_MARKERS):
        return "bsp_or_completion_boundary"
    return "unsupported_unknown_hard_issue"


def _unit_has_complete_source_focus(
    entry: Mapping[str, Any], failure: Mapping[str, Any]
) -> bool:
    payload = entry.get("payload") or {}
    source_order = [
        int(row["idx"])
        for row in payload.get("segments") or []
        if isinstance(row, Mapping) and isinstance(row.get("idx"), int)
    ]
    positions = {value: position for position, value in enumerate(source_order)}
    start = int(failure["start_seg_idx"])
    end = int(failure["end_seg_idx"])
    if start not in positions or end not in positions or positions[start] > positions[end]:
        return False
    unit = next(
        (
            row
            for row in payload.get("final_units") or []
            if int(row.get("final_unit_id", -1)) == int(failure["final_unit_id"])
        ),
        None,
    )
    if not isinstance(unit, Mapping) or unit.get("unit_type") != "walk":
        return False
    expected = source_order[positions[start] : positions[end] + 1]
    actual = [int(value) for value in unit.get("segment_indices") or []]
    return bool(expected) and actual == expected


_SOURCE_FOCUS_NATIVE_FUNCTIONS = (_unit_has_complete_source_focus, _issue_scope_class)
_SOURCE_FOCUS_NATIVE_FUNCTION_STATE = tuple(
    (function.__code__, function.__defaults__, function.__kwdefaults__)
    for function in _SOURCE_FOCUS_NATIVE_FUNCTIONS
)


def _source_focus_functions_unchanged() -> bool:
    for current, original, state in zip(
        (_unit_has_complete_source_focus, _issue_scope_class),
        _SOURCE_FOCUS_NATIVE_FUNCTIONS,
        _SOURCE_FOCUS_NATIVE_FUNCTION_STATE,
    ):
        if (current is not original or current.__code__ is not state[0]
                or current.__defaults__ is not state[1]
                or current.__kwdefaults__ is not state[2]):
            return False
    # The issue classifier is a pure reader only with ordinary immutable
    # marker collections. Never iterate an unknown collection to qualify it.
    for markers in (
        _REBUILD_ONLY_ISSUE_MARKERS, _LOCAL_STRUCTURE_ISSUES,
        _BSP_OR_COMPLETION_ISSUE_MARKERS,
    ):
        kind = type(markers)
        if kind is not tuple and kind is not frozenset:
            return False
        if any(type(marker) is not str for marker in markers):
            return False
    return True


def _source_focus_index_for_plan(
    entry: Mapping[str, Any], assessment: Mapping[str, Any]
) -> tuple[list[int], dict[int, int], dict[int, dict[str, Any]]] | None:
    """Index one callback-free plan; unusual inputs retain the original reads.

    Inspect types before reading fields or converting values. In particular,
    scanning a later malformed unit here must not raise before the original
    first-match search would reach it. Every later failure's issue/proof reads
    are also checked: a custom conversion could otherwise mutate the source
    between uses of this private index.
    """
    if not _source_focus_functions_unchanged():
        return None

    def plain_dict(value: Any) -> bool:
        return type(value) is dict and all(type(key) is str for key in value)

    def plain_sequence(value: Any, kinds: tuple[type, ...]) -> bool:
        return value is None or (
            (type(value) is list or type(value) is tuple)
            and all(any(type(item) is kind for kind in kinds) for item in value)
        )

    if not plain_dict(entry) or not plain_dict(assessment):
        return None
    failures = assessment.get("failed_units")
    if type(failures) is not list and type(failures) is not tuple:
        return None
    if not plain_sequence(assessment.get("failed_contracts"), (str,)):
        return None
    for failure in failures:
        if not plain_dict(failure):
            return None
        if any(type(failure.get(key)) is not int and type(failure.get(key)) is not bool for key in (
            "start_seg_idx", "end_seg_idx", "final_unit_id"
        )):
            return None
        if (not plain_sequence(failure.get("issue_types"), (str,))
                or not plain_sequence(
                    failure.get("read_only_proof_segment_indices"), (int, bool)
                )):
            return None

    payload = entry.get("payload")
    if not plain_dict(payload):
        return None
    rows = payload.get("segments")
    units = payload.get("final_units")
    if ((type(rows) is not list and type(rows) is not tuple)
            or (type(units) is not list and type(units) is not tuple)):
        return None
    source_order: list[int] = []
    for row in rows:
        if not plain_dict(row):
            return None
        source_idx = row.get("idx")
        if type(source_idx) is not int and type(source_idx) is not bool:
            return None
        source_order.append(int(source_idx))
    units_by_id: dict[int, dict[str, Any]] = {}
    for unit in units:
        if not plain_dict(unit):
            return None
        unit_id = unit.get("final_unit_id", -1)
        unit_type = unit.get("unit_type")
        if ((type(unit_id) is not int and type(unit_id) is not bool)
                or (unit_type is not None and type(unit_type) is not str)
                or not plain_sequence(unit.get("segment_indices"), (int, bool))):
            return None
        # The old next(...) search keeps the first matching unit, including
        # bool/int IDs. Source positions below deliberately keep the last.
        units_by_id.setdefault(int(unit_id), unit)
    positions = {value: position for position, value in enumerate(source_order)}
    return source_order, positions, units_by_id


def _indexed_complete_source_focus(
    index: tuple[list[int], dict[int, int], dict[int, dict[str, Any]]],
    failure: Mapping[str, Any],
) -> bool:
    source_order, positions, units_by_id = index
    start = int(failure["start_seg_idx"])
    end = int(failure["end_seg_idx"])
    if start not in positions or end not in positions or positions[start] > positions[end]:
        return False
    unit = units_by_id.get(int(failure["final_unit_id"]))
    if unit is None or unit.get("unit_type") != "walk":
        return False
    expected = source_order[positions[start] : positions[end] + 1]
    actual = [int(value) for value in unit.get("segment_indices") or []]
    return bool(expected) and actual == expected


def _repair_scope_plan(
    entry: Mapping[str, Any], assessment: Mapping[str, Any]
) -> dict[str, Any]:
    """Authorize only issue-specific writes; never infer a generic R3 cone."""
    scopes: list[dict[str, Any]] = []
    blocked_issues: list[dict[str, Any]] = []
    focus_index = None
    focus_index_checked = False
    if assessment.get("failed_contracts"):
        blocked_issues.append(
            {
                "issue_class": "recursive_contract_or_projection_binding",
                "issues": list(assessment["failed_contracts"]),
                "reason": "contract_failure_has_no_proven_partition_write_scope",
            }
        )
    for failure in assessment.get("failed_units") or []:
        if focus_index is not None and not _source_focus_functions_unchanged():
            # Check before calling a replacement issue classifier too: it may
            # mutate the source and restore its original global binding.
            focus_index = None
        issues = [str(value) for value in failure.get("issue_types") or []]
        classes = {_issue_scope_class(issue) for issue in issues}
        if not focus_index_checked:
            focus_index = _source_focus_index_for_plan(entry, assessment)
            focus_index_checked = True
        if focus_index is not None and not _source_focus_functions_unchanged():
            # Once invalidated, keep the original helper for this whole plan.
            focus_index = None
        has_source_focus = (
            _unit_has_complete_source_focus(entry, failure)
            if focus_index is None else _indexed_complete_source_focus(focus_index, failure)
        )
        if not has_source_focus:
            blocked_issues.append(
                {
                    "failed_unit_id": int(failure["final_unit_id"]),
                    "issue_class": "source_or_index_binding",
                    "issues": issues,
                    "reason": "failed_walk_complete_source_focus_cannot_be_proven",
                }
            )
            continue
        non_searchable = classes & {
            "same_source_rebuild_only",
            "unsupported_unknown_hard_issue",
        }
        if non_searchable:
            blocked_issues.append(
                {
                    "failed_unit_id": int(failure["final_unit_id"]),
                    "issue_class": sorted(non_searchable),
                    "issues": issues,
                    "reason": "issue_may_not_be_repaired_by_partition_search",
                }
            )
            continue
        proof_indices = [
            int(value)
            for value in failure.get("read_only_proof_segment_indices") or []
        ]
        if "bsp_or_completion_boundary" in classes and not proof_indices:
            blocked_issues.append(
                {
                    "failed_unit_id": int(failure["final_unit_id"]),
                    "issue_class": "bsp_or_completion_boundary",
                    "issues": issues,
                    "reason": "unsupported_scope_blocked_no_confirmation_witness",
                }
            )
            continue
        start = int(failure["start_seg_idx"])
        end = int(failure["end_seg_idx"])
        scopes.append(
            {
                "failed_unit_id": int(failure["final_unit_id"]),
                "issue_types": issues,
                "issue_classes": sorted(classes),
                "write_start_seg_idx": start,
                "write_end_seg_idx": end,
                "read_only_proof_segment_indices": proof_indices,
                "boundary_write_expanded": False,
                "policy": (
                    "failed_walk_complete_source_only; confirmation/BSP witnesses "
                    "outside the walk are read-only"
                ),
            }
        )
    return {
        "scopes": scopes,
        "blocked_issues": blocked_issues,
        "all_failures_searchable": bool(scopes) and not blocked_issues,
    }


def _in_one_scope(interval: tuple[int, int], scopes: Sequence[Mapping[str, Any]]) -> bool:
    return any(
        int(scope["write_start_seg_idx"]) <= interval[0]
        and interval[1] <= int(scope["write_end_seg_idx"])
        for scope in scopes
    )


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return tuple(sorted((str(key), _freeze(child)) for key, child in value.items()))
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return tuple(_freeze(child) for child in value)
    if isinstance(value, set):
        return tuple(sorted(_freeze(child) for child in value))
    return value


def _outside_signatures(
    entry: Mapping[str, Any], interval: tuple[int, int]
) -> tuple[tuple[Any, ...], ...]:
    """Protect scope-external geometry, roots, envelopes and completion meaning."""
    payload = entry.get("payload") or {}
    source_by_idx = {
        int(row["idx"]): row
        for row in payload.get("segments") or []
        if isinstance(row, Mapping) and isinstance(row.get("idx"), int)
    }
    source_fields = (
        "idx",
        "begin_idx",
        "end_idx",
        "t1",
        "t2",
        "p1",
        "p2",
        "low",
        "high",
        "dir",
        "direction",
        "is_sure",
        "source_level",
        "source_level_local_indices",
        "source_root_l0_segment_indices",
        "source_layer",
    )
    unit_fields = (
        "start_seg_idx",
        "end_seg_idx",
        "unit_type",
        "direction",
        "completion_state",
        "is_sure",
        "start_price",
        "end_price",
        "segment_indices",
        "source_layer",
        "source_atoms_all_confirmed",
        "full_source_range_retained",
        "strict_root_eligible",
        "root_qualification",
        "completion_confirming_seg_idx",
        "completion_confirmation_witness",
    )
    signatures: list[tuple[Any, ...]] = []
    outside_root_identities: set[tuple[int, ...]] = set()
    for unit in payload.get("final_units") or []:
        start, end = int(unit["start_seg_idx"]), int(unit["end_seg_idx"])
        if not (end < interval[0] or start > interval[1]):
            continue
        indices = [int(value) for value in unit.get("segment_indices") or []]
        source_rows = [source_by_idx[value] for value in indices if value in source_by_idx]
        roots = tuple(
            tuple(int(root) for root in row.get("source_root_l0_segment_indices") or [row["idx"]])
            for row in source_rows
        )
        flat_roots = tuple(root for row_roots in roots for root in row_roots)
        outside_root_identities.add(flat_roots)
        envelope = (
            min((float(row["low"]) for row in source_rows if row.get("low") is not None), default=None),
            max((float(row["high"]) for row in source_rows if row.get("high") is not None), default=None),
        )
        source_geometry = tuple(
            _freeze({key: row.get(key) for key in source_fields if key in row})
            for row in source_rows
        )
        signatures.append(
            (
                "unit",
                _freeze({key: unit.get(key) for key in unit_fields if key in unit}),
                source_geometry,
                roots,
                envelope,
            )
        )
    for row in entry.get("formal_next_segments") or []:
        roots = tuple(
            int(value) for value in row.get("source_root_l0_segment_indices") or []
        )
        if roots in outside_root_identities:
            normalized = {
                key: value
                for key, value in row.items()
                if key not in {"idx", "name", "source_final_unit_id", "source_final_unit_label"}
            }
            signatures.append(("formal_projection", roots, _freeze(normalized)))
    return tuple(signatures)


def _known_selection_rejection(error: RuntimeError) -> bool:
    text = str(error)
    return text.startswith("deferred_completion_selection_rejected:") or text == (
        "terminal pending reverse completion lost its exact pending suffix"
    )


_TERMINAL_DDGG_PROOF = "center_dd_gg_overlap_unabsorbable_pair_proof"
_TERMINAL_STRUCTURAL_RESIDUAL_ISSUES = frozenset(
    {
        _TERMINAL_DDGG_PROOF,
        "center_dd_gg_overlap",
        "center_segment_count_gte_9",
        "confirmed_reverse_walk_breaks_origin",
        "entry_contains_complete_center",
        "forming_no_legal_role_frontier",
        "forming_walk_origin_not_directional_p1_p2_extreme",
        "inter_center_connector_contains_complete_center",
        "no_hard_clean_structural_completion_path_in_source_closure",
        "no_legal_rightmost_forming_partition",
        "third_bsp_return_to_center_after_confirmation",
        "third_bsp_reverse_boundary_overrun",
        "unknown_forming_kind",
        "unresolved_atoms_are_not_a_forming_walk",
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
    }
)


def _trusted_complete_projected_rows(rows: Sequence[Mapping[str, Any]]) -> bool:
    """Prove a complete higher-level source closure without filling fields."""
    if not rows:
        return False
    indices: list[int] = []
    prior_root_end: int | None = None
    for row in rows:
        if not isinstance(row, Mapping) or type(row.get("idx")) is not int:
            return False
        indices.append(int(row["idx"]))
        if row.get("is_sure") is not True:
            return False
        values: dict[str, float] = {}
        for field in ("low", "high", "p1", "p2"):
            value = row.get(field)
            if isinstance(value, bool) or not isinstance(value, Real):
                return False
            numeric = float(value)
            if not math.isfinite(numeric):
                return False
            values[field] = numeric
        if (
            values["low"] > values["high"]
            or values["low"] > min(values["p1"], values["p2"])
            or values["high"] < max(values["p1"], values["p2"])
        ):
            return False
        if not str(row.get("t1") or "") or not str(row.get("t2") or ""):
            return False
        if type(row.get("source_final_unit_id")) is not int:
            return False
        local_indices = row.get("source_level_local_indices")
        if (
            not isinstance(local_indices, Sequence)
            or isinstance(local_indices, (str, bytes, bytearray))
            or not local_indices
            or any(type(value) is not int for value in local_indices)
        ):
            return False
        roots = row.get("source_root_l0_segment_indices")
        if (
            not isinstance(roots, Sequence)
            or isinstance(roots, (str, bytes, bytearray))
            or not roots
            or any(type(value) is not int for value in roots)
        ):
            return False
        root_values = [int(value) for value in roots]
        if root_values != sorted(set(root_values)):
            return False
        if prior_root_end is not None and root_values[0] <= prior_root_end:
            return False
        prior_root_end = root_values[-1]
    return indices == list(range(indices[0], indices[0] + len(indices)))


def _verified_terminal_overlap_anchor(
    entry: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Recover only the unprotected suffix of an otherwise blocked full domain."""
    from .confirmed_reverse_bsp_boundary import (
        _event_key, completion_available_frontier, confirmed_reverse_bsp_cuts,
    )
    from .final_walk_audit import _build_v27_completion_audit_replay
    from .l0_third_bsp import L0ThirdBspContext
    from .l0_whole_priority import (
        RULE_VERSION, _new_v28_endpoint_proof_cache, stable_terminal_unabsorbable_ddgg_witness,
    )

    payload = entry["payload"]
    level = entry.get("level")
    tail = (payload.get("whole_priority_diagnostics") or {}).get("tail_window_optimization") or {}
    if (
        level not in ("L1", "L2", "L3")
        or payload.get("base_level") != level
        or payload.get("rule_version") != RULE_VERSION
        or (payload.get("rules") or {}).get("endpoint_policy") != "legacy_compatible"
        or tail.get("status") != "scope_unresolved"
        or not tail.get("confirmed_reverse_bsp_cut_ranges")
        or not cold_unfrozen_selection_allowed(rows, level)
        or stable_terminal_unabsorbable_ddgg_witness(
            rows, allow_failed_breakout_return=True,
        ) is None
    ):
        return None

    # A label on the blocked unit or a stored cut alone is not evidence.
    # Rebuild the audit graph on all confirmed sources, then replay each
    # selected reverse BSP only through its original confirmation.
    context = L0ThirdBspContext(rows, protect_origin_prefix=True)
    by_idx = {row["idx"]: row for row in rows}
    replay = _build_v27_completion_audit_replay(
        rows, replay_start_seg_idx=rows[0]["idx"], replay_end_seg_idx=rows[-1]["idx"],
        domain_start_seg_idx=rows[0]["idx"], endpoint_policy="legacy_compatible",
        third_bsp_context=context, retained_source_edges=(), base_level=level,
        segment_by_idx=by_idx, proof_cache=_new_v28_endpoint_proof_cache(
            rows, third_bsp_context=context, segment_by_idx=by_idx,
        ),
        allow_single_center_one_sided_directional_endpoint=True,
    )
    cuts = confirmed_reverse_bsp_cuts(
        replay["source_rows"], replay["completed_graph"], window_start=0,
        level=level, cold_scope=True, has_physical_suffix=False, independent_replay=True,
    )
    ranges = [[rows[a]["idx"], rows[b - 1]["idx"]] for a, b in cuts]
    if not cuts or ranges != tail["confirmed_reverse_bsp_cut_ranges"]:
        return None
    evidence = []
    through = rows[0]["idx"]
    for a, b in cuts:
        witness = replay["confirmations"].get((a, b))
        events = [
            event for edge in replay["completed_graph"].get(a, ())
            if edge["end_offset"] == b - 1
            for event in edge.get("third_bsp_events") or ()
            if _event_key(event) and event["cut_extreme_global_idx"] == rows[b - 1]["idx"]
        ]
        if not witness or not events:
            return None
        through = max(through, completion_available_frontier(witness),
                      *(event["confirm_global_idx"] for event in events))
        evidence.append({
            "range": [rows[a]["idx"], rows[b - 1]["idx"]],
            "completion": deepcopy(witness),
            "events": [_event_key(event) for event in events],
        })
    if through not in by_idx or through >= rows[-1]["idx"]:
        return None
    return {"protected_through": through, "cuts": evidence}


def _protected_cut_preserved(
    scope: Mapping[str, Any], child: Mapping[str, Any], parent: Mapping[str, Any],
    trial_child: Mapping[str, Any], trial_parent: Mapping[str, Any] | None,
) -> bool:
    anchor = scope.get("overlap_anchor")
    if not anchor:
        return True
    from .confirmed_reverse_bsp_boundary import _event_key
    from .recursive_residual_reselection import source_identity_equal

    through = anchor["protected_through"]

    def prefix(rows):
        return [r for r in rows if r["idx"] <= through]

    if not source_identity_equal(prefix(child["formal_next_segments"]),
                                 prefix(trial_child["formal_next_segments"])):
        return False
    if trial_parent is None:
        return True
    if not source_identity_equal(prefix(parent["payload"]["segments"]),
                                 prefix(trial_parent["payload"]["segments"])):
        return False
    completed = {
        (u["start_seg_idx"], u["end_seg_idx"]): u
        for u in trial_parent["payload"]["final_units"]
        if u.get("unit_type") == "walk" and u.get("completion_state") == "complete"
        and u.get("is_sure") is True
    }
    for proof in anchor["cuts"]:
        unit = completed.get(tuple(proof["range"]))
        if not unit or not source_identity_equal(
            proof["completion"], unit.get("completion_confirmation_witness")
        ):
            return False
        events = [_event_key(e) for e in unit.get("third_bsp_events") or ()]
        if not all(key in events for key in proof["events"]):
            return False
    return True


def _terminal_structural_residual_scope(
    entry: Mapping[str, Any], assessment: Mapping[str, Any]
) -> dict[str, Any]:
    """Recognize only one trusted terminal structural residual."""
    result: dict[str, Any] = {
        "eligible": False,
        "policy": "unique_trusted_terminal_structural_residual_for_V51_only",
    }
    if list(assessment.get("failed_contracts") or []) != ["no_internal_residual"]:
        result["reason"] = "failed_contracts_are_not_only_no_internal_residual"
        return result
    failures = list(assessment.get("failed_units") or [])
    if int(assessment.get("audit_fail_count") or 0) != 1 or len(failures) != 1:
        result["reason"] = "residual_failure_is_not_unique"
        return result
    failure = failures[0]
    issues = {str(value) for value in failure.get("issue_types") or []}
    if (
        not issues
        or not issues <= _TERMINAL_STRUCTURAL_RESIDUAL_ISSUES
        or "unresolved_atoms_are_not_a_forming_walk" not in issues
        or "no_hard_clean_structural_completion_path_in_source_closure" not in issues
    ):
        result["reason"] = "residual_issue_set_is_not_the_bounded_structural_case"
        return result
    payload = entry.get("payload") or {}
    segments = [dict(row) for row in payload.get("segments") or []]
    if not _trusted_complete_projected_rows(segments):
        result["reason"] = "parent_projected_source_is_not_trusted_and_complete"
        return result
    units = list(payload.get("final_units") or [])
    matching = [
        row
        for row in units
        if int(row.get("final_unit_id", -1)) == int(failure["final_unit_id"])
    ]
    if len(matching) != 1 or matching[0] is not units[-1]:
        result["reason"] = "failed_residual_is_not_the_unique_terminal_unit"
        return result
    residual = matching[0]
    if (
        residual.get("unit_type") != "residual"
        or residual.get("completion_state") != "blocked"
        or str(residual.get("source_layer") or "") != "ver9_boundary_pending"
    ):
        result["reason"] = "failed_terminal_unit_is_not_an_original_blocked_residual"
        return result
    source_order = [int(row["idx"]) for row in segments]
    positions = {value: position for position, value in enumerate(source_order)}
    start = int(residual.get("start_seg_idx", -1))
    end = int(residual.get("end_seg_idx", -1))
    if start not in positions or end != source_order[-1]:
        result["reason"] = "residual_does_not_end_at_the_physical_right_boundary"
        return result
    expected = source_order[positions[start] :]
    actual = [int(value) for value in residual.get("segment_indices") or []]
    if actual != expected:
        result["reason"] = "residual_does_not_exactly_cover_its_terminal_source"
        return result
    residual_rows = [segments[positions[value]] for value in actual]
    if _TERMINAL_DDGG_PROOF in issues:
        # Never replay a detached suffix as if it were the original source domain.
        anchor = _verified_terminal_overlap_anchor(entry, segments) if actual == source_order else None
        if not anchor:
            result["reason"] = "terminal_overlap_without_verified_protected_cut"
            return result
        result["overlap_anchor"] = anchor
    roots = [
        int(root)
        for row in residual_rows
        for root in row.get("source_root_l0_segment_indices") or []
    ]
    if roots != sorted(set(roots)):
        result["reason"] = "residual_root_source_is_not_unique_and_ordered"
        return result
    result.update(
        eligible=True,
        reason="trusted_unique_terminal_structural_residual",
        parent_write_start_seg_idx=start,
        parent_write_end_seg_idx=end,
        parent_segment_indices=actual,
        source_root_l0_segment_indices=roots,
        issue_types=sorted(issues),
    )
    return result


def _row_projection_identity(row: Mapping[str, Any]) -> Any:
    fields = (
        "idx",
        "t1",
        "t2",
        "p1",
        "p2",
        "low",
        "high",
        "direction",
        "is_sure",
        "source_final_unit_id",
        "source_level_local_indices",
        "source_root_l0_segment_indices",
    )
    return _freeze({key: row.get(key) for key in fields})


def _map_residual_to_lower_completed_blocks(
    *,
    child: Mapping[str, Any],
    parent: Mapping[str, Any],
    residual_scope: Mapping[str, Any],
    require_refinable: bool = True,
) -> dict[str, Any]:
    """Bind residual inputs to exact direct-lower completed source blocks."""
    result: dict[str, Any] = {"eligible": False}
    child_formal = {
        int(row["idx"]): row for row in child.get("formal_next_segments") or []
    }
    parent_segments = {
        int(row["idx"]): row
        for row in (parent.get("payload") or {}).get("segments") or []
    }
    child_units = {
        int(row.get("final_unit_id", -1)): row
        for row in (child.get("payload") or {}).get("final_units") or []
    }
    child_source = {
        int(row["idx"]): row
        for row in (child.get("payload") or {}).get("segments") or []
    }
    blocks: list[dict[str, Any]] = []
    seen_units: set[int] = set()
    for parent_idx in residual_scope.get("parent_segment_indices") or []:
        projected = child_formal.get(int(parent_idx))
        parent_row = parent_segments.get(int(parent_idx))
        if (
            projected is None
            or parent_row is None
            or _row_projection_identity(projected) != _row_projection_identity(parent_row)
        ):
            result["reason"] = "parent_residual_projection_does_not_bind_direct_child"
            return result
        unit_id = parent_row.get("source_final_unit_id")
        unit = child_units.get(int(unit_id)) if type(unit_id) is int else None
        if (
            unit is None
            or unit.get("unit_type") != "walk"
            or unit.get("completion_state") != "complete"
            or int(unit_id) in seen_units
        ):
            result["reason"] = "parent_residual_does_not_map_one_to_one_to_completed_blocks"
            return result
        seen_units.add(int(unit_id))
        local_indices = [int(value) for value in unit.get("segment_indices") or []]
        if local_indices != [
            int(value) for value in parent_row.get("source_level_local_indices") or []
        ]:
            result["reason"] = "child_block_local_source_identity_mismatch"
            return result
        roots = [
            int(root)
            for source_idx in local_indices
            for root in child_source.get(source_idx, {}).get(
                "source_root_l0_segment_indices"
            )
            or []
        ]
        if roots != [
            int(value)
            for value in parent_row.get("source_root_l0_segment_indices") or []
        ]:
            result["reason"] = "child_block_root_source_identity_mismatch"
            return result
        blocks.append(
            {
                "final_unit_id": int(unit_id),
                "start_seg_idx": int(unit["start_seg_idx"]),
                "end_seg_idx": int(unit["end_seg_idx"]),
                "segment_count": len(local_indices),
                "source_root_l0_segment_indices": roots,
            }
        )
    # Bind the whole failed residual first. The completed region search may
    # change only direct children after the last cut AND its evidence.
    anchor = residual_scope.get("overlap_anchor")
    if anchor:
        blocks = [
            block for idx, block in zip(residual_scope["parent_segment_indices"], blocks)
            if idx > anchor["protected_through"]
        ]
    refinable = [row for row in blocks if int(row["segment_count"]) >= 9]
    if not blocks or (require_refinable and not refinable):
        result["reason"] = "residual_has_no_related_V51_refinable_completed_block"
        return result
    result.update(
        eligible=True,
        reason="residual_exactly_mapped_to_direct_lower_completed_blocks",
        related_blocks=blocks,
        refinable_blocks=refinable,
    )
    return result


def _residual_region_reselection_after_single_failure(
    lower_rows: Sequence[Mapping[str, Any]], *, child: Mapping[str, Any],
    parent: Mapping[str, Any], frontier: Mapping[str, Any], symbol: str,
    parent_residual_scope: Mapping[str, Any], report: dict[str, Any],
    single_evidence: Mapping[str, Any],
    materialize_child: Callable[..., Mapping[str, Any]] | None,
    query_parent: Callable[..., Mapping[str, Any]] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Expand only an exhausted V51 failure's independently trusted region."""
    from .recursive_residual_reselection import source_identity_equal, try_cold_completed_region_reselection

    if single_evidence.get("reason") not in {
        "no_single_completed_block_refinement_repairs_parent",
        "residual_has_no_related_V51_refinable_completed_block",
    } or single_evidence.get("status") == "needs_dependencies":
        return None, report
    fresh_scope = _terminal_structural_residual_scope(parent, _entry_assessment(parent))
    if fresh_scope.get("eligible") is not True or not source_identity_equal(fresh_scope, parent_residual_scope):
        report["region_reselection"] = {"selected": False, "reason": "terminal_residual_scope_not_independently_reproduced"}
        return None, report
    mapping = _map_residual_to_lower_completed_blocks(
        child=child, parent=parent, residual_scope=fresh_scope, require_refinable=False,
    )
    related = list(mapping.get("related_blocks") or [])
    if not mapping.get("eligible") or len(related) < 2:
        report["region_reselection"] = {"selected": False, "reason": "no_exact_adjacent_completed_region"}
        return None, report
    interval = (int(related[0]["start_seg_idx"]), int(related[-1]["end_seg_idx"]))
    parent_interval = (int(fresh_scope["parent_write_start_seg_idx"]),
                       int(fresh_scope["parent_write_end_seg_idx"]))
    expected_roots = list(fresh_scope["source_root_l0_segment_indices"])
    parent_start = parent_interval[0]
    old_formal_prefix = deepcopy([row for row in child.get("formal_next_segments") or []
                                 if int(row["idx"]) < parent_start])
    old_parent_prefix = deepcopy([row for row in parent["payload"]["segments"]
                                 if int(row["idx"]) < parent_start])
    child_outside = _outside_signatures(child, interval)
    parent_outside = _outside_signatures(parent, parent_interval)

    def complete_outside_units(entry, protected_interval):
        # Unit ids/labels after the mutable region may be renumbered when its
        # block count changes.  Every other field, including actual read
        # frontier, completion certificate, roles/BSP and pending semantics,
        # must remain identical; a reduced geometry signature is insufficient.
        return [{key: value for key, value in unit.items()
                         if int(unit["end_seg_idx"]) < protected_interval[0]
                         or key not in {"final_unit_id", "label"}}
                        for unit in entry["payload"].get("final_units") or []
                        if int(unit["end_seg_idx"]) < protected_interval[0]
                        or int(unit["start_seg_idx"]) > protected_interval[1]]

    child_complete_outside = deepcopy(complete_outside_units(child, interval))
    parent_complete_outside = deepcopy(complete_outside_units(parent, parent_interval))

    def historical_identity(entry):
        return [{key: unit.get(key) for key in (
            "unit_type", "final_unit_id", "label", "start_seg_idx", "end_seg_idx", "segment_indices",
        )} for unit in entry["payload"].get("final_units") or []
            if unit.get("unit_type") == "historical_prefix_residual"]

    old_child_history = deepcopy(historical_identity(child))
    old_parent_history = deepcopy(historical_identity(parent))

    def guard(candidate_child, candidate_parent):
        if not _protected_cut_preserved(fresh_scope, child, parent, candidate_child, candidate_parent):
            return "terminal_overlap_protected_cut_changed"
        formal = list(candidate_child.get("formal_next_segments") or [])
        if (not _trusted_complete_projected_rows(formal)
                or _outside_signatures(candidate_child, interval) != child_outside
                or not source_identity_equal(child_complete_outside, complete_outside_units(candidate_child, interval))
                or not source_identity_equal(old_child_history, historical_identity(candidate_child))):
            return "child_scope_external_or_historical_identity_changed"
        prefix = [row for row in formal if int(row["idx"]) < parent_start]
        suffix = [row for row in formal if int(row["idx"]) >= parent_start]
        if not source_identity_equal(old_formal_prefix, prefix) or not suffix or int(suffix[0]["idx"]) != parent_start:
            return "parent_projection_historical_source_prefix_changed"
        roots = [root for row in suffix for root in row.get("source_root_l0_segment_indices") or []]
        if not source_identity_equal(expected_roots, roots):
            return "parent_projection_residual_root_closure_changed"
        if candidate_parent is None:
            return None
        actual = list(candidate_parent["payload"].get("segments") or [])
        if (not actual or not source_identity_equal(old_parent_prefix, [row for row in actual if int(row["idx"]) < parent_start])
                or not source_identity_equal(old_parent_history, historical_identity(candidate_parent))):
            return "parent_historical_source_or_unit_identity_changed"
        # The residual is terminal.  Its local right index can legitimately
        # change when the same physical roots are projected into more/fewer
        # completed child blocks; never use the old right index as a cut cap.
        candidate_interval = (parent_start, int(actual[-1]["idx"]))
        if (_outside_signatures(candidate_parent, candidate_interval) != parent_outside
                or not source_identity_equal(parent_complete_outside, complete_outside_units(candidate_parent, candidate_interval))):
            return "parent_scope_external_identity_changed"
        return None

    recovery, evidence = try_cold_completed_region_reselection(
        source_rows=lower_rows, child=child, parent=parent, frontier=frontier,
        related_blocks=related, symbol=symbol, classify_level=_classify_recursive_level,
        candidate_guard=guard, materialize_child=materialize_child, query_parent=query_parent,
    )
    report["single_block_evidence"] = deepcopy(single_evidence)
    report["region_reselection"] = evidence
    if evidence.get("status") == "needs_dependencies":
        report.update(status="needs_dependencies", needs_dependencies=deepcopy(evidence.get("needs_dependencies") or []))
    report["reason"] = str(evidence.get("reason") or "completed_region_reselection_not_selected")
    if recovery is not None:
        report.update(selected=True, repair_selected=True,
                      reason="V51_direct_lower_completed_region_reselection_selected")
    return recovery, report


def _try_direct_lower_completed_block_refinement(
    lower_rows: Sequence[Mapping[str, Any]],
    *,
    child: Mapping[str, Any],
    parent: Mapping[str, Any],
    symbol: str,
    parent_residual_scope: Mapping[str, Any] | None = None,
    bound_child_frontier: Mapping[str, Any] | None = None,
    materialize_child: Callable[..., Mapping[str, Any]] | None = None,
    query_parent: Callable[..., Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Keep V51 first; expand only its failed trusted terminal residual region."""
    child_level = str(child.get("level") or "")
    report: dict[str, Any] = {
        "triggered": True,
        "policy": "V51_direct_lower_single_completed_block_after_parent_failure",
        "selected": False,
        "repair_selected": False,
        "frontier_captured": False,
    }
    if not child_level or not cold_unfrozen_selection_allowed(lower_rows, child_level):
        report["reason"] = "lower_scope_is_not_verified_complete_and_unfrozen"
        return None, report
    selected_prefix = _completed_prefix(child)
    if not selected_prefix:
        report["reason"] = "lower_level_has_no_completed_prefix"
        return None, report
    frontier: Mapping[str, Any]
    if bound_child_frontier is None:
        captured_frontier: dict[str, Any] = {}
        report["frontier_captured"] = True
        with capture_completion_frontier(child_level, captured_frontier):
            with use_completion_selection_prefix(child_level, selected_prefix):
                rebound_child = _classify_recursive_level(
                    lower_rows, symbol=symbol, level_name=child_level
                )
        frontier = captured_frontier
    else:
        report["frontier_reuse_requested"] = True
        try:
            bound_prefix = tuple(
                (int(edge[0]), int(edge[1]))
                for edge in bound_child_frontier.get("selected_prefix") or []
            )
        except (TypeError, ValueError, IndexError):
            report["reason"] = "bound_lower_frontier_has_invalid_selected_prefix"
            return None, report
        bound_frontier = bound_child_frontier.get("frontier")
        if (
            bound_child_frontier.get("status") != "bound"
            or str(bound_child_frontier.get("level") or "") != child_level
            or bound_child_frontier.get("input_revision")
            != _quality_frontier_revision(lower_rows)
            or bound_prefix != selected_prefix
            or not isinstance(bound_frontier, Mapping)
        ):
            report["reason"] = "bound_lower_frontier_does_not_match_current_input"
            return None, report
        rebound_child = child
        frontier = bound_frontier
        report["frontier_reused"] = True
    rebound_assessment = _entry_assessment(rebound_child)
    if not rebound_assessment["hard_clean"]:
        report["reason"] = "rebound_lower_level_is_not_hard_clean"
        return None, report
    if _completed_prefix(rebound_child) != selected_prefix:
        report["reason"] = "rebound_lower_level_does_not_match_selected_child"
        return None, report
    if _frontier_selected_prefix(frontier) != selected_prefix:
        report["reason"] = "captured_lower_frontier_does_not_match_selected_child"
        return None, report
    constrained_frontier: Mapping[str, Any] = frontier
    residual_mapping: dict[str, Any] | None = None
    if parent_residual_scope is not None:
        residual_mapping = _map_residual_to_lower_completed_blocks(
            child=rebound_child,
            parent=parent,
            residual_scope=parent_residual_scope,
        )
        report["terminal_residual_mapping"] = residual_mapping
        if not residual_mapping["eligible"]:
            report["reason"] = str(residual_mapping["reason"])
            if report["reason"] == "residual_has_no_related_V51_refinable_completed_block":
                return _residual_region_reselection_after_single_failure(
                    lower_rows, child=rebound_child, parent=parent, frontier=frontier,
                    symbol=symbol, parent_residual_scope=parent_residual_scope, report=report,
                    single_evidence={"selected": False, "attempts": [], "reason": report["reason"]},
                    materialize_child=materialize_child, query_parent=query_parent,
                )
            return None, report
        allowed_ranges = [
            (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
            for row in residual_mapping["refinable_blocks"]
        ]
        constrained_frontier = dict(frontier)
        constrained_frontier["completed_edges"] = [
            edge
            for edge in frontier.get("completed_edges") or []
            if any(
                start <= int(edge["start_seg_idx"])
                and int(edge["end_seg_idx"]) <= end
                for start, end in allowed_ranges
            )
        ]
        report["frontier_constraint"] = {
            "policy": "only_completed_edges_inside_residual_mapped_lower_blocks",
            "allowed_refinable_block_ranges": [list(value) for value in allowed_ranges],
            "original_completed_edge_count": len(frontier.get("completed_edges") or []),
            "constrained_completed_edge_count": len(
                constrained_frontier["completed_edges"]
            ),
        }
    recovery, evidence = try_cold_completed_block_refinement(
        child=rebound_child,
        parent=parent,
        frontier=constrained_frontier,
        symbol=symbol,
        classify_level=_classify_recursive_level,
        materialize_child=materialize_child,
        query_parent=query_parent,
    )
    report["evidence"] = evidence
    if recovery is None:
        if evidence.get("status") == "needs_dependencies":
            report.update(
                status="needs_dependencies",
                needs_dependencies=deepcopy(
                    evidence.get("needs_dependencies") or []
                ),
            )
        report["reason"] = str(
            evidence.get("reason") or "no_single_completed_block_refinement"
        )
        if parent_residual_scope is not None and evidence.get("status") != "needs_dependencies":
            return _residual_region_reselection_after_single_failure(
                lower_rows, child=rebound_child, parent=parent, frontier=frontier,
                symbol=symbol, parent_residual_scope=parent_residual_scope, report=report,
                single_evidence=evidence, materialize_child=materialize_child, query_parent=query_parent,
            )
        return None, report
    if residual_mapping is not None:
        selected_block = tuple(
            int(value) for value in evidence.get("selected_original_block") or []
        )
        allowed_ranges = {
            (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
            for row in residual_mapping["refinable_blocks"]
        }
        parent_interval = (
            int(parent_residual_scope["parent_write_start_seg_idx"]),
            int(parent_residual_scope["parent_write_end_seg_idx"]),
        )
        if (
            selected_block not in allowed_ranges
            or not _protected_cut_preserved(parent_residual_scope, rebound_child, parent,
                                            recovery["child"], recovery["parent"])
            or _outside_signatures(recovery["child"], selected_block)
            != _outside_signatures(rebound_child, selected_block)
            or _outside_signatures(recovery["parent"], parent_interval)
            != _outside_signatures(parent, parent_interval)
        ):
            report["reason"] = "V51_recovery_changed_scope_external_identity"
            report["selected"] = False
            return None, report
    report.update(
        selected=True,
        repair_selected=True,
        reason="V51_direct_lower_block_refinement_selected",
    )
    return recovery, report


def _repair_level(
    rows: Sequence[Mapping[str, Any]],
    *,
    native_entry: Mapping[str, Any],
    native_assessment: Mapping[str, Any],
    symbol: str,
    level_name: str,
    bound_native_frontier: Mapping[str, Any] | None = None,
    materialize_candidate: Callable[..., Mapping[str, Any]] | None = None,
    _assessment_receipt: _EntryAssessmentReceipt | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    report: dict[str, Any] = {
        "triggered": True,
        "trigger": "native_independent_hard_audit_or_recursive_contract_failed",
        "quality_triggered": False,
        "attempts": [],
        "selected": False,
        "frontier_captured": False,
    }
    if not cold_unfrozen_selection_allowed(rows, level_name):
        report["reason"] = "scope_is_frozen_or_not_verified_complete_cold_input"
        return None, report

    native_plan = _repair_scope_plan(native_entry, native_assessment)
    report["native_scope_plan"] = native_plan

    def dependency_pause(
        result: Mapping[str, Any], *, phase: str,
        attempt: dict[str, Any] | None = None,
    ) -> tuple[None, dict[str, Any]]:
        reason = str(
            result.get("reason") or f"{phase}_needs_dependencies"
        )
        if attempt is not None:
            attempt.update(status="needs_dependencies", reason=reason)
            report["attempts"].append(attempt)
        report.update(
            status="needs_dependencies",
            dependency_phase=phase,
            reason=reason,
            needs_dependencies=deepcopy(result.get("dependencies") or []),
        )
        return None, report

    def validated_bound_frontier(
        raw_bound: Mapping[str, Any],
        entry: Mapping[str, Any],
    ) -> tuple[Mapping[str, Any] | None, str]:
        try:
            declared_prefix = tuple(
                (int(edge[0]), int(edge[1]))
                for edge in raw_bound.get("selected_prefix") or []
            )
        except (TypeError, ValueError, IndexError):
            return None, "bound_native_frontier_has_invalid_selected_prefix"
        frontier_value = raw_bound.get("frontier")
        if not isinstance(frontier_value, Mapping):
            return None, "bound_native_frontier_has_no_frontier"
        entry_prefix = _completed_prefix(entry)
        if (
            raw_bound.get("status") != "bound"
            or str(raw_bound.get("level") or "") != level_name
            or raw_bound.get("input_revision") != _quality_frontier_revision(rows)
            or not entry_prefix
            or declared_prefix != entry_prefix
            or _frontier_selected_prefix(frontier_value) != entry_prefix
        ):
            return None, "bound_native_frontier_does_not_match_current_input"
        source_rows = list((entry.get("payload") or {}).get("segments") or [])
        try:
            source_indices = [int(row["idx"]) for row in source_rows]
        except (KeyError, TypeError, ValueError):
            return None, "bound_native_frontier_source_binding_is_invalid"
        if not source_indices or len(source_indices) != len(set(source_indices)):
            return None, "bound_native_frontier_source_binding_is_invalid"
        try:
            domain_start = int(frontier_value.get("domain_start_seg_idx", -1))
            domain_end = int(frontier_value.get("domain_end_seg_idx", -1))
        except (TypeError, ValueError):
            return None, "bound_native_frontier_domain_does_not_cover_source"
        if domain_start not in source_indices or domain_end not in source_indices or domain_end < domain_start:
            return None, "bound_native_frontier_domain_does_not_cover_source"
        domain_indices = [value for value in source_indices if domain_start <= value <= domain_end]
        declared_domain = (entry.get("payload") or {}).get("whole_priority_diagnostics") or {}
        declared_start = declared_domain.get("classification_domain_start_seg_idx")
        if declared_start is not None and int(declared_start) != domain_start:
            return None, "bound_native_frontier_domain_start_mismatch"
        positions = {value: position for position, value in enumerate(domain_indices)}
        cursor = 0
        for edge in frontier_value.get("selected_path") or []:
            try:
                start = positions[int(edge["start_seg_idx"])]
                end = positions[int(edge["end_seg_idx"])]
            except (KeyError, TypeError, ValueError):
                return None, "bound_native_frontier_source_binding_is_invalid"
            if start != cursor or end < start:
                return None, "bound_native_frontier_source_binding_is_not_exact"
            cursor = end + 1
        if cursor != len(domain_indices):
            return None, "bound_native_frontier_source_binding_is_not_exact"
        return frontier_value, "bound_native_frontier_verified"

    # Rebuild from the identical source before any candidate frontier is
    # captured.  Data, binding and evidence faults are never allowed to open a
    # partition search merely because classification was called again.
    callback_bound_frontier: Mapping[str, Any] | None = None
    if materialize_candidate is None:
        if bound_native_frontier is None:
            rebuilt_entry = _classify_recursive_level(
                rows, symbol=symbol, level_name=level_name
            )
        else:
            # Explicitly supplied products allow the already completed full
            # native execution to serve as the same-source rebuild. Its first
            # independent assessment remains required; an exact private
            # receipt below may reuse that same failure once.
            rebuilt_entry = native_entry
            report["source_rebuild_reused_bound_native_entry"] = True
    else:
        rebuild_result = materialize_candidate(
            phase="source_rebuild",
            rows=rows,
            symbol=symbol,
            level_name=level_name,
            selection_prefix=None,
            baseline_entry=native_entry,
            frontier_ordinal=None,
        )
        if not isinstance(rebuild_result, Mapping):
            raise RuntimeError("invalid same-level source rebuild callback result")
        rebuild_status = str(rebuild_result.get("status") or "")
        if rebuild_status == "needs_dependencies":
            return dependency_pause(rebuild_result, phase="source_rebuild")
        if rebuild_status == "rejected":
            report.update(
                status="rejected",
                reason=str(
                    rebuild_result.get("reason")
                    or "same_source_rebuild_callback_rejected"
                ),
            )
            return None, report
        if rebuild_status != "resolved" or not isinstance(
            rebuild_result.get("entry"), Mapping
        ):
            raise RuntimeError("invalid same-level source rebuild callback result")
        rebuilt_entry = rebuild_result["entry"]
        if isinstance(rebuild_result.get("bound_frontier"), Mapping):
            callback_bound_frontier = rebuild_result["bound_frontier"]
    rebuilt_assessment = (
        _assessment_receipt.consume(rebuilt_entry)
        if type(_assessment_receipt) is _EntryAssessmentReceipt else None
    )
    if rebuilt_assessment is None:
        rebuilt_assessment = _entry_assessment(rebuilt_entry)
    report["evidence_rebuild"] = rebuilt_assessment
    report["rebuilt_terminal_structural_residual_scope"] = (
        _terminal_structural_residual_scope(rebuilt_entry, rebuilt_assessment)
    )
    rebuild_interval = _entry_changed_interval(native_entry, rebuilt_entry)
    report["evidence_rebuild_changed_interval"] = (
        list(rebuild_interval) if rebuild_interval is not None else None
    )
    if rebuild_interval is not None:
        native_scopes = native_plan["scopes"]
        if (
            not native_plan["all_failures_searchable"]
            or not _in_one_scope(rebuild_interval, native_scopes)
            or _outside_signatures(rebuilt_entry, rebuild_interval)
            != _outside_signatures(native_entry, rebuild_interval)
        ):
            report["reason"] = "unsupported_scope_blocked_rebuild_changed_geometry"
            return None, report
    if rebuilt_assessment["hard_clean"]:
        report.update(selected=True, reason="independent_rebuild_resolved_without_recut")
        return rebuilt_entry, report

    rebuilt_plan = _repair_scope_plan(rebuilt_entry, rebuilt_assessment)
    report["rebuilt_scope_plan"] = rebuilt_plan
    scopes = rebuilt_plan["scopes"]
    report["repair_scopes"] = scopes
    if not rebuilt_plan["all_failures_searchable"]:
        report["reason"] = "unsupported_scope_blocked"
        return None, report

    supplied_bound = callback_bound_frontier or bound_native_frontier
    if supplied_bound is not None:
        verified_frontier, bound_reason = validated_bound_frontier(
            supplied_bound, rebuilt_entry
        )
        report["bound_native_frontier_validation"] = {
            "valid": verified_frontier is not None,
            "reason": bound_reason,
            "input_revision": _quality_frontier_revision(rows),
            "selected_prefix": [list(edge) for edge in _completed_prefix(rebuilt_entry)],
            "hard_failure_preserved": not rebuilt_assessment["hard_clean"],
        }
        if verified_frontier is None:
            report["reason"] = bound_reason
            return None, report
        frontier: Mapping[str, Any] = verified_frontier
        frontier_entry = rebuilt_entry
        report["frontier_reused"] = True
    elif materialize_candidate is None:
        captured_frontier: dict[str, Any] = {}
        report["frontier_captured"] = True
        with capture_completion_frontier(level_name, captured_frontier):
            frontier_entry = _classify_recursive_level(
                rows, symbol=symbol, level_name=level_name
            )
        frontier = captured_frontier
    else:
        capture_result = materialize_candidate(
            phase="frontier_capture",
            rows=rows,
            symbol=symbol,
            level_name=level_name,
            selection_prefix=None,
            baseline_entry=rebuilt_entry,
            frontier_ordinal=None,
        )
        if not isinstance(capture_result, Mapping):
            raise RuntimeError("invalid same-level frontier capture callback result")
        capture_status = str(capture_result.get("status") or "")
        if capture_status == "needs_dependencies":
            return dependency_pause(capture_result, phase="frontier_capture")
        if capture_status == "rejected":
            report.update(
                status="rejected",
                reason=str(
                    capture_result.get("reason")
                    or "frontier_capture_callback_rejected"
                ),
            )
            return None, report
        if capture_status != "resolved" or not isinstance(
            capture_result.get("entry"), Mapping
        ) or not isinstance(capture_result.get("bound_frontier"), Mapping):
            raise RuntimeError("invalid same-level frontier capture callback result")
        frontier_entry = capture_result["entry"]
        verified_frontier, bound_reason = validated_bound_frontier(
            capture_result["bound_frontier"], frontier_entry
        )
        if verified_frontier is None:
            report["reason"] = bound_reason
            return None, report
        frontier = verified_frontier
        report["frontier_reused"] = True
    frontier_assessment = _entry_assessment(frontier_entry)
    report["frontier_capture_rebuild"] = frontier_assessment
    frontier_interval = _entry_changed_interval(rebuilt_entry, frontier_entry)
    if frontier_interval is not None and (
        not _in_one_scope(frontier_interval, scopes)
        or _outside_signatures(frontier_entry, frontier_interval)
        != _outside_signatures(rebuilt_entry, frontier_interval)
    ):
        report["reason"] = "frontier_capture_rebuild_changed_outside_local_scope"
        return None, report
    if frontier_assessment["hard_clean"]:
        report.update(selected=True, reason="frontier_rebuild_resolved_without_recut")
        return frontier_entry, report

    current = _frontier_selected_prefix(frontier)
    if not current or current != _completed_prefix(frontier_entry):
        report["reason"] = "captured_frontier_does_not_bind_rebuilt_native_partition"
        return None, report

    seen: set[tuple[tuple[int, int], ...]] = set()
    allowed_strategies = {"v52_root_top8", "v39_current_graph"}
    for frontier_ordinal, raw in enumerate(frontier.get("path_alternatives") or []):
        strategy = str(raw.get("strategy") or "")
        if strategy not in allowed_strategies:
            continue
        prefix = _alternative_prefix(raw)
        interval = _changed_interval(current, prefix) if prefix else None
        if not prefix or prefix == current or interval is None or prefix in seen:
            continue
        seen.add(prefix)
        if not _in_one_scope(interval, scopes):
            report["attempts"].append(
                {
                    "strategy": strategy,
                    "rank": int(raw.get("rank") or 0),
                    "selection_prefix": [list(edge) for edge in prefix],
                    "changed_interval": list(interval),
                    "frontier_ordinal": frontier_ordinal,
                    "status": "rejected",
                    "reason": "alternative_changes_partition_outside_one_derived_scope",
                }
            )
            continue
        attempt: dict[str, Any] = {
            "strategy": strategy,
            "selection_prefix": [list(edge) for edge in prefix],
            "changed_interval": list(interval),
            "frontier_ordinal": frontier_ordinal,
            "candidate_order_policy": "classifier_owned_frontier_order",
        }
        try:
            if materialize_candidate is None:
                with use_completion_selection_prefix(level_name, prefix):
                    candidate = _classify_recursive_level(
                        rows, symbol=symbol, level_name=level_name
                    )
            else:
                candidate_result = materialize_candidate(
                    phase="alternative",
                    rows=rows,
                    symbol=symbol,
                    level_name=level_name,
                    selection_prefix=tuple(prefix),
                    baseline_entry=frontier_entry,
                    frontier_ordinal=frontier_ordinal,
                )
                if not isinstance(candidate_result, Mapping):
                    raise RuntimeError(
                        "invalid same-level alternative callback result"
                    )
                candidate_status = str(candidate_result.get("status") or "")
                if candidate_status == "needs_dependencies":
                    return dependency_pause(
                        candidate_result,
                        phase="alternative",
                        attempt=attempt,
                    )
                if candidate_status == "rejected":
                    attempt.update(
                        status="rejected",
                        reason=str(
                            candidate_result.get("reason")
                            or "same_level_alternative_callback_rejected"
                        ),
                    )
                    report["attempts"].append(attempt)
                    continue
                if candidate_status not in {"resolved", "failed"} or not isinstance(
                    candidate_result.get("entry"), Mapping
                ):
                    raise RuntimeError(
                        "invalid same-level alternative callback result"
                    )
                candidate = candidate_result["entry"]
        except RuntimeError as error:
            if not _known_selection_rejection(error):
                raise
            attempt.update(status="rejected", reason=str(error))
            report["attempts"].append(attempt)
            continue
        assessment = _entry_assessment(candidate)
        attempt["assessment"] = assessment
        actual_interval = _entry_changed_interval(frontier_entry, candidate)
        attempt["actual_changed_interval"] = (
            list(actual_interval) if actual_interval is not None else None
        )
        if not assessment["hard_clean"]:
            attempt.update(status="rejected", reason="candidate_hard_gate_failed")
        elif actual_interval is None:
            attempt.update(status="rejected", reason="candidate_did_not_change_partition")
        elif not _in_one_scope(actual_interval, scopes):
            attempt.update(status="rejected", reason="candidate_actual_change_left_write_scope")
        elif _outside_signatures(candidate, actual_interval) != _outside_signatures(
            frontier_entry, actual_interval
        ):
            attempt.update(status="rejected", reason="candidate_changed_outside_scope")
        else:
            attempt.update(
                status="selected",
                reason="first_classifier_ordered_local_hard_clean_candidate",
            )
            report["attempts"].append(attempt)
            report.update(
                selected=True,
                reason="local_hard_failure_reclassified",
                selected_strategy=strategy,
                selected_interval=list(actual_interval),
                candidate_order_policy=(
                    "classifier_owned_frontier_order; no prefix lexical, "
                    "endpoint-quality or custom span ranking"
                ),
            )
            return candidate, report
        report["attempts"].append(attempt)
    report["reason"] = "no_current_graph_local_alternative_repairs_hard_failure"
    return None, report


def _validate_physical_l0_input(
    l0_segments: Sequence[Mapping[str, Any]],
) -> None:
    """Reject incomplete physical L0 before canonicalization can hide it."""
    original_indices: list[int] = []
    for position, row in enumerate(l0_segments):
        if not isinstance(row, Mapping):
            raise ValueError(
                f"postfilter_invalid_physical_l0_input:row_not_mapping:row={position}"
            )
        idx = row.get("idx")
        if type(idx) is not int:
            raise ValueError(
                f"postfilter_invalid_physical_l0_input:idx_not_explicit_int:row={position}"
            )
        original_indices.append(idx)
        if type(row.get("is_sure")) is not bool:
            raise ValueError(
                f"postfilter_invalid_physical_l0_input:is_sure_not_explicit_bool:row={position}"
            )
        values: dict[str, float] = {}
        for field in ("low", "high", "p1", "p2"):
            if field not in row:
                raise ValueError(
                    "postfilter_invalid_physical_l0_input:"
                    f"missing_{field}:row={position}"
                )
            value = row[field]
            if isinstance(value, bool) or not isinstance(value, Real):
                raise ValueError(
                    "postfilter_invalid_physical_l0_input:"
                    f"{field}_not_numeric:row={position}"
                )
            numeric = float(value)
            if not math.isfinite(numeric):
                raise ValueError(
                    "postfilter_invalid_physical_l0_input:"
                    f"{field}_not_finite:row={position}"
                )
            values[field] = numeric
        if values["low"] > values["high"]:
            raise ValueError(
                f"postfilter_invalid_physical_l0_input:invalid_envelope_order:row={position}"
            )
        if (
            values["low"] > min(values["p1"], values["p2"])
            or values["high"] < max(values["p1"], values["p2"])
        ):
            raise ValueError(
                "postfilter_invalid_physical_l0_input:"
                f"envelope_does_not_contain_p1_p2:row={position}"
            )
    if not original_indices:
        raise ValueError("postfilter_invalid_physical_l0_input:empty_input")
    base = original_indices[0]
    if base not in {0, 1} or original_indices != list(
        range(base, base + len(original_indices))
    ):
        raise ValueError(
            "postfilter_invalid_physical_l0_input:"
            "idx_must_be_unique_ordered_contiguous_zero_or_one_based"
        )


def classify_postfilter_recursive(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    max_level: int = 1,
    selection_overrides: Mapping[str, Sequence[Sequence[int]]] | None = None,
    capture_quality_frontiers: bool = False,
    _suffix_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a native-first L0→target chain and repair evidence.

    ``max_level=1`` executes L0 and produces formal L1. ``max_level=4``
    executes L0..L3 and produces formal L4. Intermediate targets execute the
    corresponding prefix. The caller must establish a real
    cold-full or verified rebaseline context; this function never manufactures
    that authorization.
    """
    target = int(max_level)
    if target not in {1, 2, 3, 4}:
        raise ValueError("postfilter max_level must be between 1 and 4")
    _validate_physical_l0_input(l0_segments)
    suffix_context = dict(_suffix_context or {})
    start_number = int(suffix_context.get("start_number") or 0)
    if not 0 <= start_number < target:
        raise ValueError("postfilter suffix start must be below max_level")
    current = (
        [dict(row) for row in suffix_context.get("current") or []]
        if suffix_context
        else canonicalize_root_l0_segments(l0_segments)
    )
    levels: list[dict[str, Any]] = deepcopy(
        list(suffix_context.get("levels") or [])
    )
    native_levels: list[dict[str, Any]] = deepcopy(
        list(suffix_context.get("native_levels") or [])
    )
    reports: list[dict[str, Any]] = deepcopy(
        list(suffix_context.get("level_reports") or [])
    )
    formal_outputs: list[dict[str, Any]] = deepcopy(
        list(suffix_context.get("formal_outputs") or [])
    )
    pending_diagnostics: list[dict[str, Any]] = deepcopy(
        list(suffix_context.get("pending_diagnostics") or [])
    )
    level_inputs: list[list[dict[str, Any]]] = deepcopy(
        list(suffix_context.get("level_inputs") or [])
    )
    quality_frontiers: dict[str, dict[str, Any]] = deepcopy(
        dict(suffix_context.get("quality_frontiers") or {})
    )
    if any(
        len(values) != start_number
        for values in (
            levels,
            native_levels,
            reports,
            formal_outputs,
            pending_diagnostics,
            level_inputs,
        )
    ):
        raise ValueError("postfilter suffix prefix context length mismatch")
    def incumbent_snapshot(value):
        # A root rebuild keeps no lower levels. The incumbent is read-only
        # until an equal upper suffix is found and copied into the result.
        return deepcopy(value) if start_number else value

    incumbent_levels = incumbent_snapshot(
        list(suffix_context.get("incumbent_levels") or [])
    )
    incumbent_native_levels = incumbent_snapshot(
        list(suffix_context.get("incumbent_native_levels") or [])
    )
    incumbent_reports = incumbent_snapshot(
        list(suffix_context.get("incumbent_level_reports") or [])
    )
    incumbent_formal_outputs = incumbent_snapshot(
        list(suffix_context.get("incumbent_formal_outputs") or [])
    )
    incumbent_pending = incumbent_snapshot(
        list(suffix_context.get("incumbent_pending_diagnostics") or [])
    )
    incumbent_frontiers = incumbent_snapshot(
        dict(suffix_context.get("incumbent_quality_frontiers") or {})
    )
    reused_upper_levels: list[str] = []
    rebuilt_levels: list[str] = []
    blocked = False
    normalized_overrides = {
        str(level).upper(): tuple(tuple(int(value) for value in edge) for edge in prefix)
        for level, prefix in (selection_overrides or {}).items()
    }
    for number in range(start_number, target):
        if not current:
            break
        level_name = f"L{number}"
        rebuilt_levels.append(level_name)
        level_inputs.append([dict(row) for row in current])
        override = normalized_overrides.get(level_name)
        frontier: dict[str, Any] = {}
        memo_tokens: list[tuple[str, bytes, str] | None] = []
        with ExitStack() as review:
            if override is not None and level_name == "L0" and suffix_context:
                from .candidate_projection_audit import candidate_review
                review.enter_context(candidate_review(override))
            with ExitStack() as stack:
                if override is not None:
                    stack.enter_context(
                        use_completion_selection_prefix(level_name, override)
                    )
                native = _classify_recursive_level(
                    current,
                    symbol=symbol,
                    level_name=level_name,
                    _memoize_native=True,
                    _memo_frontier=(frontier if capture_quality_frontiers else None),
                    _memo_token_sink=memo_tokens,
                )
            native_assessment, assessment_receipt = assess_with_private_receipt(
                native,
            )
        if override is None and native_assessment["hard_clean"]:
            from .prepared_level_replay import active_prepared_level_replay, replay_identity

            replay = active_prepared_level_replay()
            if replay is not None and level_name in replay.levels:
                replay.confirm_native_audit(
                    level_name, replay_identity(current, symbol=symbol, level=level_name),
                )
        memo_owner = active_postfilter_level_memo()
        if memo_owner is not None:
            for memo_token in memo_tokens:
                memo_owner.commit_after_audit(memo_token)
        selected = native
        repair_report = {
            "triggered": False,
            "reason": "native_hard_clean_no_candidate_frontier_captured",
            "quality_triggered": False,
            "attempts": [],
            "selected": False,
            "frontier_captured": False,
        }
        cross_level_report: dict[str, Any] = {
            "triggered": False,
            "selected": False,
            "repair_selected": False,
            "frontier_captured": False,
            "reason": "parent_native_hard_clean_or_no_direct_lower_level",
        }
        if not native_assessment["hard_clean"]:
            from .staged_dependencies import active_staged_dependencies

            staged_owner = active_staged_dependencies()
            repair_callbacks = (
                staged_owner.repair_callbacks(current, level_name, native, frontier)
                if staged_owner is not None else {}
            )
            try:
                repaired, repair_report = _repair_level(
                    current,
                    native_entry=native,
                    native_assessment=native_assessment,
                    symbol=symbol,
                    level_name=level_name,
                    _assessment_receipt=assessment_receipt,
                    **repair_callbacks,
                )
            finally:
                if assessment_receipt is not None:
                    assessment_receipt.clear()
            if repaired is not None:
                selected = repaired
            cross_level_recovery = None
            rebuilt_residual_scope = repair_report.get(
                "rebuilt_terminal_structural_residual_scope"
            ) or {}
            normal_cross_level_allowed = bool(
                repair_report.get("reason")
                == "no_current_graph_local_alternative_repairs_hard_failure"
                and (repair_report.get("rebuilt_scope_plan") or {}).get(
                    "all_failures_searchable"
                )
                is True
            )
            terminal_residual_cross_level_allowed = bool(
                repair_report.get("reason") == "unsupported_scope_blocked"
                and rebuilt_residual_scope.get("eligible") is True
            )
            cross_level_allowed = bool(
                repaired is None
                and number > 0
                and (
                    normal_cross_level_allowed
                    or terminal_residual_cross_level_allowed
                )
            )
            if cross_level_allowed:
                if staged_owner is not None and f"L{number - 1}" in staged_owner.finalized:
                    raise RuntimeError(f"staged_late_lower_refinement_after_commit:{level_name}")
                cross_level_recovery, cross_level_report = (
                    _try_direct_lower_completed_block_refinement(
                        level_inputs[number - 1],
                        child=levels[-1],
                        parent=native,
                        symbol=symbol,
                        parent_residual_scope=(
                            rebuilt_residual_scope
                            if terminal_residual_cross_level_allowed
                            else None
                        ),
                    )
                )
            elif repaired is None and number > 0:
                cross_level_report = {
                    "triggered": False,
                    "selected": False,
                    "repair_selected": False,
                    "frontier_captured": False,
                    "reason": "parent_rebuild_or_scope_did_not_authorize_V51_search",
                }
            if cross_level_recovery is not None:
                levels[-1] = cross_level_recovery["child"]
                recovered_child_assessment = _entry_assessment(levels[-1])
                reports[-1]["postfilter"] = recovered_child_assessment
                reports[-1]["cross_level_reselected_by_parent"] = True
                recovered_child_formal = [
                    dict(row)
                    for row in levels[-1].get("formal_next_segments") or []
                ] if recovered_child_assessment["hard_clean"] else []
                formal_outputs[-1].update(
                    eligible=bool(recovered_child_assessment["hard_clean"]),
                    segments=recovered_child_formal,
                    segment_count=len(recovered_child_formal),
                )
                pending_diagnostics[-1]["units"] = [
                    deepcopy(row)
                    for row in (levels[-1].get("payload") or {}).get("final_units") or []
                    if row.get("unit_type") == "boundary_pending"
                ]
                selected = cross_level_recovery["parent"]
                repair_report.update(
                    selected=True,
                    selected_strategy="V51_direct_lower_completed_block_refinement",
                    frontier_captured=True,
                    resolved_after_same_level_failure_by_V51_direct_lower_refinement=True,
                )
            elif repaired is None:
                blocked = True
        selected_assessment = (
            native_assessment if selected is native else _entry_assessment(selected)
        )
        if capture_quality_frontiers:
            selected_prefix = _completed_prefix(selected)
            frontier_prefix = _frontier_selected_prefix(frontier)
            from .staged_dependencies import active_staged_dependencies

            staged_owner = active_staged_dependencies()
            if staged_owner is not None:
                selected_binding = staged_owner.bind_selected_frontier(
                    current, level_name, selected, frontier,
                )
                quality_frontiers[level_name] = {
                    **selected_binding,
                    "input_revision": _quality_frontier_revision((selected.get("payload") or {}).get("segments") or []),
                    "raw_input_revision": _quality_frontier_revision(current),
                }
            elif selected_prefix and frontier_prefix == selected_prefix:
                quality_frontiers[level_name] = {
                    "status": "bound",
                    "level": level_name,
                    "input_revision": _quality_frontier_revision(current),
                    "selected_prefix": [list(edge) for edge in selected_prefix],
                    "frontier": deepcopy(frontier),
                }
            else:
                quality_frontiers[level_name] = {
                    "status": "unavailable",
                    "level": level_name,
                    "reason": (
                        "selected_partition_differs_from_captured_native_frontier"
                        if selected_prefix
                        else "selected_partition_has_no_completed_prefix"
                    ),
                    "input_revision": _quality_frontier_revision(current),
                    "selected_prefix": [list(edge) for edge in selected_prefix],
                }
        native_levels.append(native)
        levels.append(selected)
        formal_segments = (
            [dict(row) for row in selected.get("formal_next_segments") or []]
            if selected_assessment["hard_clean"]
            else []
        )
        formal_outputs.append(
            {
                "source_execution_level": level_name,
                "formal_level": str(selected.get("next_level") or f"L{number + 1}"),
                "eligible": bool(selected_assessment["hard_clean"]),
                "segments": formal_segments,
                "segment_count": len(formal_segments),
                "definition": "formal_next_segments_only",
            }
        )
        pending_diagnostics.append(
            {
                "execution_level": level_name,
                "units": [
                    deepcopy(row)
                    for row in (selected.get("payload") or {}).get("final_units") or []
                    if row.get("unit_type") == "boundary_pending"
                ],
                "formal": False,
            }
        )
        reports.append(
            {
                "level": level_name,
                "native": native_assessment,
                "postfilter": selected_assessment,
                "repair": repair_report,
                "direct_lower_completed_block_refinement": cross_level_report,
            }
        )
        if blocked:
            break
        current = formal_segments
        if (
            suffix_context
            and number < len(incumbent_levels)
            and formal_segments
            == [
                dict(row)
                for row in incumbent_levels[number].get(
                    "formal_next_segments"
                )
                or []
            ]
        ):
            trial_levels: list[dict[str, Any]] = []
            trial_native: list[dict[str, Any]] = []
            trial_reports: list[dict[str, Any]] = []
            trial_formal: list[dict[str, Any]] = []
            trial_pending: list[dict[str, Any]] = []
            trial_inputs: list[list[dict[str, Any]]] = []
            expected_input = [dict(row) for row in formal_segments]
            reusable = True
            position = number + 1
            while position < target and expected_input:
                if not all(
                    position < len(values)
                    for values in (
                        incumbent_levels,
                        incumbent_native_levels,
                        incumbent_reports,
                        incumbent_formal_outputs,
                        incumbent_pending,
                    )
                ):
                    reusable = False
                    break
                entry = deepcopy(incumbent_levels[position])
                entry_input = [
                    dict(row)
                    for row in (entry.get("payload") or {}).get("segments") or []
                ]
                if entry_input != expected_input or not _entry_assessment(entry).get(
                    "hard_clean"
                ):
                    reusable = False
                    break
                trial_levels.append(entry)
                trial_native.append(deepcopy(incumbent_native_levels[position]))
                trial_reports.append(deepcopy(incumbent_reports[position]))
                trial_formal.append(deepcopy(incumbent_formal_outputs[position]))
                trial_pending.append(deepcopy(incumbent_pending[position]))
                trial_inputs.append(entry_input)
                expected_input = [
                    dict(row) for row in entry.get("formal_next_segments") or []
                ]
                position += 1
            if reusable and (position == target or not expected_input):
                levels.extend(trial_levels)
                native_levels.extend(trial_native)
                reports.extend(trial_reports)
                formal_outputs.extend(trial_formal)
                pending_diagnostics.extend(trial_pending)
                level_inputs.extend(trial_inputs)
                for reused_position in range(number + 1, position):
                    reused_level = f"L{reused_position}"
                    reused_upper_levels.append(reused_level)
                    if reused_level in incumbent_frontiers:
                        quality_frontiers[reused_level] = deepcopy(
                            incumbent_frontiers[reused_level]
                        )
                current = expected_input
                break
    completed_formal_outputs = [
        row for row in formal_outputs if row["eligible"] and row["segment_count"] > 0
    ]
    return {
        "schema_version": "native_then_typed_local_hard_failure_result_v3",
        "policy": {
            "version": POLICY_VERSION,
            "native_first": True,
            "global_R2_invoked": False,
            "global_R3_invoked": False,
            "candidate_frontier_capture": "only_after_independent_hard_failure",
            "scope_policy": (
                "typed_issue_failed_walk_source_only; no generic predecessor/R3 cone"
            ),
            "terminal_structural_residual_policy": (
                "after same-source rebuild only, constrain V51 to exact direct-lower "
                "completed blocks mapped by projection and root identity"
            ),
            "candidate_order": "classifier_owned_frontier_order",
            "strict_same_full_quality_is_trigger": False,
            "unknown_exceptions": "raise",
            "unrepaired_hard_failure": "blocked",
        },
        "symbol": str(symbol),
        "requested_max_level": target,
        "executed_level_count": len(levels),
        "blocked": blocked,
        "status": "blocked" if blocked else "complete",
        "native_levels": native_levels,
        "native_levels_semantics": (
            "per-level native result on that level's then-current selected-prior "
            "input; not an independent end-to-end V53 baseline"
        ),
        "native_levels_are_independent_v53_baseline": False,
        "levels": levels,
        "levels_semantics": "execution entries; final_units are audit material, not formal higher-level output",
        "formal_outputs": formal_outputs,
        "pending_diagnostics": pending_diagnostics,
        "level_reports": reports,
        "_quality_frontiers": quality_frontiers,
        "_suffix_execution": {
            "start_level": f"L{start_number}",
            "classifier_calls": list(
                (
                    suffix_context.get("execution_sink")
                    if isinstance(suffix_context.get("execution_sink"), Mapping)
                    else {}
                ).get("classifier_calls")
                or []
            ),
            "full_classifier_computes": list(
                (
                    suffix_context.get("execution_sink")
                    if isinstance(suffix_context.get("execution_sink"), Mapping)
                    else {}
                ).get("full_classifier_computes")
                or []
            ),
            "rebuilt_levels": rebuilt_levels,
            "reused_upper_levels": reused_upper_levels,
            "target_level": target,
            "terminated_on_empty_projection": bool(not current),
            "target_reached": bool(len(levels) >= target or not current),
        },
        "highest_executed_level": f"L{len(levels) - 1}" if levels else None,
        "highest_formal_output_level": (
            str(completed_formal_outputs[-1]["formal_level"])
            if completed_formal_outputs
            else None
        ),
    }


def _suffix_input_matches_projection(
    actual: Sequence[Mapping[str, Any]],
    expected: Sequence[Mapping[str, Any]],
    *,
    number: int,
) -> bool:
    if number == 0:
        return actual == expected

    def source_fields(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                key: value for key, value in row.items()
                if key != _V60_OBSERVATION_EXPLICIT_FIELDS
            }
            for row in rows
        ]

    return source_fields(actual) == source_fields(expected)


def _classify_postfilter_suffix(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    incumbent: Mapping[str, Any],
    symbol: str,
    max_level: int,
    changed_level: str,
    selection_prefix: Sequence[Sequence[int]],
    execution_sink: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Re-run the original typed postfilter flow from one verified level."""
    target = int(max_level)
    number = int(str(changed_level).upper().lstrip("L") or 0)
    def incumbent_entry(entry):
        entry = dict(entry)
        return deepcopy(entry) if number else entry

    levels = [incumbent_entry(entry) for entry in incumbent.get("levels") or []]
    native_levels = [
        incumbent_entry(entry) for entry in incumbent.get("native_levels") or []
    ]
    reports = [
        incumbent_entry(entry) for entry in incumbent.get("level_reports") or []
    ]
    formal_outputs = [
        incumbent_entry(entry) for entry in incumbent.get("formal_outputs") or []
    ]
    pending = [
        incumbent_entry(entry)
        for entry in incumbent.get("pending_diagnostics") or []
    ]
    if not 0 <= number < min(target, len(levels)):
        raise ValueError("postfilter suffix changed level is unavailable")
    if any(
        len(values) < number
        for values in (
            native_levels,
            reports,
            formal_outputs,
            pending,
        )
    ):
        raise ValueError("postfilter suffix incumbent context is incomplete")
    canonical_l0 = canonicalize_root_l0_segments(l0_segments)
    level_inputs = [
        [
            {
                k: v
                for k, v in row.items()
                if k != "_v65_failed_breakout_missing_source_fields"
            }
            for row in (entry.get("payload") or {}).get("segments") or []
        ]
        for entry in levels[:number + 1]
    ]
    expected = canonical_l0
    for position in range(number):
        entry = levels[position]
        if not _suffix_input_matches_projection(
            level_inputs[position], expected, number=position,
        ):
            raise RuntimeError(
                f"postfilter suffix reused input is not projection-bound:L{position}"
            )
        if not _entry_assessment(entry).get("hard_clean"):
            raise RuntimeError(
                f"postfilter suffix reused level is not hard-clean:L{position}"
            )
        if position > 0:
            level_inputs[position] = expected
        expected = [dict(row) for row in entry.get("formal_next_segments") or []]
    current = level_inputs[number]
    if not _suffix_input_matches_projection(current, expected, number=number):
        raise RuntimeError(
            f"postfilter suffix changed input is not lower projection-bound:L{number}"
        )
    if number == 0:
        # The classifier may own and normalize its input. Isolate that input
        # without cloning the comparison-only incumbent report.
        current = deepcopy(current)
    else:
        # Normalize from the verified lower projection instead of trusting
        # the incumbent's internal observation field declaration.
        current = expected
    context = {
        "start_number": number,
        "current": current,
        "levels": levels[:number],
        "native_levels": native_levels[:number],
        "level_reports": reports[:number],
        "formal_outputs": formal_outputs[:number],
        "pending_diagnostics": pending[:number],
        "level_inputs": level_inputs[:number],
        "quality_frontiers": {
            key: deepcopy(value)
            for key, value in (incumbent.get("_quality_frontiers") or {}).items()
            if int(str(key).upper().lstrip("L") or 0) < number
        },
        "incumbent_levels": levels,
        "incumbent_native_levels": native_levels,
        "incumbent_level_reports": reports,
        "incumbent_formal_outputs": formal_outputs,
        "incumbent_pending_diagnostics": pending,
        "incumbent_quality_frontiers": incumbent_entry(
            incumbent.get("_quality_frontiers") or {}
        ),
        "execution_sink": execution_sink if execution_sink is not None else {},
    }
    sink = context["execution_sink"]
    token = _SUFFIX_EXECUTION_SINK.set(sink)
    try:
        result = classify_postfilter_recursive(
            l0_segments,
            symbol=symbol,
            max_level=target,
            selection_overrides={
                f"L{number}": tuple(
                    (int(edge[0]), int(edge[1])) for edge in selection_prefix
                )
            },
            capture_quality_frontiers=True,
            _suffix_context=context,
        )
    finally:
        _SUFFIX_EXECUTION_SINK.reset(token)
    execution = result.get("_suffix_execution") or {}
    if result.get("status") == "complete" and execution.get("target_reached") is not True:
        raise RuntimeError("postfilter suffix reported incomplete chain as complete")
    return result


__all__ = ["POLICY_VERSION", "classify_postfilter_recursive"]
