"""Frozen-completed, pending-only recursive updates.

This module is opt-in.  It keeps every previously completed unit byte-for-byte
stable and runs the current authoritative classifier only on the previous right-edge pending
unit plus current source atoms.  It never widens the slice into completed
history and never falls back to a full replay when a frozen identity check
fails.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import os
from typing import Any, Mapping, Sequence


PENDING_ONLY_SCOPE = "pending_only"
PENDING_ONLY_POLICY = "frozen_completed_pending_only_single_chain_v2"
ANALYSIS_CHAIN = "single_authoritative_chain_v1"

_PROJECTION_LIFECYCLE_KEYS = (
    "is_sure",
    "confirmation_status",
    "confirmation_reason",
    "source_all_atoms_sure",
    "source_followed_by_boundary_pending",
    "confirmation_state",
    "source_atoms_all_confirmed",
    "source_atom_unconfirmed_indices",
    "source_walk_right_boundary_pending",
    "source_walk_right_boundary_pending_range",
    "confirmation_metadata",
)


def configured_pending_only_enabled() -> bool:
    """Return the launcher configuration, independent of task-local replay mode."""
    return str(os.environ.get("CHAN_INCREMENTAL_SCOPE") or "").strip().lower() == PENDING_ONLY_SCOPE


def pending_only_enabled() -> bool:
    """Use frozen updates except during an explicitly scoped rule rebaseline."""
    from .v26_tail_scope import rule_change_rebaseline_enabled

    return configured_pending_only_enabled() and not rule_change_rebaseline_enabled()


def _time_value(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    if not text:
        return None
    for candidate in (text, text.replace(".", "-", 2)):
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            continue
    return None


def _row_start_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        str(row.get("t1") or ""),
        row.get("p1"),
        str(row.get("direction") or row.get("dir") or "").lower(),
    )


def _frozen_identity(row: Mapping[str, Any]) -> tuple[Any, ...]:
    """Stable geometry, time and provenance identity for a frozen atom."""
    return (
        str(row.get("t1") or ""),
        str(row.get("t2") or ""),
        row.get("p1"),
        row.get("p2"),
        row.get("high"),
        row.get("low"),
        str(row.get("direction") or row.get("dir") or "").lower(),
        row.get("is_sure") is not False,
        str(row.get("confirmation_state") or row.get("confirmation_status") or ""),
        tuple(int(value) for value in row.get("source_root_l0_segment_indices") or ()),
        tuple(int(value) for value in row.get("source_level_local_indices") or ()),
    )


def _frozen_market_identity(row: Mapping[str, Any]) -> tuple[Any, ...]:
    """Market identity before old canonical source coordinates are restored."""
    return (
        str(row.get("t1") or ""),
        str(row.get("t2") or ""),
        row.get("p1"),
        row.get("p2"),
        row.get("high"),
        row.get("low"),
        str(row.get("direction") or row.get("dir") or "").lower(),
        row.get("is_sure") is not False,
    )


def _is_mutable_tail_unit(unit: Mapping[str, Any]) -> bool:
    return bool(
        str(unit.get("unit_type") or "") in {"boundary_pending", "residual"}
        or unit.get("is_sure") is False
        or str(unit.get("completion_state") or "").lower() in {"forming", "pending", "unconfirmed"}
    )


def _frozen_boundary(old_entry: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int]:
    payload = old_entry.get("payload") or {}
    units = [dict(row) for row in payload.get("final_units") or [] if isinstance(row, Mapping)]
    mutable_position = len(units)
    if units and _is_mutable_tail_unit(units[-1]):
        mutable_position -= 1
    frozen_units = units[:mutable_position]
    if mutable_position < len(units):
        pending_start = int(units[mutable_position].get("start_seg_idx") or 1)
    else:
        pending_start = max(
            (int(unit.get("end_seg_idx") or 0) for unit in frozen_units),
            default=0,
        ) + 1
    return frozen_units, pending_start


def _frozen_projection(
    rows: Sequence[Mapping[str, Any]],
    *,
    frozen_unit_count: int,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        source_id = row.get("source_final_unit_id")
        if source_id is not None and int(source_id) < int(frozen_unit_count):
            result.append(deepcopy(dict(row)))
    return result


def _refresh_last_frozen_projection_lifecycle(
    old_output: Sequence[Mapping[str, Any]],
    *,
    frozen_units: Sequence[Mapping[str, Any]],
    old_pending_start: int,
    old_pending_unit: Mapping[str, Any] | None,
    current_input: Sequence[Mapping[str, Any]],
    current_units: Sequence[Mapping[str, Any]],
    level_name: str,
    level_payload: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Refresh only the frozen walk whose old right boundary was pending."""
    frozen_output = _frozen_projection(
        old_output,
        frozen_unit_count=len(frozen_units),
    )
    if not frozen_units:
        return frozen_output
    if (
        not old_pending_unit
        or str(old_pending_unit.get("unit_type") or "") != "boundary_pending"
        or int(old_pending_unit.get("start_seg_idx", -1))
        != int(old_pending_start)
    ):
        return frozen_output
    candidate = frozen_units[-1]
    if (
        str(candidate.get("unit_type") or "") != "walk"
        or str(candidate.get("completion_state") or "").lower() != "complete"
        or int(candidate.get("end_seg_idx", -1)) + 1 != int(old_pending_start)
    ):
        return frozen_output
    if bool(candidate.get("recursive_projection_blocked")):
        raise RuntimeError(
            f"pending_only_frozen_projection_structurally_blocked:{level_name}:"
            f"{candidate.get('final_unit_id')}"
        )

    candidate_id = int(candidate.get("final_unit_id", -1))
    matches = [
        position
        for position, row in enumerate(frozen_output)
        if row.get("source_final_unit_id") is not None
        and int(row.get("source_final_unit_id")) == candidate_id
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"pending_only_frozen_projection_identity_invalid:{level_name}:"
            f"{candidate_id}:{len(matches)}"
        )

    by_idx = {
        int(row["idx"]): dict(row)
        for row in current_input
        if row.get("idx") is not None
    }
    source_indices = [
        int(value) for value in candidate.get("segment_indices") or []
    ]
    if not source_indices or any(value not in by_idx for value in source_indices):
        raise RuntimeError(
            f"pending_only_frozen_projection_source_incomplete:{level_name}:"
            f"{candidate_id}"
        )
    source_rows = [by_idx[value] for value in source_indices]

    from .formal_walk_confirmation import physical_suffix_pending_chain
    from .l0_whole_priority import is_uniform_whole_priority
    from .same_level_recursive import (
        _direct_suffix_pending_predecessor,
        _projection_lifecycle_fields,
    )

    suffix_units, suffix_start = physical_suffix_pending_chain(
        current_units,
        max_input_idx=max(by_idx, default=0),
    )
    right_suffix_pending, right_pending_unit = _direct_suffix_pending_predecessor(
        candidate,
        suffix_pending_units=suffix_units,
        suffix_pending_start=suffix_start,
        by_idx=by_idx,
        uniform_rules=is_uniform_whole_priority(level_payload),
        input_level=level_name,
    )
    confirmation, lifecycle_fields = _projection_lifecycle_fields(
        candidate,
        source_rows,
        right_suffix_pending=right_suffix_pending,
        right_pending_unit=right_pending_unit,
    )
    if not bool(confirmation.get("direction_matches_geometry")):
        raise RuntimeError(
            f"pending_only_frozen_projection_direction_invalid:{level_name}:"
            f"{candidate_id}"
        )
    refreshed = deepcopy(frozen_output[matches[0]])
    for key in _PROJECTION_LIFECYCLE_KEYS:
        refreshed[key] = deepcopy(lifecycle_fields[key])
    frozen_output[matches[0]] = refreshed
    return frozen_output


