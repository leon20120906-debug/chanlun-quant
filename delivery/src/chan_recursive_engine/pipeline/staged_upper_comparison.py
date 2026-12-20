"""Targeted native-graph evidence for staged upper-level comparisons.

The bounded-window probe remains the cheap primary proof.  This module is its
source-bound fallback: it prepares the real parent graph for both inputs,
closes the affected completion/confirmation dependency cone, and materializes
only the selected walks in that cone.  It never calls the graph's full-entry or
selection-prefix materializers.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, Mapping, Sequence

from ..diagnostics.endpoint_quality import _lower_source_trace
from .local_quality_selection import (
    _UnmappableLocalityEvidence,
    _normalize_witness,
    _physical_segment_signature,
    _revision,
    _roots,
)
from .real_endpoint_selection import prove_edge_real_endpoints
from .staged_window_evidence import _local_gate, _physical_delta


PrepareGraph = Callable[
    [Sequence[Mapping[str, Any]], str, str], Any
]
_GRAPH_VIEW_CACHE_MAX_ENTRIES = 4


def _ordered_signature(rows: Sequence[Mapping[str, Any]]) -> tuple[Any, ...]:
    return tuple(_physical_segment_signature(row) for row in rows)


def _row_roots(row: Mapping[str, Any]) -> frozenset[int]:
    return frozenset(_roots(row))


def _all_roots(rows: Sequence[Mapping[str, Any]]) -> frozenset[int]:
    return frozenset(root for row in rows for root in _roots(row))


def _common_ends(left: tuple[Any, ...], right: tuple[Any, ...]) -> tuple[int, int]:
    prefix = 0
    limit = min(len(left), len(right))
    while prefix < limit and left[prefix] == right[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and left[-suffix - 1] == right[-suffix - 1]:
        suffix += 1
    return prefix, suffix


def _runtime_binding() -> dict[str, Any]:
    """Capture every non-source input used by graph identity construction."""
    from .l0_whole_priority import (
        RULE_VERSION,
        rule_configuration,
        selected_endpoint_policy,
        selected_l0_ruleset,
    )
    from .v26_tail_scope import tail_scope_memo_binding

    value = {
        "rule_version": str(RULE_VERSION),
        "ruleset": str(selected_l0_ruleset()),
        "endpoint_policy": str(selected_endpoint_policy()),
        "rule_configuration": deepcopy(rule_configuration()),
        "tail_scope": deepcopy(tail_scope_memo_binding()),
    }
    return {"revision": _revision(value), "value": value}


def _dependency_result(
    level: str,
    reason: str,
    dependencies: Sequence[Mapping[str, Any]] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    rows = [deepcopy(dict(item)) for item in (dependencies or [])]
    if not rows:
        rows = [{"kind": str(reason)}]
    rejection = {"level": level, "reason": reason}
    return {
        "status": "needs_dependencies",
        "eligible": False,
        "improvements": [],
        "quality_improved": False,
        "endpoint_improvement_proved": False,
        "rejection_reasons": [rejection],
        "dependencies": rows,
        "reason": reason,
        **fields,
    }


def _compact_targeted_projection_evidence(
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    """Keep the targeted audit receipt without retaining materialized payloads.

    The caller has already used the full evidence to validate real units,
    projections and independent audit gates.  Results and caches need only the
    source binding, requested identities and gate outcomes; copying the full
    nested receipts would duplicate units, dependency units and audit witnesses.
    """
    def integer(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return -1

    projections = []
    for row in evidence.get("formal_next_segments") or []:
        if not isinstance(row, Mapping):
            continue
        projections.append({
            "idx": integer(row.get("idx", -1)),
            "name": str(row.get("name") or ""),
            "source_level": str(row.get("source_level") or ""),
            "source_level_local_indices": [
                integer(value)
                for value in row.get("source_level_local_indices") or []
            ],
            "is_sure": row.get("is_sure"),
            "confirmation_status": str(
                row.get("confirmation_status") or ""
            ),
        })

    units = []
    for unit in evidence.get("units") or []:
        if not isinstance(unit, Mapping):
            continue
        units.append({
            "final_unit_id": integer(unit.get("final_unit_id", -1)),
            "unit_type": str(unit.get("unit_type") or ""),
            "start_seg_idx": integer(unit.get("start_seg_idx", -1)),
            "end_seg_idx": integer(unit.get("end_seg_idx", -1)),
            "completion_state": str(unit.get("completion_state") or ""),
            "is_sure": unit.get("is_sure"),
            "direction": str(unit.get("direction") or ""),
        })

    receipts = []
    for receipt in evidence.get("receipts") or []:
        if not isinstance(receipt, Mapping):
            continue
        audit = receipt.get("audit") or {}
        unit = receipt.get("unit") or receipt.get("entry") or {}
        projection = receipt.get("formal_projection") or {}
        receipts.append({
            "status": str(receipt.get("status") or ""),
            "reason": str(receipt.get("reason") or ""),
            "projection_status": str(
                receipt.get("projection_status") or ""
            ),
            "unit": {
                "final_unit_id": integer(unit.get("final_unit_id", -1)),
                "unit_type": str(unit.get("unit_type") or ""),
                "start_seg_idx": integer(unit.get("start_seg_idx", -1)),
                "end_seg_idx": integer(unit.get("end_seg_idx", -1)),
            } if isinstance(unit, Mapping) else None,
            "projection": {
                "idx": integer(projection.get("idx", -1)),
                "name": str(projection.get("name") or ""),
                "is_sure": projection.get("is_sure"),
            } if isinstance(projection, Mapping) and projection else None,
            "audit": {
                "status": str(audit.get("status") or ""),
                "blocking_issue_types": [
                    str(value)
                    for value in audit.get("blocking_issue_types") or []
                ],
            } if isinstance(audit, Mapping) else None,
            "audit_scope": str(receipt.get("audit_scope") or ""),
        })

    result = {
        "schema_version": "targeted_projection_compact_receipt_v1",
        "compacted": True,
        "status": str(evidence.get("status") or ""),
        "reason": str(evidence.get("reason") or ""),
        "dependencies": [
            deepcopy(dict(item))
            for item in evidence.get("dependencies") or []
            if isinstance(item, Mapping)
        ],
        "actual_read_scope": deepcopy(dict(
            evidence.get("actual_read_scope") or {}
        )),
        "source_binding": deepcopy(dict(
            evidence.get("source_binding") or {}
        )),
        "audit_scope": str(evidence.get("audit_scope") or ""),
        "formal_next_segments": projections,
        "units": units,
        "receipts": receipts,
    }
    result["receipt_revision"] = _revision(result)
    return result


def _neutral(level: str, **fields: Any) -> dict[str, Any]:
    return {
        "status": "proved",
        "eligible": True,
        "improvements": [],
        "quality_improved": False,
        "endpoint_improvement_proved": False,
        "rejection_reasons": [],
        "evidence_level": level,
        **fields,
    }


def _has_quality_improvement(result: Mapping[str, Any]) -> bool:
    for improvement in result.get("improvements") or []:
        kind = str(improvement.get("kind") or "")
        if (
            "physical_bad_endpoint_removed" in kind
            or "bad_roots_reduced" in kind
            or "failure_count_reduced" in kind
            or kind == "projection_hidden_count_reduced"
        ):
            return True
    return False


def _roots_from_normalized(value: Any) -> frozenset[int]:
    found: set[int] = set()

    def visit(item: Any) -> None:
        if (
            isinstance(item, tuple)
            and len(item) == 2
            and item[0] == "physical_segment"
            and isinstance(item[1], tuple)
            and item[1]
        ):
            roots = item[1][0]
            if isinstance(roots, tuple):
                found.update(int(root) for root in roots)
            return
        if isinstance(item, (tuple, list)):
            for child in item:
                visit(child)

    visit(value)
    return frozenset(found)


def _completion_binding(
    edge: Mapping[str, Any],
    rows_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[Any, frozenset[int], Any]:
    normalized = _normalize_witness(
        edge.get("completion_confirmation"), rows_by_idx,
        "completion_confirmation",
    )
    dependency_roots = set(_roots_from_normalized(normalized))
    confirming = edge.get("completion_confirming_seg_idx")
    confirming_signature = None
    if confirming is not None:
        confirming_row = rows_by_idx.get(int(confirming))
        if confirming_row is None:
            raise _UnmappableLocalityEvidence(
                "completion_confirming_seg_idx:unknown_source_index:"
                f"{confirming}"
            )
        confirming_signature = _physical_segment_signature(confirming_row)
        dependency_roots.update(_roots(confirming_row))
    return normalized, frozenset(dependency_roots), confirming_signature


def _edge_view(
    edge: Mapping[str, Any],
    rows_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    indices = tuple(int(value) for value in edge.get("source_segment_indices") or [])
    source_rows = [rows_by_idx[index] for index in indices if index in rows_by_idx]
    if len(source_rows) != len(indices) or not source_rows:
        raise _UnmappableLocalityEvidence(
            "selected_edge_has_unbound_source_segment_indices"
        )
    source_signatures = tuple(
        _physical_segment_signature(row) for row in source_rows
    )
    roots = tuple(root for row in source_rows for root in _roots(row))
    normalized, dependency_roots, confirming_signature = _completion_binding(
        edge, rows_by_idx,
    )
    first, last = source_rows[0], source_rows[-1]
    geometry = (
        str(edge.get("direction") or ""),
        str(first.get("t1") or ""), first.get("p1"),
        str(last.get("t2") or ""), last.get("p2"),
        min(float(row["low"]) for row in source_rows),
        max(float(row["high"]) for row in source_rows),
    )
    completion = (
        bool(edge.get("is_walk") is True),
        edge.get("completion_confirming_seg_idx") is not None,
        normalized,
        confirming_signature,
    )
    return {
        "edge": edge,
        "range": (int(edge["start_seg_idx"]), int(edge["end_seg_idx"])),
        "indices": indices,
        "roots": roots,
        "root_set": frozenset(roots),
        "dependency_roots": dependency_roots,
        "source": source_signatures,
        "geometry": geometry,
        "completion": completion,
        # Under one runtime binding the formal projector is deterministic from
        # these four source-bound facts.  Affected units are still projected
        # and independently audited below; this token only protects reuse of
        # units outside the edit cone without materializing them.
        "projection_invariant": (
            bool(edge.get("is_walk") is True), source_signatures,
            geometry, completion,
        ),
    }


def _graph_view(product: Any, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    rows_list = [dict(row) for row in rows]
    rows_by_idx: dict[int, dict[str, Any]] = {}
    for row in rows_list:
        raw_idx = row.get("idx")
        if isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
            raise _UnmappableLocalityEvidence(
                f"parent_input_has_non_integer_idx:{raw_idx!r}"
            )
        if raw_idx in rows_by_idx:
            raise _UnmappableLocalityEvidence(
                f"parent_input_has_duplicate_idx:{raw_idx}"
            )
        roots = _roots(row)
        if not roots:
            raise _UnmappableLocalityEvidence(
                f"parent_input_has_no_physical_roots:{raw_idx}"
            )
        rows_by_idx[raw_idx] = row

    physical_indices = tuple(rows_by_idx)
    scope = deepcopy(dict(product.actual_read_scope or {}))
    if int(scope.get("physical_source_count", -1)) != len(rows_list):
        raise _UnmappableLocalityEvidence(
            "graph_physical_source_count_does_not_bind_input"
        )
    expected_physical_range = (
        [physical_indices[0], physical_indices[-1]] if physical_indices else None
    )
    if scope.get("physical_source_range") != expected_physical_range:
        raise _UnmappableLocalityEvidence(
            "graph_physical_source_range_does_not_bind_input"
        )

    domain_range = scope.get("classification_domain_range")
    domain_count = int(scope.get("classification_domain_count", -1))
    if domain_range is None:
        domain_indices: tuple[int, ...] = ()
    elif (
        not isinstance(domain_range, (list, tuple))
        or len(domain_range) != 2
        or int(domain_range[0]) not in rows_by_idx
        or int(domain_range[1]) not in rows_by_idx
    ):
        raise _UnmappableLocalityEvidence(
            "graph_classification_domain_range_is_not_source_bound"
        )
    else:
        positions = {value: position for position, value in enumerate(physical_indices)}
        begin = positions[int(domain_range[0])]
        end = positions[int(domain_range[1])]
        if begin > end:
            raise _UnmappableLocalityEvidence(
                "graph_classification_domain_range_is_reversed"
            )
        domain_indices = physical_indices[begin:end + 1]
    if domain_count != len(domain_indices):
        raise _UnmappableLocalityEvidence(
            "graph_classification_domain_count_does_not_bind_input"
        )

    edges = [dict(edge) for edge in product.selected_edges]
    selected_indices = tuple(
        int(value)
        for edge in edges
        for value in edge.get("source_segment_indices") or []
    )
    if selected_indices != domain_indices:
        raise _UnmappableLocalityEvidence(
            "selected_native_path_does_not_exactly_cover_classification_domain"
        )
    if str((product.diagnostics or {}).get("selected_terminal_kind") or "") == "blocked_suffix":
        raise _UnmappableLocalityEvidence(
            "selected_native_path_has_blocked_suffix"
        )

    views = []
    for edge in edges:
        indices = tuple(
            int(value) for value in edge.get("source_segment_indices") or []
        )
        if not indices:
            raise _UnmappableLocalityEvidence(
                "selected_native_path_has_empty_edge"
            )
        if (
            int(edge.get("start_seg_idx", -1)) != indices[0]
            or int(edge.get("end_seg_idx", -1)) != indices[-1]
        ):
            raise _UnmappableLocalityEvidence(
                "selected_edge_range_does_not_match_its_sources"
            )
        if edge.get("is_walk") is True and not isinstance(
            edge.get("completion_confirmation"), Mapping
        ):
            raise _UnmappableLocalityEvidence(
                "selected_completed_walk_has_no_native_confirmation"
            )
        views.append(_edge_view(edge, rows_by_idx))

    return {
        "product": product,
        "rows": rows_list,
        "rows_by_idx": rows_by_idx,
        "physical_indices": physical_indices,
        "domain_indices": domain_indices,
        "domain_roots": frozenset(
            root for index in domain_indices for root in _roots(rows_by_idx[index])
        ),
        "edges": views,
        "scope": scope,
    }


def _changed_roots(
    before_rows: Sequence[Mapping[str, Any]],
    after_rows: Sequence[Mapping[str, Any]],
) -> frozenset[int]:
    left = _ordered_signature(before_rows)
    right = _ordered_signature(after_rows)
    prefix, suffix = _common_ends(left, right)
    old_end = len(before_rows) - suffix if suffix else len(before_rows)
    new_end = len(after_rows) - suffix if suffix else len(after_rows)
    changed = list(before_rows[prefix:old_end]) + list(after_rows[prefix:new_end])
    return _all_roots(changed)


def _close_dependency_roots(
    seed: frozenset[int],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> frozenset[int]:
    closure = set(seed)
    changed = True
    while changed:
        changed = False
        for graph in (before, after):
            for row in graph["rows"]:
                roots = _row_roots(row)
                if roots.intersection(closure) and not roots <= closure:
                    closure.update(roots)
                    changed = True
            for edge in graph["edges"]:
                dependencies = edge["root_set"] | edge["dependency_roots"]
                if dependencies.intersection(closure) and not dependencies <= closure:
                    closure.update(dependencies)
                    changed = True
            edges = graph["edges"]
            if (
                len(edges) >= 2
                and edges[-2]["edge"].get("is_walk") is True
                and edges[-1]["edge"].get("is_walk") is not True
            ):
                # The physical pending suffix is a lifecycle dependency of its
                # direct predecessor.  Treat both as one comparison cone even
                # though only the completed walk has a formal projection.
                linked = edges[-2]["root_set"] | edges[-1]["root_set"]
                if linked.intersection(closure) and not linked <= closure:
                    closure.update(linked)
                    changed = True
    return frozenset(closure)


def _coverability_boundary_units(
    level: str,
    graph: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    cached = graph.get("_coverability_boundary_units")
    if isinstance(cached, list):
        return cached, None
    evidence = graph["product"].coverability_evidence()
    if (
        evidence.get("status") != "resolved"
        or evidence.get("coverable") is not True
        or evidence.get("domain_path_exact") is not True
        or evidence.get("physical_path_exact") is not True
        or evidence.get("hard_errors")
    ):
        return [], _dependency_result(
            level,
            str(evidence.get("reason") or "native_parent_coverability_unresolved"),
            evidence.get("dependencies") or [{
                "kind": "legal_native_head_and_physical_tail",
                "hard_errors": list(evidence.get("hard_errors") or []),
            }],
            coverability=evidence,
        )
    units = [
        dict(unit) for unit in evidence.get("head_and_tail_units") or []
        if isinstance(unit, Mapping)
    ]
    if any(
        str(unit.get("completion_state") or "") == "blocked"
        or unit.get("hard_structure_violations")
        for unit in units
    ):
        return [], _dependency_result(
            level,
            "native_parent_boundary_unit_failed_hard_gate",
            [{"kind": "hard_clean_native_boundary_units"}],
            coverability=evidence,
        )
    graph["_coverability_boundary_units"] = units
    graph["_coverability_evidence"] = deepcopy(evidence)
    return units, None


def _outside_rows(
    graph: Mapping[str, Any], closure: frozenset[int],
) -> tuple[Any, ...]:
    return tuple(
        _physical_segment_signature(row)
        for row in graph["rows"]
        if _row_roots(row).isdisjoint(closure)
    )


def _outside_edge_map(
    graph: Mapping[str, Any], closure: frozenset[int],
) -> dict[tuple[int, ...], Mapping[str, Any]]:
    result: dict[tuple[int, ...], Mapping[str, Any]] = {}
    for edge in graph["edges"]:
        if not edge["root_set"].isdisjoint(closure):
            continue
        key = tuple(edge["roots"])
        if key in result:
            raise _UnmappableLocalityEvidence(
                "outside_native_path_has_duplicate_physical_owner"
            )
        result[key] = edge
    return result


def _outside_gate(
    level: str,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    closure: frozenset[int],
) -> list[dict[str, Any]]:
    reasons: list[dict[str, Any]] = []
    if _outside_rows(before, closure) != _outside_rows(after, closure):
        reasons.append({
            "level": level,
            "reason": "outside_edit_cone_sources_changed",
        })
    old = _outside_edge_map(before, closure)
    new = _outside_edge_map(after, closure)
    if old.keys() != new.keys():
        reasons.append({
            "level": level,
            "reason": "outside_edit_cone_unit_ownership_changed",
            "removed_owner_roots": [
                list(value) for value in sorted(old.keys() - new.keys())
            ],
            "added_owner_roots": [
                list(value) for value in sorted(new.keys() - old.keys())
            ],
        })
    for key in old.keys() & new.keys():
        prior, current = old[key], new[key]
        for field, reason in (
            ("source", "outside_edit_cone_unit_source_changed"),
            ("geometry", "outside_edit_cone_geometry_changed"),
            ("completion", "outside_edit_cone_completion_confirmation_changed"),
            ("projection_invariant", "outside_edit_cone_projection_changed"),
        ):
            if prior[field] != current[field]:
                reasons.append({
                    "level": level,
                    "reason": reason,
                    "owner_roots": list(key),
                })
    return reasons


def _affected_requests(
    level: str,
    graph: dict[str, Any],
    closure: frozenset[int],
    seed: frozenset[int],
) -> tuple[list[tuple[int, int]], dict[str, Any] | None]:
    touched = [
        edge for edge in graph["edges"]
        if not (edge["root_set"] | edge["dependency_roots"]).isdisjoint(closure)
    ]
    non_walks = [edge for edge in touched if edge["edge"].get("is_walk") is not True]
    if non_walks:
        boundary_units, problem = _coverability_boundary_units(level, graph)
        if problem is not None:
            return [], problem
        by_range = {
            (int(unit.get("start_seg_idx", -1)), int(unit.get("end_seg_idx", -1))): unit
            for unit in boundary_units
        }
        for edge in non_walks:
            unit = by_range.get(edge["range"])
            if unit is None or str(unit.get("unit_type") or "") not in {
                "boundary_pending", "residual", "historical_prefix_residual",
            }:
                return [], _dependency_result(
                    level,
                    "affected_parent_nonwalk_lacks_legal_boundary_evidence",
                    [{
                        "kind": "legal_native_boundary_unit",
                        "start_seg_idx": edge["range"][0],
                        "end_seg_idx": edge["range"][1],
                    }],
                )
    covered = frozenset(root for edge in touched for root in edge["root_set"])
    missing = sorted(seed - covered)
    if missing:
        return [], _dependency_result(
            level,
            "changed_parent_sources_lack_legal_completed_coverage",
            [{"kind": "legal_completed_parent_coverage", "root_indices": missing}],
        )
    requests = [
        edge["range"]
        for edge in touched
        if edge["edge"].get("is_walk") is True
    ]
    if len(requests) != len(set(requests)):
        return [], _dependency_result(
            level,
            "affected_parent_walk_ranges_are_ambiguous",
            [{"kind": "unambiguous_selected_parent_walks"}],
        )
    return requests, None


def _targeted_boundary_snapshots(
    level: str,
    graph: dict[str, Any],
    closure: frozenset[int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None]:
    edges = [
        edge for edge in graph["edges"]
        if edge["edge"].get("is_walk") is not True
        and not (
            edge["root_set"] | edge["dependency_roots"]
        ).isdisjoint(closure)
    ]
    if not edges:
        return [], [], None
    ranges = [edge["range"] for edge in edges]
    if len(ranges) != len(set(ranges)):
        return [], [], _dependency_result(
            level,
            "affected_parent_boundary_ranges_are_ambiguous",
            [{"kind": "unambiguous_selected_parent_boundaries"}],
        )
    snapshots: list[dict[str, Any]] = []
    selected_units: list[dict[str, Any]] = []
    for edge in edges:
        if not edge["root_set"] or not edge["root_set"] <= closure:
            return [], [], _dependency_result(
                level,
                "targeted_parent_boundary_escaped_closed_dependency_cone",
                [{
                    "kind": "closed_parent_dependency_cone",
                    "range": list(edge["range"]),
                    "outside_roots": sorted(edge["root_set"] - closure),
                }],
            )
        evidence = graph["product"].query_boundary(
            start_seg_idx=edge["range"][0],
            end_seg_idx=edge["range"][1],
        )
        audit = evidence.get("audit") or {}
        if (
            evidence.get("status") != "resolved"
            or str(audit.get("status") or "") != "pass"
            or audit.get("blocking_issue_types")
        ):
            return [], [], _dependency_result(
                level,
                str(
                    evidence.get("reason")
                    or "affected_parent_boundary_failed_independent_targeted_audit"
                ),
                evidence.get("dependencies") or [{
                    "kind": "passing_independent_targeted_boundary_audit",
                    "start_seg_idx": edge["range"][0],
                    "end_seg_idx": edge["range"][1],
                    "issue_types": list(audit.get("blocking_issue_types") or []),
                }],
                targeted_boundary=evidence,
            )
        unit = evidence.get("unit")
        if not isinstance(unit, Mapping):
            return [], [], _dependency_result(
                level,
                "affected_parent_boundary_has_no_audited_real_unit",
                [{
                    "kind": "audited_targeted_parent_boundary_unit",
                    "range": list(edge["range"]),
                }],
                targeted_boundary=evidence,
            )
        if (
            str(unit.get("unit_type") or "") not in {
                "boundary_pending", "residual", "historical_prefix_residual",
            }
            or (
                int(unit.get("start_seg_idx", -1)),
                int(unit.get("end_seg_idx", -1)),
            ) != edge["range"]
        ):
            return [], [], _dependency_result(
                level,
                "targeted_materializer_returned_wrong_parent_boundary_unit",
                [{
                    "kind": "requested_native_parent_boundary",
                    "range": list(edge["range"]),
                }],
                targeted_boundary=evidence,
            )
        indices = tuple(int(value) for value in unit.get("segment_indices") or [])
        if indices != edge["indices"]:
            return [], [], _dependency_result(
                level,
                "targeted_boundary_unit_source_coverage_mismatch",
                [{
                    "kind": "exact_native_boundary_source_coverage",
                    "range": list(edge["range"]),
                }],
                targeted_boundary=evidence,
            )
        source_rows = [graph["rows_by_idx"][index] for index in indices]
        roots = tuple(root for row in source_rows for root in _roots(row))
        first, last = source_rows[0], source_rows[-1]
        geometry = {
            "t1": str(first.get("t1") or ""),
            "p1": first.get("p1"),
            "t2": str(last.get("t2") or ""),
            "p2": last.get("p2"),
            "low": min(float(row["low"]) for row in source_rows),
            "high": max(float(row["high"]) for row in source_rows),
            "direction": str(unit.get("direction") or ""),
        }
        if (
            unit.get("start_price") is not None
            and float(unit["start_price"]) != float(first["p1"])
        ) or (
            unit.get("end_price") is not None
            and float(unit["end_price"]) != float(last["p2"])
        ):
            return [], [], _dependency_result(
                level,
                "targeted_boundary_unit_geometry_mismatch",
                [{
                    "kind": "source_derived_native_boundary_geometry",
                    "range": list(edge["range"]),
                }],
                targeted_boundary=evidence,
            )
        snapshots.append({
            "range": list(edge["range"]),
            "unit_type": str(unit.get("unit_type") or ""),
            "completion_state": str(unit.get("completion_state") or ""),
            "is_sure": unit.get("is_sure"),
            "source_indices": list(indices),
            "roots": list(roots),
            "source": [
                _physical_segment_signature(row) for row in source_rows
            ],
            "geometry": geometry,
            "independent_audit_status": "pass",
        })
        selected_units.append(deepcopy(dict(unit)))
    return snapshots, selected_units, None


def _targeted_entry(
    level: str,
    graph: Mapping[str, Any],
    requests: Sequence[tuple[int, int]],
    closure: frozenset[int],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    product = graph["product"]
    evidence = product.native_projection_evidence(requests=requests)
    if evidence.get("status") != "resolved":
        return None, _dependency_result(
            level,
            str(evidence.get("reason") or "targeted_parent_projection_unresolved"),
            evidence.get("dependencies") or [
                {"kind": "targeted_parent_projection", "requests": list(requests)}
            ],
            targeted_projection=_compact_targeted_projection_evidence(evidence),
        )
    receipts = list(evidence.get("receipts") or [])
    if len(receipts) != len(requests):
        return None, _dependency_result(
            level,
            "targeted_parent_projection_receipt_count_mismatch",
            [{"kind": "one_targeted_audit_per_affected_walk"}],
            targeted_projection=_compact_targeted_projection_evidence(evidence),
        )

    units: list[dict[str, Any]] = []
    projections: list[dict[str, Any]] = []
    projection_statuses: list[dict[str, Any]] = []
    for request, receipt in zip(requests, receipts):
        audit = receipt.get("audit") or {}
        if (
            receipt.get("status") != "resolved"
            or str(audit.get("status") or "") != "pass"
            or audit.get("blocking_issue_types")
        ):
            return None, _dependency_result(
                level,
                "affected_parent_walk_failed_independent_targeted_audit",
                [{
                    "kind": "passing_independent_targeted_walk_audit",
                    "start_seg_idx": request[0],
                    "end_seg_idx": request[1],
                    "issue_types": list(audit.get("blocking_issue_types") or []),
                }],
                targeted_projection=_compact_targeted_projection_evidence(evidence),
            )
        unit = receipt.get("unit")
        projection = receipt.get("formal_projection")
        projection_status = str(receipt.get("projection_status") or "")
        if not isinstance(unit, Mapping):
            return None, _dependency_result(
                level,
                "affected_parent_walk_has_no_audited_real_unit",
                [{
                    "kind": "audited_targeted_parent_unit",
                    "start_seg_idx": request[0],
                    "end_seg_idx": request[1],
                }],
                targeted_projection=_compact_targeted_projection_evidence(evidence),
            )
        if not isinstance(projection, Mapping) and projection_status != "not_formal":
            return None, _dependency_result(
                level,
                "affected_parent_walk_formal_eligibility_unresolved",
                [{
                    "kind": "audited_formal_or_legal_pending_projection",
                    "start_seg_idx": request[0],
                    "end_seg_idx": request[1],
                    "projection_status": projection_status,
                }],
                targeted_projection=_compact_targeted_projection_evidence(evidence),
            )
        if (
            str(unit.get("unit_type") or "") != "walk"
            or str(unit.get("completion_state") or "") != "complete"
            or (int(unit.get("start_seg_idx", -1)), int(unit.get("end_seg_idx", -1)))
            != request
        ):
            return None, _dependency_result(
                level,
                "targeted_materializer_returned_wrong_parent_unit",
                [{"kind": "requested_completed_parent_walk", "range": list(request)}],
                targeted_projection=_compact_targeted_projection_evidence(evidence),
            )
        for dependency_unit in receipt.get("dependency_units") or []:
            if (
                isinstance(dependency_unit, Mapping)
                and str(dependency_unit.get("unit_type") or "") == "walk"
                and (
                    int(dependency_unit.get("start_seg_idx", -1)),
                    int(dependency_unit.get("end_seg_idx", -1)),
                ) != request
            ):
                return None, _dependency_result(
                    level,
                    "targeted_materializer_expanded_to_unrequested_parent_walk",
                    [{"kind": "strict_targeted_materialization", "range": list(request)}],
                    targeted_projection=_compact_targeted_projection_evidence(evidence),
                )
        unit_roots = frozenset(
            root
            for index in unit.get("segment_indices") or []
            for root in _roots(graph["rows_by_idx"][int(index)])
        )
        if not unit_roots or not unit_roots <= closure:
            return None, _dependency_result(
                level,
                "targeted_parent_unit_escaped_closed_dependency_cone",
                [{
                    "kind": "closed_parent_dependency_cone",
                    "outside_roots": sorted(unit_roots - closure),
                }],
                targeted_projection=_compact_targeted_projection_evidence(evidence),
            )
        units.append(deepcopy(dict(unit)))
        formal = isinstance(projection, Mapping)
        projection_statuses.append({
            "range": [request[0], request[1]],
            "formal": formal,
            "projection_status": projection_status or (
                "formal" if formal else "not_formal"
            ),
        })
        if formal:
            projections.append(deepcopy(dict(projection)))

    boundary_snapshots, boundary_units, boundary_problem = (
        _targeted_boundary_snapshots(level, graph, closure)
    )
    if boundary_problem is not None:
        return None, boundary_problem
    units.extend(boundary_units)
    covered_roots = frozenset(
        root
        for unit in units
        for index in unit.get("segment_indices") or []
        for root in _roots(graph["rows_by_idx"][int(index)])
    )

    projections.sort(key=lambda row: int(row.get("idx", 0)))
    return {
        "level": level,
        "payload": {
            "segments": deepcopy(graph["rows"]),
            "final_units": units,
        },
        "formal_next_segments": projections,
        "targeted_walk_projection_statuses": projection_statuses,
        "targeted_boundary_snapshots": boundary_snapshots,
        "targeted_coverage_roots": sorted(covered_roots),
        "targeted_projection_evidence": evidence,
    }, None


def _boundary_snapshot_gate(
    level: str,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    edit_roots: frozenset[int],
) -> list[dict[str, Any]]:
    reasons: list[dict[str, Any]] = []
    old_coverage = frozenset(int(value) for value in before.get(
        "targeted_coverage_roots"
    ) or [])
    new_coverage = frozenset(int(value) for value in after.get(
        "targeted_coverage_roots"
    ) or [])
    if old_coverage != new_coverage:
        reasons.append({
            "level": level,
            "reason": "affected_native_unit_root_coverage_changed",
            "removed_roots": sorted(old_coverage - new_coverage),
            "added_roots": sorted(new_coverage - old_coverage),
        })

    def root_facts(entry: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
        result: dict[int, dict[str, Any]] = {}
        for snapshot in entry.get("targeted_boundary_snapshots") or []:
            semantics = (
                str(snapshot.get("unit_type") or ""),
                str(snapshot.get("completion_state") or ""),
                snapshot.get("is_sure"),
            )
            for signature in snapshot.get("source") or []:
                signature_roots = (
                    signature[0]
                    if isinstance(signature, (list, tuple)) and signature
                    else []
                )
                for root in signature_roots:
                    result[int(root)] = {
                        "semantics": semantics,
                        "source": deepcopy(signature),
                    }
        return result

    old = root_facts(before)
    new = root_facts(after)
    for root in sorted(old.keys() & new.keys()):
        if old[root]["semantics"] != new[root]["semantics"]:
            reasons.append({
                "level": level,
                "reason": "affected_boundary_state_changed",
                "root": root,
            })
        if root not in edit_roots and (
            old[root]["source"] != new[root]["source"]
        ):
            reasons.append({
                "level": level,
                "reason": "outside_edit_roots_boundary_source_or_geometry_changed",
                "root": root,
            })
    return reasons


def _recursive_geometry_authorization(
    binding: Mapping[str, Any],
) -> dict[str, Any] | None:
    raw = (binding.get("value") or {}).get("tail_scope")
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        return None
    cold, _rebaseline_flag, plan = raw
    if cold is True:
        return {
            "kind": "verified_cold_full_initialization",
            "runtime_binding": binding["revision"],
        }
    if not isinstance(plan, Mapping) or plan.get("rule_change_rebaseline") is not True:
        return None
    required = (
        "scope_revision",
        "baseline_manifest_revision",
        "baseline_algorithm_revision",
    )
    if any(not str(plan.get(field) or "") for field in required):
        return None
    return {
        "kind": "verified_rule_change_full_history_rebaseline",
        "runtime_binding": binding["revision"],
        **{field: str(plan[field]) for field in required},
        "all_current_source": True,
        "old_partition_reused": False,
    }


def _projection_subset(
    row: Mapping[str, Any], fields: Sequence[str],
) -> dict[str, Any]:
    return {field: deepcopy(row.get(field)) for field in fields}


_RECURSIVE_GEOMETRY_FIELDS = (
    "idx", "name", "t1", "t2", "p1", "p2", "high", "low", "dir",
    "direction", "is_sure", "source", "source_level",
    "source_level_local_indices", "source_root_l0_segment_indices",
    "segment_count", "rule",
)


def _build_selected_projection_geometry(
    graph: dict[str, Any],
    authorization: Mapping[str, Any],
) -> dict[str, Any]:
    """Map immutable selected-edge facts into next-level evidence geometry.

    This is not a formal-output projector.  It omits every field that requires
    a materialized final unit and is accepted only under the full-source cold
    or verified rule-change authorization checked by the caller.
    """
    from .formal_walk_confirmation import physical_suffix_pending_chain
    from .l0_whole_priority import normalize_source, same_level_geometry_rows
    from .same_level_recursive import (
        _direct_suffix_pending_predecessor,
        _direction_token,
        _projection_lifecycle_fields,
        _root_l0_indices,
    )

    product = graph["product"]
    level = str(product.base_level).upper()
    output_level = (
        f"L{int(level[1:]) + 1}"
        if level.startswith("L") and level[1:].isdigit()
        else f"{level}_PARENT"
    )
    normalized = same_level_geometry_rows(
        normalize_source(graph["rows"]),
        base_level=level,
        endpoint_policy="legacy_compatible",
    )
    by_idx = {int(row["idx"]): row for row in normalized}
    indices = list(by_idx)
    scope = graph["scope"]
    actual_range = [indices[0], indices[-1]] if indices else None
    if (
        str(scope.get("scope_kind") or "") != "full_level"
        or scope.get("physical_source_range") != actual_range
        or int(scope.get("physical_source_count", -1)) != len(indices)
    ):
        return {
            "status": "needs_dependencies",
            "reason": "recursive_geometry_requires_exact_full_level_source_scope",
            "dependencies": [{"kind": "exact_full_level_actual_read_scope"}],
        }

    path_indices = [
        int(value)
        for edge in product.selected_edges
        for value in edge.get("source_segment_indices") or []
    ]
    if path_indices != list(graph["domain_indices"]):
        return {
            "status": "needs_dependencies",
            "reason": "recursive_geometry_selected_path_does_not_cover_domain",
            "dependencies": [{"kind": "complete_selected_native_path"}],
        }

    boundary_units: list[dict[str, Any]] = []
    if any(edge.get("is_walk") is not True for edge in product.selected_edges):
        boundary_units, boundary_problem = _coverability_boundary_units(
            level, graph,
        )
        if boundary_problem is not None:
            return boundary_problem
    suffix_pending_units, suffix_pending_start = physical_suffix_pending_chain(
        boundary_units,
        max_input_idx=max(by_idx, default=0),
    )

    rows: list[dict[str, Any]] = []
    eligibility: list[dict[str, Any]] = []
    for raw_edge in product.selected_edges:
        edge = dict(raw_edge)
        if edge.get("is_walk") is not True:
            continue
        start = int(edge["start_seg_idx"])
        end = int(edge["end_seg_idx"])
        source_indices = [
            int(value) for value in edge.get("source_segment_indices") or []
        ]
        if (
            not source_indices
            or source_indices[0] != start
            or source_indices[-1] != end
            or any(value not in by_idx for value in source_indices)
        ):
            return {
                "status": "needs_dependencies",
                "reason": "recursive_geometry_walk_source_binding_is_incomplete",
                "dependencies": [{
                    "kind": "exact_selected_walk_source_rows",
                    "range": [start, end],
                }],
            }
        confirmation = edge.get("completion_confirmation")
        confirming = edge.get("completion_confirming_seg_idx")
        if (
            not isinstance(confirmation, Mapping)
            or confirming is None
            or int(confirming) not in by_idx
        ):
            return {
                "status": "needs_dependencies",
                "reason": "recursive_geometry_walk_lacks_bound_confirmation",
                "dependencies": [{
                    "kind": "native_completion_confirmation",
                    "range": [start, end],
                }],
            }
        sources = [by_idx[value] for value in source_indices]
        walk = {
            **edge,
            "unit_type": "walk",
            "completion_state": "complete",
            "segment_indices": source_indices,
        }
        right_pending, right_pending_unit = _direct_suffix_pending_predecessor(
            walk,
            suffix_pending_units=suffix_pending_units,
            suffix_pending_start=suffix_pending_start,
            by_idx=by_idx,
            uniform_rules=True,
            input_level=level,
        )
        confirmation_facts, lifecycle_fields = _projection_lifecycle_fields(
            walk,
            sources,
            right_suffix_pending=right_pending,
            right_pending_unit=right_pending_unit,
        )
        first, last = sources[0], sources[-1]
        direction = str(confirmation_facts.get("geometry_direction") or "")
        if not bool(confirmation_facts.get("direction_matches_geometry")):
            return {
                "status": "needs_dependencies",
                "reason": "recursive_geometry_walk_direction_mismatch",
                "dependencies": [{
                    "kind": "direction_matching_native_walk",
                    "range": [start, end],
                }],
            }
        formal = lifecycle_fields.get("is_sure") is not False
        eligibility.append({
            "range": [start, end],
            "formal": formal,
            "direct_suffix_pending": bool(right_pending),
            "right_pending_range": (
                [
                    int(right_pending_unit.get("start_seg_idx", -1)),
                    int(right_pending_unit.get("end_seg_idx", -1)),
                ]
                if right_pending_unit is not None else None
            ),
        })
        if not formal:
            continue
        roots: list[int] = []
        for source in sources:
            for root in _root_l0_indices(source):
                if root not in roots:
                    roots.append(root)
        ordinal = len(rows) + 1
        rows.append({
            "idx": ordinal,
            "name": f"{output_level}.{ordinal - 1}",
            "t1": str(first.get("t1", "")),
            "t2": str(last.get("t2", "")),
            "p1": float(first["p1"]),
            "p2": float(last["p2"]),
            "high": max(float(row["high"]) for row in sources),
            "low": min(float(row["low"]) for row in sources),
            "dir": _direction_token(direction),
            "direction": direction,
            "is_sure": True,
            "source": "recursive_same_level_confirmed_walk",
            "source_level": level,
            "source_level_local_indices": source_indices,
            "source_root_l0_segment_indices": roots,
            "segment_count": len(source_indices),
            "rule": (
                "one_confirmed_same_level_walk_becomes_one_atomic_segment_"
                "at_the_next_level"
            ),
        })
    nonformal_positions = [
        position for position, item in enumerate(eligibility)
        if item["formal"] is not True
    ]
    if nonformal_positions and nonformal_positions != [len(eligibility) - 1]:
        return {
            "status": "needs_dependencies",
            "reason": "recursive_geometry_has_nonterminal_nonformal_walk",
            "dependencies": [{
                "kind": "full_formal_materialization_for_internal_gap",
                "walk_positions": nonformal_positions,
            }],
        }
    return {
        "status": "resolved",
        "projection_rows": rows,
        "proof": {
            "schema_version": "staged_recursive_projection_geometry_v1",
            "authorization": deepcopy(dict(authorization)),
            "native_identity": str(product.identity),
            "input_level": level,
            "output_level": output_level,
            "actual_read_scope": deepcopy(scope),
            "selected_path_revision": _revision(list(product.selected_edges)),
            "projection_rows_revision": _revision(rows),
            "walk_projection_eligibility": eligibility,
            "boundary_coverability": deepcopy(
                graph.get("_coverability_evidence") or {}
            ),
            "native_projection_evidence_called": False,
            "outside_walk_materialized": False,
            "formal_output_claimed": False,
            "final_independent_audit_required": True,
        },
    }


def _full_projection_geometry(
    level: str,
    graph: dict[str, Any],
    targeted_entry: Mapping[str, Any],
    binding: Mapping[str, Any],
) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None, dict[str, Any]]:
    """Build all selected projection geometry without materializing outside units."""
    authorization = _recursive_geometry_authorization(binding)
    if authorization is None:
        return None, _dependency_result(
            level,
            "recursive_parent_geometry_requires_cold_or_verified_rebaseline_scope",
            [{"kind": "verified_full_source_recursive_geometry_scope"}],
        ), {}

    built = _build_selected_projection_geometry(graph, authorization)
    if built.get("status") != "resolved":
        return None, _dependency_result(
            level,
            str(built.get("reason") or "recursive_parent_geometry_unresolved"),
            built.get("dependencies") or [
                {"kind": "complete_selected_parent_projection_geometry"}
            ],
            recursive_geometry=built,
        ), built

    rows = [dict(row) for row in built.get("projection_rows") or []]
    by_idx = {int(row["idx"]): row for row in rows}
    targeted = list(targeted_entry.get("formal_next_segments") or [])
    if len(by_idx) != len(rows):
        return None, _dependency_result(
            level,
            "recursive_parent_geometry_has_duplicate_projection_ordinal",
            [{"kind": "unique_selected_parent_projection_ordinals"}],
            recursive_geometry=built,
        ), built
    mismatches: list[dict[str, Any]] = []
    for actual in targeted:
        ordinal = int(actual.get("idx", -1))
        expected = by_idx.get(ordinal)
        if expected is None:
            mismatches.append({
                "ordinal": ordinal,
                "reason": "targeted_projection_missing_from_complete_geometry",
            })
            continue
        expected_subset = _projection_subset(
            expected, _RECURSIVE_GEOMETRY_FIELDS,
        )
        actual_subset = _projection_subset(
            actual, _RECURSIVE_GEOMETRY_FIELDS,
        )
        if expected_subset != actual_subset:
            mismatches.append({
                "ordinal": ordinal,
                "reason": "geometry_builder_differs_from_audited_targeted_projection",
                "differing_fields": [
                    field for field in _RECURSIVE_GEOMETRY_FIELDS
                    if expected_subset[field] != actual_subset[field]
                ],
            })
    if mismatches:
        return None, _dependency_result(
            level,
            "complete_parent_projection_geometry_failed_targeted_calibration",
            [{"kind": "targeted_projection_geometry_equivalence", **row}
             for row in mismatches],
            recursive_geometry=built,
        ), built
    expected_eligibility = {
        tuple(int(value) for value in row.get("range") or []): bool(
            row.get("formal")
        )
        for row in (built.get("proof") or {}).get(
            "walk_projection_eligibility"
        ) or []
    }
    actual_eligibility = {
        tuple(int(value) for value in row.get("range") or []): bool(
            row.get("formal")
        )
        for row in targeted_entry.get("targeted_walk_projection_statuses") or []
    }
    eligibility_mismatches = [
        list(request)
        for request, formal in actual_eligibility.items()
        if len(request) != 2 or expected_eligibility.get(request) is not formal
    ]
    if eligibility_mismatches:
        return None, _dependency_result(
            level,
            "complete_parent_projection_eligibility_failed_targeted_calibration",
            [{
                "kind": "targeted_projection_lifecycle_equivalence",
                "range": request,
            } for request in eligibility_mismatches],
            recursive_geometry=built,
        ), built
    evidence = {
        "authorization": authorization,
        "builder": deepcopy(built.get("proof") or {}),
        "outside_walk_materialization_count": 0,
        "targeted_calibration_count": len(targeted),
        "formal_output_claimed": False,
        "use": "next_native_graph_evidence_input_only",
    }
    return rows, None, evidence


def _merge_higher_result(
    direct: Mapping[str, Any],
    higher: Mapping[str, Any],
    *,
    recursive_geometry: Mapping[str, Any],
) -> dict[str, Any]:
    result = deepcopy(dict(direct))
    result["recursive_upper_evidence"] = deepcopy(dict(higher))
    result["recursive_projection_geometry"] = deepcopy(dict(recursive_geometry))
    result["improvements"] = [
        *deepcopy(list(direct.get("improvements") or [])),
        *deepcopy(list(higher.get("improvements") or [])),
    ]
    result["rejection_reasons"] = [
        *deepcopy(list(direct.get("rejection_reasons") or [])),
        *deepcopy(list(higher.get("rejection_reasons") or [])),
    ]
    result["physical_delta"] = (
        deepcopy(direct.get("physical_delta", ())),
        deepcopy(higher.get("physical_delta", ())),
    )
    if higher.get("eligible") is not True or higher.get("status") != "proved":
        result["eligible"] = False
        result["status"] = str(higher.get("status") or "needs_dependencies")
        if higher.get("dependencies"):
            result["dependencies"] = deepcopy(list(higher["dependencies"]))
        if higher.get("reason"):
            result["reason"] = str(higher["reason"])
    improved = _has_quality_improvement(result)
    result["quality_improved"] = improved
    result["endpoint_improvement_proved"] = improved
    return result


class StagedUpperComparison:
    """Compare real parent graphs through targeted, independently audited units."""

    def __init__(
        self,
        symbol: str,
        emit: Callable[[Mapping[str, Any]], None] | None,
        prepare_graph: PrepareGraph | None = None,
        max_level: int = 4,
    ) -> None:
        if not 1 <= int(max_level) <= 4:
            raise ValueError("max_level must be between 1 and 4")
        self.symbol = str(symbol)
        self.emit = emit
        self.max_level = int(max_level)
        self._prepare_graph = prepare_graph
        self._products: dict[tuple[str, str, str], Any] = {}
        self._identity_sources: dict[tuple[str, str], str] = {}
        self._comparisons: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._traces: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._trace_payload_prefixes: set[tuple[Any, ...]] = set()
        self._graph_views: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.product_hits = 0
        self.comparison_hits = 0
        self.trace_hits = 0

    def _emit(self, event: Mapping[str, Any]) -> None:
        if self.emit is not None:
            self.emit(dict(event))

    def _prepare(
        self,
        rows: Sequence[Mapping[str, Any]],
        level: str,
        question: str,
        binding: Mapping[str, Any],
    ) -> Any:
        source_revision = _revision([dict(row) for row in rows])
        if self._prepare_graph is None:
            from .l0_whole_priority import prepare_whole_priority_dependency_graph

            product = prepare_whole_priority_dependency_graph(
                rows, symbol=self.symbol, base_level=str(level).upper(),
            )
        else:
            product = self._prepare_graph(rows, str(level).upper(), question)
        if (
            str(getattr(product, "symbol", "")) != self.symbol
            or str(getattr(product, "base_level", "")).upper()
            != str(level).upper()
            or not str(getattr(product, "identity", ""))
        ):
            raise RuntimeError(
                "staged upper graph callback returned a product for a different source binding"
            )
        identity_key = (str(level).upper(), str(product.identity))
        prior_source = self._identity_sources.get(identity_key)
        if prior_source is not None and prior_source != source_revision:
            raise RuntimeError(
                "staged upper graph identity was reused for different parent sources"
            )
        self._identity_sources[identity_key] = source_revision
        # Consult the callback first: the returned identity also binds active
        # solver inputs (notably a completion-selection prefix) that this
        # comparison layer must not guess.  The request graph store performs
        # the real exact-input reuse.
        key = (str(level).upper(), str(product.identity), source_revision)
        if key in self._products:
            self.product_hits += 1
        self._products[key] = product
        return product

    def _view(
        self,
        product: Any,
        rows: Sequence[Mapping[str, Any]],
        binding: Mapping[str, Any],
        *,
        isolate: bool = True,
    ) -> dict[str, Any]:
        # _prepare must still run first: its callback binds active solver
        # inputs, including the selected prefix.  Cache only the derived view
        # of that exact immutable product, never its one-shot continuation.
        key = (
            binding["revision"], id(product), str(product.identity),
            str(product.base_level).upper(), _revision(rows),
            _revision(product.actual_read_scope),
            str((product.diagnostics or {}).get("selected_terminal_kind") or ""),
        )
        cached = self._graph_views.get(key)
        if cached is None:
            view = _graph_view(product, rows)
            cached = deepcopy({
                name: value for name, value in view.items() if name != "product"
            })
            if len(self._graph_views) >= _GRAPH_VIEW_CACHE_MAX_ENTRIES:
                del self._graph_views[next(iter(self._graph_views))]
        else:
            self._graph_views.pop(key)
        self._graph_views[key] = cached
        if not isolate:
            return {"product": product, **cached}
        # Callers add coverability and other query-local fields to their view.
        # Isolate those additions and all nested source/witness containers.
        return {"product": product, **deepcopy(cached)}

    def snapshot(self) -> dict[str, Any]:
        return {
            "targeted_upper_products": len(self._products),
            "targeted_upper_product_hits": self.product_hits,
            "targeted_upper_comparisons": len(self._comparisons),
            "targeted_upper_comparison_hits": self.comparison_hits,
            "targeted_upper_traces": len(self._traces),
            "targeted_upper_trace_hits": self.trace_hits,
        }

    def compare(
        self,
        level_number: int,
        before_entry: Mapping[str, Any],
        after_entry: Mapping[str, Any],
        edit_roots: Sequence[int] | frozenset[int],
        read_roots: Sequence[int] | frozenset[int],
    ) -> dict[str, Any]:
        number = int(level_number)
        level = f"L{number + 1}"
        before_rows = [
            dict(row) for row in before_entry.get("formal_next_segments") or []
        ]
        after_rows = [
            dict(row) for row in after_entry.get("formal_next_segments") or []
        ]
        binding = _runtime_binding()
        changed = _changed_roots(before_rows, after_rows)
        seed = frozenset(int(root) for root in edit_roots) | changed
        read_binding = tuple(sorted(int(root) for root in read_roots))
        self._emit({
            "event": "targeted_upper_comparison_start",
            "level": level,
            "before_row_count": len(before_rows),
            "after_row_count": len(after_rows),
        })
        # L3 is the last execution level.  A change to its formal output does
        # not authorize preparing or classifying an L4 graph.
        if number >= self.max_level - 1:
            cache_key = (
                number, binding["revision"], "terminal_execution_level",
                _revision(before_rows), _revision(after_rows),
                tuple(sorted(seed)), read_binding,
            )
            cached = self._comparisons.get(cache_key)
            if cached is not None:
                self.comparison_hits += 1
                return deepcopy(cached)
            result = _neutral(
                level,
                comparison_mode="no_parent_above_last_execution_level",
                source_binding={"runtime": binding["revision"]},
                affected_root_indices=sorted(seed),
            )
            self._comparisons[cache_key] = deepcopy(result)
            return deepcopy(result)
        if not before_rows or not after_rows:
            cache_key = (
                number, binding["revision"], "empty_parent_input",
                _revision(before_rows), _revision(after_rows),
                tuple(sorted(seed)), read_binding,
            )
            cached = self._comparisons.get(cache_key)
            if cached is not None:
                self.comparison_hits += 1
                return deepcopy(cached)
            result = _dependency_result(
                level,
                "parent_input_delta_has_no_closed_physical_source_domain",
                [{"kind": "nonempty_source_bound_parent_inputs"}],
            )
            self._comparisons[cache_key] = deepcopy(result)
            return deepcopy(result)

        if _ordered_signature(before_rows) == _ordered_signature(after_rows):
            product = self._prepare(
                before_rows, level, "identical_targeted_upper_input", binding,
            )
            cache_key = (
                number, binding["revision"], product.identity, product.identity,
                tuple(sorted(seed)), read_binding,
            )
            cached = self._comparisons.get(cache_key)
            if cached is not None:
                self.comparison_hits += 1
                return deepcopy(cached)
            result = _neutral(
                level,
                comparison_mode="identical_parent_input_reuse",
                source_binding={
                    "runtime": binding["revision"],
                    "product": product.identity,
                    "actual_read_scope": deepcopy(product.actual_read_scope),
                    "before_source": _revision(before_rows),
                    "after_source": _revision(after_rows),
                },
                affected_root_indices=[],
            )
            self._comparisons[cache_key] = result
            return deepcopy(result)
        if not seed:
            cache_key = (
                number, binding["revision"], "unbound_parent_delta",
                _revision(before_rows), _revision(after_rows), read_binding,
            )
            result = _dependency_result(
                level,
                "parent_input_delta_has_no_closed_physical_source_domain",
                [{"kind": "nonempty_source_bound_parent_inputs"}],
            )
            self._comparisons[cache_key] = result
            return deepcopy(result)

        try:
            before_product = self._prepare(
                before_rows, level, "targeted_upper_comparison_baseline", binding,
            )
            after_product = self._prepare(
                after_rows, level, "targeted_upper_comparison_candidate", binding,
            )
            cache_key = (
                number, binding["revision"],
                before_product.identity, after_product.identity,
                tuple(sorted(seed)), read_binding,
            )
            cached = self._comparisons.get(cache_key)
            if cached is not None:
                self.comparison_hits += 1
                return deepcopy(cached)
            if _runtime_binding()["revision"] != binding["revision"]:
                result = _dependency_result(
                    level,
                    "runtime_rule_or_scope_binding_changed_during_parent_comparison",
                    [{"kind": "stable_rule_and_scope_binding"}],
                )
            else:
                before_graph = self._view(before_product, before_rows, binding)
                after_graph = self._view(after_product, after_rows, binding)
                closure = _close_dependency_roots(seed, before_graph, after_graph)
                outside_reasons = _outside_gate(
                    level, before_graph, after_graph, closure,
                )
                if outside_reasons:
                    result = {
                        "status": "veto",
                        "eligible": False,
                        "improvements": [],
                        "quality_improved": False,
                        "endpoint_improvement_proved": False,
                        "rejection_reasons": outside_reasons,
                        "evidence_level": level,
                    }
                else:
                    old_requests, old_problem = _affected_requests(
                        level, before_graph, closure, seed,
                    )
                    new_requests, new_problem = _affected_requests(
                        level, after_graph, closure, seed,
                    )
                    if old_problem is not None:
                        result = old_problem
                    elif new_problem is not None:
                        result = new_problem
                    else:
                        old_entry, old_problem = _targeted_entry(
                            level, before_graph, old_requests, closure,
                        )
                        new_entry, new_problem = _targeted_entry(
                            level, after_graph, new_requests, closure,
                        )
                        if old_problem is not None:
                            result = old_problem
                        elif new_problem is not None:
                            result = new_problem
                        elif old_entry is None or new_entry is None:
                            raise RuntimeError(
                                "targeted upper comparison lost a resolved entry"
                            )
                        else:
                            boundary_reasons = _boundary_snapshot_gate(
                                level, old_entry, new_entry, seed,
                            )
                            if boundary_reasons:
                                result = {
                                    "status": "veto",
                                    "eligible": False,
                                    "improvements": [],
                                    "quality_improved": False,
                                    "endpoint_improvement_proved": False,
                                    "rejection_reasons": boundary_reasons,
                                    "evidence_level": level,
                                }
                            else:
                                # Dependency closure controls what must be read
                                # and audited.  Only the actual edit/source
                                # delta may relax locality protection.
                                result = _local_gate(old_entry, new_entry, seed)
                            if result.get("status") == "unresolved":
                                result = _dependency_result(
                                    level,
                                    str((result.get("rejection_reasons") or [{}])[0].get(
                                        "reason"
                                    ) or "targeted_parent_quality_evidence_unresolved"),
                                    [{"kind": "mappable_targeted_parent_quality_evidence"}],
                                )
                            else:
                                result = deepcopy(result)
                                improved = _has_quality_improvement(result)
                                result.update(
                                    quality_improved=improved,
                                    endpoint_improvement_proved=improved,
                                    evidence_level=level,
                                    comparison_mode="targeted_native_parent_graph",
                                    physical_delta=_physical_delta(
                                        old_entry, new_entry,
                                    ),
                                    affected_root_indices=sorted(closure),
                                    requested_read_root_indices=sorted(
                                        int(root) for root in read_roots
                                    ),
                                    materialized_before_walk_ranges=[
                                        list(value) for value in old_requests
                                    ],
                                    materialized_after_walk_ranges=[
                                        list(value) for value in new_requests
                                    ],
                                    source_binding={
                                        "runtime": binding["revision"],
                                        "before_product": before_product.identity,
                                        "after_product": after_product.identity,
                                        "before_actual_read_scope": deepcopy(
                                            before_product.actual_read_scope
                                        ),
                                        "after_actual_read_scope": deepcopy(
                                            after_product.actual_read_scope
                                        ),
                                    },
                                    targeted_audits={
                                        "before": (
                                            _compact_targeted_projection_evidence(
                                                old_entry[
                                                    "targeted_projection_evidence"
                                                ]
                                            )
                                        ),
                                        "after": (
                                            _compact_targeted_projection_evidence(
                                                new_entry[
                                                    "targeted_projection_evidence"
                                                ]
                                            )
                                        ),
                                    },
                                )
                                if (
                                    result.get("eligible") is True
                                    and result.get("status") == "proved"
                                    and number < self.max_level - 2
                                ):
                                    old_projection, old_projection_problem, old_geometry = (
                                        _full_projection_geometry(
                                            level, before_graph, old_entry, binding,
                                        )
                                    )
                                    new_projection, new_projection_problem, new_geometry = (
                                        _full_projection_geometry(
                                            level, after_graph, new_entry, binding,
                                        )
                                    )
                                    geometry_evidence = {
                                        "before": old_geometry,
                                        "after": new_geometry,
                                    }
                                    if old_projection_problem is not None:
                                        result = _merge_higher_result(
                                            result,
                                            old_projection_problem,
                                            recursive_geometry=geometry_evidence,
                                        )
                                    elif new_projection_problem is not None:
                                        result = _merge_higher_result(
                                            result,
                                            new_projection_problem,
                                            recursive_geometry=geometry_evidence,
                                        )
                                    elif old_projection is None or new_projection is None:
                                        raise RuntimeError(
                                            "recursive upper comparison lost resolved geometry"
                                        )
                                    elif (
                                        _ordered_signature(old_projection)
                                        == _ordered_signature(new_projection)
                                    ):
                                        higher = _neutral(
                                            f"L{number + 2}",
                                            comparison_mode=(
                                                "identical_recursive_parent_input_reuse"
                                            ),
                                            source_binding={
                                                "runtime": binding["revision"]
                                            },
                                            affected_root_indices=[],
                                        )
                                        result = _merge_higher_result(
                                            result,
                                            higher,
                                            recursive_geometry=geometry_evidence,
                                        )
                                    else:
                                        next_changed = _changed_roots(
                                            old_projection, new_projection,
                                        )
                                        next_domain = (
                                            _all_roots(old_projection)
                                            | _all_roots(new_projection)
                                        )
                                        next_edit = (
                                            seed.intersection(next_domain)
                                            | next_changed
                                        )
                                        higher = self.compare(
                                            number + 1,
                                            {"formal_next_segments": old_projection},
                                            {"formal_next_segments": new_projection},
                                            next_edit,
                                            frozenset(read_binding).intersection(
                                                next_domain
                                            ) | next_changed,
                                        )
                                        result = _merge_higher_result(
                                            result,
                                            higher,
                                            recursive_geometry=geometry_evidence,
                                        )
        except _UnmappableLocalityEvidence as exc:
            result = _dependency_result(
                level,
                "parent_graph_source_or_dependency_binding_unresolved",
                [{"kind": "mappable_native_parent_graph", "detail": str(exc)}],
            )

        result.setdefault("evidence_level", level)
        result.setdefault("comparison_mode", "targeted_native_parent_graph")
        result.setdefault("affected_root_indices", sorted(seed))
        result.setdefault("source_binding", {"runtime": binding["revision"]})
        self._comparisons[cache_key] = deepcopy(result)
        self._emit({
            "event": "targeted_upper_comparison_end",
            "level": level,
            "status": result.get("status"),
            "eligible": result.get("eligible"),
            "affected_root_count": len(result.get("affected_root_indices") or []),
        })
        return deepcopy(result)

    def trace_owner(
        self,
        number: int,
        lower: Mapping[str, Any],
        first: int,
        last: int,
    ) -> dict[str, Any]:
        if int(number) >= 3:
            return {"status": "absent"}
        level = f"L{int(number) + 1}"
        lower_level = f"L{int(number)}"
        rows = [dict(row) for row in lower.get("formal_next_segments") or []]
        owner = next((
            row for row in rows
            if list(row.get("source_level_local_indices") or [None])[0] == int(first)
            and list(row.get("source_level_local_indices") or [None])[-1] == int(last)
        ), None)
        if owner is None:
            return {"status": "absent"}
        binding = _runtime_binding()
        try:
            product = self._prepare(
                rows, level, "targeted_upper_trace_owner", binding,
            )
            prefix_key = (
                int(number), int(first), int(last), binding["revision"],
                product.identity,
            )
            cached = self._traces.get((prefix_key, None))
            if cached is not None:
                self.trace_hits += 1
                return deepcopy(cached)
            payload_rev: str | None = None
            if prefix_key in self._trace_payload_prefixes:
                payload_obj = lower.get("payload")
                payload_core = (
                    {
                        "segments": payload_obj.get("segments"),
                        "final_units": payload_obj.get("final_units"),
                    }
                    if isinstance(payload_obj, Mapping)
                    else payload_obj
                )
                payload_rev = _revision(payload_core)
                cached = self._traces.get((prefix_key, payload_rev))
                if cached is not None:
                    self.trace_hits += 1
                    return deepcopy(cached)
            key: tuple[Any, ...] = (prefix_key, None)
            graph = self._view(product, rows, binding, isolate=False)
            owner_idx = int(owner["idx"])
            covering = [
                edge for edge in graph["edges"] if owner_idx in edge["indices"]
            ]
            if len(covering) != 1:
                result = {
                    "status": "unresolved",
                    "evidence_level": level,
                    "owner_local_segments": [int(first), int(last)],
                    "dependencies": [{
                        "kind": "unambiguous_native_parent_owner",
                        "owner_parent_seg_idx": owner_idx,
                    }],
                    "reason": "owner_has_no_unambiguous_native_parent_unit",
                }
            elif covering[0]["edge"].get("is_walk") is not True:
                result = {
                    "status": "absent",
                    "evidence_level": level,
                    "owner_local_segments": [int(first), int(last)],
                    "reason": "owner_is_in_native_noncompleted_parent_unit",
                    "source_binding": {
                        "runtime": binding["revision"],
                        "product": product.identity,
                    },
                }
            else:
                request = covering[0]["range"]
                targeted, problem = _targeted_entry(
                    level, graph, [request], covering[0]["root_set"],
                )
                if problem is not None:
                    result = {
                        "status": "unresolved",
                        "evidence_level": level,
                        "owner_local_segments": [int(first), int(last)],
                        "dependencies": deepcopy(problem.get("dependencies") or []),
                        "reason": problem.get("reason"),
                    }
                elif targeted is None:
                    raise RuntimeError("targeted owner trace lost its resolved entry")
                else:
                    unit = targeted["payload"]["final_units"][0]
                    proof = prove_edge_real_endpoints(
                        rows, unit, _rows_by_idx=graph["rows_by_idx"],
                    )
                    traces: list[dict[str, Any]] = []
                    if proof["strict_same_level"] and not proof["strict_full_source"]:
                        if payload_rev is None:
                            payload_obj = lower.get("payload")
                            payload_core = (
                                {
                                    "segments": payload_obj.get("segments"),
                                    "final_units": payload_obj.get("final_units"),
                                }
                                if isinstance(payload_obj, Mapping)
                                else payload_obj
                            )
                            payload_rev = _revision(payload_core)
                        self._trace_payload_prefixes.add(prefix_key)
                        key = (prefix_key, payload_rev)
                        traces, unknown, contradictory = _lower_source_trace(
                            proof=proof,
                            rows_by_idx=graph["rows_by_idx"],
                            levels={lower_level: lower},
                            execution_level=level,
                        )
                        if unknown or contradictory:
                            result = {
                                "status": "unresolved",
                                "evidence_level": level,
                                "owner_local_segments": [int(first), int(last)],
                                "dependencies": [{
                                    "kind": "consistent_lower_source_trace",
                                    "unknown": bool(unknown),
                                    "contradictory": bool(contradictory),
                                }],
                                "reason": "targeted_owner_lower_source_trace_unresolved",
                            }
                            self._traces[key] = deepcopy(result)
                            return deepcopy(result)
                    members = list(owner.get("source_level_local_indices") or [])
                    found = [
                        trace for trace in traces
                        if trace.get("direct_lower_segment_indices") == members
                        and trace.get("direct_lower_level") == lower_level
                    ]
                    unit_roots = frozenset(
                        root
                        for index in unit.get("segment_indices") or []
                        for root in _roots(graph["rows_by_idx"][int(index)])
                    )
                    result = {
                        "status": "bound" if found else "absent",
                        "evidence_level": level,
                        "owner_local_segments": [int(first), int(last)],
                        "upper_walk_roots": (
                            [min(unit_roots), max(unit_roots)] if unit_roots else []
                        ),
                        "source_traces": deepcopy(found),
                        "targeted_audit": (
                            _compact_targeted_projection_evidence(
                                targeted["targeted_projection_evidence"]
                            )
                        ),
                        "source_binding": {
                            "runtime": binding["revision"],
                            "product": product.identity,
                            "actual_read_scope": deepcopy(product.actual_read_scope),
                        },
                    }
        except _UnmappableLocalityEvidence as exc:
            result = {
                "status": "unresolved",
                "evidence_level": level,
                "owner_local_segments": [int(first), int(last)],
                "dependencies": [{
                    "kind": "mappable_native_parent_graph",
                    "detail": str(exc),
                }],
                "reason": "parent_graph_source_or_dependency_binding_unresolved",
            }
        self._traces[key] = deepcopy(result)
        self._emit({
            "event": "targeted_upper_trace_owner",
            "level": level,
            "owner": [int(first), int(last)],
            "status": result.get("status"),
        })
        return deepcopy(result)


__all__ = ["StagedUpperComparison"]
