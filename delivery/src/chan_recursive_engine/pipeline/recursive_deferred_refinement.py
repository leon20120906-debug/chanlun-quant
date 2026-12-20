"""Cold-only fallback over already completed lower-level candidate edges.

This is selection, never qualification: a rejected upper partition may ask for
one legal refinement of an uncommitted lower completed block. Frozen prefixes,
source atoms, completion proofs and projection rules are not edited.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, Iterator, Mapping, Sequence

from .deferred_completion_selection import (
    capture_completion_frontier,
    use_completion_selection_prefix,
    unpartitioned_full_history_scope,
)
from .final_walk_audit import audit_final_same_level_walks
from .l0_whole_priority import EPSILON
from .v26_tail_scope import resolve_tail_scope


def cold_unfrozen_selection_allowed(rows: Sequence[Mapping[str, Any]], level: str) -> bool:
    scope = resolve_tail_scope(rows, level)
    return bool(
        scope
        and (scope.get("status") == "new_level" or (scope.get("status") == "resolved" and (scope.get("scope_evidence") or {}).get("rule_change_rebaseline") is True))
        and unpartitioned_full_history_scope(scope.get("scope_evidence") or {})
        and not scope.get("fixed_prefix_edges")
        and not scope.get("fixed_historical_prefix_units")
        and not scope.get("retained_source_edges")
        and not scope.get("errors")
    )


def entry_hard_clean(entry: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
    audit = audit_final_same_level_walks(entry["payload"])
    validation = entry.get("validation") or {}
    required = (
        "no_internal_residual", "pending_only_at_physical_right",
        "no_internal_pending_gap", "confirmed_plus_pending_exactly_covers_input",
        "no_even_confirmed_unit", "no_same_direction_adjacent_walk",
        "l1_projection_sequence_valid", "projected_count_matches_final_walks",
        "projected_direction_matches_source_walk", "only_edge_nonprojectable_walks",
    )
    failed = [name for name in required if validation.get(name) is not True]
    ok = audit.get("fail_count") == 0 and not failed
    return ok, {"audit_fail_count": audit.get("fail_count"), "failed_contracts": failed}


def _physical_completed_cuts(entry: Mapping[str, Any]) -> list[tuple[Any, ...]]:
    payload = entry["payload"]
    by_idx = {int(row["idx"]): row for row in payload.get("segments") or []}
    cuts = []
    for unit in payload.get("final_units") or []:
        if unit.get("completion_state") != "complete" or unit.get("unit_type") != "walk":
            continue
        first, last = by_idx[int(unit["start_seg_idx"])], by_idx[int(unit["end_seg_idx"])]
        roots = first.get("source_root_l0_segment_indices") or first.get("source_l0_segment_indices") or []
        origin = (min(int(value) for value in roots) if roots else None,
                  str(first.get("t1") or ""), float(first["p1"]), str(unit["direction"]))
        cuts.append((origin, float(last["p2"]), str(last.get("t2") or "")))
    return cuts


def _prefer_parent(candidate: Mapping[str, Any], incumbent: Mapping[str, Any]) -> tuple[bool, bool]:
    """Compare first physical completed-cut divergence, never changed local idx."""
    left, right = _physical_completed_cuts(candidate), _physical_completed_cuts(incumbent)
    for new, old in zip(left, right):
        if new == old:
            continue
        if new[0] != old[0]:
            return False, True  # No cross-origin/direction price comparison.
        if abs(new[1] - old[1]) > EPSILON:
            return (new[1] > old[1] if new[0][-1] == "up" else new[1] < old[1]), False
        if new[2] != old[2]:
            return new[2] > old[2], False
    return False, False  # Equal physical cuts preserve the original enumeration order.


def _known_selection_rejection(error: RuntimeError) -> bool:
    message = str(error)
    return message.startswith("deferred_completion_selection_rejected:") or message == (
        "terminal pending reverse completion lost its exact pending suffix"
    )


def _refinements(
    block: Mapping[str, Any], graph: Mapping[int, Sequence[Mapping[str, Any]]],
) -> Iterator[list[tuple[int, int]]]:
    """Enumerate finite odd refinements, keeping original real-p2 ordering."""
    first, last = int(block["start_seg_idx"]), int(block["end_seg_idx"])
    direction = str(block["direction"])

    def visit(start: int, prior: str, path: list[tuple[int, int]]):
        if start == last + 1:
            if len(path) >= 3 and len(path) % 2 == 1:
                yield list(path)
            return
        options = [edge for edge in graph.get(start, ())
                   if int(edge["end_seg_idx"]) <= last
                   and str(edge["direction"]) != prior
                   and (path or str(edge["direction"]) == direction)]
        options.sort(key=lambda edge: (
            -float(edge["end_price"]) if edge["direction"] == "up" else float(edge["end_price"]),
            -int(edge["end_seg_idx"]),
        ))
        for edge in options:
            end = int(edge["end_seg_idx"])
            if end < start or end - start + 1 < 3 or (end - start + 1) % 2 == 0:
                continue
            # The unsplit original edge is the already rejected baseline.
            if not path and end == last:
                continue
            path.append((start, end))
            yield from visit(end + 1, str(edge["direction"]), path)
            path.pop()

    yield from visit(first, "", [])


def try_cold_completed_block_refinement(
    *, child: Mapping[str, Any], parent: Mapping[str, Any],
    frontier: Mapping[str, Any], symbol: str,
    classify_level: Callable[..., dict[str, Any]],
    materialize_child: Callable[..., Mapping[str, Any]] | None = None,
    query_parent: Callable[..., Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Try original-proof subpaths; retain both original entries on failure.

    Optional callbacks decouple staged execution from whole-level
    classification without changing candidate enumeration or ranking:

    * ``materialize_child`` receives ``rows``, ``symbol``, ``level_name`` and
      ``selection_prefix``.  It returns ``status='resolved'`` with ``entry``
      (and optionally ``frontier``), ``status='rejected'``, or
      ``status='needs_dependencies'``.
    * ``query_parent`` receives ``rows``, ``symbol``, ``level_name``,
      ``candidate_child`` and ``baseline_parent``.  It uses the same statuses
      and returns ``entry`` for ``resolved``.

    ``needs_dependencies`` is propagated immediately because a missing parent
    dependency makes exhaustive best-candidate ranking incomplete; it is never
    recorded as a failed candidate or an empty parent graph.  With no callbacks
    both paths retain the shipped ``classify_level`` behavior.
    """
    rows = list(child["payload"].get("segments") or [])
    level = str(child["level"])
    report: dict[str, Any] = {
        "policy": "cold_unfrozen_completed_block_refinement_after_parent_failure",
        "child_level": level, "parent_level": str(parent["level"]),
        "baseline_parent": entry_hard_clean(parent)[1],
        "source_atoms_rewritten": False, "qualification_expanded": False,
        "attempts": [], "selected": False, "physical_origin_comparison_fallback_count": 0,
    }
    if any((entry.get("payload", {}).get("rules") or {}).get("endpoint_policy") != "legacy_compatible"
           for entry in (child, parent)):
        report["reason"] = "endpoint_policy_is_not_legacy_compatible"
        return None, report
    if not cold_unfrozen_selection_allowed(rows, level):
        report["reason"] = "frozen_or_not_caller_verified_cold_full"
        return None, report
    child_ok, child_check = entry_hard_clean(child)
    if not child_ok:
        report.update(reason="child_is_not_hard_clean", child_check=child_check)
        return None, report
    graph: dict[int, list[Mapping[str, Any]]] = {}
    for edge in frontier.get("completed_edges") or []:
        graph.setdefault(int(edge["start_seg_idx"]), []).append(edge)
    blocks = [edge for edge in frontier.get("selected_path") or [] if edge.get("is_walk") is True]
    if not blocks or int(blocks[0]["start_seg_idx"]) != int(frontier.get("domain_start_seg_idx", -1)):
        report["reason"] = "no_complete_frontier_at_classification_head"
        return None, report
    original = [(int(edge["start_seg_idx"]), int(edge["end_seg_idx"])) for edge in blocks]
    best: dict[str, Any] | None = None
    best_attempt: dict[str, Any] | None = None
    # Latest changed block preserves the longest already legal physical prefix.
    # Within it the original directional-p2 order remains the tie-break.
    for position in range(len(blocks) - 1, -1, -1):
        block = blocks[position]
        if int(block["end_seg_idx"]) - int(block["start_seg_idx"]) + 1 < 9:
            continue
        for replacement in _refinements(block, graph):
            prefix = original[:position] + replacement + original[position + 1:]
            attempt: dict[str, Any] = {
                "original_block": list(original[position]),
                "replacement": [list(edge) for edge in replacement],
            }
            # This context constrains only selection in the rebuilt real graph.
            # Failure of an original gate is a rejected trial, never a bypass.
            child_frontier: dict[str, Any] = {}
            try:
                if materialize_child is None:
                    with (
                        capture_completion_frontier(level, child_frontier),
                        use_completion_selection_prefix(level, prefix),
                    ):
                        alternate_child = classify_level(
                            rows, symbol=symbol, level_name=level
                        )
                else:
                    child_result = materialize_child(
                        rows=rows,
                        symbol=symbol,
                        level_name=level,
                        selection_prefix=tuple(prefix),
                    )
                    child_status = str(child_result.get("status") or "")
                    if child_status == "needs_dependencies":
                        attempt.update(
                            status="needs_dependencies",
                            reason=str(
                                child_result.get("reason")
                                or "child_materialization_needs_dependencies"
                            ),
                        )
                        report["attempts"].append(attempt)
                        report.update(
                            status="needs_dependencies",
                            reason=attempt["reason"],
                            needs_dependencies=deepcopy(
                                child_result.get("dependencies") or []
                            ),
                        )
                        return None, report
                    if child_status == "rejected":
                        attempt.update(
                            rejected_by_original_selection_gate=str(
                                child_result.get("reason")
                                or "child_materialization_rejected"
                            )
                        )
                        report["attempts"].append(attempt)
                        continue
                    if child_status not in {"resolved", "failed"} or not isinstance(
                        child_result.get("entry"), Mapping
                    ):
                        raise RuntimeError(
                            "invalid deferred child materialization callback result"
                        )
                    alternate_child = child_result["entry"]
                    callback_frontier = child_result.get("frontier")
                    if isinstance(callback_frontier, Mapping):
                        child_frontier.update(callback_frontier)
            except RuntimeError as error:
                if not _known_selection_rejection(error):
                    raise
                attempt["rejected_by_original_selection_gate"] = str(error)
                report["attempts"].append(attempt)
                continue
            good_child, check_child = entry_hard_clean(alternate_child)
            attempt["child"] = check_child
            if not good_child:
                report["attempts"].append(attempt)
                continue
            next_rows = list(alternate_child.get("formal_next_segments") or [])
            if not next_rows:
                attempt["reason"] = "no_formal_child_projection"
                report["attempts"].append(attempt)
                continue
            parent_frontier: dict[str, Any] = {}
            try:
                if query_parent is None:
                    with capture_completion_frontier(
                        str(parent["level"]), parent_frontier
                    ):
                        alternate_parent = classify_level(
                            next_rows,
                            symbol=symbol,
                            level_name=str(parent["level"]),
                        )
                else:
                    parent_result = query_parent(
                        rows=next_rows,
                        symbol=symbol,
                        level_name=str(parent["level"]),
                        candidate_child=alternate_child,
                        baseline_parent=parent,
                    )
                    parent_status = str(parent_result.get("status") or "")
                    if parent_status == "needs_dependencies":
                        attempt.update(
                            status="needs_dependencies",
                            reason=str(
                                parent_result.get("reason")
                                or "parent_query_needs_dependencies"
                            ),
                        )
                        report["attempts"].append(attempt)
                        report.update(
                            status="needs_dependencies",
                            reason=attempt["reason"],
                            needs_dependencies=deepcopy(
                                parent_result.get("dependencies") or []
                            ),
                        )
                        return None, report
                    if parent_status == "rejected":
                        attempt.update(
                            rejected_by_original_selection_gate=str(
                                parent_result.get("reason")
                                or "parent_query_rejected"
                            )
                        )
                        report["attempts"].append(attempt)
                        continue
                    if parent_status not in {"resolved", "failed"} or not isinstance(
                        parent_result.get("entry"), Mapping
                    ):
                        raise RuntimeError(
                            "invalid deferred parent query callback result"
                        )
                    alternate_parent = parent_result["entry"]
                    callback_frontier = parent_result.get("frontier")
                    if isinstance(callback_frontier, Mapping):
                        parent_frontier.update(callback_frontier)
            except RuntimeError as error:
                if not _known_selection_rejection(error):
                    raise
                attempt["rejected_by_original_selection_gate"] = str(error)
                report["attempts"].append(attempt)
                continue
            good_parent, check_parent = entry_hard_clean(alternate_parent)
            attempt["parent"] = check_parent
            report["attempts"].append(attempt)
            if not good_parent:
                continue
            attempt["parent_physical_completed_cuts"] = _physical_completed_cuts(alternate_parent)
            preferred, fallback = (True, False) if best is None else _prefer_parent(alternate_parent, best["parent"])
            report["physical_origin_comparison_fallback_count"] += int(fallback)
            if preferred:
                best = {"child": alternate_child, "parent": alternate_parent,
                        "child_frontier": child_frontier,
                        "parent_frontier": parent_frontier}
                best_attempt = dict(attempt, prefix=[list(edge) for edge in prefix])
    if best is not None and best_attempt is not None:
        report.update(selected=True, reason="hard_clean_alternatives_ranked_by_parent_physical_directional_p2",
                      selected_original_block=best_attempt["original_block"],
                      selected_replacement=best_attempt["replacement"],
                      selected_prefix=best_attempt["prefix"])
        return best, report
    report["reason"] = "no_single_completed_block_refinement_repairs_parent"
    return None, report
