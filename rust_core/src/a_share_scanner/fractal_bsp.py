"""Formal current-prefix six-class BSPs with terminal fractal confirmation.

Each family retains its own authoritative same-level structure.  A formal
signal is emitted when the critical return/terminal leg has a complete bound
internal termination proof and the matching endpoint fractal is confirmed in
the closed input prefix; neither the native segment nor the parent movement is
rewritten as complete.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from chan_bsp.macd import completed_leg_directional_macd_area_proxy
from chan_bsp.outer_intervals import (
    center_range_violations,
    complete_outer_intervals,
    interval_macd_metrics,
    interval_span,
    role_centers,
)
from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION,
    build_candidates,
    normalize_source,
)
from chan_recursive_engine.production_api import canonical_revision
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx

from .internal_trend_proof import (
    FRONT_PROOF_RULE,
    FRONT_PROOF_SCHEMA,
    internal_front_proof_verified,
    verify_parent_bound_internal_front,
)


RULE = "six_type_structure_internal_termination_fractal_v2"
SCHEMA = "a_share_formal_divergence_fractal_bsp_v2"
OUTER_PROOF_SCHEMA = "a_share_l0_outer_trend_front_proof_v1"
STRUCTURE_PROOF_SCHEMA = "a_share_l0_bsp_structure_front_proof_v1"


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").lower()
    if value in {"up", "down"}:
        return value
    return "up" if float(row["p2"]) > float(row["p1"]) else "down"


def _same_price(left: Any, right: Any) -> bool:
    try:
        return math.isfinite(float(left)) and math.isfinite(float(right)) and math.isclose(
            float(left), float(right), rel_tol=0, abs_tol=1e-8)
    except (TypeError, ValueError):
        return False


def _same_geometry(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return (
        all(parse_datetime(left.get(key)) == parse_datetime(right.get(key)) is not None
            for key in ("t1", "t2"))
        and all(_same_price(left.get(key), right.get(key)) for key in ("p1", "p2"))
        and _direction(left) == _direction(right)
    )


def _interval_verified(interval: Mapping[str, Any], *, direction: str) -> bool:
    try:
        t1 = parse_datetime(interval.get("t1"))
        t2 = parse_datetime(interval.get("t2"))
        p1 = float(interval["p1"])
        p2 = float(interval["p2"])
        low = float(interval["low"])
        high = float(interval["high"])
        sources = [int(value) for value in interval.get(
            "source_atomic_segment_indices") or []]
        return (
            interval.get("direction") == direction
            and t1 is not None and t2 is not None and t1 < t2
            and math.isfinite(p1) and math.isfinite(p2)
            and math.isfinite(low) and math.isfinite(high) and low <= high
            and ((direction == "down" and p2 < p1)
                 or (direction == "up" and p2 > p1))
            and bool(sources) and sources == sorted(set(sources))
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _outer_proof_verified(
    proof: Mapping[str, Any], *, expected_direction: str,
) -> bool:
    try:
        indices = [int(value) for value in proof.get("front_segment_indices") or []]
        if len(indices) < 5 or len(indices) % 2 == 0 or indices != sorted(set(indices)):
            return False
        centers = list(proof.get("centers") or [])
        if len(centers) < 2:
            return False
        previous, current = centers[-2:]
        separated = (
            float(current["zd"]) < float(previous["zd"])
            and float(current["zg"]) < float(previous["zg"])
            if expected_direction == "down"
            else float(current["zd"]) > float(previous["zd"])
            and float(current["zg"]) > float(previous["zg"])
        )
        if not separated:
            return False
        complete_a = proof.get("complete_A") or {}
        complete_c = proof.get("complete_C") or {}
        endpoint = proof.get("endpoint") or {}
        if (not _interval_verified(complete_a, direction=expected_direction)
                or not _interval_verified(complete_c, direction=expected_direction)
                or parse_datetime(complete_a.get("t2")) >= parse_datetime(complete_c.get("t1"))
                or parse_datetime(complete_c.get("t2")) != parse_datetime(endpoint.get("time"))
                or not _same_price(complete_c.get("p2"), endpoint.get("price"))):
            return False
        macd = proof.get("complete_A_C_macd") or {}
        if (macd.get("available") is not True
                or macd.get("strict_macd_divergence") is not True
                or proof.get("macd_method")
                   != "completed_leg_directional_macd_area_proxy"
                or macd.get("strength_method")
                   != "completed_leg_directional_macd_area_proxy"
                or macd.get("macd_area_shrink") is not True
                or not proof.get("macd_revision")):
            return False
        directional = proof.get("directional_endpoint_extreme") or {}
        endpoint_prices = [float(value) for value in directional.get(
            "endpoint_prices") or []]
        selected_price = float(directional["selected_price"])
        expected_extreme = (
            min(endpoint_prices) if expected_direction == "down"
            else max(endpoint_prices)
        )
        center_gate = proof.get("current_center_extreme_gate") or {}
        boundary_price = float(center_gate["boundary_price"])
        if (not endpoint_prices
                or not _same_price(selected_price, expected_extreme)
                or not _same_price(selected_price, endpoint.get("price"))
                or directional.get("comparison")
                   != ("min" if expected_direction == "down" else "max")
                or center_gate.get("boundary_name")
                   != ("dd" if expected_direction == "down" else "gg")
                or center_gate.get("operator")
                   != ("<" if expected_direction == "down" else ">")
                or not _same_price(center_gate.get("selected_price"), selected_price)
                or not _same_price(
                    boundary_price,
                    current["dd"] if expected_direction == "down" else current["gg"])
                or (expected_direction == "down" and selected_price >= boundary_price)
                or (expected_direction == "up" and selected_price <= boundary_price)):
            return False
        role = proof.get("role_evidence") or {}
        selection = role.get("candidate_selection") or {}
        if (proof.get("reasons")
                or proof.get("center_range_violations")
                or proof.get("hard_structure_violations")
                or proof.get("protected_structure_violations")
                or role.get("valid") is not True
                or role.get("protected_structure_violations")
                or role.get("hard_structure_violations")
                or selection.get("selected_interpretation_hard_clean") is not True):
            return False
        candidate = proof.get("full_front_candidate") or {}
        if (list(candidate.get("segment_indices") or []) != indices
                or candidate.get("hard_structure_violations")
                or candidate.get("protected_structure_violations")
                or candidate.get("third_bsp_boundary_violations")
                or candidate.get("third_bsp_return_violations")
                or candidate.get("third_bsp_return_events")):
            return False
        return (
            proof.get("schema_version") == OUTER_PROOF_SCHEMA
            and proof.get("rule") == "authoritative_l0_current_front_complete_A_C_v1"
            and proof.get("verified") is True
            and proof.get("direction") == expected_direction
            and int(proof.get("terminal_atom_idx")) == indices[-1]
            and proof.get("proof_revision") == _outer_proof_revision(proof)
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _report_payload(bundle: Mapping[str, Any]) -> Mapping[str, Any]:
    return next((
        row.get("payload") or {}
        for row in (bundle.get("analysis_report") or {}).get("levels") or []
        if row.get("level") == "L0"
    ), {})


def _stable_center(center: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: center.get(key) for key in (
            "center_id", "core_segment_indices", "segment_indices",
            "zd", "zg", "dd", "gg",
        )
    }


def _stable_interval(span: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: span.get(key) for key in (
            "direction", "t1", "t2", "p1", "p2", "low", "high",
            "source_atomic_segment_indices", "source_root_l0_segment_indices",
        )
    }


def _stable_role(role: Mapping[str, Any]) -> dict[str, Any]:
    selection = role.get("candidate_selection") or {}
    return {
        "valid": role.get("valid"),
        "direction": role.get("direction") or role.get("walk_direction"),
        "segment_count": role.get("segment_count"),
        "relative_offsets": role.get("relative_offsets"),
        "segment_roles": role.get("segment_roles"),
        "centers": [_stable_center(center) for center in role.get("centers") or []],
        "connector_relative_offsets": role.get("connector_relative_offsets"),
        "leave_relative_offsets": role.get("leave_relative_offsets"),
        "protected_structure_violations": role.get("protected_structure_violations") or [],
        "hard_structure_violations": role.get("hard_structure_violations") or [],
        "candidate_selection": {
            key: selection.get(key) for key in (
                "selected_interpretation_hard_clean", "entry_relative_offsets",
                "selected_core_relative_offsets", "selected_center_count",
            )
        },
    }


def _outer_stable_proof_payload(proof: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in proof.items() if key != "proof_revision"}


def _outer_proof_revision(proof: Mapping[str, Any]) -> str:
    return canonical_revision(_outer_stable_proof_payload(proof))


def _eligible_owner(unit: Mapping[str, Any]) -> bool:
    completion = unit.get("completion_state")
    if completion not in {"forming", "complete"}:
        return False
    if unit.get("hard_structure_violations") or unit.get("protected_structure_violations"):
        return False
    if (unit.get("forming_role_frontier_witness")
            or unit.get("forming_unabsorbable_ddgg_witness")
            or unit.get("reverse_origin_witness")
            or unit.get("historical_prefix_excluded")):
        return False
    if completion == "forming" and (
        unit.get("unit_type") != "boundary_pending"
        or unit.get("is_sure") is not False
        or unit.get("boundary_pending_side", "suffix") not in {"suffix", "both"}
        or unit.get("forming_kind") in {"blocked_suffix", "residual"}
        or unit.get("unresolved_reason", "rightmost_walk_still_forming")
           != "rightmost_walk_still_forming"
    ):
        return False
    return True


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        values = [int(value) for value in row.get(
            "source_root_l0_segment_indices") or []]
    except (TypeError, ValueError):
        return []
    return values if values == sorted(set(values)) else []


def _continuous(rows: Sequence[Mapping[str, Any]]) -> bool:
    return all(
        parse_datetime(left.get("t2")) == parse_datetime(right.get("t1")) is not None
        and _same_price(left.get("p2"), right.get("p1"))
        and _direction(left) != _direction(right)
        for left, right in zip(rows, rows[1:])
    )


def _owner_role(unit: Mapping[str, Any]) -> Mapping[str, Any]:
    return (unit.get("forming_complete_role_diagnostic")
            or unit.get("l0_whole_priority_role_facts") or {})


def _owner_role_hard_clean(unit: Mapping[str, Any]) -> bool:
    role = _owner_role(unit)
    selection = role.get("candidate_selection") or {}
    indices = [int(value) for value in unit.get("segment_indices") or []]
    return (
        _eligible_owner(unit)
        and role.get("valid") is True
        and bool(indices)
        and role.get("segment_count") is not None
        and int(role.get("segment_count")) == len(indices)
        and role.get("relative_offsets") is not None
        and list(role.get("relative_offsets"))
           == list(range(len(indices)))
        and not role.get("hard_structure_violations")
        and not role.get("protected_structure_violations")
        and selection.get("selected_interpretation_hard_clean") is True
        and not unit.get("hard_structure_violations")
        and not unit.get("protected_structure_violations")
    )


def _owner_source_eligible(unit: Mapping[str, Any]) -> bool:
    return (
        _eligible_owner(unit)
        and not unit.get("hard_structure_violations")
        and not unit.get("protected_structure_violations")
    )


def _role_global_centers(unit: Mapping[str, Any]) -> list[dict[str, Any]]:
    role = _owner_role(unit)
    unit_indices = [int(value) for value in unit.get("segment_indices") or []]
    role_by_offset = {
        int(item["relative_offset"]): item
        for item in role.get("segment_roles") or []
        if isinstance(item, Mapping) and item.get("relative_offset") is not None
    }
    output = []
    for raw in role.get("centers") or []:
        center = dict(raw)
        try:
            members = [int(value) for value in center.get("segment_indices") or []]
            if not members:
                offsets = [int(value) for value in center.get(
                    "member_relative_offsets") or []]
                if (not offsets or any(
                    offset not in role_by_offset
                    or role_by_offset[offset].get("role")
                       not in {"center_member", "center_extension"}
                    or role_by_offset[offset].get("center_id") != center.get("center_id")
                    for offset in offsets
                )):
                    continue
                members = [unit_indices[offset] for offset in offsets]
            cores = [int(value) for value in center.get("core_segment_indices") or []]
            if not cores:
                core_offsets = [int(value) for value in center.get(
                    "core_relative_offsets") or []]
                if len(core_offsets) != 3 or any(offset not in role_by_offset
                                                for offset in core_offsets):
                    continue
                cores = [unit_indices[offset] for offset in core_offsets]
        except (TypeError, ValueError, IndexError):
            continue
        if members and cores:
            center["segment_indices"] = members
            center["core_segment_indices"] = cores
            output.append(center)
    return output


def _pre_return_role_frontier(
    unit: Mapping[str, Any], atoms: Mapping[int, Mapping[str, Any]], return_idx: int,
) -> tuple[Mapping[str, Any], Mapping[str, Any]] | None:
    """Prove roles through the leave inside the existing current owner.

    The active return is not a completed source atom. Its owner's full known
    physical suffix remains the BSP context, while only the already-confirmed
    pre-return frontier is checked for complete V40 structural qualification.
    This is a signal witness; it neither repartitions nor completes a movement.
    """
    indices = [int(idx) for idx in unit.get("segment_indices") or []]
    if not _owner_source_eligible(unit) or return_idx not in indices:
        return None
    frontier = indices[:indices.index(return_idx)]
    if len(frontier) < 5 or len(frontier) % 2 != 1:
        return None
    front_rows = [atoms[idx] for idx in frontier]
    if (any(row.get("is_sure") is not True for row in front_rows)
            or not _continuous(front_rows)
            or _direction(front_rows[0]) != _direction(front_rows[-1])
            or str(unit.get("direction")) != _direction(front_rows[0])):
        return None
    known_rows = [atoms[idx] for idx in sorted(atoms) if idx >= indices[0]]
    normalized = normalize_source(front_rows)
    context = L0ThirdBspContext(normalize_source(known_rows))
    candidates, _diagnostics = build_candidates(
        normalized, endpoint_policy="legacy_compatible", use_nine_shortcut=True,
        third_bsp_context=context, apply_third_bsp_gate=True,
        _start_offsets=[0], _end_limits={0:len(normalized)-1},
        _apply_reverse_origin_gate=True,
    )
    full = [row for row in candidates.get(0, [])
            if list(row.get("segment_indices") or []) == frontier]
    if len(full) != 1 or any(full[0].get(key) for key in (
        "hard_structure_violations", "protected_structure_violations",
        "third_bsp_boundary_violations", "third_bsp_return_violations",
        "third_bsp_return_events")):
        return None
    role = context.select_role_interpretation(
        normalized, apply_bsp_gate=True, preserve_non_extreme_front_members=True)
    view = {**dict(unit), "segment_indices":frontier,
            "forming_complete_role_diagnostic":role,
            "l0_whole_priority_role_facts":role}
    if not _owner_role_hard_clean(view):
        return None
    centers = role_centers(view)
    if center_range_violations(centers, atoms):
        return None
    witness = {
        "binding":"authoritative_owner_confirmed_pre_return_frontier_v1",
        "owner_unit_id":unit.get("final_unit_id"),
        "owner_segment_indices":indices,
        "front_segment_indices":frontier,
        "front_legs":[_leg_structure_payload(row) for row in front_rows],
        "known_tail_legs":[_leg_structure_payload(row) for row in known_rows
                           if int(row["idx"]) > frontier[-1]],
        "full_front_candidate":dict(full[0]), "role_evidence":_stable_role(role),
        "formal_completion":False, "source_is_sure_rewritten":False,
    }
    witness["proof_revision"] = canonical_revision(witness)
    return view, witness


def _structure_stable_payload(proof: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in proof.items() if key != "proof_revision"}


def _structure_proof_revision(proof: Mapping[str, Any]) -> str:
    return canonical_revision(_structure_stable_payload(proof))


def _structure_reject(family: str, reason: str) -> dict[str, Any]:
    proof = {
        "schema_version": STRUCTURE_PROOF_SCHEMA,
        "rule": "v40_authoritative_type_specific_current_return_v1",
        "verified": False,
        "family": family,
        "reasons": [reason],
        "movement_complete_required": False,
        "source_is_sure_rewritten": False,
    }
    proof["proof_revision"] = _structure_proof_revision(proof)
    return proof


def _leg_structure_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "segment_idx": int(row["idx"]),
        "direction": _direction(row),
        "t1": str(row.get("t1") or ""),
        "t2": str(row.get("t2") or ""),
        "p1": float(row["p1"]),
        "p2": float(row["p2"]),
        "low": float(row.get("low", min(float(row["p1"]), float(row["p2"])))),
        "high": float(row.get("high", max(float(row["p1"]), float(row["p2"])))),
        "is_sure": row.get("is_sure") is True,
        "unit_type": row.get("unit_type"),
        "root_l0_segment_indices": _roots(row),
    }


def _v40_current_structure_proof(
    *, family: str, report: Mapping[str, Any], symbol: str, base_level: str,
    first_class_anchors: Sequence[Mapping[str, Any]], cutoff: Any,
    terminal_atom_idx: int | None = None,
) -> dict[str, Any]:
    """Prove a 2/3-class current return without completing that return.

    This consumes the one authoritative V40 report.  It never reruns or
    rewrites a movement chain and only permits the physical terminal atom to
    remain native-active; every earlier structural atom is confirmed.
    """
    if family not in {"second", "third"}:
        return _structure_reject(family, "unsupported_bsp_family")
    try:
        atoms = {int(row["idx"]): row for row in report.get("segments") or []}
        units = list(report.get("final_units") or [])
        if not atoms or not units:
            return _structure_reject(family, "authoritative_structure_missing")
        current = units[-1]
        current_indices = [int(value) for value in current.get("segment_indices") or []]
        if not current_indices or current_indices[-1] not in atoms:
            return _structure_reject(family, "current_owner_source_missing")
        ordered_indices = sorted(atoms)
        selected_idx = int(terminal_atom_idx) if terminal_atom_idx is not None else current_indices[-1]
        if selected_idx not in ordered_indices[-2:]:
            return _structure_reject(family, "critical_return_not_at_physical_frontier")
        return_leg = atoms[selected_idx]
        return_idx = int(return_leg["idx"])
        trailing = [atoms[idx] for idx in ordered_indices if idx > return_idx]
        if len(trailing) > 1 or not _continuous([return_leg, *trailing]):
            return _structure_reject(family, "critical_return_reverse_tail_not_contiguous")
        if return_leg.get("is_sure") not in {True, False}:
            return _structure_reject(family, "current_return_source_state_invalid")
        owner_by_idx = {
            int(idx): unit for unit in units
            for idx in unit.get("segment_indices") or []
        }
        return_owner = owner_by_idx.get(return_idx)
        if return_owner is None or not _owner_source_eligible(return_owner):
            return _structure_reject(family, "current_return_owner_not_v40_hard_clean")
        position = {idx: pos for pos, idx in enumerate(ordered_indices)}
        cutoff_dt = parse_datetime(cutoff)
        if cutoff_dt is None:
            return _structure_reject(family, "signal_cutoff_invalid")

        if family == "second":
            eligible: list[tuple[int, Mapping[str, Any], Any]] = []
            for raw_anchor in first_class_anchors:
                if not isinstance(raw_anchor, Mapping):
                    continue
                anchor = raw_anchor.get("event") if isinstance(
                    raw_anchor.get("event"), Mapping) else raw_anchor
                if not isinstance(anchor, Mapping):
                    continue
                if (anchor.get("bsp_family") != "first"
                        or anchor.get("bsp_code") not in {"1B", "1S"}
                        or anchor.get("formal_bsp") is not True
                        or anchor.get("replay_only") is True
                        or anchor.get("anchor_source_prefix_verified") is not True
                        or not isinstance(anchor.get("first_signal_prefix_rows"), int)
                        or str(anchor.get("symbol") or "").strip().upper()
                           != str(symbol).strip().upper()
                        or str(anchor.get("base_level") or "").strip().upper()
                           != str(base_level).strip().upper()
                        or not fractal_signal_verified(anchor)):
                    continue
                anchor_signal_dt = parse_datetime(
                    anchor.get("first_signal_time"))
                if anchor_signal_dt is None or anchor_signal_dt >= cutoff_dt:
                    continue
                critical = anchor.get("critical_leg") or {}
                anchor_roots = [int(value) for value in critical.get(
                    "root_l0_segment_indices") or []]
                matching = [
                    idx for idx, row in atoms.items()
                    if _roots(row) == anchor_roots
                    and int(critical.get("segment_idx", idx)) == idx
                ]
                if len(matching) == 1:
                    eligible.append((matching[0], anchor, anchor_signal_dt))
            if not eligible:
                return _structure_reject(family, "prior_formal_first_anchor_missing")
            candidates = []
            for anchor_idx, anchor, anchor_signal_dt in eligible:
                anchor_pos = position.get(anchor_idx, -10)
                if anchor_pos + 2 >= len(ordered_indices):
                    continue
                departure_idx = ordered_indices[anchor_pos + 1]
                candidate_return_idx = ordered_indices[anchor_pos + 2]
                if candidate_return_idx != return_idx:
                    continue
                anchor_leg, departure = atoms[anchor_idx], atoms[departure_idx]
                internal_anchor = (anchor.get("signal_evidence") or {}).get("internal") or {}
                native_origin = internal_anchor.get("native_origin") or {}
                side = str(anchor.get("side") or "")
                direction = "down" if side == "buy" else "up" if side == "sell" else ""
                if (not direction
                        or anchor.get("bsp_code") != ("1B" if side == "buy" else "1S")
                        or parse_datetime(anchor_leg.get("t2"))
                           != parse_datetime(anchor.get("event_time"))
                        or not _same_price(anchor_leg.get("p2"), anchor.get("event_price"))
                        or parse_datetime(anchor_leg.get("t1"))
                           != parse_datetime(native_origin.get("t1"))
                        or not _same_price(anchor_leg.get("p1"), native_origin.get("p1"))
                        or anchor_leg.get("is_sure") is not True
                        or departure.get("is_sure") is not True
                        or [_direction(row) for row in (anchor_leg, departure, return_leg)]
                           != [direction, "up" if direction == "down" else "down", direction]
                        or not _continuous([anchor_leg, departure, return_leg])):
                    continue
                if anchor_signal_dt >= parse_datetime(return_leg.get("t1")):
                    continue
                first_extreme = float(anchor.get("event_price"))
                return_extreme = (
                    float(return_leg.get("low", min(float(return_leg["p1"]), float(return_leg["p2"]))))
                    if side == "buy" else
                    float(return_leg.get("high", max(float(return_leg["p1"]), float(return_leg["p2"]))))
                )
                if ((side == "buy" and return_extreme < first_extreme)
                        or (side == "sell" and return_extreme > first_extreme)):
                    continue
                candidates.append((anchor, anchor_leg, departure, direction, side,
                                   first_extreme, return_extreme))
            if len(candidates) != 1:
                return _structure_reject(
                    family, "second_current_first_return_not_unique_or_extreme_broken")
            anchor, anchor_leg, departure, direction, side, first_extreme, return_extreme = candidates[0]
            structural = {
                "first_anchor_event": dict(anchor),
                "first_anchor_leg": _leg_structure_payload(anchor_leg),
                "departure_leg": _leg_structure_payload(departure),
                "return_leg": _leg_structure_payload(return_leg),
                "first_extreme": first_extreme,
                "return_extreme": return_extreme,
                "extreme_operator": ">=" if side == "buy" else "<=",
                "first_leave_first_return_only": True,
            }
        else:
            third_candidates = []
            # A role center belongs to the authoritative owner in which it was
            # fixed.  The adjacent active return may be the first atom of the
            # next owner, but no other owner crossing is accepted.
            return_owner_pos = units.index(return_owner)
            return_owner_indices = [int(idx) for idx in return_owner.get("segment_indices") or []]
            for unit in reversed(units[max(0, return_owner_pos - 1):return_owner_pos + 1]):
                frontier_witness = None
                role_unit = unit
                if not _owner_role_hard_clean(role_unit):
                    frontier = _pre_return_role_frontier(unit, atoms, return_idx)
                    if frontier is None:
                        continue
                    role_unit, frontier_witness = frontier
                role = _owner_role(role_unit)
                for center in _role_global_centers(role_unit):
                    members = [int(value) for value in center.get(
                        "segment_indices") or center.get("core_segment_indices") or []]
                    cores = [int(value) for value in center.get(
                        "core_segment_indices") or []]
                    if (not members or len(cores) != 3
                            or len(members) not in {3, 5, 7}
                            or members != list(range(members[0], members[-1] + 1))
                            or any(idx not in members for idx in cores)):
                        continue
                    leave_idx = members[-1] + 1
                    if leave_idx not in atoms or return_idx != leave_idx + 1:
                        continue
                    member_rows = [atoms[idx] for idx in members if idx in atoms]
                    core_rows = [atoms[idx] for idx in cores if idx in atoms]
                    if len(member_rows) != len(members):
                        continue
                    actual_zd = max(float(row["low"]) for row in core_rows)
                    actual_zg = min(float(row["high"]) for row in core_rows)
                    actual_dd = min(float(row["low"]) for row in member_rows)
                    actual_gg = max(float(row["high"]) for row in member_rows)
                    if (actual_zd > actual_zg
                            or not _same_price(center.get("zd"), actual_zd)
                            or not _same_price(center.get("zg"), actual_zg)
                            or not _same_price(center.get("dd"), actual_dd)
                            or not _same_price(center.get("gg"), actual_gg)):
                        continue
                    departure = atoms[leave_idx]
                    if (any(row.get("is_sure") is not True for row in member_rows)
                            or departure.get("is_sure") is not True
                            or not _continuous([*member_rows, departure, return_leg])):
                        continue
                    leave_direction, return_direction = _direction(departure), _direction(return_leg)
                    if leave_direction == "up" and return_direction == "down":
                        side, direction = "buy", "down"
                        zd, zg = float(center["zd"]), float(center["zg"])
                        return_extreme = float(return_leg.get(
                            "low", min(float(return_leg["p1"]), float(return_leg["p2"]))))
                        valid = float(departure["p2"]) > zg and return_extreme >= zg
                    elif leave_direction == "down" and return_direction == "up":
                        side, direction = "sell", "up"
                        zd, zg = float(center["zd"]), float(center["zg"])
                        return_extreme = float(return_leg.get(
                            "high", max(float(return_leg["p1"]), float(return_leg["p2"]))))
                        valid = float(departure["p2"]) < zd and return_extreme <= zd
                    else:
                        continue
                    if not valid:
                        continue
                    departure_owner = owner_by_idx.get(leave_idx)
                    cross_owner = departure_owner is not return_owner
                    if cross_owner:
                        departure_indices = [int(value) for value in departure_owner.get(
                            "segment_indices") or []] if departure_owner else []
                        if (departure_owner is not unit
                                or departure_indices[-1:] != [leave_idx]
                                or return_owner_indices[:1] != [return_idx]
                                or units.index(return_owner) != units.index(departure_owner) + 1):
                            continue
                    third_candidates.append((unit, role, center, member_rows, departure,
                                             direction, side, zd, zg, return_extreme, cross_owner,
                                             frontier_witness))
            if len(third_candidates) != 1:
                return _structure_reject(
                    family, "third_authoritative_first_return_not_unique_or_outside_failed")
            (center_owner, role, center, member_rows, departure, direction, side,
             zd, zg, return_extreme, cross_owner, frontier_witness) = third_candidates[0]
            structural = {
                "center_owner_unit_id": center_owner.get("final_unit_id"),
                "return_owner_unit_id": return_owner.get("final_unit_id"),
                "cross_owner_return": cross_owner,
                "cross_owner_binding": (
                    "adjacent_previous_owner_terminal_leave_to_current_owner_first_return"
                    if cross_owner else "same_authoritative_owner"
                ),
                "center": _stable_center(center),
                "center_member_legs": [_leg_structure_payload(row) for row in member_rows],
                "departure_leg": _leg_structure_payload(departure),
                "return_leg": _leg_structure_payload(return_leg),
                "center_zd": zd,
                "center_zg": zg,
                "return_extreme": return_extreme,
                "boundary_operator": ">=" if side == "buy" else "<=",
                "first_leave_first_return_only": True,
                "role_evidence": _stable_role(role),
                "pre_return_role_frontier": frontier_witness,
            }

        roots = _roots(return_leg)
        if len(roots) != 1:
            return _structure_reject(family, "critical_return_not_single_root_l0_segment")
        proof = {
            "schema_version": STRUCTURE_PROOF_SCHEMA,
            "rule": "v40_authoritative_type_specific_current_return_v1",
            "verified": True,
            "family": family,
            "direction": direction,
            "side": side,
            "movement_complete_required": False,
            "formal_completion": False,
            "source_is_sure_rewritten": False,
            "critical_atom_idx": return_idx,
            "critical_root_l0_segment_index": roots[0],
            "critical_return_is_sure": return_leg.get("is_sure") is True,
            "physical_last_atom_idx": ordered_indices[-1],
            "physical_tail_after_return": [_leg_structure_payload(row) for row in trailing],
            "return_owner": {
                "final_unit_id": return_owner.get("final_unit_id"),
                "completion_state": return_owner.get("completion_state"),
                "unit_type": return_owner.get("unit_type"),
                "segment_indices": [int(value) for value in return_owner.get(
                    "segment_indices") or []],
                "source_eligible": True,
                "hard_structure_violations": return_owner.get(
                    "hard_structure_violations") or [],
                "protected_structure_violations": return_owner.get(
                    "protected_structure_violations") or [],
                "role_evidence": _stable_role(
                    _owner_role(return_owner)),
            },
            "structure": structural,
            "endpoint": {"time": str(return_leg["t2"]), "price": float(return_leg["p2"])},
            "reasons": [],
        }
        proof["proof_revision"] = _structure_proof_revision(proof)
        return proof
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return _structure_reject(family, "authoritative_structure_contract_invalid")


def _outer_front_proof(
    *,
    unit: Mapping[str, Any],
    source: Sequence[Mapping[str, Any]],
    direction: str,
    terminal_atom_idx: int,
    klines: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    proof: dict[str, Any] = {
        "schema_version": OUTER_PROOF_SCHEMA,
        "rule": "authoritative_l0_current_front_complete_A_C_v1",
        "verified": False,
        "direction": direction,
        "movement_complete_required": False,
        "formal_completion": False,
        "source_is_sure_rewritten": False,
        "reasons": [],
    }

    def reject(reason: str) -> dict[str, Any]:
        proof["reasons"] = [reason]
        proof["proof_revision"] = canonical_revision({
            key: proof.get(key) for key in (
                "rule", "verified", "direction", "reasons",
            )
        })
        return proof

    try:
        normalized = normalize_source(source)
        positions = {int(row["idx"]): pos for pos, row in enumerate(normalized)}
        if terminal_atom_idx not in positions:
            return reject("outer_terminal_atom_not_in_owner")
        terminal_pos = positions[terminal_atom_idx]
        if terminal_pos not in {len(normalized) - 1, len(normalized) - 2}:
            return reject("outer_terminal_C_not_at_current_front")
        if terminal_pos == len(normalized) - 2:
            tail = normalized[-1]
            terminal = normalized[terminal_pos]
            if (_direction(tail) == direction
                    or parse_datetime(terminal.get("t2")) != parse_datetime(tail.get("t1"))
                    or not _same_price(terminal.get("p2"), tail.get("p1"))):
                return reject("outer_adjacent_reverse_tail_binding_invalid")
        front = normalized[:terminal_pos + 1]
        if any(row.get("is_sure") is not True for row in front[:-1]):
            return reject("outer_upstream_source_unconfirmed")
        if front[-1].get("is_sure") not in {True, False}:
            return reject("outer_terminal_source_state_invalid")
        # Candidate enumeration is bounded at the selected C endpoint, while
        # the BSP context retains the owner's complete known physical tail so
        # a later adjacent return/reversal cannot be hidden by truncation.
        context = L0ThirdBspContext(normalized)
        candidates, diagnostics = build_candidates(
            front,
            endpoint_policy="legacy_compatible",
            use_nine_shortcut=True,
            third_bsp_context=context,
            apply_third_bsp_gate=True,
            _start_offsets=[0],
            _end_limits={0: len(front) - 1},
            _apply_reverse_origin_gate=True,
        )
        expected = [int(row["idx"]) for row in front]
        full = [candidate for candidate in candidates.get(0, [])
                if list(candidate.get("segment_indices") or []) == expected]
        proof["v40_candidate_diagnostics"] = diagnostics
        if len(full) != 1:
            return reject("outer_full_current_front_v40_candidate_rejected")
        if (full[0].get("hard_structure_violations")
                or full[0].get("protected_structure_violations")
                or full[0].get("third_bsp_boundary_violations")
                or full[0].get("third_bsp_return_violations")
                or full[0].get("third_bsp_return_events")):
            return reject("outer_full_current_front_v40_candidate_conflicted")
        role = context.select_role_interpretation(
            front,
            apply_bsp_gate=True,
            preserve_non_extreme_front_members=True,
        )
        role_selection = role.get("candidate_selection") or {}
        if (role.get("valid") is not True
                or role.get("protected_structure_violations")
                or role.get("hard_structure_violations")
                or role_selection.get("selected_interpretation_hard_clean") is not True):
            return reject("outer_current_front_role_not_hard_clean")
        role_unit = {"segment_indices": expected, "l0_whole_priority_role_facts": role}
        atoms = {int(row["idx"]): row for row in front}
        centers = role_centers(role_unit)
        violations = center_range_violations(centers, atoms)
        if violations:
            proof["center_range_violations"] = violations
            return reject("outer_center_dd_gg_overlap")
        if len(centers) < 2:
            return reject("outer_two_separated_centers_missing")
        previous, current = centers[-2:]
        separated = (
            float(current["zd"]) < float(previous["zd"])
            and float(current["zg"]) < float(previous["zg"])
            if direction == "down"
            else float(current["zd"]) > float(previous["zd"])
            and float(current["zg"]) > float(previous["zg"])
        )
        if not separated:
            return reject("outer_centers_not_directionally_separated")
        same_direction_rows = [row for row in front if _direction(row) == direction]
        same_direction_prices = [float(row["p2"]) for row in same_direction_rows]
        terminal_price = float(front[-1]["p2"])
        directional_extreme = (
            min(same_direction_prices) if direction == "down"
            else max(same_direction_prices)
        )
        if not _same_price(terminal_price, directional_extreme):
            return reject("outer_endpoint_not_directional_extreme_p2")
        center_boundary = float(current["dd"] if direction == "down" else current["gg"])
        if ((direction == "down" and terminal_price >= center_boundary)
                or (direction == "up" and terminal_price <= center_boundary)):
            return reject("outer_endpoint_not_strictly_beyond_current_center")
        entry_rows, exit_rows = complete_outer_intervals(
            previous, current, atoms, direction=direction)
        entry_span = interval_span(entry_rows, direction=direction)
        exit_span = interval_span(exit_rows, direction=direction)
        if (any(row.get("is_sure") is not True for row in entry_rows)
                or any(row.get("is_sure") is not True for row in exit_rows[:-1])
                or int(exit_rows[-1]["idx"]) != terminal_atom_idx):
            return reject("outer_complete_A_C_confirmation_scope_invalid")
        extended = (
            float(exit_span["low"]) < float(entry_span["low"])
            if direction == "down"
            else float(exit_span["high"]) > float(entry_span["high"])
        )
        if not extended:
            return reject("outer_complete_C_not_new_extreme_vs_A")
        metrics = build_segment_macd_metrics_by_idx(segments=front, klines=klines)
        revisions = {str(value.get("macd_revision") or "") for value in metrics.values()}
        if len(revisions) != 1 or not next(iter(revisions), ""):
            return reject("outer_complete_A_C_macd_binding_invalid")
        revision = next(iter(revisions))
        entry_metric = interval_macd_metrics(
            entry_rows, metrics, direction=direction, revision=revision)
        exit_metric = interval_macd_metrics(
            exit_rows, metrics, direction=direction, revision=revision)
        macd = completed_leg_directional_macd_area_proxy(
            entry_metric, exit_metric, direction=direction)
        if macd.get("available") is not True:
            return reject("outer_complete_A_C_macd_unavailable")
        if macd.get("strict_macd_divergence") is not True:
            proof["complete_A_C_macd"] = macd
            return reject("outer_complete_A_C_not_divergent")
        proof.update(
            verified=True,
            reasons=[],
            owner_unit={
                "final_unit_id": unit.get("final_unit_id"),
                "completion_state": unit.get("completion_state"),
                "unit_type": unit.get("unit_type"),
                "forming_kind": unit.get("forming_kind"),
                "direction": unit.get("direction"),
                "segment_indices": [int(value) for value in unit.get("segment_indices") or []],
            },
            front_segment_indices=expected,
            source_anchor={
                "segment_idx": int(front[0]["idx"]),
                "t1": str(front[0]["t1"]),
                "p1": float(front[0]["p1"]),
                "direction": direction,
            },
            terminal_atom_idx=terminal_atom_idx,
            terminal_atom_is_sure=front[-1].get("is_sure") is True,
            centers=[_stable_center(center) for center in centers],
            complete_A=_stable_interval(entry_span),
            complete_C=_stable_interval(exit_span),
            complete_A_C_macd=macd,
            macd_revision=revision,
            macd_method="completed_leg_directional_macd_area_proxy",
            directional_endpoint_extreme={
                "source_segment_indices": [int(row["idx"]) for row in same_direction_rows],
                "endpoint_prices": same_direction_prices,
                "selected_price": terminal_price,
                "comparison": "min" if direction == "down" else "max",
            },
            current_center_extreme_gate={
                "center_id": current.get("center_id"),
                "boundary_name": "dd" if direction == "down" else "gg",
                "boundary_price": center_boundary,
                "selected_price": terminal_price,
                "operator": "<" if direction == "down" else ">",
            },
            role_evidence=role,
            full_front_candidate=full[0],
            endpoint={"time": str(front[-1]["t2"]), "price": float(front[-1]["p2"])},
        )
        proof["proof_revision"] = _outer_proof_revision(proof)
        return proof
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return reject("outer_current_front_source_contract_invalid")


def _event_identity(
    *, symbol: str, base_level: str, side: str,
    outer: Mapping[str, Any], internal: Mapping[str, Any],
) -> str:
    centers = outer.get("centers") or []
    internal_centers = internal.get("centers") or []
    stable = {
        "symbol": symbol,
        "base_level": str(base_level).upper(),
        "side": side,
        "outer_source_anchor": outer.get("source_anchor"),
        "outer_core": [center.get("core_segment_indices") for center in centers],
        "terminal_endpoint": outer.get("endpoint"),
        "native_origin": internal.get("native_origin"),
        "native_constituent_start": (internal.get("native_constituent_stroke_indices") or [None])[0],
        "internal_core": [center.get("core_segment_indices") for center in internal_centers],
    }
    return "fractal_bsp_" + canonical_revision(stable).split(":", 1)[-1]


def _evidence_revision(evidence: Mapping[str, Any]) -> str:
    outer = evidence.get("outer") or {}
    internal = evidence.get("internal") or {}
    fractal = evidence.get("fractal") or {}
    stable = {
        "rule": RULE,
        "outer": {
            "proof_revision": outer.get("proof_revision"),
            "front_segment_indices": outer.get("front_segment_indices"),
            "source_anchor": outer.get("source_anchor"),
            "centers": outer.get("centers"),
            "complete_A": outer.get("complete_A"),
            "complete_C": outer.get("complete_C"),
            "endpoint": outer.get("endpoint"),
        },
        "internal": {
            "proof_revision": internal.get("proof_revision"),
            "native_parent_segment_idx": internal.get("native_parent_segment_idx"),
            "native_origin": internal.get("native_origin"),
            "native_constituent_stroke_indices": internal.get("native_constituent_stroke_indices"),
            "complete_A": internal.get("complete_A"),
            "complete_C": internal.get("complete_C"),
            "endpoint": internal.get("endpoint"),
        },
        "structure": {
            "proof_revision": (evidence.get("structure") or {}).get("proof_revision"),
            "family": (evidence.get("structure") or {}).get("family"),
            "critical_atom_idx": (evidence.get("structure") or {}).get(
                "critical_atom_idx"),
            "critical_root_l0_segment_index": (
                evidence.get("structure") or {}).get(
                    "critical_root_l0_segment_index"),
            "endpoint": (evidence.get("structure") or {}).get("endpoint"),
        },
        "fractal": {
            key: fractal.get(key) for key in (
                "type", "confirmed", "fractal_idx", "middle_raw_end_bar_idx",
                "formed_at_bar_idx", "right_raw_end_bar_idx", "formed_at_time",
                "evidence_time",
            )
        },
    }
    return canonical_revision(stable)


def _structure_proof_verified(
    proof: Mapping[str, Any], *, expected_family: str,
    expected_direction: str, expected_symbol: str = "", expected_base_level: str = "",
) -> bool:
    try:
        if (proof.get("schema_version") != STRUCTURE_PROOF_SCHEMA
                or proof.get("rule") != "v40_authoritative_type_specific_current_return_v1"
                or proof.get("verified") is not True
                or proof.get("family") != expected_family
                or proof.get("direction") != expected_direction
                or proof.get("side") != ("buy" if expected_direction == "down" else "sell")
                or proof.get("movement_complete_required") is not False
                or proof.get("formal_completion") is not False
                or proof.get("source_is_sure_rewritten") is not False
                or proof.get("reasons")
                or proof.get("proof_revision") != _structure_proof_revision(proof)):
            return False
        owner = proof.get("return_owner") or {}
        role = owner.get("role_evidence") or {}
        selection = role.get("candidate_selection") or {}
        indices = [int(value) for value in owner.get("segment_indices") or []]
        critical_idx = int(proof["critical_atom_idx"])
        tail = list(proof.get("physical_tail_after_return") or [])
        physical_last = int(proof.get("physical_last_atom_idx", critical_idx))
        if (not indices or critical_idx not in indices
                or physical_last != critical_idx + len(tail) or len(tail) > 1
                or owner.get("source_eligible") is not True
                or owner.get("hard_structure_violations")
                or owner.get("protected_structure_violations")
                or (role.get("valid") is not None and (
                    role.get("valid") is not True
                    or role.get("hard_structure_violations")
                    or role.get("protected_structure_violations")
                    or selection.get("selected_interpretation_hard_clean") is not True
                ))):
            return False
        structure = proof.get("structure") or {}
        return_leg = structure.get("return_leg") or {}
        if (any(int(row.get("segment_idx")) != critical_idx + pos
                for pos, row in enumerate(tail, 1))
                or not _continuous([return_leg, *tail])):
            return False
        if (int(return_leg.get("segment_idx")) != int(proof["critical_atom_idx"])
                or [int(value) for value in return_leg.get(
                    "root_l0_segment_indices") or []]
                   != [int(proof["critical_root_l0_segment_index"])]
                or return_leg.get("direction") != expected_direction
                or return_leg.get("is_sure") != proof.get("critical_return_is_sure")
                or parse_datetime(return_leg.get("t2"))
                   != parse_datetime((proof.get("endpoint") or {}).get("time"))
                or not _same_price(return_leg.get("p2"),
                                   (proof.get("endpoint") or {}).get("price"))):
            return False
        legs: list[Mapping[str, Any]]
        if expected_family == "second":
            anchor = structure.get("first_anchor_event") or {}
            anchor_leg = structure.get("first_anchor_leg") or {}
            departure = structure.get("departure_leg") or {}
            if (anchor.get("bsp_family") != "first"
                    or anchor.get("bsp_code")
                       != ("1B" if expected_direction == "down" else "1S")
                    or anchor.get("side") != proof.get("side")
                    or not fractal_signal_verified(anchor)
                    or expected_symbol and str(anchor.get("symbol") or "").upper()
                       != expected_symbol.upper()
                    or expected_base_level and str(anchor.get("base_level") or "").upper()
                       != expected_base_level.upper()
                    or anchor_leg.get("is_sure") is not True
                    or departure.get("is_sure") is not True
                    or departure.get("direction")
                       != ("up" if expected_direction == "down" else "down")
                    or parse_datetime(anchor.get("first_signal_time")) is None
                    or parse_datetime(anchor.get("first_signal_time"))
                       >= parse_datetime(return_leg.get("t1"))
                    or structure.get("first_leave_first_return_only") is not True):
                return False
            first_extreme = float(structure["first_extreme"])
            return_extreme = float(structure["return_extreme"])
            if ((expected_direction == "down" and return_extreme < first_extreme)
                    or (expected_direction == "up" and return_extreme > first_extreme)):
                return False
            legs = [anchor_leg, departure, return_leg]
        elif expected_family == "third":
            members = list(structure.get("center_member_legs") or [])
            departure = structure.get("departure_leg") or {}
            if (len(members) < 3
                    or any(row.get("is_sure") is not True for row in members)
                    or departure.get("is_sure") is not True
                    or structure.get("first_leave_first_return_only") is not True):
                return False
            zd, zg = float(structure["center_zd"]), float(structure["center_zg"])
            ret = float(structure["return_extreme"])
            center = structure.get("center") or {}
            member_indices = [int(row.get("segment_idx")) for row in members]
            if ([int(value) for value in center.get("segment_indices") or []]
                    != member_indices
                    or not _same_price(center.get("zd"), zd)
                    or not _same_price(center.get("zg"), zg)):
                return False
            if expected_direction == "down":
                valid = (departure.get("direction") == "up"
                         and float(departure["p2"]) > zg and ret >= zg)
            else:
                valid = (departure.get("direction") == "down"
                         and float(departure["p2"]) < zd and ret <= zd)
            if not valid:
                return False
            cross_owner = structure.get("cross_owner_return")
            center_owner_id = structure.get("center_owner_unit_id")
            return_owner_id = structure.get("return_owner_unit_id")
            if (
                cross_owner is True
                and (
                    center_owner_id == return_owner_id
                    or structure.get("cross_owner_binding")
                    != "adjacent_previous_owner_terminal_leave_to_current_owner_first_return"
                )
            ) or (
                cross_owner is False
                and (
                    center_owner_id != return_owner_id
                    or structure.get("cross_owner_binding") != "same_authoritative_owner"
                )
            ):
                return False
            role = structure.get("role_evidence") or {}
            role_selection = role.get("candidate_selection") or {}
            if (role.get("valid") is not True
                    or role.get("hard_structure_violations")
                    or role.get("protected_structure_violations")
                    or role_selection.get(
                        "selected_interpretation_hard_clean") is not True):
                return False
            frontier = structure.get("pre_return_role_frontier")
            if frontier is not None:
                front_ids = [int(idx) for idx in frontier.get("front_segment_indices") or []]
                owner_ids = [int(idx) for idx in frontier.get("owner_segment_indices") or []]
                front_legs = list(frontier.get("front_legs") or [])
                candidate = frontier.get("full_front_candidate") or {}
                if (frontier.get("binding") != "authoritative_owner_confirmed_pre_return_frontier_v1"
                        or frontier.get("owner_unit_id") != return_owner_id
                        or owner_ids != indices or owner_ids[:len(front_ids)] != front_ids
                        or not front_ids or front_ids[-1] + 1 != critical_idx
                        or [int(row.get("segment_idx")) for row in front_legs] != front_ids
                        or any(row.get("is_sure") is not True for row in front_legs)
                        or not _continuous(front_legs)
                        or front_legs[-1] != departure
                        or list(candidate.get("segment_indices") or []) != front_ids
                        or any(candidate.get(key) for key in (
                            "hard_structure_violations", "protected_structure_violations",
                            "third_bsp_boundary_violations", "third_bsp_return_violations",
                            "third_bsp_return_events"))
                        or frontier.get("role_evidence") != role
                        or frontier.get("known_tail_legs") != [return_leg, *tail]
                        or frontier.get("formal_completion") is not False
                        or frontier.get("source_is_sure_rewritten") is not False
                        or frontier.get("proof_revision") != canonical_revision({
                            key:value for key,value in frontier.items() if key != "proof_revision"})):
                    return False
            legs = [*members, departure, return_leg]
        else:
            return False
        return _continuous(legs)
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return False


def _native_binding_for_atom(
    *, atom: Mapping[str, Any], rust_payload: Mapping[str, Any],
) -> tuple[int, Mapping[str, Any]] | None:
    roots = _roots(atom)
    if len(roots) != 1:
        return None
    raw_segments = rust_payload.get("segments") or []
    native_segments = (rust_payload.get("terminal_source") or {}).get("segments") or []
    root = roots[0]
    if not 1 <= root <= len(raw_segments):
        return None
    raw = raw_segments[root - 1]
    if not _same_geometry(raw, atom):
        return None
    matches = [native for native in native_segments[-3:]
               if _same_geometry(raw, native)
               and raw.get("begin_idx") == native.get("begin_bar_idx")
               and raw.get("end_idx") == native.get("end_bar_idx")]
    return (root, matches[0]) if len(matches) == 1 else None


def _followup_event(
    *, structure: Mapping[str, Any], internal: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]], symbol: str, base_level: str,
) -> dict[str, Any]:
    family = str(structure["family"])
    direction = str(structure["direction"])
    side = "buy" if direction == "down" else "sell"
    code = ("2" if family == "second" else "3") + ("B" if side == "buy" else "S")
    endpoint = internal["endpoint"]
    fractal = internal["endpoint_fractal"]
    evidence = {
        "verified": True,
        "rule": RULE,
        "structure": structure,
        "internal": internal,
        "fractal": fractal,
        "same_terminal_endpoint": True,
    }
    evidence["evidence_revision"] = _evidence_revision(evidence)
    stable_identity = {
        "symbol": symbol,
        "base_level": str(base_level).upper(),
        "bsp_code": code,
        "structure_family": family,
        "structure_origin": (
            (structure.get("structure") or {}).get("first_anchor_event", {}).get("event_id")
            if family == "second" else
            (structure.get("structure") or {}).get("center_owner_unit_id")
        ),
        "critical_root_l0_segment_index": structure["critical_root_l0_segment_index"],
        "endpoint": endpoint,
        "native_origin": internal.get("native_origin"),
    }
    cutoff = str(klines[-1].get("closed_at") or klines[-1]["time"])
    structure_details = structure.get("structure") or {}
    invalidation_price = (
        float(structure_details["first_extreme"])
        if family == "second" else
        float(structure_details["center_zg" if side == "buy" else "center_zd"])
    )
    event = {
        "event_id": "fractal_bsp_" + canonical_revision(stable_identity).split(":", 1)[-1],
        "symbol": symbol,
        "base_level": base_level,
        "target_level": "L0",
        "bsp_code": code,
        "bsp_label": {"2B": "二买", "2S": "二卖", "3B": "三买", "3S": "三卖"}[code],
        "bsp_family": family,
        "side": side,
        "signal_kind": "divergence_fractal",
        "state": "ELIGIBLE",
        "recommendation_status": "eligible",
        "formal_bsp": True,
        "execution_claimed": False,
        "movement_complete_required": False,
        "formal_completion": False,
        "event_time": endpoint["time"],
        "event_price": float(endpoint["price"]),
        "confirmation_time": cutoff,
        "fractal_confirmation_time": fractal.get("evidence_time") or fractal.get("formed_at_time"),
        "signal_price": float(klines[-1]["close"]),
        "signal_price_basis": "first_processed_closed_bar_close_not_fill",
        "invalidation": {
            "rule": (
                "first_class_extreme_broken"
                if family == "second" else "pullback_reenters_center"
            ),
            "price": invalidation_price,
            "operator": "<" if side == "buy" else ">",
            "reference": (
                "first_anchor.event_price"
                if family == "second" else
                ("center.zg" if side == "buy" else "center.zd")
            ),
        },
        "critical_leg": {
            "segment_idx": int(structure["critical_atom_idx"]),
            "root_l0_segment_indices": [int(structure["critical_root_l0_segment_index"])],
            "native_segment_idx": int(internal["native_parent_segment_idx"]),
            "constituent_stroke_indices": list(internal["native_constituent_stroke_indices"]),
            "coordinate_lane": "authoritative_report_plus_rust_terminal_source",
        },
        "signal_evidence": evidence,
        "internal_divergence": {
            "schema_version": FRONT_PROOF_SCHEMA,
            "rule": FRONT_PROOF_RULE,
            "qualified": True,
            "status": "VERIFIED_INTERNAL_TERMINATION_FRONT_DIVERGENCE",
            "strict_internal_structure_verified": True,
            "strict_lower_level_trend_claimed": internal.get("comparison_mode") == "multi_center_trend",
            "comparison_mode": internal.get("comparison_mode"),
            "internal_trend_proof": internal,
            "proof_revision": internal["proof_revision"],
        },
        "stock_screening": {
            "qualified": True,
            "rule": "type_specific_structure_internal_termination_fractal",
            "outer_divergence": False,
            "type_specific_structure": True,
            "internal_divergence": True,
            "terminal_fractal_confirmed": True,
        },
    }
    event["event_revision"] = canonical_revision({
        "event_id": event["event_id"], "event_time": event["event_time"],
        "event_price": event["event_price"], "signal_price": event["signal_price"],
        "evidence_revision": evidence["evidence_revision"],
    })
    return event


def derive_fractal_bsp_events(
    *, bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]], symbol: str, base_level: str,
    first_class_anchors: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "schema_version": SCHEMA,
        "rule": RULE,
        "events": [],
        "diagnostics": {"considered": 0, "rejections": []},
    }
    try:
        if not klines:
            return result
        report = _report_payload(bundle)
        if report.get("rule_version") != RULE_VERSION:
            result["diagnostics"]["rejections"].append("authoritative_rule_mismatch")
            return result
        terminal = rust_payload.get("terminal_source") or {}
        if parse_datetime(terminal.get("as_of_bar_time")) != parse_datetime(klines[-1].get("time")):
            result["diagnostics"]["rejections"].append("source_snapshot_mismatch")
            return result
        atoms = {int(row["idx"]): row for row in report.get("segments") or []}
        units = list(report.get("final_units") or [])
        if not atoms or not units:
            return result
        unit = units[-1]
        if not _eligible_owner(unit):
            result["diagnostics"]["rejections"].append("current_authoritative_owner_not_eligible")
            return result
        indices = [int(value) for value in unit.get("segment_indices") or []]
        if not indices or any(value not in atoms for value in indices):
            result["diagnostics"]["rejections"].append("owner_source_missing")
            return result
        source = [atoms[value] for value in indices]
        for left, right in zip(source, source[1:]):
            if (parse_datetime(left.get("t2")) != parse_datetime(right.get("t1"))
                    or not _same_price(left.get("p2"), right.get("p1"))
                    or _direction(left) == _direction(right)):
                result["diagnostics"]["rejections"].append("owner_source_not_contiguous")
                return result
        direction = str(unit.get("direction") or "").lower()
        if direction not in {"up", "down"}:
            return result
        raw_segments = rust_payload.get("segments") or []
        native_segments = (rust_payload.get("terminal_source") or {}).get("segments") or []
        expected_native_direction = direction
        candidates = [row for row in native_segments[-2:] if _direction(row) == expected_native_direction]
        for native in reversed(candidates):
            result["diagnostics"]["considered"] += 1
            raw_matches = [
                (position, raw) for position, raw in enumerate(raw_segments, 1)
                if _same_geometry(raw, native)
                and raw.get("begin_idx") == native.get("begin_bar_idx")
                and raw.get("end_idx") == native.get("end_bar_idx")
            ]
            if len(raw_matches) != 1:
                result["diagnostics"]["rejections"].append("native_raw_root_binding_invalid")
                continue
            root, raw = raw_matches[0]
            source_matches = [row for row in source
                              if list(row.get("source_root_l0_segment_indices") or []) == [root]
                              and _same_geometry(row, raw)]
            if len(source_matches) != 1:
                result["diagnostics"]["rejections"].append("native_owner_source_binding_invalid")
                continue
            atom = source_matches[0]
            outer = _outer_front_proof(
                unit=unit, source=source, direction=direction,
                terminal_atom_idx=int(atom["idx"]), klines=klines)
            if outer.get("verified") is not True:
                result["diagnostics"]["rejections"].extend(outer.get("reasons") or [])
                continue
            internal = verify_parent_bound_internal_front(
                direction=direction,
                root_l0_segment_index=root,
                source_atom=atom,
                rust_payload=rust_payload,
                klines=klines,
            )
            if internal.get("verified") is not True:
                result["diagnostics"]["rejections"].extend(internal.get("reasons") or [])
                continue
            if (parse_datetime((outer.get("endpoint") or {}).get("time"))
                    != parse_datetime((internal.get("endpoint") or {}).get("time"))
                    or not _same_price((outer.get("endpoint") or {}).get("price"),
                                       (internal.get("endpoint") or {}).get("price"))):
                result["diagnostics"]["rejections"].append("outer_internal_endpoint_mismatch")
                continue
            endpoint = internal["endpoint"]
            fractal = internal["endpoint_fractal"]
            side = "buy" if direction == "down" else "sell"
            code = "1B" if side == "buy" else "1S"
            signal_evidence = {
                "verified": True,
                "rule": RULE,
                "outer": outer,
                "internal": internal,
                "fractal": fractal,
                "same_terminal_endpoint": True,
            }
            signal_evidence["evidence_revision"] = _evidence_revision(signal_evidence)
            cutoff = str(klines[-1].get("closed_at") or klines[-1]["time"])
            event = {
                "event_id": _event_identity(
                    symbol=symbol, base_level=base_level, side=side,
                    outer=outer, internal=internal),
                "symbol": symbol,
                "base_level": base_level,
                "target_level": "L0",
                "bsp_code": code,
                "bsp_label": "一买" if code == "1B" else "一卖",
                "bsp_family": "first",
                "side": side,
                "signal_kind": "divergence_fractal",
                "state": "ELIGIBLE",
                "recommendation_status": "eligible",
                "formal_bsp": True,
                "execution_claimed": False,
                "movement_complete_required": False,
                "formal_completion": False,
                "event_time": endpoint["time"],
                "event_price": float(endpoint["price"]),
                "confirmation_time": cutoff,
                "fractal_confirmation_time": fractal.get("evidence_time") or fractal.get("formed_at_time"),
                "signal_price": float(klines[-1]["close"]),
                "signal_price_basis": "first_processed_closed_5M_bar_close_not_fill",
                "invalidation": {
                    "price": float(endpoint["price"]),
                    "operator": "<" if side == "buy" else ">",
                },
                "critical_leg": {
                    "segment_idx": int(atom["idx"]),
                    "root_l0_segment_indices": [root],
                    "native_segment_idx": int(internal["native_parent_segment_idx"]),
                    "constituent_stroke_indices": list(
                        internal["native_constituent_stroke_indices"]),
                    "coordinate_lane": "authoritative_report_plus_rust_terminal_source",
                },
                "signal_evidence": signal_evidence,
                "internal_divergence": {
                    "schema_version": FRONT_PROOF_SCHEMA,
                    "rule": FRONT_PROOF_RULE,
                    "qualified": True,
                    "status": "VERIFIED_INTERNAL_TREND_FRONT_DIVERGENCE",
                    "strict_internal_structure_verified": True,
                    "strict_lower_level_trend_claimed": True,
                    "internal_trend_proof": internal,
                    "proof_revision": internal["proof_revision"],
                },
                "stock_screening": {
                    "qualified": True,
                    "rule": "three_stage_divergence_fractal",
                    "outer_divergence": True,
                    "internal_divergence": True,
                    "terminal_fractal_confirmed": True,
                },
            }
            event["event_revision"] = canonical_revision({
                "event_id": event["event_id"],
                "event_time": event["event_time"],
                "event_price": event["event_price"],
                "signal_price": event["signal_price"],
                "evidence_revision": signal_evidence["evidence_revision"],
            })
            result["events"].append(event)
            break

        # Second/third points retain their own same-level structural
        # definitions.  Their only shared trigger with first-class points is
        # the lower-level termination proof plus the matching closed-bar
        # endpoint fractal.  The return itself may remain native-active.
        cutoff = klines[-1].get("closed_at") or klines[-1].get("time")
        for family, terminal_idx in (
            (family, idx) for family in ("second", "third")
            for idx in sorted(atoms)[-2:]
        ):
            structure = _v40_current_structure_proof(
                family=family,
                report=report,
                symbol=symbol,
                base_level=base_level,
                first_class_anchors=first_class_anchors,
                cutoff=cutoff,
                terminal_atom_idx=terminal_idx,
            )
            if (structure.get("verified") is not True
                    or structure.get("family") != family):
                result["diagnostics"]["rejections"].extend(
                    structure.get("reasons") or [])
                continue
            critical_idx = int(structure["critical_atom_idx"])
            atom = atoms.get(critical_idx)
            if atom is None:
                result["diagnostics"]["rejections"].append(
                    f"{family}_critical_atom_missing")
                continue
            binding = _native_binding_for_atom(atom=atom, rust_payload=rust_payload)
            if binding is None:
                result["diagnostics"]["rejections"].append(
                    f"{family}_native_raw_root_binding_invalid")
                continue
            root, native = binding
            direction = str(structure["direction"])
            internal = verify_parent_bound_internal_front(
                direction=direction,
                root_l0_segment_index=root,
                source_atom=atom,
                rust_payload=rust_payload,
                klines=klines,
                allow_single_center=True,
            )
            if internal.get("verified") is not True:
                result["diagnostics"]["rejections"].extend(
                    internal.get("reasons") or [])
                continue
            if (int(internal.get("native_parent_segment_idx")) != int(native["idx"])
                    or parse_datetime((structure.get("endpoint") or {}).get("time"))
                       != parse_datetime((internal.get("endpoint") or {}).get("time"))
                    or not _same_price((structure.get("endpoint") or {}).get("price"),
                                       (internal.get("endpoint") or {}).get("price"))):
                result["diagnostics"]["rejections"].append(
                    f"{family}_structure_internal_endpoint_mismatch")
                continue
            event = _followup_event(
                structure=structure,
                internal=internal,
                klines=klines,
                symbol=symbol,
                base_level=base_level,
            )
            if not any(row.get("event_id") == event["event_id"] for row in result["events"]):
                result["events"].append(event)
        result["diagnostics"]["rejections"] = list(dict.fromkeys(
            result["diagnostics"]["rejections"]))
        return result
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        result["diagnostics"]["rejections"].append("fractal_bsp_source_contract_invalid")
        return result


def fractal_signal_verified(event: Mapping[str, Any]) -> bool:
    """Strict projection guard for the formal divergence-fractal lane."""
    evidence = event.get("signal_evidence") or {}
    outer = evidence.get("outer") or {}
    internal = evidence.get("internal") or {}
    fractal = evidence.get("fractal") or {}
    critical = event.get("critical_leg") or {}
    code = str(event.get("bsp_code") or "")
    expected_direction = "down" if code.endswith("B") else "up"
    expected_side = "buy" if expected_direction == "down" else "sell"
    expected_fractal = "bottom" if expected_direction == "down" else "top"
    try:
        outer_endpoint = outer.get("endpoint") or {}
        internal_endpoint = internal.get("endpoint") or {}
        common = (
            event.get("signal_kind") == "divergence_fractal"
            and code in {"1B", "1S", "2B", "2S", "3B", "3S"}
            and event.get("side") == expected_side
            and evidence.get("verified") is True
            and evidence.get("rule") == RULE
            and evidence.get("same_terminal_endpoint") is True
            and fractal == (internal.get("endpoint_fractal") or {})
            and fractal.get("confirmed") is True
            and fractal.get("type") == expected_fractal
            and int(fractal["formed_at_bar_idx"]) == int(fractal["right_raw_end_bar_idx"])
            and parse_datetime(event.get("event_time"))
                == parse_datetime(internal_endpoint.get("time"))
            and _same_price(event.get("event_price"), internal_endpoint.get("price"))
            and [int(value) for value in critical.get("root_l0_segment_indices") or []]
                == [int(internal.get("root_l0_segment_index"))]
            and int(critical.get("native_segment_idx"))
                == int(internal.get("native_parent_segment_idx"))
            and [int(value) for value in critical.get("constituent_stroke_indices") or []]
                == [int(value) for value in internal.get(
                    "native_constituent_stroke_indices") or []]
            and evidence.get("evidence_revision") == _evidence_revision(evidence)
        )
        if not common:
            return False
        family = str(event.get("bsp_family") or "")
        if code in {"1B", "1S"}:
            return (
                family == "first"
                and _outer_proof_verified(outer, expected_direction=expected_direction)
                and internal_front_proof_verified(
                    internal, expected_direction=expected_direction,
                    allow_single_center=False)
                and parse_datetime(outer_endpoint.get("time"))
                   == parse_datetime(internal_endpoint.get("time"))
                and _same_price(outer_endpoint.get("price"), internal_endpoint.get("price"))
                and int(critical.get("segment_idx")) == int(outer.get("terminal_atom_idx"))
            )
        expected_family = "second" if code.startswith("2") else "third"
        structure = evidence.get("structure") or {}
        structure_endpoint = structure.get("endpoint") or {}
        structure_details = structure.get("structure") or {}
        expected_invalidation = (
            structure_details.get("first_extreme")
            if expected_family == "second" else
            structure_details.get("center_zg" if expected_side == "buy" else "center_zd")
        )
        invalidation = event.get("invalidation") or {}
        return (
            family == expected_family
            and _structure_proof_verified(
                structure,
                expected_family=expected_family,
                expected_direction=expected_direction,
                expected_symbol=str(event.get("symbol") or ""),
                expected_base_level=str(event.get("base_level") or ""),
            )
            and internal_front_proof_verified(
                internal, expected_direction=expected_direction,
                allow_single_center=True)
            and parse_datetime(structure_endpoint.get("time"))
               == parse_datetime(internal_endpoint.get("time"))
            and _same_price(structure_endpoint.get("price"), internal_endpoint.get("price"))
            and int(critical.get("segment_idx")) == int(structure.get("critical_atom_idx"))
            and _same_price(invalidation.get("price"), expected_invalidation)
            and invalidation.get("operator") == ("<" if expected_side == "buy" else ">")
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


__all__ = [
    "RULE",
    "SCHEMA",
    "OUTER_PROOF_SCHEMA",
    "STRUCTURE_PROOF_SCHEMA",
    "derive_fractal_bsp_events",
    "fractal_signal_verified",
]
