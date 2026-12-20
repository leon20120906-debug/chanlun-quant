"""Frozen-completed, pending-only recursive updates.

This module is opt-in.  It keeps every previously completed unit byte-for-byte
stable and runs the current authoritative classifier only on the previous right-edge pending
unit plus current source atoms.  It never widens the slice into completed
history and never falls back to a full replay when a frozen identity check
fails.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import os
from types import MappingProxyType
from typing import Any, Mapping, Sequence


PENDING_ONLY_SCOPE = "pending_only"
PENDING_ONLY_POLICY = "frozen_completed_pending_only_single_chain_v2"
ANALYSIS_CHAIN = "single_authoritative_chain_v1"
_UNPUBLISHED_BASELINE_AUTHORITY = object()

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
    if any(str(row.get("unit_type") or "") == "unresolved_prefix" for row in units):
        raise RuntimeError("pending_only_unresolved_prefix_requires_full_recompute")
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


def _historical_prefix_indices(unit: Mapping[str, Any]) -> list[int] | None:
    if (
        str(unit.get("unit_type") or "") != "historical_prefix_residual"
        or unit.get("historical_prefix_excluded") is not True
        or unit.get("recursive_projection_blocked") is not True
        or str(unit.get("completion_state") or "").lower() == "complete"
    ):
        return None
    indices = [int(value) for value in unit.get("segment_indices") or []]
    if not indices or indices != list(range(indices[0], indices[-1] + 1)):
        return None
    if (
        int(unit.get("start_seg_idx", -1)) != indices[0]
        or int(unit.get("end_seg_idx", -1)) != indices[-1]
        or int(unit.get("segment_count", -1)) != len(indices)
    ):
        return None
    return indices


def _unstarted_higher_layer_bootstrap_prefixes(
    *,
    level_name: str,
    old_entry: Mapping[str, Any] | None,
    frozen_units: Sequence[Mapping[str, Any]],
    old_output: Sequence[Mapping[str, Any]],
    current_input: Sequence[Mapping[str, Any]],
    shifted_tail_units: Sequence[Mapping[str, Any]],
) -> tuple[list[int], list[int]] | None:
    """Identify one safe historical-head seam before a higher layer starts.

    A short pending-only slice can rediscover a later provisional origin and
    therefore emit a second historical prefix.  Reclassifying the whole current
    layer is allowed only while that layer has never produced a walk or a
    projection, and only when both exclusions are source-contiguous prefixes.
    Normal internal-residual rejection remains authoritative in every other case.
    """
    try:
        level_number = int(str(level_name).lstrip("L") or 0)
    except ValueError:
        return None
    if level_number <= 0 or old_entry is None or len(frozen_units) != 1:
        return None
    old_payload = old_entry.get("payload") or {}
    old_units = [
        dict(row)
        for row in old_payload.get("final_units") or []
        if isinstance(row, Mapping)
    ]
    if (
        not old_units
        or any(str(unit.get("unit_type") or "") == "walk" for unit in old_units)
        or old_output
        or old_entry.get("next_segments")
        or old_entry.get("formal_next_segments")
        or old_entry.get("_formal_next_segments")
    ):
        return None
    old_prefixes = [
        unit for unit in old_units
        if str(unit.get("unit_type") or "") == "historical_prefix_residual"
    ]
    old_indices = _historical_prefix_indices(frozen_units[0])
    if len(old_prefixes) != 1 or old_indices is None:
        return None
    current_indices = [int(row.get("idx", -1)) for row in current_input]
    if (
        not current_indices
        or current_indices != list(range(current_indices[0], current_indices[-1] + 1))
        or current_indices[: len(old_indices)] != old_indices
        or old_indices[0] != current_indices[0]
    ):
        return None
    tail_prefixes = [
        unit for unit in shifted_tail_units
        if str(unit.get("unit_type") or "") == "historical_prefix_residual"
    ]
    if len(tail_prefixes) != 1 or shifted_tail_units[0] is not tail_prefixes[0]:
        return None
    tail_indices = _historical_prefix_indices(tail_prefixes[0])
    if (
        tail_indices is None
        or tail_indices[0] != old_indices[-1] + 1
        or tail_indices[-1] >= current_indices[-1]
    ):
        return None
    return old_indices, tail_indices


def _whole_bootstrap_preserves_prefixes(
    whole_entry: Mapping[str, Any],
    *,
    old_indices: Sequence[int],
    tail_indices: Sequence[int],
) -> bool:
    units = [
        dict(row)
        for row in (whole_entry.get("payload") or {}).get("final_units") or []
        if isinstance(row, Mapping)
    ]
    prefixes = [
        unit for unit in units
        if str(unit.get("unit_type") or "") == "historical_prefix_residual"
    ]
    if len(prefixes) != 1 or not units or units[0] != prefixes[0]:
        return False
    whole_indices = _historical_prefix_indices(prefixes[0])
    required = [*map(int, old_indices), *map(int, tail_indices)]
    return bool(
        whole_indices is not None
        and whole_indices[: len(old_indices)] == list(map(int, old_indices))
        and whole_indices[: len(required)] == required
        and bool((whole_entry.get("validation") or {}).get("no_internal_residual"))
        and bool(
            (whole_entry.get("validation") or {}).get(
                "confirmed_plus_pending_exactly_covers_input"
            )
        )
    )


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


def _restore_root_input_indices(
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Restore raw indices from a validated checkpoint's simple L0 mapping.

    Canonical L0 ``idx`` is level-local; its stored root and source-local
    identities retain the original input numbering. A boundary normalizer
    must receive that original numbering again, not silently reset it to 1.
    Only a contiguous, single-root mapping is supported here. This helper
    never reads provenance supplied by the current external input window.
    """
    restored: list[dict[str, Any]] = []
    offset: int | None = None
    for local_idx, row in enumerate(rows, start=1):
        roots = row.get("source_root_l0_segment_indices")
        source_indices = row.get("source_level_local_indices")
        if not (
            type(row.get("idx")) is int
            and row["idx"] == local_idx
            and isinstance(roots, (list, tuple))
            and len(roots) == 1
            and type(roots[0]) is int
            and roots[0] >= 1
            and isinstance(source_indices, (list, tuple))
            and list(source_indices) == list(roots)
            and type(source_indices[0]) is int
        ):
            raise RuntimeError("pending_only_baseline_root_mapping_invalid")
        row_offset = roots[0] - local_idx
        if offset is not None and row_offset != offset:
            raise RuntimeError("pending_only_baseline_root_mapping_invalid")
        offset = row_offset
        restored.append({**dict(row), "idx": roots[0]})
    return restored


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
        old_rows if preserve_root_provenance else _restore_root_input_indices(old_rows),
        preserve_existing_root_provenance=preserve_root_provenance,
    )
    root_offset = (
        int(old[0]["source_root_l0_segment_indices"][0]) - 1
        if old and not preserve_root_provenance else 0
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
        # Rebase the complete physical stream using the validated checkpoint's
        # fixed offset, not provenance claimed by the current input window.
        combined = [dict(row) for row in combined]
        for physical_idx, row in enumerate(combined, start=1):
            row["idx"] = physical_idx + root_offset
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
        "confirm_seg_idx",
        "failed_retrace_seg_idx",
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
        "boundary_decision_asof_seg_idx",
        "evidence_confirmation_asof_seg_idx",
        "completion_effective_seg_idx",
        "trigger_seg_idx",
        "confirmed_frontier_seg_idx",
        "physical_read_frontier_seg_idx",
        "formal_extreme_seg_idx",
        "formal_extreme_confirmed_frontier_seg_idx",
        "formal_extreme_physical_frontier_seg_idx",
        "anchor_start_seg_idx",
        "head_anchor_original",
        "excluded_first_seg_idx",
        "original_target_window_start_seg_idx",
        "qualification_effective_seg_idx",
        "completed_origin_seg_idx",
        "origin_seg_idx",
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
        "qualified_structure_witness_range",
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
        "parent_range",
        "native_parent_range",
        "unresolved_prefix_range",
        "formal_pending_range",
        "formal_extreme_parent_range",
        "absorbed_direct_reverse_range",
    }
)
_LOCAL_INDEX_RANGES_KEYS = frozenset(
    {
        "source_ranges",
        "replacement_ranges",
        "original_ranges",
        "selected_ranges",
        "checked_frontier_ranges",
        "confirmed_reverse_bsp_cut_ranges",
    }
)
_LIST_LOCAL_INDEX_KEYS = frozenset(
    {
        "segment_indices",
        "source_segment_indices",
        "current_source_segment_indices",
        "waiting_segment_indices",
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
        "reference_source_indices",
        "reference_left_owned_indices",
        "reference_right_owned_indices",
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
                    key=("candidate_range"
                         if key in {
                             "completion_chain_steps", "formed_live_structure_evidence",
                             "left_candidate", "right_observation", "unconfirmed_suffix",
                         }
                         and child_key == "range"
                         else "start_seg_idx"
                         if (key == "own_source_extreme" and child_key == "seg_idx")
                         or (key == "latest_extreme" and child_key == "source_seg_idx")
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


def _is_verified_completed_walk(
    unit: Mapping[str, Any],
    revalidations: Mapping[int, Mapping[str, Any]],
) -> bool:
    try:
        unit_id = int(unit.get("final_unit_id"))
    except (TypeError, ValueError):
        return False
    revalidation = revalidations.get(unit_id) or {}
    return bool(
        str(unit.get("unit_type") or "") == "walk"
        and str(unit.get("completion_state") or "").lower() == "complete"
        and unit.get("is_sure") is not False
        and str(revalidation.get("status") or "") == "pass"
    )


def _frozen_predecessor_replay_context(
    frozen_units: Sequence[Mapping[str, Any]],
    current_input: Sequence[Mapping[str, Any]],
    *,
    pending_start: int,
    frozen_dependency_revalidations: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Return the minimal verified predecessor chain needed to replay the tail.

    A completed three-source tail can depend on the immediately preceding
    completed walk.  Pending-only normally omits that frozen source range.  A
    predecessor completed by the same rule recursively needs its own verified
    predecessor, so retain that finite chain as read-only classifier context.
    """
    from .l0_whole_priority import selected_endpoint_policy, selected_l0_ruleset

    if (
        selected_l0_ruleset() != "ver9"
        or selected_endpoint_policy() != "legacy_compatible"
        or not frozen_units
    ):
        return None
    position = len(frozen_units) - 1
    immediate = frozen_units[position]
    if (
        not _is_verified_completed_walk(
            immediate, frozen_dependency_revalidations
        )
        or int(immediate.get("end_seg_idx", -1)) + 1 != int(pending_start)
    ):
        return None
    chain = [dict(immediate)]
    while (
        (chain[0].get("completion_confirmation_witness") or {}).get(
            "independent_predecessor_required"
        )
        is True
    ):
        position -= 1
        if position < 0:
            return None
        predecessor = frozen_units[position]
        if (
            not _is_verified_completed_walk(
                predecessor, frozen_dependency_revalidations
            )
            or int(predecessor.get("end_seg_idx", -1)) + 1
            != int(chain[0].get("start_seg_idx", -1))
        ):
            return None
        chain.insert(0, dict(predecessor))

    expected_ids = list(
        range(
            int(chain[0]["final_unit_id"]),
            int(chain[0]["final_unit_id"]) + len(chain),
        )
    )
    if [int(unit["final_unit_id"]) for unit in chain] != expected_ids:
        return None
    context_start = int(chain[0].get("start_seg_idx", -1))
    expected_indices = list(range(context_start, int(pending_start)))
    chain_indices = [
        int(idx)
        for unit in chain
        for idx in unit.get("segment_indices") or []
    ]
    if not expected_indices or chain_indices != expected_indices:
        return None
    by_idx = {
        int(row["idx"]): row
        for row in current_input
        if row.get("idx") is not None
    }
    if any(idx not in by_idx for idx in expected_indices):
        return None
    context_input = [dict(by_idx[idx]) for idx in expected_indices]
    if any(row.get("is_sure") is False for row in context_input):
        return None
    return chain, context_input


def _tail_only_replay_payload(
    replay_payload: Mapping[str, Any],
    tail_units: Sequence[Mapping[str, Any]],
    *,
    first_tail_unit_id: int,
) -> dict[str, Any]:
    """Remove read-only predecessor products from a context replay payload."""
    payload = deepcopy(dict(replay_payload))
    units = [deepcopy(dict(unit)) for unit in tail_units]
    payload["final_units"] = units
    payload["pre_fallback_final_units"] = deepcopy(units)
    payload["final_walks"] = [
        deepcopy(unit) for unit in units
        if str(unit.get("unit_type") or "") == "walk"
    ]
    payload["final_residuals"] = [
        deepcopy(unit) for unit in units
        if str(unit.get("unit_type") or "")
        not in {"walk", "boundary_pending"}
    ]
    payload["final_boundary_pending_units"] = [
        deepcopy(unit) for unit in units
        if str(unit.get("unit_type") or "") == "boundary_pending"
    ]
    for key in ("confirmed_l1_segments", "candidate_l1_segments"):
        payload[key] = [
            deepcopy(dict(row))
            for row in payload.get(key) or []
            if isinstance(row, Mapping)
            and row.get("source_final_unit_id") is not None
            and int(row["source_final_unit_id"]) >= int(first_tail_unit_id)
        ]
    payload["confirmed_l1_count"] = len(payload.get("confirmed_l1_segments") or [])
    payload["candidate_l1_count"] = len(payload.get("candidate_l1_segments") or [])
    return payload


def _tail_projection_audit(
    audit: Mapping[str, Any], *, first_tail_unit_id: int,
) -> dict[str, Any]:
    """Discard audit rows produced only for read-only replay context."""
    result = deepcopy(dict(audit))
    rows = [
        deepcopy(dict(row))
        for row in result.get("unit_audits") or []
        if isinstance(row, Mapping)
        and row.get("final_unit_id") is not None
        and int(row["final_unit_id"]) >= int(first_tail_unit_id)
    ]
    result["unit_audits"] = rows
    result["pass_count"] = sum(str(row.get("status") or "") == "pass" for row in rows)
    result["fail_count"] = sum(str(row.get("status") or "") == "fail" for row in rows)
    result["pending_count"] = sum(
        str(row.get("status") or "") == "pending" for row in rows
    )
    result["failed_units"] = [
        deepcopy(dict(row))
        for row in result.get("failed_units") or []
        if isinstance(row, Mapping)
        and row.get("final_unit_id") is not None
        and int(row["final_unit_id"]) >= int(first_tail_unit_id)
    ]
    return result


def _try_frozen_predecessor_tail_replay(
    *,
    classify_level: Any,
    frozen_units: Sequence[Mapping[str, Any]],
    current_input: Sequence[Mapping[str, Any]],
    tail_input: Sequence[Mapping[str, Any]],
    pending_start: int,
    frozen_dependency_revalidations: Mapping[int, Mapping[str, Any]],
    symbol: str,
    level_name: str,
) -> dict[str, Any] | None:
    # Avoid replaying frozen history for ordinary pending movement.  The new
    # completion can only exist after three alternating confirmed sources and
    # an adjacent confirmed reverse source that strictly breaks their origin.
    if len(tail_input) < 4 or any(
        row.get("is_sure") is not True for row in tail_input[:4]
    ):
        return None
    directions = [
        str(row.get("direction") or row.get("dir") or "").lower()
        for row in tail_input[:4]
    ]
    if (
        directions[0] not in {"up", "down"}
        or directions
        != [
            directions[0],
            "down" if directions[0] == "up" else "up",
            directions[0],
            "down" if directions[0] == "up" else "up",
        ]
    ):
        return None
    from .l0_whole_priority import EPSILON

    try:
        origin = float(tail_input[0]["p1"])
        reverse_terminal = float(tail_input[3]["p2"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (
        reverse_terminal < origin - EPSILON
        if directions[0] == "up"
        else reverse_terminal > origin + EPSILON
    ):
        return None
    context = _frozen_predecessor_replay_context(
        frozen_units,
        current_input,
        pending_start=pending_start,
        frozen_dependency_revalidations=frozen_dependency_revalidations,
    )
    if context is None:
        return None
    context_units, context_input = context
    replay_input = [*deepcopy(context_input), *deepcopy(tail_input)]
    local_input: list[dict[str, Any]] = []
    for local_idx, raw in enumerate(replay_input, start=1):
        row = dict(raw)
        row["idx"] = local_idx
        row["name"] = (
            f"seg{local_idx}"
            if level_name == "L0"
            else f"{level_name}.{local_idx - 1}"
        )
        local_input.append(row)
    replay_entry = classify_level(
        local_input,
        symbol=symbol,
        level_name=level_name,
        fixed_classification_head=True,
    )
    context_start = int(context_units[0]["start_seg_idx"])
    first_context_unit_id = int(context_units[0]["final_unit_id"])
    replay_payload = _shift_local_coordinates(
        replay_entry.get("payload") or {}, context_start - 1,
    )
    replay_units = _shift_unit_ids(
        [
            dict(row)
            for row in replay_payload.get("final_units") or []
            if isinstance(row, Mapping)
        ],
        first_context_unit_id,
    )
    for key in ("confirmed_l1_segments", "candidate_l1_segments"):
        replay_payload[key] = _shift_unit_ids(
            [
                dict(row)
                for row in replay_payload.get(key) or []
                if isinstance(row, Mapping)
            ],
            first_context_unit_id,
        )
    if len(replay_units) <= len(context_units):
        return None
    for expected, actual in zip(context_units, replay_units):
        if not (
            int(actual.get("final_unit_id", -1))
            == int(expected.get("final_unit_id", -2))
            and str(actual.get("unit_type") or "") == "walk"
            and str(actual.get("completion_state") or "").lower() == "complete"
            and actual.get("is_sure") is not False
            and int(actual.get("start_seg_idx", -1))
            == int(expected.get("start_seg_idx", -2))
            and int(actual.get("end_seg_idx", -1))
            == int(expected.get("end_seg_idx", -2))
            and [int(value) for value in actual.get("segment_indices") or []]
            == [int(value) for value in expected.get("segment_indices") or []]
            and str(actual.get("direction") or "")
            == str(expected.get("direction") or "")
            and actual.get("completion_evidence")
            == expected.get("completion_evidence")
            and actual.get("completion_confirmation_witness")
            == expected.get("completion_confirmation_witness")
            and actual.get("three_seg_strict_successor_qualification_witness")
            == expected.get("three_seg_strict_successor_qualification_witness")
        ):
            return None

    tail_units = [
        dict(row) for row in replay_units[len(context_units):]
    ]
    candidate = tail_units[0]
    witness = candidate.get("completion_confirmation_witness") or {}
    candidate_indices = [
        int(value) for value in candidate.get("segment_indices") or []
    ]
    immediate = context_units[-1]
    if not (
        int(candidate.get("final_unit_id", -1)) == len(frozen_units)
        and str(candidate.get("unit_type") or "") == "walk"
        and str(candidate.get("completion_state") or "").lower() == "complete"
        and candidate.get("is_sure") is not False
        and int(candidate.get("start_seg_idx", -1)) == int(pending_start)
        and candidate_indices
        == list(range(int(pending_start), int(pending_start) + 3))
        and str(candidate.get("direction") or "")
        != str(immediate.get("direction") or "")
        and witness.get("independent_predecessor_required") is True
        and witness.get("confirmation_channel")
        == "confirmed_reverse_atom_origin_break"
        and (witness.get("origin_break_evidence") or {}).get(
            "origin_strictly_broken"
        )
        is True
    ):
        return None
    replay_payload["final_units"] = deepcopy(replay_units)
    return {
        "entry": replay_entry,
        "context_input": context_input,
        "projection_input": replay_input,
        "projection_payload": replay_payload,
        "projection_units": replay_units,
        "tail_payload": _tail_only_replay_payload(
            replay_payload,
            tail_units,
            first_tail_unit_id=len(frozen_units),
        ),
        "tail_units": tail_units,
        "context_unit_count": len(context_units),
        "context_range": [
            int(context_input[0]["idx"]), int(context_input[-1]["idx"])
        ],
        "candidate_range": [candidate_indices[0], candidate_indices[-1]],
    }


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


_FROZEN_DEPENDENCY_RANGE_FIELDS = frozenset(
    {
        "completed_candidate_range",
        "qualified_candidate_range",
        "qualified_structure_witness_range",
        "reverse_structure_range",
        "reverse_physical_tail_range",
        "confirmation_root_range",
        "third_bsp_role_frontier_range",
        "earlier_range",
        "displaced_native_range",
        "later_range",
        "native_pair_range",
    }
)
_FROZEN_DEPENDENCY_SCALAR_FIELDS = frozenset(
    {
        "confirmation_effective_seg_idx",
        "evidence_confirmation_asof_seg_idx",
        "boundary_decision_asof_seg_idx",
        "qualification_effective_seg_idx",
        "cut_extreme_global_idx",
        "return_global_idx",
        "leave_seg_idx",
        "confirm_seg_idx",
        "decision_asof_seg_idx",
        "last_confirmed_seg_idx",
        "old_turn",
        "new_turn",
        "later_confirmation_effective_seg_idx",
        "later_evidence_confirmation_asof_seg_idx",
    }
)
_FROZEN_DEPENDENCY_INDEX_LIST_FIELDS = frozenset(
    {
        # These are current-level source coordinates.  The similarly named
        # ``*_root_l0_segment_indices`` fields are lower-level provenance and
        # must not be interpreted in this coordinate domain.
        "reference_source_indices",
    }
)


def _stable_revision(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _closed_range_indices(value: Any) -> set[int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise RuntimeError("pending_only_frozen_dependency_range_invalid")
    start, end = int(value[0]), int(value[1])
    if start > end:
        raise RuntimeError("pending_only_frozen_dependency_range_invalid")
    return set(range(start, end + 1))


def _explicit_local_dependency_indices(value: Any) -> set[int]:
    """Read only declared current-level certificate coordinates.

    A generic ``range`` field can be a price range.  Only the documented
    completion-chain step range is a local segment coordinate.
    """
    result: set[int] = set()
    if isinstance(value, Mapping):
        for child_key, child in value.items():
            key = str(child_key)
            if key in _FROZEN_DEPENDENCY_RANGE_FIELDS:
                result.update(_closed_range_indices(child))
            elif key in _FROZEN_DEPENDENCY_SCALAR_FIELDS and child is not None:
                result.add(int(child))
            elif key in _FROZEN_DEPENDENCY_INDEX_LIST_FIELDS:
                if not isinstance(child, (list, tuple)) or not child:
                    raise RuntimeError(
                        "pending_only_frozen_dependency_indices_invalid"
                    )
                result.update(int(item) for item in child)
            elif key == "completion_chain_steps":
                if not isinstance(child, (list, tuple)):
                    raise RuntimeError("pending_only_frozen_dependency_range_invalid")
                for step in child:
                    if not isinstance(step, Mapping) or "range" not in step:
                        raise RuntimeError("pending_only_frozen_dependency_range_invalid")
                    result.update(_closed_range_indices(step["range"]))
            else:
                result.update(_explicit_local_dependency_indices(child))
        return result
    if isinstance(value, (list, tuple)):
        for child in value:
            result.update(_explicit_local_dependency_indices(child))
    return result


def _dependency_ranges(indices: Sequence[int]) -> list[list[int]]:
    ordered = sorted(set(int(value) for value in indices))
    if not ordered:
        return []
    ranges: list[list[int]] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value != previous + 1:
            ranges.append([start, previous])
            start = value
        previous = value
    ranges.append([start, previous])
    return ranges


def _indices_from_dependency_ranges(value: Any) -> set[int]:
    if not isinstance(value, list) or not value:
        raise RuntimeError("pending_only_frozen_dependency_prior_invalid")
    result: set[int] = set()
    for item in value:
        result.update(_closed_range_indices(item))
    return result


def _prior_frozen_dependency_revalidations(
    old_entry: Mapping[str, Any],
) -> dict[int, dict[str, Any]]:
    audit = (
        ((old_entry.get("payload") or {}).get("fallback_repair") or {}).get(
            "after_audit"
        )
        or {}
    )
    result: dict[int, dict[str, Any]] = {}
    for row in audit.get("unit_audits") or []:
        if not isinstance(row, Mapping) or row.get("final_unit_id") is None:
            continue
        revalidation = row.get("frozen_dependency_revalidation")
        if isinstance(revalidation, Mapping):
            result[int(row["final_unit_id"])] = deepcopy(dict(revalidation))
    return result


def _prior_independent_v70_audit(
    old_entry: Mapping[str, Any], unit_id: int,
) -> Mapping[str, Any] | None:
    """Return the unique prior source-rebuilt V70 audit for one frozen unit."""
    audit = (
        ((old_entry.get("payload") or {}).get("fallback_repair") or {}).get(
            "after_audit"
        )
        or {}
    )
    matches = [
        row for row in audit.get("unit_audits") or []
        if isinstance(row, Mapping)
        and row.get("final_unit_id") is not None
        and int(row["final_unit_id"]) == int(unit_id)
    ]
    if len(matches) != 1 or str(matches[0].get("status") or "") != "pass":
        return None
    result = matches[0].get("earlier_extreme_completion_audit")
    return result if isinstance(result, Mapping) else None


def _confirmed_prefix(
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    confirmed: list[dict[str, Any]] = []
    for raw in rows:
        if raw.get("is_sure") is False:
            break
        confirmed.append(dict(raw))
    return confirmed


def _confirmed_dependency_domain(
    old_entry: Mapping[str, Any],
    frozen_units: Sequence[Mapping[str, Any]],
    old_input: Sequence[Mapping[str, Any]],
    current_input: Sequence[Mapping[str, Any]],
    *,
    level_name: str,
) -> tuple[list[dict[str, Any]], list[int] | None]:
    """Skip only the source-bound, audited historical exclusion at the head.

    An unconfirmed physical head can precede the actual classification domain.
    This is not permission to skip a gap within that domain or within a frozen
    completion certificate. The caller still checks every protected dependency.
    """
    if not frozen_units or frozen_units[0].get("unit_type") != "historical_prefix_residual":
        return _confirmed_prefix(current_input), None
    prefix = frozen_units[0]
    indices = [int(value) for value in prefix.get("segment_indices") or []]
    count = len(indices)
    audit = ((old_entry.get("payload") or {}).get("fallback_repair") or {}).get("after_audit") or {}
    audit_rows = [
        row for row in audit.get("unit_audits") or []
        if isinstance(row, Mapping)
        and row.get("final_unit_id") == prefix.get("final_unit_id")
    ]
    anchor = prefix.get("left_anchor_evidence")
    valid = bool(
        count and count < len(old_input) and count < len(current_input)
        and prefix.get("historical_prefix_excluded") is True
        and prefix.get("recursive_projection_blocked") is True
        and prefix.get("completion_state") != "complete"
        and not any(unit.get("unit_type") == "historical_prefix_residual" for unit in frozen_units[1:])
        and indices == list(range(indices[0], indices[-1] + 1))
        and indices == [int(row["idx"]) for row in old_input[:count]]
        and indices == [int(row["idx"]) for row in current_input[:count]]
        and prefix.get("start_seg_idx") == indices[0]
        and prefix.get("end_seg_idx") == indices[-1]
        and prefix.get("segment_count") == count
        and prefix.get("historical_prefix_range") == [indices[0], indices[-1]]
        and int(old_input[count]["idx"]) == indices[-1] + 1
        and int(current_input[count]["idx"]) == indices[-1] + 1
        and isinstance(anchor, Mapping)
        and anchor.get("anchor_start_seg_idx") == indices[-1] + 1
        and anchor.get("historical_prefix_range") == [indices[0], indices[-1]]
        and len(audit_rows) == 1
    )
    if valid:
        audited = audit_rows[0]
        valid = bool(
            audited.get("status") == "excluded"
            and "historical_prefix_outside_classification_domain" in (audited.get("issue_types") or [])
            and audited.get("start_seg_idx") == indices[0]
            and audited.get("end_seg_idx") == indices[-1]
            and audited.get("segment_count") == count
            and (audited.get("segment_indices") is None or audited.get("segment_indices") == indices)
        )
    if not valid:
        if (
            count and count <= len(old_input) and count <= len(current_input)
            and all(row.get("is_sure") is not False for row in old_input[:count])
            and all(row.get("is_sure") is not False for row in current_input[:count])
            and not any(
                "historical_prefix_outside_classification_domain" in (row.get("issue_types") or [])
                for row in audit_rows
            )
        ):
            # Legacy compatibility: a confirmed head without an audited
            # outside-classification-domain exclusion keeps the full domain.
            return _confirmed_prefix(current_input), None
        raise RuntimeError(f"pending_only_historical_prefix_domain_invalid:{level_name}")
    for previous, current in zip(old_input[:count], current_input[:count]):
        if _frozen_identity(previous) != _frozen_identity(current):
            raise RuntimeError(f"pending_only_historical_prefix_source_changed:{level_name}")
    return _confirmed_prefix(current_input[count:]), [indices[0], indices[-1]]


def _revalidate_frozen_dependencies(
    old_entry: Mapping[str, Any],
    frozen_units: Sequence[Mapping[str, Any]],
    old_input: Sequence[Mapping[str, Any]],
    current_input: Sequence[Mapping[str, Any]],
    *,
    level_name: str,
) -> dict[int, dict[str, Any]]:
    if not frozen_units:
        return {}
    from .l0_whole_priority import selected_endpoint_policy, selected_l0_ruleset
    if selected_l0_ruleset() != "ver9" or selected_endpoint_policy() == "strict":
        return {}
    completed_units = [
        unit for unit in frozen_units
        if str(unit.get("unit_type") or "") == "walk"
        and str(unit.get("completion_state") or "").lower() == "complete"
        and unit.get("is_sure") is not False
    ]
    if not completed_units:
        # Historical exclusions have no completion certificate to revalidate.
        # Their frozen source identity and audit coverage are checked by the
        # caller before this dependency-only check.
        return {}
    from .cross_boundary_reference_bsp import cross_boundary_reference_bsp_completion_witness
    from .internal_rebound_boundary import (
        InternalReboundBoundaryGuard,
        POLICY as INTERNAL_REBOUND_POLICY,
    )

    confirmed, excluded_prefix_range = _confirmed_dependency_domain(
        old_entry, frozen_units, old_input, current_input, level_name=level_name,
    )
    if not confirmed:
        raise RuntimeError(
            f"pending_only_frozen_dependency_confirmed_domain_missing:{level_name}"
        )
    current_by_idx = {
        int(row["idx"]): row for row in confirmed if row.get("idx") is not None
    }
    old_by_idx = {
        int(row["idx"]): row for row in old_input if row.get("idx") is not None
    }
    if len(current_by_idx) != len(confirmed) or len(old_by_idx) != len(old_input):
        raise RuntimeError(
            f"pending_only_frozen_dependency_coordinate_invalid:{level_name}"
        )
    current_frontier = int(confirmed[-1]["idx"])
    positions = {int(row["idx"]): position for position, row in enumerate(confirmed)}
    guard = InternalReboundBoundaryGuard(confirmed)
    prior_by_id = _prior_frozen_dependency_revalidations(old_entry)
    results: dict[int, dict[str, Any]] = {}

    for unit in completed_units:
        unit_id = int(unit.get("final_unit_id", -1))
        witness = unit.get("completion_confirmation_witness")
        if (
            not isinstance(witness, Mapping)
            or not witness.get("confirmation_channel")
            or witness.get("confirmation_effective_seg_idx") is None
        ):
            raise RuntimeError(
                f"pending_only_frozen_dependency_certificate_missing:{level_name}:{unit_id}"
            )
        qualification = unit.get("three_seg_strict_successor_qualification_witness")
        if qualification is not None and not isinstance(qualification, Mapping):
            raise RuntimeError(
                f"pending_only_frozen_dependency_qualification_invalid:{level_name}:{unit_id}"
            )
        protected_indices = set(
            int(value) for value in unit.get("segment_indices") or []
        )
        protected_indices.update(_explicit_local_dependency_indices(witness))
        v70_earlier_extreme = (
            str(witness.get("confirmation_channel") or "")
            == "earlier_extreme_completed_pair"
        )
        original_v70_frontier = None
        prior_v70_anchor_bindings: list[dict[str, Any]] = []
        if v70_earlier_extreme:
            from .earlier_extreme_completion_audit import (
                verified_prior_anchor_from_audit,
                witness_dependency_ranges,
            )

            prior_v70_audit = _prior_independent_v70_audit(
                old_entry, unit_id
            )
            if (
                prior_v70_audit is None
                or prior_v70_audit.get("passed") is not True
                or prior_v70_audit.get("completion_evidence_matches")
                is not True
                or prior_v70_audit.get(
                    "completion_confirming_seg_idx_matches"
                ) is not True
                or prior_v70_audit.get("declared_witness") != witness
                or prior_v70_audit.get("recomputed_witness") != witness
                or str(unit.get("completion_evidence") or "")
                != "earlier_extreme_completed_pair"
                or int(unit.get("completion_confirming_seg_idx") or -1)
                != int(witness.get("confirmation_effective_seg_idx") or -2)
            ):
                raise RuntimeError(
                    f"pending_only_frozen_v70_independent_audit_invalid:"
                    f"{level_name}:{unit_id}"
                )
            v70_ranges = witness_dependency_ranges(witness)
            for dependency_range in v70_ranges:
                protected_indices.update(
                    _closed_range_indices(dependency_range)
                )
            original_v70_frontier = int(
                (witness.get("source_frontier") or {})[
                    "decision_asof_seg_idx"
                ]
            )
            prior_anchor_evidence = (
                prior_v70_audit.get("evidence") or {}
            ).get("verified_prior_anchors")
            if not isinstance(prior_anchor_evidence, list):
                raise RuntimeError(
                    f"pending_only_frozen_v70_prior_anchor_chain_missing:"
                    f"{level_name}:{unit_id}"
                )
            current_pair = witness.get("native_pair_range")
            if (
                not isinstance(current_pair, (list, tuple))
                or len(current_pair) != 2
            ):
                raise RuntimeError(
                    f"pending_only_frozen_v70_prior_anchor_chain_invalid:"
                    f"{level_name}:{unit_id}"
                )
            last_prior_pair_end: int | None = None
            for raw_binding in prior_anchor_evidence:
                if not isinstance(raw_binding, Mapping):
                    raise RuntimeError(
                        f"pending_only_frozen_v70_prior_anchor_chain_invalid:"
                        f"{level_name}:{unit_id}"
                    )
                try:
                    prior_unit_id = int(raw_binding["final_unit_id"])
                    prior_unit_audit = _prior_independent_v70_audit(
                        old_entry, prior_unit_id,
                    )
                    if prior_unit_audit is None:
                        raise ValueError
                    rebuilt_binding = verified_prior_anchor_from_audit(
                        prior_unit_id, prior_unit_audit, confirmed,
                    )
                    prior_anchor = rebuilt_binding["anchor"]
                    prior_pair = prior_anchor["native_pair_range"]
                    prior_decision = int(
                        prior_anchor[
                            "boundary_decision_asof_seg_idx"
                        ]
                    )
                except (KeyError, TypeError, ValueError):
                    raise RuntimeError(
                        f"pending_only_frozen_v70_prior_anchor_chain_invalid:"
                        f"{level_name}:{unit_id}"
                    ) from None
                if (
                    dict(raw_binding) != rebuilt_binding
                    or prior_unit_id == unit_id
                    or prior_decision >= original_v70_frontier
                    or int(prior_pair[1]) >= int(current_pair[0])
                    or (
                        last_prior_pair_end is not None
                        and int(prior_pair[0]) <= last_prior_pair_end
                    )
                ):
                    raise RuntimeError(
                        f"pending_only_frozen_v70_prior_anchor_chain_invalid:"
                        f"{level_name}:{unit_id}"
                    )
                last_prior_pair_end = int(prior_pair[1])
                prior_witness = prior_unit_audit.get(
                    "recomputed_witness"
                )
                if not isinstance(prior_witness, Mapping):
                    raise RuntimeError(
                        f"pending_only_frozen_v70_prior_anchor_chain_invalid:"
                        f"{level_name}:{unit_id}"
                    )
                for dependency_range in witness_dependency_ranges(
                    prior_witness
                ):
                    protected_indices.update(
                        _closed_range_indices(dependency_range)
                    )
                prior_v70_anchor_bindings.append(rebuilt_binding)
        if qualification:
            protected_indices.update(_explicit_local_dependency_indices(qualification))
        prior = prior_by_id.get(unit_id)
        if prior is not None:
            if prior.get("dependency_ranges") is not None:
                protected_indices.update(
                    _indices_from_dependency_ranges(prior.get("dependency_ranges"))
                )
            else:
                # Compatibility with this task's pre-review isolated V61
                # candidate only; no such state was published or migrated.
                prior_indices = prior.get("dependency_segment_indices")
                if not isinstance(prior_indices, list) or not prior_indices:
                    raise RuntimeError(
                        f"pending_only_frozen_dependency_prior_invalid:"
                        f"{level_name}:{unit_id}"
                    )
                protected_indices.update(int(value) for value in prior_indices)

        guard_replayed = witness.get("boundary_independence_policy") == (
            INTERNAL_REBOUND_POLICY
        )
        newly_read_indices: set[int] = set()
        if guard_replayed:
            start_idx = int(unit.get("start_seg_idx", -1))
            end_idx = int(unit.get("end_seg_idx", -1))
            if start_idx not in positions or end_idx not in positions:
                raise RuntimeError(
                    f"pending_only_frozen_dependency_candidate_missing:{level_name}:{unit_id}"
                )
            declared_frontiers = [
                int(value)
                for value in (
                    witness.get("boundary_decision_asof_seg_idx"),
                    witness.get("evidence_confirmation_asof_seg_idx"),
                    (prior or {}).get("boundary_decision_asof_seg_idx"),
                    (prior or {}).get("evidence_confirmation_asof_seg_idx"),
                )
                if value is not None
            ]
            if not declared_frontiers:
                raise RuntimeError(
                    f"pending_only_frozen_dependency_frontier_missing:"
                    f"{level_name}:{unit_id}"
                )
            old_guard_frontier = max(declared_frontiers)
            if old_guard_frontier < end_idx:
                raise RuntimeError(
                    f"pending_only_frozen_dependency_frontier_invalid:"
                    f"{level_name}:{unit_id}"
                )
            protected_indices.update(range(start_idx, old_guard_frontier + 1))
            newly_read_indices.update(range(start_idx, current_frontier + 1))
            newly_read_indices.difference_update(protected_indices)

        if (
            not protected_indices
            or min(protected_indices) < 1
            or max(protected_indices) > current_frontier
        ):
            raise RuntimeError(
                f"pending_only_frozen_dependency_range_invalid:{level_name}:{unit_id}"
            )
        for idx in sorted(protected_indices):
            current_row = current_by_idx.get(idx)
            old_row = old_by_idx.get(idx)
            if current_row is None or old_row is None:
                raise RuntimeError(
                    f"pending_only_frozen_dependency_missing:{level_name}:{unit_id}:{idx}"
                )
            if _frozen_identity(old_row) != _frozen_identity(current_row):
                raise RuntimeError(
                    f"pending_only_frozen_dependency_changed:{level_name}:{unit_id}:{idx}"
                )
        if any(idx not in current_by_idx for idx in newly_read_indices):
            raise RuntimeError(
                f"pending_only_frozen_dependency_new_domain_missing:"
                f"{level_name}:{unit_id}"
            )

        cross_boundary_witness = None
        if guard_replayed:
            candidate = {
                "start_offset": positions[int(unit["start_seg_idx"])],
                "end_offset": positions[int(unit["end_seg_idx"])],
                "direction": unit.get("direction"),
                "qualified_by_strict_successor": unit.get("qualified_by_strict_successor"),
            }
            observation = guard.observation(candidate, witness)
            if observation is not None:
                # A valid cross-boundary third BSP may have been available
                # when the solver retained the direct-reverse certificate.
                # Rebuild it only from sources known at that original decision.
                original_frontier = witness.get("boundary_decision_asof_seg_idx")
                original_position = (
                    positions.get(int(original_frontier))
                    if original_frontier is not None else None
                )
                if original_position is not None and qualification is None:
                    cross_boundary_witness = cross_boundary_reference_bsp_completion_witness(
                        confirmed[: original_position + 1], candidate,
                    )
                if cross_boundary_witness is None:
                    raise RuntimeError(
                        f"pending_only_frozen_dependency_boundary_absorbed:"
                        f"{level_name}:{unit_id}:{current_frontier}"
                    )

        current_dependency_indices = protected_indices | newly_read_indices
        source_revision = _stable_revision([
            {"idx": idx, "identity": list(_frozen_identity(current_by_idx[idx]))}
            for idx in sorted(current_dependency_indices)
        ])
        revalidation = {
            "schema_version": "frozen_completion_dependency_revalidation_v1",
            "status": "pass",
            "policy": (
                "v70_original_decision_prefix_dependencies_without_hindsight_rejection"
                if v70_earlier_extreme
                else "explicit_local_witness_dependencies_plus_current_confirmed_boundary_guard"
            ),
            "level": level_name,
            "final_unit_id": unit_id,
            "classification_domain_start_seg_idx": int(confirmed[0]["idx"]),
            "excluded_historical_prefix_range": excluded_prefix_range,
            "dependency_ranges": _dependency_ranges(current_dependency_indices),
            "confirmation_effective_seg_idx": int(
                witness.get("confirmation_effective_seg_idx")
            ),
            "boundary_decision_asof_seg_idx": (
                original_v70_frontier
                if v70_earlier_extreme else current_frontier
            ),
            "evidence_confirmation_asof_seg_idx": (
                original_v70_frontier
                if v70_earlier_extreme
                else max(
                    current_frontier,
                    int(
                        witness.get("evidence_confirmation_asof_seg_idx")
                        or 0
                    ),
                )
            ),
            "current_source_checked_through_seg_idx": current_frontier,
            "original_decision_frontier_preserved": v70_earlier_extreme,
            "prior_independent_completion_audit_bound": (
                v70_earlier_extreme
            ),
            "verified_prior_v70_anchor_bindings": (
                prior_v70_anchor_bindings
                if v70_earlier_extreme else []
            ),
            "source_revision": source_revision,
            "completion_certificate_revision": _stable_revision(
                {
                    "completion_confirmation_witness": witness,
                    "three_seg_strict_successor_qualification_witness": qualification,
                    "verified_prior_v70_anchor_bindings": (
                        prior_v70_anchor_bindings
                        if v70_earlier_extreme else []
                    ),
                }
            ),
            "boundary_guard_replayed": guard_replayed,
            "boundary_guard_result": (
                "original_decision_prefix_preserved_no_hindsight_rejection"
                if v70_earlier_extreme
                else "independent" if guard_replayed else "not_required"
            ),
        }
        if cross_boundary_witness is not None:
            revalidation["boundary_guard_result"] = "independent_by_cross_boundary_third_bsp"
            revalidation["cross_boundary_reference_witness"] = cross_boundary_witness
        results[unit_id] = revalidation
    return results


def _cached_frozen_audit(
    old_entry: Mapping[str, Any],
    frozen_unit_count: int,
    *,
    frozen_dependency_revalidations: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    audit = deepcopy(
        dict(
            ((old_entry.get("payload") or {}).get("fallback_repair") or {}).get(
                "after_audit"
            )
            or {}
        )
    )
    unit_rows = []
    for row in audit.get("unit_audits") or []:
        if not isinstance(row, Mapping):
            continue
        try:
            unit_id = int(row.get("final_unit_id"))
        except (TypeError, ValueError):
            continue
        if unit_id < frozen_unit_count:
            copied = deepcopy(dict(row))
            revalidation = (frozen_dependency_revalidations or {}).get(unit_id)
            if revalidation is not None:
                copied["frozen_dependency_revalidation"] = deepcopy(
                    dict(revalidation)
                )
            unit_rows.append(copied)
    return {**audit, "unit_audits": unit_rows}


def _composite_audit(
    old_entry: Mapping[str, Any],
    tail_entry: Mapping[str, Any],
    *,
    frozen_unit_count: int,
    segment_offset: int,
    projection_audit: Mapping[str, Any] | None = None,
    frozen_dependency_revalidations: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    frozen = _cached_frozen_audit(
        old_entry,
        frozen_unit_count,
        frozen_dependency_revalidations=frozen_dependency_revalidations,
    )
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


def _copy_old_entry(
    old_entry: Mapping[str, Any],
    metadata: Mapping[str, Any],
    *,
    frozen_dependency_revalidations: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    entry = deepcopy(dict(old_entry))
    formal = entry.pop("_formal_next_segments", [])
    entry.pop("_state_segments", None)
    entry["formal_next_segments"] = [dict(row) for row in formal]
    entry["pending_only"] = dict(metadata)
    payload = dict(entry.get("payload") or {})
    fallback = dict(payload.get("fallback_repair") or {})
    previous_audit = dict(fallback.get("after_audit") or {})
    unit_rows = []
    for raw in previous_audit.get("unit_audits") or []:
        if not isinstance(raw, Mapping):
            continue
        row = deepcopy(dict(raw))
        if row.get("final_unit_id") is not None:
            revalidation = (frozen_dependency_revalidations or {}).get(
                int(row["final_unit_id"])
            )
            if revalidation is not None:
                row["frozen_dependency_revalidation"] = deepcopy(
                    dict(revalidation)
                )
        unit_rows.append(row)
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
        if ("fixed_origin_break_wait" in unit
                or unit.get("boundary_pending_reason") == "fixed_origin_break_wait"):
            unit_id = int(unit["final_unit_id"])
            rows = by_id.get(unit_id) or []
            proof = unit.get("fixed_origin_break_wait")
            if not (
                unit is units[-1] and unit.get("unit_type") == "boundary_pending"
                and isinstance(proof, Mapping) and len(rows) == 1
                and rows[0].get("status") == "pending"
                and rows[0].get("fixed_origin_break_wait") == proof
                and proof.get("source_range") == [unit["start_seg_idx"], unit["end_seg_idx"]]
            ):
                raise RuntimeError(
                    f"pending_only_fixed_origin_break_wait_audit_invalid:{level_name}:{unit_id}"
                )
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
    output_scope: str | None = None,
) -> dict[str, Any]:
    """Update only the live pending unit at every recursive level."""
    from .same_level_recursive import (
        MT5_L2_SEGMENT_LEVELS,
        _RECURSIVE_RULES,
        _STATE_SCHEMA_VERSION,
        _STATE_EPHEMERAL_BINDING_KEYS,
        _build_next_state,
        _attach_v60_extreme_observation,
        _classify_recursive_level,
        _formal_next_segments,
        _project_confirmed_walks_to_next_level_with_snapshot,
        _report_from_state,
        _revision,
        _validate_recursive_level,
        output_scope_max_level,
    )

    target_level = output_scope_max_level(output_scope)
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
    if previous_state.get("output_scope") != output_scope or (
        output_scope is not None
        and set(previous_state.get("levels") or {}) - set(MT5_L2_SEGMENT_LEVELS)
    ):
        raise RuntimeError("pending_only_single_chain_rebaseline_required:output_scope")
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
    from .._release import R4F_ENABLED
    if R4F_ENABLED and (not algorithm_revision or previous_state.get("algorithm_revision") != algorithm_revision):
        raise RuntimeError("r4f_pending_algorithm_mismatch")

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

    current_input = [dict(row) for row in merged_l0]
    levels: list[dict[str, Any]] = []
    metrics: list[dict[str, Any]] = []
    for level_number in range(target_level):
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

        if R4F_ENABLED:
            from .r4f.production import level_entry
            tail_input = current_input[frozen_input_count:]
            _validate_common_window(level_name, tail_input, common_window_start)
            metadata = dict(
                schema_version="pending_only_level_slice_v1", mode=PENDING_ONLY_SCOPE,
                level=level_name, classifier_input_count=len(tail_input), context_input_count=0,
                classifier_time_range=_tail_time_range(tail_input), frozen_input_count=frozen_input_count,
                frozen_unit_count=len(frozen_units), requested_common_window_start=str(common_window_start or ""),
            )
            entry = level_entry(current_input, level_number, symbol,
                                old_level=previous_state["levels"].get(level_name), metadata=metadata)
            metrics.append(metadata)
            levels.append(entry)
            current_input = entry["formal_next_segments"]
            continue

        frozen_dependency_revalidations = _revalidate_frozen_dependencies(
            old_entry or {},
            frozen_units,
            old_input,
            current_input,
            level_name=level_name,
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
        metrics.append(metadata)

        if not tail_input:
            if old_entry is None:
                break
            entry = _copy_old_entry(
                old_entry,
                metadata,
                frozen_dependency_revalidations=frozen_dependency_revalidations,
            )
            entry["payload"] = _attach_v60_extreme_observation(
                entry.get("payload") or {},
                current_input,
                level_name=level_name,
            )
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
        stitch_frozen_units = [dict(row) for row in frozen_units]
        stitch_input_offset = frozen_input_count
        projection_input = [dict(row) for row in tail_input]
        projection_payload = deepcopy(tail_payload)
        projection_units = deepcopy(tail_units)
        predecessor_context_replay = False
        replay = _try_frozen_predecessor_tail_replay(
            classify_level=_classify_recursive_level,
            frozen_units=frozen_units,
            current_input=current_input,
            tail_input=tail_input,
            pending_start=pending_start,
            frozen_dependency_revalidations=frozen_dependency_revalidations,
            symbol=symbol,
            level_name=level_name,
        )
        if replay is not None:
            predecessor_context_replay = True
            tail_entry = replay["entry"]
            tail_payload = replay["tail_payload"]
            tail_units = replay["tail_units"]
            projection_input = replay["projection_input"]
            projection_payload = replay["projection_payload"]
            projection_units = replay["projection_units"]
            metadata["context_input_count"] = len(replay["context_input"])
            metadata["frozen_predecessor_context_replay"] = {
                "status": "applied",
                "read_only": True,
                "context_unit_count": int(replay["context_unit_count"]),
                "context_range": list(replay["context_range"]),
                "new_candidate_range": list(replay["candidate_range"]),
                "required_witness_flag": "independent_predecessor_required",
            }
        bootstrap_prefixes = _unstarted_higher_layer_bootstrap_prefixes(
            level_name=level_name,
            old_entry=old_entry,
            frozen_units=frozen_units,
            old_output=old_output,
            current_input=current_input,
            shifted_tail_units=tail_units,
        )
        if bootstrap_prefixes is not None:
            whole_entry = _classify_recursive_level(
                current_input,
                symbol=symbol,
                level_name=level_name,
                fixed_classification_head=False,
            )
            old_prefix_indices, tail_prefix_indices = bootstrap_prefixes
            if _whole_bootstrap_preserves_prefixes(
                whole_entry,
                old_indices=old_prefix_indices,
                tail_indices=tail_prefix_indices,
            ):
                tail_entry = whole_entry
                tail_payload = deepcopy(dict(whole_entry.get("payload") or {}))
                tail_units = [
                    dict(row)
                    for row in tail_payload.get("final_units") or []
                    if isinstance(row, Mapping)
                ]
                stitch_frozen_units = []
                stitch_input_offset = 0
                projection_input = [dict(row) for row in current_input]
                projection_payload = deepcopy(tail_payload)
                projection_units = deepcopy(tail_units)
                predecessor_context_replay = False
                metadata.update(
                    classifier_input_count=len(current_input),
                    classifier_time_range=_tail_time_range(current_input),
                    frozen_input_count=0,
                    frozen_unit_count=0,
                )
                metadata["unstarted_higher_layer_whole_reclassification"] = {
                    "status": "applied",
                    "old_historical_prefix_range": [
                        old_prefix_indices[0], old_prefix_indices[-1]
                    ],
                    "rediscovered_historical_prefix_range": [
                        tail_prefix_indices[0], tail_prefix_indices[-1]
                    ],
                }
        units = [*deepcopy(stitch_frozen_units), *tail_units]

        frozen_output = _refresh_last_frozen_projection_lifecycle(
            old_output,
            frozen_units=stitch_frozen_units,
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
        tail_projection_payload = deepcopy(projection_payload)
        tail_projection_payload["segments"] = [dict(row) for row in projection_input]
        tail_projection_payload["final_units"] = deepcopy(projection_units)
        projection_audit: dict[str, Any] = {}
        tail_output, _tail_projection_units = (
            _project_confirmed_walks_to_next_level_with_snapshot(
                level_payload=tail_projection_payload,
                input_segments=projection_input,
                input_level=level_name,
                output_level=f"L{level_number + 1}",
                projection_audit_sink=projection_audit,
            )
        )
        if _tail_projection_units is not None:
            projected_units = [
                dict(row)
                for row in _tail_projection_units
                if isinstance(row, Mapping)
            ]
            if predecessor_context_replay:
                tail_units = [
                    row for row in projected_units
                    if int(row.get("final_unit_id", -1)) >= len(stitch_frozen_units)
                ]
            else:
                tail_units = projected_units
            units = [*deepcopy(stitch_frozen_units), *tail_units]
        if predecessor_context_replay:
            tail_output = [
                dict(row) for row in tail_output
                if int(row.get("source_final_unit_id", -1))
                >= len(stitch_frozen_units)
            ]
        projection_audit = _materialize_projection_audit_segment_indices(
            projection_audit,
            projection_input,
            level_name=level_name,
        )
        if predecessor_context_replay:
            projection_audit = _tail_projection_audit(
                projection_audit,
                first_tail_unit_id=len(stitch_frozen_units),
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
            frozen_unit_count=len(stitch_frozen_units),
            segment_offset=stitch_input_offset,
            projection_audit=projection_audit,
            frozen_dependency_revalidations=frozen_dependency_revalidations,
        )
        _require_current_walk_audit_coverage(
            fallback["after_audit"],
            units,
            level_name=level_name,
        )
        payload["fallback_repair"] = fallback
        payload["pending_only_incremental"] = dict(metadata)
        payload = _attach_v60_extreme_observation(
            payload,
            current_input,
            level_name=level_name,
        )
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
    if R4F_ENABLED and set(old_entries) - {e["level"] for e in levels}:
        raise RuntimeError("r4f_previous_level_missing")
    report = {
        "schema_version": "same_level_recursive_l0_to_l4_v2",
        "symbol": str(symbol),
        "requested_max_level": target_level,
        **({"output_scope": output_scope} if output_scope is not None else {}),
        "rules": dict(_RECURSIVE_RULES),
        "levels": levels,
        "highest_materialized_level": (
            f"L{len(levels)}" if levels[-1].get("output_segment_count") else levels[-1]["level"]
        ),
    }
    if R4F_ENABLED:
        report["rules"]["classifier"] = RULE_VERSION
    dependency = {
        "mode": PENDING_ONLY_SCOPE,
        "common_window_start": str(common_window_start or ""),
        "levels": metrics,
    }
    # State and delivery builders both normalize their raw L0 boundary input.
    # Give them original indices so neither erases the already-checked roots.
    effective_l0 = _restore_root_input_indices(merged_l0)
    next_state = _build_next_state(
        report,
        effective_l0,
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
        "effective_l0_segments": effective_l0,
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
    manifest_runs_by_level = {
        str(run.get("level") or ""): run
        for run in manifest.get("level_runs") or []
        if isinstance(run, Mapping) and str(run.get("level") or "")
    }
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
        source_audit = (
            (audit_by_level or {}).get(level_name)
            or (
                (manifest_runs_by_level.get(level_name) or {}).get("fallback_after")
                or {}
            )
            or audit
        )
        source_unit_audits_by_id: dict[int, Mapping[str, Any]] = {}
        duplicate_source_audit_ids: set[int] = set()
        if isinstance(source_audit, Mapping):
            for audit_row in source_audit.get("unit_audits") or []:
                if not isinstance(audit_row, Mapping) or audit_row.get("final_unit_id") is None:
                    continue
                try:
                    audit_uid = int(audit_row["final_unit_id"])
                except (TypeError, ValueError):
                    continue
                if audit_uid in source_unit_audits_by_id:
                    duplicate_source_audit_ids.add(audit_uid)
                else:
                    source_unit_audits_by_id[audit_uid] = audit_row
        rows: list[dict[str, Any]] = []
        for unit, proof in zip(units, expected):
            unit_type = str(unit.get("unit_type") or "")
            status = "pass" if unit_type == "walk" else (
                "pending" if unit_type == "boundary_pending" else "excluded"
            )
            unit_id = int(unit.get("final_unit_id"))
            coverage_core: dict[str, Any] = {
                "final_unit_id": unit_id,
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
            witness = unit.get("completion_confirmation_witness")
            is_v70_unit = (
                str(unit.get("completion_evidence") or "") == "earlier_extreme_completed_pair"
                or (
                    isinstance(witness, Mapping)
                    and str(witness.get("confirmation_channel") or "")
                    == "earlier_extreme_completed_pair"
                )
            )
            if is_v70_unit:
                src_audit = (
                    None
                    if unit_id in duplicate_source_audit_ids
                    else source_unit_audits_by_id.get(unit_id)
                )
                v70_audit = (
                    src_audit.get("earlier_extreme_completion_audit")
                    if isinstance(src_audit, Mapping)
                    else None
                )
                if (
                    not isinstance(src_audit, Mapping)
                    or str(src_audit.get("status") or "") != "pass"
                    or int(src_audit.get("start_seg_idx") or 0) != int(unit.get("start_seg_idx") or 0)
                    or int(src_audit.get("end_seg_idx") or 0) != int(unit.get("end_seg_idx") or 0)
                    or not isinstance(v70_audit, Mapping)
                    or v70_audit.get("passed") is not True
                    or v70_audit.get("completion_evidence_matches") is not True
                    or v70_audit.get("completion_confirming_seg_idx_matches") is not True
                    or not isinstance(witness, Mapping)
                    or v70_audit.get("declared_witness") != witness
                    or v70_audit.get("recomputed_witness") != witness
                    or str(unit.get("completion_evidence") or "") != "earlier_extreme_completed_pair"
                    or int(unit.get("completion_confirming_seg_idx") or -1)
                    != int(witness.get("confirmation_effective_seg_idx") or -2)
                ):
                    raise RuntimeError(
                        f"pending_only_baseline_v70_independent_audit_invalid:"
                        f"{lane}:{level_name}:{unit_id}"
                    )
                coverage_core["earlier_extreme_completion_audit"] = deepcopy(dict(v70_audit))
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


@dataclass(frozen=True)
class ValidatedUnpublishedBaselineProof:
    """Process-local authority for one fully audited, unpublished outcome.

    It is intentionally non-serializable authority: persisted checkpoints
    must reconstruct it by rerunning :func:`prepare_unpublished_baseline`.
    No boolean or receipt-shaped mapping can substitute for this object.
    """

    _authority: object
    bundle_identity: int
    state_identity: int
    bundle_revision: str
    state_revision: str
    state_content_revision: str
    input_revision: str
    algorithm_revision: str
    symbol: str
    base_level: str
    mode: str
    scope_binding_revision: str
    formal_baseline_identity_revision: str
    validation: Mapping[str, Any]

    def matches(
        self,
        bundle: Mapping[str, Any],
        state: Mapping[str, Any],
        input_rows: Sequence[Mapping[str, Any]],
        *,
        symbol: str,
        base_level: str,
        algorithm_revision: str,
    ) -> bool:
        from .same_level_recursive import _revision, canonical_input_revision

        return bool(
            self._authority is _UNPUBLISHED_BASELINE_AUTHORITY
            and id(bundle) == self.bundle_identity
            and id(state) == self.state_identity
            and self.bundle_revision == _revision(bundle)
            and self.state_revision == str(state.get("revision") or "")
            and self.state_content_revision == _revision(state)
            and self.input_revision == canonical_input_revision(input_rows)
            and self.algorithm_revision == str(algorithm_revision)
            and self.symbol == str(symbol)
            and self.base_level == str(base_level)
        )


def unpublished_baseline_authorization(
    proof: ValidatedUnpublishedBaselineProof,
) -> dict[str, Any]:
    """Return the non-authoritative state binding for one live proof object."""
    if not isinstance(proof, ValidatedUnpublishedBaselineProof) or (
        proof._authority is not _UNPUBLISHED_BASELINE_AUTHORITY
    ):
        raise RuntimeError("pending_only_unpublished_baseline_proof_invalid")
    return {
        "schema_version": "validated_unpublished_baseline_binding_v1",
        "mode": proof.mode,
        "input_revision": proof.input_revision,
        "state_revision": proof.state_revision,
        "state_content_revision": proof.state_content_revision,
        "bundle_revision": proof.bundle_revision,
        "algorithm_revision": proof.algorithm_revision,
        "scope_binding_revision": proof.scope_binding_revision,
        "formal_baseline_identity_revision": proof.formal_baseline_identity_revision,
    }


def validate_unpublished_bundle_state(
    baseline_bundle: Mapping[str, Any],
    baseline_state: Mapping[str, Any],
    baseline_input_rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    algorithm_revision: str,
    proof: ValidatedUnpublishedBaselineProof,
) -> dict[str, Any]:
    """Require exact object, content, source and algorithm binding."""
    if not isinstance(proof, ValidatedUnpublishedBaselineProof) or not proof.matches(
        baseline_bundle,
        baseline_state,
        baseline_input_rows,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
    ):
        raise RuntimeError("pending_only_unpublished_baseline_proof_invalid")
    return unpublished_baseline_authorization(proof)


def _rebuild_unpublished_independent_audits(
    report: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Re-run the original independent final-walk audit for every real layer."""
    from .final_walk_audit import audit_final_same_level_walks

    audits: dict[str, dict[str, Any]] = {}
    for entry in report.get("levels") or []:
        if not isinstance(entry, Mapping):
            continue
        level_name = str(entry.get("level") or "")
        payload = entry.get("payload")
        if not level_name or not isinstance(payload, Mapping):
            raise RuntimeError("unpublished_baseline_level_payload_missing")
        audit = audit_final_same_level_walks(payload)
        if int(audit.get("fail_count") or 0) != 0:
            raise RuntimeError(
                f"unpublished_baseline_independent_audit_failed:{level_name}"
            )
        audits[level_name] = dict(audit)
    if not audits:
        raise RuntimeError("unpublished_baseline_independent_audit_missing")
    return audits


def prepare_unpublished_baseline(
    outcome: Mapping[str, Any],
    input_rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    algorithm_revision: str,
    mode: str,
    scope_binding: Mapping[str, Any],
    formal_baseline_identity: Mapping[str, Any],
    parent_proof: ValidatedUnpublishedBaselineProof | None = None,
) -> ValidatedUnpublishedBaselineProof:
    """Revalidate a completed in-memory outcome for one frozen append.

    This repeats the full public contract, compact-state/source binding and
    formal/WATCH audit coverage checks. It never creates a publication receipt
    and it cannot authorize a different bundle/state object.
    """
    from .same_level_recursive import (
        _revision,
        canonical_input_revision,
        validate_same_level_state,
    )
    from .same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle

    if str(mode) not in {"cold_full", "rebaseline", "incremental"}:
        raise RuntimeError("unpublished_baseline_mode_invalid")
    if not bool(outcome.get("requires_full_audit")):
        raise RuntimeError("unpublished_baseline_full_audit_required")
    bundle = outcome.get("bundle")
    state = outcome.get("next_state")
    if not isinstance(bundle, Mapping) or not isinstance(state, Mapping):
        raise RuntimeError("unpublished_baseline_outcome_missing")
    if str(outcome.get("algorithm_revision") or algorithm_revision) != str(
        algorithm_revision
    ):
        raise RuntimeError("unpublished_baseline_algorithm_revision_mismatch")
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    if not bool(validation.get("passed")):
        raise RuntimeError(
            "unpublished_baseline_contract_failed:"
            + ";".join(str(value) for value in validation.get("errors") or [])
        )
    state_validation = validate_same_level_state(
        state,
        input_rows,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
        output_scope=(bundle.get("manifest") or {}).get("output_scope"),
    )
    if not bool(state_validation.get("valid")) or bool(
        state_validation.get("append_only")
    ):
        raise RuntimeError(
            "unpublished_baseline_state_invalid:"
            + str(state_validation.get("reason") or "not_exact_input")
        )
    manifest = bundle.get("manifest")
    report = bundle.get("analysis_report")
    if not isinstance(manifest, Mapping) or not isinstance(report, Mapping):
        raise RuntimeError("unpublished_baseline_manifest_or_report_missing")
    input_revision = canonical_input_revision(input_rows)
    if str(manifest.get("input_revision") or "") and str(
        manifest.get("input_revision") or ""
    ) != input_revision:
        raise RuntimeError("unpublished_baseline_input_revision_mismatch")
    if str(manifest.get("algorithm_revision") or "") != str(algorithm_revision):
        raise RuntimeError("unpublished_baseline_manifest_algorithm_mismatch")
    # Re-run the independent classifier audit from every complete source
    # payload. Persisted fail/pass counters are evidence to compare, never the
    # authority used to create a cross-process proof.
    audit_by_level = _rebuild_unpublished_independent_audits(report)
    _validate_migration_unit_proofs(
        bundle,
        report,
        lane="watch",
        audit_by_level=audit_by_level,
    )

    formal_identity = dict(formal_baseline_identity or {})
    formal_identity_revision = _revision(formal_identity)
    if mode == "cold_full":
        if str(formal_identity.get("kind") or "") != "cold_full_no_formal":
            raise RuntimeError("unpublished_cold_baseline_identity_invalid")
        if str(formal_identity.get("baseline_manifest_revision") or ""):
            raise RuntimeError("unpublished_cold_baseline_must_not_claim_formal_history")
    elif mode == "rebaseline":
        diagnostics = outcome.get("diagnostics")
        diagnostics = dict(diagnostics) if isinstance(diagnostics, Mapping) else {}
        rebaseline = diagnostics.get("rule_change_rebaseline")
        rebaseline = dict(rebaseline) if isinstance(rebaseline, Mapping) else {}
        if not (
            str(formal_identity.get("kind") or "") == "rule_change_rebaseline"
            and str(formal_identity.get("baseline_manifest_revision") or "")
            and str(formal_identity.get("receipt_revision") or "")
            and rebaseline.get("enabled") is True
            and rebaseline.get("old_partition_reused") is False
            and rebaseline.get("all_current_source") is True
        ):
            raise RuntimeError("unpublished_rebaseline_identity_invalid")
    else:
        if not isinstance(parent_proof, ValidatedUnpublishedBaselineProof) or (
            parent_proof._authority is not _UNPUBLISHED_BASELINE_AUTHORITY
        ):
            raise RuntimeError("unpublished_incremental_parent_proof_required")
        if not (
            parent_proof.algorithm_revision == str(algorithm_revision)
            and parent_proof.symbol == str(symbol)
            and parent_proof.base_level == str(base_level)
            and parent_proof.formal_baseline_identity_revision
            == formal_identity_revision
        ):
            raise RuntimeError("unpublished_incremental_parent_proof_binding_invalid")
        if str(scope_binding.get("parent_snapshot_identity") or "") == "":
            raise RuntimeError("unpublished_incremental_parent_checkpoint_missing")
        expected_parent_binding = unpublished_baseline_authorization(parent_proof)
        if dict(state.get("unpublished_baseline_binding") or {}) != expected_parent_binding:
            raise RuntimeError("unpublished_incremental_parent_state_binding_invalid")

    proof_validation = {
        "contract": dict(validation),
        "state": dict(state_validation),
        "watch_audit_rebuilt": True,
        "audit_by_level_revision": _revision(audit_by_level),
        "requires_full_audit": True,
    }
    return ValidatedUnpublishedBaselineProof(
        _authority=_UNPUBLISHED_BASELINE_AUTHORITY,
        bundle_identity=id(bundle),
        state_identity=id(state),
        bundle_revision=_revision(bundle),
        state_revision=str(state.get("revision") or ""),
        state_content_revision=_revision(state),
        input_revision=input_revision,
        algorithm_revision=str(algorithm_revision),
        symbol=str(symbol),
        base_level=str(base_level),
        mode=str(mode),
        scope_binding_revision=_revision(dict(scope_binding or {})),
        formal_baseline_identity_revision=formal_identity_revision,
        validation=MappingProxyType(proof_validation),
    )


def _migrate_validated_bundle_state(
    baseline_bundle: Mapping[str, Any],
    *,
    symbol: str,
    base_level: str,
    algorithm_revision: str,
    authorization_field: str,
    authorization_metadata: Mapping[str, Any],
    audit_by_level: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    from .same_level_recursive import _build_next_state, _revision

    report = baseline_bundle.get("analysis_report")
    manifest = baseline_bundle.get("manifest")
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
        audit_by_level=audit_by_level,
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
    state[str(authorization_field)] = dict(authorization_metadata)
    state["migrated_from_manifest_revision"] = str(manifest.get("revision") or "")
    core = {key: value for key, value in state.items() if key != "revision"}
    state["revision"] = _revision(core)
    return state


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
    return _migrate_validated_bundle_state(
        baseline_bundle,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
        authorization_field="frozen_baseline_proof",
        authorization_metadata=proof,
    )


def migrate_unpublished_bundle_state(
    baseline_bundle: Mapping[str, Any],
    baseline_state: Mapping[str, Any],
    baseline_input_rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    algorithm_revision: str,
    proof: ValidatedUnpublishedBaselineProof,
) -> dict[str, Any]:
    """Create pending state from a strictly process-local unpublished proof."""
    from .l0_whole_priority import RULE_VERSION

    authorization = validate_unpublished_bundle_state(
        baseline_bundle,
        baseline_state,
        baseline_input_rows,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
        proof=proof,
    )
    audit_by_level = _rebuild_unpublished_independent_audits(
        baseline_bundle.get("analysis_report") or {}
    )
    report = baseline_bundle.get("analysis_report")
    manifest = baseline_bundle.get("manifest")
    if not isinstance(report, Mapping) or not report.get("levels"):
        raise RuntimeError("pending_only_baseline_analysis_report_missing")
    if str((report.get("rules") or {}).get("analysis_chain") or "") != ANALYSIS_CHAIN:
        raise RuntimeError("pending_only_single_chain_bundle_required")
    if any(
        str((entry.get("payload") or {}).get("rule_version") or "") != RULE_VERSION
        for entry in report.get("levels") or []
        if isinstance(entry, Mapping)
    ):
        raise RuntimeError("pending_only_single_chain_rule_version_required")
    if not isinstance(manifest, Mapping) or not str(manifest.get("revision") or ""):
        raise RuntimeError("pending_only_baseline_manifest_missing")
    return _migrate_validated_bundle_state(
        baseline_bundle,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
        authorization_field="unpublished_baseline_binding",
        authorization_metadata=authorization,
        audit_by_level=audit_by_level,
    )


__all__ = [
    "PENDING_ONLY_POLICY",
    "PENDING_ONLY_SCOPE",
    "classify_frozen_pending_only",
    "configured_pending_only_enabled",
    "ValidatedUnpublishedBaselineProof",
    "migrate_unpublished_bundle_state",
    "migrate_successful_bundle_state",
    "pending_only_enabled",
    "prepare_unpublished_baseline",
    "unpublished_baseline_authorization",
    "validate_unpublished_bundle_state",
]
