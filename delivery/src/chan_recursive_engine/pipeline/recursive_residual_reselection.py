"""Cold failure recovery over a trusted residual's existing completed graph.

This changes selection only.  The caller proves the terminal residual and its
exact direct-child mapping after the shipped one-block recovery has failed.
Every replacement covers the same child source interval.  Qualification,
projection, audits and parent preference remain the existing implementations.
"""
from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
from contextvars import ContextVar
from copy import deepcopy
import math
from numbers import Real
from typing import Any, Callable, Iterator, Mapping, Sequence

from .deferred_completion_selection import (
    capture_completion_frontier, use_completion_selection_prefix,
)
from .recursive_deferred_refinement import (
    _known_selection_rejection, _physical_completed_cuts, _prefer_parent,
    cold_unfrozen_selection_allowed, entry_hard_clean,
)
from .search_runtime import runtime_check


_PROBE_ACTIVE: ContextVar[bool] = ContextVar("completed_region_reselection_probe", default=False)


def residual_reselection_probe_active() -> bool:
    return _PROBE_ACTIVE.get()


def source_identity_equal(expected: Any, actual: Any, *, field: str = "") -> bool:
    """Preserve identity/confirmation types; permit normal price conversion.

    Python considers True == 1 and integer ids == equal floats.  Neither is
    source identity preservation.  Price fields may be normalized from an int
    to an equal float, but booleans are never prices or integer identities.
    """
    price_field = field.lower() in {"p1", "p2", "low", "high", "price", "zd", "zg", "dd", "gg"} or field.endswith("_price")
    if (price_field and not isinstance(expected, bool) and not isinstance(actual, bool)
            and isinstance(expected, Real) and isinstance(actual, Real)):
        return bool(math.isfinite(expected) and math.isfinite(actual) and expected == actual)
    if type(expected) is not type(actual):
        return False
    if isinstance(expected, Mapping):
        actual_keys = {(type(key), key): key for key in actual}
        return bool(len(expected) == len(actual)
                    and all((type(key), key) in actual_keys
                            and source_identity_equal(key, actual_keys[(type(key), key)])
                            and source_identity_equal(value, actual[actual_keys[(type(key), key)]], field=str(key))
                            for key, value in expected.items()))
    if isinstance(expected, (list, tuple)):
        return bool(len(expected) == len(actual)
                    and all(source_identity_equal(left, right, field=field)
                            for left, right in zip(expected, actual)))
    return bool(expected == actual)


def _typed_unit_identities(entry: Mapping[str, Any]) -> bool:
    for unit in entry["payload"].get("final_units") or []:
        for field in ("final_unit_id", "start_seg_idx", "end_seg_idx", "segment_count",
                      "completion_confirming_seg_idx", "decision_asof_seg_idx"):
            if unit.get(field) is not None and type(unit[field]) is not int:
                return False
        for field in ("is_sure", "frozen", "source_atoms_all_confirmed", "retained_historical_cut"):
            if unit.get(field) is not None and type(unit[field]) is not bool:
                return False
        indices = unit.get("segment_indices")
        if indices is not None and (not isinstance(indices, (list, tuple))
                                    or any(type(value) is not int for value in indices)):
            return False
    return True


def _completed_prefix(entry: Mapping[str, Any]) -> tuple[tuple[int, int], ...]:
    return tuple((int(unit["start_seg_idx"]), int(unit["end_seg_idx"]))
                 for unit in entry["payload"].get("final_units") or []
                 if unit.get("unit_type") == "walk"
                 and unit.get("completion_state") == "complete")


def _frontier_prefix(frontier: Mapping[str, Any]) -> tuple[tuple[int, int], ...]:
    return tuple((int(edge["start_seg_idx"]), int(edge["end_seg_idx"]))
                 for edge in frontier.get("selected_path") or []
                 if edge.get("is_walk") is True)


