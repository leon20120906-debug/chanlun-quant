"""Prospective third-class WATCH observations from an unresolved L1 tail."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint
from .identity import (
    stable_center_content_fingerprint,
    stable_third_center_hypothesis_fingerprint,
)
from .tail_projection import project_active_l1_tail
from .tail_locator import strict_tail_l0_divergence_evidence


def _rows(payload: Any, key: str = "segments") -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get(key) or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx"))
    except (TypeError, ValueError):
        return -1


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        return [int(value) for value in (row.get("source_root_l0_segment_indices") or [])]
    except (TypeError, ValueError):
        return []


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _confirmed(row: Mapping[str, Any]) -> bool:
    return row.get("is_sure") is True and str(row.get("unit_type") or "").lower() != "boundary_pending"


def _continuous(
    left: Mapping[str, Any], right: Mapping[str, Any]
) -> bool:
    left_roots, right_roots = _roots(left), _roots(right)
    if (
        not left_roots
        or not right_roots
        or max(left_roots) + 1 != min(right_roots)
        or str(left.get("t2") or "") != str(right.get("t1") or "")
    ):
        return False
    try:
        return (
            abs(float(left.get("p2")) - float(right.get("p1")))
            <= 1e-10
        )
    except (TypeError, ValueError):
        return False


def _center_content(
    *,
    center: Mapping[str, Any],
    levels: Mapping[str, Any],
    l1_by_idx: Mapping[int, Mapping[str, Any]],
    l0_by_root: Mapping[int, Mapping[str, Any]],
) -> tuple[str, list[int], str, str]:
    try:
        core_indices = [
            int(value)
            for value in (
                center.get("core_segment_indices")
                or center.get("segment_indices")
                or []
            )
        ]
        parent_idx = int(center.get("parent_segment_idx"))
        zd = float(center.get("zd"))
        zg = float(center.get("zg"))
    except (TypeError, ValueError):
        return "", [], "", ""
    core_roots = sorted(
        {
            root
            for index in core_indices
            for root in _roots(l1_by_idx.get(index, {}))
        }
    )
    parent_level = str(center.get("parent_level") or "").upper()
    parent = next(
        (
            row
            for row in _rows(levels.get(parent_level))
            if _idx(row) == parent_idx
        ),
        None,
    )
    try:
        pending_parent_roots = [
            int(value)
            for value in (
                center.get("parent_source_root_l0_segment_indices") or []
            )
        ]
    except (TypeError, ValueError):
        pending_parent_roots = []
    parent_roots = (
        pending_parent_roots
        if center.get("parent_pending") is True
        else _roots(parent or {})
    )
    if (
        not core_roots
        or not parent_roots
        or any(root not in l0_by_root for root in core_roots)
        or any(root not in l0_by_root for root in parent_roots)
    ):
        return "", [], "", ""
    parent_fingerprint = source_fingerprint([l0_by_root[root] for root in parent_roots])
    core_source_fingerprint = source_fingerprint(
        [l0_by_root[root] for root in core_roots]
    )
    parent_anchor_fingerprint = source_fingerprint(
        [l0_by_root[parent_roots[0]]]
    )
    hypothesis_fingerprint = stable_third_center_hypothesis_fingerprint(
        level="L1",
        parent_level=parent_level,
        parent_anchor_fingerprint=parent_anchor_fingerprint,
        core_source_fingerprint=core_source_fingerprint,
        zd=zd,
        zg=zg,
    )
    return (
        stable_center_content_fingerprint(
            level="L1",
            parent_fingerprint=parent_fingerprint,
            core_root_l0_segment_indices=core_roots,
            zd=zd,
            zg=zg,
        ),
        core_roots,
        parent_fingerprint,
        hypothesis_fingerprint,
    )


def _project_live_center_confirmed_return(
    *,
    return_leg: Mapping[str, Any],
    l0_by_root: Mapping[int, Mapping[str, Any]],
    as_of_root_l0_idx: int,
) -> dict[str, Any] | None:
    """Project a current confirmed L1 return owned by a pending parent.

    A recursive L1 atom is confirmed relative to the current prefix, but its
    boundaries can still be rewritten while the owning L2 parent remains an
    official ``boundary_pending`` suffix.  It is therefore valid only as a
    revocable WATCH locator, never as formal third-class completion.
    """
    roots = _roots(return_leg)
    if (
        not _confirmed(return_leg)
        or not roots
        or roots != list(range(roots[0], roots[-1] + 1))
        or max(roots) != int(as_of_root_l0_idx)
        or any(root not in l0_by_root for root in roots)
    ):
        return None
    atoms = [dict(l0_by_root[root]) for root in roots]
    flattened = [root for atom in atoms for root in _roots(atom)]
    if flattened != roots:
        return None
    direction = _direction(return_leg)
    if direction not in {"up", "down"}:
        return None
    fingerprint = source_fingerprint(atoms)
    return {
        "schema_version": "chan_bsp_prospective_tail_v1",
        "projection_layer": "live_center_confirmed_first_return",
        "target_level": "L1",
        "source_level": "L0",
        "direction": direction,
        "t1": str(return_leg.get("t1") or ""),
        "t2": str(return_leg.get("t2") or ""),
        "p1": return_leg.get("p1"),
        "p2": return_leg.get("p2"),
        "low": min(
            float(atom.get("low", min(atom.get("p1"), atom.get("p2"))))
            for atom in atoms
        ),
        "high": max(
            float(atom.get("high", max(atom.get("p1"), atom.get("p2"))))
            for atom in atoms
        ),
        "source_level_local_indices": [_idx(atom) for atom in atoms],
        "root_l0_segment_indices": roots,
        "source_fingerprint": fingerprint,
        "tail_id": "live_return_" + fingerprint.removeprefix("sha256:")[:32],
        "tail_revision": fingerprint,
        "last_confirmed_l1_segment_idx": _idx(return_leg),
        "last_confirmed_l1_root_l0_idx": max(roots),
        "as_of_root_l0_idx": int(as_of_root_l0_idx),
        "chan_movement_qualified": False,
        "chan_movement_qualification_reasons": [
            (
                "confirmed_l1_return_belongs_to_official_boundary_pending_"
                "parent_and_remains_rewritable"
            ),
            (
                "official_l1_segment_not_proven_equivalent_to_complete_"
                "original_text_movement"
            ),
        ],
        "official_structure_mutated": False,
        "revocable": True,
    }


def observe_prospective_third_class_setups(
    *,
    bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return revocable 3B/3S WATCH setups; never a formal BSP event."""
    active_tail = project_active_l1_tail(
        bundle=bundle,
        as_of_root_l0_idx=as_of_root_l0_idx,
    )
    levels = bundle.get("levels") or {}
    centers_by_level = bundle.get("centers_by_level") or {}
    if not isinstance(levels, Mapping) or not isinstance(centers_by_level, Mapping):
        return []
    l1 = sorted(_rows(levels.get("L1")), key=_idx)
    l0 = _rows(levels.get("L0"))
    centers = _rows(centers_by_level.get("L1"), "centers")
    l1_by_idx = {_idx(row): row for row in l1}
    l0_by_root = {root: row for row in l0 for root in _roots(row)}
    events: list[dict[str, Any]] = []
    for center in centers:
        lifecycle = str(center.get("lifecycle_state") or "")
        if lifecycle not in {"", "LIVE_TAIL_OPEN", "PARENT_BOUNDARY_NO_LEAVE", "LEFT_INSIDE_PARENT"}:
            continue
        try:
            end_idx = int(center.get("end_seg_idx"))
            zd = float(center.get("zd"))
            zg = float(center.get("zg"))
        except (TypeError, ValueError):
            continue
        center_end = l1_by_idx.get(end_idx)
        try:
            leave_idx = int(center.get("leave_seg_idx")) if center.get("leave_seg_idx") is not None else end_idx + 1
        except (TypeError, ValueError):
            continue
        departure = l1_by_idx.get(leave_idx)
        try:
            member_indices = [
                int(value)
                for value in (
                    center.get("segment_indices")
                    or center.get("core_segment_indices")
                    or []
                )
            ]
        except (TypeError, ValueError):
            continue
        members = [l1_by_idx[index] for index in member_indices if index in l1_by_idx]
        if (
            center_end is None
            or departure is None
            or leave_idx != end_idx + 1
            or not _confirmed(departure)
            or not _continuous(center_end, departure)
            or _direction(center_end) == _direction(departure)
            or len(members) < 3
            or any(not _confirmed(row) for row in members)
            or end_idx != max(member_indices)
            or any(_direction(left) == _direction(right) for left, right in zip(members, members[1:]))
        ):
            continue
        candidate_tail = active_tail
        if (
            lifecycle == "LIVE_TAIL_OPEN"
            and center.get("parent_pending") is True
        ):
            return_idx = leave_idx + 1
            return_leg = l1_by_idx.get(return_idx)
            if (
                return_leg is None
                or not _continuous(departure, return_leg)
            ):
                continue
            candidate_tail = _project_live_center_confirmed_return(
                return_leg=return_leg,
                l0_by_root=l0_by_root,
                as_of_root_l0_idx=as_of_root_l0_idx,
            )
        if candidate_tail is None:
            continue
        departure_roots = _roots(departure)
        tail_roots = list(candidate_tail["root_l0_segment_indices"])
        if (
            not departure_roots
            or any(root not in l0_by_root for root in departure_roots)
            or max(departure_roots) + 1 != min(tail_roots)
            or str(departure.get("t2") or "")
            != str(candidate_tail.get("t1") or "")
            or abs(
                float(departure.get("p2") or 0.0)
                - float(candidate_tail.get("p1") or 0.0)
            )
            > 1e-10
        ):
            continue
        departure_direction = _direction(departure)
        return_direction = str(candidate_tail.get("direction") or "")
        side = ""
        if (
            departure_direction == "up"
            and return_direction == "down"
            and float(departure.get("p2") or 0.0) > zg
            and float(candidate_tail.get("low") or 0.0) >= zg
        ):
            side = "buy"
        elif (
            departure_direction == "down"
            and return_direction == "up"
            and float(departure.get("p2") or 0.0) < zd
            and float(candidate_tail.get("high") or 0.0) <= zd
        ):
            side = "sell"
        if not side:
            continue
        center_fp, core_roots, parent_fp, center_hypothesis_fp = _center_content(
            center=center,
            levels=levels,
            l1_by_idx=l1_by_idx,
            l0_by_root=l0_by_root,
        )
        if not center_fp:
            continue
        locator = (
            strict_tail_l0_divergence_evidence(
                tail=candidate_tail,
                l0_rows=l0,
                l0_macd_metrics_by_idx=l0_macd_metrics_by_idx,
                side=side,
                as_of_root_l0_idx=as_of_root_l0_idx,
            )
            if l0_macd_metrics_by_idx
            else {
                "status": "BLOCKED",
                "reason": "l0_macd_metrics_unavailable_for_early_positioning",
                "is_current_snapshot_tail": True,
            }
        )
        positioning_ready = str(locator.get("status") or "") == "CONFIRMED"
        positioning_wait = str(locator.get("status") or "") == "PENDING"
        readiness_status = (
            "PROVISIONAL_L0_READY"
            if positioning_ready
            else "WAIT_L0_POSITIONING"
            if positioning_wait
            else "PROSPECTIVE_TAIL_WATCH"
        )
        event = {
            "schema_version": "chan_bsp_prospective_setup_v1",
            "event_id": str(candidate_tail["tail_id"]),
            "event_revision": str(candidate_tail["tail_revision"]),
            "symbol": str(symbol).strip().upper(),
            "base_level": str(base_level).strip().upper(),
            "target_level": "L1",
            "locator_level": "L0",
            "bsp_family": "third",
            "bsp_type": "third_buy" if side == "buy" else "third_sell",
            "bsp_code": "3B" if side == "buy" else "3S",
            "side": side,
            "analysis_state": "PROSPECTIVE_TAIL_RESEARCH",
            "state": "PROSPECTIVE_TAIL_RESEARCH",
            "structure_time": str(candidate_tail.get("t1") or ""),
            "event_time": str(candidate_tail.get("t2") or ""),
            "event_price": float(
                candidate_tail.get("low")
                if side == "buy"
                else candidate_tail.get("high")
            ),
            "is_prospective": True,
            "projection_layer": str(
                candidate_tail.get("projection_layer") or "prospective_tail"
            ),
            "formal_bsp": False,
            "center": {
                "level": "L1",
                "content_fingerprint": center_fp,
                "hypothesis_fingerprint": center_hypothesis_fp,
                "parent_fingerprint": parent_fp,
                "core_root_l0_segment_indices": core_roots,
                "zd": zd,
                "zg": zg,
                "lifecycle_state_at_first_observation": lifecycle,
            },
            "leave_leg": {
                "segment_idx": leave_idx,
                "direction": departure_direction,
                "root_l0_segment_indices": departure_roots,
                "source_fingerprint": source_fingerprint(
                    [l0_by_root[root] for root in departure_roots]
                ),
                "t1": str(departure.get("t1") or ""),
                "t2": str(departure.get("t2") or ""),
                "p1": departure.get("p1"),
                "p2": departure.get("p2"),
            },
            "critical_leg": {
                "segment_idx": (
                    candidate_tail.get("last_confirmed_l1_segment_idx")
                    if str(candidate_tail.get("projection_layer") or "")
                    == "live_center_confirmed_first_return"
                    else None
                ),
                "direction": return_direction,
                "root_l0_segment_indices": tail_roots,
                "source_fingerprint": str(
                    candidate_tail.get("source_fingerprint") or ""
                ),
                "t1": str(candidate_tail.get("t1") or ""),
                "t2": str(candidate_tail.get("t2") or ""),
                "p1": candidate_tail.get("p1"),
                "p2": candidate_tail.get("p2"),
            },
            "prospective_tail": candidate_tail,
            "readiness": {
                "status": readiness_status,
                "blocker": (
                    ""
                    if positioning_ready
                    else str(locator.get("reason") or "")
                    or "official_l1_return_movement_not_confirmed"
                ),
            },
            "locator_confirmation": locator,
            "early_positioning": {
                "status": "READY" if positioning_ready else "PENDING",
                "semantic_status": "engineering_only",
                "formal_third_class_qualified": False,
                "readiness_basis": (
                    "STRICT_L0_DIVERGENCE" if positioning_ready else ""
                ),
                "terminal_leg_state": str(
                    locator.get("terminal_leg_state") or ""
                ),
                "revocable": True,
                "reason": (
                    "current_return_internal_l0_divergence_visible"
                    if positioning_ready
                    else str(locator.get("reason") or "")
                ),
            },
            "actionability": {
                "status": "RESEARCH_ONLY",
                "reason": (
                    "early_l0_positioning_requires_formal_l1_center_and_return_qualification"
                    if positioning_ready
                    else "revocable_unconfirmed_l1_tail"
                ),
            },
            "trigger": {
                "status": "BLOCKED",
                "reason": "prospective_center_or_first_return_remains_revocable",
            },
            "delivery": {"status": "BLOCKED", "reason": "prospective_setup_not_formal"},
            "formal_third_class_qualified": False,
            "semantic_mapping": {
                "status": "engineering_only",
                "claims_original_text_equivalence": False,
                "reason": (
                    "current_return_remains_revocable_and_l0_segments_are_not_"
                    "proven_complete_original_text_movements"
                ),
            },
            "first_return_ordinal": 1,
            "chan_movement_qualified": False,
            "chan_movement_qualification_reasons": list(
                candidate_tail.get("chan_movement_qualification_reasons") or []
            ),
            "revisions": {
                "bsp_rules_revision": BSP_RULES_REVISION,
                "snapshot_revision": str(snapshot_revision),
            },
            "as_of_root_l0_idx": int(as_of_root_l0_idx),
            "input_snapshot_mode": "current_live_snapshot",
            "as_of": {
                "root_l0_idx": int(as_of_root_l0_idx),
                "snapshot_mode": "current_live_snapshot",
                "verified": True,
                "snapshot_revision": str(snapshot_revision),
            },
        }
        event["event_revision"] = bsp_event_revision(event)
        events.append(event)
    return events


__all__ = ["observe_prospective_third_class_setups"]
