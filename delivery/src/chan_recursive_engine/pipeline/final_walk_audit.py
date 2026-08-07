"""Read-only post-assembly audit for accepted same-level L0 walks."""

from __future__ import annotations

from typing import Any, Mapping

from .l0_movement_classifier import (
    classify_l0_internal_center_shapes,
    rescan_l0_centers_within_preliminary_trends,
)


def _high(row: Mapping[str, Any]) -> float:
    return float(row.get("high", max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))))


def _low(row: Mapping[str, Any]) -> float:
    return float(row.get("low", min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))))


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("dir") or row.get("direction") or "").lower()
    if value in {"up", "down"}:
        return value
    return "up" if float(row.get("p2", 0.0)) >= float(row.get("p1", 0.0)) else "down"


def _endpoint_audit(
    unit: Mapping[str, Any],
    rows: list[dict[str, Any]],
    *,
    use_visual_segment_endpoints: bool = False,
) -> dict[str, Any]:
    direction = str(unit.get("direction") or "")
    row_low = (lambda row: min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))) if use_visual_segment_endpoints else _low
    row_high = (lambda row: max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))) if use_visual_segment_endpoints else _high
    block_low = min(row_low(row) for row in rows)
    block_high = max(row_high(row) for row in rows)
    lowest_indices = [int(row["idx"]) for row in rows if abs(row_low(row) - block_low) <= 1e-10]
    highest_indices = [int(row["idx"]) for row in rows if abs(row_high(row) - block_high) <= 1e-10]
    start_price = float(rows[0].get("p1", 0.0))
    end_price = float(rows[-1].get("p2", 0.0))
    if direction == "up":
        start_ok = abs(start_price - block_low) <= 1e-10
        end_ok = abs(end_price - block_high) <= 1e-10
        suggested_start = min(lowest_indices)
        suggested_end = max(highest_indices)
    else:
        start_ok = abs(start_price - block_high) <= 1e-10
        end_ok = abs(end_price - block_low) <= 1e-10
        suggested_start = min(highest_indices)
        suggested_end = max(lowest_indices)

    first_spans_full_range = bool(
        abs(row_low(rows[0]) - block_low) <= 1e-10
        and abs(row_high(rows[0]) - block_high) <= 1e-10
    )
    last_spans_full_range = bool(
        abs(row_low(rows[-1]) - block_low) <= 1e-10
        and abs(row_high(rows[-1]) - block_high) <= 1e-10
    )
    allowed_first_exception = bool(
        len(rows) >= 5
        and first_spans_full_range
        and start_ok
        and not end_ok
    )
    allowed_last_exception = bool(
        len(rows) >= 5
        and last_spans_full_range
        and end_ok
        and not start_ok
    )
    allowed_exception = bool(allowed_first_exception or allowed_last_exception)
    if len(rows) < 5:
        status = "short_walk_not_required"
    elif start_ok and end_ok:
        status = "strict_both_endpoints"
    elif allowed_first_exception:
        status = "allowed_first_segment_full_range_exception"
    elif allowed_last_exception:
        status = "allowed_last_segment_full_range_exception"
    else:
        status = "endpoint_extreme_violation"
    return {
        "status": status,
        "start_is_strict_extreme": bool(start_ok),
        "end_is_strict_extreme": bool(end_ok),
        "allowed_exception": bool(allowed_exception),
        "allowed_first_segment_full_range_exception": bool(allowed_first_exception),
        "allowed_last_segment_full_range_exception": bool(allowed_last_exception),
        "block_low": float(block_low),
        "block_high": float(block_high),
        "lowest_segment_indices": lowest_indices,
        "highest_segment_indices": highest_indices,
        "suggested_start_extreme_seg_idx": int(suggested_start),
        "suggested_end_extreme_seg_idx": int(suggested_end),
        "start_shift_segments": int(suggested_start - int(unit["start_seg_idx"])),
        "end_shift_segments": int(suggested_end - int(unit["end_seg_idx"])),
        "extreme_basis": "visual_p1_p2_endpoints" if use_visual_segment_endpoints else "segment_high_low_range",
    }