def _merge_root_input(
    old_rows: Sequence[Mapping[str, Any]],
    current_window: Sequence[Mapping[str, Any]],
    *,
    pending_start: int,
    preserve_root_provenance: bool = False,
) -> list[dict[str, Any]]:
    """Replace only the old pending suffix with the current common window."""
    from .same_level_recursive import canonicalize_root_l0_segments

    old = canonicalize_root_l0_segments(
        old_rows,
        preserve_existing_root_provenance=preserve_root_provenance,
    )
    current = canonicalize_root_l0_segments(
        current_window,
        preserve_existing_root_provenance=preserve_root_provenance,
    )
    frozen = [dict(row) for row in old[: max(0, pending_start - 1)]]

    # Verify every frozen atom that is present in the common input window.
    frozen_by_start = {_row_start_key(row): row for row in frozen}
    for row in current:
        old_row = frozen_by_start.get(_row_start_key(row))
        if old_row is not None and _frozen_market_identity(old_row) != _frozen_market_identity(row):
            raise RuntimeError("pending_only_frozen_input_changed")

    if pending_start <= len(old):
        anchor = old[pending_start - 1]
        positions = [
            position
            for position, row in enumerate(current)
            if _row_start_key(row) == _row_start_key(anchor)
        ]
        if len(positions) != 1:
            raise RuntimeError("pending_only_pending_start_not_unique_in_common_window")
        current_tail = current[positions[0] :]
    else:
        old_end = _time_value(old[-1].get("t2")) if old else None
        current_tail = [
            row
            for row in current
            if old_end is None or (_time_value(row.get("t2")) or datetime.min) > old_end
        ]
    combined = [*frozen, *current_tail]
    if not preserve_root_provenance:
        # ``current_window`` can be the published formal L0 stream and omit a
        # physical WATCH head.  Once that tail is stitched behind the frozen
        # WATCH prefix, its old local ``idx`` is no longer a root identity.
        # Rebase only the complete merged physical stream; the formal lane
        # consumes these restored roots through ``preserve_root_provenance``.
        combined = [dict(row) for row in combined]
        for physical_idx, row in enumerate(combined, start=1):
            row["idx"] = physical_idx
    return canonicalize_root_l0_segments(
        combined,
        preserve_existing_root_provenance=preserve_root_provenance,
    )


_SCALAR_LOCAL_INDEX_KEYS = frozenset(
    {
        "start_seg_idx",
        "end_seg_idx",
        "core_start_seg_idx",
        "core_end_seg_idx",
        "leave_seg_idx",
        "first_seg_idx",
        "last_seg_idx",
        "baseline_start_seg_idx",
        "baseline_end_seg_idx",
        "classification_domain_start_seg_idx",
        "classification_domain_end_seg_idx",
        "window_start_seg_idx",
        "window_end_seg_idx",
        "completion_confirming_seg_idx",
        "confirmation_effective_seg_idx",
        "decision_asof_seg_idx",
        "evidence_confirmation_asof_seg_idx",
        "excluded_first_seg_idx",
        "original_target_window_start_seg_idx",
        "qualification_effective_seg_idx",
        "completed_origin_seg_idx",
        "reverse_terminal_seg_idx",
        "selected_cut_after_global_idx",
        "source_candidate_start_global_idx",
        "source_candidate_end_global_idx",
        "candidate_start_global_idx",
        "candidate_end_global_idx",
        "cut_extreme_global_idx",
        "leave_global_idx",
        "confirm_global_idx",
        "return_global_idx",
    }
)
_LOCAL_INDEX_RANGE_KEYS = frozenset(
    {
        "candidate_range",
        "completed_candidate_range",
        "confirmation_root_range",
        "historical_prefix_range",
        "prefix3_range",
        "qualified_candidate_range",
        "reverse_structure_range",
        "reverse_physical_tail_range",
        "third_bsp_role_frontier_range",
        "inner_candidate_range",
        "strict_successor_range",
        "event_range",
        "source_range",
        "replacement_range",
        "original_range",
        "selected_range",
    }
)
_LOCAL_INDEX_RANGES_KEYS = frozenset(
    {
        "source_ranges",
        "replacement_ranges",
        "original_ranges",
        "selected_ranges",
    }
)
_LIST_LOCAL_INDEX_KEYS = frozenset(
    {
        "segment_indices",
        "core_segment_indices",
        "extension_segment_indices",
        "source_level_local_indices",
        "source_atom_unconfirmed_indices",
        "source_candidate_global_indices",
        "source_center_core_global_indices",
        "source_center_member_global_indices",
        "allowed_cut_after_global_indices",
        "center_core_global_indices",
        "center_member_global_indices",
        "member_global_indices",
        "core_member_global_indices",
        "extension_global_indices",
        "connector_global_indices",
        "leave_global_indices",
        "excluded_prefix_seg_indices",
        "comparison_seg_indices",
        "extreme_seg_indices",
        "selected_center_member_indices",
    }
)


