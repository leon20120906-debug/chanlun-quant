"""Audit structural-neighbour freezes without changing the classifier.

The report is intentionally post-hoc: authoritative units and repair events
are read first, hypothetical boundary moves are evaluated on those snapshots,
and an optional manual export is associated only after candidate enumeration.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))


TRACE_SCHEMA_VERSION = "l0_structural_neighbor_freeze_audit_v1"
DIAGNOSTIC_RULE_VERSION = "structural_neighbor_freeze_posthoc_v1"
GATE_ORDER = (
    "internal_pair",
    "outer_continuity",
    "current_pair_confirmed",
    "outer_confirmed",
    "pair_protection",
    "new_odd_min",
    "left_legal",
    "right_legal",
    "left_structure",
    "right_structure",
    "left_confirmation",
    "right_confirmation",
    "direction_alternation",
    "favorable_gain_positive",
)


def _range_value(value: Any) -> list[int] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        start, end = int(value[0]), int(value[1])
    except (TypeError, ValueError):
        return None
    if end < start:
        return None
    return [start, end]


def _ranges_value(value: Any) -> list[list[int]]:
    one = _range_value(value)
    if one is not None:
        return [one]
    if not isinstance(value, (list, tuple)):
        return []
    return [item for raw in value if (item := _range_value(raw)) is not None]


def _event_ranges(event: Mapping[str, Any], names: Sequence[str]) -> list[list[int]]:
    for name in names:
        if name in event:
            ranges = _ranges_value(event.get(name))
            if ranges:
                return ranges
    return []


def _event_type(event: Mapping[str, Any]) -> str:
    return str(event.get("repair_type", event.get("event_type", "")) or "")


def _extract_l0_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    levels = payload.get("levels")
    if isinstance(levels, list):
        for entry in levels:
            if isinstance(entry, Mapping) and str(entry.get("level") or "") == "L0":
                nested = entry.get("payload")
                if isinstance(nested, Mapping):
                    return nested
    return payload


def _extract_inputs(
    authoritative_payload: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    payload = _extract_l0_payload(authoritative_payload)
    raw_segments = payload.get("segments")
    if raw_segments is None:
        raw_segments = payload.get("l0")
    raw_units = payload.get("final_units")
    if raw_units is None:
        raw_units = payload.get("units")
    if raw_units is None:
        raw_units = authoritative_payload.get("algorithm_ranges")
    if not isinstance(raw_segments, list):
        raise ValueError("authoritative payload lacks L0 segments")
    if not isinstance(raw_units, list):
        raise ValueError("authoritative payload lacks final_units/units")
    raw_events: list[dict[str, Any]] | None = None
    event_container = ""
    empty_container: tuple[str, list[dict[str, Any]]] | None = None
    event_containers: list[tuple[str, Any]] = [
        ("repair_events", payload.get("repair_events")),
        ("final_assembly_repairs", payload.get("final_assembly_repairs")),
    ]
    fallback = payload.get("fallback_repair")
    nested = fallback.get("repairs") if isinstance(fallback, Mapping) else None
    event_containers.append(("repairs", nested))
    event_containers.append(("repair_events", authoritative_payload.get("repair_events")))
    for container_name, container in event_containers:
        if not isinstance(container, list):
            continue
        filtered = [dict(row) for row in container if isinstance(row, Mapping)]
        if filtered:
            raw_events = filtered
            event_container = container_name
            break
        # Keep an explicitly supplied empty container as a valid result when
        # no later container provides any usable event rows.
        if empty_container is None:
            empty_container = (container_name, filtered)
    if raw_events is None and empty_container is not None:
        event_container, raw_events = empty_container
    if raw_events is None:
        raise ValueError("repair_events_missing")
    segments = [dict(row) for row in raw_segments if isinstance(row, Mapping)]
    units = [dict(row) for row in raw_units if isinstance(row, Mapping)]
    events = []
    for row in raw_events:
        row = dict(row)
        row.setdefault("event_container", event_container)
        events.append(row)
    return units, segments, events


def _normalize_segments(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    result: list[dict[str, Any]] = []
    by_idx: dict[int, dict[str, Any]] = {}
    for raw in rows:
        value = raw.get("idx", raw.get("global_idx", raw.get("local_idx")))
        try:
            idx = int(value)
        except (TypeError, ValueError):
            continue
        if idx in by_idx:
            raise ValueError(f"duplicate L0 segment index {idx}")
        row = dict(raw)
        row["idx"] = idx
        direction = str(row.get("dir", row.get("direction", "")) or "").strip().lower()
        if direction in {"up", "down"}:
            row["dir"] = direction
        else:
            try:
                row["dir"] = "up" if float(row["p2"]) >= float(row["p1"]) else "down"
            except (KeyError, TypeError, ValueError):
                row["dir"] = ""
        result.append(row)
        by_idx[idx] = row
    result.sort(key=lambda row: int(row["idx"]))
    if not result:
        raise ValueError("L0 source segments are empty or have no indices")
    return result, by_idx


def _unit_bounds(unit: Mapping[str, Any]) -> tuple[int, int] | None:
    try:
        start = int(unit.get("start_seg_idx", unit.get("global_start")))
        end = int(unit.get("end_seg_idx", unit.get("global_end")))
    except (TypeError, ValueError):
        return None
    return None if end < start else (start, end)


def _normalize_units(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for position, raw in enumerate(rows):
        unit = dict(raw)
        bounds = _unit_bounds(unit)
        if bounds is not None:
            unit.setdefault("start_seg_idx", bounds[0])
            unit.setdefault("end_seg_idx", bounds[1])
        if "segment_indices" not in unit and isinstance(unit.get("global_indices"), (list, tuple)):
            try:
                unit["segment_indices"] = [int(value) for value in unit["global_indices"]]
            except (TypeError, ValueError):
                pass
        direction = str(unit.get("direction", unit.get("dir", "")) or "").strip().lower()
        if direction in {"up", "down"}:
            unit["direction"] = direction
        unit["_trace_position"] = int(position)
        result.append(unit)
    if not result:
        raise ValueError("final units are empty")
    return result


def _provenance(unit: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in unit.items():
        name = str(key)
        if value is None:
            continue
        if (
            name in {
                "source_layer", "fallback_repair_rule", "repair_rule", "partition_profile",
                "partition_endpoint_status", "source_final_unit_ids", "source_final_unit_labels",
                "source_stage1_trend_ids", "source_ranges", "source_range", "root_range",
                "fallback_structural_family_ids", "fallback_structural_outer_range",
                "connector_global_indices", "connector_segment_indices", "leave_global_indices",
                "leave_segment_indices", "connector_range", "leave_range",
            }
            or name.startswith("source_")
            or name.startswith("fallback_")
            or name.endswith("_range")
            or name.endswith("_ranges")
        ):
            result[name] = value
    return result


def _descriptor(unit: Mapping[str, Any] | None, position: int | None) -> dict[str, Any] | None:
    if unit is None:
        return None
    bounds = _unit_bounds(unit)
    result: dict[str, Any] = {
        "position": None if position is None else int(position),
        "range": None if bounds is None else [bounds[0], bounds[1]],
    }
    if bounds is not None:
        result["length"] = int(bounds[1] - bounds[0] + 1)
    if unit.get("unit_type") is not None:
        result["unit_type"] = str(unit.get("unit_type") or "")
    direction = str(unit.get("direction", unit.get("dir", "")) or "").strip().lower()
    if direction in {"up", "down"}:
        result["direction"] = direction
    details = _provenance(unit)
    if details:
        result["provenance"] = details
        result.update(details)
    return result


def _normalize_strict_indices(unit: Mapping[str, Any], strict_indices: Any) -> list[int] | None:
    normalized = dict(unit)
    bounds = _unit_bounds(normalized)
    if bounds is not None:
        normalized.setdefault("start_seg_idx", bounds[0])
        normalized.setdefault("end_seg_idx", bounds[1])
    try:
        values = strict_indices(normalized)
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    if values is None:
        return None
    return [int(value) for value in values]


def _protection_reasons(unit: Mapping[str, Any], family_key: Any) -> list[str]:
    reasons: list[str] = []
    unit_type = str(unit.get("unit_type") or "").strip().lower()
    if unit_type in {"pending", "boundary_pending", "residual", "singleton", "connector", "leave"}:
        reasons.append(f"unit_type:{unit_type}")
    bounds = _unit_bounds(unit)
    if bounds is not None and bounds[0] == bounds[1]:
        reasons.append("singleton_range")
    for field in (
        "frozen", "is_frozen", "boundary_frozen", "endpoint_frozen", "repair_frozen",
        "blocked", "structure_blocked", "walk_structure_blocked", "recursive_projection_blocked",
        "protected", "refinement_protected", "pending", "is_pending", "boundary_pending",
        "single_segment_turn", "ggdd_single_segment_turn", "endpoint_single_segment_turn",
    ):
        if bool(unit.get(field)):
            reasons.append(f"explicit:{field}")
    for field in (
        "connector_global_indices", "connector_segment_indices", "connector_range",
        "leave_global_indices", "leave_segment_indices", "leave_range",
        "connector_protected", "leave_protected", "center_connector_protected",
    ):
        if unit.get(field) not in (None, False, "", [], (), {}):
            reasons.append(f"explicit:{field}")
    source_layer = str(unit.get("source_layer") or "").strip().lower()
    if source_layer == "fallback_structural_a_b_split":
        reasons.append("source_layer:fallback_structural_a_b_split")
    elif any(token in source_layer for token in ("connector", "leave", "pending", "singleton", "blocked")):
        reasons.append(f"source_layer:{source_layer}")
    try:
        family = family_key(unit)
    except (KeyError, TypeError, ValueError, IndexError):
        family = ()
    if family:
        reasons.append("structural_family:" + ":".join(str(value) for value in family))
    return list(dict.fromkeys(reasons))


def _confirmation(
    unit: Mapping[str, Any] | None,
    *,
    source_by_idx: Mapping[int, Mapping[str, Any]],
    strict_indices: Any,
    assessor: Any,
) -> dict[str, Any]:
    if unit is None:
        return {"status": "unavailable", "reason": "unit_missing"}
    if str(unit.get("unit_type") or "").strip().lower() != "walk":
        return {"status": "reject", "reason": "unit_not_walk"}
    indices = _normalize_strict_indices(unit, strict_indices)
    if indices is None:
        return {"status": "unavailable", "reason": "unit_segment_indices_unavailable"}
    missing = [idx for idx in indices if idx not in source_by_idx]
    if missing:
        return {"status": "unavailable", "reason": "source_rows_missing", "missing_indices": missing}
    normalized = dict(unit)
    normalized["segment_indices"] = list(indices)
    try:
        result = dict(
            assessor(
                normalized,
                [source_by_idx[idx] for idx in indices],
                direct_suffix_pending=bool(unit.get("direct_suffix_pending")),
            )
        )
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        return {"status": "unavailable", "reason": f"confirmation_error:{type(exc).__name__}"}
    result["status"] = "pass" if bool(result.get("confirmed")) else "reject"
    if result["status"] == "reject":
        result.setdefault("reason", "formal_confirmation_failed")
    return result


def _set_gate(candidate: dict[str, Any], name: str, status: str, reason: str | None = None) -> bool:
    row = next(item for item in candidate["gates"] if item["gate"] == name)
    row["status"] = str(status)
    if reason:
        row["reason"] = str(reason)
    candidate["gate_statuses"][name] = str(status)
    candidate["evaluated_gates"].append(name)
    if status != "pass":
        candidate["first_rejection_gate"] = name
        return False
    return True


def _range_intersects(left: Sequence[int], right: Sequence[int]) -> bool:
    return max(int(left[0]), int(right[0])) <= min(int(left[1]), int(right[1]))


def _snapshot_units(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(row) for row in value if isinstance(row, Mapping)]


def _snapshot_outer(value: Any) -> dict[str, dict[str, Any] | None]:
    if not isinstance(value, Mapping):
        return {"left": None, "right": None}
    return {
        side: dict(value[side]) if isinstance(value.get(side), Mapping) else None
        for side in ("left", "right")
    }


def _unit_signature(unit: Mapping[str, Any]) -> tuple[tuple[int, int], tuple[int, ...]] | None:
    bounds = _unit_bounds(unit)
    raw_indices = unit.get("segment_indices")
    if bounds is None or not isinstance(raw_indices, (list, tuple)):
        return None
    try:
        indices = tuple(int(value) for value in raw_indices)
    except (TypeError, ValueError):
        return None
    if not indices:
        return None
    return bounds, indices


def _pre_freeze_mapping(
    event: Mapping[str, Any],
    *,
    selected_ranges: Sequence[Sequence[int]],
    selected_blocks_pre_freeze: Sequence[Mapping[str, Any]],
    selected_units_snapshot: Sequence[Mapping[str, Any]],
) -> tuple[str, str | None, list[dict[str, Any]]]:
    """Validate the event-owned pre/post selected-block correspondence."""
    if "frozen_created_here" not in event:
        return "unavailable", "frozen_created_here_missing", []
    if event.get("frozen_created_here") is not True:
        return (
            "unavailable",
            "frozen_created_here_invalid"
            if not isinstance(event.get("frozen_created_here"), bool)
            else "frozen_created_here_false",
            [],
        )
    event_id = str(event.get("repair_event_id") or "").strip()
    if not event_id:
        return "unavailable", "repair_event_id_missing", []
    if not selected_blocks_pre_freeze:
        return "unavailable", "selected_blocks_pre_freeze_missing", []
    if not selected_units_snapshot:
        return "unavailable", "selected_units_snapshot_missing", []
    if any(str(row.get("repair_event_id") or "").strip() != event_id for row in selected_blocks_pre_freeze):
        return "unavailable", "event_id_mismatch", []
    if any(str(row.get("created_by_repair_event_id") or "").strip() != event_id for row in selected_units_snapshot):
        return "unavailable", "event_id_mismatch", []
    if any(row.get("frozen") is not True for row in selected_units_snapshot):
        return "unavailable", "selected_units_snapshot_freeze_mapping_missing", []
    pre_signatures = [_unit_signature(row) for row in selected_blocks_pre_freeze]
    post_signatures = [_unit_signature(row) for row in selected_units_snapshot]
    if any(signature is None for signature in [*pre_signatures, *post_signatures]):
        return "unavailable", "selected_block_mapping_invalid", []
    if len(set(pre_signatures)) != len(pre_signatures):
        return "unavailable", "selected_block_mapping_duplicate_pre", []
    if len(set(post_signatures)) != len(post_signatures):
        return "unavailable", "selected_block_mapping_duplicate_post", []
    if len(pre_signatures) != len(post_signatures):
        return "unavailable", "selected_block_mapping_count_mismatch", []
    expected_ranges = [tuple(int(value) for value in row) for row in selected_ranges]
    pre_ranges = [tuple(_unit_bounds(row) or ()) for row in selected_blocks_pre_freeze]
    post_ranges = [tuple(_unit_bounds(row) or ()) for row in selected_units_snapshot]
    if len(selected_ranges) != len(pre_signatures) or pre_ranges != expected_ranges or post_ranges != expected_ranges:
        return "unavailable", "selected_block_mapping_ranges_mismatch", []
    if pre_signatures != post_signatures:
        return "unavailable", "selected_block_mapping_order_mismatch", []
    if set(pre_signatures) != set(post_signatures):
        return "unavailable", "selected_block_mapping_set_mismatch", []
    post_by_signature: dict[tuple[tuple[int, int], tuple[int, ...]], dict[str, Any]] = {}
    for row, signature in zip(selected_units_snapshot, post_signatures):
        assert signature is not None
        if signature in post_by_signature:
            return "unavailable", "selected_block_mapping_duplicate", []
        post_by_signature[signature] = dict(row)
    mapped: list[dict[str, Any]] = []
    for signature in pre_signatures:
        assert signature is not None
        post = post_by_signature.get(signature)
        if post is None:
            return "unavailable", "selected_block_mapping_mismatch", []
        mapped.append(post)
    return "available", None, mapped


def _protection_details(
    unit: Mapping[str, Any] | None,
    *,
    family_key: Any,
    repair_event_id: str | None = None,
    own_event_freeze_is_ignorable: bool = False,
) -> dict[str, list[str]]:
    if unit is None:
        return {"raw": [], "effective": [], "ignored": []}
    raw = _protection_reasons(unit, family_key)
    ignored: list[str] = []
    if (
        own_event_freeze_is_ignorable
        and repair_event_id
        and str(unit.get("created_by_repair_event_id") or "").strip() == str(repair_event_id)
        and unit.get("frozen") is True
        and "explicit:frozen" in raw
    ):
        ignored.append("explicit:frozen")
    return {
        "raw": raw,
        "effective": [reason for reason in raw if reason not in ignored],
        "ignored": ignored,
    }


def _event_audit_row(
    event: Mapping[str, Any],
    *,
    event_index: int,
) -> dict[str, Any]:
    source_ranges = _event_ranges(event, ("source_ranges", "source_range", "original_ranges", "original_range", "window_range"))
    selected_ranges = _event_ranges(event, ("replacement_ranges", "replacement_range", "selected_ranges", "selected_range"))
    source_snapshot = _snapshot_units(event.get("source_units_snapshot"))
    selected_blocks_pre_freeze = _snapshot_units(event.get("selected_blocks_pre_freeze"))
    selected_snapshot = _snapshot_units(event.get("selected_units_snapshot"))
    outer_snapshot = _snapshot_outer(event.get("outer_units_snapshot"))
    selected_set = {tuple(row) for row in selected_ranges}
    selected_snapshot_ranges = {
        tuple(bounds)
        for unit in selected_snapshot
        if (bounds := _unit_bounds(unit)) is not None
    }
    event_selected_ranges_present = bool(selected_ranges) and selected_set.issubset(selected_snapshot_ranges)
    source_id = event.get("source_final_unit_id")
    frozen_created_here: bool | None
    frozen_evidence: str
    if "frozen_created_here" in event:
        raw_frozen = event.get("frozen_created_here")
        if isinstance(raw_frozen, bool):
            frozen_created_here = raw_frozen
            matching_units = [
                unit
                for unit in selected_snapshot
                if (bounds := _unit_bounds(unit)) is not None
                and tuple(bounds) in selected_set
            ]
            owned_and_frozen = bool(matching_units) and len(matching_units) == len(selected_ranges) and all(
                unit.get("frozen") is True
                and str(unit.get("source_layer") or "") == "fallback_structural_neighbor_repartition"
                and (
                    source_id is None
                    or int(source_id) in {int(value) for value in unit.get("source_final_unit_ids") or []}
                )
                for unit in matching_units
            )
            frozen_evidence = (
                "replacement_units_explicitly_frozen_and_owned"
                if raw_frozen and owned_and_frozen
                else "explicit_event_field"
            )
        else:
            frozen_created_here = None
            frozen_evidence = "explicit_event_boolean_invalid"
    else:
        frozen_created_here = None
        frozen_evidence = "explicit_event_boolean_missing"
    frozen_status = (
        "proven"
        if frozen_created_here is True
        else "proven_false"
        if frozen_created_here is False
        else "not_proven"
    )
    pre_freeze_snapshot_status, pre_freeze_snapshot_reason, _ = _pre_freeze_mapping(
        event,
        selected_ranges=selected_ranges,
        selected_blocks_pre_freeze=selected_blocks_pre_freeze,
        selected_units_snapshot=selected_snapshot,
    )
    return {
        "event_index": int(event_index),
        "repair_type": _event_type(event),
        "source_window_ranges": source_ranges,
        "selected_ranges": selected_ranges,
        "source_units_snapshot": source_snapshot,
        "outer_units_snapshot": outer_snapshot,
        "selected_blocks_pre_freeze": selected_blocks_pre_freeze,
        "selected_units_snapshot": selected_snapshot,
        "event_selected_ranges_present": bool(event_selected_ranges_present),
        # Kept as a compatibility field, but it is derived only from the
        # event-time selected snapshot.  It never consults final_units.
        "final_replacement_ranges_present": bool(event_selected_ranges_present),
        "frozen_created_here": frozen_created_here,
        "frozen_created_here_status": frozen_status,
        "frozen_created_here_evidence": frozen_evidence,
        "pre_freeze_snapshot_status": pre_freeze_snapshot_status,
        "pre_freeze_snapshot_reason": pre_freeze_snapshot_reason,
        "event": {str(key): value for key, value in event.items() if value is not None},
    }


def _unavailable_selected_pair_candidate(
    *,
    event_index: int,
    selected_boundary: int,
    selected_pair_ranges: Sequence[Sequence[int]],
    delta: int,
    unavailable_reason: str = "event_time_selected_pair_unavailable",
) -> dict[str, Any]:
    """Keep a selected boundary visible when later repairs replaced its units."""
    new_boundary = int(selected_boundary) + int(delta)
    left_range = [int(selected_pair_ranges[0][0]), int(new_boundary)]
    right_range = [int(new_boundary + 1), int(selected_pair_ranges[1][1])]
    left_length = int(left_range[1] - left_range[0] + 1)
    right_length = int(right_range[1] - right_range[0] + 1)
    candidate: dict[str, Any] = {
        "event_index": int(event_index),
        "pair_positions": None,
        "selected_inner_boundary": int(selected_boundary),
        "selected_pair_ranges": [list(selected_pair_ranges[0]), list(selected_pair_ranges[1])],
        "left_unit": None,
        "right_unit": None,
        "outer_units": {"left": None, "right": None},
        "current_boundary": int(selected_boundary),
        "delta": int(delta),
        "new_boundary": int(new_boundary),
        "new_ranges": {"left": left_range, "right": right_range},
        "new_lengths": {"left": left_length, "right": right_length},
        "protection_reason": None,
        "gates": [{"gate": name, "status": "not_evaluated"} for name in GATE_ORDER],
        "gate_statuses": {name: "not_evaluated" for name in GATE_ORDER},
        "evaluated_gates": [],
        "first_rejection_gate": "internal_pair",
        "unavailable_reason": str(unavailable_reason),
    }
    _set_gate(candidate, "internal_pair", "unavailable", candidate["unavailable_reason"])
    return candidate


def _evaluate_pair_candidate(
    *,
    event_index: int,
    left_position: int,
    right_position: int,
    delta: int,
    units: Sequence[Mapping[str, Any]],
    protection_units: Sequence[Mapping[str, Any]] | None = None,
    outer_units: Mapping[str, Mapping[str, Any] | None] | None = None,
    protection_outer_units: Mapping[str, Mapping[str, Any] | None] | None = None,
    repair_event_id: str | None = None,
    source_by_idx: Mapping[int, Mapping[str, Any]],
    source_indices: Sequence[int],
    strict_indices: Any,
    family_key: Any,
    assessor: Any,
    legal_candidate: Any,
    structure_violations: Any,
    favorable_move: Any,
    epsilon: float,
) -> dict[str, Any]:
    left = units[left_position]
    right = units[right_position]
    # A structural rescue event can emit many selected blocks.  For an
    # internal selected pair, its real event-time outer context is the
    # immediately adjacent selected blocks.  The event's external snapshots
    # are used only when the pair touches the rescue-window edge.
    outer_left = (
        units[left_position - 1]
        if left_position > 0
        else outer_units.get("left")
        if outer_units is not None
        else None
    )
    outer_right = (
        units[right_position + 1]
        if right_position + 1 < len(units)
        else outer_units.get("right")
        if outer_units is not None
        else None
    )
    left_bounds, right_bounds = _unit_bounds(left), _unit_bounds(right)
    outer_left_bounds = _unit_bounds(outer_left) if outer_left is not None else None
    outer_right_bounds = _unit_bounds(outer_right) if outer_right is not None else None
    current_boundary = None if left_bounds is None else int(left_bounds[1])
    new_boundary = None if current_boundary is None else int(current_boundary + delta)
    new_lengths = {"left": None, "right": None}
    new_ranges = {"left": None, "right": None}
    if left_bounds is not None and right_bounds is not None and new_boundary is not None:
        new_lengths = {
            "left": int(new_boundary - left_bounds[0] + 1),
            "right": int(right_bounds[1] - new_boundary),
        }
        new_ranges = {
            "left": [int(left_bounds[0]), int(new_boundary)],
            "right": [int(new_boundary + 1), int(right_bounds[1])],
        }
    # Candidate shape/confirmation is evaluated on the pre-freeze blocks,
    # while protection is read from the raw post-rebuild snapshots.  Only an
    # explicit frozen bit owned by this exact repair event is projected out;
    # all other selected-unit and external-outer protections remain active.
    def selected_protection(position: int, fallback: Mapping[str, Any]) -> dict[str, list[str]]:
        raw = (
            protection_units[position]
            if protection_units is not None and 0 <= int(position) < len(protection_units)
            else fallback
        )
        return _protection_details(
            raw,
            family_key=family_key,
            repair_event_id=repair_event_id,
            own_event_freeze_is_ignorable=protection_units is not None,
        )

    def outer_protection(side: str, fallback: Mapping[str, Any] | None) -> dict[str, list[str]]:
        raw = (
            protection_outer_units.get(side)
            if protection_outer_units is not None
            else fallback
        )
        return _protection_details(
            raw,
            family_key=family_key,
            repair_event_id=repair_event_id,
            own_event_freeze_is_ignorable=False,
        )

    left_details = selected_protection(left_position, left)
    right_details = selected_protection(right_position, right)
    outer_left_details = (
        selected_protection(left_position - 1, outer_left)
        if left_position > 0 and protection_units is not None
        else outer_protection("left", outer_left)
    )
    outer_right_details = (
        selected_protection(right_position + 1, outer_right)
        if right_position + 1 < len(units) and protection_units is not None
        else outer_protection("right", outer_right)
    )
    left_protection = left_details["effective"]
    right_protection = right_details["effective"]
    outer_left_protection = outer_left_details["effective"]
    outer_right_protection = outer_right_details["effective"]
    raw_protection_reasons = {
        "left": left_details["raw"],
        "right": right_details["raw"],
        "outer_left": outer_left_details["raw"],
        "outer_right": outer_right_details["raw"],
    }
    effective_pre_freeze_protection_reasons = {
        "left": left_details["effective"],
        "right": right_details["effective"],
        "outer_left": outer_left_details["effective"],
        "outer_right": outer_right_details["effective"],
    }
    ignored_for_pre_freeze = {
        "left": left_details["ignored"],
        "right": right_details["ignored"],
        "outer_left": outer_left_details["ignored"],
        "outer_right": outer_right_details["ignored"],
    }
    protection = list(
        dict.fromkeys(
            left_protection
            + right_protection
            + outer_left_protection
            + outer_right_protection
        )
    )
    candidate: dict[str, Any] = {
        "event_index": int(event_index),
        "pair_positions": [int(left_position), int(right_position)],
        "left_unit": _descriptor(left, left_position),
        "right_unit": _descriptor(right, right_position),
        "outer_units": {
            "left": _descriptor(outer_left, left_position - 1 if outer_left is not None else None),
            "right": _descriptor(outer_right, right_position + 1 if outer_right is not None else None),
        },
        "current_boundary": current_boundary,
        "delta": int(delta),
        "new_boundary": new_boundary,
        "new_ranges": new_ranges,
        "new_lengths": new_lengths,
        "protection_reason": protection or None,
        "raw_protection_reasons": raw_protection_reasons,
        "effective_pre_freeze_protection_reasons": effective_pre_freeze_protection_reasons,
        "ignored_for_pre_freeze": ignored_for_pre_freeze,
        "pair_protection": {
            "left": left_protection,
            "right": right_protection,
            "outer_left": outer_left_protection,
            "outer_right": outer_right_protection,
            "reasons": protection,
        },
        "gates": [{"gate": name, "status": "not_evaluated"} for name in GATE_ORDER],
        "gate_statuses": {name: "not_evaluated" for name in GATE_ORDER},
        "evaluated_gates": [],
        "first_rejection_gate": None,
    }
    pair_continuous = bool(
        left_bounds is not None
        and right_bounds is not None
        and left_bounds[1] + 1 == right_bounds[0]
    )
    if not _set_gate(
        candidate,
        "internal_pair",
        "pass"
        if pair_continuous and outer_left is not None and outer_right is not None
        else "unavailable"
        if pair_continuous
        else "reject",
        None
        if pair_continuous and outer_left is not None and outer_right is not None
        else "pair_has_no_two_outer_units"
        if pair_continuous
        else "pair_ranges_not_contiguous",
    ):
        return candidate
    outer_continuous = bool(
        left_bounds is not None and right_bounds is not None
        and outer_left_bounds is not None and outer_right_bounds is not None
        and outer_left_bounds[1] + 1 == left_bounds[0]
        and right_bounds[1] + 1 == outer_right_bounds[0]
    )
    if not _set_gate(candidate, "outer_continuity", "pass" if outer_continuous else "reject", None if outer_continuous else "outer_ranges_not_contiguous"):
        return candidate
    current_pair_confirmation = {
        "left": _confirmation(left, source_by_idx=source_by_idx, strict_indices=strict_indices, assessor=assessor),
        "right": _confirmation(right, source_by_idx=source_by_idx, strict_indices=strict_indices, assessor=assessor),
    }
    candidate["current_pair_confirmation"] = current_pair_confirmation
    current_statuses = [
        str(current_pair_confirmation[side].get("status") or "unavailable")
        for side in ("left", "right")
    ]
    current_pair_status = (
        "pass"
        if all(status == "pass" for status in current_statuses)
        else "unavailable"
        if "unavailable" in current_statuses
        else "reject"
    )
    if not _set_gate(
        candidate,
        "current_pair_confirmed",
        current_pair_status,
        None if current_pair_status == "pass" else "current_pair_confirmation_failed",
    ):
        return candidate
    outer_confirmations = {
        "left": _confirmation(outer_left, source_by_idx=source_by_idx, strict_indices=strict_indices, assessor=assessor),
        "right": _confirmation(outer_right, source_by_idx=source_by_idx, strict_indices=strict_indices, assessor=assessor),
    }
    candidate["outer_confirmation"] = outer_confirmations
    statuses = [str(row.get("status") or "unavailable") for row in outer_confirmations.values()]
    outer_status = "pass" if all(row == "pass" for row in statuses) else "unavailable" if "unavailable" in statuses else "reject"
    if not _set_gate(candidate, "outer_confirmed", outer_status, None if outer_status == "pass" else "outer_confirmation_failed"):
        return candidate
    if not _set_gate(candidate, "pair_protection", "reject" if protection else "pass", ";".join(protection) if protection else None):
        return candidate
    odd_min = all(isinstance(value, int) and value >= 3 and value % 2 == 1 for value in new_lengths.values())
    if not _set_gate(candidate, "new_odd_min", "pass" if odd_min else "reject", None if odd_min else "new_blocks_must_be_odd_and_at_least_3"):
        return candidate

    def make_legal(start: int | None, length: int) -> tuple[dict[str, Any] | None, str]:
        if start is None:
            return None, "candidate_start_unavailable"
        required = list(range(int(start), int(start) + int(length)))
        if not all(index in source_by_idx for index in required):
            return None, "candidate_source_rows_not_contiguous"
        try:
            offset = list(source_indices).index(int(start))
            result = legal_candidate(
                {"center_id": -1, "parent_trend_id": -1},
                list(source_indices),
                source_by_idx,
                int(offset),
                int(length),
            )
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            return None, f"candidate_error:{type(exc).__name__}"
        if result is None:
            return None, "production_legal_candidate_rejected"
        row = dict(result)
        row["unit_type"] = "walk"
        row["direction"] = str(row.get("direction") or "").strip().lower()
        return row, ""

    left_candidate, left_reason = make_legal(
        None if left_bounds is None else left_bounds[0], int(new_lengths["left"])
    )
    if not _set_gate(candidate, "left_legal", "pass" if left_candidate is not None else "reject", left_reason or None):
        return candidate
    right_candidate, right_reason = make_legal(
        None if new_boundary is None else new_boundary + 1, int(new_lengths["right"])
    )
    if not _set_gate(candidate, "right_legal", "pass" if right_candidate is not None else "reject", right_reason or None):
        return candidate
    candidate["new_candidate_ranges"] = {
        "left": [int(left_candidate["start_seg_idx"]), int(left_candidate["end_seg_idx"])],
        "right": [int(right_candidate["start_seg_idx"]), int(right_candidate["end_seg_idx"])],
    }
    # Favorable movement is independent evidence and is collected before the
    # structure gate, so a positive-gain candidate rejected for a hard center
    # overlap remains visible as such.
    try:
        old_left_indices = _normalize_strict_indices(left, strict_indices)
        old_right_indices = _normalize_strict_indices(right, strict_indices)
        if old_left_indices is None or old_right_indices is None:
            raise ValueError("old_pair_indices_unavailable")
        old_left = {"start_seg_idx": old_left_indices[0], "end_seg_idx": old_left_indices[-1], "direction": str(left.get("direction", left.get("dir", "")) or "").lower()}
        old_right = {"start_seg_idx": old_right_indices[0], "end_seg_idx": old_right_indices[-1], "direction": str(right.get("direction", right.get("dir", "")) or "").lower()}
        old_left_move = float(favorable_move(old_left, source_by_idx))
        old_right_move = float(favorable_move(old_right, source_by_idx))
        new_left_move = float(favorable_move(left_candidate, source_by_idx))
        new_right_move = float(favorable_move(right_candidate, source_by_idx))
        gain = float(new_left_move + new_right_move - old_left_move - old_right_move)
        values = (old_left_move, old_right_move, new_left_move, new_right_move, gain)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("non_finite_favorable_move")
        candidate["favorable_move"] = {
            "old_left": old_left_move, "old_right": old_right_move,
            "new_left": new_left_move, "new_right": new_right_move, "gain": gain,
        }
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        candidate["favorable_move"] = {"status": "unavailable", "reason": str(exc)}

    def structure(row: Mapping[str, Any]) -> tuple[list[str] | None, str | None]:
        try:
            return [str(value) for value in structure_violations(row.get("segment_indices") or [], source_by_idx)], None
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            return None, f"structure_error:{type(exc).__name__}"

    left_violations, left_structure_reason = structure(left_candidate)
    candidate["left_structure_violations"] = left_violations
    if not _set_gate(candidate, "left_structure", "pass" if left_violations == [] else "reject" if left_violations is not None else "unavailable", left_structure_reason if left_violations is None else ";".join(left_violations) if left_violations else None):
        return candidate
    right_violations, right_structure_reason = structure(right_candidate)
    candidate["right_structure_violations"] = right_violations
    if not _set_gate(candidate, "right_structure", "pass" if right_violations == [] else "reject" if right_violations is not None else "unavailable", right_structure_reason if right_violations is None else ";".join(right_violations) if right_violations else None):
        return candidate
    left_confirmation = _confirmation(left_candidate, source_by_idx=source_by_idx, strict_indices=strict_indices, assessor=assessor)
    candidate["left_confirmation"] = left_confirmation
    if not _set_gate(candidate, "left_confirmation", str(left_confirmation.get("status") or "unavailable"), str(left_confirmation.get("reason") or "") or None):
        return candidate
    right_confirmation = _confirmation(right_candidate, source_by_idx=source_by_idx, strict_indices=strict_indices, assessor=assessor)
    candidate["right_confirmation"] = right_confirmation
    if not _set_gate(candidate, "right_confirmation", str(right_confirmation.get("status") or "unavailable"), str(right_confirmation.get("reason") or "") or None):
        return candidate
    left_direction = str(left_candidate.get("direction") or "").lower()
    right_direction = str(right_candidate.get("direction") or "").lower()
    outer_left_direction = str(outer_left.get("direction", outer_left.get("dir", "")) or "").lower() if outer_left else ""
    outer_right_direction = str(outer_right.get("direction", outer_right.get("dir", "")) or "").lower() if outer_right else ""
    alternates = bool(
        left_direction in {"up", "down"} and right_direction in {"up", "down"}
        and outer_left_direction in {"up", "down"} and outer_right_direction in {"up", "down"}
        and left_direction != right_direction
        and left_direction != outer_left_direction
        and right_direction != outer_right_direction
    )
    if not _set_gate(candidate, "direction_alternation", "pass" if alternates else "reject", None if alternates else "candidate_directions_do_not_alternate_with_outer_walks"):
        return candidate
    favorable = candidate.get("favorable_move")
    if not isinstance(favorable, Mapping) or not isinstance(favorable.get("gain"), (int, float)):
        _set_gate(candidate, "favorable_gain_positive", "unavailable", "favorable_move_unavailable")
    else:
        gain = float(favorable["gain"])
        _set_gate(candidate, "favorable_gain_positive", "pass" if gain > float(epsilon) else "reject", None if gain > float(epsilon) else "favorable_gain_not_positive")
    return candidate


def _later_coverage(
    current_index: int,
    event_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    current = event_rows[current_index]
    current_ranges = _event_ranges(current, ("replacement_ranges", "replacement_range", "selected_ranges", "selected_range"))
    if not current_ranges:
        current_ranges = _event_ranges(current, ("source_ranges", "source_range", "original_ranges", "original_range"))
    result: list[dict[str, Any]] = []
    for position in range(current_index + 1, len(event_rows)):
        event = event_rows[position]
        source_ranges = _event_ranges(event, ("source_ranges", "source_range", "original_ranges", "original_range"))
        replacement_ranges = _event_ranges(event, ("replacement_ranges", "replacement_range", "selected_ranges", "selected_range"))
        ranges = source_ranges + replacement_ranges
        intersects = any(_range_intersects(left, right) for left in current_ranges for right in ranges)

        def covers(cover_ranges: Sequence[Sequence[int]]) -> bool:
            return bool(current_ranges) and all(
                any(
                    int(cover[0]) <= int(target[0])
                    and int(cover[1]) >= int(target[1])
                    for cover in cover_ranges
                )
                for target in current_ranges
            )

        source_covers = covers(source_ranges)
        replacement_covers = covers(replacement_ranges)
        fully_covers = bool(source_covers or replacement_covers)
        replaces = bool(replacement_ranges) and source_covers
        if not intersects:
            continue
        result.append(
            {
                "event_index": int(event.get("event_index", position)),
                "event_order": int(position),
                "repair_type": _event_type(event),
                "source_ranges": source_ranges,
                "replacement_ranges": replacement_ranges,
                "intersects": True,
                "source_covers": bool(source_covers),
                "replacement_covers": bool(replacement_covers),
                "fully_covers": bool(fully_covers),
                "replaces": bool(replaces),
            }
        )
    return result


def _manual_associations(
    manual_payload: Mapping[str, Any] | None,
    candidates: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(manual_payload, Mapping):
        return []
    raw_rows = manual_payload.get("segments")
    if not isinstance(raw_rows, list):
        return []
    associations: list[dict[str, Any]] = []
    for raw in raw_rows:
        if not isinstance(raw, Mapping):
            continue
        try:
            start, end = int(raw["start_seg_idx"]), int(raw["end_seg_idx"])
        except (KeyError, TypeError, ValueError):
            continue
        matches = [
            dict(candidate)
            for candidate in candidates
            if int(candidate.get("new_boundary", -10**18)) == end
        ]
        associations.append({
            "manual_range": [start, end],
            "adjacent_gate_candidate_count": len(matches),
            "candidate_event_indices": [int(row["event_index"]) for row in matches],
            "candidate_deltas": [int(row["delta"]) for row in matches],
            "matched": bool(matches),
        })
    return associations


def audit_structural_neighbor_freeze(
    authoritative_payload: Mapping[str, Any],
    *,
    manual_payload: Mapping[str, Any] | None = None,
    epsilon: float = 1e-10,
) -> dict[str, Any]:
    """Audit structural-neighbour events and their selected inner boundaries."""
    try:
        final_units_raw, segments_raw, event_raw = _extract_inputs(authoritative_payload)
    except ValueError as exc:
        return {
            "schema_version": TRACE_SCHEMA_VERSION,
            "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
            "status": "unavailable",
            "unavailable_reason": str(exc),
            "structural_neighbor_events": [],
            "candidates": [],
            "manual_associations": [],
        }
    final_units = _normalize_units(final_units_raw)
    source_rows, source_by_idx = _normalize_segments(segments_raw)
    event_rows: list[dict[str, Any]] = []
    for position, event in enumerate(event_raw):
        normalized = dict(event)
        normalized.setdefault("event_index", int(position))
        event_rows.append(normalized)
    structural = [
        (position, event)
        for position, event in enumerate(event_rows)
        if _event_type(event) == "structural_neighbor_repartition"
    ]
    try:
        from chan_recursive_engine.pipeline.final_walk_repair import (  # noqa: PLC0415
            _strict_unit_indices,
            _structural_family_key,
        )
        from chan_recursive_engine.pipeline.formal_walk_confirmation import (  # noqa: PLC0415
            assess_formal_walk_confirmation,
        )
        from chan_recursive_engine.pipeline.l0_movement_classifier import (  # noqa: PLC0415
            _candidate_favorable_move,
            _legal_simple_walk_candidate,
            _walk_structure_violations,
        )
    except Exception as exc:  # pragma: no cover - package/environment guard
        return {
            "schema_version": TRACE_SCHEMA_VERSION,
            "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
            "status": "unavailable",
            "unavailable_reason": f"production_helpers_unavailable:{type(exc).__name__}",
            "structural_neighbor_events": [],
            "candidates": [],
            "manual_associations": [],
        }
    source_indices = sorted(source_by_idx)
    candidates: list[dict[str, Any]] = []
    event_audits: list[dict[str, Any]] = []
    for event_position, event in structural:
        audit_row = _event_audit_row(event, event_index=int(event.get("event_index", event_position)))
        event_candidates: list[dict[str, Any]] = []
        mapping_status, mapping_reason, mapped_post_units = _pre_freeze_mapping(
            event,
            selected_ranges=audit_row["selected_ranges"],
            selected_blocks_pre_freeze=audit_row["selected_blocks_pre_freeze"],
            selected_units_snapshot=audit_row["selected_units_snapshot"],
        )
        selected = (
            [
                list(bounds)
                for block in audit_row["selected_blocks_pre_freeze"]
                if (bounds := _unit_bounds(block)) is not None
            ]
            if mapping_status == "available"
            else audit_row["selected_ranges"]
        )
        selected_snapshot = audit_row["selected_blocks_pre_freeze"] if mapping_status == "available" else []
        outer_snapshot = audit_row["outer_units_snapshot"]
        event_selected_ranges_available = mapping_status == "available" and bool(selected_snapshot)
        for selected_position in range(max(0, len(selected) - 1)):
            left_range, right_range = selected[selected_position], selected[selected_position + 1]
            if not event_selected_ranges_available:
                # Keep the event's selected boundary visible when the event
                # snapshot is absent or incomplete.  No final snapshot is a
                # substitute: all downstream gates remain unavailable.
                for delta in (-2, 2):
                    candidate = _unavailable_selected_pair_candidate(
                        event_index=int(event.get("event_index", event_position)),
                        selected_boundary=int(left_range[1]),
                        selected_pair_ranges=[list(left_range), list(right_range)],
                        delta=int(delta),
                        unavailable_reason=(
                            "selected_pair_pre_freeze_mapping_unavailable"
                            if mapping_status != "available"
                            else "event_time_selected_pair_unavailable"
                        ),
                    )
                    event_candidates.append(candidate)
                    candidates.append(candidate)
                continue
            left_position = int(selected_position)
            for delta in (-2, 2):
                candidate = _evaluate_pair_candidate(
                    event_index=int(event.get("event_index", event_position)),
                    left_position=left_position,
                    right_position=int(left_position + 1),
                    delta=int(delta),
                    units=selected_snapshot,
                    protection_units=mapped_post_units,
                    source_by_idx=source_by_idx,
                    source_indices=source_indices,
                    outer_units=outer_snapshot,
                    protection_outer_units=outer_snapshot,
                    repair_event_id=str(event.get("repair_event_id") or "") or None,
                    strict_indices=_strict_unit_indices,
                    family_key=_structural_family_key,
                    assessor=assess_formal_walk_confirmation,
                    legal_candidate=_legal_simple_walk_candidate,
                    structure_violations=_walk_structure_violations,
                    favorable_move=_candidate_favorable_move,
                    epsilon=epsilon,
                )
                candidate["selected_inner_boundary"] = int(left_range[1])
                candidate["selected_pair_ranges"] = [list(left_range), list(right_range)]
                event_candidates.append(candidate)
                candidates.append(candidate)
        audit_row["candidate_count"] = int(len(event_candidates))
        audit_row["candidates"] = event_candidates
        coverage = _later_coverage(event_position, event_rows)
        audit_row["subsequent_repair_coverage"] = coverage
        audit_row["final_replacement_ranges_present"] = bool(
            audit_row.get("event_selected_ranges_present") and not coverage
        )
        event_audits.append(audit_row)
    distribution = Counter(
        "none" if row.get("first_rejection_gate") is None else str(row["first_rejection_gate"])
        for row in candidates
    )
    return {
        "schema_version": TRACE_SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "available",
        "source_segment_count": int(len(source_rows)),
        "final_unit_count": int(len(final_units)),
        "structural_neighbor_event_count": int(len(event_audits)),
        "structural_neighbor_events": event_audits,
        "candidates": candidates,
        "gate_order": list(GATE_ORDER),
        "first_rejection_distribution": {str(key): int(value) for key, value in sorted(distribution.items())},
        "manual_associations": _manual_associations(manual_payload, candidates),
    }


build_structural_neighbor_freeze_audit = audit_structural_neighbor_freeze


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, required=True)
    parser.add_argument("--manual", type=Path)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args(argv)
    try:
        payload = json.loads(args.input_json.read_text(encoding="utf-8-sig"))
        manual = None
        if args.manual is not None:
            manual = json.loads(args.manual.read_text(encoding="utf-8-sig"))
        result = audit_structural_neighbor_freeze(payload, manual_payload=manual)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"structural-neighbor freeze audit refused input: {exc}", file=sys.stderr)
        return 2
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