def _preserves_rows(expected: Sequence[Mapping[str, Any]], actual: Any) -> bool:
    # The classifier may add its explicit-field receipts; it may not remove or
    # change any caller-owned source value, including confirmation/provenance.
    return bool(isinstance(actual, (list, tuple)) and len(expected) == len(actual)
                and all(isinstance(right, Mapping)
                        and all(key in right and source_identity_equal(value, right[key], field=str(key))
                                for key, value in left.items())
                        for left, right in zip(expected, actual)))


def _trusted_rows(rows: Sequence[Mapping[str, Any]], completed: set[int]) -> bool:
    indices = []
    for row in rows:
        if not isinstance(row, Mapping) or type(row.get("idx")) is not int:
            return False
        index = row["idx"]
        indices.append(index)
        if type(row.get("is_sure")) is not bool or (
            index in completed and row["is_sure"] is not True
        ):
            return False
        values = {}
        for key in ("p1", "p2", "low", "high"):
            value = row.get(key)
            if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
                return False
            values[key] = float(value)
        if (values["low"] > min(values["p1"], values["p2"])
                or values["high"] < max(values["p1"], values["p2"])
                or not row.get("t1") or not row.get("t2")):
            return False
    return bool(indices and indices == list(range(indices[0], indices[0] + len(indices)))
                and completed <= set(indices))


