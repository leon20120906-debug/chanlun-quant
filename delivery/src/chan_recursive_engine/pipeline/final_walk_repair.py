"""Fallback repair for final L0 same-level walks.

The accepted result is never mutated.  Only windows reported by
``final_walk_audit`` are eligible for repartition.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence

from .final_walk_audit import (
    audit_final_same_level_walks,
    classify_final_walk_issue_severity,
)
from .l0_movement_classifier import (
    _block_to_final_unit,
    _apply_visual_endpoint_fields,
    _candidate_favorable_move,
    _legal_simple_walk_candidate,
    _long_walk_endpoint_is_qualified,
    _l0_v2_candidate_is_hard_clean,
    _l0_v2_hard_structure_violations,
)
from .l0_same_level_partition_solver import (
    PartitionDecision,
    PartitionRuleProfile,
    solve_partition_window,
)


STRUCTURAL_ISSUES = {
    "unresolved_upgrade_a_center_gte_9",
    "unresolved_upgrade_b_ggdd_overlap",
    "inter_center_connector_contains_complete_center",
    "third_bsp_return_to_center_after_confirmation",
}
L0_V2_STRUCTURAL_ISSUES = frozenset(
    {
        "center_segment_count_gte_9",
        "entry_contains_complete_center",
        "inter_center_connector_contains_complete_center",
        "third_bsp_return_to_center_after_confirmation",
        "center_dd_gg_overlap",
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "illegal_segment_count",
    }
)
# Family-triplet coarsening is a narrow L0 rescue for legacy structural
# children.  Higher-level materialized boundaries are immutable and must not
# be recomposed merely because their source rows happen to share a family id.
COARSENING_SOURCE_LEVELS = frozenset({"L0"})
NARROW_L0_EVENT_TYPES = frozenset(
    {
        "split_complex_center_walk",
        "split_zdzg_overlap_upgrade",
        "structural_a_b_split",
        "structural_neighbor_repartition",
    }
)
def _repair_event_unit_snapshot(unit: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Copy one unit for a repair event without losing lifecycle metadata.

    Repair events are consumed after final assembly, so a shallow copy is not
    sufficient: nested source/family/center facts must remain the values that
    existed when the event was produced.  Keeping the helper here also gives
    the post-hoc structural-freeze audit one stable snapshot contract.
    """
    if not isinstance(unit, Mapping):
        return None
    return deepcopy(dict(unit))


def _repair_event_pre_freeze_snapshot(
    unit: Mapping[str, Any],
    *,
    repair_event_id: str,
) -> dict[str, Any]:
    snapshot = _repair_event_unit_snapshot(unit) or {}
    snapshot.pop("frozen", None)
    snapshot.pop("created_by_repair_event_id", None)
    snapshot["repair_event_id"] = str(repair_event_id)
    return snapshot


def _structural_failure_count(audit: Mapping[str, Any]) -> int:
    """Count failed units carrying a user-defined hard structural issue."""
    return int(
        sum(
            bool(
                L0_V2_STRUCTURAL_ISSUES.intersection(
                    {
                        str(value)
                        for value in [
                            *(row.get("issue_types") or []),
                            *(row.get("structure_violations") or []),
                        ]
                    }
                )
            )
            for row in audit.get("unit_audits") or []
            if str(row.get("status") or "") == "fail"
        )
    )


def _normalize_event_ranges(raw: Any) -> list[list[int]] | None:
    """Normalize one event range field without inventing missing ranges."""
    if raw is None:
        return None
    values: list[Any]
    if isinstance(raw, (list, tuple)) and len(raw) >= 2 and not isinstance(raw[0], (list, tuple)):
        values = [raw]
    elif isinstance(raw, (list, tuple)):
        values = list(raw)
    else:
        return None
    result: list[list[int]] = []
    for value in values:
        if not isinstance(value, (list, tuple)) or len(value) < 2:
            return None
        try:
            start, end = int(value[0]), int(value[1])
        except (TypeError, ValueError):
            return None
        if end < start:
            return None
        result.append([start, end])
    return result


def _event_ranges(event: Mapping[str, Any], names: Sequence[str]) -> list[list[int]] | None:
    for name in names:
        if name not in event:
            continue
        ranges = _normalize_event_ranges(event.get(name))
        if ranges is not None:
            return ranges
    return None


def _narrow_event_repair_type(event: Mapping[str, Any]) -> str:
    for key in ("event_source_type", "repair_type", "event_type"):
        value = str(event.get(key) or "")
        if value in NARROW_L0_EVENT_TYPES:
            return value
    return str(
        event.get("repair_type")
        or event.get("event_source_type")
        or event.get("event_type")
        or ""
    )


def _event_has_chain_metadata(event: Mapping[str, Any]) -> bool:
    """Reject event-chain summaries; only one producer event is replayable."""
    for key in (
        "parent_event_id",
        "parent_repair_event_id",
        "event_chain_id",
        "event_chain",
        "chain_id",
        "chain",
        "chain_index",
        "subsequent_repair_coverage",
        "unresolved_bridge",
        "bridge_unresolved",
        "unresolved",
    ):
        value = event.get(key)
        if value is None or value == "" or value == [] or value == {}:
            continue
        if value is False:
            continue
        if value is not None:
            return True
    return False


def _event_cardinality(
    event: Mapping[str, Any],
    *,
    source_ranges: Sequence[Sequence[int]],
    replacement_ranges: Sequence[Sequence[int]],
) -> tuple[int, int]:
    source_snapshot = event.get("source_units_snapshot")
    selected_snapshot = event.get("selected_units_snapshot")
    source_count = (
        len(source_snapshot)
        if isinstance(source_snapshot, (list, tuple))
        else len(source_ranges)
    )
    selected_count = (
        len(selected_snapshot)
        if isinstance(selected_snapshot, (list, tuple))
        else len(replacement_ranges)
    )
    return int(source_count), int(selected_count)


def _event_is_protected(raw_event: Mapping[str, Any]) -> bool:
    """Reject lifecycle/diagnostic rows masquerading as producer events."""
    for key in ("status", "event_status", "lifecycle_state", "state"):
        value = str(raw_event.get(key) or "").strip().lower()
        if value in {"pending", "blocked", "frozen", "unresolved", "incomplete"}:
            return True
    for key in ("pending", "blocked", "recursive_projection_blocked"):
        if bool(raw_event.get(key)):
            return True
    # ``frozen_created_here`` is the positive proof that the event itself
    # created the replacement.  A bare frozen marker is not such proof.
    if bool(raw_event.get("frozen")) and not bool(raw_event.get("frozen_created_here")):
        return True
    return False


def _l0_unit_is_protected(unit: Mapping[str, Any]) -> bool:
    """Return whether an L0 row is owned/blocked and cannot be reopened."""
    return bool(
        unit.get("created_by_repair_event_id")
        or unit.get("frozen")
        or unit.get("reference_cut_frozen")
        or unit.get("recursive_projection_blocked")
        or unit.get("structural_repair_blocked")
    )


def _ranges_cover_exact_event_domain(
    ranges: Sequence[Sequence[int]],
    event_range: Sequence[int],
) -> bool:
    """Require sorted, non-overlapping, gap-free coverage of one event."""
    if len(event_range) < 2 or not ranges:
        return False
    try:
        event_start, event_end = int(event_range[0]), int(event_range[1])
        keys = [(int(row[0]), int(row[1])) for row in ranges]
    except (TypeError, ValueError, IndexError):
        return False
    if event_end < event_start or keys != sorted(keys) or len(set(keys)) != len(keys):
        return False
    if keys[0][0] != event_start or keys[-1][1] != event_end:
        return False
    return all(right[0] == left[1] + 1 for left, right in zip(keys, keys[1:]))


def _snapshot_matches_event_ranges(
    snapshots: Any,
    ranges: Sequence[Sequence[int]],
    *,
    reject_frozen: bool = True,
) -> bool:
    """Prove one snapshot row corresponds one-to-one to one declared range."""
    if not isinstance(snapshots, (list, tuple)) or len(snapshots) != len(ranges):
        return False
    for snapshot, raw_range in zip(snapshots, ranges):
        if not isinstance(snapshot, Mapping):
            return False
        try:
            start, end = int(raw_range[0]), int(raw_range[1])
            indices = [int(value) for value in snapshot.get("segment_indices") or []]
            snapshot_start = int(snapshot.get("start_seg_idx", indices[0] if indices else -1))
            snapshot_end = int(snapshot.get("end_seg_idx", indices[-1] if indices else -1))
        except (TypeError, ValueError, IndexError):
            return False
        if snapshot_start != start or snapshot_end != end:
            return False
        if indices != list(range(start, end + 1)):
            return False
        if str(snapshot.get("unit_type") or "walk") != "walk":
            return False
        if reject_frozen and _l0_unit_is_protected(snapshot):
            return False
        if snapshot.get("is_sure") is False:
            return False
        if bool(
            snapshot.get("pending")
            or snapshot.get("blocked")
            or snapshot.get("recursive_projection_blocked")
        ):
            return False
    return True


