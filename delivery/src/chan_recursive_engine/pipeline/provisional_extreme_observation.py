"""Source-bound, revisable geometry for one formally unfinished movement.

This view never alters formal units, grants completion, freezes a cut, or
creates an upward projection.  It implements the user's 1A/2A/3A choices.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence

from .l0_movement_classifier import (
    _detect_complete_walk_internal_centers_v2,
    _l0_v2_hard_structure_violations,
)
from .l0_role_prefix import V9OpenRolePrefixIndex
from .l0_third_bsp import L0ThirdBspContext
from .source_segment_contract import (
    SOURCE_FIELDS as _SOURCE_KEYS,
    checked_source_rows as _checked_source,
)


POLICY = "latest_legal_directional_extreme_confirmed_reverse_observation_v1"
_EPSILON = 1e-10


def _legal_roles(
    rows: Sequence[Mapping[str, Any]], *, open_roles: bool,
    allow_short_geometry: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    if not rows:
        return {}, ["insufficient_confirmed_structure"]
    direction = str(rows[0]["direction"])
    origin = float(rows[0]["p1"])
    endpoints = [float(row[key]) for row in rows for key in ("p1", "p2")]
    origin_extreme = min(endpoints) if direction == "up" else max(endpoints)
    if abs(origin - origin_extreme) > _EPSILON:
        return {}, ["main_origin_not_directional_extreme"]
    if len(rows) < 3:
        if not allow_short_geometry:
            return {}, ["insufficient_confirmed_structure"]
        if any(a["direction"] == b["direction"] for a, b in zip(rows, rows[1:])):
            return {}, ["short_source_directions_not_alternating"]
        return {
            "valid": True, "evidence_scope": "short_source_geometry_only",
            "formal_eligible": False, "structural_qualification": False,
            "centers": [], "source_segment_count": len(rows),
        }, []
    if V9OpenRolePrefixIndex(rows, preserve_non_extreme_front_members=True).witness() is not None:
        return {}, ["open_role_prefix_hard_failure"]
    context = L0ThirdBspContext(rows, protect_origin_prefix=True)

    def validate(centers):
        payload = {"valid": True, "walk_direction": direction, "centers": list(centers)}
        events = context.events_for_role_payload(candidate_rows=rows, role_payload=payload)
        returns = context.return_events_for_role_payload(candidate_rows=rows, role_payload=payload)
        if any(event.get("requires_split") for event in events) or returns:
            return ["mandatory_ending_event_in_observed_main"]
        return []

    roles = _detect_complete_walk_internal_centers_v2(
        rows, policy="ver9", preserve_non_extreme_front_members=True,
        interpretation_validator=validate, _open_role_observation=open_roles,
    )
    if not roles.get("valid") or roles.get("protected_structure_violations"):
        return roles, ["no_legal_role_interpretation", *list(roles.get("protected_structure_violations") or [])]
    failures = _l0_v2_hard_structure_violations(
        {"segment_indices": [int(row["idx"]) for row in rows]},
        segment_by_idx={int(row["idx"]): row for row in rows},
        policy="ver9", role_payload=roles, _open_role_observation=open_roles,
    )
    if failures is None:
        return roles, ["structure_unjudgeable"]
    return roles, list(failures)


def _piece(rows: Sequence[Mapping[str, Any]], direction: str, kind: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "source_segment_indices": [int(row["idx"]) for row in rows],
        "range": [int(rows[0]["idx"]), int(rows[-1]["idx"])],
        "direction": direction,
        "p1": float(rows[0]["p1"]), "p2": float(rows[-1]["p2"]),
        "t1": rows[0]["t1"], "t2": rows[-1]["t2"],
        "source_atoms_all_confirmed": all(row["is_sure"] is True for row in rows),
        "completion_state": "observation_only",
        "geometry_only_short_candidate": len(rows) < 3,
        "qualification_granted_by_observation": False,
        "formal_completion": False, "formal_projection": False, "frozen": False,
        "freeze_eligible": False,
    }


def build_extreme_observation(
    payload: Mapping[str, Any], source: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Return an optional left/right view without mutating either argument."""
    rows = _checked_source(source)
    source_identity = [
        {
            key: row.get(key)
            for key in _SOURCE_KEYS
        }
        for row in rows
    ]
    result: dict[str, Any] = {
        "policy": POLICY, "base_level": payload.get("base_level"),
        "level": str(payload.get("base_level") or ""),
        "coordinate_lane": "watch",
        "coordinate_space": "current_level_global_segment_indices",
        "source_scope": "complete_current_level_input",
        "source_range": (
            [int(rows[0]["idx"]), int(rows[-1]["idx"])] if rows else None
        ),
        "source_revision": "sha256:" + hashlib.sha256(
            json.dumps(
                source_identity,
                sort_keys=True,
                ensure_ascii=False,
                default=str,
            ).encode("utf-8")
        ).hexdigest(),
        "status": "no_unfinished_unit", "revisable": True,
        "formal_completion": False, "formal_projection": False, "frozen": False,
        "freeze_eligible": False,
        "formal_partition_unchanged": True,
        "left_candidate": None, "right_observation": None, "latest_extreme": None,
        "unconfirmed_suffix": None, "observation_scope": "selected_formal_pending_only",
        "trigger_seg_idx": None, "rejections": [],
    }
    units = list(payload.get("final_units") or [])
    if not units:
        return result
    pending = units[-1]
    if pending.get("unit_type") != "boundary_pending" or pending.get("completion_state") != "forming":
        return result
    if pending.get("hard_structure_violations"):
        return dict(result, status="blocked_formal_tail", rejections=list(pending["hard_structure_violations"]))
    indices = [int(value) for value in pending.get("segment_indices") or []]
    by_idx = {int(row["idx"]): row for row in rows}
    if not indices or indices != list(range(indices[0], indices[-1] + 1)) or any(idx not in by_idx for idx in indices):
        raise ValueError("observation_pending_source_not_exact")
    tail = [by_idx[idx] for idx in indices]
    if indices[0] != int(pending["start_seg_idx"]) or indices[-1] != int(pending["end_seg_idx"]):
        raise ValueError("observation_pending_boundary_not_source_bound")
    normalized = {int(row["idx"]): row for row in payload.get("segments") or []}
    for row in tail:
        bound = normalized.get(int(row["idx"]))
        if bound is None or any(
            abs(float(bound[key]) - float(row[key])) > _EPSILON
            for key in ("p1", "p2", "low", "high")
        ) or any(bound.get(key) != row[key] for key in ("t1", "t2", "direction", "is_sure")):
            raise ValueError("observation_payload_source_identity_mismatch")
    direction = str(pending.get("direction") or "")
    result.update(
        formal_pending_range=[indices[0], indices[-1]], main_direction=direction,
        physical_read_frontier_seg_idx=indices[-1],
    )
    if direction not in {"up", "down"} or tail[0]["direction"] != direction:
        return dict(result, status="main_direction_unresolved")
    first_unconfirmed = next((i for i, row in enumerate(tail) if row["is_sure"] is False), len(tail))
    if any(row["is_sure"] is True for row in tail[first_unconfirmed:]):
        return dict(result, status="confirmation_gap", rejections=["confirmed_source_after_unconfirmed_gap"])
    known = tail[:first_unconfirmed]
    unknown = tail[first_unconfirmed:]
    if unknown:
        result["unconfirmed_suffix"] = {
            "range": [int(unknown[0]["idx"]), int(unknown[-1]["idx"])],
            "source_segment_indices": [int(row["idx"]) for row in unknown],
            "formal_completion": False, "formal_projection": False,
            "freeze_eligible": False, "frozen": False,
            "state": "unconfirmed_source_only",
        }
    result["confirmed_frontier_seg_idx"] = int(known[-1]["idx"]) if known else None
    if not known:
        return dict(result, status="waiting_for_confirmed_source")
    parent_roles, parent_failures = _legal_roles(known, open_roles=True, allow_short_geometry=True)
    if parent_failures:
        return dict(result, status="main_observation_structure_blocked", rejections=parent_failures)
    result["parent_role_proof"] = parent_roles
    endpoints = [float(row[key]) for row in known for key in ("p1", "p2")]
    extreme_price = max(endpoints) if direction == "up" else min(endpoints)
    choices = [i for i, row in enumerate(known) if row["direction"] == direction and abs(float(row["p2"]) - extreme_price) <= _EPSILON]
    for offset in reversed(choices):
        left = known[:offset + 1]
        roles, failures = _legal_roles(left, open_roles=False, allow_short_geometry=True)
        if failures:
            result["rejections"].append({"extreme_seg_idx": int(known[offset]["idx"]), "failures": failures})
            continue
        extreme = known[offset]
        result["latest_extreme"] = {
            "source_seg_idx": int(extreme["idx"]), "field": "p2",
            "price": float(extreme["p2"]), "time": extreme["t2"],
            "source_confirmed": True,
        }
        result["left_candidate"] = _piece(left, direction, "merged_left_candidate")
        result["left_role_proof"] = roles
        right = known[offset + 1:]
        opposite = "down" if direction == "up" else "up"
        if not right or right[0]["is_sure"] is not True:
            return dict(result, status="waiting_for_confirmed_reverse")
        if right[0]["direction"] != opposite:
            return dict(result, status="right_direction_unresolved")
        right_endpoints = [float(row[key]) for row in right for key in ("p1", "p2")]
        expected_origin = min(right_endpoints) if opposite == "up" else max(right_endpoints)
        if abs(float(extreme["p2"]) - expected_origin) > _EPSILON:
            return dict(result, status="reverse_observation_origin_invalidated")
        if len(right) >= 3:
            _, right_failures = _legal_roles(right, open_roles=True)
            if right_failures:
                return dict(result, status="right_observation_structure_blocked", right_rejections=right_failures)
        result["right_observation"] = _piece(right, opposite, "reverse_forming_observation")
        result["trigger_seg_idx"] = int(right[0]["idx"])
        result["left_and_right_source_exact_once"] = (
            result["left_candidate"]["source_segment_indices"]
            + result["right_observation"]["source_segment_indices"]
            + [int(row["idx"]) for row in unknown] == indices
        )
        return dict(result, status="active")
    return dict(result, status="no_legal_extreme_candidate")


def audit_extreme_observation(
    payload: Mapping[str, Any], source: Sequence[Mapping[str, Any]], declared: Mapping[str, Any],
) -> dict[str, Any]:
    """Replay the view from explicit source and reject authority or price edits."""
    expected = build_extreme_observation(payload, source)
    issues: list[str] = []
    if dict(declared) != expected:
        issues.append("observation_source_replay_mismatch")
    for item in [declared, declared.get("left_candidate") or {}, declared.get("right_observation") or {}, declared.get("unconfirmed_suffix") or {}]:
        if any(item.get(key) for key in ("formal_completion", "formal_projection", "frozen", "freeze_eligible")):
            issues.append("observation_cannot_grant_formal_authority")
            break
    return {"fail_count": len(issues), "issues": issues, "source_replayed": True}
