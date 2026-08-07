"""Fail-closed qualification of official BSP legs as movement *proxies*.

The recursive engine proves that an official higher-level segment is a
projection of one confirmed same-level walk.  It does not prove that this
engineering object is identical to the original-text "complete sub-level
movement type".  This module therefore exposes auditable proxy evidence
without setting ``chan_movement_qualified`` or claiming semantic equivalence.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence


MOVEMENT_PROXY_RULES_REVISION = "official-movement-proxy-v1"


def _rows(payload: Any, key: str = "segments") -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get(key) or []
    if not isinstance(payload, Sequence) or isinstance(
        payload, (str, bytes, bytearray)
    ):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx"))
    except (TypeError, ValueError):
        return -1


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _roots(row: Mapping[str, Any]) -> list[int]:
    value = row.get("source_root_l0_segment_indices") or []
    if not isinstance(value, Sequence) or isinstance(
        value, (str, bytes, bytearray)
    ):
        return []
    try:
        return [int(item) for item in value]
    except (TypeError, ValueError):
        return []


def _indices(value: Any) -> list[int]:
    if not isinstance(value, Sequence) or isinstance(
        value, (str, bytes, bytearray)
    ):
        return []
    try:
        return [int(item) for item in value]
    except (TypeError, ValueError):
        return []


def _contiguous(values: Sequence[int]) -> bool:
    rows = [int(value) for value in values]
    return bool(rows) and rows == list(range(rows[0], rows[-1] + 1))


def _confirmed(row: Mapping[str, Any]) -> bool:
    return (
        row.get("is_sure") is True
        and str(row.get("unit_type") or "").strip().lower()
        != "boundary_pending"
    )


def _single_segment_exception(row: Mapping[str, Any]) -> bool:
    return any(
        row.get(key) is True
        for key in (
            "source_is_ggdd_single_segment_turn",
            "ggdd_single_segment_turn",
            "source_is_single_segment_turn",
            "single_segment_turn",
        )
    )


def _endpoint_audit(
    parent: Mapping[str, Any],
    children: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    use_visual_child_endpoints: bool,
    tolerance: float = 1e-10,
) -> tuple[bool, str]:
    try:
        row_low = (
            (lambda row: min(float(row.get("p1")), float(row.get("p2"))))
            if use_visual_child_endpoints
            else (lambda row: float(row.get("low")))
        )
        row_high = (
            (lambda row: max(float(row.get("p1")), float(row.get("p2"))))
            if use_visual_child_endpoints
            else (lambda row: float(row.get("high")))
        )
        child_low = min(row_low(row) for row in children)
        child_high = max(row_high(row) for row in children)
        first_low = row_low(children[0])
        first_high = row_high(children[0])
        last_low = row_low(children[-1])
        last_high = row_high(children[-1])
        p1 = float(parent.get("p1"))
        p2 = float(parent.get("p2"))
    except (TypeError, ValueError):
        return False, "endpoint_values_unavailable"
    if direction == "up":
        net_direction_ok = p2 > p1
        start_ok = abs(p1 - child_low) <= tolerance
        end_ok = abs(p2 - child_high) <= tolerance
    elif direction == "down":
        net_direction_ok = p2 < p1
        start_ok = abs(p1 - child_high) <= tolerance
        end_ok = abs(p2 - child_low) <= tolerance
    else:
        return False, "direction_missing"
    if not net_direction_ok:
        return False, "net_direction_mismatch"
    if len(children) < 5:
        return True, "short_walk_not_required"
    first_spans_full_range = (
        abs(first_low - child_low) <= tolerance
        and abs(first_high - child_high) <= tolerance
    )
    last_spans_full_range = (
        abs(last_low - child_low) <= tolerance
        and abs(last_high - child_high) <= tolerance
    )
    allowed_first_exception = first_spans_full_range and start_ok and not end_ok
    allowed_last_exception = last_spans_full_range and end_ok and not start_ok
    if start_ok and end_ok:
        return True, "strict_both_endpoints"
    if allowed_first_exception:
        return True, "allowed_first_segment_full_range_exception"
    if allowed_last_exception:
        return True, "allowed_last_segment_full_range_exception"
    return False, "endpoint_extreme_violation"


def _confirmed_child_centers(
    *,
    centers_by_level: Mapping[str, Any],
    child_level: str,
    target_level: str,
    parent_segment_idx: int,
    child_indices: set[int],
) -> list[dict[str, Any]]:
    centers = _rows(centers_by_level.get(child_level), "centers")
    accepted: list[dict[str, Any]] = []
    for center in centers:
        try:
            center_parent_idx = int(center.get("parent_segment_idx"))
            zd = float(center.get("zd"))
            zg = float(center.get("zg"))
        except (TypeError, ValueError):
            continue
        if (
            str(center.get("parent_level") or "").strip().upper()
            != target_level
            or center_parent_idx != parent_segment_idx
            or center.get("is_sure") is not True
            or center.get("parent_is_sure") is not True
            or center.get("terminal_child_is_sure") is not True
            or str(center.get("lifecycle_state") or "") == "LIVE_TAIL_OPEN"
            or zd > zg
        ):
            continue
        core = _indices(
            center.get("core_segment_indices")
            or center.get("segment_indices")
            or []
        )
        members = _indices(center.get("segment_indices") or core)
        if (
            len(core) < 3
            or not _contiguous(core)
            or not members
            or any(value not in child_indices for value in members)
            or any(value not in child_indices for value in core)
        ):
            continue
        accepted.append(
            {
                **center,
                "_core_start": core[0],
                "_zd": zd,
                "_zg": zg,
            }
        )
    return sorted(accepted, key=lambda row: (row["_core_start"], str(row.get("center_id") or "")))


def _advancing_nonoverlap_pair_count(
    centers: Sequence[Mapping[str, Any]], *, direction: str
) -> int:
    count = 0
    for position, left in enumerate(centers):
        for right in centers[position + 1 :]:
            if direction == "up" and float(right["_zd"]) > float(left["_zg"]):
                count += 1
            elif direction == "down" and float(right["_zg"]) < float(left["_zd"]):
                count += 1
    return count


def _final_same_direction_extreme_break(
    children: Sequence[Mapping[str, Any]], *, direction: str
) -> bool:
    if len(children) < 3:
        return False
    previous, terminal = children[-3], children[-1]
    try:
        if direction == "up":
            return float(terminal.get("high")) > float(previous.get("high"))
        if direction == "down":
            return float(terminal.get("low")) < float(previous.get("low"))
    except (TypeError, ValueError):
        return False
    return False


def qualify_official_leg(
    leg: Mapping[str, Any],
    *,
    target_level: str,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    as_of_root_l0_idx: int,
) -> dict[str, Any]:
    """Return auditable official movement-proxy evidence for one BSP leg.

    Qualification requires a confirmed parent leg, exact direct-child
    provenance, alternating confirmed children, endpoint-extreme closure and
    at least one confirmed official center fully scoped inside the leg.
    ``PARENT_BOUNDARY_NO_LEAVE`` child centers may prove range density inside a
    completed parent leg, but are counted separately from leave-qualified
    centers and never establish original-text equivalence.
    """

    level = str(target_level).strip().upper()
    reasons: list[str] = []
    try:
        level_number = int(level[1:]) if level.startswith("L") else -1
    except ValueError:
        level_number = -1
    child_level = f"L{level_number - 1}" if level_number >= 1 else ""
    parent_idx = _idx(leg)
    parent_roots = _roots(leg)

    if level_number < 1:
        reasons.append("unsupported_target_level")
    if not _confirmed(leg):
        reasons.append("target_leg_unconfirmed")
    if str(leg.get("unit_type") or "").strip().lower() == "boundary_pending":
        reasons.append("boundary_pending_is_not_complete")
    if _single_segment_exception(leg):
        reasons.append("single_segment_turn_engineering_exception")
    if not parent_roots or not _contiguous(parent_roots):
        reasons.append("parent_root_provenance_missing_or_noncontiguous")
    elif max(parent_roots) > int(as_of_root_l0_idx):
        reasons.append("root_after_decision_cutoff")
    if str(leg.get("source_level") or "").strip().upper() != child_level:
        reasons.append("source_level_is_not_direct_child_level")

    child_local_indices = _indices(leg.get("source_level_local_indices") or [])
    child_rows = _rows(levels.get(child_level)) if child_level else []
    child_by_idx: dict[int, dict[str, Any]] = {}
    duplicate_child_idx = False
    for row in child_rows:
        row_idx = _idx(row)
        if row_idx in child_by_idx:
            duplicate_child_idx = True
        child_by_idx[row_idx] = row
    children: list[dict[str, Any]] = []
    if not child_local_indices:
        reasons.append("direct_child_indices_missing")
    elif duplicate_child_idx or len(set(child_local_indices)) != len(child_local_indices):
        reasons.append("direct_child_identity_not_unique")
    elif any(value not in child_by_idx for value in child_local_indices):
        reasons.append("direct_child_missing")
    else:
        children = [child_by_idx[value] for value in child_local_indices]

    endpoint_audit_ok = False
    endpoint_audit_status = "not_evaluated"
    if children:
        if any(not _confirmed(child) for child in children):
            reasons.append("direct_child_unconfirmed_or_pending")
        flattened_roots = [root for child in children for root in _roots(child)]
        if (
            any(not _contiguous(_roots(child)) for child in children)
            or flattened_roots != parent_roots
        ):
            reasons.append("direct_child_roots_do_not_exactly_cover_parent")
        directions = [_direction(child) for child in children]
        if len(children) < 3 or len(children) % 2 == 0:
            reasons.append("direct_child_count_not_odd_at_least_three")
        if (
            any(direction not in {"up", "down"} for direction in directions)
            or any(left == right for left, right in zip(directions, directions[1:]))
        ):
            reasons.append("direct_child_directions_do_not_alternate")
        parent_direction = _direction(leg)
        if (
            not directions
            or directions[0] != parent_direction
            or directions[-1] != parent_direction
        ):
            reasons.append("child_end_direction_mismatch")
        endpoint_audit_ok, endpoint_audit_status = _endpoint_audit(
            leg,
            children,
            direction=parent_direction,
            use_visual_child_endpoints=child_level != "L0",
        )
        if not endpoint_audit_ok:
            reasons.append("parent_direction_or_endpoint_extreme_mismatch")

    child_centers = (
        _confirmed_child_centers(
            centers_by_level=centers_by_level,
            child_level=child_level,
            target_level=level,
            parent_segment_idx=parent_idx,
            child_indices=set(child_local_indices),
        )
        if children
        else []
    )
    if not child_centers:
        reasons.append("confirmed_child_center_missing")

    parent_direction = _direction(leg)
    pair_count = _advancing_nonoverlap_pair_count(
        child_centers, direction=parent_direction
    )
    final_extreme_break = (
        _final_same_direction_extreme_break(children, direction=parent_direction)
        if children
        else False
    )
    proxy_type = ""
    if not reasons:
        proxy_type = (
            "trend"
            if pair_count > 0 and final_extreme_break
            else "range"
        )
    leave_qualified_count = sum(
        1
        for center in child_centers
        if str(center.get("lifecycle_state") or "") == "LEFT_INSIDE_PARENT"
        and center.get("eligible_for_leave_based_bsp") is True
    )
    status = "QUALIFIED_PROXY" if not reasons else "UNQUALIFIED"
    return {
        "schema_version": "chan_bsp_movement_proxy_qualification_v1",
        "rules_revision": MOVEMENT_PROXY_RULES_REVISION,
        "status": status,
        "proxy_type": proxy_type,
        "completeness": (
            "confirmed_closed_child_scope"
            if status == "QUALIFIED_PROXY"
            else ""
        ),
        "target_level": level,
        "child_level": child_level,
        "parent_segment_idx": parent_idx,
        "direct_child_count": len(children),
        "confirmed_child_count": sum(1 for child in children if _confirmed(child)),
        "confirmed_child_center_count": len(child_centers),
        "leave_qualified_child_center_count": leave_qualified_count,
        "advancing_nonoverlap_center_pair_count": pair_count,
        "final_same_direction_extreme_break": final_extreme_break,
        "endpoint_audit_status": endpoint_audit_status,
        "endpoint_basis": (
            "visual_p1_p2_endpoints"
            if child_level and child_level != "L0"
            else "segment_high_low_range"
        ),
        "reasons": reasons,
        "claims_original_text_equivalence": False,
        "evidence_scope": "official_direct_child_structure_only",
    }


__all__ = ["MOVEMENT_PROXY_RULES_REVISION", "qualify_official_leg"]
