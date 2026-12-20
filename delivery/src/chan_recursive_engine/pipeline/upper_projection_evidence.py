"""Targeted formal projection evidence for one native completed walk.

This module deliberately reuses the production independent auditor and
projector.  It does not classify a level, choose a cut, or construct a report.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence


def targeted_formal_projection(
    *,
    level_payload: Mapping[str, Any],
    input_segments: Sequence[Mapping[str, Any]],
    walk_unit: Mapping[str, Any],
    adjacent_terminal_unit: Mapping[str, Any] | None,
    input_level: str,
    output_level: str,
) -> dict[str, Any]:
    """Audit and project one real unit with its actual direct pending suffix.

    The full physical source remains available to the auditor and projector so
    completion witnesses may name later confirmation atoms.  Only the requested
    formal unit (and its direct physical pending successor, when present) is
    supplied as selected units; no unrequested formal walk is manufactured.
    """
    from .final_walk_audit import audit_targeted_final_same_level_walk
    from .same_level_recursive import (
        _direct_suffix_pending_predecessor,
        _direction_token,
        _projection_lifecycle_fields,
        _root_l0_indices,
    )

    selected_units = [deepcopy(dict(walk_unit))]
    if adjacent_terminal_unit is not None:
        selected_units.append(deepcopy(dict(adjacent_terminal_unit)))
    payload = dict(level_payload)
    payload["segments"] = [dict(row) for row in input_segments]
    payload["final_units"] = selected_units
    unit_id = int(walk_unit.get("final_unit_id", -1))
    audit = audit_targeted_final_same_level_walk(payload, final_unit_id=unit_id, compact_receipt=True)
    if str(audit.get("status") or "") != "pass":
        return {
            "status": "needs_dependencies",
            "dependencies": [{
                "kind": "passing_independent_targeted_walk_audit",
                "final_unit_id": unit_id,
                "issue_types": list(audit.get("blocking_issue_types") or []),
            }],
            "reason": "requested_native_walk_failed_independent_formal_audit",
            "audit": audit,
        }

    by_idx = {
        int(row["idx"]): dict(row)
        for row in input_segments if row.get("idx") is not None
    }
    source_indices = [
        int(value) for value in walk_unit.get("segment_indices") or []
        if int(value) in by_idx
    ]
    if not source_indices:
        return {
            "status": "needs_dependencies",
            "dependencies": [{"kind": "walk_source_atoms", "final_unit_id": unit_id}],
            "reason": "requested_walk_has_no_bound_source_atoms",
            "audit": audit,
        }
    source_rows = [by_idx[value] for value in source_indices]
    pending_units = (
        [dict(adjacent_terminal_unit)]
        if adjacent_terminal_unit is not None
        and str(adjacent_terminal_unit.get("unit_type") or "") == "boundary_pending"
        else []
    )
    pending_start = int(pending_units[0]["start_seg_idx"]) if pending_units else None
    right_pending, right_pending_unit = _direct_suffix_pending_predecessor(
        walk_unit,
        suffix_pending_units=pending_units,
        suffix_pending_start=pending_start,
        by_idx=by_idx,
        uniform_rules=True,
        input_level=input_level,
    )
    confirmation, lifecycle_fields = _projection_lifecycle_fields(
        walk_unit,
        source_rows,
        right_suffix_pending=right_pending,
        right_pending_unit=right_pending_unit,
    )
    if not bool(confirmation["direction_matches_geometry"]):
        return {
            "status": "resolved",
            "entry": deepcopy(dict(walk_unit)),
            "unit": deepcopy(dict(walk_unit)),
            "projection": None,
            "formal_projection": None,
            "projection_status": "not_formal_direction_mismatch",
            "audit": audit,
            "audit_scope": "targeted_unit_only_full_path_audit_deferred",
        }
    root_indices: list[int] = []
    for source in source_rows:
        for root_idx in _root_l0_indices(source):
            if root_idx not in root_indices:
                root_indices.append(root_idx)
    confirmation_l0_values: list[int] = []
    decision_asof_values: list[int] = []
    repair_event_ids: list[str] = []
    repair_types: list[str] = []
    for source in [walk_unit, *source_rows]:
        for field, target in (
            ("confirmation_l0_seg_idx", confirmation_l0_values),
            ("decision_asof_seg_idx", decision_asof_values),
        ):
            value = source.get(field)
            if value is not None:
                target.append(int(value))
        repair_id = str(source.get("created_by_repair_event_id") or "")
        if repair_id and repair_id not in repair_event_ids:
            repair_event_ids.append(repair_id)
        repair_type = str(source.get("created_by_repair_type") or "")
        if repair_type and repair_type not in repair_types:
            repair_types.append(repair_type)
    first, last = source_rows[0], source_rows[-1]
    direction = str(confirmation["geometry_direction"] or "")
    projected = {
        "idx": 1,
        "name": f"{output_level}.0",
        "t1": str(first.get("t1", "")),
        "t2": str(last.get("t2", "")),
        "p1": float(first.get("p1", 0.0)),
        "p2": float(last.get("p2", 0.0)),
        "high": max(float(row.get("high", max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0))))) for row in source_rows),
        "low": min(float(row.get("low", min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0))))) for row in source_rows),
        "dir": _direction_token(direction),
        "direction": direction,
        **lifecycle_fields,
        "source": "recursive_same_level_confirmed_walk",
        "source_level": str(input_level),
        "source_level_local_indices": source_indices,
        "source_root_l0_segment_indices": root_indices,
        "source_final_unit_id": unit_id,
        "source_final_unit_label": str(walk_unit.get("label") or ""),
        "source_walk_direction": str(walk_unit.get("direction") or ""),
        "source_layer": str(walk_unit.get("source_layer") or ""),
        "segment_count": len(source_indices),
        "source_is_ggdd_single_segment_turn": bool(walk_unit.get("ggdd_single_segment_turn")),
        "ggdd_single_segment_turn": bool(walk_unit.get("ggdd_single_segment_turn")),
        "source_is_single_segment_turn": bool(walk_unit.get("ggdd_single_segment_turn") or walk_unit.get("endpoint_single_segment_turn")),
        "single_segment_turn": bool(walk_unit.get("ggdd_single_segment_turn") or walk_unit.get("endpoint_single_segment_turn")),
        "confirmation_l0_seg_idx": max(confirmation_l0_values) if confirmation_l0_values else None,
        "decision_asof_seg_idx": max(decision_asof_values) if decision_asof_values else None,
        "source_repair_event_ids": repair_event_ids,
        "source_repair_types": repair_types,
        "rule": "one_confirmed_same_level_walk_becomes_one_atomic_segment_at_the_next_level",
    }
    if len(repair_event_ids) == 1:
        projected["created_by_repair_event_id"] = repair_event_ids[0]
    if len(repair_types) == 1:
        projected["created_by_repair_type"] = repair_types[0]
    return {
        "status": "resolved",
        "entry": deepcopy(dict(walk_unit)),
        "unit": deepcopy(dict(walk_unit)),
        "projection": (
            deepcopy(projected) if projected.get("is_sure") is not False else None
        ),
        "formal_projection": projected if projected.get("is_sure") is not False else None,
        "projection_status": "formal" if projected.get("is_sure") is not False else "not_formal",
        "audit": audit,
        "audit_scope": "targeted_unit_only_full_path_audit_deferred",
        "audit_unit": deepcopy(audit.get("unit_audit")),
    }


__all__ = ["targeted_formal_projection"]
