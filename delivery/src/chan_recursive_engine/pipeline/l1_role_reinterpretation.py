"""L1-only complete-walk role selection on top of the mature V2 parser."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .l0_movement_classifier import (
    _detect_complete_walk_internal_centers_v2,
    _seg_high,
    _seg_low,
)
from .l1_third_bsp import L1ThirdBspContext


L1_ROLE_REINTERPRETATION_VERSION = (
    "ver9_legal_whole_priority_v17_l1_role_reinterpretation"
)


def _direction(row: Mapping[str, Any]) -> str:
    token = str(row.get("direction") or row.get("dir") or "").lower()
    if token in {"up", "down"}:
        return token
    return "up" if float(row.get("p2", 0.0)) > float(row.get("p1", 0.0)) else "down"


def _relative_center_to_global(
    center: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    members = [int(value) for value in center.get("member_relative_offsets") or []]
    core = [int(value) for value in center.get("core_relative_offsets") or []]
    member_rows = [rows[offset] for offset in members]
    member_indices = [int(rows[offset]["idx"]) for offset in members]
    core_indices = [int(rows[offset]["idx"]) for offset in core]
    return {
        "center_id": int(center.get("center_id", -1)),
        "parent_trend_id": 0,
        "parent_direction": _direction(rows[0]),
        "start_pos": int(members[0]),
        "end_pos": int(members[-1]),
        "core_start_seg_idx": int(core_indices[0]),
        "core_end_seg_idx": int(core_indices[-1]),
        "core_segment_indices": core_indices,
        "extension_segment_indices": member_indices[len(core_indices) :],
        "start_seg_idx": int(member_indices[0]),
        "end_seg_idx": int(member_indices[-1]),
        "segment_indices": member_indices,
        "segment_count": int(len(member_indices)),
        "zd": float(center["zd"]),
        "zg": float(center["zg"]),
        "dd": float(min(_seg_low(row) for row in member_rows)),
        "gg": float(max(_seg_high(row) for row in member_rows)),
        "range_low": float(min(_seg_low(row) for row in member_rows)),
        "range_high": float(max(_seg_high(row) for row in member_rows)),
        "leave_seg_idx": (
            int(rows[members[-1] + 1]["idx"])
            if members[-1] + 1 < len(rows)
            else None
        ),
        "rule": "v17_l1_v2_same_cluster_role_reinterpretation",
    }


def _preferred_violations(
    rows: Sequence[Mapping[str, Any]],
    centers: Sequence[Mapping[str, Any]],
    *,
    bsp_context: L1ThirdBspContext,
    walk_direction: str,
) -> tuple[list[str], dict[str, Any]]:
    violations: list[str] = []
    if any(int(center.get("segment_count") or 0) >= 9 for center in centers):
        violations.append("center_segment_count_gte_9")
    for left_position, left in enumerate(centers):
        left_dd = float(left.get("dd", left.get("range_low", 0.0)))
        left_gg = float(left.get("gg", left.get("range_high", 0.0)))
        for right in centers[left_position + 1 :]:
            right_dd = float(right.get("dd", right.get("range_low", 0.0)))
            right_gg = float(right.get("gg", right.get("range_high", 0.0)))
            if max(left_dd, right_dd) <= min(left_gg, right_gg):
                violations.append("center_dd_gg_overlap")
                break
        if "center_dd_gg_overlap" in violations:
            break
    by_idx = {int(row["idx"]): offset for offset, row in enumerate(rows)}
    ordered_centers = sorted(
        centers,
        key=lambda center: int(center.get("core_start_seg_idx", center.get("start_seg_idx", -1))),
    )

    def hidden_center(span_start: int, span_end: int) -> bool:
        if span_end - span_start + 1 < 5:
            return False
        span_direction = _direction(rows[span_start])
        reverse = "down" if span_direction == "up" else "up"
        for core_start in range(span_start + 1, span_end - 2):
            if _direction(rows[core_start]) != reverse:
                continue
            core_end = core_start + 2
            zd = max(_seg_low(rows[offset]) for offset in range(core_start, core_end + 1))
            zg = min(_seg_high(rows[offset]) for offset in range(core_start, core_end + 1))
            if zd <= zg and core_end < span_end:
                return True
        return False

    spans: list[tuple[str, int, int]] = []
    if ordered_centers:
        first_core = by_idx.get(
            int(ordered_centers[0].get("core_start_seg_idx", -1)), -1
        )
        spans.append(("entry_contains_complete_center", 0, first_core - 1))
        for previous, current in zip(ordered_centers, ordered_centers[1:]):
            previous_end = by_idx.get(int(previous.get("end_seg_idx", -1)), -1)
            current_core = by_idx.get(
                int(current.get("core_start_seg_idx", -1)), -1
            )
            spans.append(
                (
                    "inter_center_connector_contains_complete_center",
                    previous_end + 1,
                    current_core - 1,
                )
            )
        last_end = by_idx.get(int(ordered_centers[-1].get("end_seg_idx", -1)), -1)
        spans.append(
            ("terminal_leave_contains_complete_center", last_end + 1, len(rows) - 1)
        )
    else:
        spans.append(("connector_only_walk_contains_complete_center", 0, len(rows) - 1))
    for issue, span_start, span_end in spans:
        if span_start >= 0 and hidden_center(span_start, span_end):
            violations.append(issue)
    bsp = bsp_context.evaluate(
        candidate_rows=rows,
        centers=centers,
        walk_direction=walk_direction,
    )
    violations.extend(str(value) for value in bsp["violations"])
    return list(dict.fromkeys(violations)), bsp


def select_l1_complete_walk_roles(
    rows: Sequence[Mapping[str, Any]],
    *,
    preferred_centers: Sequence[Mapping[str, Any]],
    confirmation_rows: Sequence[Mapping[str, Any]] | None = None,
    bsp_context: L1ThirdBspContext | None = None,
) -> dict[str, Any]:
    """Keep the V15 role when legal; otherwise try same-cluster V2 roles.

    The V2 hooks are enabled only here.  L0 callers retain their existing
    entry/connector guards and terminal-nine rule unchanged.
    """
    ordered = [dict(row) for row in rows]
    direction = _direction(ordered[0]) if ordered else ""
    row_by_idx = {
        int(row["idx"]): dict(row) for row in ordered if row.get("idx") is not None
    }
    preferred: list[dict[str, Any]] = []
    for raw_center in preferred_centers:
        center = dict(raw_center)
        member_indices = [
            int(value) for value in center.get("segment_indices") or []
        ]
        core_indices = [
            int(value) for value in center.get("core_segment_indices") or []
        ]
        member_rows = [row_by_idx[value] for value in member_indices if value in row_by_idx]
        if core_indices:
            center.setdefault("core_start_seg_idx", int(core_indices[0]))
            center.setdefault("core_end_seg_idx", int(core_indices[-1]))
        if member_indices:
            center.setdefault("start_seg_idx", int(member_indices[0]))
            center.setdefault("end_seg_idx", int(member_indices[-1]))
            center.setdefault("segment_count", int(len(member_indices)))
        if member_rows:
            center.setdefault("dd", float(min(_seg_low(row) for row in member_rows)))
            center.setdefault("gg", float(max(_seg_high(row) for row in member_rows)))
        preferred.append(center)
    context = bsp_context or L1ThirdBspContext(confirmation_rows or ordered)
    preferred_violations, preferred_bsp = _preferred_violations(
        ordered,
        preferred,
        bsp_context=context,
        walk_direction=direction,
    )
    if not preferred_violations:
        return {
            "valid": True,
            "strategy": "preferred_v15_paired_role",
            "role_reallocation_applied": False,
            "centers": preferred,
            "protected_structure_violations": [],
            "third_bsp": preferred_bsp,
            "preferred_structure_violations": [],
            "v2_role_payload": None,
        }

    def validate_interpretation(
        relative_centers: Sequence[Mapping[str, Any]],
    ) -> Sequence[str]:
        centers = [
            _relative_center_to_global(center, ordered)
            for center in relative_centers
        ]
        return context.evaluate(
            candidate_rows=ordered,
            centers=centers,
            walk_direction=direction,
        )["violations"]

    role_payload = _detect_complete_walk_internal_centers_v2(
        ordered,
        policy="ver9",
        protect_terminal_complete_center=True,
        interpretation_validator=validate_interpretation,
    )
    selected_centers = [
        _relative_center_to_global(center, ordered)
        for center in role_payload.get("centers") or []
    ]
    selected_bsp = context.evaluate(
        candidate_rows=ordered,
        centers=selected_centers,
        walk_direction=direction,
    )
    selected_violations = [
        str(value)
        for value in role_payload.get("protected_structure_violations") or []
    ]
    if not bool(role_payload.get("valid")) and not selected_violations:
        selected_violations = list(preferred_violations)
    return {
        "valid": bool(role_payload.get("valid")) and not selected_violations,
        "strategy": "same_cluster_v2_role_reinterpretation",
        "role_reallocation_applied": bool(
            (role_payload.get("candidate_selection") or {}).get(
                "role_reallocation_applied"
            )
        ),
        "centers": selected_centers,
        "protected_structure_violations": selected_violations,
        "third_bsp": selected_bsp,
        "preferred_structure_violations": preferred_violations,
        "v2_role_payload": role_payload,
    }


__all__ = [
    "L1_ROLE_REINTERPRETATION_VERSION",
    "select_l1_complete_walk_roles",
]