def _shift_local_coordinates(value: Any, offset: int, *, key: str = "") -> Any:
    if not offset:
        return deepcopy(value)
    if isinstance(value, Mapping):
        source_row = all(
            field in value
            for field in ("idx", "t1", "t2", "p1", "p2")
        )
        return {
            child_key: (
                deepcopy(child)
                if source_row and str(child_key) == "decision_asof_seg_idx"
                else _shift_local_coordinates(
                    child, offset,
                    key=("confirmation_root_range"
                         if key == "completion_chain_steps" and child_key == "range"
                         else str(child_key)),
                )
            )
            for child_key, child in value.items()
        }
    if isinstance(value, list):
        if key == "completion_chain_steps":
            # V32 step ranges use this layer's segment coordinates, even
            # when the step is the terminal confirmation root. Do not shift
            # unrelated `range` fields or absolute root-L0 provenance.
            return [_shift_local_coordinates(item, offset, key=key) for item in value]
        if key in _LIST_LOCAL_INDEX_KEYS or (
            key.endswith("_global_indices") and "root" not in key
        ):
            return [int(item) + offset for item in value]
        if key in _LOCAL_INDEX_RANGE_KEYS and len(value) >= 2:
            return [int(value[0]) + offset, int(value[1]) + offset]
        if key in _LOCAL_INDEX_RANGES_KEYS:
            return [
                [int(item[0]) + offset, int(item[1]) + offset]
                if isinstance(item, (list, tuple)) and len(item) >= 2
                else _shift_local_coordinates(item, offset)
                for item in value
            ]
        return [_shift_local_coordinates(item, offset) for item in value]
    if (
        key in _SCALAR_LOCAL_INDEX_KEYS
        or (key.endswith("_global_idx") and "root" not in key)
    ) and value is not None:
        return int(value) + offset
    return deepcopy(value)


def _shift_unit_ids(rows: Sequence[Mapping[str, Any]], offset: int) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for raw in rows:
        row = dict(raw)
        for key in ("final_unit_id", "source_final_unit_id"):
            if row.get(key) is not None:
                row[key] = int(row[key]) + int(offset)
        output.append(row)
    return output


