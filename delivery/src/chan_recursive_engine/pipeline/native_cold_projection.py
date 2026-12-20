"""Source-bound future-level rows for the native cold veto only.

This module does not call ``native_projection_evidence`` and does not
materialize final units.  It reproduces only the geometry/provenance fields
which the cold-head probe consumes from the production projector.  The result
is evidence input, never a replacement for audited ``formal_next_segments``.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from .formal_walk_confirmation import physical_suffix_pending_chain
from .l0_whole_priority import normalize_source, same_level_geometry_rows
from .same_level_recursive import (
    _direct_suffix_pending_predecessor,
    _direction_token,
    _projection_lifecycle_fields,
    _root_l0_indices,
)


SCHEMA_VERSION = "native_cold_projection_evidence_v1"
PROJECTION_RULE = (
    "one_confirmed_same_level_walk_becomes_one_atomic_segment_at_the_next_level"
)

# These are the exact production projector fields needed by normalize_source,
# same_level_geometry_rows and build_candidates in cold_head_evidence.
COLD_PROBE_ROW_FIELDS = (
    "idx", "name", "t1", "t2", "p1", "p2", "high", "low", "dir",
    "direction", "is_sure", "confirmation_status", "confirmation_reason",
    "source_all_atoms_sure", "source_followed_by_boundary_pending",
    "confirmation_state", "source_atoms_all_confirmed",
    "source_atom_unconfirmed_indices", "source_walk_right_boundary_pending",
    "source_walk_right_boundary_pending_range", "confirmation_metadata",
    "source", "source_level",
    "source_level_local_indices", "source_root_l0_segment_indices",
    "segment_count", "rule",
)

# They are intentionally unavailable without a real final-unit materialization
# and its independent audit.  Omitting them prevents this evidence from being
# mistaken for final formal output.
DEFERRED_FORMAL_FIELDS = (
    "source_final_unit_id", "source_final_unit_label", "source_walk_direction",
    "source_layer", "source_is_ggdd_single_segment_turn",
    "ggdd_single_segment_turn", "source_is_single_segment_turn",
    "single_segment_turn", "confirmation_l0_seg_idx", "decision_asof_seg_idx",
    "source_repair_event_ids", "source_repair_types",
)


def _json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _json_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return {"__float__": repr(value)}
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return {
        "__type__": f"{type(value).__module__}.{type(value).__qualname__}",
        "__value__": str(value),
    }


def _revision(value: Any) -> str:
    encoded = json.dumps(
        _json_value(value), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _output_level(input_level: str) -> str:
    level = str(input_level).upper()
    if level.startswith("L") and level[1:].isdigit():
        return f"L{int(level[1:]) + 1}"
    return f"{level}_PARENT"


def _needs(reason: str, dependencies: Sequence[Mapping[str, Any]], proof: dict[str, Any]) -> dict[str, Any]:
    proof.update(
        resolved=False,
        formal_output_claimed=False,
        final_independent_audit_required=True,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "needs_dependencies",
        "reason": str(reason),
        "dependencies": [dict(item) for item in dependencies],
        "projection_rows": [],
        "proof": proof,
    }


def build_native_cold_projection(
    *,
    source_rows: Sequence[Mapping[str, Any]],
    selected_edges: Sequence[Mapping[str, Any]],
    input_level: str,
    output_level: str | None,
    native_identity: str,
    symbol: str,
    actual_read_scope: Mapping[str, Any],
    head_and_tail_units: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build bounded cold-veto rows from one source-bound native selected path.

    Completed-edge qualification and confirmation remain native graph facts.
    This function only maps their source geometry with the same formulas used
    by ``_project_confirmed_walks_to_next_level_with_snapshot``.  It neither
    runs nor substitutes for the projector's independent final-unit audit.
    """
    level = str(input_level).upper()
    next_level = str(output_level or _output_level(level)).upper()
    copied_source = [dict(row) for row in source_rows]
    normalized = same_level_geometry_rows(
        normalize_source(copied_source),
        base_level=level,
        endpoint_policy="legacy_compatible",
    )
    by_idx = {int(row["idx"]): row for row in normalized}
    source_indices = sorted(by_idx)
    scope = deepcopy(dict(actual_read_scope))
    edges = [deepcopy(dict(edge)) for edge in selected_edges]
    edges.sort(key=lambda edge: (
        int(edge.get("start_seg_idx", -1)),
        int(edge.get("end_seg_idx", -1)),
    ))
    proof: dict[str, Any] = {
        "purpose": "native_cold_veto_future_level_input_only",
        "safe_scope": "cold_full_new_level_full_source_only",
        "native_identity": str(native_identity),
        "symbol": str(symbol),
        "input_level": level,
        "output_level": next_level,
        "actual_read_scope": scope,
        "source_revision": _revision(copied_source),
        "normalized_source_revision": _revision(normalized),
        "selected_path_revision": _revision(edges),
        "source_row_count": len(normalized),
        "selected_edge_count": len(edges),
        "row_fields": list(COLD_PROBE_ROW_FIELDS),
        "deferred_formal_fields": list(DEFERRED_FORMAL_FIELDS),
        "geometry_mapping": (
            "same_level_recursive._project_confirmed_walks_to_next_level_with_"
            "snapshot cold-probe field subset"
        ),
        "direction_helper": "same_level_recursive._direction_token",
        "root_helper": "same_level_recursive._root_l0_indices",
        "native_projection_evidence_called": False,
        "completion_dp_run": False,
        "final_unit_materialization_run": False,
        "formal_output_claimed": False,
        "final_independent_audit_required": True,
        "dependency_graph_identity_equivalent_to_formal_rows": False,
        "dependency_graph_identity_note": (
            "deferred display/audit metadata remains intentionally absent; "
            "only selected-edge, completion and cold-fact semantics are claimed"
        ),
        "continuation_must_not_be_consumed": True,
        "frozen_or_incremental_scope_supported": False,
    }

    if str(scope.get("scope_kind") or "") != "full_level":
        return _needs(
            "native_cold_projection_requires_full_level_actual_read_scope",
            [{"kind": "cold_full_new_level_full_source_scope"}], proof,
        )

    expected_range = scope.get("physical_source_range")
    expected_count = scope.get("physical_source_count")
    actual_range = [source_indices[0], source_indices[-1]] if source_indices else None
    if (
        expected_range is not None
        and [int(value) for value in expected_range] != actual_range
    ) or (
        expected_count is not None and int(expected_count) != len(source_indices)
    ):
        return _needs(
            "physical_source_does_not_match_native_actual_read_scope",
            [{"kind": "exact_native_physical_source"}], proof,
        )

    path_indices: list[int] = []
    for edge in edges:
        start = int(edge.get("start_seg_idx", -1))
        end = int(edge.get("end_seg_idx", -1))
        raw = edge.get("source_segment_indices") or []
        indices = [int(value) for value in raw]
        expected = list(range(start, end + 1))
        if start < 0 or end < start or indices != expected:
            return _needs(
                "selected_edge_source_binding_is_not_exact_and_contiguous",
                [{"kind": "exact_selected_edge_source_indices", "range": [start, end]}],
                proof,
            )
        if any(value not in by_idx for value in indices):
            return _needs(
                "selected_edge_reads_source_outside_supplied_physical_level",
                [{"kind": "selected_edge_source_rows", "range": [start, end]}],
                proof,
            )
        path_indices.extend(indices)

    domain_range = scope.get("classification_domain_range")
    domain_count = scope.get("classification_domain_count")
    expected_domain = (
        list(range(int(domain_range[0]), int(domain_range[1]) + 1))
        if domain_range is not None else []
    )
    if (
        path_indices != expected_domain
        or (domain_count is not None and len(path_indices) != int(domain_count))
    ):
        return _needs(
            "selected_path_does_not_cover_native_classification_domain_exactly",
            [{"kind": "complete_selected_native_path"}], proof,
        )

    walk_edges = [edge for edge in edges if edge.get("is_walk") is True]
    terminal_nonwalk_edges = [
        edge for edge in edges
        if edge.get("is_walk") is not True
        and domain_range is not None
        and int(edge.get("end_seg_idx", -1)) == int(domain_range[1])
    ]
    if terminal_nonwalk_edges and head_and_tail_units is None:
        return _needs(
            "terminal_lifecycle_requires_real_head_and_tail_units",
            [{"kind": "native_coverability_head_and_tail_units"}], proof,
        )
    boundary_units = [
        deepcopy(dict(unit)) for unit in (head_and_tail_units or [])
    ]
    suffix_pending_units, suffix_pending_start = physical_suffix_pending_chain(
        boundary_units,
        max_input_idx=max(source_indices, default=0),
    )
    proof.update(
        lifecycle_unit_count=len(boundary_units),
        suffix_pending_start=suffix_pending_start,
        suffix_pending_ranges=[
            [int(unit.get("start_seg_idx", -1)), int(unit.get("end_seg_idx", -1))]
            for unit in suffix_pending_units
        ],
        lifecycle_helpers=[
            "same_level_recursive._direct_suffix_pending_predecessor",
            "same_level_recursive._projection_lifecycle_fields",
        ],
    )
    rows: list[dict[str, Any]] = []
    excluded_walks: list[dict[str, Any]] = []
    for ordinal, edge in enumerate(walk_edges, start=1):
        start = int(edge["start_seg_idx"])
        end = int(edge["end_seg_idx"])
        confirmation = edge.get("completion_confirmation")
        confirming = edge.get("completion_confirming_seg_idx")
        if not isinstance(confirmation, Mapping) or confirming is None:
            return _needs(
                "selected_walk_lacks_native_completion_confirmation",
                [{"kind": "native_completion_confirmation", "range": [start, end]}],
                proof,
            )
        indices = [int(value) for value in edge["source_segment_indices"]]
        source = [by_idx[value] for value in indices]
        minimal_walk = {
            "unit_type": "walk",
            "start_seg_idx": start,
            "end_seg_idx": end,
            "segment_indices": indices,
            "direction": str(edge.get("direction") or "").lower(),
        }
        right_suffix_pending, right_pending_unit = (
            _direct_suffix_pending_predecessor(
                minimal_walk,
                suffix_pending_units=suffix_pending_units,
                suffix_pending_start=suffix_pending_start,
                by_idx=by_idx,
                uniform_rules=True,
                input_level=level,
            )
        )
        confirmation_facts, lifecycle_fields = _projection_lifecycle_fields(
            minimal_walk,
            source,
            right_suffix_pending=right_suffix_pending,
            right_pending_unit=right_pending_unit,
        )
        first, last = source[0], source[-1]
        geometry_direction = str(confirmation_facts["geometry_direction"] or "")
        if geometry_direction != str(edge.get("direction") or "").lower():
            return _needs(
                "selected_walk_direction_differs_from_projected_geometry",
                [{"kind": "direction_matching_native_walk", "range": [start, end]}],
                proof,
            )
        if lifecycle_fields["is_sure"] is not True:
            excluded_walks.append({
                "walk_ordinal": ordinal,
                "start_seg_idx": start,
                "end_seg_idx": end,
                "reason": str(lifecycle_fields["confirmation_reason"]),
                "right_suffix_pending": bool(right_suffix_pending),
                "right_pending_range": lifecycle_fields.get(
                    "source_walk_right_boundary_pending_range"
                ),
            })
            continue
        roots: list[int] = []
        for source_row in source:
            for root in _root_l0_indices(source_row):
                if root not in roots:
                    roots.append(root)
        rows.append({
            "idx": ordinal,
            "name": f"{next_level}.{ordinal - 1}",
            "t1": str(first.get("t1", "")),
            "t2": str(last.get("t2", "")),
            "p1": float(first["p1"]),
            "p2": float(last["p2"]),
            "high": max(float(row["high"]) for row in source),
            "low": min(float(row["low"]) for row in source),
            "dir": _direction_token(geometry_direction),
            "direction": geometry_direction,
            **lifecycle_fields,
            "source": "recursive_same_level_confirmed_walk",
            "source_level": level,
            "source_level_local_indices": indices,
            "source_root_l0_segment_indices": roots,
            "segment_count": len(indices),
            "rule": PROJECTION_RULE,
        })

    proof.update(
        resolved=True,
        classification_domain_exactly_covered=True,
        completed_walk_count=len(walk_edges),
        projection_row_count=len(rows),
        lifecycle_excluded_walks=excluded_walks,
        lifecycle_excluded_walk_count=len(excluded_walks),
        every_projection_has_native_completion_confirmation=True,
        every_projection_source_atom_confirmed=all(
            row.get("source_atoms_all_confirmed") is True for row in rows
        ),
        every_projection_direction_matches_geometry=True,
        projection_rows_revision=_revision(rows),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "resolved",
        "projection_rows": rows,
        "proof": proof,
    }