def audit_final_same_level_walks(same_level_payload: Mapping[str, Any]) -> dict[str, Any]:
    """Audit final walks without changing any accepted boundary.

    The final units are treated as independent frozen parent groups, then their
    centers are rescanned using the exact existing 3-seg internal-center rule.
    """
    segments = [dict(row) for row in same_level_payload.get("segments") or []]
    base_level = str(same_level_payload.get("base_level") or "L0").upper()
    use_visual_segment_endpoints = base_level != "L0"
    segment_by_idx = {int(row["idx"]): row for row in segments if row.get("idx") is not None}
    min_input_idx = min(segment_by_idx, default=0)
    max_input_idx = max(segment_by_idx, default=0)
    final_units = [dict(row) for row in same_level_payload.get("final_units") or []]
    final_units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    parents = [
        {
            "normalized_trend_id": int(row.get("final_unit_id", position)),
            "trend_id": int(row.get("final_unit_id", position)),
            "direction": str(row.get("direction") or ""),
            "start_seg_idx": int(row["start_seg_idx"]),
            "end_seg_idx": int(row["end_seg_idx"]),
        }
        for position, row in enumerate(final_units)
        if str(row.get("unit_type") or "") == "walk"
    ]
    rescanned = rescan_l0_centers_within_preliminary_trends(
        segments,
        parents,
        core_segment_count=3,
    )
    shapes = classify_l0_internal_center_shapes(rescanned)
    centers_by_parent: dict[int, list[dict[str, Any]]] = {}
    for center in shapes.get("centers") or []:
        centers_by_parent.setdefault(int(center["parent_trend_id"]), []).append(dict(center))
    b_groups_by_parent: dict[int, list[dict[str, Any]]] = {}
    for group in shapes.get("upgrade_b_groups") or []:
        b_groups_by_parent.setdefault(int(group["parent_trend_id"]), []).append(dict(group))

    audits: list[dict[str, Any]] = []
    for unit in final_units:
        unit_id = int(unit.get("final_unit_id", -1))
        unit_type = str(unit.get("unit_type") or "")
        start_seg_idx = int(unit.get("start_seg_idx", -1))
        end_seg_idx = int(unit.get("end_seg_idx", -1))
        if unit_type == "historical_prefix_residual":
            if (
                bool(unit.get("historical_prefix_excluded"))
                and start_seg_idx == min_input_idx
                and end_seg_idx < max_input_idx
            ):
                audits.append(
                    {
                        "final_unit_id": unit_id,
                        "label": str(unit.get("label") or ""),
                        "source_layer": str(unit.get("source_layer") or ""),
                        "status": "excluded",
                        "issue_types": ["historical_prefix_outside_classification_domain"],
                        "start_seg_idx": start_seg_idx,
                        "end_seg_idx": end_seg_idx,
                        "segment_count": int(unit.get("segment_count") or 0),
                    }
                )
                continue
            audits.append(
                {
                    "final_unit_id": unit_id,
                    "label": str(unit.get("label") or ""),
                    "source_layer": str(unit.get("source_layer") or ""),
                    "status": "fail",
                    "issue_types": ["historical_prefix_residual_outside_physical_prefix"],
                    "start_seg_idx": start_seg_idx,
                    "end_seg_idx": end_seg_idx,
                    "segment_count": int(unit.get("segment_count") or 0),
                }
            )
            continue
        indices = [int(value) for value in unit.get("segment_indices") or [] if int(value) in segment_by_idx]
        rows = [segment_by_idx[value] for value in indices]
        if unit_type != "walk" or not rows:
            audits.append(
                {
                    "final_unit_id": unit_id,
                    "label": str(unit.get("label") or ""),
                    "status": "pending",
                    "issue_types": ["non_walk_boundary_or_unresolved"],
                    "start_seg_idx": int(unit.get("start_seg_idx", -1)),
                    "end_seg_idx": int(unit.get("end_seg_idx", -1)),
                    "segment_count": int(unit.get("segment_count") or 0),
                }
            )
            continue

        centers = sorted(
            centers_by_parent.get(unit_id, []),
            key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])),
        )
        upgrade_a = [row for row in centers if int(row.get("segment_count") or 0) >= 9]
        upgrade_b = b_groups_by_parent.get(unit_id, [])
        endpoint = _endpoint_audit(
            unit,
            rows,
            use_visual_segment_endpoints=use_visual_segment_endpoints,
        )
        first_last_same = _direction(rows[0]) == _direction(rows[-1])
        geometric_direction = "up" if float(rows[-1].get("p2", 0.0)) >= float(rows[0].get("p1", 0.0)) else "down"
        issue_types: list[str] = []
        if upgrade_a:
            issue_types.append("unresolved_upgrade_a_center_gte_9")
        if upgrade_b:
            issue_types.append("unresolved_upgrade_b_ggdd_overlap")
        if endpoint["status"] == "endpoint_extreme_violation":
            issue_types.append("endpoint_not_at_required_extremes")
        if str(unit.get("direction") or "") != geometric_direction:
            issue_types.append("net_direction_mismatch")
        allowed_singleton = bool(
            len(rows) == 1
            and (
                (
                    unit.get("ggdd_single_segment_turn")
                    and str(unit.get("source_layer") or "") == "fallback_structural_a_b_split"
                )
                or (
                    unit.get("endpoint_single_segment_turn")
                    and str(unit.get("source_layer") or "") == "fallback_endpoint_singleton_repartition"
                )
            )
        )
        if (len(rows) < 3 or len(rows) % 2 == 0) and not allowed_singleton:
            issue_types.append("illegal_segment_count")
        if not first_last_same:
            issue_types.append("first_last_segment_direction_mismatch")

        audits.append(
            {
                "final_unit_id": unit_id,
                "label": str(unit.get("label") or ""),
                "source_layer": str(unit.get("source_layer") or ""),
                "status": "fail" if issue_types else "pass",
                "issue_types": issue_types,
                "start_seg_idx": int(unit["start_seg_idx"]),
                "end_seg_idx": int(unit["end_seg_idx"]),
                "segment_count": int(unit.get("segment_count") or len(rows)),
                "direction": str(unit.get("direction") or ""),
                "geometric_direction": geometric_direction,
                "center_count": int(len(centers)),
                "centers": centers,
                "upgrade_a_center_ids": [int(row["center_id"]) for row in upgrade_a],
                "upgrade_b_group_ids": [int(row["upgrade_b_group_id"]) for row in upgrade_b],
                "endpoint_audit": endpoint,
                "first_last_segment_direction_same": bool(first_last_same),
                "allowed_ggdd_single_segment_turn": bool(allowed_singleton),
                "allowed_single_segment_turn": bool(allowed_singleton),
            }
        )

    fail_rows = [row for row in audits if row["status"] == "fail"]
    excluded_rows = [row for row in audits if row["status"] == "excluded"]
    issue_counts: dict[str, int] = {}
    for row in audits:
        for issue in row.get("issue_types") or []:
            issue_counts[issue] = issue_counts.get(issue, 0) + 1
    return {
        "schema_version": "final_same_level_walk_audit_v1",
        "rules": {
            "read_only": True,
            "center_rescan": "same_existing_three_segment_core_opposite_parent_first_direction_then_fixed_zd_zg_extension",
            "upgrade_a": "center_segment_count_gte_9",
            "upgrade_b": "adjacent_centers_have_any_gg_dd_price_fluctuation_overlap",
            "endpoint": "walk_gte_5_requires_strict_directional_start_and_end_extremes_except_first_segment_full_range_exception",
            "net_direction": "walk_direction_must_equal_p1_to_p2_geometric_direction_at_every_length",
        },
        "final_unit_count": int(len(final_units)),
        "audited_walk_count": int(sum(row["status"] in {"pass", "fail"} for row in audits)),
        "pass_count": int(sum(row["status"] == "pass" for row in audits)),
        "fail_count": int(len(fail_rows)),
        "pending_count": int(sum(row["status"] == "pending" for row in audits)),
        "excluded_count": int(len(excluded_rows)),
        "excluded_ranges": [
            [int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))]
            for row in excluded_rows
        ],
        "issue_counts": issue_counts,
        "unit_audits": audits,
        "failed_units": fail_rows,
        "center_shapes": {
            "center_count": int(shapes.get("center_count") or 0),
            "upgrade_a_center_count": int(shapes.get("upgrade_a_center_count") or 0),
            "upgrade_b_group_count": int(shapes.get("upgrade_b_group_count") or 0),
        },
        "segments": segments,
    }


