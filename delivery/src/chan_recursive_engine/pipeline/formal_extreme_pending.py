"""Authoritative terminal-pending split at the native parent's legal extreme.

The left piece remains unresolved.  The retained native parent certificate is
the replay domain, so the newly created reverse pending is never recursively
split into each later local turn.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence

from .source_segment_contract import SOURCE_REJECTIONS as _SOURCE_REJECTIONS


POLICY = "native_pending_latest_legal_extreme_formal_split_v1"
_EPSILON = 1e-12
_EXPLICIT_FIELDS_KEY = "_v60_observation_explicit_source_fields"
_REQUIRED_SOURCE_FIELDS = {
    "idx", "p1", "p2", "low", "high", "t1", "t2", "direction", "is_sure",
}


def _source_contract_issue(source: Sequence[Mapping[str, Any]]) -> str | None:
    for row in source:
        explicit = row.get(_EXPLICIT_FIELDS_KEY)
        actual = {str(key) for key in row}
        declared = actual if explicit is None else {str(key) for key in explicit}
        if not _REQUIRED_SOURCE_FIELDS.issubset(declared):
            return "formal_extreme_pending_source_missing_explicit_field"
        if not isinstance(row.get("is_sure"), bool):
            return "formal_extreme_pending_source_is_sure_not_bool"
    from .source_segment_contract import checked_source_rows

    try:
        checked_source_rows(source)
    except ValueError as exc:
        reason = str(exc)
        if reason not in _SOURCE_REJECTIONS:
            raise
        return "formal_extreme_pending_" + reason.removeprefix("observation_")
    return None


def _rows(
    source: Sequence[Mapping[str, Any]], indices: Sequence[int]
) -> list[dict[str, Any]]:
    by_idx = {
        int(row["idx"]): dict(row)
        for row in source
        if isinstance(row, Mapping) and row.get("idx") is not None
    }
    result = [by_idx[int(value)] for value in indices if int(value) in by_idx]
    if len(result) != len(indices):
        raise ValueError("formal_extreme_pending_source_incomplete")
    return result


def _new_unit(
    *, unit_id: int, unit_type: str, rows: Sequence[Mapping[str, Any]],
    direction: str, parent: Mapping[str, Any], physical_frontier: int,
    confirmed_frontier: int, extreme_seg_idx: int, extreme_price: float,
) -> dict[str, Any]:
    indices = [int(row["idx"]) for row in rows]
    prefix = unit_type == "unresolved_prefix"
    return {
        "final_unit_id": int(unit_id),
        "label": (
            f"V62.unresolved_prefix.{indices[0]}-{indices[-1]}" if prefix
            else f"V62.boundary_pending.{indices[0]}-{indices[-1]}"
        ),
        "unit_type": unit_type,
        "source_layer": (
            "formal_extreme_pending_unresolved_prefix" if prefix
            else "formal_extreme_pending_reverse"
        ),
        "start_seg_idx": indices[0], "end_seg_idx": indices[-1],
        "segment_indices": indices, "segment_count": len(indices),
        "direction": direction,
        "start_price": float(rows[0]["p1"]), "end_price": float(rows[-1]["p2"]),
        "start_time": rows[0]["t1"], "end_time": rows[-1]["t2"],
        "source_stage1_trend_ids": list(parent.get("source_stage1_trend_ids") or []),
        "frozen": False, "freeze_eligible": False, "is_sure": False,
        "recursive_projection_blocked": True,
        "recursive_projection_block_reason": (
            "unresolved_prefix_has_no_completion_evidence" if prefix
            else "formal_generation_in_progress"
        ),
        "partition_profile": parent.get("partition_profile"),
        "historical_prefix_excluded": False,
        "completion_state": "unresolved" if prefix else "forming",
        "completion_effective_seg_idx": None,
        "confirmation_effective_seg_idx": None,
        "completion_confirming_seg_idx": None,
        "completion_evidence": None,
        "completion_confirmation_witness": None,
        "source_atoms_all_confirmed": all(row.get("is_sure") is True for row in rows),
        "full_source_range_retained": True,
        "formal_completion": False, "formal_projection": False,
        "qualification_granted": False,
        "boundary_decision_asof_seg_idx": int(physical_frontier),
        "evidence_confirmation_asof_seg_idx": int(physical_frontier),
        "formal_extreme_parent_range": [
            int(parent["start_seg_idx"]), int(parent["end_seg_idx"])
        ],
        "formal_extreme_parent_direction": str(parent.get("direction") or ""),
        "formal_extreme_seg_idx": int(extreme_seg_idx),
        "formal_extreme_price": float(extreme_price),
        "formal_extreme_confirmed_frontier_seg_idx": int(confirmed_frontier),
        "formal_extreme_physical_frontier_seg_idx": int(physical_frontier),
        "formal_extreme_pending_policy": POLICY,
        "unresolved_reason": (
            "no_independent_completion_evidence_before_reverse_generation" if prefix
            else "formal_generation_in_progress"
        ),
        **({} if prefix else {
            "boundary_pending_side": "suffix",
            "boundary_pending_reason": "starts_at_latest_legal_parent_extreme",
            "forming_kind": "formal_extreme_pending",
        }),
    }


def apply_formal_extreme_pending(
    payload: Mapping[str, Any], source: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Replace the native terminal pending with unresolved-prefix + pending."""
    result = deepcopy(dict(payload))
    units = [deepcopy(dict(row)) for row in result.get("final_units") or []]
    if not units or any(row.get("unit_type") == "unresolved_prefix" for row in units):
        return result
    parent = units[-1]
    if parent.get("unit_type") != "boundary_pending" or parent.get("completion_state") != "forming":
        return result

    source_issue = _source_contract_issue(source)
    if source_issue is not None:
        result["formal_extreme_pending"] = {
            "policy": POLICY, "status": "rejected_source_contract",
            "reason": source_issue,
        }
        return result

    from .provisional_extreme_observation import (
        audit_extreme_observation, build_extreme_observation,
    )
    observation = build_extreme_observation(result, source)
    observation_audit = audit_extreme_observation(result, source, observation)
    if observation.get("status") != "active":
        result["formal_extreme_pending"] = {
            "policy": POLICY, "status": "not_applied",
            "reason": observation.get("status"), "observation": observation,
        }
        return result
    if int(observation_audit.get("fail_count") or 0):
        raise RuntimeError("formal_extreme_pending_observation_replay_failed")

    left = [int(v) for v in observation["left_candidate"]["source_segment_indices"]]
    right = [int(v) for v in observation["right_observation"]["source_segment_indices"]]
    right += [int(v) for v in (observation.get("unconfirmed_suffix") or {}).get("source_segment_indices") or []]
    parent_indices = [int(v) for v in parent.get("segment_indices") or []]
    if not left or not right or left + right != parent_indices:
        raise RuntimeError("formal_extreme_pending_source_partition_invalid")
    left_rows, right_rows = _rows(source, left), _rows(source, right)
    right_direction = str(observation["right_observation"]["direction"])
    right_endpoints = [float(row[key]) for row in right_rows for key in ("p1", "p2")]
    expected_origin = min(right_endpoints) if right_direction == "up" else max(right_endpoints)
    if abs(float(right_rows[0]["p1"]) - expected_origin) > _EPSILON:
        raise RuntimeError("formal_extreme_pending_full_right_origin_invalid")

    extreme = observation["latest_extreme"]
    physical_frontier = parent_indices[-1]
    confirmed_frontier = int(observation["confirmed_frontier_seg_idx"])
    unit_id = int(parent.get("final_unit_id", len(units) - 1))
    prefix = _new_unit(
        unit_id=unit_id, unit_type="unresolved_prefix", rows=left_rows,
        direction=str(observation["left_candidate"]["direction"]), parent=parent,
        physical_frontier=physical_frontier, confirmed_frontier=confirmed_frontier,
        extreme_seg_idx=int(extreme["source_seg_idx"]), extreme_price=float(extreme["price"]),
    )
    pending = _new_unit(
        unit_id=unit_id + 1, unit_type="boundary_pending", rows=right_rows,
        direction=right_direction, parent=parent,
        physical_frontier=physical_frontier, confirmed_frontier=confirmed_frontier,
        extreme_seg_idx=int(extreme["source_seg_idx"]), extreme_price=float(extreme["price"]),
    )
    result["final_units"] = units[:-1] + [prefix, pending]
    result["formal_extreme_pending"] = {
        "policy": POLICY, "status": "applied", "parent_unit": parent,
        "parent_range": [parent_indices[0], parent_indices[-1]],
        "parent_direction": str(parent.get("direction") or ""),
        "unresolved_prefix_range": [left[0], left[-1]],
        "formal_pending_range": [right[0], right[-1]],
        "latest_extreme": deepcopy(extreme),
        "trigger_seg_idx": int(observation["trigger_seg_idx"]),
        "confirmed_frontier_seg_idx": confirmed_frontier,
        "physical_read_frontier_seg_idx": physical_frontier,
        "boundary_decision_asof_seg_idx": physical_frontier,
        "evidence_confirmation_asof_seg_idx": physical_frontier,
        "completion_effective_seg_idx": None,
        "source_exact_once": True, "observation_replay": observation_audit,
    }
    audit = audit_formal_extreme_pending(result, source)
    result["formal_extreme_pending_audit"] = audit
    if int(audit.get("fail_count") or 0):
        raise RuntimeError("formal_extreme_pending_audit_failed")
    return result