def _validated_narrow_l0_event(
    raw_event: Mapping[str, Any],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[str, list[int], list[list[int]], list[list[int]], list[Mapping[str, Any]], list[Mapping[str, Any]]] | None:
    """Return a replayable real 3→1/3 or 3→3 producer event.

    The event must carry its own complete local domain and event-time
    snapshots.  No range or snapshot is inferred from the current final-unit
    result, because doing so turns an endpoint/blocked diagnostic into a fake
    structural producer.
    """
    if not isinstance(raw_event, Mapping) or _event_is_protected(raw_event):
        return None
    if _event_has_chain_metadata(raw_event):
        return None
    event_source_type = str(raw_event.get("event_source_type") or "").strip()
    if event_source_type not in NARROW_L0_EVENT_TYPES:
        return None
    event_range = _event_ranges(raw_event, ("event_range",))
    source_ranges = _event_ranges(
        raw_event,
        ("source_ranges", "source_range", "original_ranges", "original_range"),
    )
    replacement_ranges = _event_ranges(
        raw_event,
        ("replacement_ranges", "replacement_range", "selected_ranges", "selected_range"),
    )
    if not event_range or len(event_range) != 1 or not source_ranges or not replacement_ranges:
        return None
    if not _ranges_cover_exact_event_domain(source_ranges, event_range[0]):
        return None
    if not _ranges_cover_exact_event_domain(replacement_ranges, event_range[0]):
        return None
    if len(source_ranges) != 3 or len(replacement_ranges) not in {1, 3}:
        return None
    for left, right in [*event_range, *source_ranges, *replacement_ranges]:
        if any(int(idx) not in segment_by_idx for idx in range(int(left), int(right) + 1)):
            return None
    source_snapshots = raw_event.get("source_units_snapshot")
    replacement_snapshots = raw_event.get("selected_blocks_pre_freeze")
    if replacement_snapshots is None:
        replacement_snapshots = raw_event.get("selected_units_snapshot")
    # A source snapshot and a pre-freeze replacement snapshot are mandatory.
    # Post-freeze rows alone cannot prove that this event created the freeze.
    if not _snapshot_matches_event_ranges(source_snapshots, source_ranges):
        return None
    if not _snapshot_matches_event_ranges(replacement_snapshots, replacement_ranges):
        return None
    if not bool(raw_event.get("frozen_created_here")):
        return None
    return (
        event_source_type,
        list(event_range[0]),
        [list(row) for row in source_ranges],
        [list(row) for row in replacement_ranges],
        list(source_snapshots),
        list(replacement_snapshots),
    )


def _apply_narrow_l0_event_patch(
    units: Sequence[Mapping[str, Any]],
    *,
    producer_events: Sequence[Mapping[str, Any]],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    reference_dirty_ranges: Sequence[Sequence[int]] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Consume only explicit, local structural producer events.

    The patch is intentionally metadata-only: the producer already supplied
    the replacement boundaries.  It merely proves ownership/freeze on the
    corresponding current units so later Pass1 cannot reopen them.  Endpoint,
    unresolved-bridge, missing-range, and event-chain records are ignored.
    """
    current = [dict(row) for row in units]
    current.sort(
        key=lambda row: (
            int(row.get("start_seg_idx", 0)),
            int(row.get("end_seg_idx", 0)),
            int(row.get("final_unit_id", 0)),
        )
    )
    applied: list[dict[str, Any]] = []
    for raw_event in producer_events or []:
        if not isinstance(raw_event, Mapping):
            continue
        validated = _validated_narrow_l0_event(
            raw_event,
            segment_by_idx=segment_by_idx,
        )
        if validated is None:
            continue
        (
            repair_type,
            event_range,
            source_ranges,
            replacement_ranges,
            source_snapshots,
            replacement_snapshots,
        ) = validated
        if reference_dirty_ranges and not _range_overlaps_any(
            int(event_range[0]),
            int(event_range[1]),
            reference_dirty_ranges,
        ):
            # A producer event cannot reopen a reference-clean region.  Its
            # metadata remains available for diagnostics, but no lifecycle
            # mutation is applied there.
            continue
        source_count, selected_count = len(source_ranges), len(replacement_ranges)
        source_keys = [(int(row[0]), int(row[1])) for row in source_ranges]
        selected_keys = [(int(row[0]), int(row[1])) for row in replacement_ranges]
        positions: list[int] = []
        for start, end in selected_keys:
            matching = [
                pos
                for pos, row in enumerate(current)
                if int(row.get("start_seg_idx", -1)) == start
                and int(row.get("end_seg_idx", -1)) == end
                and str(row.get("unit_type") or "") == "walk"
            ]
            if len(matching) != 1:
                positions = []
                break
            positions.append(matching[0])
        if not positions:
            continue
        if any(_l0_unit_is_protected(current[pos]) for pos in positions):
            # An already-owned replacement belongs to a prior event.  Do not
            # overwrite its owner or turn overlapping producer records into an
            # implicit event chain.
            continue
        # Event metadata is not a bypass around the same structural facts
        # required by Pass1.  Re-evaluate each selected replacement against
        # the local v2 role parser and positive-move predicate before freezing
        # it.  A producer event with stale or conflicting role facts is left
        # untouched and will be handled by the ordinary structural pass.
        selected_positions = sorted(positions)
        selected_candidates: list[Mapping[str, Any]] = []
        event_valid = True
        for pos in selected_positions:
            start = int(current[pos].get("start_seg_idx", -1))
            end = int(current[pos].get("end_seg_idx", -1))
            indices = [int(value) for value in current[pos].get("segment_indices") or []]
            if indices != list(range(start, end + 1)) or len(indices) < 3 or len(indices) % 2 == 0:
                event_valid = False
                break
            # A complete three-segment walk has no internal three-segment
            # pivot to rediscover.  The public hard-structure validator
            # deliberately accepts it, so the producer event must be able to
            # replay a 3->1/3 event even when the generic pivot enumerator
            # returns no candidate.  Longer replacements still go through the
            # ordinary legal-walk parser.
            if len(indices) == 3:
                first_segment = segment_by_idx.get(indices[0])
                last_segment = segment_by_idx.get(indices[-1])
                if first_segment is None or last_segment is None:
                    event_valid = False
                    break
                first_price = float(first_segment.get("p1", 0.0))
                last_price = float(last_segment.get("p2", 0.0))
                geometry_direction = "up" if last_price >= first_price else "down"
                candidate = {
                    "candidate_id": -1,
                    "center_id": -1,
                    "parent_trend_id": -1,
                    "start_offset": 0,
                    "end_offset": 2,
                    "start_seg_idx": int(indices[0]),
                    "end_seg_idx": int(indices[-1]),
                    "segment_indices": list(indices),
                    "segment_count": 3,
                    "direction": geometry_direction,
                    "first_segment_direction": geometry_direction,
                    "last_segment_direction": geometry_direction,
                    "has_three_segment_pivot": False,
                    "pivot_window_count": 0,
                    "strict_endpoint_extreme_score": 0,
                }
            else:
                candidate = _legal_simple_walk_candidate(
                    {"center_id": -1, "parent_trend_id": -1},
                    indices,
                    segment_by_idx,
                    0,
                    len(indices),
                )
            if candidate is None or not _l0_v2_candidate_is_hard_clean(
                candidate,
                segment_by_idx=segment_by_idx,
            ):
                event_valid = False
                break
            if str(candidate.get("direction") or "") != str(current[pos].get("direction") or ""):
                event_valid = False
                break
            if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                event_valid = False
                break
            selected_candidates.append(candidate)
        if not event_valid or not selected_candidates:
            continue
        if any(
            str(left.get("direction") or "").lower()
            == str(right.get("direction") or "").lower()
            for left, right in zip(
                (current[pos] for pos in selected_positions),
                (current[pos] for pos in selected_positions[1:]),
            )
        ):
            continue
        left_outer = selected_positions[0] - 1
        right_outer = selected_positions[-1] + 1
        if left_outer >= 0 and str(current[left_outer].get("unit_type") or "") == "walk":
            if str(current[left_outer].get("direction") or "").lower() == str(selected_candidates[0].get("direction") or "").lower():
                continue
        if right_outer < len(current) and str(current[right_outer].get("unit_type") or "") == "walk":
            if str(current[right_outer].get("direction") or "").lower() == str(selected_candidates[-1].get("direction") or "").lower():
                continue
        selected_pre_freeze = [deepcopy(dict(current[pos])) for pos in selected_positions]
        event_id = str(raw_event.get("repair_event_id") or "").strip()
        if not event_id:
            event_id = (
                f"l0-producer-{repair_type}-{event_range[0]}-"
                f"{event_range[1]}-"
                f"{'-'.join(f'{start}_{end}' for start, end in selected_keys)}"
            )
        for pos in positions:
            row = current[pos]
            row["frozen"] = True
            row["created_by_repair_event_id"] = event_id
            row["narrow_structural_event_type"] = repair_type
        normalized = deepcopy(dict(raw_event))
        normalized.update(
            {
                "repair_type": repair_type,
                "repair_event_id": event_id,
                "event_range": list(event_range),
                "source_ranges": deepcopy(source_ranges),
                "replacement_ranges": deepcopy(replacement_ranges),
                "selected_ranges": deepcopy(replacement_ranges),
                "event_patch_applied": True,
                "event_patch_rule": "l0_narrow_structural_producer_event_3_to_1_or_3",
                "event_container": "final_assembly_repairs",
                "selected_units_snapshot": [
                    _repair_event_unit_snapshot(current[pos]) for pos in positions
                ],
                "selected_blocks_pre_freeze": [
                    _repair_event_pre_freeze_snapshot(
                        row,
                        repair_event_id=event_id,
                    )
                    for row in selected_pre_freeze
                ],
                "frozen_created_here": True,
            }
        )
        # Preserve the producer's exact event-time source snapshot.  Never
        # infer it from the current units after Pass1/endpoint repairs.
        normalized["source_units_snapshot"] = deepcopy(source_snapshots)
        normalized["selected_blocks_pre_freeze"] = deepcopy(replacement_snapshots)
        applied.append(normalized)
    return _renumber(current), applied


def _blocks_cover_domain_with_l0_odd_walks(
    blocks: Sequence[Mapping[str, Any]],
    domain: Sequence[int],
) -> bool:
    """Validate full, duplicate-free coverage before rebuilding units."""
    expected = [int(value) for value in domain]
    covered: list[int] = []
    for block in blocks:
        try:
            indices = [int(value) for value in block.get("segment_indices") or []]
        except (TypeError, ValueError):
            return False
        count = int(block.get("segment_count") or len(indices))
        if count < 3 or count % 2 == 0 or len(indices) != count:
            return False
        if indices != list(range(indices[0], indices[-1] + 1)):
            return False
        covered.extend(indices)
    return covered == expected and len(covered) == len(set(covered))


def _structural_trial_acceptance(
    *,
    units: Sequence[Mapping[str, Any]],
    start_pos: int,
    end_pos: int,
    blocks: Sequence[Mapping[str, Any]],
    source_units: Sequence[Mapping[str, Any]],
    source: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    before_audit: Mapping[str, Any],
    source_layer: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    """Apply all gates required for a structural L0 window candidate."""
    if any(_l0_unit_is_protected(row) for row in source_units):
        return None
    domain = [
        int(value)
        for row in source_units
        for value in row.get("segment_indices") or []
    ]
    if not domain or domain != list(range(domain[0], domain[-1] + 1)):
        return None
    if not _blocks_cover_domain_with_l0_odd_walks(blocks, domain):
        return None
    for block in blocks:
        if not _l0_v2_candidate_is_hard_clean(block, segment_by_idx=segment_by_idx):
            return None
    rebuilt = _rebuild_units(
        blocks,
        source_units=source_units,
        segment_by_idx=segment_by_idx,
        source_layer=source_layer,
    )
    # Keep the candidate exactly as selected before lifecycle flags are added;
    # the event audit uses this snapshot to prove the replacement was frozen
    # at creation time rather than inferred from the final payload.
    rebuilt_pre_freeze = deepcopy(rebuilt)
    trial_units = _renumber(
        [*units[:start_pos], *rebuilt, *units[end_pos + 1 :]]
    )
    if not _adjacent_walk_directions_alternate(trial_units):
        return None
    trial_audit = audit_final_same_level_walks(_payload_for_audit(source, trial_units))
    if _structural_failure_count(trial_audit) >= _structural_failure_count(before_audit):
        return None
    # A structural repair may leave a visible minor endpoint diagnostic, but
    # it must never increase the formal failure surface while being accepted.
    if int(trial_audit.get("fail_count") or 0) > int(before_audit.get("fail_count") or 0):
        return None
    event_range = [
        int(min(domain)),
        int(max(domain)),
    ] if domain else []
    replacement_ranges = [
        [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
        for row in rebuilt
    ]
    event_id = (
        f"l0-{str(source_layer)}-{event_range[0]}-{event_range[1]}-"
        f"{'-'.join(f'{left}_{right}' for left, right in replacement_ranges)}"
        if event_range
        else f"l0-{str(source_layer)}-empty"
    )
    for row in rebuilt:
        row["created_by_repair_event_id"] = event_id
        row["frozen"] = True
    # ``_renumber`` copies rows, so the lifecycle flags added above must also
    # be applied to the returned trial snapshot; otherwise the subsequent
    # endpoint pass can reopen the very children this event froze.
    replacement_keys = {
        (int(row[0]), int(row[1])) for row in replacement_ranges
    }
    for row in trial_units:
        if (
            int(row.get("start_seg_idx", -1)),
            int(row.get("end_seg_idx", -1)),
        ) in replacement_keys:
            row["created_by_repair_event_id"] = event_id
            row["frozen"] = True
    event_type = (
        "structural_a_b_split"
        if str(source_layer or "") == "fallback_structural_a_b_split"
        else "structural_neighbor_repartition"
    )
    source_cut_indices = _cut_indices_from_ranges(
        [
            [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
            for row in source_units
        ]
    )
    replacement_cut_indices = _cut_indices_from_ranges(replacement_ranges)
    event_preserved_cuts = tuple(
        sorted(set(source_cut_indices) & set(replacement_cut_indices))
    )
    event_deleted_cuts = tuple(
        sorted(set(source_cut_indices) - set(replacement_cut_indices))
    )
    event_added_cuts = tuple(
        sorted(set(replacement_cut_indices) - set(source_cut_indices))
    )
    event = {
        "repair_event_id": event_id,
        "repair_type": event_type,
        "event_source_type": event_type,
        "source_layer": str(source_layer),
        "event_range": list(event_range),
        "source_ranges": [
            [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
            for row in source_units
        ],
        "replacement_ranges": deepcopy(replacement_ranges),
        "selected_ranges": deepcopy(replacement_ranges),
        "source_units_snapshot": [
            _repair_event_unit_snapshot(row) for row in source_units
        ],
        "selected_blocks_pre_freeze": [
            _repair_event_pre_freeze_snapshot(row, repair_event_id=event_id)
            for row in rebuilt_pre_freeze
        ],
        "selected_units_snapshot": [
            _repair_event_unit_snapshot(row) for row in rebuilt
        ],
        "outer_units_snapshot": {
            "left": _repair_event_unit_snapshot(units[start_pos - 1])
            if start_pos > 0
            else None,
            "right": _repair_event_unit_snapshot(units[end_pos + 1])
            if end_pos + 1 < len(units)
            else None,
        },
        "selected_blocks": [
            _repair_event_unit_snapshot(row) for row in rebuilt
        ],
        "reference_cut_indices": list(source_cut_indices),
        "preserved_cut_indices": list(event_preserved_cuts),
        "deleted_cut_indices": list(event_deleted_cuts),
        "added_cut_indices": list(event_added_cuts),
        "changed_cut_count": int(len(event_deleted_cuts) + len(event_added_cuts)),
        "frozen_created_here": True,
        "partition_profile": str(
            rebuilt[0].get("partition_profile") if rebuilt else ""
        ),
        "partition_score": [],
        "solver_kind": "partition_decision",
        "score_unavailable": True,
    }
    return trial_units, event


def _build_structural_repair_event(
    *,
    source_units: Sequence[Mapping[str, Any]],
    replacement_units: Sequence[Mapping[str, Any]],
    source_layer: str,
    repair_type: str,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach the stable event contract to a structural fallback producer."""
    source_ranges = [
        [int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))]
        for row in source_units
    ]
    replacement_ranges = [
        [int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))]
        for row in replacement_units
    ]
    event_range = (
        [int(source_ranges[0][0]), int(source_ranges[-1][1])]
        if source_ranges
        else []
    )
    event_id = (
        f"l0-{str(source_layer)}-{event_range[0]}-{event_range[1]}-"
        f"{'-'.join(f'{left}_{right}' for left, right in replacement_ranges)}"
        if event_range
        else f"l0-{str(source_layer)}-empty"
    )
    source_cut_indices = _cut_indices_from_ranges(source_ranges)
    replacement_cut_indices = _cut_indices_from_ranges(replacement_ranges)
    event_preserved_cuts = tuple(
        sorted(set(source_cut_indices) & set(replacement_cut_indices))
    )
    event_deleted_cuts = tuple(
        sorted(set(source_cut_indices) - set(replacement_cut_indices))
    )
    event_added_cuts = tuple(
        sorted(set(replacement_cut_indices) - set(source_cut_indices))
    )
    pre_freeze = [deepcopy(dict(row)) for row in replacement_units]
    for row in replacement_units:
        if isinstance(row, dict):
            row["created_by_repair_event_id"] = event_id
            row["frozen"] = True
    event: dict[str, Any] = {
        "repair_event_id": event_id,
        "repair_type": str(repair_type),
        "event_source_type": str(repair_type),
        "source_layer": str(source_layer),
        "event_range": event_range,
        "source_ranges": source_ranges,
        "replacement_ranges": replacement_ranges,
        "selected_ranges": deepcopy(replacement_ranges),
        "source_units_snapshot": [
            _repair_event_unit_snapshot(row) for row in source_units
        ],
        "selected_blocks_pre_freeze": [
            _repair_event_pre_freeze_snapshot(row, repair_event_id=event_id)
            for row in pre_freeze
        ],
        "selected_units_snapshot": [
            _repair_event_unit_snapshot(row) for row in replacement_units
        ],
        "reference_cut_indices": list(source_cut_indices),
        "preserved_cut_indices": list(event_preserved_cuts),
        "deleted_cut_indices": list(event_deleted_cuts),
        "added_cut_indices": list(event_added_cuts),
        "changed_cut_count": int(len(event_deleted_cuts) + len(event_added_cuts)),
        "frozen_created_here": True,
        "event_container": "fallback_repair.repairs",
    }
    if extra:
        event.update(deepcopy(dict(extra)))
    return event


