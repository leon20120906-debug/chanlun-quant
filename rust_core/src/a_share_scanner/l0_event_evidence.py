"""Project stock BSP events from existing V40 authority role facts.

This module performs no movement classification.  It reuses the role proof and
source atoms already selected by the authoritative L0 walk.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from chan_bsp import first_class, third_class
from chan_bsp.events import source_fingerprint
from chan_bsp.outer_intervals import role_centers
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.production_api import canonical_revision
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx


def _roots(rows: Sequence[Mapping[str, Any]]) -> list[int]:
    return [int(root) for row in rows for root in row.get("source_root_l0_segment_indices") or []]


def _contiguous_source(rows: Sequence[Mapping[str, Any]]) -> bool:
    groups = [
        [int(root) for root in row.get("source_root_l0_segment_indices") or []]
        for row in rows
    ]
    if (
        not groups
        or any(not group or group != list(range(group[0], group[-1] + 1)) for group in groups)
        or any(max(left) + 1 != min(right) for left, right in zip(groups, groups[1:]))
    ):
        return False
    roots = [root for group in groups for root in group]
    if len(roots) != len(set(roots)) or roots != list(range(roots[0], roots[-1] + 1)):
        return False
    try:
        return all(
            str(left.get("t2") or "") == str(right.get("t1") or "")
            and abs(float(left["p2"]) - float(right["p1"])) <= 1e-10
            and str(left.get("direction") or "") != str(right.get("direction") or "")
            for left, right in zip(rows, rows[1:])
        )
    except (KeyError, TypeError, ValueError):
        return False


def _eligible_unit(unit: Mapping[str, Any], atoms: Mapping[int, Mapping[str, Any]]) -> bool:
    indices = [int(value) for value in unit.get("segment_indices") or []]
    if not indices or any(idx not in atoms for idx in indices):
        return False
    if unit.get("hard_structure_violations") or unit.get("protected_structure_violations"):
        return False
    if any(atoms[idx].get("is_sure") is not True for idx in indices):
        return False
    if unit.get("completion_state") == "complete":
        return unit.get("is_sure") is True
    if not (
        unit.get("completion_state") == "forming"
        and unit.get("unit_type") == "boundary_pending"
        and unit.get("is_sure") is False
        and unit.get("boundary_pending_side", "suffix") in {"suffix", "both"}
        and unit.get("source_atoms_all_confirmed") is True
        and str(unit.get("forming_kind") or "") in {"formed_live", "raw_pending"}
        and not unit.get("historical_prefix_excluded")
        and not unit.get("forming_role_frontier_witness")
        and not unit.get("forming_unabsorbable_ddgg_witness")
        and not unit.get("reverse_origin_witness")
        and unit.get("unresolved_reason", "rightmost_walk_still_forming")
        == "rightmost_walk_still_forming"
    ):
        return False
    role = unit.get("forming_complete_role_diagnostic")
    return (
        isinstance(role, Mapping)
        and role.get("valid") is True
        and role.get("segment_count") == len(indices)
        and list(role.get("relative_offsets") or []) == list(range(len(indices)))
        and not role.get("protected_structure_violations")
    )


def _cross_owner_return_proof(
    *,
    event: Mapping[str, Any],
    stored_event: Mapping[str, Any],
    owner: Mapping[str, Any],
    owner_indices: Sequence[int],
    final_units: Sequence[Mapping[str, Any]],
    atoms: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Bind one selected-role return to the unique adjacent authority owner.

    Only the confirmed return atom is borrowed.  The following owner's other
    atoms never become dependencies of the event or part of the completed
    owner's structural scope.
    """
    try:
        leave_idx = int(event["leave_global_idx"])
        return_idx = int(event["confirm_global_idx"])
        member_indices = [int(value) for value in event["center_member_global_indices"]]
        core_indices = [int(value) for value in event["center_core_global_indices"]]
    except (KeyError, TypeError, ValueError):
        return None
    owner_local = [int(value) for value in owner_indices]
    try:
        owner_end_idx = int(owner.get("end_seg_idx", owner_local[-1]))
    except (IndexError, TypeError, ValueError):
        return None
    if (
        dict(stored_event) != dict(event)
        or owner.get("third_bsp_boundary_violations")
        or owner.get("third_bsp_return_violations")
        or event.get("confirmation_outside_candidate") is not True
        or not owner_local
        or owner_local != list(range(owner_local[0], owner_local[-1] + 1))
        or len(owner_local) != len(set(owner_local))
        or owner_end_idx != owner_local[-1]
        or leave_idx != owner_local[-1]
        or return_idx != leave_idx + 1
        or not member_indices
        or len(core_indices) != 3
        or any(idx not in owner_local for idx in [*member_indices, *core_indices, leave_idx])
        or return_idx in owner_local
    ):
        return None
    return_atom = atoms.get(return_idx)
    if return_atom is None or return_atom.get("is_sure") is not True:
        return None
    containing = [
        dict(unit)
        for unit in final_units
        if return_idx in [int(value) for value in unit.get("segment_indices") or []]
    ]
    if len(containing) != 1:
        return None
    next_owner = containing[0]
    try:
        next_indices = [int(value) for value in next_owner.get("segment_indices") or []]
        next_start_idx = int(next_owner.get("start_seg_idx", return_idx))
        next_end_idx = int(next_owner.get("end_seg_idx", next_indices[-1]))
    except (IndexError, TypeError, ValueError):
        return None
    next_state = str(next_owner.get("completion_state") or "")
    next_is_usable = (
        bool(next_indices)
        and next_indices == list(range(next_indices[0], next_indices[-1] + 1))
        and len(next_indices) == len(set(next_indices))
        and all(idx in atoms for idx in next_indices)
        and next_indices[0] == return_idx
        and next_start_idx == return_idx
        and next_end_idx == next_indices[-1]
        and not set(owner_local).intersection(next_indices)
        and not next_owner.get("hard_structure_violations")
        and not next_owner.get("protected_structure_violations")
        and not next_owner.get("historical_prefix_excluded")
        and not next_owner.get("forming_role_frontier_witness")
        and not next_owner.get("forming_unabsorbable_ddgg_witness")
        and not next_owner.get("reverse_origin_witness")
        and (
            next_state == "complete" and next_owner.get("is_sure") is True
            or next_state == "forming"
            and next_owner.get("unit_type") == "boundary_pending"
            and next_owner.get("is_sure") is False
            and next_owner.get("boundary_pending_side", "suffix") in {"suffix", "both"}
            and str(next_owner.get("forming_kind") or "") in {"formed_live", "raw_pending"}
            and next_owner.get("unresolved_reason", "rightmost_walk_still_forming")
            == "rightmost_walk_still_forming"
        )
    )
    owner_rows = [atoms[idx] for idx in owner_local if idx in atoms]
    if (
        not next_is_usable
        or len(owner_rows) != len(owner_local)
        or not _contiguous_source([*owner_rows, return_atom])
        or str(next_owner.get("direction") or "").lower()
        != str(return_atom.get("direction") or "").lower()
        or str(owner.get("direction") or "").lower()
        == str(return_atom.get("direction") or "").lower()
    ):
        return None
    return_roots = _roots([return_atom])
    if not return_roots or len(return_roots) != len(set(return_roots)):
        return None
    return {
        "binding": "authoritative_v40_adjacent_return_provenance",
        "verified": True,
        "event_binding": dict(event),
        "stored_authority_event_binding": dict(stored_event),
        "owner_end_seg_idx": leave_idx,
        "return_seg_idx": return_idx,
        "return_root_l0_segment_indices": return_roots,
        "return_source_fingerprint": source_fingerprint([return_atom]),
        "return_source_confirmed": True,
        "owner_return_source_contiguous_exact_once": True,
        "next_owner_match_count": 1,
        "next_owner_final_unit_id": next_owner.get("final_unit_id"),
        "next_owner_source_level_local_indices": next_indices,
        "next_owner_starts_at_return": True,
        "next_owner_nonblocked": True,
        "next_owner_hard_conflict_free": True,
        "dependency_scope": "owner_plus_single_confirmed_adjacent_return_only",
    }