def _projection_is_exact(entry: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> bool:
    # Reuse the actual projector rather than trusting stored validation flags
    # or reconstructing a reduced, potentially incomplete projection identity.
    from .same_level_recursive import (
        _formal_next_segments, project_confirmed_walks_to_next_level,
    )
    expected = _formal_next_segments(project_confirmed_walks_to_next_level(
        level_payload=entry["payload"], input_segments=rows,
        input_level=str(entry["level"]), output_level=str(entry["next_level"]),
    ))
    return bool(source_identity_equal(expected, list(entry.get("formal_next_segments") or []))
                and all(row.get("is_sure") is True for row in expected))


def _region_prefixes(
    blocks: Sequence[Mapping[str, Any]], first: int, last: int,
    graph: Mapping[int, Sequence[Mapping[str, Any]]],
) -> Iterator[tuple[tuple[int, int], ...]]:
    """Lazy, unique complete paths, latest first changed original block first.

    Within that group use V51's directional real-p2 and latest-end ordering.
    Paths may cross old boundaries or independently refine several blocks.
    The unchanged original path is the only omitted path.  Iterative DFS keeps
    storage linear in path depth; no list of all paths or arbitrary cap exists.
    """
    original = tuple((int(b["start_seg_idx"]), int(b["end_seg_idx"])) for b in blocks)
    right = original[last][1]
    for changed in range(last, first - 1, -1):
        runtime_check("v51_residual_reselection_path_group")
        start = original[changed][0]
        direction = str(blocks[changed]["direction"])

        def options(index: int, prior: str, initial: bool):
            candidates = [edge for edge in graph.get(index, ())
                          if str(edge["direction"]) != prior
                          and (not initial or str(edge["direction"]) == direction)
                          and (not initial or (index, int(edge["end_seg_idx"])) != original[changed])]
            candidates.sort(key=lambda edge: (
                -float(edge["end_price"]) if edge["direction"] == "up" else float(edge["end_price"]),
                -int(edge["end_seg_idx"]),
            ))
            return iter(candidates)

        path: list[tuple[int, int]] = []
        stack = [options(start, "", True)]
        while stack:
            runtime_check("v51_residual_reselection_graph_node")
            edge = next(stack[-1], None)
            if edge is None:
                stack.pop()
                if path:
                    path.pop()
                continue
            edge_start, edge_end = int(edge["start_seg_idx"]), int(edge["end_seg_idx"])
            path.append((edge_start, edge_end))
            if edge_end == right:
                if str(edge["direction"]) == str(blocks[last]["direction"]):
                    yield original[:changed] + tuple(path) + original[last + 1:]
                path.pop()
            else:
                stack.append(options(edge_end + 1, str(edge["direction"]), False))


def try_cold_completed_region_reselection(
    *, source_rows: Sequence[Mapping[str, Any]], child: Mapping[str, Any],
    parent: Mapping[str, Any], frontier: Mapping[str, Any],
    related_blocks: Sequence[Mapping[str, Any]], symbol: str,
    classify_level: Callable[..., dict[str, Any]],
    candidate_guard: Callable[[Mapping[str, Any], Mapping[str, Any] | None], str | None],
    materialize_child: Callable[..., Mapping[str, Any]] | None = None,
    query_parent: Callable[..., Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    report: dict[str, Any] = {
        "policy": "cold_trusted_terminal_residual_completed_region_reselection",
        "selected": False, "source_atoms_rewritten": False, "qualification_expanded": False,
        "enumeration_complete": False, "attempt_count": 0, "attempts": [],
        "attempt_log_limit": 64, "attempts_truncated": False,
        "physical_origin_comparison_fallback_count": 0,
    }
    rows = deepcopy(list(source_rows))
    parent_rows = list(parent["payload"].get("segments") or [])
    if any((entry["payload"].get("rules") or {}).get("endpoint_policy") != "legacy_compatible"
           for entry in (child, parent)):
        report["reason"] = "endpoint_policy_is_not_legacy_compatible"
        return None, report
    from .l0_whole_priority import selected_l0_ruleset
    if selected_l0_ruleset() != "ver9" or any(
        not cold_unfrozen_selection_allowed(source, str(entry["level"]))
        for source, entry in ((rows, child), (parent_rows, parent))
    ) or any(unit.get("frozen") is True or unit.get("retained_historical_cut") is True
             for entry in (child, parent) for unit in entry["payload"].get("final_units") or []):
        report["reason"] = "scope_is_not_verified_complete_and_unfrozen"
        return None, report
    blocks = [edge for edge in frontier.get("selected_path") or [] if edge.get("is_walk") is True]
    original = tuple((int(b["start_seg_idx"]), int(b["end_seg_idx"])) for b in blocks)
    related = tuple((int(b["start_seg_idx"]), int(b["end_seg_idx"])) for b in related_blocks)
    if len(related) < 2 or not original or _completed_prefix(child) != original:
        report["reason"] = "no_adjacent_mapped_completed_region"
        return None, report
    try:
        first = original.index(related[0])
    except ValueError:
        report["reason"] = "mapped_region_not_in_selected_path"
        return None, report
    last = first + len(related) - 1
    if original[first:last + 1] != related or any(
        left[1] + 1 != right[0] for left, right in zip(related, related[1:])
    ):
        report["reason"] = "mapped_region_is_not_contiguous_selected_blocks"
        return None, report
    completed = {index for start, end in original for index in range(start, end + 1)}
    if (not _trusted_rows(rows, completed) or not _preserves_rows(rows, child["payload"].get("segments"))
            or not _typed_unit_identities(child) or not _typed_unit_identities(parent)):
        report["reason"] = "child_source_or_confirmation_is_not_trusted"
        return None, report
    if not entry_hard_clean(child)[0] or entry_hard_clean(parent)[0]:
        report["reason"] = "original_child_parent_hard_failure_not_present"
        return None, report
    left, right = related[0][0], related[-1][1]
    graph: dict[int, list[Mapping[str, Any]]] = {}
    seen_edges: dict[tuple[int, int], Mapping[str, Any]] = {}
    duplicate_edges = 0
    for edge in frontier.get("completed_edges") or []:
        start, end = int(edge["start_seg_idx"]), int(edge["end_seg_idx"])
        if (left <= start <= end <= right and end - start + 1 >= 3
                and (end - start + 1) % 2 == 1 and edge.get("direction") in {"up", "down"}):
            prior = seen_edges.get((start, end))
            if prior is not None:
                if any(prior.get(key) != edge.get(key) for key in ("direction", "start_price", "end_price")):
                    raise RuntimeError("residual reselection frontier has conflicting completed geometry")
                duplicate_edges += 1
                continue
            seen_edges[(start, end)] = edge
            graph.setdefault(start, []).append(edge)
    report.update(allowed_child_interval=[left, right], related_original_blocks=[list(x) for x in related],
                  completed_edge_count=sum(map(len, graph.values())),
                  duplicate_selection_edges_removed=duplicate_edges,
                  enumeration_order="latest_first_changed_original_block_then_directional_real_p2_then_latest_end",
                  ranking="existing_parent_physical_origin_directional_p2")
    source_snapshot = deepcopy(rows)
    child_payload_source = deepcopy(child["payload"]["segments"])
    status_counts: Counter[str] = Counter()
    best = None
    best_attempt = None

    def record(attempt):
        report["attempt_count"] += 1
        status_counts[str(attempt["status"])] += 1
        report["attempt_status_counts"] = dict(status_counts)
        if len(report["attempts"]) < report["attempt_log_limit"]:
            report["attempts"].append(attempt)
        else:
            report["attempts_truncated"] = True

    def query(request, callback, prefix=None):
        if callback is not None:
            token = _PROBE_ACTIVE.set(True)
            try:
                result = callback(**request)
            finally:
                _PROBE_ACTIVE.reset(token)
            status = str(result.get("status") or "")
            if status in {"needs_dependencies", "rejected"}:
                return result
            if status not in {"resolved", "failed"} or not isinstance(result.get("entry"), Mapping):
                raise RuntimeError("invalid residual reselection materialization callback result")
            return result
        captured = {}
        with capture_completion_frontier(str(request["level_name"]), captured):
            if prefix is None:
                entry = classify_level(request["rows"], symbol=symbol, level_name=request["level_name"])
            else:
                with use_completion_selection_prefix(str(request["level_name"]), prefix):
                    entry = classify_level(request["rows"], symbol=symbol, level_name=request["level_name"])
        return {"status": "resolved", "entry": entry, "frontier": captured}

    for prefix in _region_prefixes(blocks, first, last, graph):
        runtime_check("v51_residual_reselection_materialization")
        attempt: dict[str, Any] = {"prefix": [list(x) for x in prefix]}
        # Candidate-specific audit/preparation memos must not accumulate in
        # the surrounding full-input request for every path in this search.
        from .classifier_candidate_graph_cache import use_classifier_candidate_graph_cache
        from .final_walk_audit import use_independent_audit_replay_cache
        trial_scope = ExitStack()
        trial_scope.enter_context(use_classifier_candidate_graph_cache(binding="v51_residual_reselection_trial"))
        trial_scope.enter_context(use_independent_audit_replay_cache(
            binding="v51_residual_reselection_trial", share_level_preparation=True,
        ))
        try:
            child_result = query(dict(rows=rows, symbol=symbol, level_name=str(child["level"]),
                                      selection_prefix=prefix), materialize_child, prefix)
            if not source_identity_equal(source_snapshot, rows):
                raise RuntimeError("residual reselection mutated caller source rows")
            if child_result.get("status") == "needs_dependencies":
                attempt.update(status="needs_dependencies", phase="child")
                record(attempt)
                report.update(status="needs_dependencies", reason=child_result.get("reason") or "child_needs_dependencies",
                              needs_dependencies=deepcopy(child_result.get("dependencies") or []))
                return None, report
            if child_result.get("status") == "rejected":
                attempt.update(status="child_rejected", reason=child_result.get("reason"))
                record(attempt)
                continue
            alternate_child = child_result["entry"]
            if (not source_identity_equal(child_payload_source, alternate_child["payload"].get("segments"))
                    or not _typed_unit_identities(alternate_child) or _completed_prefix(alternate_child) != prefix):
                attempt.update(status="child_source_or_selection_changed")
                record(attempt)
                continue
            good_child, child_check = entry_hard_clean(alternate_child)
            attempt["child"] = child_check
            if not good_child or not _projection_is_exact(alternate_child, rows):
                attempt.update(status="child_audit_or_projection_rejected")
                record(attempt)
                continue
            reason = candidate_guard(alternate_child, None)
            if reason:
                attempt.update(status="child_scope_rejected", reason=reason)
                record(attempt)
                continue
            child_frontier = child_result.get("frontier") or {}
            if _frontier_prefix(child_frontier) != prefix:
                raise RuntimeError("residual reselection child frontier does not bind selected path")
            next_rows = deepcopy(list(alternate_child.get("formal_next_segments") or []))
            projection_snapshot = deepcopy(next_rows)
            child_units_snapshot = deepcopy(alternate_child["payload"].get("final_units"))
            parent_result = query(dict(rows=next_rows, symbol=symbol, level_name=str(parent["level"]),
                                       candidate_child=alternate_child, baseline_parent=parent), query_parent)
            if (not source_identity_equal(source_snapshot, rows)
                    or not source_identity_equal(projection_snapshot, next_rows)
                    or not source_identity_equal(child_payload_source, alternate_child["payload"].get("segments"))
                    or not source_identity_equal(projection_snapshot, alternate_child.get("formal_next_segments"))
                    or not source_identity_equal(child_units_snapshot, alternate_child["payload"].get("final_units"))):
                raise RuntimeError("residual reselection parent query mutated child source or projection")
            if parent_result.get("status") == "needs_dependencies":
                attempt.update(status="needs_dependencies", phase="parent")
                record(attempt)
                report.update(status="needs_dependencies", reason=parent_result.get("reason") or "parent_needs_dependencies",
                              needs_dependencies=deepcopy(parent_result.get("dependencies") or []))
                return None, report
            if parent_result.get("status") == "rejected":
                attempt.update(status="parent_rejected", reason=parent_result.get("reason"))
                record(attempt)
                continue
            alternate_parent = parent_result["entry"]
            if (not _preserves_rows(next_rows, alternate_parent["payload"].get("segments"))
                    or not _typed_unit_identities(alternate_parent)):
                attempt.update(status="parent_source_rejected")
                record(attempt)
                continue
            good_parent, parent_check = entry_hard_clean(alternate_parent)
            attempt["parent"] = parent_check
            reason = candidate_guard(alternate_child, alternate_parent)
            if not good_parent or reason or not _projection_is_exact(alternate_parent, next_rows):
                attempt.update(status="parent_audit_projection_or_scope_rejected", reason=reason)
                record(attempt)
                continue
            parent_frontier = parent_result.get("frontier") or {}
            if _frontier_prefix(parent_frontier) != _completed_prefix(alternate_parent):
                raise RuntimeError("residual reselection parent frontier does not bind selected path")
            attempt.update(status="hard_clean", parent_physical_completed_cuts=_physical_completed_cuts(alternate_parent))
            record(attempt)
            preferred, fallback = (True, False) if best is None else _prefer_parent(alternate_parent, best["parent"])
            report["physical_origin_comparison_fallback_count"] += int(fallback)
            if preferred:
                best = {"child": alternate_child, "parent": alternate_parent,
                        "child_frontier": child_frontier, "parent_frontier": parent_frontier,
                        "dependency_read_receipts": deepcopy(
                            list(child_result.get("transient_read_receipts") or [])
                            + list(parent_result.get("transient_read_receipts") or [])
                        )}
                best_attempt = deepcopy(attempt)
        except RuntimeError as error:
            if not _known_selection_rejection(error):
                raise
            attempt.update(status="original_selection_gate_rejected", reason=str(error))
            record(attempt)
        finally:
            trial_scope.close()
    runtime_check("v51_residual_reselection_complete")
    report["enumeration_complete"] = True
    if best is not None:
        report.update(selected=True, reason="hard_clean_region_alternatives_ranked_by_parent_physical_directional_p2",
                      selected_prefix=best_attempt["prefix"], selected_attempt=best_attempt,
                      selected_dependency_read_receipts=deepcopy(best["dependency_read_receipts"]))
        return best, report
    report["reason"] = "no_completed_region_reselection_repairs_parent"
    return None, report