def _direction_guard(units: Sequence[Mapping[str, Any]], position: int) -> str:
    """Return an alternating guard only for a confirmed walk neighbour.

    Boundary-pending and residual units deliberately have no directional
    commitment.  Using their provisional geometry as a frozen predecessor or
    successor can reject a valid repair immediately next to an unfinished
    edge, even though that edge is excluded from recursive projection.
    """
    if position < 0 or position >= len(units):
        return ""
    row = units[position]
    if str(row.get("unit_type") or "") != "walk":
        return ""
    return str(row.get("direction") or "")


def _single_family_provenance(
    source_units: Sequence[Mapping[str, Any]],
) -> tuple[list[int], list[int]]:
    """Return one exact family identity only when every row agrees on it."""
    if not source_units:
        return [], []
    normalized: list[tuple[int, tuple[int, int]]] = []
    for unit in source_units:
        raw_ids = unit.get("fallback_structural_family_ids")
        raw_outer = unit.get("fallback_structural_outer_range")
        if not isinstance(raw_ids, Sequence) or isinstance(raw_ids, (str, bytes, bytearray)):
            return [], []
        if len(raw_ids) != 1:
            return [], []
        try:
            family_id = int(raw_ids[0])
        except (TypeError, ValueError):
            return [], []
        if family_id <= 0:
            return [], []
        if not isinstance(raw_outer, Sequence) or isinstance(raw_outer, (str, bytes, bytearray)):
            return [], []
        if len(raw_outer) != 2:
            return [], []
        try:
            outer = (int(raw_outer[0]), int(raw_outer[1]))
        except (TypeError, ValueError):
            return [], []
        if outer[0] < 0 or outer[1] < outer[0]:
            return [], []
        normalized.append((family_id, outer))
    if any(item != normalized[0] for item in normalized[1:]):
        return [], []
    family_id, outer = normalized[0]
    return [int(family_id)], [int(outer[0]), int(outer[1])]


def _apply_visual_endpoint_score(
    candidate: dict[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    *,
    apply_full_l1_fields: bool = False,
) -> None:
    if apply_full_l1_fields:
        _apply_visual_endpoint_fields(candidate, segment_by_idx)
        return
    rows = [segment_by_idx[int(value)] for value in candidate.get("segment_indices") or []]
    if not rows:
        return
    block_low = min(min(float(row["p1"]), float(row["p2"])) for row in rows)
    block_high = max(max(float(row["p1"]), float(row["p2"])) for row in rows)
    start_price, end_price = float(rows[0]["p1"]), float(rows[-1]["p2"])
    if str(candidate.get("direction") or "") == "up":
        start_ok = abs(start_price - block_low) <= 1e-10
        end_ok = abs(end_price - block_high) <= 1e-10
    else:
        start_ok = abs(start_price - block_high) <= 1e-10
        end_ok = abs(end_price - block_low) <= 1e-10
    score = int(start_ok) + int(end_ok)
    candidate["strict_endpoint_extreme_score"] = score
    candidate["strict_endpoint_extreme_level"] = (
        "both_strict" if score == 2 else "one_strict" if score == 1 else "none_strict"
    )
    candidate["endpoint_extreme_basis"] = "visual_p1_p2_endpoints"


def _solve_window_decision(
    indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    previous_direction: str = "",
    next_direction: str = "",
    strict_long_endpoints: bool,
    max_output_blocks: int | None = None,
    allow_long_blocks: bool = False,
    use_visual_endpoints: bool = False,
    enforce_l0_structure: bool = False,
    allow_l1_endpoint_exceptions: bool = False,
    allow_right_boundary_pending: bool = False,
    require_right_boundary_pending: bool = False,
    allowed_right_pending_lengths: Sequence[int] = (),
    reference_cut_indices: Sequence[int] = (),
    preserved_cut_indices: Sequence[int] | None = None,
) -> PartitionDecision | None:
    domain = [int(value) for value in indices if int(value) in segment_by_idx]
    if len(domain) < 3:
        return None
    # Structural L0 repair must be able to represent every legal odd length;
    # the ordinary residual/endpoint paths retain their historical cap.
    max_length = len(domain) if enforce_l0_structure else min(len(domain), 31)
    allowed_lengths = (
        tuple(range(3, max_length + 1, 2))
        if allow_long_blocks
        else (3, 5, 7)
    )
    if enforce_l0_structure:
        allowed_lengths = tuple(range(3, max_length + 1, 2))
    profile = PartitionRuleProfile(
        name="final_fallback_structural" if not strict_long_endpoints else "final_fallback_endpoint",
        allowed_block_lengths=allowed_lengths,
        require_strict_long_endpoints=bool(strict_long_endpoints),
        allow_first_segment_full_range_terminal_exception=True,
        allow_last_segment_full_range_initial_exception=bool(allow_l1_endpoint_exceptions),
        max_output_blocks=max_output_blocks,
        allow_right_boundary_pending=bool(allow_right_boundary_pending),
        require_right_boundary_pending=bool(require_right_boundary_pending),
        allowed_right_pending_lengths=tuple(int(value) for value in allowed_right_pending_lengths),
        scoring_mode="default",
        reference_cut_indices=tuple(int(value) for value in reference_cut_indices),
        preserved_cut_indices=(
            None
            if preserved_cut_indices is None
            else tuple(int(value) for value in preserved_cut_indices)
        ),
    )

    candidate_cache: dict[tuple[int, int], Mapping[str, Any] | None] = {}

    def candidate_factory(start_offset: int, length: int) -> Mapping[str, Any] | None:
        cache_key = (int(start_offset), int(length))
        if cache_key in candidate_cache:
            cached = candidate_cache[cache_key]
            return None if cached is None else dict(cached)
        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain,
            segment_by_idx,
            start_offset,
            length,
        )
        if candidate is None:
            candidate_cache[cache_key] = None
            return None
        row = dict(candidate)
        if use_visual_endpoints:
            _apply_visual_endpoint_score(
                row,
                segment_by_idx,
                apply_full_l1_fields=allow_l1_endpoint_exceptions,
            )
        first = segment_by_idx[int(row["start_seg_idx"])]
        last = segment_by_idx[int(row["end_seg_idx"])]
        geometric_direction = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
        if str(row.get("direction") or "") != geometric_direction:
            candidate_cache[cache_key] = None
            return None
        row["favorable_move"] = float(_candidate_favorable_move(row, segment_by_idx))
        if enforce_l0_structure:
            violations = _l0_v2_hard_structure_violations(
                row,
                segment_by_idx=segment_by_idx,
            )
            if violations is None or violations:
                candidate_cache[cache_key] = None
                return None
            row["l0_v2_hard_structure_violations"] = []
        candidate_cache[cache_key] = dict(row)
        return dict(row)

    decision = solve_partition_window(
        domain,
        candidate_factory=candidate_factory,
        profile=profile,
        previous_direction=previous_direction,
        next_direction=next_direction,
    )
    if decision is None:
        return None

    return decision


def _partition_decision_blocks(decision: PartitionDecision) -> list[dict[str, Any]]:
    blocks = [dict(row) for row in decision.blocks]
    for pos, block in enumerate(blocks):
        block["partition_profile"] = decision.profile_name
        block["partition_endpoint_status"] = decision.block_endpoint_statuses[pos]
    return blocks


def _solve_window(
    indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    previous_direction: str = "",
    next_direction: str = "",
    strict_long_endpoints: bool,
    max_output_blocks: int | None = None,
    allow_long_blocks: bool = False,
    use_visual_endpoints: bool = False,
    enforce_l0_structure: bool = False,
    allow_l1_endpoint_exceptions: bool = False,
    reference_cut_indices: Sequence[int] = (),
    preserved_cut_indices: Sequence[int] | None = None,
) -> list[dict[str, Any]] | None:
    decision = _solve_window_decision(
        indices,
        segment_by_idx=segment_by_idx,
        previous_direction=previous_direction,
        next_direction=next_direction,
        strict_long_endpoints=strict_long_endpoints,
        max_output_blocks=max_output_blocks,
        allow_long_blocks=allow_long_blocks,
        use_visual_endpoints=use_visual_endpoints,
        enforce_l0_structure=enforce_l0_structure,
        allow_l1_endpoint_exceptions=allow_l1_endpoint_exceptions,
        reference_cut_indices=reference_cut_indices,
        preserved_cut_indices=preserved_cut_indices,
    )
    if decision is None:
        return None
    return _partition_decision_blocks(decision)


def _rebuild_units(
    blocks: Sequence[Mapping[str, Any]],
    *,
    source_units: Sequence[Mapping[str, Any]],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    source_layer: str,
) -> list[dict[str, Any]]:
    stage_ids: list[int] = []
    for unit in source_units:
        for value in unit.get("source_stage1_trend_ids") or []:
            value = int(value)
            if value not in stage_ids:
                stage_ids.append(value)
    source_ids = [int(row.get("final_unit_id", -1)) for row in source_units]

    # ``final_unit_id`` is renumbered after every rebuild.  Preserve a family
    # only when all source rows carry exactly one identical positive id and
    # exactly one identical outer range.  A single structural A/B split is the
    # sole creator of a new family; neighbour rescues never synthesize a
    # composite identity from their source rows.
    family_ids, outer_range = _single_family_provenance(source_units)
    if (
        not family_ids
        and str(source_layer or "") == "fallback_structural_a_b_split"
        and len(source_units) == 1
    ):
        parent = source_units[0]
        try:
            parent_id = int(parent.get("final_unit_id", -1))
            parent_start = int(parent["start_seg_idx"])
            parent_end = int(parent["end_seg_idx"])
        except (KeyError, TypeError, ValueError):
            parent_id, parent_start, parent_end = -1, -1, -1
        if parent_id > 0 and parent_start >= 0 and parent_end >= parent_start:
            family_ids = [parent_id]
            outer_range = [parent_start, parent_end]
    result: list[dict[str, Any]] = []
    for block in blocks:
        row = _block_to_final_unit(
            unit_id=0,
            label=f"FB{int(block['start_seg_idx'])}-{int(block['end_seg_idx'])}",
            source_layer=source_layer,
            source_stage1_trend_ids=stage_ids,
            block=block,
            segment_by_idx=segment_by_idx,
            frozen=True,
        )
        row.update(
            {
                "source_final_unit_ids": source_ids,
                "fallback_repair_rule": source_layer,
                "partition_profile": str(block.get("partition_profile") or ""),
                "partition_endpoint_status": str(block.get("partition_endpoint_status") or ""),
            }
        )
        if family_ids and outer_range:
            row["fallback_structural_family_ids"] = list(family_ids)
            row["fallback_structural_outer_range"] = list(outer_range)
        result.append(row)
    return result


def _try_ggdd_five_one_three(
    indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    previous_direction: str = "",
    next_direction: str = "",
    allow_singleton: bool = True,
) -> list[dict[str, Any]] | None:
    """Narrow exception for an otherwise unsplittable nine-seg GG/DD walk."""
    if not allow_singleton:
        return None
    domain = [int(value) for value in indices if int(value) in segment_by_idx]
    if len(domain) != 9:
        return None
    left = _legal_simple_walk_candidate(
        {"center_id": -1, "parent_trend_id": -1}, domain, segment_by_idx, 0, 5
    )
    right = _legal_simple_walk_candidate(
        {"center_id": -1, "parent_trend_id": -1}, domain, segment_by_idx, 6, 3
    )
    if left is None or right is None:
        return None
    left, right = dict(left), dict(right)
    middle_idx = domain[5]
    middle_segment = segment_by_idx[middle_idx]
    middle_direction = "up" if float(middle_segment["p2"]) >= float(middle_segment["p1"]) else "down"
    if str(left["direction"]) != str(right["direction"]):
        return None
    if middle_direction == str(left["direction"]):
        return None
    if previous_direction and previous_direction == str(left["direction"]):
        return None
    if next_direction and next_direction == str(right["direction"]):
        return None
    middle = {
        "start_offset": 5,
        "end_offset": 5,
        "start_seg_idx": middle_idx,
        "end_seg_idx": middle_idx,
        "segment_indices": [middle_idx],
        "segment_count": 1,
        "direction": middle_direction,
        "strict_endpoint_extreme_score": 2,
        "strict_endpoint_extreme_level": "singleton_both_endpoints",
        "pivot_window_count": 0,
        "partition_profile": "ggdd_five_one_three_exception",
        "partition_endpoint_status": "ggdd_single_segment_turn",
    }
    for row in (left, right):
        row["partition_profile"] = "ggdd_five_one_three_exception"
        row["partition_endpoint_status"] = "short_block" if int(row["segment_count"]) == 3 else "simple_walk"
    return [left, middle, right]