def build_native_cold_projection_from_product(
    product: Any,
    *,
    source_rows: Sequence[Mapping[str, Any]],
    output_level: str | None = None,
) -> dict[str, Any]:
    """Read immutable graph facts without invoking any product resolver."""
    required = (
        "selected_edges", "identity", "symbol", "base_level",
        "actual_read_scope",
    )
    missing = [name for name in required if not hasattr(product, name)]
    if missing:
        return {
            "schema_version": SCHEMA_VERSION,
            "status": "needs_dependencies",
            "reason": "native_dependency_product_is_incomplete",
            "dependencies": [{"kind": name} for name in missing],
            "projection_rows": [],
            "proof": {
                "formal_output_claimed": False,
                "final_independent_audit_required": True,
            },
        }
    coverability = product.coverability_evidence()
    if (
        coverability.get("status") != "resolved"
        or coverability.get("coverable") is not True
        or coverability.get("requires_failure_closure") is True
    ):
        return {
            "schema_version": SCHEMA_VERSION,
            "status": "needs_dependencies",
            "reason": "native_coverability_not_clean_for_cold_projection",
            "dependencies": [{"kind": "clean_native_coverability_evidence"}],
            "projection_rows": [],
            "coverability_evidence": deepcopy(dict(coverability)),
            "proof": {
                "formal_output_claimed": False,
                "final_independent_audit_required": True,
            },
        }
    result = build_native_cold_projection(
        source_rows=source_rows,
        selected_edges=product.selected_edges,
        input_level=str(product.base_level),
        output_level=output_level,
        native_identity=str(product.identity),
        symbol=str(product.symbol),
        actual_read_scope=product.actual_read_scope,
        head_and_tail_units=coverability.get("head_and_tail_units"),
    )
    result["materialization_scope"] = str(
        coverability.get("materialized_unit_scope") or ""
    )
    result["coverability_evidence"] = deepcopy(dict(coverability))
    return result


__all__ = [
    "COLD_PROBE_ROW_FIELDS",
    "DEFERRED_FORMAL_FIELDS",
    "build_native_cold_projection",
    "build_native_cold_projection_from_product",
]