def audit_formal_extreme_pending(
    payload: Mapping[str, Any], source: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Rebuild every split claim from exact source, never from declared fields."""
    certificate = payload.get("formal_extreme_pending") or {}
    if certificate.get("status") != "applied":
        return {"status": "not_applied", "fail_count": 0, "issues": []}
    units = [dict(row) for row in payload.get("final_units") or []]
    prefixes = [row for row in units if row.get("unit_type") == "unresolved_prefix"]
    pendings = [row for row in units if row.get("unit_type") == "boundary_pending"]
    issues: list[str] = []
    source_issue = _source_contract_issue(source)
    if source_issue is not None:
        issues.append(source_issue)
    if len(prefixes) != 1 or len(pendings) != 1:
        return {
            "status": "fail", "fail_count": 1,
            "issues": ["formal_extreme_pending_compound_tail_not_unique"],
        }
    prefix, pending = prefixes[0], pendings[0]
    if units[-2:] != [prefix, pending]:
        issues.append("formal_extreme_pending_not_terminal_compound_tail")
    if (
        prefix.get("end_seg_idx") is None
        or pending.get("start_seg_idx") is None
        or int(prefix["end_seg_idx"]) + 1 != int(pending["start_seg_idx"])
    ):
        issues.append("formal_extreme_pending_compound_tail_gap")

    checked_source = [dict(row) for row in source]
    by_idx = {int(row["idx"]): row for row in checked_source if row.get("idx") is not None}
    max_source_idx = max(by_idx, default=-1)
    parent_start = (
        int(units[-3].get("end_seg_idx", -1)) + 1
        if len(units) >= 3 else min(by_idx, default=-1)
    )
    parent_indices = list(range(parent_start, max_source_idx + 1))
    if not parent_indices or any(value not in by_idx for value in parent_indices):
        issues.append("formal_extreme_pending_parent_domain_source_incomplete")
        return {"status": "fail", "fail_count": len(issues), "issues": issues}
    parent_direction = str(by_idx[parent_start].get("direction") or "")
    reconstructed_parent = {
        "final_unit_id": prefix.get("final_unit_id"),
        "unit_type": "boundary_pending", "completion_state": "forming",
        "start_seg_idx": parent_start, "end_seg_idx": max_source_idx,
        "segment_indices": parent_indices, "segment_count": len(parent_indices),
        "direction": parent_direction, "hard_structure_violations": [],
    }
    shadow = deepcopy(dict(payload))
    shadow["final_units"] = units[:-2] + [reconstructed_parent]
    shadow["segments"] = checked_source
    from .provisional_extreme_observation import build_extreme_observation
    expected = build_extreme_observation(shadow, source)
    expected_left = [
        int(v) for v in (expected.get("left_candidate") or {}).get("source_segment_indices") or []
    ]
    expected_right = [
        int(v) for v in (expected.get("right_observation") or {}).get("source_segment_indices") or []
    ]
    expected_right += [
        int(v) for v in (expected.get("unconfirmed_suffix") or {}).get("source_segment_indices") or []
    ]
    if expected.get("status") != "active":
        issues.append("formal_extreme_pending_parent_replay_not_active")
    if expected_left + expected_right != parent_indices:
        issues.append("formal_extreme_pending_parent_source_not_exact_once")
    if not expected_left or not expected_right:
        issues.append("formal_extreme_pending_replay_partition_empty")
        return {"status": "fail", "fail_count": len(issues), "issues": issues}

    left_rows, right_rows = _rows(source, expected_left), _rows(source, expected_right)
    expected_extreme = expected.get("latest_extreme") or {}
    confirmed_frontier = expected.get("confirmed_frontier_seg_idx")

    def require(row: Mapping[str, Any], key: str, value: Any, issue: str) -> None:
        if key not in row or row.get(key) != value:
            issues.append(issue)

    def check_unit(
        row: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], *,
        unit_type: str, direction: str, state: str,
    ) -> None:
        indices = [int(item["idx"]) for item in rows]
        stem = "prefix" if unit_type == "unresolved_prefix" else "pending"
        expected_fields = {
            "unit_type": unit_type,
            "start_seg_idx": indices[0], "end_seg_idx": indices[-1],
            "segment_indices": indices, "segment_count": len(indices),
            "direction": direction,
            "start_price": float(rows[0]["p1"]), "end_price": float(rows[-1]["p2"]),
            "start_time": rows[0]["t1"], "end_time": rows[-1]["t2"],
            "completion_state": state, "is_sure": False,
            "source_atoms_all_confirmed": all(item.get("is_sure") is True for item in rows),
            "full_source_range_retained": True,
            "recursive_projection_blocked": True,
            "historical_prefix_excluded": False,
            "formal_completion": False, "formal_projection": False,
            "frozen": False, "freeze_eligible": False,
            "qualification_granted": False,
            "completion_effective_seg_idx": None,
            "confirmation_effective_seg_idx": None,
            "completion_confirming_seg_idx": None,
            "completion_evidence": None,
            "completion_confirmation_witness": None,
            "boundary_decision_asof_seg_idx": max_source_idx,
            "evidence_confirmation_asof_seg_idx": max_source_idx,
            "formal_extreme_parent_range": [parent_start, max_source_idx],
            "formal_extreme_parent_direction": parent_direction,
            "formal_extreme_seg_idx": int(expected_extreme.get("source_seg_idx", -1)),
            "formal_extreme_price": expected_extreme.get("price"),
            "formal_extreme_confirmed_frontier_seg_idx": confirmed_frontier,
            "formal_extreme_physical_frontier_seg_idx": max_source_idx,
            "formal_extreme_pending_policy": POLICY,
        }
        for key, value in expected_fields.items():
            require(row, key, value, f"formal_extreme_pending_{stem}_{key}_mismatch")
        if any(
            row.get(key) is not None
            for key in (
                "qualified_by_strict_successor",
                "three_seg_strict_successor_qualification_witness",
                "endpoint_admission_channel", "tail_endpoint_qualification",
            )
        ):
            issues.append(f"formal_extreme_pending_{stem}_qualification_forbidden")

    check_unit(
        prefix, left_rows, unit_type="unresolved_prefix",
        direction=parent_direction, state="unresolved",
    )
    opposite = "down" if parent_direction == "up" else "up"
    check_unit(
        pending, right_rows, unit_type="boundary_pending",
        direction=opposite, state="forming",
    )
    right_endpoints = [float(row[key]) for row in right_rows for key in ("p1", "p2")]
    right_origin = min(right_endpoints) if opposite == "up" else max(right_endpoints)
    if abs(float(right_rows[0]["p1"]) - right_origin) > _EPSILON:
        issues.append("formal_extreme_pending_full_right_origin_invalid")

    parent_certificate = certificate.get("parent_unit") or {}
    for key, value in {
        "unit_type": "boundary_pending", "completion_state": "forming",
        "start_seg_idx": parent_start, "end_seg_idx": max_source_idx,
        "segment_indices": parent_indices, "segment_count": len(parent_indices),
        "direction": parent_direction,
    }.items():
        require(parent_certificate, key, value, f"formal_extreme_pending_certificate_parent_{key}_mismatch")
    if parent_certificate.get("hard_structure_violations"):
        issues.append("formal_extreme_pending_certificate_parent_hard_failure")

    for key, value in {
        "policy": POLICY, "status": "applied",
        "parent_range": [parent_start, max_source_idx],
        "parent_direction": parent_direction,
        "unresolved_prefix_range": [expected_left[0], expected_left[-1]],
        "formal_pending_range": [expected_right[0], expected_right[-1]],
        "latest_extreme": expected_extreme,
        "trigger_seg_idx": expected.get("trigger_seg_idx"),
        "confirmed_frontier_seg_idx": confirmed_frontier,
        "physical_read_frontier_seg_idx": max_source_idx,
        "boundary_decision_asof_seg_idx": max_source_idx,
        "evidence_confirmation_asof_seg_idx": max_source_idx,
        "completion_effective_seg_idx": None, "source_exact_once": True,
    }.items():
        require(certificate, key, value, f"formal_extreme_pending_certificate_{key}_mismatch")

    return {
        "status": "pass" if not issues else "fail", "fail_count": len(issues),
        "issues": issues, "source_replayed": True,
        "parent_range": [parent_start, max_source_idx],
        "unresolved_prefix_range": [expected_left[0], expected_left[-1]],
        "formal_pending_range": [expected_right[0], expected_right[-1]],
        "boundary_decision_asof_seg_idx": max_source_idx,
        "evidence_confirmation_asof_seg_idx": max_source_idx,
        "confirmed_frontier_seg_idx": confirmed_frontier,
        "completion_effective_seg_idx": None,
    }


__all__ = ["POLICY", "apply_formal_extreme_pending", "audit_formal_extreme_pending"]