def classify_final_walk_issue_severity(
    unit_audit: Mapping[str, Any],
    *,
    input_segment_count: int,
) -> str:
    """Classify an audit issue as edge, minor, or severe.

    A single endpoint displaced by only one segment is retained as a visible
    minor deviation instead of forcing another broad repartition.  Reversed
    extrema, both endpoints wrong, structural-center failures, and larger
    middle displacements remain severe.
    """
    if str(unit_audit.get("status") or "") in {"pass", "excluded"}:
        return "none"
    issues = list(unit_audit.get("issue_types") or [])
    hard_failures = {
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "net_direction_mismatch",
        "illegal_segment_count",
        "first_last_segment_direction_mismatch",
    }
    if hard_failures.intersection(issues):
        return "severe"
    start = int(unit_audit.get("start_seg_idx", -1))
    end = int(unit_audit.get("end_seg_idx", -1))
    if start == 1 or end == int(input_segment_count):
        return "edge_unconfirmed"
    if issues == ["endpoint_not_at_required_extremes"]:
        endpoint = unit_audit.get("endpoint_audit") or {}
        start_ok = bool(endpoint.get("start_is_strict_extreme"))
        end_ok = bool(endpoint.get("end_is_strict_extreme"))
        if start_ok != end_ok:
            shift = int(endpoint.get("end_shift_segments") if start_ok else endpoint.get("start_shift_segments"))
            if abs(shift) <= 1:
                return "minor_endpoint_deviation"
    return "severe"


__all__ = ["audit_final_same_level_walks", "classify_final_walk_issue_severity"]