def derive_v40_stock_events(
    *, bundle: Mapping[str, Any], klines: Sequence[Mapping[str, Any]], common: Mapping[str, Any],
    diagnostics: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    diagnostics = diagnostics if diagnostics is not None else {}

    def reject(reason: str) -> None:
        diagnostics[reason] = int(diagnostics.get(reason, 0)) + 1

    report = next(
        (row.get("payload") or {} for row in (bundle.get("analysis_report") or {}).get("levels") or []
         if row.get("level") == "L0"),
        {},
    )
    source_rows = [dict(row) for row in report.get("segments") or []]
    atoms = {int(row["idx"]): row for row in source_rows}
    if not source_rows or len(atoms) != len(source_rows):
        return []
    roots = _roots(source_rows)
    if not roots or len(roots) != len(set(roots)):
        return []
    metrics = build_segment_macd_metrics_by_idx(segments=source_rows, klines=klines)
    macd_revision = str(next(iter(metrics.values()), {}).get("macd_revision") or "")
    third_context = L0ThirdBspContext(source_rows)
    output: dict[str, dict[str, Any]] = {}
    final_units = [dict(row) for row in report.get("final_units") or []]
    for unit in final_units:
        if not _eligible_unit(unit, atoms):
            if unit.get("completion_state") == "forming":
                reject("forming_unit_health_gate_failed")
            continue
        owner_indices = [int(value) for value in unit.get("segment_indices") or []]
        witness = unit.get("completion_confirmation_witness") or {}
        terminal_pending_channel = (
            unit.get("completion_evidence") == "terminal_reverse_third_bsp_pending"
            and isinstance(witness, Mapping)
            and witness.get("policy") == "terminal_reverse_third_bsp_pending"
            and witness.get("confirmation_channel") == "terminal_reverse_third_bsp_pending"
            and witness.get("reverse_physical_tail_hard_gates_passed") is True
            and witness.get("source_atoms_all_confirmed") is True
            and witness.get("terminal_only_non_recursive") is True
            and witness.get("eligible_for_rooted_completion") is False
        )
        if terminal_pending_channel:
            try:
                frontier = [int(value) for value in witness["third_bsp_role_frontier_range"]]
                indices = list(range(frontier[0], frontier[1] + 1))
            except (KeyError, TypeError, ValueError, IndexError):
                reject("terminal_pending_role_frontier_invalid")
                continue
            role = witness.get("same_role_witness")
            expected_role_event = witness.get("third_bsp_event")
            projection_mode = "terminal_reverse_third_bsp_pending"
        else:
            indices = owner_indices
            role = unit.get("forming_complete_role_diagnostic") or unit.get("l0_whole_priority_role_facts")
            expected_role_event = None
            projection_mode = "unit_role_facts"
        if (
            not isinstance(role, Mapping)
            or role.get("valid") is not True
            or role.get("segment_count") != len(indices)
            or list(role.get("relative_offsets") or []) != list(range(len(indices)))
            or role.get("protected_structure_violations")
        ):
            reject("authoritative_role_proof_missing_or_invalid")
            continue
        candidate_rows = [atoms[idx] for idx in indices]
        if not _contiguous_source(candidate_rows):
            reject("authoritative_role_source_not_contiguous_exact_once")
            continue
        try:
            centers = role_centers({
                "segment_indices": indices,
                "forming_complete_role_diagnostic": role,
            })
        except (KeyError, TypeError, ValueError):
            reject("authoritative_role_centers_invalid")
            continue
        role_third = third_context.events_for_role_payload(
            candidate_rows=candidate_rows, role_payload=role,
        )
        if terminal_pending_channel:
            if not isinstance(expected_role_event, Mapping):
                reject("terminal_pending_third_bsp_event_missing")
                continue
            role_third = [
                row for row in role_third
                if all(row.get(key) == expected_role_event.get(key) for key in (
                    "event_type", "center_core_global_indices", "center_member_global_indices",
                    "leave_global_idx", "confirm_global_idx", "confirmation_price",
                    "relation_to_walk", "requires_split",
                ))
            ]
            if len(role_third) != 1:
                reject("terminal_pending_third_bsp_event_mismatch")
                continue
        stored_third_events = [
            dict(row) for row in unit.get("third_bsp_events") or []
            if isinstance(row, Mapping)
        ]
        cross_owner_proofs = []
        for row in role_third:
            stored_matches = [
                stored for stored in stored_third_events
                if stored == dict(row)
            ]
            if len(stored_matches) != 1:
                continue
            proof = _cross_owner_return_proof(
                event=row,
                stored_event=stored_matches[0],
                owner=unit,
                owner_indices=owner_indices,
                final_units=final_units,
                atoms=atoms,
            )
            if proof is not None:
                cross_owner_proofs.append(proof)
        role_third_keys = {
            (str(row.get("event_type")), int(row.get("confirm_global_idx")))
            for row in role_third
        }
        unit_roots = _roots(candidate_rows)
        if not unit_roots or len(unit_roots) != len(set(unit_roots)):
            reject("authoritative_role_roots_not_exact_once")
            continue
        authority_scope = {
            "binding": "authoritative_v40_unit_role_provenance",
            "level": "L1",
            "final_unit_id": unit.get("final_unit_id"),
            "completion_state": unit.get("completion_state"),
            "is_sure": unit.get("is_sure"),
            "unit_type": unit.get("unit_type"),
            "forming_kind": unit.get("forming_kind"),
            "revocable": unit.get("completion_state") == "forming",
            "source_fingerprint": source_fingerprint(candidate_rows),
            "root_l0_segment_indices": unit_roots,
            "source_level_local_indices": indices,
            "owner_source_level_local_indices": owner_indices,
            "projection_mode": projection_mode,
        }
        authority_centers = []
        for center in centers:
            try:
                member_rows = [atoms[int(idx)] for idx in center.get("segment_indices") or []]
                actual_dd = min(float(row["low"]) for row in member_rows)
                actual_gg = max(float(row["high"]) for row in member_rows)
                if (
                    not member_rows
                    or abs(float(center["dd"]) - actual_dd) > 1e-8
                    or abs(float(center["gg"]) - actual_gg) > 1e-8
                ):
                    raise ValueError("role_center_envelope_mismatch")
            except (KeyError, TypeError, ValueError):
                reject("authoritative_role_center_envelope_not_atom_verified")
                authority_centers = []
                break
            authority_centers.append({
                **dict(center),
                "dd": actual_dd,
                "gg": actual_gg,
                "dd_gg_basis": "full_authoritative_role_members_verified_from_report_atoms",
                "is_sure": True,
                "lifecycle_state": "AUTHORITY_ROLE_FIXED",
                "parent_level": "L1",
                "parent_direction": unit.get("direction"),
            })
        if centers and not authority_centers:
            continue
        local_levels = {"L0": {"segments": source_rows}}
        local_centers = {"L0": authority_centers}
        local_common = {
            **dict(common),
            "levels": local_levels,
            "centers_by_level": local_centers,
            "as_of_root_l0_idx": max(roots),
            "level_revision": canonical_revision({"segments": source_rows}),
            "level_revisions": {
                "L0": canonical_revision({"segments": source_rows}),
            },
            "snapshot_revision": canonical_revision({"levels": local_levels, "centers": local_centers}),
        }
        first = [] if terminal_pending_channel else first_class.detect_first_class_events(
            **local_common,
            macd_metrics_by_level={"L0": metrics},
            macd_revision=macd_revision,
            require_stable_parent_scope=True,
            enumerate_history=True,
            authority_unit_scope=authority_scope,
        )
        third = []
        for role_event in role_third:
            event_scope = dict(authority_scope)
            matching_proof = next(
                (
                    dict(proof)
                    for proof in cross_owner_proofs
                    if dict(proof.get("event_binding") or {}) == dict(role_event)
                ),
                None,
            )
            if matching_proof is not None:
                event_scope["cross_owner_return_proofs"] = [matching_proof]
            third.extend(third_class.detect_third_class_events(
                **local_common, require_stable_center_identity=True,
                authority_unit_scope=event_scope,
                authority_role_events=[role_event],
            ))
        for event in [*first, *third]:
            if event.get("bsp_family") == "third":
                key = (str(event.get("bsp_type")), int((event.get("critical_leg") or {}).get("segment_idx", -1)))
                if key not in role_third_keys:
                    continue
            event_roots = sorted(set(_event_roots(event)))
            event_cross_owner_proof = next(
                (
                    dict(proof)
                    for proof in cross_owner_proofs
                    if dict(proof.get("event_binding") or {})
                    == dict((event.get("evidence") or {}).get("authority_role_event") or {})
                ),
                None,
            )
            allowed_event_roots = set(unit_roots)
            if event_cross_owner_proof is not None:
                allowed_event_roots.update(
                    int(root)
                    for root in event_cross_owner_proof.get("return_root_l0_segment_indices") or []
                )
            if not event_roots or any(root not in allowed_event_roots for root in event_roots):
                continue
            critical_idx = int((event.get("critical_leg") or {}).get("segment_idx", -1))
            critical_atom = atoms.get(critical_idx, {})
            terminal_endpoint_proof: dict[str, Any] | None = None
            if event.get("bsp_family") == "first":
                role_terminal_offsets = [
                    int(value) for value in role.get("terminal_leave_relative_offsets") or []
                ]
                role_terminal_indices = [
                    indices[offset] for offset in role_terminal_offsets
                    if 0 <= offset < len(indices)
                ]
                expected_terminal_idx = owner_indices[-1] if owner_indices else -1
                terminal_bound = (
                    critical_idx == expected_terminal_idx
                    and int(unit.get("end_seg_idx", expected_terminal_idx)) == expected_terminal_idx
                    and critical_atom.get("is_sure") is True
                    and (
                        unit.get("completion_state") == "complete"
                        or bool(role_terminal_indices)
                        and role_terminal_indices[-1] == expected_terminal_idx
                    )
                )
                if not terminal_bound:
                    reject("first_bsp_not_authoritative_owner_terminal_C_endpoint")
                    continue
                terminal_endpoint_proof = {
                    "verified": True,
                    "basis": "actual_authoritative_owner_terminal_C_endpoint",
                    "owner_end_seg_idx": expected_terminal_idx,
                    "critical_seg_idx": critical_idx,
                    "role_terminal_leave_global_indices": role_terminal_indices,
                    "completion_state": unit.get("completion_state"),
                }
            current_center_end = (event.get("structural_candidate") or {}).get(
                "current_center_end_segment_idx"
            )
            authority_current_center = next(
                (
                    dict(center)
                    for center in authority_centers
                    if current_center_end is not None
                    and int(center.get("end_seg_idx", -1)) == int(current_center_end)
                ),
                {},
            )
            directional_p2 = [
                float(row["p2"])
                for row in candidate_rows
                if str(row.get("direction") or "").lower() == str(unit.get("direction") or "").lower()
                and isinstance(row.get("p2"), (int, float))
            ]
            direction = str(unit.get("direction") or "").lower()
            directional_extreme = (
                min(directional_p2) if direction == "down" else max(directional_p2)
            ) if directional_p2 else None
            event["stock_v40_event_evidence"] = {
                "verified": True,
                "basis": "v40_authoritative_final_unit_role_facts_current_closed_prefix",
                "projection_mode": (
                    "unit_role_facts_adjacent_confirmed_return"
                    if event_cross_owner_proof is not None
                    else projection_mode
                ),
                "final_unit_id": unit.get("final_unit_id"),
                "completion_state": unit.get("completion_state"),
                "forming_kind": unit.get("forming_kind"),
                "unit_complete_required": False,
                "source_atoms_all_confirmed": True,
                "event_root_l0_segment_indices": event_roots,
                "authority_unit_root_l0_segment_indices": unit_roots,
                "role_revision": canonical_revision(role),
                "parent_scope": dict(
                    (event.get("structural_candidate") or {}).get("parent_scope")
                    or authority_scope
                ),
                "current_center": authority_current_center,
                "authoritative_endpoint": {
                    "unit_id": unit.get("final_unit_id"),
                    "unit_direction": direction,
                    "endpoint_root_l0_segment_indices": list(
                        critical_atom.get("source_root_l0_segment_indices") or []
                    ),
                    "endpoint_time": critical_atom.get("t2"),
                    "endpoint_price": critical_atom.get("p2"),
                    "directional_extreme_p2": directional_extreme,
                    "endpoint_is_directional_extreme_p2": (
                        directional_extreme is not None
                        and isinstance(critical_atom.get("p2"), (int, float))
                        and abs(float(critical_atom["p2"]) - directional_extreme) <= 1e-8
                    ),
                    "terminal_endpoint_proof": terminal_endpoint_proof,
                },
            }
            if event_cross_owner_proof is not None:
                event["stock_v40_event_evidence"]["cross_owner_return_proof"] = event_cross_owner_proof
            output[str(event["event_id"])] = event
    return list(output.values())


def _event_roots(value: Any) -> set[int]:
    result: set[int] = set()
    if isinstance(value, Mapping):
        for key, child in value.items():
            if "root_l0" in key and isinstance(child, list):
                try:
                    result.update(int(item) for item in child)
                except (TypeError, ValueError):
                    pass
            else:
                result.update(_event_roots(child))
    elif isinstance(value, list):
        for child in value:
            result.update(_event_roots(child))
    return result


__all__ = ["derive_v40_stock_events"]