def _solve_endpoint_window_with_singleton(
    indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    previous_direction: str = "",
    next_direction: str = "",
    max_output_blocks: int,
    max_singletons: int = 1,
    use_visual_endpoints: bool = False,
    allow_l1_endpoint_exceptions: bool = False,
) -> list[dict[str, Any]] | None:
    """Last-resort middle-window partition with one internal turn segment.

    This generalizes the accepted GG/DD 5+1+3 association rule without
    allowing singleton proliferation: exactly zero or one singleton may be
    used, never at a window edge, and all other blocks remain legal odd simple
    walks.  It is called only after the ordinary endpoint solver failed.
    """
    domain = [int(value) for value in indices if int(value) in segment_by_idx]
    if len(domain) < 7:
        return None
    memo: dict[tuple[int, str, int, bool], tuple[tuple[int, ...], list[dict[str, Any]]] | None] = {}

    def solve(
        offset: int,
        prior: str,
        singleton_count: int,
        previous_singleton: bool,
    ) -> tuple[tuple[int, ...], list[dict[str, Any]]] | None:
        key = (offset, prior, singleton_count, previous_singleton)
        if key in memo:
            return memo[key]
        if offset == len(domain):
            result = (0, 0, 0, 0), []
            memo[key] = result
            return result
        best: tuple[tuple[int, ...], list[dict[str, Any]]] | None = None
        for length in (1, 3, 5, 7):
            if offset + length > len(domain):
                continue
            if length == 1:
                if (
                    singleton_count >= int(max_singletons)
                    or previous_singleton
                    or offset == 0
                    or offset + 1 == len(domain)
                ):
                    continue
                row = segment_by_idx[domain[offset]]
                direction = "up" if float(row["p2"]) >= float(row["p1"]) else "down"
                candidate = {
                    "start_offset": offset,
                    "end_offset": offset,
                    "start_seg_idx": domain[offset],
                    "end_seg_idx": domain[offset],
                    "segment_indices": [domain[offset]],
                    "segment_count": 1,
                    "direction": direction,
                    "strict_endpoint_extreme_score": 2,
                    "strict_endpoint_extreme_level": "singleton_both_endpoints",
                    "pivot_window_count": 0,
                    "partition_profile": "endpoint_singleton_turn_exception",
                    "partition_endpoint_status": "singleton_turn",
                }
            else:
                raw = _legal_simple_walk_candidate(
                    {"center_id": -1, "parent_trend_id": -1},
                    domain,
                    segment_by_idx,
                    offset,
                    length,
                )
                if raw is None:
                    continue
                candidate = dict(raw)
                if use_visual_endpoints:
                    _apply_visual_endpoint_score(
                        candidate,
                        segment_by_idx,
                        apply_full_l1_fields=allow_l1_endpoint_exceptions,
                    )
                first = segment_by_idx[int(candidate["start_seg_idx"])]
                last = segment_by_idx[int(candidate["end_seg_idx"])]
                geometric_direction = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
                if str(candidate.get("direction") or "") != geometric_direction:
                    continue
                if length >= 5 and not _long_walk_endpoint_is_qualified(
                    candidate,
                    allow_first_segment_exception=allow_l1_endpoint_exceptions,
                    allow_last_segment_exception=allow_l1_endpoint_exceptions,
                ):
                    continue
                if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                    continue
                direction = str(candidate["direction"])
                candidate["partition_profile"] = "endpoint_singleton_turn_exception"
                if length < 5:
                    candidate["partition_endpoint_status"] = "short_block"
                elif int(candidate.get("strict_endpoint_extreme_score") or 0) >= 2:
                    candidate["partition_endpoint_status"] = "strict_both_endpoints"
                elif bool(candidate.get("first_segment_spans_full_range")):
                    candidate["partition_endpoint_status"] = "first_segment_spans_full_range_terminal_exception"
                else:
                    candidate["partition_endpoint_status"] = "last_segment_spans_full_range_initial_exception"
            if prior and direction == prior:
                continue
            if offset == 0 and previous_direction and direction == previous_direction:
                continue
            tail = solve(
                offset + length,
                direction,
                singleton_count + int(length == 1),
                length == 1,
            )
            if tail is None:
                continue
            blocks = [candidate, *tail[1]]
            if len(blocks) > int(max_output_blocks):
                continue
            if offset + length == len(domain) and next_direction and direction == next_direction:
                continue
            score = (
                -sum(int(row.get("segment_count") or 0) == 1 for row in blocks),
                -len(blocks),
                -sum(int(row.get("segment_count") or 0) == 3 for row in blocks),
                sum(int(row.get("pivot_window_count") or 0) for row in blocks),
                sum(int(row.get("strict_endpoint_extreme_score") or 0) for row in blocks),
            )
            if best is None or score > best[0]:
                best = (score, blocks)
        memo[key] = best
        return best

    solved = solve(0, "", 0, False)
    if solved is None or not any(int(row.get("segment_count") or 0) == 1 for row in solved[1]):
        return None
    return solved[1]


def _renumber(units: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    result = [dict(row) for row in units]
    result.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])))
    for pos, row in enumerate(result):
        row["final_unit_id"] = pos
    return result


def _reference_partition_cut_indices(
    units: Sequence[Mapping[str, Any]],
) -> tuple[int, ...]:
    """Return the exact internal cuts of the incoming baseline partition.

    A cut exists only between two contiguous baseline units.  Physical input
    edges and pre-existing gaps are deliberately excluded: neither is a
    legal reference partition boundary that a local repair should preserve.
    """
    ordered = sorted(
        (dict(row) for row in units),
        key=lambda row: (
            int(row.get("start_seg_idx", 0)),
            int(row.get("end_seg_idx", 0)),
            int(row.get("final_unit_id", 0)),
        ),
    )
    cuts: list[int] = []
    for left, right in zip(ordered, ordered[1:]):
        left_end = int(left.get("end_seg_idx", -1))
        right_start = int(right.get("start_seg_idx", -1))
        if left_end >= 0 and right_start == left_end + 1:
            cuts.append(left_end)
    return tuple(sorted(set(cuts)))


def _cut_indices_from_ranges(
    ranges: Sequence[Sequence[int]],
) -> tuple[int, ...]:
    """Return cuts from a sorted, contiguous range list."""
    result: list[int] = []
    for left, right in zip(ranges, ranges[1:]):
        if len(left) < 2 or len(right) < 2:
            continue
        left_end, right_start = int(left[1]), int(right[0])
        if right_start == left_end + 1:
            result.append(left_end)
    return tuple(sorted(set(result)))


def _reference_hard_dirty_ranges(
    units: Sequence[Mapping[str, Any]],
    audit: Mapping[str, Any],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[tuple[int, int]], set[int]]:
    """Find the L0 hard-dirty seeds in the immutable incoming partition.

    Only the user-defined structural failures open a reference window.  Minor
    endpoint diagnostics, score differences, and a legal long odd walk are
    not seeds.  The explicit count check also catches residual/non-walk rows
    that the read-only audit reports as pending rather than failed.
    """
    first_idx = min((int(value) for value in segment_by_idx), default=0)
    last_idx = max((int(value) for value in segment_by_idx), default=0)
    audit_by_range = {
        (
            int(row.get("start_seg_idx", -1)),
            int(row.get("end_seg_idx", -1)),
        ): row
        for row in audit.get("unit_audits") or []
        if isinstance(row, Mapping)
    }
    ranges: list[tuple[int, int]] = []
    positions: set[int] = set()
    ordered = sorted(
        (dict(row) for row in units),
        key=lambda row: (
            int(row.get("start_seg_idx", 0)),
            int(row.get("end_seg_idx", 0)),
            int(row.get("final_unit_id", 0)),
        ),
    )
    for position, unit in enumerate(ordered):
        start = int(unit.get("start_seg_idx", -1))
        end = int(unit.get("end_seg_idx", -1))
        if start < first_idx or end > last_idx or start > end:
            continue
        row = audit_by_range.get((start, end), {})
        issues = {
            str(value)
            for value in [
                *(row.get("issue_types") or []),
                *(row.get("structure_violations") or []),
            ]
        }
        count = int(unit.get("segment_count") or len(unit.get("segment_indices") or []))
        internal = start > first_idx and end < last_idx
        illegal_count = count < 3 or (count >= 3 and count % 2 == 0)
        hard_dirty = bool(issues.intersection(L0_V2_STRUCTURAL_ISSUES))
        if internal and illegal_count:
            hard_dirty = True
        if internal and str(unit.get("unit_type") or "") not in {"walk", "boundary_pending"}:
            # An interior residual cannot become an L1 segment.  It is an
            # explicit local dirty seed even when the audit labels it pending.
            hard_dirty = True
        if hard_dirty:
            ranges.append((start, end))
            positions.add(int(position))
    return ranges, positions


def _reference_preserved_cuts(
    units: Sequence[Mapping[str, Any]],
    *,
    dirty_positions: set[int],
) -> tuple[int, ...]:
    """Preserve every baseline cut whose two incident units are clean."""
    ordered = sorted(
        (dict(row) for row in units),
        key=lambda row: (
            int(row.get("start_seg_idx", 0)),
            int(row.get("end_seg_idx", 0)),
            int(row.get("final_unit_id", 0)),
        ),
    )
    preserved: list[int] = []
    for position, (left, right) in enumerate(zip(ordered, ordered[1:])):
        if position in dirty_positions or position + 1 in dirty_positions:
            continue
        left_end = int(left.get("end_seg_idx", -1))
        right_start = int(right.get("start_seg_idx", -1))
        if left_end >= 0 and right_start == left_end + 1:
            preserved.append(left_end)
    return tuple(sorted(set(preserved)))


def _range_overlaps_any(
    start: int,
    end: int,
    ranges: Sequence[Sequence[int]],
) -> bool:
    return any(
        int(start) <= int(raw[1]) and int(end) >= int(raw[0])
        for raw in ranges
        if len(raw) >= 2
    )


def _payload_for_audit(source: Mapping[str, Any], units: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    # The audit function already copies rows before reading them.  Avoid
    # repeatedly cloning the classifier's large nested diagnostic payload.
    return {
        "base_level": str(source.get("base_level") or "L0"),
        "rule_version": source.get("rule_version"),
        "rules": dict(source.get("rules") or {}),
        "experimental_pending_reverse_no_extreme_enabled": bool(
            source.get("experimental_pending_reverse_no_extreme_enabled") is True
        ),
        "segments": source.get("segments") or [],
        "final_units": list(units),
        "whole_priority_diagnostics": dict(
            source.get("whole_priority_diagnostics") or {}
        ),
        "third_bsp_boundary_protections": (
            source.get("third_bsp_boundary_protections") or []
        ),
    }


def _structural_family_key(unit: Mapping[str, Any]) -> tuple[int, ...]:
    family_ids, outer_range = _single_family_provenance([unit])
    if not family_ids:
        return ()
    return (int(family_ids[0]), int(outer_range[0]), int(outer_range[1]))


def _expand_over_structural_families(
    units: Sequence[Mapping[str, Any]],
    start_pos: int,
    end_pos: int,
) -> tuple[int, int]:
    """Never reopen only one child of a prior structural split.

    Endpoint repair may recombine children (the user explicitly allows that),
    but every touched structural family is admitted as a complete contiguous
    family so its outer coverage remains frozen and no orphan child is left.
    """
    start, end = int(start_pos), int(end_pos)
    changed = True
    while changed:
        changed = False
        keys = {_structural_family_key(row) for row in units[start : end + 1]}
        keys.discard(())
        for key in keys:
            positions = [i for i, row in enumerate(units) if _structural_family_key(row) == key]
            if not positions:
                continue
            new_start, new_end = min(start, min(positions)), max(end, max(positions))
            if (new_start, new_end) != (start, end):
                start, end = new_start, new_end
                changed = True
    return start, end


def _family_ids(unit: Mapping[str, Any]) -> list[int]:
    """Return normalized structural-family ids for one repaired unit."""
    family_ids, _ = _single_family_provenance([unit])
    return family_ids


def _family_outer_range(units: Sequence[Mapping[str, Any]]) -> list[int]:
    _, outer_range = _single_family_provenance(units)
    return outer_range


def _strict_unit_indices(unit: Mapping[str, Any]) -> list[int] | None:
    try:
        start = int(unit["start_seg_idx"])
        end = int(unit["end_seg_idx"])
        indices = [int(value) for value in unit.get("segment_indices") or []]
    except (KeyError, TypeError, ValueError):
        return None
    expected = list(range(start, end + 1))
    return indices if indices == expected else None


def _exact_unit_coverage(
    before: Sequence[Mapping[str, Any]],
    after: Sequence[Mapping[str, Any]],
) -> bool:
    before_indices = [int(value) for row in before for value in row.get("segment_indices") or []]
    after_indices = [int(value) for row in after for value in row.get("segment_indices") or []]
    return (
        before_indices == after_indices
        and len(after_indices) == len(set(after_indices))
    )


def _adjacent_walk_directions_alternate(units: Sequence[Mapping[str, Any]]) -> bool:
    walks = [row for row in units if str(row.get("unit_type") or "") == "walk"]
    return all(
        str(left.get("direction") or "").lower() != str(right.get("direction") or "").lower()
        for left, right in zip(walks, walks[1:])
    )


def _structural_l0_window_candidates(
    units: Sequence[Mapping[str, Any]],
    *,
    target_pos: int,
) -> list[tuple[int, int, int]]:
    """Yield progressive complete-neighbour windows around one L0 target."""
    raw_windows = [
        (int(target_pos), int(target_pos), 0),
        (int(target_pos), int(target_pos) + 1, 1),
        (int(target_pos) - 1, int(target_pos), 1),
        (int(target_pos) - 1, int(target_pos) + 1, 1),
        (int(target_pos) - 2, int(target_pos) + 2, 2),
        (int(target_pos) - 3, int(target_pos) + 3, 3),
    ]
    result: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int]] = set()
    for raw_start, raw_end, radius in raw_windows:
        if not units:
            continue
        start = max(0, raw_start)
        end = min(len(units) - 1, raw_end)
        if start > end or not (start <= target_pos <= end):
            continue
        start, end = _expand_over_structural_families(units, start, end)
        if start < 0 or end >= len(units) or start > end:
            continue
        if any(
            int(left.get("end_seg_idx", -1)) + 1
            != int(right.get("start_seg_idx", -2))
            for left, right in zip(units[start : end + 1], units[start + 1 : end + 1])
        ):
            continue
        if any(_l0_unit_is_protected(row) for row in units[start : end + 1]):
            continue
        key = (start, end)
        if key in seen:
            continue
        seen.add(key)
        result.append((start, end, int(radius)))
    return result


def _mark_l0_structural_blocked(
    unit: Mapping[str, Any],
    *,
    issue_types: Sequence[str],
    reason: str,
) -> dict[str, Any]:
    """Keep one continuous original unit while closing recursive projection."""
    row = dict(unit)
    normalized = list(dict.fromkeys(str(value) for value in issue_types if str(value)))
    row["recursive_projection_blocked"] = True
    row["is_sure"] = False
    row["recursive_projection_block_reason"] = str(reason)
    row["recursive_projection_block_issue_types"] = normalized
    row["structural_repair_blocked"] = True
    row["structural_repair_block_reason"] = str(reason)
    return row


