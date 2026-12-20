"""Read-only endpoint-quality routing for an already classified V53 report.

This module deliberately lives outside ``pipeline`` and is never imported by
the production classifier.  It recomputes audit and endpoint evidence, but it
does not enumerate candidates, select a different path, modify classification
objects, or publish output.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from ..pipeline.final_walk_audit import (
    audit_final_same_level_walks,
    run_in_fresh_context_with_independent_audit_replay_cache,
)
from ..pipeline.formal_walk_confirmation import (
    assess_formal_walk_confirmation,
    confirmed_reverse_successor,
    physical_suffix_pending_chain,
)
from ..pipeline.real_endpoint_selection import prove_edge_real_endpoints


SCHEMA_VERSION = "v53_endpoint_quality_diagnostic_v1"
_HARD_VALIDATION_KEYS = (
    "no_internal_residual",
    "no_internal_pending_gap",
    "no_even_confirmed_unit",
    "no_same_direction_adjacent_walk",
)
_SOURCE_VALIDATION_KEYS = (
    "confirmed_plus_pending_exactly_covers_input",
    "l1_projection_sequence_valid",
    "projected_count_matches_final_walks",
    "projected_direction_matches_source_walk",
)


def _canonical_revision(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _extract_report(value: Mapping[str, Any]) -> Mapping[str, Any]:
    candidates: list[Any] = [
        value,
        value.get("report"),
        value.get("analysis_report"),
    ]
    bundle = value.get("bundle")
    if isinstance(bundle, Mapping):
        candidates.extend((bundle.get("analysis_report"), bundle.get("report")))
    for candidate in candidates:
        if isinstance(candidate, Mapping) and isinstance(candidate.get("levels"), list):
            return candidate
    raise ValueError(
        "endpoint diagnostic input must contain a recursive report with levels"
    )


def _unit_id(unit: Mapping[str, Any]) -> Any:
    return unit.get("final_unit_id", unit.get("unit_id"))


def _unit_identity(unit: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(unit, Mapping):
        return None
    return {
        "final_unit_id": _unit_id(unit),
        "unit_type": unit.get("unit_type"),
        "completion_state": unit.get("completion_state"),
        "start_seg_idx": unit.get("start_seg_idx"),
        "end_seg_idx": unit.get("end_seg_idx"),
        "direction": unit.get("direction"),
    }


def _completion_context(
    unit: Mapping[str, Any], final_units: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    position = next(
        (index for index, row in enumerate(final_units) if row is unit), None
    )
    previous = final_units[position - 1] if position is not None and position else None
    following = (
        final_units[position + 1]
        if position is not None and position + 1 < len(final_units)
        else None
    )
    return {
        "completion_state": unit.get("completion_state"),
        "completion_evidence": unit.get("completion_evidence"),
        "completion_confirming_seg_idx": unit.get("completion_confirming_seg_idx"),
        "completion_confirmation_witness": deepcopy(
            unit.get("completion_confirmation_witness")
        ),
        "fixed_neighbor_context": {
            "previous": _unit_identity(previous),
            "following": _unit_identity(following),
        },
        "scope_note": (
            "The unit range is a location, not a complete recomputation input. "
            "A later repair evaluation must retain fixed neighbors, completion "
            "witness dependencies, and affected higher-level projections."
        ),
    }


def _root_indices(rows: Sequence[Mapping[str, Any]]) -> tuple[list[int], list[str]]:
    roots: list[int] = []
    errors: list[str] = []
    for row in rows:
        values = row.get("source_root_l0_segment_indices")
        if not isinstance(values, list) or not values:
            errors.append(f"segment_{row.get('idx')}_root_identity_missing")
            continue
        try:
            normalized = [int(value) for value in values]
        except (TypeError, ValueError):
            errors.append(f"segment_{row.get('idx')}_root_identity_invalid")
            continue
        if len(normalized) != len(set(normalized)):
            errors.append(f"segment_{row.get('idx')}_root_identity_duplicate")
        roots.extend(normalized)
    if len(roots) != len(set(roots)):
        errors.append("root_identity_reused_across_input_segments")
    return sorted(set(roots)), errors


def _endpoint_evidence_errors(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    errors: list[str] = []
    for row in rows:
        idx = row.get("idx")
        for field in ("p1", "p2", "low", "high"):
            value = row.get(field)
            try:
                number = float(value)
            except (TypeError, ValueError):
                errors.append(f"segment_{idx}_{field}_missing_or_invalid")
                continue
            if not math.isfinite(number):
                errors.append(f"segment_{idx}_{field}_missing_or_invalid")
    return errors


def _level_source_errors(entry: Mapping[str, Any]) -> list[str]:
    payload = entry.get("payload")
    if not isinstance(payload, Mapping):
        return ["payload_missing"]
    rows = payload.get("segments")
    units = payload.get("final_units")
    if not isinstance(rows, list) or not isinstance(units, list):
        return ["segments_or_final_units_missing"]
    errors: list[str] = []
    indices: list[int] = []
    for row in rows:
        if not isinstance(row, Mapping) or "idx" not in row:
            errors.append("source_segment_idx_missing")
            continue
        try:
            indices.append(int(row["idx"]))
        except (TypeError, ValueError):
            errors.append("source_segment_idx_invalid")
    if len(indices) != len(set(indices)):
        errors.append("duplicate_source_segment_idx")
    _, root_errors = _root_indices([row for row in rows if isinstance(row, Mapping)])
    errors.extend(root_errors)
    known = set(indices)
    covered: list[int] = []
    for unit in units:
        if not isinstance(unit, Mapping):
            errors.append("final_unit_invalid")
            continue
        members = unit.get("segment_indices")
        if not isinstance(members, list) or not members:
            errors.append(f"unit_{_unit_id(unit)}_source_indices_missing")
            continue
        try:
            normalized = [int(value) for value in members]
        except (TypeError, ValueError):
            errors.append(f"unit_{_unit_id(unit)}_source_indices_invalid")
            continue
        covered.extend(normalized)
        if any(value not in known for value in normalized):
            errors.append(f"unit_{_unit_id(unit)}_references_unknown_source")
    if len(covered) != len(set(covered)):
        errors.append("source_segment_covered_more_than_once")
    covered_counts = Counter(covered)
    source_counts = Counter(indices)
    if covered_counts != source_counts:
        missing = sorted((source_counts - covered_counts).elements())
        extra = sorted((covered_counts - source_counts).elements())
        errors.append(
            "final_units_do_not_exactly_cover_source_segments:"
            f"missing={missing}:extra={extra}"
        )
    validation = entry.get("validation") or payload.get("validation")
    if not isinstance(validation, Mapping):
        errors.append("recursive_validation_missing")
    else:
        for key in _SOURCE_VALIDATION_KEYS:
            if validation.get(key) is False:
                errors.append(f"recursive_validation_failed:{key}")
        for key in (
            "missing_input_segment_indices",
            "duplicate_input_segment_indices",
            "unknown_input_segment_indices",
            "recursive_projection_hard_gap_ids",
        ):
            if validation.get(key):
                errors.append(f"recursive_validation_nonempty:{key}")
    return list(dict.fromkeys(errors))


def _hard_validation_failures(entry: Mapping[str, Any]) -> list[str]:
    payload = entry.get("payload")
    if not isinstance(payload, Mapping):
        return []
    validation = entry.get("validation") or payload.get("validation")
    if not isinstance(validation, Mapping):
        return []
    return [
        f"recursive_validation_failed:{key}"
        for key in _HARD_VALIDATION_KEYS
        if validation.get(key) is False
    ]


def _source_error_route(errors: Sequence[str]) -> str:
    """Distinguish explicit source contradictions from missing evidence."""
    unverifiable_tokens = (
        "payload_missing",
        "segments_or_final_units_missing",
        "recursive_validation_missing",
        "source_segment_idx_missing",
        "source_segment_idx_invalid",
        "root_identity_missing",
        "root_identity_invalid",
        "source_indices_missing",
        "source_indices_invalid",
    )
    return (
        "unknown_unverifiable"
        if any(token in error for error in errors for token in unverifiable_tokens)
        else "source_or_projection_failure"
    )


def _level_map(entries: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for entry in entries:
        level = str(entry.get("level") or "").upper()
        if level:
            result[level] = entry
    return result


def _preceding_level(level: str) -> str | None:
    normalized = str(level).upper()
    if len(normalized) != 2 or normalized[0] != "L" or not normalized[1].isdigit():
        return None
    number = int(normalized[1])
    return f"L{number - 1}" if number > 0 else None


def _same_number(left: Any, right: Any) -> bool:
    try:
        left_number = float(left)
        right_number = float(right)
        return bool(
            math.isfinite(left_number)
            and math.isfinite(right_number)
            and math.isclose(
                left_number, right_number, rel_tol=0.0, abs_tol=1e-9
            )
        )
    except (TypeError, ValueError):
        return False


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _lower_source_trace(
    *,
    proof: Mapping[str, Any],
    rows_by_idx: Mapping[int, Mapping[str, Any]],
    levels: Mapping[str, Mapping[str, Any]],
    execution_level: str,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    traces: list[dict[str, Any]] = []
    unknown_errors: list[str] = []
    contradiction_errors: list[str] = []
    expected_source_level = _preceding_level(execution_level)
    if expected_source_level is None:
        return [], ["execution_level_has_no_direct_lower_level"], []
    full = proof.get("full_source") or {}
    hidden = proof.get("projection_hidden_source_extreme") or {}
    for side in ("start", "end"):
        if hidden.get(side) is not True:
            continue
        witnesses = full.get(f"{side}_witnesses")
        if not isinstance(witnesses, list) or not witnesses:
            unknown_errors.append(f"{side}_hidden_extreme_witness_missing")
            continue
        for witness in witnesses:
            try:
                owner_idx = int(witness["idx"])
            except (KeyError, TypeError, ValueError):
                unknown_errors.append(f"{side}_hidden_extreme_owner_invalid")
                continue
            owner = rows_by_idx.get(owner_idx)
            if owner is None:
                contradiction_errors.append(f"{side}_hidden_extreme_owner_not_in_input")
                continue
            source_level = str(owner.get("source_level") or "").upper()
            local_indices = owner.get("source_level_local_indices")
            root_indices = owner.get("source_root_l0_segment_indices")
            source_unit_id = owner.get("source_final_unit_id")
            if not source_level:
                unknown_errors.append(f"{side}_direct_lower_level_missing")
                continue
            if source_level != expected_source_level:
                contradiction_errors.append(f"{side}_direct_lower_level_mismatch")
                continue
            if source_level not in levels:
                unknown_errors.append(f"{side}_direct_lower_entry_missing")
                continue
            if (
                not isinstance(local_indices, list)
                or not local_indices
                or not isinstance(root_indices, list)
                or not root_indices
                or source_unit_id is None
            ):
                unknown_errors.append(f"{side}_direct_lower_identity_missing")
                continue
            lower_entry = levels[source_level]
            lower_payload = lower_entry.get("payload")
            if not isinstance(lower_payload, Mapping):
                unknown_errors.append(f"{side}_direct_lower_payload_missing")
                continue
            lower_segments = lower_payload.get("segments")
            lower_final_units = lower_payload.get("final_units")
            if not isinstance(lower_segments, list) or not isinstance(
                lower_final_units, list
            ):
                unknown_errors.append(f"{side}_direct_lower_collections_missing")
                continue
            if any(not isinstance(row, Mapping) for row in lower_segments) or any(
                not isinstance(unit, Mapping) for unit in lower_final_units
            ):
                unknown_errors.append(f"{side}_direct_lower_collection_item_invalid")
                continue
            lower_rows: dict[int, Mapping[str, Any]] = {}
            lower_index_invalid = False
            for row in lower_segments:
                try:
                    lower_rows[int(row["idx"])] = row
                except (KeyError, TypeError, ValueError):
                    lower_index_invalid = True
                    break
            if lower_index_invalid:
                unknown_errors.append(f"{side}_direct_lower_segment_idx_invalid")
                continue
            lower_units = list(lower_final_units)
            try:
                normalized_local = [int(value) for value in local_indices]
                normalized_roots = [int(value) for value in root_indices]
            except (TypeError, ValueError):
                unknown_errors.append(f"{side}_direct_lower_identity_invalid")
                continue
            lower_unit = next(
                (unit for unit in lower_units if _unit_id(unit) == source_unit_id), None
            )
            if lower_unit is None:
                contradiction_errors.append(f"{side}_direct_lower_unit_missing")
                continue
            if (
                str(lower_unit.get("unit_type") or "") != "walk"
                or str(lower_unit.get("completion_state") or "") != "complete"
            ):
                contradiction_errors.append(f"{side}_direct_lower_unit_not_complete_walk")
                continue
            lower_witness = lower_unit.get("completion_confirmation_witness")
            lower_confirming_idx = lower_unit.get("completion_confirming_seg_idx")
            if (
                lower_confirming_idx is None
                or not isinstance(lower_witness, Mapping)
                or lower_witness.get("source_atoms_all_confirmed") is None
            ):
                unknown_errors.append(f"{side}_direct_lower_completion_evidence_missing")
                continue
            if lower_witness.get("source_atoms_all_confirmed") is not True:
                contradiction_errors.append(f"{side}_direct_lower_unit_not_confirmed")
                continue
            if "is_sure" in lower_unit:
                lower_unit_is_sure = lower_unit.get("is_sure")
                if not isinstance(lower_unit_is_sure, bool):
                    unknown_errors.append(
                        f"{side}_direct_lower_unit_confirmation_invalid"
                    )
                    continue
                if lower_unit_is_sure is not True:
                    contradiction_errors.append(
                        f"{side}_direct_lower_unit_not_confirmed"
                    )
                    continue
            try:
                unit_members = [
                    int(value)
                    for value in lower_unit.get("segment_indices") or []
                ]
            except (TypeError, ValueError):
                unknown_errors.append(f"{side}_direct_lower_unit_members_invalid")
                continue
            if unit_members != normalized_local:
                contradiction_errors.append(f"{side}_direct_lower_unit_members_mismatch")
                continue
            if any(value not in lower_rows for value in normalized_local):
                contradiction_errors.append(f"{side}_direct_lower_source_gap")
                continue
            lower_members = [lower_rows[value] for value in normalized_local]
            try:
                suffix_units, _suffix_start = physical_suffix_pending_chain(
                    lower_units,
                    max_input_idx=max(lower_rows),
                )
                direct_pending = next(
                    (
                        pending
                        for pending in suffix_units
                        if int(pending.get("start_seg_idx", -1))
                        == int(lower_unit.get("end_seg_idx", -1)) + 1
                    ),
                    None,
                )
                unresolved_direct_pending = bool(
                    direct_pending is not None
                    and not confirmed_reverse_successor(
                        lower_unit, direct_pending, lower_rows
                    )
                )
                lower_confirmation = assess_formal_walk_confirmation(
                    lower_unit,
                    lower_members,
                    direct_suffix_pending=unresolved_direct_pending,
                )
            except (KeyError, TypeError, ValueError):
                unknown_errors.append(f"{side}_direct_lower_confirmation_invalid")
                continue
            if not lower_confirmation.get("confirmed"):
                contradiction_errors.append(f"{side}_direct_lower_source_not_confirmed")
                continue
            if lower_witness.get("source_atoms_all_confirmed") != bool(
                lower_confirmation.get("source_atoms_all_confirmed")
            ):
                contradiction_errors.append(
                    f"{side}_direct_lower_confirmation_claim_mismatch"
                )
                continue
            mapped_roots: list[int] = []
            root_identity_missing = False
            for row in lower_members:
                values = row.get("source_root_l0_segment_indices")
                if not isinstance(values, list) or not values:
                    root_identity_missing = True
                    break
                try:
                    mapped_roots.extend(int(root) for root in values)
                except (TypeError, ValueError):
                    root_identity_missing = True
                    break
            if root_identity_missing:
                unknown_errors.append(f"{side}_direct_lower_root_identity_missing")
                continue
            if len(mapped_roots) != len(set(mapped_roots)):
                contradiction_errors.append(f"{side}_direct_lower_root_identity_reused")
                continue
            if mapped_roots != normalized_roots:
                contradiction_errors.append(f"{side}_direct_lower_root_identity_mismatch")
                continue
            owner_is_sure = owner.get("is_sure")
            owner_atoms_confirmed = owner.get("source_atoms_all_confirmed")
            if owner_is_sure is None or owner_atoms_confirmed is None:
                unknown_errors.append(f"{side}_owner_projection_confirmation_missing")
                continue
            if not isinstance(owner_is_sure, bool) or not isinstance(
                owner_atoms_confirmed, bool
            ):
                unknown_errors.append(f"{side}_owner_projection_confirmation_invalid")
                continue
            if owner_is_sure is not True or owner_atoms_confirmed is not True:
                contradiction_errors.append(
                    f"{side}_owner_projection_not_confirmed"
                )
                continue
            required_owner_fields = ("p1", "p2", "t1", "t2", "low", "high")
            if any(owner.get(field) is None for field in required_owner_fields):
                unknown_errors.append(f"{side}_owner_projection_geometry_missing")
                continue
            if any(
                row.get(field) is None
                for row in lower_members
                for field in required_owner_fields
            ):
                unknown_errors.append(f"{side}_direct_lower_geometry_missing")
                continue
            owner_direction = str(
                owner.get("direction") or owner.get("dir") or ""
            ).lower()
            lower_unit_direction = str(
                lower_unit.get("direction") or lower_unit.get("dir") or ""
            ).lower()
            numeric_fields = {
                "owner_p1": _finite_number(owner.get("p1")),
                "owner_p2": _finite_number(owner.get("p2")),
                "owner_low": _finite_number(owner.get("low")),
                "owner_high": _finite_number(owner.get("high")),
                "lower_first_p1": _finite_number(lower_members[0].get("p1")),
                "lower_last_p2": _finite_number(lower_members[-1].get("p2")),
            }
            lower_lows = [_finite_number(row.get("low")) for row in lower_members]
            lower_highs = [
                _finite_number(row.get("high")) for row in lower_members
            ]
            if (
                not owner_direction
                or not lower_unit_direction
                or any(value is None for value in numeric_fields.values())
                or any(value is None for value in lower_lows)
                or any(value is None for value in lower_highs)
            ):
                unknown_errors.append(f"{side}_projection_geometry_invalid")
                continue
            lower_p1 = numeric_fields["lower_first_p1"]
            lower_p2 = numeric_fields["lower_last_p2"]
            if _same_number(lower_p1, lower_p2):
                contradiction_errors.append(
                    f"{side}_direct_lower_direction_not_geometric"
                )
                continue
            geometric_direction = "up" if lower_p2 > lower_p1 else "down"
            lower_low = min(value for value in lower_lows if value is not None)
            lower_high = max(value for value in lower_highs if value is not None)
            geometry_matches = bool(
                _same_number(owner.get("p1"), lower_members[0].get("p1"))
                and _same_number(owner.get("p2"), lower_members[-1].get("p2"))
                and owner.get("t1") == lower_members[0].get("t1")
                and owner.get("t2") == lower_members[-1].get("t2")
                and owner_direction == geometric_direction
                and lower_unit_direction == geometric_direction
                and _same_number(owner.get("low"), lower_low)
                and _same_number(owner.get("high"), lower_high)
            )
            if not geometry_matches:
                contradiction_errors.append(f"{side}_owner_projection_geometry_mismatch")
                continue
            witness_field = str(witness.get("field") or "")
            if witness.get("value") is None or witness_field not in {"low", "high"}:
                unknown_errors.append(f"{side}_hidden_extreme_witness_price_missing")
                continue
            lower_witness_price = lower_low if witness_field == "low" else lower_high
            if not _same_number(witness.get("value"), lower_witness_price):
                contradiction_errors.append(f"{side}_hidden_extreme_witness_price_mismatch")
                continue
            traces.append(
                {
                    "side": side,
                    "witness_price": witness.get("value"),
                    "owner_input_segment_idx": owner_idx,
                    "direct_lower_level": source_level,
                    "direct_lower_final_unit_id": source_unit_id,
                    "direct_lower_segment_indices": normalized_local,
                    "physical_root_l0_segment_indices": mapped_roots,
                    "verified_projection_geometry": {
                        "t1": owner.get("t1"),
                        "t2": owner.get("t2"),
                        "p1": owner.get("p1"),
                        "p2": owner.get("p2"),
                        "direction": owner_direction,
                        "low": lower_low,
                        "high": lower_high,
                    },
                    "direct_lower_completion_context": _completion_context(
                        lower_unit, lower_units
                    ),
                    "scope_note": (
                        "This identifies the source block that owns the hidden "
                        "extreme; it is not a complete recomputation input."
                    ),
                }
            )
    return (
        traces,
        list(dict.fromkeys(unknown_errors)),
        list(dict.fromkeys(contradiction_errors)),
    )


def _diagnose(value: Mapping[str, Any], execution_level: str | None = None) -> dict[str, Any]:
    report = _extract_report(value)
    input_revision_before = _canonical_revision(report)
    frozen_report = deepcopy(report)
    raw_entries = list(frozen_report.get("levels") or [])
    entries = [
        entry
        for entry in raw_entries
        if isinstance(entry, Mapping)
    ]
    levels = _level_map(entries)
    records: list[dict[str, Any]] = []
    level_reports: list[dict[str, Any]] = []
    completed_walk_count = 0

    for position, raw_entry in enumerate(raw_entries):
        if isinstance(raw_entry, Mapping):
            continue
        errors = [f"level_entry_{position}_is_not_a_mapping"]
        level_reports.append(
            {
                "execution_level": "",
                "entry_position": position,
                "route": "unknown_unverifiable",
                "errors": errors,
                "automatic_reclassification": False,
            }
        )
        records.append(
            {
                "record_kind": "level_failure",
                "symbol": frozen_report.get("symbol") or "",
                "execution_level": "",
                "entry_position": position,
                "route": "unknown_unverifiable",
                "errors": errors,
                "automatic_reclassification": False,
                "legal_improving_alternative": "unknown_not_searched",
            }
        )

    for entry in entries:
        level = str(entry.get("level") or "").upper()
        if execution_level is not None and level != execution_level:
            continue
        payload = entry.get("payload")
        source_errors = _level_source_errors(entry)
        hard_validation = _hard_validation_failures(entry)
        if source_errors:
            source_route = _source_error_route(source_errors)
            level_reports.append(
                {
                    "execution_level": level,
                    "projected_level": entry.get("next_level"),
                    "route": source_route,
                    "errors": source_errors,
                    "automatic_reclassification": False,
                }
            )
            records.append(
                {
                    "record_kind": "level_failure",
                    "symbol": frozen_report.get("symbol") or "",
                    "execution_level": level,
                    "projected_level": entry.get("next_level"),
                    "route": source_route,
                    "errors": source_errors,
                    "automatic_reclassification": False,
                    "legal_improving_alternative": "unknown_not_searched",
                }
            )
            continue
        try:
            audit = audit_final_same_level_walks(payload)
        except (KeyError, TypeError, ValueError) as exc:
            level_reports.append(
                {
                    "execution_level": level,
                    "route": "unknown_unverifiable",
                    "errors": [f"audit_exception:{type(exc).__name__}:{exc}"],
                }
            )
            continue
        audit_by_range = {
            (int(row["start_seg_idx"]), int(row["end_seg_idx"])): row
            for row in audit.get("unit_audits") or []
            if row.get("status") in {"pass", "fail"}
        }
        hard_issues = [
            issue
            for row in audit.get("failed_units") or []
            for issue in row.get("issue_types") or []
        ]
        level_route = "no_issue"
        if audit.get("fail_count") or hard_validation:
            level_route = "hard_structural_failure"
        level_reports.append(
            {
                "execution_level": level,
                "projected_level": entry.get("next_level"),
                "route": level_route,
                "audit_fail_count": int(audit.get("fail_count") or 0),
                "hard_issue_types": list(dict.fromkeys(hard_issues + hard_validation)),
                "source_or_projection_errors": source_errors,
                "automatic_reclassification": False,
            }
        )
        rows = [row for row in payload.get("segments") or [] if isinstance(row, Mapping)]
        try:
            rows_by_idx = {int(row["idx"]): row for row in rows}
        except (KeyError, TypeError, ValueError):
            rows_by_idx = {}
        final_units = [
            unit
            for unit in payload.get("final_units") or []
            if isinstance(unit, Mapping)
        ]
        for unit in final_units:
            if unit.get("unit_type") != "walk" or unit.get("completion_state") != "complete":
                continue
            completed_walk_count += 1
            start = unit.get("start_seg_idx")
            end = unit.get("end_seg_idx")
            base = {
                "symbol": frozen_report.get("symbol") or payload.get("symbol") or "",
                "execution_level": level,
                "projected_level": entry.get("next_level"),
                "final_unit_id": _unit_id(unit),
                "unit_id": _unit_id(unit),
                "unit_label": unit.get("label"),
                "start": start,
                "end": end,
                "start_seg_idx": start,
                "end_seg_idx": end,
                "direction": unit.get("direction"),
                "automatic_reclassification": False,
                "legal_improving_alternative": "unknown_not_searched",
                "completion_context": _completion_context(unit, final_units),
            }
            try:
                members = [rows_by_idx[index] for index in range(int(start), int(end) + 1)]
            except (KeyError, TypeError, ValueError):
                records.append(
                    {
                        **base,
                        "route": "unknown_unverifiable",
                        "errors": ["completed_unit_source_interval_unverifiable"],
                    }
                )
                continue
            root_indices, root_errors = _root_indices(members)
            base.update(
                {
                    "t1": members[0].get("t1"),
                    "t2": members[-1].get("t2"),
                    "p1": members[0].get("p1"),
                    "p2": members[-1].get("p2"),
                    "physical_root_l0_segment_indices": root_indices,
                }
            )
            audit_row = audit_by_range.get((int(start), int(end)))
            endpoint_evidence_errors = _endpoint_evidence_errors(members)
            if endpoint_evidence_errors:
                records.append(
                    {
                        **base,
                        "route": "unknown_unverifiable",
                        "errors": endpoint_evidence_errors,
                    }
                )
                continue
            if root_errors:
                records.append(
                    {
                        **base,
                        "route": _source_error_route(root_errors),
                        "errors": list(dict.fromkeys(root_errors)),
                    }
                )
                continue
            if audit_row is None:
                records.append(
                    {
                        **base,
                        "route": "unknown_unverifiable",
                        "errors": ["independent_unit_audit_missing"],
                    }
                )
                continue
            if audit_row.get("status") == "fail" or hard_validation:
                records.append(
                    {
                        **base,
                        "route": "hard_structural_failure",
                        "hard_issue_types": list(
                            dict.fromkeys(
                                list(audit_row.get("issue_types") or [])
                                + list(audit_row.get("structure_violations") or [])
                                + hard_validation
                            )
                        ),
                        "requires_local_reclassification_evaluation": True,
                    }
                )
                continue
            proof = prove_edge_real_endpoints(rows, unit, _rows_by_idx=rows_by_idx)
            endpoint_audit = audit_row.get("endpoint_audit") or {}
            base.update(
                {
                    "same_level_proof": proof.get("same_level"),
                    "full_source_proof": proof.get("full_source"),
                    "strict_same_level": proof.get("strict_same_level"),
                    "strict_full_source": proof.get("strict_full_source"),
                    "projection_hidden_source_extreme": proof.get(
                        "projection_hidden_source_extreme"
                    ),
                    "endpoint_admission_channel": endpoint_audit.get(
                        "endpoint_admission_channel"
                    ),
                    "endpoint_audit_status": endpoint_audit.get("status"),
                }
            )
            if (
                proof.get("missing_source_indices")
                or not (proof.get("full_source") or {}).get(
                    "explicit_envelope_complete"
                )
            ):
                records.append(
                    {
                        **base,
                        "route": "unknown_unverifiable",
                        "errors": list(proof.get("rejection_reasons") or []),
                    }
                )
            elif proof.get("strict_full_source") is True:
                records.append({**base, "route": "no_endpoint_issue"})
            elif proof.get("strict_same_level") is False:
                records.append(
                    {
                        **base,
                        "route": "same_level_endpoint_ranking",
                        "action": (
                            "Keep the accepted classification. Compare only "
                            "already legal complete candidates with a legal suffix."
                        ),
                    }
                )
            else:
                traces, trace_unknown, trace_contradictions = _lower_source_trace(
                    proof=proof,
                    rows_by_idx=rows_by_idx,
                    levels=levels,
                    execution_level=level,
                )
                if trace_unknown:
                    records.append(
                        {
                            **base,
                            "route": "unknown_unverifiable",
                            "errors": trace_unknown,
                        }
                    )
                elif trace_contradictions:
                    records.append(
                        {
                            **base,
                            "route": "source_or_projection_failure",
                            "errors": trace_contradictions,
                        }
                    )
                elif not traces:
                    records.append(
                        {
                            **base,
                            "route": "unknown_unverifiable",
                            "errors": ["hidden_source_extreme_has_no_exact_owner"],
                        }
                    )
                else:
                    records.append(
                        {
                            **base,
                            "route": "lower_source_trace",
                            "source_trace": traces,
                            "action": (
                                "Trace the direct-lower source first. Reclassify "
                                "only in a separately authorized repair evaluation."
                            ),
                        }
                    )

    route_counts = Counter(record["route"] for record in records)
    level_route_counts = Counter(row["route"] for row in level_reports)
    unknown_layers = int(level_route_counts["unknown_unverifiable"])
    source_failure_layers = int(level_route_counts["source_or_projection_failure"])
    hard_failure_layers = int(level_route_counts["hard_structural_failure"])
    unknown_records = int(route_counts["unknown_unverifiable"])
    source_failure_records = int(route_counts["source_or_projection_failure"])
    hard_failure_records = int(route_counts["hard_structural_failure"])
    if unknown_layers or unknown_records:
        overall_status = "incomplete_unverifiable"
    elif source_failure_layers or source_failure_records:
        overall_status = "source_or_projection_failure"
    elif hard_failure_layers or hard_failure_records:
        overall_status = "hard_structural_failure"
    else:
        overall_status = "diagnostic_complete"
    input_revision_after = _canonical_revision(report)
    return {
        "schema_version": SCHEMA_VERSION,
        "policy": {
            "read_only": True,
            "automatic_reclassification": False,
            "candidate_search_run": False,
            "production_classification_entrypoint_invoked": False,
            "independent_audit_evidence_reconstruction_allowed": True,
            "classification_result_adoption_or_writeback": False,
            "publication_invoked": False,
            "saved_problem_ids_used": False,
        },
        "symbol": frozen_report.get("symbol") or "",
        "status": overall_status,
        "classification_input_revision": input_revision_before,
        "classification_input_revision_after": input_revision_after,
        "classification_unchanged": input_revision_before == input_revision_after,
        "summary": {
            "execution_layer_count": len(raw_entries),
            "completed_walk_count": completed_walk_count,
            "record_count": len(records),
            "completed_record_route_counts": dict(sorted(route_counts.items())),
            "level_route_counts": dict(sorted(level_route_counts.items())),
            "endpoint_quality_issue_count": int(
                route_counts["same_level_endpoint_ranking"]
                + route_counts["lower_source_trace"]
            ),
            "hard_failure_layer_count": hard_failure_layers,
            "source_or_projection_failure_layer_count": source_failure_layers,
            "unknown_unverifiable_layer_count": unknown_layers,
            "hard_failure_record_count": hard_failure_records,
            "source_or_projection_failure_record_count": source_failure_records,
            "unknown_unverifiable_record_count": unknown_records,
            "local_reclassification_evaluation_required": bool(
                hard_failure_layers
            ),
            "mandatory_reclassification_proved": None,
            "mandatory_reclassification_note": (
                "Diagnostics can require a bounded repair evaluation but do not "
                "authorize or prove that reclassification must be adopted."
            ),
            "accepted_improving_alternative_count": "unknown_not_searched",
        },
        "levels": level_reports,
        "records": records,
    }


def diagnose_endpoint_quality(
    result: Mapping[str, Any], *, execution_level: str | None = None,
) -> dict[str, Any]:
    """Return a detached diagnostic report without changing ``result``.

    The work runs in a fresh :class:`contextvars.Context`, so classifier audit
    context and runtime search bindings from a caller cannot leak into or out
    of diagnostics.
    """
    if not isinstance(result, Mapping):
        raise TypeError("endpoint diagnostic input must be a mapping")
    return run_in_fresh_context_with_independent_audit_replay_cache(
        _diagnose, result, execution_level
    )


__all__ = ["SCHEMA_VERSION", "diagnose_endpoint_quality"]