def _coalesce_all_forming_tail_units(
    units: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Keep one physical forming unit when a local slice has no complete walk."""
    rows = [dict(row) for row in units]
    if not rows or any(
        str(row.get("unit_type") or "") != "boundary_pending"
        for row in rows
    ):
        return rows
    pending = next(
        (
            dict(row)
            for row in reversed(rows)
            if str(row.get("unit_type") or "") == "boundary_pending"
        ),
        None,
    )
    if pending is None:
        return rows
    indices = sorted(
        {
            int(value)
            for row in rows
            for value in row.get("segment_indices") or []
        }
    )
    if not indices or indices != list(range(indices[0], indices[-1] + 1)):
        return rows
    pending.update(
        {
            "final_unit_id": 0,
            "unit_type": "boundary_pending",
            "start_seg_idx": indices[0],
            "end_seg_idx": indices[-1],
            "segment_indices": indices,
            "segment_count": len(indices),
            "boundary_pending_side": "suffix",
            "is_sure": False,
            "completion_state": "forming",
            "source_layer": "pending_only_complete_forming_slice",
            "boundary_pending_reason": "entire_recomputed_slice_still_forming",
        }
    )
    return [pending]


def _tail_time_range(rows: Sequence[Mapping[str, Any]]) -> list[str] | None:
    if not rows:
        return None
    return [str(rows[0].get("t1") or ""), str(rows[-1].get("t2") or "")]


def _validate_common_window(
    level_name: str,
    tail_rows: Sequence[Mapping[str, Any]],
    common_window_start: str | None,
) -> None:
    # Source L0 builds L1 and source L1 builds L2.  L2/L3 continue their own
    # persisted pending unit; their start may legitimately predate the common
    # L2-derived market window without widening any lower-level recalculation.
    if level_name not in {"L0", "L1"} or not tail_rows or not common_window_start:
        return
    requested = _time_value(common_window_start)
    actual = _time_value(tail_rows[0].get("t1"))
    if requested is None:
        raise ValueError("pending_only_common_window_start_invalid")
    if actual is None or actual < requested:
        raise RuntimeError(
            f"pending_start_before_common_window:{level_name}:"
            f"{tail_rows[0].get('t1')}<{common_window_start}"
        )


def _cached_frozen_audit(
    old_entry: Mapping[str, Any],
    frozen_unit_count: int,
) -> dict[str, Any]:
    audit = dict(((old_entry.get("payload") or {}).get("fallback_repair") or {}).get("after_audit") or {})
    unit_rows = []
    for row in audit.get("unit_audits") or []:
        if not isinstance(row, Mapping):
            continue
        try:
            unit_id = int(row.get("final_unit_id"))
        except (TypeError, ValueError):
            continue
        if unit_id < frozen_unit_count:
            unit_rows.append(dict(row))
    return {**audit, "unit_audits": unit_rows}


def _composite_audit(
    old_entry: Mapping[str, Any],
    tail_entry: Mapping[str, Any],
    *,
    frozen_unit_count: int,
    segment_offset: int,
    projection_audit: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    frozen = _cached_frozen_audit(old_entry, frozen_unit_count)
    tail = dict(
        projection_audit
        or ((tail_entry.get("payload") or {}).get("fallback_repair") or {}).get("after_audit")
        or {}
    )
    frozen_rows = [dict(row) for row in frozen.get("unit_audits") or []]
    if projection_audit:
        # The projector audited the already shifted tail payload against the
        # global-index tail input.  Its rows already carry stitched segment
        # coordinates and final-unit ids, so shifting them again would corrupt
        # the persisted proof used by the next incremental round.
        tail_rows = [
            dict(row)
            for row in tail.get("unit_audits") or []
            if isinstance(row, Mapping)
        ]
    else:
        tail_rows = _shift_unit_ids(
            _shift_local_coordinates(tail.get("unit_audits") or [], segment_offset),
            frozen_unit_count,
        )
    combined = [*frozen_rows, *tail_rows]
    return {
        "schema_version": "pending_only_composite_audit_v1",
        "audit_scope": "cached_frozen_units_plus_current_pending_slice",
        "pass_count": sum(str(row.get("status") or "") == "pass" for row in combined),
        "fail_count": sum(str(row.get("status") or "") == "fail" for row in combined),
        "pending_count": sum(str(row.get("status") or "") == "pending" for row in combined),
        "unit_audits": combined,
        "frozen_unit_count": int(frozen_unit_count),
        "tail_unit_count": len(tail_rows),
    }


def _materialize_projection_audit_segment_indices(
    audit: Mapping[str, Any],
    input_segments: Sequence[Mapping[str, Any]],
    *,
    level_name: str,
) -> dict[str, Any]:
    """Bind range-only projector audit rows to their audited tail atoms."""
    rows_by_idx: dict[int, Mapping[str, Any]] = {}
    for row in input_segments:
        if row.get("idx") is None:
            continue
        idx = int(row["idx"])
        if idx in rows_by_idx:
            raise RuntimeError(
                f"pending_only_projection_audit_input_idx_duplicate:{level_name}:{idx}"
            )
        rows_by_idx[idx] = row
    result = deepcopy(dict(audit))
    materialized: list[dict[str, Any]] = []
    for raw in result.get("unit_audits") or []:
        if not isinstance(raw, Mapping):
            continue
        row = dict(raw)
        existing = [int(value) for value in row.get("segment_indices") or []]
        if existing:
            if any(idx not in rows_by_idx for idx in existing):
                raise RuntimeError(
                    f"pending_only_projection_audit_segment_outside_slice:"
                    f"{level_name}:{row.get('final_unit_id')}"
                )
            row["segment_indices"] = existing
            materialized.append(row)
            continue
        if row.get("start_seg_idx") is None or row.get("end_seg_idx") is None:
            materialized.append(row)
            continue
        start = int(row["start_seg_idx"])
        end = int(row["end_seg_idx"])
        expected = list(range(start, end + 1))
        actual = [idx for idx in expected if idx in rows_by_idx]
        if start > end or actual != expected:
            raise RuntimeError(
                f"pending_only_projection_audit_range_not_closed:"
                f"{level_name}:{row.get('final_unit_id')}:{start}-{end}"
            )
        row["segment_indices"] = actual
        materialized.append(row)
    result["unit_audits"] = materialized
    return result


def _copy_old_entry(old_entry: Mapping[str, Any], metadata: Mapping[str, Any]) -> dict[str, Any]:
    entry = deepcopy(dict(old_entry))
    formal = entry.pop("_formal_next_segments", [])
    entry.pop("_state_segments", None)
    entry["formal_next_segments"] = [dict(row) for row in formal]
    entry["pending_only"] = dict(metadata)
    payload = dict(entry.get("payload") or {})
    fallback = dict(payload.get("fallback_repair") or {})
    previous_audit = dict(fallback.get("after_audit") or {})
    unit_rows = [dict(row) for row in previous_audit.get("unit_audits") or []]
    fallback["after_audit"] = {
        **previous_audit,
        "schema_version": "pending_only_composite_audit_v1",
        "audit_scope": "cached_frozen_units_plus_empty_current_slice",
        "unit_audits": unit_rows,
        "frozen_unit_count": len(unit_rows),
        "tail_unit_count": 0,
    }
    payload["fallback_repair"] = fallback
    payload["pending_only_incremental"] = dict(metadata)
    entry["payload"] = payload
    return entry


def _require_frozen_audit_coverage(
    old_entry: Mapping[str, Any],
    frozen_units: Sequence[Mapping[str, Any]],
    *,
    level_name: str,
) -> None:
    audit = dict(((old_entry.get("payload") or {}).get("fallback_repair") or {}).get("after_audit") or {})
    by_id: dict[int, list[Mapping[str, Any]]] = {}
    for row in audit.get("unit_audits") or []:
        if not isinstance(row, Mapping) or row.get("final_unit_id") is None:
            continue
        by_id.setdefault(int(row["final_unit_id"]), []).append(row)
    for unit in frozen_units:
        unit_id = int(unit.get("final_unit_id"))
        rows = by_id.get(unit_id) or []
        if len(rows) != 1:
            raise RuntimeError(
                f"pending_only_frozen_audit_coverage_missing:{level_name}:{unit_id}"
            )
        expected_status = "pass" if str(unit.get("unit_type") or "") == "walk" else "excluded"
        if str(rows[0].get("status") or "") != expected_status:
            raise RuntimeError(
                f"pending_only_frozen_audit_status_invalid:{level_name}:{unit_id}"
            )
        if str(unit.get("unit_type") or "") == "walk":
            expected_indices = [int(value) for value in unit.get("segment_indices") or []]
            actual_indices = [int(value) for value in rows[0].get("segment_indices") or []]
            if not expected_indices or actual_indices != expected_indices:
                raise RuntimeError(
                    f"pending_only_frozen_audit_segments_invalid:{level_name}:{unit_id}"
                )


def _require_current_walk_audit_coverage(
    audit: Mapping[str, Any],
    units: Sequence[Mapping[str, Any]],
    *,
    level_name: str,
) -> None:
    by_id: dict[int, list[Mapping[str, Any]]] = {}
    for row in audit.get("unit_audits") or []:
        if not isinstance(row, Mapping) or row.get("final_unit_id") is None:
            continue
        by_id.setdefault(int(row["final_unit_id"]), []).append(row)
    for unit in units:
        if str(unit.get("unit_type") or "") != "walk":
            continue
        unit_id = int(unit.get("final_unit_id"))
        rows = by_id.get(unit_id) or []
        if len(rows) != 1 or str(rows[0].get("status") or "") != "pass":
            raise RuntimeError(
                f"pending_only_current_audit_coverage_invalid:{level_name}:{unit_id}"
            )
        expected_indices = [int(value) for value in unit.get("segment_indices") or []]
        actual_indices = [int(value) for value in rows[0].get("segment_indices") or []]
        if not expected_indices or actual_indices != expected_indices:
            raise RuntimeError(
                f"pending_only_current_audit_segments_invalid:{level_name}:{unit_id}"
            )


def classify_frozen_pending_only(
    current_l0_window: Sequence[Mapping[str, Any]],
    *,
    previous_state: Mapping[str, Any],
    symbol: str,
    base_level: str,
    algorithm_revision: str,
    common_window_start: str | None,
) -> dict[str, Any]:
    """Update only the live pending unit at every recursive level."""
    from .same_level_recursive import (
        MAX_RECURSIVE_LEVEL,
        _RECURSIVE_RULES,
        _STATE_SCHEMA_VERSION,
        _STATE_EPHEMERAL_BINDING_KEYS,
        _build_next_state,
        _classify_recursive_level,
        _formal_next_segments,
        _project_confirmed_walks_to_next_level_with_snapshot,
        _report_from_state,
        _revision,
        _validate_recursive_level,
        canonicalize_root_l0_segments,
    )

    if not isinstance(previous_state, Mapping):
        raise RuntimeError("pending_only_successful_baseline_state_required")
    if str(previous_state.get("schema_version") or "") != _STATE_SCHEMA_VERSION:
        raise RuntimeError("pending_only_single_chain_rebaseline_required:state_schema")
    if "formal_state" in previous_state:
        raise RuntimeError("pending_only_single_chain_rebaseline_required:formal_state")
    if str(previous_state.get("processing_policy") or "") != PENDING_ONLY_POLICY:
        raise RuntimeError("pending_only_single_chain_rebaseline_required:processing_policy")
    if str(previous_state.get("analysis_chain") or "") != ANALYSIS_CHAIN:
        raise RuntimeError("pending_only_single_chain_rebaseline_required:analysis_chain")
    from .l0_whole_priority import RULE_VERSION
    if str(previous_state.get("rule_version") or "") != RULE_VERSION:
        raise RuntimeError("pending_only_single_chain_rebaseline_required:rule_version")
    state_core = {
        key: value
        for key, value in previous_state.items()
        if key != "revision" and key not in _STATE_EPHEMERAL_BINDING_KEYS
    }
    if str(previous_state.get("revision") or "") != _revision(state_core):
        raise RuntimeError("pending_only_baseline_state_revision_invalid")
    if str(previous_state.get("symbol") or "") != str(symbol):
        raise RuntimeError("pending_only_baseline_symbol_mismatch")
    if str(previous_state.get("base_level") or "") != str(base_level):
        raise RuntimeError("pending_only_baseline_base_level_mismatch")

    previous_report = _report_from_state(previous_state)
    old_entries = {
        str(entry.get("level") or ""): entry
        for entry in previous_report.get("levels") or []
        if isinstance(entry, Mapping)
    }
    for level_name, entry in old_entries.items():
        state_level = (previous_state.get("levels") or {}).get(level_name) or {}
        entry["_formal_next_segments"] = [
            dict(row)
            for row in state_level.get("formal_next_segments") or []
            if isinstance(row, Mapping)
        ]
        entry["_state_segments"] = [
            dict(row)
            for row in state_level.get("segments") or []
            if isinstance(row, Mapping)
        ]
    old_l0 = (old_entries.get("L0") or {}).get("_state_segments") or []
    if not old_l0:
        raise RuntimeError("pending_only_baseline_l0_missing")
    l0_frozen, l0_pending_start = _frozen_boundary(old_entries["L0"])
    merged_l0 = _merge_root_input(
        old_l0,
        current_l0_window,
        pending_start=l0_pending_start,
    )

    current_input = canonicalize_root_l0_segments(
        merged_l0,
    )
    levels: list[dict[str, Any]] = []
    metrics: list[dict[str, Any]] = []
    for level_number in range(MAX_RECURSIVE_LEVEL):
        level_name = f"L{level_number}"
        if not current_input:
            break
        old_entry = old_entries.get(level_name)
        if old_entry is None:
            frozen_units: list[dict[str, Any]] = []
            pending_start = 1
            old_input: list[dict[str, Any]] = []
            old_output: list[dict[str, Any]] = []
        else:
            frozen_units, pending_start = _frozen_boundary(old_entry)
            old_input = [dict(row) for row in old_entry.get("_state_segments") or []]
            old_output = [dict(row) for row in old_entry.get("next_segments") or []]
            _require_frozen_audit_coverage(
                old_entry,
                frozen_units,
                level_name=level_name,
            )
        frozen_input_count = max(0, pending_start - 1)
        if len(current_input) < frozen_input_count:
            raise RuntimeError(f"pending_only_frozen_input_missing:{level_name}")
        for position in range(min(frozen_input_count, len(old_input))):
            if _frozen_identity(old_input[position]) != _frozen_identity(current_input[position]):
                raise RuntimeError(
                    f"pending_only_frozen_input_changed:{level_name}:{position + 1}:"
                    f"{_frozen_identity(old_input[position])!r}!="
                    f"{_frozen_identity(current_input[position])!r}"
                )

        tail_input = [dict(row) for row in current_input[frozen_input_count:]]
        _validate_common_window(level_name, tail_input, common_window_start)
        metadata = {
            "schema_version": "pending_only_level_slice_v1",
            "mode": PENDING_ONLY_SCOPE,
            "level": level_name,
            "classifier_input_count": len(tail_input),
            "context_input_count": 0,
            "classifier_time_range": _tail_time_range(tail_input),
            "frozen_input_count": frozen_input_count,
            "frozen_unit_count": len(frozen_units),
            "requested_common_window_start": str(common_window_start or ""),
        }
        metrics.append(dict(metadata))

        if not tail_input:
            if old_entry is None:
                break
            entry = _copy_old_entry(old_entry, metadata)
            levels.append(entry)
            current_input = [
                dict(row)
                for row in old_entry.get("_formal_next_segments")
                or entry.get("formal_next_segments")
                or []
            ]
            continue

        local_tail = []
        for local_idx, raw in enumerate(tail_input, start=1):
            row = dict(raw)
            row["idx"] = local_idx
            row["name"] = f"seg{local_idx}" if level_name == "L0" else f"{level_name}.{local_idx - 1}"
            local_tail.append(row)
        tail_entry = _classify_recursive_level(
            local_tail,
            symbol=symbol,
            level_name=level_name,
            # A new layer or a historical exclusion alone is still a true
            # historical head. Only a completed frozen walk makes this a
            # later frontier with an immutable starting position.
            fixed_classification_head=any(
                str(unit.get("unit_type") or "") == "walk"
                and unit.get("is_sure") is not False
                and str(unit.get("completion_state") or "") == "complete"
                for unit in frozen_units
            ),
        )
        local_tail_payload = dict(tail_entry.get("payload") or {})
        tail_payload = _shift_local_coordinates(
            local_tail_payload,
            frozen_input_count,
        )
        tail_units = [
            dict(row)
            for row in tail_payload.get("final_units") or []
            if isinstance(row, Mapping)
        ]
        tail_units = _shift_unit_ids(tail_units, len(frozen_units))
        units = [*deepcopy(frozen_units), *tail_units]

        frozen_output = _refresh_last_frozen_projection_lifecycle(
            old_output,
            frozen_units=frozen_units,
            old_pending_start=pending_start,
            old_pending_unit=next(
                (
                    dict(unit)
                    for unit in ((old_entry or {}).get("payload") or {}).get(
                        "final_units"
                    )
                    or []
                    if str(unit.get("unit_type") or "") == "boundary_pending"
                    and int(unit.get("start_seg_idx", -1)) == int(pending_start)
                ),
                None,
            ),
            current_input=current_input,
            current_units=units,
            level_name=level_name,
            level_payload=tail_payload,
        )
        tail_projection_payload = deepcopy(tail_payload)
        tail_projection_payload["segments"] = [dict(row) for row in tail_input]
        tail_projection_payload["final_units"] = deepcopy(tail_units)
        projection_audit: dict[str, Any] = {}
        tail_output, _tail_projection_units = (
            _project_confirmed_walks_to_next_level_with_snapshot(
                level_payload=tail_projection_payload,
                input_segments=tail_input,
                input_level=level_name,
                output_level=f"L{level_number + 1}",
                projection_audit_sink=projection_audit,
            )
        )
        if _tail_projection_units is not None:
            tail_units = [
                dict(row)
                for row in _tail_projection_units
                if isinstance(row, Mapping)
            ]
            units = [*deepcopy(frozen_units), *tail_units]
        projection_audit = _materialize_projection_audit_segment_indices(
            projection_audit,
            tail_input,
            level_name=level_name,
        )
        next_segments = [*frozen_output, *tail_output]
        for position, row in enumerate(next_segments, start=1):
            row["idx"] = position
            row["name"] = f"L{level_number + 1}.{position - 1}"

        payload = dict(tail_payload)
        payload["segments"] = [dict(row) for row in current_input]
        payload.pop("classifier_segments", None)
        payload.pop("classifier_final_units", None)
        payload["pre_fallback_final_units"] = deepcopy(units)
        payload["final_units"] = units
        fallback = dict(payload.get("fallback_repair") or {})
        fallback["after_audit"] = _composite_audit(
            old_entry or {},
            tail_entry,
            frozen_unit_count=len(frozen_units),
            segment_offset=frozen_input_count,
            projection_audit=projection_audit,
        )
        _require_current_walk_audit_coverage(
            fallback["after_audit"],
            units,
            level_name=level_name,
        )
        payload["fallback_repair"] = fallback
        payload["pending_only_incremental"] = dict(metadata)
        formal_next = _formal_next_segments(next_segments)
        for position, row in enumerate(formal_next, start=1):
            row["idx"] = position
            row["name"] = f"L{level_number + 1}.{position - 1}"
        validation = _validate_recursive_level(
            level_payload=payload,
            input_segments=current_input,
            next_segments=formal_next,
        )
        required = (
            "boundary_pending_only_at_edges",
            "no_internal_pending_gap",
            "confirmed_plus_pending_exactly_covers_input",
            "no_same_direction_adjacent_walk",
            "no_internal_residual",
            "no_even_confirmed_unit",
            "l1_projection_sequence_valid",
            "only_edge_nonprojectable_walks",
            "projected_count_matches_final_walks",
            "projected_direction_matches_source_walk",
        )
        failed = [key for key in required if not bool(validation.get(key))]
        if failed:
            raise RuntimeError(
                f"pending_only_stitch_validation_failed:{level_name}:{','.join(failed)}:"
                f"{validation!r}"
            )
        entry = {
            "level": level_name,
            "next_level": f"L{level_number + 1}",
            "input_segment_count": len(current_input),
            "output_segment_count": len(formal_next),
            "validation": validation,
            "payload": payload,
            "next_segments": next_segments,
            "formal_next_segments": formal_next,
            "timings_ms": dict(tail_entry.get("timings_ms") or {}),
            "pending_only": dict(metadata),
        }
        levels.append(entry)
        current_input = [dict(row) for row in formal_next]

    if not levels:
        raise RuntimeError("pending_only_no_materialized_level")
    report = {
        "schema_version": "same_level_recursive_l0_to_l4_v2",
        "symbol": str(symbol),
        "requested_max_level": MAX_RECURSIVE_LEVEL,
        "rules": dict(_RECURSIVE_RULES),
        "levels": levels,
        "highest_materialized_level": (
            f"L{len(levels)}" if levels[-1].get("output_segment_count") else levels[-1]["level"]
        ),
    }
    dependency = {
        "mode": PENDING_ONLY_SCOPE,
        "common_window_start": str(common_window_start or ""),
        "levels": metrics,
    }
    next_state = _build_next_state(
        report,
        merged_l0,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
        dependency=dependency,
    )
    next_state["incremental_scope"] = PENDING_ONLY_SCOPE
    next_state["processing_policy"] = PENDING_ONLY_POLICY
    for metric in metrics:
        state_level = (next_state.get("levels") or {}).get(metric["level"])
        if isinstance(state_level, dict):
            state_level["pending_only"] = dict(metric)
    state_core = {
        key: value
        for key, value in next_state.items()
        if key != "revision" and key not in _STATE_EPHEMERAL_BINDING_KEYS
    }
    next_state["revision"] = _revision(state_core)
    return {
        "report": report,
        "effective_l0_segments": merged_l0,
        "update_mode": PENDING_ONLY_SCOPE,
        "requires_full_audit": False,
        "diagnostics": {
            "reason": "frozen_completed_pending_only",
            "scope": PENDING_ONLY_SCOPE,
            "requested_common_window_start": str(common_window_start or ""),
            "levels": metrics,
        },
        "next_state": next_state,
    }


def _unit_proof_row(unit: Mapping[str, Any]) -> dict[str, Any]:
    fields = (
        "final_unit_id",
        "unit_type",
        "direction",
        "segment_indices",
        "boundary_pending_side",
        "is_sure",
    )
    row = {key: deepcopy(unit.get(key)) for key in fields if key in unit}
    row["segment_indices"] = [int(value) for value in unit.get("segment_indices") or []]
    return row


def _validate_migration_unit_proofs(
    baseline_bundle: Mapping[str, Any],
    report: Mapping[str, Any],
    *,
    lane: str,
    audit_by_level: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Bind every migrated unit to persisted formal/WATCH and audit evidence."""
    from .same_level_recursive import _revision

    manifest = baseline_bundle.get("manifest") or {}
    quality = manifest.get("quality_gate") or {}
    if not (
        quality.get("structural_validation_passed") is True
        and quality.get("sidepath_production_ready") is True
        and quality.get("strict_zero_audit_failure") is True
    ):
        raise RuntimeError("pending_only_baseline_quality_gate_failed")
    context = manifest.get("coordinate_context") or {}
    context_revision = str(context.get("revision") or "")
    context_core = {key: value for key, value in context.items() if key != "revision"}
    if not context_revision or context_revision != _revision(context_core):
        raise RuntimeError("pending_only_baseline_coordinate_revision_invalid")
    formal_levels = ((context.get("formal") or {}).get("levels") or {})
    watch_levels = ((context.get("watch") or {}).get("levels") or {})
    coverage: dict[str, list[dict[str, Any]]] = {}
    for entry in report.get("levels") or []:
        if not isinstance(entry, Mapping):
            continue
        level_name = str(entry.get("level") or "")
        units = [
            dict(row)
            for row in (entry.get("payload") or {}).get("final_units") or []
            if isinstance(row, Mapping)
        ]
        for unit in units:
            indices = [int(value) for value in unit.get("segment_indices") or []]
            if indices:
                unit.setdefault("start_seg_idx", min(indices))
                unit.setdefault("end_seg_idx", max(indices))
                unit.setdefault("segment_count", len(indices))
            if str(unit.get("unit_type") or "") == "boundary_pending":
                unit.setdefault("completion_state", "forming")
                unit.setdefault("is_sure", False)
        expected = [_unit_proof_row(unit) for unit in units]
        context_levels = formal_levels if lane == "formal" else watch_levels
        persisted = [
            _unit_proof_row(row)
            for row in (context_levels.get(level_name) or {}).get("final_units") or []
            if isinstance(row, Mapping)
        ]
        if expected != persisted:
            raise RuntimeError(
                f"pending_only_baseline_unit_proof_mismatch:{lane}:{level_name}"
            )
        ids = [int(row.get("final_unit_id")) for row in expected]
        if ids != list(range(len(expected))):
            raise RuntimeError(f"pending_only_baseline_unit_ids_invalid:{level_name}")
        audit = dict(
            (audit_by_level or {}).get(level_name)
            or ((entry.get("payload") or {}).get("fallback_repair") or {}).get("after_audit")
            or {}
        )
        if int(audit.get("fail_count") or 0) != 0:
            raise RuntimeError(f"pending_only_baseline_audit_failed:{lane}:{level_name}")
        walk_count = sum(str(row.get("unit_type") or "") == "walk" for row in expected)
        pending_count = sum(
            str(row.get("unit_type") or "") == "boundary_pending" for row in expected
        )
        residual_count = sum(
            str(row.get("unit_type") or "")
            not in {"walk", "boundary_pending"}
            for row in expected
        )
        historical_count = int((audit.get("issue_counts") or {}).get(
            "historical_prefix_outside_classification_domain"
        ) or 0)
        if (
            int(audit.get("pass_count") or 0) != walk_count
            or int(audit.get("pending_count") or 0) != pending_count
            or historical_count != residual_count
            or walk_count + pending_count + residual_count != len(expected)
        ):
            raise RuntimeError(
                f"pending_only_baseline_audit_coverage_invalid:{lane}:{level_name}"
            )
        rows: list[dict[str, Any]] = []
        for unit, proof in zip(units, expected):
            unit_type = str(unit.get("unit_type") or "")
            status = "pass" if unit_type == "walk" else (
                "pending" if unit_type == "boundary_pending" else "excluded"
            )
            coverage_core = {
                "final_unit_id": int(unit.get("final_unit_id")),
                "unit_type": unit_type,
                "status": status,
                "start_seg_idx": int(unit.get("start_seg_idx") or 0),
                "end_seg_idx": int(unit.get("end_seg_idx") or 0),
                "segment_count": int(unit.get("segment_count") or len(proof["segment_indices"])),
                "segment_indices": list(proof["segment_indices"]),
                "issue_types": (
                    ["rightmost_walk_still_forming"]
                    if status == "pending"
                    else ["historical_prefix_outside_classification_domain"]
                    if status == "excluded"
                    else []
                ),
                "proof_source": "validated_formal_watch_coordinate_context_plus_zero_failure_audit",
                "formal_watch_unit_revision": _revision(proof),
            }
            rows.append({**coverage_core, "coverage_revision": _revision(coverage_core)})
        coverage[level_name] = rows
    return coverage


def _attach_migration_audit_coverage(
    state: dict[str, Any],
    coverage: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    revision_fn,
) -> None:
    for level_name, raw_rows in coverage.items():
        state_level = (state.get("levels") or {}).get(level_name)
        if not isinstance(state_level, dict):
            continue
        rows = [dict(row) for row in raw_rows]
        fallback = dict(state_level.get("fallback_repair") or {})
        after_audit = dict(fallback.get("after_audit") or {})
        after_audit["unit_audits"] = rows
        after_audit["migration_coverage_revision"] = revision_fn(rows)
        fallback["after_audit"] = after_audit
        state_level["fallback_repair"] = fallback
        state_level["migration_audit_coverage"] = rows


def migrate_successful_bundle_state(
    baseline_bundle: Mapping[str, Any],
    *,
    symbol: str,
    base_level: str,
    algorithm_revision: str,
    frozen_baseline_proof: Mapping[str, Any] | None,
    previous_state_revision: str,
) -> dict[str, Any]:
    """Create the first pending-only state from one already validated bundle."""
    from .same_level_recursive import _build_next_state, _revision
    from .l0_whole_priority import RULE_VERSION

    report = baseline_bundle.get("analysis_report")
    manifest = baseline_bundle.get("manifest")
    if not isinstance(report, Mapping) or not report.get("levels"):
        raise RuntimeError("pending_only_baseline_analysis_report_missing")
    if str((report.get("rules") or {}).get("analysis_chain") or "") != ANALYSIS_CHAIN:
        raise RuntimeError("pending_only_single_chain_bundle_required")
    if any(
        str((entry.get("payload") or {}).get("rule_version") or "")
        != RULE_VERSION
        for entry in report.get("levels") or []
        if isinstance(entry, Mapping)
    ):
        raise RuntimeError("pending_only_single_chain_rule_version_required")
    if not isinstance(manifest, Mapping) or not str(manifest.get("revision") or ""):
        raise RuntimeError("pending_only_baseline_manifest_missing")
    proof = frozen_baseline_proof or {}
    if not (
        proof.get("valid") is True
        and str(proof.get("baseline_manifest_revision") or "")
        == str(manifest.get("revision") or "")
        and str(proof.get("baseline_sha256") or "").startswith("sha256:")
        and str(proof.get("receipt_revision") or "")
        and str(proof.get("baseline_bundle_revision") or "")
        == _revision(baseline_bundle)
        and str(proof.get("state_revision") or "")
        == str(previous_state_revision or "")
        and bool(str(previous_state_revision or ""))
    ):
        raise RuntimeError("pending_only_frozen_baseline_proof_invalid")
    first = next(
        (
            entry
            for entry in report.get("levels") or []
            if isinstance(entry, Mapping) and str(entry.get("level") or "") == "L0"
        ),
        None,
    )
    root_rows = ((first or {}).get("payload") or {}).get("segments") or []
    if not root_rows:
        raise RuntimeError("pending_only_baseline_root_rows_missing")
    audit_coverage = _validate_migration_unit_proofs(
        baseline_bundle,
        report,
        lane="watch",
    )
    state = _build_next_state(
        report,
        root_rows,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
        dependency={"mode": PENDING_ONLY_SCOPE, "migration": True},
    )
    formal_levels = baseline_bundle.get("levels") or {}
    watch_levels = baseline_bundle.get("watch_segments_by_level") or {}
    baseline_l0_watch = watch_levels.get("L0") or []
    state_l0 = (state.get("levels") or {}).get("L0")
    if isinstance(state_l0, dict) and isinstance(baseline_l0_watch, list):
        state_l0["segments"] = [
            dict(row) for row in baseline_l0_watch if isinstance(row, Mapping)
        ]
    for level_number in range(4):
        level_name = f"L{level_number}"
        next_name = f"L{level_number + 1}"
        state_level = (state.get("levels") or {}).get(level_name)
        if not isinstance(state_level, dict):
            continue
        formal_payload = formal_levels.get(next_name) or {}
        formal_rows = formal_payload.get("segments") or []
        watch_rows = watch_levels.get(next_name) or []
        if not isinstance(formal_rows, list) or not isinstance(watch_rows, list):
            raise RuntimeError(f"pending_only_baseline_projection_missing:{next_name}")
        state_level["output_segment_count"] = len(
            state_level.get("formal_next_segments") or []
        )
    _attach_migration_audit_coverage(state, audit_coverage, revision_fn=_revision)

    state["incremental_scope"] = PENDING_ONLY_SCOPE
    state["processing_policy"] = PENDING_ONLY_POLICY
    state["frozen_baseline_proof"] = dict(proof)
    state["migrated_from_manifest_revision"] = str(manifest.get("revision") or "")
    core = {key: value for key, value in state.items() if key != "revision"}
    state["revision"] = _revision(core)
    return state


__all__ = [
    "PENDING_ONLY_POLICY",
    "PENDING_ONLY_SCOPE",
    "classify_frozen_pending_only",
    "configured_pending_only_enabled",
    "migrate_successful_bundle_state",
    "pending_only_enabled",
]