def _repair_l0_structural_target(
    units: Sequence[Mapping[str, Any]],
    *,
    target_pos: int,
    source_final_unit_id: int,
    source: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    before_audit: Mapping[str, Any],
    reference_cut_indices: Sequence[int] = (),
    preserved_cut_indices: Sequence[int] = (),
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Repair one L0 structural target using progressive full-cover windows."""
    original_units = [dict(row) for row in units]
    if target_pos < 0 or target_pos >= len(original_units):
        return original_units, None
    target = original_units[target_pos]
    audit_row = next(
        (
            row
            for row in before_audit.get("unit_audits") or []
            if int(row.get("final_unit_id", -1)) == int(source_final_unit_id)
        ),
        None,
    )
    audit_row = audit_row or {}
    target_issues = [
        str(value)
        for value in [
            *(audit_row.get("issue_types") or []),
            *(audit_row.get("structure_violations") or []),
        ]
        if str(value) in L0_V2_STRUCTURAL_ISSUES
    ]
    target_count = int(target.get("segment_count") or len(target.get("segment_indices") or []))
    if not target_issues and (target_count < 3 or target_count % 2 == 0):
        target_issues = ["illegal_segment_count"]
    for start_pos, end_pos, radius in _structural_l0_window_candidates(
        original_units,
        target_pos=target_pos,
    ):
        source_units = original_units[start_pos : end_pos + 1]
        domain = [
            int(value)
            for row in source_units
            for value in row.get("segment_indices") or []
        ]
        if not domain or domain != list(range(domain[0], domain[-1] + 1)):
            continue
        # A self-window only needs to produce a legal replacement; a widened
        # neighbour window may likewise settle with two blocks.  The old
        # three-block minimum was the source of needless over-splitting.
        min_blocks = 1 if start_pos == target_pos and end_pos == target_pos else 2
        previous_direction = _direction_guard(original_units, start_pos - 1)
        next_direction = _direction_guard(original_units, end_pos + 1)
        max_blocks = max(
            len(source_units) + 4,
            len(domain) // 3,
            min_blocks,
        )
        blocks = _solve_window(
            domain,
            segment_by_idx=segment_by_idx,
            previous_direction=previous_direction,
            next_direction=next_direction,
            strict_long_endpoints=False,
            max_output_blocks=max_blocks,
            allow_long_blocks=True,
            use_visual_endpoints=False,
            enforce_l0_structure=True,
            reference_cut_indices=reference_cut_indices,
            preserved_cut_indices=preserved_cut_indices,
        )
        if blocks is None or len(blocks) < min_blocks:
            continue
        source_layer = (
            "fallback_structural_a_b_split"
            if start_pos == target_pos and end_pos == target_pos
            else "fallback_structural_neighbor_repartition"
        )
        accepted = _structural_trial_acceptance(
            units=original_units,
            start_pos=start_pos,
            end_pos=end_pos,
            blocks=blocks,
            source_units=source_units,
            source=source,
            segment_by_idx=segment_by_idx,
            before_audit=before_audit,
            source_layer=source_layer,
        )
        if accepted is None:
            continue
        trial_units, event = accepted
        event["repair_type"] = (
            "structural_a_b_split"
            if source_layer == "fallback_structural_a_b_split"
            else "structural_neighbor_repartition"
        )
        event["source_final_unit_id"] = int(source_final_unit_id)
        event["rescue_radius"] = int(radius)
        event["target_segment_count"] = int(target_count)
        event["target_issue_types"] = list(target_issues)
        return trial_units, event

    # Keep the original contiguous target span and make the recursive stop
    # explicit.  No synthetic gap, singleton, or middle boundary is emitted.
    blocked = _mark_l0_structural_blocked(
        target,
        issue_types=target_issues or ["structural_repair_unresolved"],
        reason="l0_structural_repair_unresolved",
    )
    retained = [*original_units[:target_pos], blocked, *original_units[target_pos + 1 :]]
    return _renumber(retained), {
        "repair_type": "structural_unresolved",
        "source_final_unit_id": int(source_final_unit_id),
        "source_range": [
            int(target.get("start_seg_idx", -1)),
            int(target.get("end_seg_idx", -1)),
        ],
        "replacement_ranges": [
            [
                int(blocked.get("start_seg_idx", -1)),
                int(blocked.get("end_seg_idx", -1)),
            ]
        ],
        "recursive_projection_blocked": True,
        "recursive_projection_block_reason": "l0_structural_repair_unresolved",
        "structural_issue_types": list(target_issues),
    }


def _select_max_non_overlapping_triplets(
    candidates: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Choose a deterministic maximum-cardinality non-overlapping set.

    Candidate windows are collected from one immutable snapshot.  Sliding
    windows can overlap, so a left-to-right greedy choice would make the
    result depend on iteration order.  This small weighted-interval DP first
    maximizes the number of coarsenings, then covered segment count, and finally
    chooses the lexicographically earliest start positions.
    """
    ordered = sorted(
        (dict(candidate) for candidate in candidates),
        key=lambda row: (int(row["end_pos"]), int(row["start_pos"])),
    )
    if not ordered:
        return []

    def state_key(state: Sequence[Mapping[str, Any]]) -> tuple[Any, ...]:
        starts = tuple(-int(row["start_pos"]) for row in sorted(state, key=lambda item: int(item["start_pos"])))
        covered = sum(len(row.get("domain") or []) for row in state)
        return (len(state), covered, starts)

    best: list[list[dict[str, Any]]] = [[]]
    for index, candidate in enumerate(ordered, start=1):
        predecessor = 0
        for prior_index, prior in enumerate(ordered[: index - 1], start=1):
            if int(prior["end_pos"]) < int(candidate["start_pos"]):
                predecessor = prior_index
        without = best[index - 1]
        with_candidate = [*best[predecessor], candidate]
        best.append(with_candidate if state_key(with_candidate) > state_key(without) else without)
    return sorted(best[-1], key=lambda row: int(row["start_pos"]))


def _coarsen_fallback_family_triplets(
    units: Sequence[Mapping[str, Any]],
    *,
    source: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    producer_events: Sequence[Mapping[str, Any]] = (),
    reference_dirty_ranges: Sequence[Sequence[int]] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Coarsen validated D-U-D/U-D-U triplets inside one structural family.

    The candidate enumeration and all audits operate on an immutable snapshot;
    selected replacements are then applied right-to-left.  This prevents one
    accepted merge from changing the eligibility of a neighboring candidate.
    """
    source_level = str(source.get("base_level") or "").upper()
    if source_level not in COARSENING_SOURCE_LEVELS:
        return [dict(row) for row in units], []
    use_visual_endpoints = False
    snapshot = [dict(row) for row in units]
    baseline_audit = audit_final_same_level_walks(_payload_for_audit(source, snapshot))
    baseline_fail_count = int(baseline_audit.get("fail_count") or 0)
    max_input_idx = max((int(row["idx"]) for row in segment_by_idx.values()), default=-1)
    candidates: list[dict[str, Any]] = []
    for start_pos in range(max(0, len(snapshot) - 2)):
        triplet = snapshot[start_pos : start_pos + 3]
        if len(triplet) != 3:
            continue
        if any(str(row.get("unit_type") or "") != "walk" for row in triplet):
            continue
        if any(int(row.get("segment_count") or len(row.get("segment_indices") or [])) < 3 for row in triplet):
            continue
        if any(
            bool(
                row.get("single_segment_turn")
                or row.get("ggdd_single_segment_turn")
                or row.get("endpoint_single_segment_turn")
            )
            for row in triplet
        ):
            continue
        triplet_indices = [_strict_unit_indices(row) for row in triplet]
        if any(indices is None or len(indices) < 3 for indices in triplet_indices):
            continue
        family_keys = [_structural_family_key(row) for row in triplet]
        if not family_keys[0] or family_keys[0] != family_keys[1] or family_keys[1] != family_keys[2]:
            continue
        family_ids = _family_ids(triplet[0])
        outer_range = _family_outer_range(triplet)
        if len(family_ids) != 1 or family_ids[0] <= 0 or len(outer_range) != 2:
            continue
        if outer_range[1] >= max_input_idx:
            continue
        if any(_family_ids(row) != family_ids or _family_outer_range([row]) != outer_range for row in triplet):
            continue
        directions = tuple(str(row.get("direction") or "").lower() for row in triplet)
        if directions not in {("down", "up", "down"), ("up", "down", "up")}:
            continue
        if any(
            int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2))
            for left, right in zip(triplet, triplet[1:])
        ):
            continue
        domain = [int(value) for indices in triplet_indices for value in (indices or [])]
        expected_domain = list(
            range(int(triplet[0]["start_seg_idx"]), int(triplet[-1]["end_seg_idx"]) + 1)
        )
        if domain != expected_domain or len(domain) != len(set(domain)):
            continue
        if reference_dirty_ranges and not _range_overlaps_any(
            int(expected_domain[0]),
            int(expected_domain[-1]),
            reference_dirty_ranges,
        ):
            # A producer event can authorize ownership, but it cannot open a
            # reference-clean triplet merely because the three rows share a
            # historical family id.
            continue
        triplet_ranges = [
            [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
            for row in triplet
        ]
        matching_event: Mapping[str, Any] | None = None
        matching_event_id = ""
        for raw_event in producer_events or ():
            validated = _validated_narrow_l0_event(
                raw_event,
                segment_by_idx=segment_by_idx,
            )
            if validated is None:
                continue
            event_type, event_range, event_sources, event_replacements, _, _ = validated
            if (
                event_range == [expected_domain[0], expected_domain[-1]]
                and event_replacements == triplet_ranges
                and event_sources == triplet_ranges
            ):
                matching_event = raw_event
                matching_event_id = str(raw_event.get("repair_event_id") or "")
                break
        # Family metadata alone is not authorization to coarsen.  The three
        # children must be the exact, complete replacement set of one verified
        # structural producer event.
        if matching_event is None:
            continue
        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain,
            segment_by_idx,
            0,
            len(domain),
        )
        if candidate is None:
            continue
        candidate = dict(candidate)
        if use_visual_endpoints:
            _apply_visual_endpoint_score(candidate, segment_by_idx)
        first = segment_by_idx[int(candidate["start_seg_idx"])]
        last = segment_by_idx[int(candidate["end_seg_idx"])]
        geometric_direction = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
        if str(candidate.get("direction") or "") != geometric_direction:
            continue
        if not (
            int(outer_range[0]) <= int(candidate["start_seg_idx"])
            and int(candidate["end_seg_idx"]) <= int(outer_range[1])
        ):
            continue
        if str(candidate.get("direction") or "").lower() not in {directions[0], directions[2]}:
            continue
        if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
            continue
        previous_direction = _direction_guard(snapshot, start_pos - 1)
        next_direction = _direction_guard(snapshot, start_pos + 3)
        if (previous_direction and previous_direction.lower() == str(candidate["direction"]).lower()) or (
            next_direction and next_direction.lower() == str(candidate["direction"]).lower()
        ):
            continue
        source_for_rebuild = [dict(row) for row in triplet]
        if family_ids:
            for row in source_for_rebuild:
                row.setdefault("fallback_structural_family_ids", list(family_ids))
                if outer_range:
                    row.setdefault("fallback_structural_outer_range", list(outer_range))
        replacement_rows = _rebuild_units(
            [candidate],
            source_units=source_for_rebuild,
            segment_by_idx=segment_by_idx,
            source_layer="fallback_family_triplet_coarsen",
        )
        if len(replacement_rows) != 1:
            continue
        replacement = replacement_rows[0]
        trial_units = [*snapshot[:start_pos], replacement, *snapshot[start_pos + 3 :]]
        trial_units = _renumber(trial_units)
        trial_audit = audit_final_same_level_walks(_payload_for_audit(source, trial_units))
        merged_audit = next(
            (
                row
                for row in trial_audit.get("unit_audits") or []
                if int(row.get("start_seg_idx", -1)) == int(candidate["start_seg_idx"])
                and int(row.get("end_seg_idx", -1)) == int(candidate["end_seg_idx"])
            ),
            None,
        )
        if not merged_audit or str(merged_audit.get("status") or "") != "pass":
            continue
        if int(trial_audit.get("fail_count") or 0) > baseline_fail_count:
            continue
        candidates.append(
            {
                "start_pos": int(start_pos),
                "end_pos": int(start_pos + 2),
                "domain": domain,
                "replacement": replacement,
                "source_ranges": [
                    [int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in triplet
                ],
                "family_ids": family_ids,
                "outer_range": outer_range,
                "event_id": matching_event_id,
                "event_source_type": str(matching_event.get("event_source_type") or ""),
            }
        )

    selected = _select_max_non_overlapping_triplets(candidates)
    if not selected:
        return snapshot, []
    result = snapshot
    for candidate in reversed(selected):
        start_pos, end_pos = int(candidate["start_pos"]), int(candidate["end_pos"])
        result[start_pos : end_pos + 1] = [dict(candidate["replacement"])]
    result = _renumber(result)
    # Re-audit the complete selected batch.  A candidate can be safe in
    # isolation yet interact with another replacement through coverage or
    # neighbour direction, so reject the whole batch conservatively if any
    # global invariant changes.
    if not _exact_unit_coverage(snapshot, result):
        return snapshot, []
    if not _adjacent_walk_directions_alternate(result):
        return snapshot, []
    final_audit = audit_final_same_level_walks(_payload_for_audit(source, result))
    if int(final_audit.get("fail_count") or 0) > baseline_fail_count:
        return snapshot, []
    for candidate in selected:
        replacement_range = (
            int(candidate["replacement"]["start_seg_idx"]),
            int(candidate["replacement"]["end_seg_idx"]),
        )
        merged_audit = next(
            (
                row
                for row in final_audit.get("unit_audits") or []
                if int(row.get("start_seg_idx", -1)) == replacement_range[0]
                and int(row.get("end_seg_idx", -1)) == replacement_range[1]
                and str(row.get("source_layer") or "") == "fallback_family_triplet_coarsen"
            ),
            None,
        )
        if not merged_audit or str(merged_audit.get("status") or "") != "pass":
            return snapshot, []
    repairs = [
        {
            "repair_type": "family_triplet_coarsen",
            "source_ranges": [list(row) for row in candidate["source_ranges"]],
            "replacement_range": [
                int(candidate["replacement"]["start_seg_idx"]),
                int(candidate["replacement"]["end_seg_idx"]),
            ],
            "family_ids": list(candidate["family_ids"]),
            "outer_range": list(candidate["outer_range"]),
            "event_id": str(candidate.get("event_id") or ""),
            "event_source_type": str(candidate.get("event_source_type") or ""),
        }
        for candidate in selected
    ]
    return result, repairs


def repair_final_same_level_walks(
    same_level_payload: Mapping[str, Any],
    *,
    _endpoint_round: int = 0,
) -> dict[str, Any]:
    """Apply structural repair first, then endpoint repair, in frozen windows."""
    # A V9 partition has already been selected under the global objective.
    # Re-running V8 reference-cut/endpoint repair would undo whole priority.
    from .l0_whole_priority import RULE_VERSION, audit_without_legacy_repair
    if same_level_payload.get("rule_version") == RULE_VERSION:
        return audit_without_legacy_repair(same_level_payload)
    # Only these two surfaces are required.  Copying the complete classifier
    # payload (centers, all intermediate stages and diagnostics) at every
    # recursive level was both slow and memory-heavy.
    source = {
        "base_level": str(same_level_payload.get("base_level") or "L0"),
        "segments": [dict(row) for row in same_level_payload.get("segments") or []],
        "final_units": [dict(row) for row in same_level_payload.get("final_units") or []],
        # Preserve the producer's event stream as immutable input.  Only the
        # narrow structural event patch below may consume it; endpoint and
        # unresolved-bridge events remain diagnostics and are never replayed.
        "final_assembly_repairs": deepcopy(
            same_level_payload.get("final_assembly_repairs") or []
        ),
    }
    source_units = _renumber(source.get("final_units") or [])
    segments = [dict(row) for row in source.get("segments") or []]
    segment_by_idx = {int(row["idx"]): row for row in segments}
    is_l0 = str(source["base_level"]).upper() == "L0"
    is_l1 = str(source["base_level"]).upper() == "L1"
    use_visual_endpoints = not is_l0
    units = [dict(row) for row in source_units]
    repairs: list[dict[str, Any]] = []
    units = _renumber(units)
    # V8 reference-cut gate: the incoming final-unit partition is the only
    # baseline.  Determine hard-dirty seeds before any repair can mutate a
    # unit, then freeze all unrelated reference cuts as solver hard bounds.
    reference_cut_indices: tuple[int, ...] = ()
    reference_preserved_cut_indices: tuple[int, ...] = ()
    reference_dirty_ranges: list[tuple[int, int]] = []
    reference_dirty_positions: set[int] = set()
    reference_clean_ranges: set[tuple[int, int]] = set()
    reference_clean_units_by_range: dict[tuple[int, int], dict[str, Any]] = {}
    if is_l0:
        reference_units = [dict(row) for row in units]
        reference_cut_indices = _reference_partition_cut_indices(reference_units)
        reference_audit = audit_final_same_level_walks(
            _payload_for_audit(source, reference_units)
        )
        reference_dirty_ranges, reference_dirty_positions = _reference_hard_dirty_ranges(
            reference_units,
            reference_audit,
            segment_by_idx=segment_by_idx,
        )
        reference_preserved_cut_indices = _reference_preserved_cuts(
            reference_units,
            dirty_positions=reference_dirty_positions,
        )
        for position, row in enumerate(reference_units):
            if position not in reference_dirty_positions:
                key = (
                    int(row.get("start_seg_idx", -1)),
                    int(row.get("end_seg_idx", -1)),
                )
                reference_clean_ranges.add(key)
                reference_clean_units_by_range[key] = deepcopy(row)
    # Pass 0: internal uncovered fragments are not allowed to survive into a
    # higher level. Re-associate them with a minimal neighbouring window. A
    # genuine one-atom turn between two same-direction walks is retained as
    # the already accepted controlled singleton exception.
    residual_ranges = [
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in units
        if str(row.get("unit_type") or "") not in {"walk", "boundary_pending"}
        and int(row.get("start_seg_idx", -1)) > 1
        and int(row.get("end_seg_idx", -1)) < len(segments)
        and not is_l0
    ]
    for target_start, target_end in sorted(residual_ranges, reverse=True):
        pos = next(
            (
                i
                for i, row in enumerate(units)
                if int(row.get("start_seg_idx", -1)) == target_start
                and int(row.get("end_seg_idx", -1)) == target_end
            ),
            None,
        )
        if pos is None or pos == 0 or pos + 1 >= len(units):
            continue
        residual = units[pos]
        residual_indices = [int(value) for value in residual.get("segment_indices") or []]
        if len(residual_indices) == 1 and not is_l0:
            atom = segment_by_idx[residual_indices[0]]
            geometry = "up" if float(atom["p2"]) >= float(atom["p1"]) else "down"
            left_direction = str(units[pos - 1].get("direction") or "")
            right_direction = str(units[pos + 1].get("direction") or "")
            if left_direction == right_direction and geometry != left_direction:
                residual.update(
                    {
                        "unit_type": "walk",
                        "direction": geometry,
                        "endpoint_single_segment_turn": True,
                        "single_segment_turn": True,
                        "source_layer": "fallback_endpoint_singleton_repartition",
                    }
                )
                repairs.append(
                    {
                        "repair_type": "internal_residual_singleton_turn",
                        "source_range": [target_start, target_end],
                    }
                )
                continue
        windows = [(pos, pos + 1), (pos - 1, pos), (pos - 1, pos + 1)]
        if pos > 1 and pos + 2 < len(units):
            windows.append((pos - 2, pos + 2))
        chosen_residual: tuple[int, int, list[dict[str, Any]], bool] | None = None
        for start_pos, end_pos in windows:
            window = units[start_pos : end_pos + 1]
            domain = [int(value) for row in window for value in row.get("segment_indices") or []]
            # A boundary-pending predecessor is not a confirmed walk and
            # therefore must not act as an alternating-direction guard.  Its
            # provisional direction is an input-tail hint only; treating it
            # as frozen here can reject the legal prefix partition that
            # follows a quarantined boundary.
            previous_direction = (
                str(units[start_pos - 1].get("direction") or "")
                if start_pos > 0
                and str(units[start_pos - 1].get("unit_type") or "") == "walk"
                else ""
            )
            next_direction = _direction_guard(units, end_pos + 1)
            blocks = _solve_window(
                domain,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                strict_long_endpoints=True,
                max_output_blocks=max(len(window) + 2, len(domain) // 3),
                allow_long_blocks=True,
                use_visual_endpoints=use_visual_endpoints,
                allow_l1_endpoint_exceptions=is_l1,
            )
            used_singletons = False
            if blocks is None and not is_l0:
                blocks = _solve_endpoint_window_with_singleton(
                    domain,
                    segment_by_idx=segment_by_idx,
                    previous_direction=previous_direction,
                    next_direction=next_direction,
                    max_output_blocks=max(len(window) + 2, len(domain) // 3),
                    max_singletons=2,
                    use_visual_endpoints=use_visual_endpoints,
                    allow_l1_endpoint_exceptions=is_l1,
                )
                used_singletons = blocks is not None
            if is_l0 and blocks is not None and any(
                int(row.get("segment_count") or 0) == 1 for row in blocks
            ):
                blocks = None
                used_singletons = False
            if blocks is not None:
                chosen_residual = (start_pos, end_pos, blocks, used_singletons)
                break
        if chosen_residual is None:
            repairs.append({"repair_type": "internal_residual_unresolved", "source_range": [target_start, target_end]})
            continue
        start_pos, end_pos, blocks, used_singletons = chosen_residual
        old = units[start_pos : end_pos + 1]
        rebuilt = _rebuild_units(
            blocks,
            source_units=old,
            segment_by_idx=segment_by_idx,
            source_layer="fallback_internal_residual_repartition",
        )
        if used_singletons:
            for child in rebuilt:
                if int(child.get("segment_count") or 0) == 1:
                    child["unit_type"] = "walk"
                    child["endpoint_single_segment_turn"] = True
                    child["single_segment_turn"] = True
                    child["source_layer"] = "fallback_endpoint_singleton_repartition"
        units[start_pos : end_pos + 1] = rebuilt
        units = _renumber(units)
        repairs.append(
            {
                "repair_type": "internal_residual_repartition",
                "source_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in old],
                "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                "used_singleton_exception": used_singletons,
            }
        )

    units = _renumber(units)
    before_audit = audit_final_same_level_walks(_payload_for_audit(source, units))
    structural_fail_ids: set[int] = set()
    for row in before_audit.get("failed_units") or []:
        issue_types = {
            str(value)
            for value in [
                *(row.get("issue_types") or []),
                *(row.get("structure_violations") or []),
            ]
        }
        if STRUCTURAL_ISSUES.intersection(issue_types):
            structural_fail_ids.add(int(row["final_unit_id"]))
            continue
        if not is_l0:
            continue
        # L0 has no singleton exception.  Internal short/even units are
        # structural targets even when the audit reports only the generic
        # formal-count issue.
        start = int(row.get("start_seg_idx", -1))
        end = int(row.get("end_seg_idx", -1))
        count = int(row.get("segment_count") or 0)
        if (
            start > min(segment_by_idx, default=0)
            and end < max(segment_by_idx, default=0)
            and count < 3
        ) or (
            count >= 3
            and count % 2 == 0
            and start > min(segment_by_idx, default=0)
            and end < max(segment_by_idx, default=0)
        ):
            structural_fail_ids.add(int(row["final_unit_id"]))
    if is_l0:
        # A residual/boundary row is reported as ``pending`` by the read-only
        # audit, but an internal singleton/even span is still an L0 structural
        # target.  Inspect the source units explicitly so it cannot slip into
        # L1 merely because its unit_type is not ``walk``.
        first_idx = min(segment_by_idx, default=0)
        last_idx = max(segment_by_idx, default=0)
        for row in units:
            start = int(row.get("start_seg_idx", -1))
            end = int(row.get("end_seg_idx", -1))
            count = int(row.get("segment_count") or len(row.get("segment_indices") or []))
            if (
                str(row.get("unit_type") or "") != "boundary_pending"
                and first_idx < start
                and end < last_idx
                and (count < 3 or (count >= 3 and count % 2 == 0))
            ):
                structural_fail_ids.add(int(row.get("final_unit_id", -1)))
        # The reference gate opens only the original hard-dirty seeds.  A
        # clean unit that happens to acquire an endpoint/diagnostic flag from
        # a later audit is not allowed to become a new structural target.
        if reference_dirty_ranges:
            structural_fail_ids = {
                int(row.get("final_unit_id", -1))
                for row in before_audit.get("unit_audits") or []
                if _range_overlaps_any(
                    int(row.get("start_seg_idx", -1)),
                    int(row.get("end_seg_idx", -1)),
                    reference_dirty_ranges,
                )
                and int(row.get("final_unit_id", -1)) in structural_fail_ids
            }

    # Pass 1: each A/B failure is split strictly inside its accepted outer
    # boundary.  Neighbouring accepted units are direction guards only.
    for original_id in sorted(structural_fail_ids, reverse=True):
        pos = next(
            (
                i
                for i, row in enumerate(units)
                if int(row.get("final_unit_id", -1)) == original_id
                and str(row.get("source_layer") or "") != "fallback_structural_a_b_split"
                and not (is_l0 and _l0_unit_is_protected(row))
            ),
            None,
        )
        if pos is None:
            continue
        unit = units[pos]
        if is_l0:
            current_before_audit = audit_final_same_level_walks(
                _payload_for_audit(source, units)
            )
            units, structural_event = _repair_l0_structural_target(
                units,
                target_pos=pos,
                source_final_unit_id=original_id,
                source=source,
                segment_by_idx=segment_by_idx,
                before_audit=current_before_audit,
                reference_cut_indices=reference_cut_indices,
                preserved_cut_indices=reference_preserved_cut_indices,
            )
            if structural_event is not None:
                repairs.append(structural_event)
            continue
        indices = [int(value) for value in unit.get("segment_indices") or []]
        previous_direction = _direction_guard(units, pos - 1)
        next_direction = _direction_guard(units, pos + 1)
        blocks = _solve_window(
            indices,
            segment_by_idx=segment_by_idx,
            previous_direction=previous_direction,
            next_direction=next_direction,
            strict_long_endpoints=False,
            max_output_blocks=5,
            use_visual_endpoints=use_visual_endpoints,
            allow_l1_endpoint_exceptions=is_l1,
        )
        used_singleton_exception = False
        if (
            not is_l0
            and
            str(unit.get("source_layer") or "")
            in {"fallback_endpoint_repartition", "fallback_false_opposite_bridge_collapse"}
            and blocks is not None
            and any(
            int(row.get("segment_count") or 0) >= 5
            and int(row.get("strict_endpoint_extreme_score") or 0) < 2
            and not (
                is_l1
                and _long_walk_endpoint_is_qualified(
                    row,
                    allow_first_segment_exception=True,
                    allow_last_segment_exception=True,
                )
            )
            for row in blocks
            )
        ):
            strict_singleton_blocks = _solve_endpoint_window_with_singleton(
                indices,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                max_output_blocks=5,
                max_singletons=2,
                use_visual_endpoints=use_visual_endpoints,
                allow_l1_endpoint_exceptions=is_l1,
            )
            if strict_singleton_blocks is not None:
                blocks = strict_singleton_blocks
                used_singleton_exception = True
        if blocks is None:
            blocks = _try_ggdd_five_one_three(
                indices,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                allow_singleton=not is_l0,
            )
            used_singleton_exception = blocks is not None
        if blocks is None and not is_l0:
            blocks = _solve_endpoint_window_with_singleton(
                indices,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                max_output_blocks=5,
                use_visual_endpoints=use_visual_endpoints,
                allow_l1_endpoint_exceptions=is_l1,
            )
            used_singleton_exception = blocks is not None
        if is_l0 and blocks is not None and any(
            int(row.get("segment_count") or 0) == 1 for row in blocks
        ):
            blocks = None
            used_singleton_exception = False
        if blocks is None or len(blocks) < 3:
            # The parent alone has no legal alternating decomposition. Open
            # progressively wider complete-neighbour windows while freezing
            # each window's outer coverage. Long complex blocks often need
            # more than the historical seven-output cap.
            rescue_choice: tuple[int, int, list[dict[str, Any]], list[dict[str, Any]], bool] | None = None
            for radius in (1, 2, 3):
                rescue_start, rescue_end = max(0, pos - radius), min(len(units) - 1, pos + radius)
                rescue_start, rescue_end = _expand_over_structural_families(units, rescue_start, rescue_end)
                rescue_units = units[rescue_start : rescue_end + 1]
                rescue_domain = [
                    int(value)
                    for row in rescue_units
                    for value in row.get("segment_indices") or []
                ]
                rescue_previous = str(units[rescue_start - 1].get("direction") or "") if rescue_start > 0 else ""
                rescue_next = str(units[rescue_end + 1].get("direction") or "") if rescue_end + 1 < len(units) else ""
                max_blocks = max(len(rescue_units) + 4, len(rescue_domain) // 3)
                rescue_blocks = _solve_window(
                    rescue_domain,
                    segment_by_idx=segment_by_idx,
                    previous_direction=rescue_previous,
                    next_direction=rescue_next,
                    strict_long_endpoints=False,
                    max_output_blocks=max_blocks,
                    use_visual_endpoints=use_visual_endpoints,
                    reference_cut_indices=(reference_cut_indices if is_l0 else ()),
                    preserved_cut_indices=(
                        reference_preserved_cut_indices if is_l0 else None
                    ),
                    allow_l1_endpoint_exceptions=is_l1,
                )
                rescue_singletons = False
                if (
                    not is_l0
                    and
                    str(unit.get("source_layer") or "")
                    in {"fallback_endpoint_repartition", "fallback_false_opposite_bridge_collapse"}
                    and rescue_blocks is not None
                    and any(
                    int(row.get("segment_count") or 0) >= 5
                    and int(row.get("strict_endpoint_extreme_score") or 0) < 2
                    and not (
                        is_l1
                        and _long_walk_endpoint_is_qualified(
                            row,
                            allow_first_segment_exception=True,
                            allow_last_segment_exception=True,
                        )
                    )
                    for row in rescue_blocks
                    )
                ):
                    strict_rescue = _solve_endpoint_window_with_singleton(
                        rescue_domain,
                        segment_by_idx=segment_by_idx,
                        previous_direction=rescue_previous,
                        next_direction=rescue_next,
                        max_output_blocks=max_blocks,
                        max_singletons=2,
                        use_visual_endpoints=use_visual_endpoints,
                        allow_l1_endpoint_exceptions=is_l1,
                    )
                    if strict_rescue is not None:
                        rescue_blocks = strict_rescue
                        rescue_singletons = True
                if rescue_blocks is None and not is_l0:
                    rescue_blocks = _solve_endpoint_window_with_singleton(
                        rescue_domain,
                        segment_by_idx=segment_by_idx,
                        previous_direction=rescue_previous,
                        next_direction=rescue_next,
                        max_output_blocks=max_blocks,
                        max_singletons=2,
                        use_visual_endpoints=use_visual_endpoints,
                        allow_l1_endpoint_exceptions=is_l1,
                    )
                    rescue_singletons = rescue_blocks is not None
                if is_l0 and rescue_blocks is not None and any(
                    int(row.get("segment_count") or 0) == 1 for row in rescue_blocks
                ):
                    rescue_blocks = None
                    rescue_singletons = False
                if rescue_blocks is not None and len(rescue_blocks) >= 3:
                    rescue_choice = (rescue_start, rescue_end, rescue_units, rescue_blocks, rescue_singletons)
                    break
            if rescue_choice is None:
                rescue_blocks = None
                rescue_units = []
                rescue_singletons = False
            else:
                rescue_start, rescue_end, rescue_units, rescue_blocks, rescue_singletons = rescue_choice
            if rescue_blocks is None or len(rescue_blocks) < 3:
                repairs.append({"repair_type": "structural_unresolved", "source_final_unit_id": original_id})
                continue
            rebuilt = _rebuild_units(
                rescue_blocks,
                source_units=rescue_units,
                segment_by_idx=segment_by_idx,
                source_layer="fallback_structural_neighbor_repartition",
            )
            if rescue_singletons:
                for child in rebuilt:
                    if int(child.get("segment_count") or 0) == 1:
                        child["unit_type"] = "walk"
                        child["ggdd_single_segment_turn"] = True
                        # Audit treats this same controlled structural fallback
                        # as the established A/B singleton exception.
                        child["source_layer"] = "fallback_structural_a_b_split"
            units[rescue_start : rescue_end + 1] = rebuilt
            repairs.append(
                _build_structural_repair_event(
                    source_units=rescue_units,
                    replacement_units=rebuilt,
                    source_layer="fallback_structural_neighbor_repartition",
                    repair_type="structural_neighbor_repartition",
                    extra={
                        "source_final_unit_id": original_id,
                        "used_singleton_exception": rescue_singletons,
                    },
                )
            )
            continue
        rebuilt = _rebuild_units(
            blocks,
            source_units=[unit],
            segment_by_idx=segment_by_idx,
            source_layer="fallback_structural_a_b_split",
        )
        if used_singleton_exception:
            for child in rebuilt:
                if int(child.get("segment_count") or 0) == 1:
                    child["unit_type"] = "walk"
                    child["ggdd_single_segment_turn"] = True
                    child["fallback_repair_rule"] = "ggdd_structural_singleton_turn_exception"
        units[pos : pos + 1] = rebuilt
        repairs.append(
            _build_structural_repair_event(
                source_units=[unit],
                replacement_units=rebuilt,
                source_layer="fallback_structural_a_b_split",
                repair_type="structural_a_b_split",
                extra={
                    "source_final_unit_id": original_id,
                    "used_ggdd_five_one_three_exception": bool(used_singleton_exception),
                },
            )
        )

    units = _renumber(units)
    structural_audit = audit_final_same_level_walks(_payload_for_audit(source, units))

    # Pass1 is the structural producer boundary.  Only after it has consumed
    # the current audit may an explicit, complete producer event be replayed;
    # endpoint repair must never manufacture or consume a split event.
    producer_events = [
        row
        for row in [*(source.get("final_assembly_repairs") or []), *repairs]
        if isinstance(row, Mapping)
    ]
    if is_l0 and producer_events:
        units, producer_event_repairs = _apply_narrow_l0_event_patch(
            units,
            producer_events=producer_events,
            segment_by_idx=segment_by_idx,
            reference_dirty_ranges=reference_dirty_ranges,
        )
        repairs.extend(producer_event_repairs)
        if producer_event_repairs:
            units = _renumber(units)
            structural_audit = audit_final_same_level_walks(
                _payload_for_audit(source, units)
            )

    def l0_endpoint_window_is_open(start_pos: int, end_pos: int) -> bool:
        if not is_l0:
            return True
        if start_pos < 0 or end_pos >= len(units) or start_pos > end_pos:
            return False
        return not any(
            _l0_unit_is_protected(row)
            for row in units[start_pos : end_pos + 1]
        )

    # Pass 2: endpoint-only failures may use themselves first, then exactly one
    # adjacent unit.  Structural replacements remain frozen and are not crossed.
    endpoint_fail_ranges = [
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in structural_audit["failed_units"]
        if set(row.get("issue_types") or []).issubset(
            {"endpoint_not_at_required_extremes", "net_direction_mismatch"}
        )
        and bool(row.get("issue_types"))
        and classify_final_walk_issue_severity(
            row,
            input_segment_count=len(segments),
            base_level=source["base_level"],
        )
        == "severe"
    ]
    for target_start, target_end in sorted(endpoint_fail_ranges, reverse=True):
        pos = next(
            (
                i
                for i, row in enumerate(units)
                if int(row.get("start_seg_idx", -1)) == target_start
                and int(row.get("end_seg_idx", -1)) == target_end
            ),
            None,
        )
        if pos is None:
            continue
        if is_l0 and not _range_overlaps_any(
            target_start,
            target_end,
            reference_dirty_ranges,
        ):
            # Endpoint-only changes are outside the V8 structural dirty-seed
            # contract.  Leave the reference-clean walk and its cut intact.
            continue
        if is_l0 and _l0_unit_is_protected(units[pos]):
            # A structural Pass1/event replacement is a frozen ownership
            # boundary.  Endpoint cleanup may work around it, but reopening
            # that child can recreate the hard center violation it removed.
            continue
        if bool(units[pos].get("recursive_projection_blocked")):
            # An unresolved structural span is a hard projection boundary;
            # endpoint cleanup must not reopen or fragment it.
            continue
        # A nominal opposite block whose net geometry continues both adjacent
        # walks is not a real turn. Collapse the three odd blocks into one
        # same-direction walk; any complex center created by the longer block
        # is handled by the structural fixpoint pass below.
        if pos > 0 and pos + 1 < len(units):
            left, target, right = units[pos - 1], units[pos], units[pos + 1]
            if (
                l0_endpoint_window_is_open(pos - 1, pos + 1)
                and str(left.get("direction") or "") == str(right.get("direction") or "")
            ):
                target_indices = [int(value) for value in target.get("segment_indices") or []]
                if target_indices:
                    target_first = segment_by_idx[target_indices[0]]
                    target_last = segment_by_idx[target_indices[-1]]
                    target_geometry = "up" if float(target_last["p2"]) >= float(target_first["p1"]) else "down"
                    if target_geometry == str(left.get("direction") or ""):
                        collapse_domain = [
                            int(value)
                            for row in (left, target, right)
                            for value in row.get("segment_indices") or []
                        ]
                        raw = _legal_simple_walk_candidate(
                            {"center_id": -1, "parent_trend_id": -1},
                            collapse_domain,
                            segment_by_idx,
                            0,
                            len(collapse_domain),
                        )
                        if raw is not None:
                            collapse = dict(raw)
                            if use_visual_endpoints:
                                _apply_visual_endpoint_score(
                                    collapse,
                                    segment_by_idx,
                                    apply_full_l1_fields=is_l1,
                                )
                            strict_ok = _long_walk_endpoint_is_qualified(
                                collapse,
                                allow_first_segment_exception=is_l1,
                                allow_last_segment_exception=is_l1,
                            )
                            if (
                                str(collapse.get("direction") or "") == target_geometry
                                and strict_ok
                                and _candidate_favorable_move(collapse, segment_by_idx) > 1e-10
                            ):
                                rebuilt = _rebuild_units(
                                    [collapse],
                                    source_units=[left, target, right],
                                    segment_by_idx=segment_by_idx,
                                    source_layer="fallback_false_opposite_bridge_collapse",
                                )
                                units[pos - 1 : pos + 2] = rebuilt
                                units = _renumber(units)
                                repairs.append(
                                    {
                                        "repair_type": "false_opposite_bridge_collapse",
                                        "source_ranges": [
                                            [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                                            for row in (left, target, right)
                                        ],
                                        "replacement_ranges": [
                                            [int(rebuilt[0]["start_seg_idx"]), int(rebuilt[0]["end_seg_idx"])]
                                        ],
                                    }
                                )
                                continue
        candidate_windows = [(pos, pos)]
        if pos + 1 < len(units) and str(units[pos + 1].get("source_layer") or "") != "fallback_structural_a_b_split":
            candidate_windows.append((pos, pos + 1))
        if pos > 0 and str(units[pos - 1].get("source_layer") or "") != "fallback_structural_a_b_split":
            candidate_windows.append((pos - 1, pos))
        # Internal failures that cannot be repaired with one neighbour may
        # open one unit on each side.  This is deliberately evaluated after
        # the narrower windows and never crosses a structural A/B replacement.
        if (
            pos > 0
            and pos + 1 < len(units)
            and all(
                str(row.get("source_layer") or "") != "fallback_structural_a_b_split"
                for row in units[pos - 1 : pos + 2]
            )
        ):
            candidate_windows.append((pos - 1, pos + 1))
        wider_candidates = [
            (pos, pos + 2),
            (pos - 2, pos),
            (pos - 2, pos + 2),
        ]
        for start_pos, end_pos in wider_candidates:
            if start_pos < 0 or end_pos >= len(units):
                continue
            if not l0_endpoint_window_is_open(start_pos, end_pos):
                continue
            window = units[start_pos : end_pos + 1]
            if any(str(row.get("source_layer") or "") == "fallback_structural_a_b_split" for row in window):
                continue
            if any(
                int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2))
                for left, right in zip(window, window[1:])
            ):
                continue
            candidate_windows.append((start_pos, end_pos))
        chosen: tuple[int, int, list[dict[str, Any]]] | None = None
        used_endpoint_singleton = False
        for start_pos, end_pos in candidate_windows:
            if not l0_endpoint_window_is_open(start_pos, end_pos):
                continue
            domain: list[int] = []
            for row in units[start_pos : end_pos + 1]:
                domain.extend(int(value) for value in row.get("segment_indices") or [])
            previous_direction = (
                str(units[start_pos - 1].get("direction") or "")
                if start_pos > 0
                and str(units[start_pos - 1].get("unit_type") or "") == "walk"
                else ""
            )
            next_direction = _direction_guard(units, end_pos + 1)
            blocks = _solve_window(
                domain,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                strict_long_endpoints=True,
                max_output_blocks=(end_pos - start_pos + 1) + 2,
                use_visual_endpoints=use_visual_endpoints,
                reference_cut_indices=(reference_cut_indices if is_l0 else ()),
                preserved_cut_indices=(
                    reference_preserved_cut_indices if is_l0 else None
                ),
                allow_l1_endpoint_exceptions=is_l1,
            )
            if blocks is not None:
                chosen = (start_pos, end_pos, blocks)
                break
        if chosen is None and target_start > 1 and target_end < len(segments):
            singleton_windows = list(candidate_windows)
            for radius in (3,):
                start_pos, end_pos = pos - radius, pos + radius
                if start_pos < 0 or end_pos >= len(units):
                    continue
                if not l0_endpoint_window_is_open(start_pos, end_pos):
                    continue
                window = units[start_pos : end_pos + 1]
                if any(str(row.get("source_layer") or "") == "fallback_structural_a_b_split" for row in window):
                    continue
                if any(
                    int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2))
                    for left, right in zip(window, window[1:])
                ):
                    continue
                singleton_windows.append((start_pos, end_pos))
            for start_pos, end_pos in singleton_windows:
                if is_l0:
                    continue
                domain = [
                    int(value)
                    for row in units[start_pos : end_pos + 1]
                    for value in row.get("segment_indices") or []
                ]
                previous_direction = _direction_guard(units, start_pos - 1)
                next_direction = _direction_guard(units, end_pos + 1)
                blocks = _solve_endpoint_window_with_singleton(
                    domain,
                    segment_by_idx=segment_by_idx,
                    previous_direction=previous_direction,
                    next_direction=next_direction,
                    max_output_blocks=(end_pos - start_pos + 1) + 2,
                    use_visual_endpoints=use_visual_endpoints,
                    allow_l1_endpoint_exceptions=is_l1,
                )
                if blocks is not None:
                    chosen = (start_pos, end_pos, blocks)
                    used_endpoint_singleton = True
                    break
        # Final rescue only: if the established narrow repair could not solve
        # the anomaly, reopen complete structural child families together with
        # the target.  Existing successful outputs never enter this branch.
        if chosen is None and target_start > 1 and target_end < len(segments):
            rescue_windows: list[tuple[int, int]] = [
                (pos, min(len(units) - 1, pos + 1)),
                (max(0, pos - 1), pos),
            ]
            for radius in (0, 1, 2, 3, 4, 5, 6):
                raw_start, raw_end = max(0, pos - radius), min(len(units) - 1, pos + radius)
                rescue_windows.append(_expand_over_structural_families(units, raw_start, raw_end))
            for start_pos, end_pos in dict.fromkeys(rescue_windows):
                if not l0_endpoint_window_is_open(start_pos, end_pos):
                    continue
                window = units[start_pos : end_pos + 1]
                if any(
                    int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2))
                    for left, right in zip(window, window[1:])
                ):
                    continue
                domain = [
                    int(value)
                    for row in window
                    for value in row.get("segment_indices") or []
                ]
                previous_direction = _direction_guard(units, start_pos - 1)
                next_direction = _direction_guard(units, end_pos + 1)
                blocks = _solve_window(
                    domain,
                    segment_by_idx=segment_by_idx,
                    previous_direction=previous_direction,
                    next_direction=next_direction,
                    strict_long_endpoints=True,
                    max_output_blocks=len(window) + 2,
                    allow_long_blocks=True,
                    use_visual_endpoints=use_visual_endpoints,
                    reference_cut_indices=(reference_cut_indices if is_l0 else ()),
                    preserved_cut_indices=(
                        reference_preserved_cut_indices if is_l0 else None
                    ),
                    allow_l1_endpoint_exceptions=is_l1,
                )
                if blocks is None and not is_l0:
                    blocks = _solve_endpoint_window_with_singleton(
                        domain,
                        segment_by_idx=segment_by_idx,
                        previous_direction=previous_direction,
                        next_direction=next_direction,
                        max_output_blocks=len(window) + 2,
                        max_singletons=3,
                        use_visual_endpoints=use_visual_endpoints,
                        allow_l1_endpoint_exceptions=is_l1,
                    )
                    used_endpoint_singleton = blocks is not None
                if is_l0 and blocks is not None and any(
                    int(row.get("segment_count") or 0) == 1 for row in blocks
                ):
                    blocks = None
                    used_endpoint_singleton = False
                if blocks is not None:
                    chosen = (start_pos, end_pos, blocks)
                    break
        if chosen is None:
            repairs.append({"repair_type": "endpoint_unresolved", "source_range": [target_start, target_end]})
            continue
        start_pos, end_pos, blocks = chosen
        old = units[start_pos : end_pos + 1]
        rebuilt = _rebuild_units(
            blocks,
            source_units=old,
            segment_by_idx=segment_by_idx,
            source_layer=(
                "fallback_endpoint_singleton_repartition"
                if used_endpoint_singleton
                else "fallback_endpoint_repartition"
            ),
        )
        if used_endpoint_singleton:
            for row in rebuilt:
                if int(row.get("segment_count") or 0) == 1:
                    row["unit_type"] = "walk"
                    row["single_segment_turn"] = True
                    row["endpoint_single_segment_turn"] = True
        units[start_pos : end_pos + 1] = rebuilt
        units = _renumber(units)
        repairs.append(
            {
                "repair_type": "endpoint_repartition",
                "source_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in old],
                "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                "used_endpoint_singleton_exception": bool(used_endpoint_singleton),
            }
        )

    units = _renumber(units)
    # A structural split can leave three alternating child walks that are all
    # individually legal but only exist because the pre-fallback family was
    # repaired.  Coarsen such triplets after endpoint repair, before the final
    # audit, using the level's established endpoint basis (segment high/low
    # for L0 and visual p1/p2 endpoints for L1-L3).
    units, family_repairs = _coarsen_fallback_family_triplets(
        units,
        source=source,
        segment_by_idx=segment_by_idx,
        producer_events=[*(source.get("final_assembly_repairs") or []), *repairs],
        reference_dirty_ranges=reference_dirty_ranges,
    )
    repairs.extend(family_repairs)
    after_audit = audit_final_same_level_walks(_payload_for_audit(source, units))
    def middle_repairable_failure_count(audit: Mapping[str, Any], segment_count: int) -> int:
        return sum(
            bool(
                STRUCTURAL_ISSUES.intersection(row.get("issue_types") or [])
                or (
                    set(row.get("issue_types") or []).intersection(
                        {"endpoint_not_at_required_extremes", "net_direction_mismatch"}
                    )
                    and classify_final_walk_issue_severity(
                        row,
                        input_segment_count=segment_count,
                        base_level=source["base_level"],
                    )
                    == "severe"
                )
            )
            and int(row.get("start_seg_idx", -1)) > 1
            and int(row.get("end_seg_idx", -1)) < int(segment_count)
            for row in audit.get("failed_units") or []
        )

    current_middle_failures = middle_repairable_failure_count(after_audit, len(segments))
    if current_middle_failures and int(_endpoint_round) < 3:
        follow_up = repair_final_same_level_walks(
            {
                "base_level": source["base_level"],
                "segments": segments,
                "final_units": units,
                "final_assembly_repairs": source.get("final_assembly_repairs") or [],
            },
            _endpoint_round=int(_endpoint_round) + 1,
        )
        follow_up_audit = follow_up["audit"]
        follow_up_middle_failures = middle_repairable_failure_count(follow_up_audit, len(segments))
        if follow_up_middle_failures < current_middle_failures:
            repairs.append(
                {
                    "repair_type": "endpoint_fixpoint_follow_up",
                    "round": int(_endpoint_round) + 1,
                    "middle_failures_before": int(current_middle_failures),
                    "middle_failures_after": int(follow_up_middle_failures),
                }
            )
            repairs.extend(dict(row) for row in follow_up.get("repairs") or [])
            units = [dict(row) for row in follow_up["final_units"]]
            after_audit = follow_up_audit
    l1_whole_priority_diagnostics: dict[str, Any] = {}
    from .l0_whole_priority import selected_l0_ruleset
    l1_whole_priority_enabled = bool(
        is_l1 and selected_l0_ruleset() == "ver9"
    )
    if l1_whole_priority_enabled:
        # V16 retains whole-priority selection after the legacy structural and
        # endpoint passes have produced their legal coverage domains.  The
        # selector rebuilds candidates from original L1 seg boundaries and
        # is idempotent when the selected exact cover is already present.
        from .l1_whole_priority import optimize_l1_whole_priority

        l1_selection = optimize_l1_whole_priority(
            source,
            units,
            baseline_audit=after_audit,
        )
        l1_repairs = [dict(row) for row in l1_selection.get("repairs") or []]
        if l1_repairs:
            units = _renumber(l1_selection.get("final_units") or units)
            repairs.extend(l1_repairs)
            after_audit = dict(l1_selection["audit"])
        l1_whole_priority_diagnostics = dict(
            l1_selection.get("diagnostics") or {}
        )
    if is_l0:
        # A local dependency window may have rebuilt a clean row while keeping
        # its reference cut.  Restore the immutable baseline row for that
        # exact range so "preserved" means lifecycle/provenance preservation,
        # not only coincidentally equal numeric boundaries.
        if reference_clean_units_by_range:
            restored: list[dict[str, Any]] = []
            for row in units:
                key = (
                    int(row.get("start_seg_idx", -1)),
                    int(row.get("end_seg_idx", -1)),
                )
                baseline = reference_clean_units_by_range.get(key)
                restored.append(deepcopy(baseline) if baseline is not None else dict(row))
            units = _renumber(restored)
        # Mark only rows that still equal a clean incoming reference unit.
        # This lifecycle flag is separate from producer/event ``frozen`` so
        # downstream code can distinguish an upstream structural freeze from
        # the V8 reference-cut gate.  It is nevertheless a hard protection in
        # every subsequent local repair window.
        for row in units:
            key = (
                int(row.get("start_seg_idx", -1)),
                int(row.get("end_seg_idx", -1)),
            )
            if key in reference_clean_ranges:
                row["reference_cut_frozen"] = True
                row["reference_cut_frozen_reason"] = "v8_reference_clean_unit"
        final_cut_indices = _reference_partition_cut_indices(units)
        reference_deleted = tuple(
            sorted(set(reference_cut_indices) - set(final_cut_indices))
        )
        reference_added = tuple(
            sorted(set(final_cut_indices) - set(reference_cut_indices))
        )
    else:
        final_cut_indices = ()
        reference_deleted = ()
        reference_added = ()
    return {
        "schema_version": "final_same_level_walk_fallback_repair_v1",
        "rules": {
            "source_is_immutable": True,
            "order": ["upgrade_a_or_ggdd_structural_split", "endpoint_local_or_one_neighbor_repartition"],
            "structural_outer_boundaries": "hard_frozen",
            "replacement": "full_cover_odd_ge3_alternating_positive_move",
            "l0_structural_candidate_lengths": "all_contiguous_odd_lengths_ge3_without_upper_bound",
            "l0_structural_center_gate": "v2_complete_center_facts_only_for_pass1_structural_repair",
            "l0_structural_no_solution": "retain_one_contiguous_blocked_span_without_middle_gap",
            "l0_producer_event_patch": "only_four_explicit_structural_types_3_to_1_or_3",
            "l1_whole_priority": {
                "enabled": bool(l1_whole_priority_enabled),
                "objective_order": [
                    "exact_cover",
                    "minimum_walk_count",
                    "endpoint_quality",
                    "deterministic_longer_first_tie",
                ],
                "candidate_boundaries": "all_original_l1_segment_boundaries",
                "candidate_lengths": "all_contiguous_odd_lengths_ge3_without_upper_bound",
                "hard_gates": "l1_paired_member_center_rescan_nine_member_dd_gg_v12_endpoints_and_v16_third_bsp",
                "diagnostics": l1_whole_priority_diagnostics,
            },
            "reference_cut_gate": {
                "enabled": bool(is_l0),
                "baseline": "incoming_final_units",
                "dirty_seed_types": [
                    "singleton_or_illegal_segment_count",
                    "center_member_count_gte_9",
                    "member_only_dd_gg_overlap",
                    "interior_non_walk_residual",
                ],
                "clean_units": "reference_cut_frozen_until_explicit_dirty_dependency_closure",
                "objective_order": [
                    "legal_candidate",
                    "minimum_reference_cut_delta",
                    "minimum_dependency_closure",
                    "historical_score",
                ],
            },
        },
        "before_audit": {key: before_audit[key] for key in ("pass_count", "fail_count", "pending_count", "issue_counts")},
        "after_audit": {key: after_audit[key] for key in ("pass_count", "fail_count", "pending_count", "issue_counts")},
        "repairs": repairs,
        "reference_partition": {
            "reference_cut_indices": list(reference_cut_indices),
            "preserved_cut_indices": list(reference_preserved_cut_indices),
            "dirty_seed_ranges": [list(row) for row in reference_dirty_ranges],
            "clean_reference_unit_ranges": [
                list(row) for row in sorted(reference_clean_ranges)
            ],
            "final_cut_indices": list(final_cut_indices),
            "deleted_cut_indices": list(reference_deleted),
            "added_cut_indices": list(reference_added),
            "changed_cut_count": int(len(reference_deleted) + len(reference_added)),
        },
        "l1_whole_priority": l1_whole_priority_diagnostics,
        "final_units": units,
        "segments": segments,
        "audit": after_audit,
    }


__all__ = ["repair_final_same_level_walks"]
