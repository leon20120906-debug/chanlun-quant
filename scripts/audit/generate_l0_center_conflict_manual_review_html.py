"""Generate an offline visual review page for the 62 L0 hard conflicts.

The page is deliberately a review artifact, not a classifier input.  Its 62
review cases and role geometry come from the completed manual export;
mechanical display roles remain live provenance-only metadata.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping


ROOT = Path(__file__).resolve().parents[2]
MANUAL_PATH = ROOT / "rengong" / "xauusd_l0_manual_partition_1500 (2).json"
FROZEN_REVIEW_PATH = (
    ROOT / "rengong" / "xauusd_l0_center_conflict_manual_review.json"
)
SOURCE_HTML = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd2400_L0_to_L1_partition_20260829_after_connector.html"
)
OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_center_conflict_manual_review_62_20260830.html"
)
DOMAIN_START = 4229
DOMAIN_END = 5717
CONTEXT_RADIUS = 4


def _price_low(row: Mapping[str, Any]) -> float:
    values = [row.get("low"), row.get("p1"), row.get("p2")]
    return min(float(value) for value in values if value is not None)


def _price_high(row: Mapping[str, Any]) -> float:
    values = [row.get("high"), row.get("p1"), row.get("p2")]
    return max(float(value) for value in values if value is not None)


def _json_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _segment_view(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "global_idx": int(row["idx"]),
        "t1": str(row.get("t1") or ""),
        "t2": str(row.get("t2") or ""),
        "p1": _json_float(row.get("p1")),
        "p2": _json_float(row.get("p2")),
        "low": _json_float(row.get("low")),
        "high": _json_float(row.get("high")),
        "direction": str(row.get("direction") or ""),
        "is_sure": row.get("is_sure"),
    }


def _unit_intersects(unit: Mapping[str, Any], start: int, end: int) -> bool:
    try:
        unit_start = int(unit["global_start"])
        unit_end = int(unit["global_end"])
    except (KeyError, TypeError, ValueError):
        return False
    return unit_end >= start and unit_start <= end


def _clipped_unit_boundary(
    unit: Mapping[str, Any],
    *,
    context_start: int,
    context_end: int,
) -> dict[str, Any] | None:
    try:
        start = int(unit["global_start"])
        end = int(unit["global_end"])
    except (KeyError, TypeError, ValueError):
        return None
    if not context_start <= end <= context_end:
        return None
    return {
        "algorithm_unit_id": int(unit.get("final_unit_id") or 0),
        "endpoint_global_idx": end,
        "global_start": max(start, context_start),
        "global_end": min(end, context_end),
        "source_layer": str(unit.get("source_layer") or ""),
        "direction": str(unit.get("direction") or ""),
        "segment_count": int(unit.get("segment_count") or max(0, end - start + 1)),
        "status": str(unit.get("status") or ""),
        "audit_status": str(unit.get("audit_status") or ""),
        "audit_issue_types": [str(value) for value in unit.get("audit_issue_types") or []],
        "projects_to_formal_l1": bool(unit.get("projects_to_formal_l1")),
    }


def _mechanical_display_roles(
    units: Iterable[Mapping[str, Any]],
    *,
    start: int,
    end: int,
) -> dict[str, Any]:
    """Read published roles for provenance; never use them as case roles."""

    connectors: set[int] = set()
    leaves: set[int] = set()
    display_unit_ids: list[int] = []
    for unit in units:
        if not _unit_intersects(unit, start, end):
            continue
        try:
            display_unit_ids.append(int(unit.get("final_unit_id") or 0))
        except (TypeError, ValueError):
            pass
        for index in unit.get("connector_global_indices") or []:
            try:
                index = int(index)
            except (TypeError, ValueError):
                continue
            if start <= index <= end:
                connectors.add(index)
        for index in unit.get("leave_global_indices") or []:
            try:
                index = int(index)
            except (TypeError, ValueError):
                continue
            if start <= index <= end:
                leaves.add(index)
        for center in unit.get("centers") or []:
            for index in center.get("leave_global_indices") or []:
                try:
                    index = int(index)
                except (TypeError, ValueError):
                    continue
                if start <= index <= end:
                    leaves.add(index)

    return {
        "source": "mechanical_display_units",
        "unit_ids": sorted(set(display_unit_ids)),
        "connector_global_indices": sorted(connectors),
        "leave_global_indices": sorted(leaves),
    }


def _derive_case_roles(
    centers: list[dict[str, Any]],
    *,
    main_start: int,
    main_end: int,
) -> dict[str, Any]:
    """Derive leave/connector roles from the ordered rescan centers.

    A center owns the first non-member segment after it as its leave.  The
    remaining indices between adjacent centers, after every member and leave
    is removed, belong to the preceding center as connectors.
    """

    all_members = {
        int(index)
        for center in centers
        for index in center["explicit_member_global_indices"]
    }
    center_leaves: list[set[int]] = [set() for _ in centers]
    for position, center in enumerate(centers):
        center_end = int(center["end_seg_idx"])
        next_start = (
            int(centers[position + 1]["start_seg_idx"])
            if position + 1 < len(centers)
            else main_end + 1
        )
        for index in range(center_end + 1, min(next_start, main_end + 1)):
            if index not in all_members:
                center_leaves[position].add(index)
                break

    all_leaves = set().union(*center_leaves) if center_leaves else set()
    center_connectors: list[set[int]] = [set() for _ in centers]
    for position in range(max(0, len(centers) - 1)):
        left_end = int(centers[position]["end_seg_idx"])
        right_start = int(centers[position + 1]["start_seg_idx"])
        center_connectors[position].update(
            index
            for index in range(left_end + 1, right_start)
            if main_start <= index <= main_end
            and index not in all_members
            and index not in all_leaves
        )
    all_connectors = set().union(*center_connectors) if center_connectors else set()
    if all_members & all_leaves or all_members & all_connectors or all_leaves & all_connectors:
        raise AssertionError("case center/leave/connector roles are not disjoint")

    for position, center in enumerate(centers):
        center["member_global_indices"] = list(center["explicit_member_global_indices"])
        center["count"] = int(center["segment_count"])
        center["leave_global_indices"] = sorted(center_leaves[position])
        center["connector_global_indices"] = sorted(center_connectors[position])
    return {
        "center_member_global_indices": sorted(all_members),
        "leave_global_indices": sorted(all_leaves),
        "connector_global_indices": sorted(all_connectors),
    }


def _center_view(
    center: Mapping[str, Any],
    *,
    by_idx: Mapping[int, Mapping[str, Any]],
    main_start: int,
    main_end: int,
) -> dict[str, Any]:
    members = sorted({int(index) for index in center.get("segment_indices") or []})
    if not members or members[0] < main_start or members[-1] > main_end:
        raise ValueError("rescan center member escaped its manual main range")
    member_rows = [by_idx[index] for index in members]
    return {
        "center_id": int(center.get("center_id") or 0),
        "start_seg_idx": int(center["start_seg_idx"]),
        "end_seg_idx": int(center["end_seg_idx"]),
        "segment_count": int(center.get("segment_count") or len(members)),
        "explicit_member_global_indices": members,
        "member_global_indices": members,
        "count": int(center.get("segment_count") or len(members)),
        "connector_global_indices": [],
        "leave_global_indices": [],
        "dd": min(_price_low(row) for row in member_rows),
        "gg": max(_price_high(row) for row in member_rows),
        "zd": _json_float(center.get("zd")),
        "zg": _json_float(center.get("zg")),
    }


def _conflict_details(centers: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for center in centers:
        if int(center["segment_count"]) >= 9:
            details.append(
                {
                    "kind": "center_segment_count_gte_9",
                    "center_ids": [int(center["center_id"])],
                    "center_start_seg_idx": int(center["start_seg_idx"]),
                    "center_end_seg_idx": int(center["end_seg_idx"]),
                    "segment_count": int(center["segment_count"]),
                }
            )
    for left_pos, left in enumerate(centers):
        for right in centers[left_pos + 1 :]:
            overlap_dd = max(float(left["dd"]), float(right["dd"]))
            overlap_gg = min(float(left["gg"]), float(right["gg"]))
            if overlap_dd <= overlap_gg:
                details.append(
                    {
                        "kind": "center_dd_gg_overlap",
                        "center_ids": [int(left["center_id"]), int(right["center_id"])],
                        "left_dd": float(left["dd"]),
                        "left_gg": float(left["gg"]),
                        "right_dd": float(right["dd"]),
                        "right_gg": float(right["gg"]),
                        "overlap_dd": overlap_dd,
                        "overlap_gg": overlap_gg,
                    }
                )
    return details


def _fixed_zd_zg_relation(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
) -> str:
    left_zd, left_zg = float(left["zd"]), float(left["zg"])
    right_zd, right_zg = float(right["zd"]), float(right["zg"])
    if right_zd > left_zg:
        return "right_above"
    if left_zd > right_zg:
        return "left_above"
    touch_low = max(left_zd, right_zd)
    touch_high = min(left_zg, right_zg)
    if abs(touch_low - touch_high) < 1e-9:
        return "touch"
    return "overlap"


def _pair_diagnostics(
    issue: Mapping[str, Any],
    centers: list[Mapping[str, Any]],
    *,
    by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    left_id, right_id = (int(value) for value in issue["center_ids"])
    left = next(center for center in centers if int(center["center_id"]) == left_id)
    right = next(center for center in centers if int(center["center_id"]) == right_id)
    left_members = {int(value) for value in left["member_global_indices"]}
    right_members = {int(value) for value in right["member_global_indices"]}
    gap_indices = list(
        range(int(left["end_seg_idx"]) + 1, int(right["start_seg_idx"]))
    )
    combined_members = left_members | right_members
    member_ranges = [
        (_price_low(by_idx[index]), _price_high(by_idx[index]))
        for index in sorted(combined_members)
    ]
    merged_dd = max(low for low, _ in member_ranges)
    merged_gg = min(high for _, high in member_ranges)
    merged_common: Any = (
        {"dd": merged_dd, "gg": merged_gg}
        if merged_dd <= merged_gg
        else "empty"
    )
    left_zd, left_zg = float(left["zd"]), float(left["zg"])
    right_member_fixed_touch: list[dict[str, Any]] = []
    for index in sorted(right_members):
        low, high = _price_low(by_idx[index]), _price_high(by_idx[index])
        right_member_fixed_touch.append(
            {
                "global_idx": index,
                "low": low,
                "high": high,
                "touches_left_fixed_zd": low <= left_zd <= high,
                "touches_left_fixed_zg": low <= left_zg <= high,
                "touches_left_fixed_band": low <= left_zg and high >= left_zd,
            }
        )
    touched_count = sum(
        1 for member in right_member_fixed_touch if member["touches_left_fixed_band"]
    )
    relation = "adjacent" if not gap_indices else "separated"
    fixed_relation = _fixed_zd_zg_relation(left, right)
    return {
        **dict(issue),
        "member_gap_count": len(gap_indices),
        "relation": relation,
        "gap_global_indices": gap_indices,
        "combined_member_count": len(combined_members),
        "combined_member_gte9": len(combined_members) >= 9,
        "combined_all_member_common_overlap": merged_common,
        "left_fixed_zd": left_zd,
        "left_fixed_zg": left_zg,
        "right_fixed_zd": float(right["zd"]),
        "right_fixed_zg": float(right["zg"]),
        "fixed_zd_zg_relation": fixed_relation,
        "right_member_fixed_touch": right_member_fixed_touch,
        "right_member_fixed_touch_count": touched_count,
        "right_member_fixed_touch_all": bool(
            right_member_fixed_touch
            and touched_count == len(right_member_fixed_touch)
        ),
        "auxiliary_not_production_merge_rule": True,
    }


def _manual_boundary_view(
    facts: Iterable[Mapping[str, Any]],
    *,
    context_start: int,
    context_end: int,
    case_start: int,
    case_end: int,
) -> list[dict[str, Any]]:
    boundaries: list[dict[str, Any]] = []
    for fact in facts:
        endpoint = int(fact["end"])
        if context_start <= endpoint <= context_end:
            boundaries.append(
                {
                    "boundary_after_global_idx": endpoint,
                    "manual_segment_id": int(fact["manual_segment_id"]),
                    "segment_start": int(fact["start"]),
                    "segment_end": endpoint,
                    "is_case_boundary": int(fact["start"]) == case_start
                    or endpoint == case_end,
                }
            )
    return boundaries


def _build_case(
    fact: Mapping[str, Any],
    *,
    all_facts: list[dict[str, Any]],
    by_idx: Mapping[int, Mapping[str, Any]],
    source_rows: list[dict[str, Any]],
    display_units: list[dict[str, Any]],
    algorithm_rows: list[dict[str, Any]],
    frozen_case: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    main_start = int(fact["start"])
    main_end = int(fact["end"])
    context_start = max(DOMAIN_START, main_start - CONTEXT_RADIUS)
    context_end = min(DOMAIN_END, main_end + CONTEXT_RADIUS)
    scoped_rows = [by_idx[index] for index in range(main_start, main_end + 1)]

    if frozen_case is not None:
        centers = []
        for raw_center in frozen_case.get("centers") or []:
            members = sorted(
                {int(value) for value in raw_center.get("member_global_indices") or []}
            )
            centers.append(
                {
                    **dict(raw_center),
                    "center_id": int(raw_center.get("center_id") or 0),
                    "start_seg_idx": int(raw_center["start_seg_idx"]),
                    "end_seg_idx": int(raw_center["end_seg_idx"]),
                    "segment_count": int(raw_center.get("count") or len(members)),
                    "count": int(raw_center.get("count") or len(members)),
                    "explicit_member_global_indices": members,
                    "member_global_indices": members,
                    "connector_global_indices": sorted(
                        {int(value) for value in raw_center.get("connector_global_indices") or []}
                    ),
                    "leave_global_indices": sorted(
                        {int(value) for value in raw_center.get("leave_global_indices") or []}
                    ),
                    "dd": float(raw_center["dd"]),
                    "gg": float(raw_center["gg"]),
                }
            )
    else:
        from chan_recursive_engine.pipeline.l0_movement_classifier import (  # noqa: PLC0415
            _detect_fixed_overlap_centers_in_rows,
        )

        rescanned = _detect_fixed_overlap_centers_in_rows(
            scoped_rows,
            honor_connectors=True,
        )
        centers = [
            _center_view(
                center,
                by_idx=by_idx,
                main_start=main_start,
                main_end=main_end,
            )
            for center in rescanned
        ]
    explicit_members = {
        index
        for center in centers
        for index in center["explicit_member_global_indices"]
    }
    if frozen_case is None:
        case_roles = _derive_case_roles(
            centers,
            main_start=main_start,
            main_end=main_end,
        )
    else:
        case_roles = {
            "center_member_global_indices": sorted(explicit_members),
            "connector_global_indices": sorted(
                {
                    int(value)
                    for center in centers
                    for value in center.get("connector_global_indices") or []
                }
            ),
            "leave_global_indices": sorted(
                {
                    int(value)
                    for center in centers
                    for value in center.get("leave_global_indices") or []
                }
            ),
        }
    connectors = set(case_roles["connector_global_indices"])
    leaves = set(case_roles["leave_global_indices"])
    mechanical_roles = _mechanical_display_roles(
        display_units,
        start=main_start,
        end=main_end,
    )
    display_unit_ids = list(mechanical_roles["unit_ids"])

    issues = (
        [dict(value) for value in frozen_case.get("original_issues") or []]
        if frozen_case is not None
        else _conflict_details(centers)
    )
    expected_issues = {str(value) for value in fact["structure_violations"]}
    actual_issues = {str(issue["kind"]) for issue in issues}
    if expected_issues != actual_issues:
        raise ValueError(
            f"rescan issue mismatch for {main_start}-{main_end}: "
            f"expected {sorted(expected_issues)}, got {sorted(actual_issues)}"
        )

    context_rows = [
        _segment_view(by_idx[index])
        for index in range(context_start, context_end + 1)
    ]
    mechanical_boundaries = []
    for row in algorithm_rows:
        boundary = _clipped_unit_boundary(
            next(
                unit
                for unit in display_units
                if int(unit.get("final_unit_id") or 0) == int(row["algorithm_unit_id"])
            ),
            context_start=context_start,
            context_end=context_end,
        )
        if boundary is not None:
            mechanical_boundaries.append(boundary)
    mechanical_boundaries.sort(
        key=lambda boundary: (
            int(boundary["endpoint_global_idx"]),
            int(boundary["algorithm_unit_id"]),
        )
    )

    issue_kinds = [str(issue["kind"]) for issue in issues]
    case_id = f"manual-{int(fact['manual_segment_id'])}-{main_start}-{main_end}"
    conflict_pairs = (
        [dict(value) for value in frozen_case.get("conflict_pairs") or []]
        if frozen_case is not None
        else [
            _pair_diagnostics(issue, centers, by_idx=by_idx)
            for issue in issues
            if issue["kind"] == "center_dd_gg_overlap"
        ]
    )
    return {
        "case_id": case_id,
        "manual": {
            "manual_segment_id": int(fact["manual_segment_id"]),
            "start_seg_idx": main_start,
            "end_seg_idx": main_end,
            "segment_count": int(fact["length"]),
            "hard_structure_compatible": False,
            "structure_violations": [str(value) for value in fact["structure_violations"]],
        },
        "main_range": [main_start, main_end],
        "range": [main_start, main_end],
        "context_range": [context_start, context_end],
        "editable_context_range": [context_start, context_end],
        "center_rescan_range": [main_start, main_end],
        "main_segment_indices": list(range(main_start, main_end + 1)),
        "segments": context_rows,
        "centers": centers,
        "conflict_pairs": conflict_pairs,
        "issues": issues,
        "original_issues": issues,
        "issue_kinds": issue_kinds,
        "connector_global_indices": sorted(connectors),
        "leave_global_indices": sorted(leaves),
        "ddgg_input_global_indices": sorted(explicit_members),
        "display_roles": {
            "source": "frozen_manual_review_centers" if frozen_case is not None else "case_rescan_centers",
            "unit_ids": display_unit_ids,
            "center_member_global_indices": sorted(explicit_members),
            "connector_global_indices": sorted(connectors),
            "leave_global_indices": sorted(leaves),
            "mutually_exclusive": True,
            "excluded_from_ddgg": True,
        },
        "mechanical_display_roles": mechanical_roles,
        "manual_boundaries": _manual_boundary_view(
            all_facts,
            context_start=context_start,
            context_end=context_end,
            case_start=main_start,
            case_end=main_end,
        ),
        "mechanical_boundaries": mechanical_boundaries,
        "source_layers": sorted(
            {
                str(boundary["source_layer"])
                for boundary in mechanical_boundaries
                if boundary["source_layer"]
            }
        ),
        "display_unit_ids": display_unit_ids,
    }


def _build_payload() -> dict[str, Any]:
    # Keep the analyzer as the single source of truth for effective manual
    # rows, source row normalization, and hard-structure diagnostics.
    sys.path.insert(0, str(ROOT))
    from scripts.audit.analyze_l0_manual_gold_partition import (  # noqa: PLC0415
        _algorithm_rows,
        _load_json,
        _manual_rows,
        _source_rows,
        _structure_facts,
        load_html_payload,
    )

    manual_payload = _load_json(MANUAL_PATH)
    mechanical_payload = load_html_payload(SOURCE_HTML)
    manual_rows, manual_counts = _manual_rows(
        manual_payload,
        domain_start=DOMAIN_START,
        domain_end=DOMAIN_END,
        low_confidence_ranges=(),
    )
    source_rows = _source_rows(
        mechanical_payload,
        domain_start=DOMAIN_START,
        domain_end=DOMAIN_END,
    )
    live_structure_facts = _structure_facts(manual_rows, source_rows)
    frozen_review = _load_json(FROZEN_REVIEW_PATH)
    if str(frozen_review.get("schema_version") or "") != "chan_l0_center_conflict_manual_review_v1":
        raise ValueError("frozen conflict review schema_version mismatch")
    frozen_source = frozen_review.get("source") or {}
    if [int(value) for value in frozen_source.get("domain") or []] != [DOMAIN_START, DOMAIN_END]:
        raise ValueError("frozen conflict review domain mismatch")
    frozen_review_sha256 = hashlib.sha256(FROZEN_REVIEW_PATH.read_bytes()).hexdigest()
    frozen_cases = [dict(value) for value in frozen_review.get("cases") or []]
    frozen_by_id = {str(value.get("case_id") or ""): value for value in frozen_cases}
    frozen_by_range = {
        tuple(int(index) for index in value.get("range") or ()): value
        for value in frozen_cases
    }
    structure_facts = []
    conflict_facts = []
    for raw_fact in live_structure_facts:
        fact = dict(raw_fact)
        case_id = f"manual-{int(fact['manual_segment_id'])}-{int(fact['start'])}-{int(fact['end'])}"
        frozen_case = frozen_by_id.get(case_id) or frozen_by_range.get(
            (int(fact["start"]), int(fact["end"]))
        )
        if frozen_case is None:
            fact["hard_structure_compatible"] = True
            fact["structure_violations"] = []
        else:
            fact["hard_structure_compatible"] = False
            fact["structure_violations"] = sorted(
                {str(value.get("kind") or "") for value in frozen_case.get("original_issues") or []}
            )
            conflict_facts.append(fact)
        structure_facts.append(fact)
    if len(manual_rows) != 257 or len(conflict_facts) != 62 or len(frozen_by_id) != 62:
        raise ValueError(
            "unexpected effective/frozen-conflict counts: "
            f"{len(manual_rows)}/{len(conflict_facts)}/{len(frozen_by_id)}"
        )

    display_units = [
        dict(unit)
        for unit in mechanical_payload.get("units") or []
        if isinstance(unit, Mapping) and str(unit.get("unit_type") or "") == "walk"
    ]
    algorithm_rows = _algorithm_rows(
        mechanical_payload,
        domain_start=DOMAIN_START,
        domain_end=DOMAIN_END,
    )
    by_idx = {int(row["idx"]): row for row in source_rows}
    cases = [
        _build_case(
            fact,
            all_facts=structure_facts,
            by_idx=by_idx,
            source_rows=source_rows,
            display_units=display_units,
            algorithm_rows=algorithm_rows,
            frozen_case=frozen_by_id[
                f"manual-{int(fact['manual_segment_id'])}-{int(fact['start'])}-{int(fact['end'])}"
            ],
        )
        for fact in conflict_facts
    ]
    cases.sort(
        key=lambda case: (
            0
            if any(
                pair["relation"] == "adjacent"
                and not pair["combined_member_gte9"]
                for pair in case["conflict_pairs"]
            )
            else 1,
            case["main_range"][0],
            case["main_range"][1],
        )
    )

    issue_counts = {"center_dd_gg_overlap": 0, "center_segment_count_gte_9": 0}
    both_issue_case_count = 0
    for case in cases:
        kinds = set(case["issue_kinds"])
        for kind in issue_counts:
            if kind in kinds:
                issue_counts[kind] += 1
        if len(kinds) > 1:
            both_issue_case_count += 1
    if issue_counts != {"center_dd_gg_overlap": 55, "center_segment_count_gte_9": 8}:
        raise ValueError(f"unexpected issue counts: {issue_counts}")
    if both_issue_case_count != 1:
        raise ValueError(f"unexpected double-conflict case count: {both_issue_case_count}")

    conflict_pairs = [
        pair
        for case in cases
        for pair in case["conflict_pairs"]
    ]
    relation_counts = dict(
        sorted(Counter(pair["relation"] for pair in conflict_pairs).items())
    )
    combined_member_counts = dict(
        sorted(
            Counter(
                "gte9" if pair["combined_member_gte9"] else "lt9"
                for pair in conflict_pairs
            ).items()
        )
    )
    priority_pairs = [
        pair
        for pair in conflict_pairs
        if pair["relation"] == "adjacent" and not pair["combined_member_gte9"]
    ]
    priority_case_ids = {
        case["case_id"]
        for case in cases
        if any(
            pair["relation"] == "adjacent"
            and not pair["combined_member_gte9"]
            for pair in case["conflict_pairs"]
        )
    }
    merged_empty_count = sum(
        pair["combined_all_member_common_overlap"] == "empty"
        for pair in conflict_pairs
    )
    if len(conflict_pairs) != 64:
        raise ValueError(f"unexpected conflict pair count: {len(conflict_pairs)}")
    if relation_counts != {"adjacent": 42, "separated": 22}:
        raise ValueError(f"unexpected conflict pair relations: {relation_counts}")
    if combined_member_counts != {"gte9": 19, "lt9": 45}:
        raise ValueError(
            "unexpected combined member counts: "
            f"{combined_member_counts}"
        )
    if len(priority_pairs) != 28 or len(priority_case_ids) != 26:
        raise ValueError(
            "unexpected adjacent combined<9 counts: "
            f"{len(priority_pairs)}/{len(priority_case_ids)}"
        )
    if merged_empty_count != 64:
        raise ValueError(
            "unexpected merged all-member common overlap empty count: "
            f"{merged_empty_count}"
        )

    manual_segments = [
        {
            "manual_segment_id": int(row["manual_segment_id"]),
            "start_seg_idx": int(row["start"]),
            "end_seg_idx": int(row["end"]),
            "segment_count": int(row["length"]),
            "hard_structure_compatible": bool(row["hard_structure_compatible"]),
            "structure_violations": [str(value) for value in row["structure_violations"]],
        }
        for row in structure_facts
    ]
    manual_boundaries = [
        int(row["end"])
        for row in structure_facts[:-1]
    ]
    source_rel = SOURCE_HTML.relative_to(ROOT).as_posix()
    manual_rel = MANUAL_PATH.relative_to(ROOT).as_posix()
    manual_sha256 = hashlib.sha256(MANUAL_PATH.read_bytes()).hexdigest()
    html_sha256 = hashlib.sha256(SOURCE_HTML.read_bytes()).hexdigest()
    if (
        str(frozen_source.get("manual_sha256") or "") != manual_sha256
        or str(frozen_source.get("html_sha256") or "") != html_sha256
    ):
        raise ValueError("frozen conflict review source hash mismatch")
    fingerprint_material = b"".join(
        (
            manual_sha256.encode(),
            html_sha256.encode(),
            f"{DOMAIN_START}:{DOMAIN_END}:{CONTEXT_RADIUS}:center-conflict-v1".encode(),
        )
    )
    fingerprint = hashlib.sha256(fingerprint_material).hexdigest()[:24]
    role_counts = {
        "leave": len(
            {
                int(index)
                for case in cases
                for index in case["leave_global_indices"]
            }
        ),
        "connector": len(
            {
                int(index)
                for case in cases
                for index in case["connector_global_indices"]
            }
        ),
    }
    if role_counts != {"leave": 26, "connector": 20}:
        raise ValueError(f"unexpected derived case role counts: {role_counts}")
    source_meta = mechanical_payload.get("source") or {}
    return {
        "schema_version": "l0_center_conflict_manual_review_v1",
        "title": "XAUUSD L0 中枢冲突人工复核",
        "symbol": str(mechanical_payload.get("symbol") or "XAUUSD"),
        "base_level": str(mechanical_payload.get("base_level") or "L0"),
        "domain": [DOMAIN_START, DOMAIN_END],
        "context_radius": CONTEXT_RADIUS,
        "storage_fingerprint": fingerprint,
        "review_export_schema_version": "chan_l0_center_conflict_manual_review_v1",
        "source": {
            "manual_json": manual_rel,
            "mechanical_html": source_rel,
            "frozen_review_json": FROZEN_REVIEW_PATH.relative_to(ROOT).as_posix(),
            "frozen_review_sha256": frozen_review_sha256,
            "manual_sha256": manual_sha256,
            "html_sha256": html_sha256,
            "fingerprint": fingerprint,
            "mechanical_html_schema_version": str(
                mechanical_payload.get("schema_version") or ""
            ),
            "mechanical_source": source_meta,
            "manual_schema_version": str(manual_payload.get("schema_version") or ""),
            "effective_manual_counts": manual_counts,
            "read_only": True,
            "recomputed_centers_per_case": False,
            "roles_source": "frozen_manual_review_centers",
        },
        "provenance": {
            "mode": "offline_snapshot_review",
            "classification_recomputed": False,
            "future_data_leakage": "not introduced by this artifact; source is a full-history snapshot",
            "repainting": "not evaluated by this artifact; no production state is mutated",
            "temporal_alignment": "all displayed segment rows retain source global_idx and t1/t2",
            "incremental_vs_full": "not applicable to this static review page",
            "display_scope": "main range plus at most four source segments on each side",
        },
        "rules": {
            "hard_conflicts": [
                "center_segment_count_gte_9",
                "center_dd_gg_overlap",
            ],
            "center_members": "explicit members frozen in the completed 62-case manual review export",
            "dd_gg": "DD=min(low), GG=max(high) over explicit center members only",
            "connector_leave": "frozen manual-review roles; mechanical roles are provenance-only and excluded from DD/GG",
            "auxiliary_not_production_merge_rule": (
                "Pair combined_all_member_common_overlap is auxiliary only; "
                "empty only rules out a simple all-member common intersection "
                "and does not prove fixed-core extension is impossible."
            ),
            "manual_domain": "valid odd segment ranges with at least three segments; no low-confidence exclusions",
            "context": "visual context only; it is not included in the per-case frozen center geometry",
        },
        "stats": {
            "manual_effective_count": len(manual_rows),
            "hard_compatible_count": len(manual_rows) - len(conflict_facts),
            "hard_conflict_count": len(conflict_facts),
            "case_count": len(cases),
            "issue_counts": issue_counts,
            "both_issue_case_count": both_issue_case_count,
            "case_role_counts": role_counts,
            "conflict_pair_count": len(conflict_pairs),
            "conflict_pair_relation_counts": relation_counts,
            "conflict_pair_combined_member_counts": combined_member_counts,
            "adjacent_combined_lt9_pair_count": len(priority_pairs),
            "adjacent_combined_lt9_case_count": len(priority_case_ids),
            "merged_all_member_common_overlap_empty_pair_count": merged_empty_count,
        },
        "progress": {
            "total_cases": len(cases),
            "reviewed_cases": 0,
            "unreviewed_cases": len(cases),
            "complete": False,
        },
        "manual_partition": {
            "domain": [DOMAIN_START, DOMAIN_END],
            "boundaries_after_global_indices": manual_boundaries,
            "segments": manual_segments,
        },
        "cases": cases,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


HTML_TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>XAUUSD L0 中枢冲突人工复核</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#2a4861;--text:#e7f0f8;--muted:#9db2c4;--manual:#fbbf24;--center:#68e8f9;--overlap:#fb7185;--connector:#f59e0b;--leave:#c084fc;--algo:#60a5fa;--ok:#67e8a4;--bad:#ff8d9c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:"Times New Roman",KaiTi,"楷体",serif}button,input,select,textarea{font:14px "Times New Roman",KaiTi,"楷体",serif;background:#102438;color:var(--text);border:1px solid #365a76;border-radius:7px;padding:6px 8px}button{cursor:pointer}button:hover{border-color:#9bc7e8}header{position:sticky;top:0;z-index:10;background:#081522f2;border-bottom:1px solid var(--line);padding:10px 14px}h1{font-size:20px;margin:0 0 8px}.toolbar{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.toolbar label{white-space:nowrap}.toolbar .grow{flex:1}.toolbar .saved{color:var(--muted);font-size:12px}.primary{border-color:var(--manual);color:var(--manual)}main{padding:12px 14px}.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px;margin-bottom:10px}.casebar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-family:"Times New Roman",KaiTi,"楷体",serif}.casebar .num{font-family:"Times New Roman",serif}.hint,.legend{font-size:12px;color:var(--muted);line-height:1.55;margin-top:7px}.legend{display:flex;gap:14px;flex-wrap:wrap}.sw{display:inline-block;width:18px;height:4px;vertical-align:3px;margin-right:4px}.num,svg text,.label-count{font-family:"Times New Roman",serif}#viewport{width:100%;height:min(70vh,680px);min-height:430px;overflow-x:auto;overflow-y:hidden;background:#06131f;border-radius:8px;cursor:grab}#viewport.dragging{cursor:grabbing}#chart{display:block;height:100%;min-height:430px}.bottom{display:grid;grid-template-columns:minmax(270px,360px) 1fr;gap:10px}.summary{line-height:1.7}.summary .warn{color:var(--bad)}.summary .ok{color:var(--ok)}.annotation{display:grid;gap:8px}.annotation .verdicts{display:flex;gap:7px;flex-wrap:wrap}.annotation .verdicts button.active{border-color:var(--manual);color:var(--manual);box-shadow:0 0 0 1px var(--manual) inset}.annotation textarea{width:100%;min-height:70px;resize:vertical}.annotation .mode{color:#e2c5ff}.error{color:var(--bad)!important}.filter-label{display:inline-flex;gap:5px;align-items:center}@media(max-width:900px){.bottom{grid-template-columns:1fr}#viewport{height:62vh}}
</style>
</head>
<body>
<header>
  <h1>XAUUSD L0 中枢冲突人工复核（62 例）</h1>
  <div class="toolbar">
    <button id="prevCase">上一例</button><button id="nextCase">下一例</button>
    <label class="filter-label">筛选 <select id="caseFilter"><option value="all">全部冲突</option></select></label>
    <label class="filter-label">跳转 <input id="caseJump" size="17" placeholder="case id / seg范围"></label><button id="jumpCase">跳转</button>
    <button id="zoomOut">缩小</button><label>缩放 <input id="zoom" type="range" min="8" max="90" value="30" step="1"></label><button id="zoomIn">放大</button><button id="fit">适合窗口</button>
    <label><input id="prices" type="checkbox" checked> 显示端点价格</label><label><input id="segIds" type="checkbox" checked> 显示 seg 序号</label>
    <span class="grow"></span><span id="priceLabelCount" class="label-count">价格标签 0</span><span id="segLabelCount" class="label-count">序号标签 0</span><span id="labelCount" class="label-count">总标签 0</span><span id="progress" class="label-count">已复核 0/62</span><span id="saved" class="saved"></span>
    <button id="exportReview" class="primary">导出标注</button><label>导入标注<input id="importReview" type="file" accept="application/json" hidden></label>
  </div>
</header>
<main>
  <section class="panel">
    <div id="casebar" class="casebar"></div>
    <div id="viewport"><svg id="chart" aria-label="L0 中枢冲突走势图"></svg></div>
    <div class="hint">主范围逐段显示，不跳号；价格显示首段 p1 和每段 p2。滚轮缩放，按住空白处拖动，横向滚动条移动。C 模式下点击可编辑上下文内 seg 的结束端点，可记录多个边界。merged core empty只排除全部成员共同相交的简单合并，不证明不能固定核心延伸；该字段仅为辅助诊断，不是生产合并判据。</div>
    <div class="legend"><span><i class="sw" style="background:#748ba1"></i>L0 seg</span><span><i class="sw" style="background:#68e8f9"></i>中枢显式成员</span><span><i class="sw" style="background:#fb7185"></i>DD/GG冲突</span><span><i class="sw" style="background:#f59e0b"></i>connector</span><span><i class="sw" style="background:#c084fc"></i>leave</span><span><i class="sw" style="background:#fbbf24"></i>人工边界</span><span><i class="sw" style="background:#60a5fa"></i>机械边界</span></div>
  </section>
  <section class="bottom">
    <div class="panel summary" id="summary"></div>
    <div class="panel annotation">
      <div><b>人工结论</b>（A/B/C/D）</div>
      <div class="verdicts"><button data-verdict="A">A 合法</button><button data-verdict="B">B 应拆</button><button data-verdict="C">C 多边界</button><button data-verdict="D">D 不确定</button></div>
      <label class="mode"><input id="cMode" type="checkbox"> C点击seg end多边界</label>
      <label>备注<textarea id="note" placeholder="记录中枢边界、connector/leave 或人工判断依据"></textarea></label>
      <div id="annotationStatus" class="hint"></div>
    </div>
  </section>
</main>
<script id="review-data" type="application/json">__REVIEW_DATA__</script>
<script>
const data=JSON.parse(document.getElementById('review-data').textContent);
const NS='http://www.w3.org/2000/svg';
const $=id=>document.getElementById(id);
const cases=data.cases||[];
const byId=new Map(cases.map(item=>[item.case_id,item]));
const storageKey=`chan_l0_center_conflict_manual_review_v1_${data.storage_fingerprint}`;
let annotations={};let casePosition=0;let zoomPx=30;let dragging=false;let dragX=0;let scrollStart=0;let moved=false;
function svgEl(name,attrs,text){const node=document.createElementNS(NS,name);for(const [key,value] of Object.entries(attrs||{}))node.setAttribute(key,String(value));if(text!==undefined)node.textContent=String(text);return node}
function safeString(value){return typeof value==='string'?value:''}
function loadAnnotations(){try{const raw=localStorage.getItem(storageKey);if(!raw)return;const obj=JSON.parse(raw);if(obj&&obj.schema_version==='chan_l0_center_conflict_manual_review_annotations_v1'&&obj.storage_fingerprint===data.storage_fingerprint&&obj.annotations&&typeof obj.annotations==='object'){const valid={};for(const [id,row] of Object.entries(obj.annotations)){if(!byId.has(id)||!row||typeof row!=='object')continue;valid[id]={verdict:['A','B','C','D'].includes(row.verdict)?row.verdict:'',note:safeString(row.note).slice(0,4000),c_boundaries:Array.isArray(row.c_boundaries)?row.c_boundaries.map(Number).filter(Number.isInteger):[]}}annotations=valid}}catch(error){$('saved').textContent='本地标注读取失败'}}
function currentList(){const filter=$('caseFilter').value;return cases.filter(item=>filter==='all'||(filter==='both'?new Set(item.issue_kinds).size>1:item.issue_kinds.includes(filter)))}
function currentCase(){const list=currentList();if(!list.length)return null;casePosition=Math.max(0,Math.min(casePosition,list.length-1));return list[casePosition]}
function saveAnnotations(){try{localStorage.setItem(storageKey,JSON.stringify({schema_version:'chan_l0_center_conflict_manual_review_annotations_v1',storage_fingerprint:data.storage_fingerprint,source_case_count:cases.length,annotations}));$('saved').textContent='已保存 '+new Date().toLocaleTimeString()}catch(error){$('saved').textContent='本地保存失败'}}
function annotationFor(item){return annotations[item.case_id]||(annotations[item.case_id]={verdict:'',note:'',c_boundaries:[]})}
function populateFilter(){const select=$('caseFilter');for(const [value,label] of [['all','全部冲突'],['center_dd_gg_overlap','DD/GG重叠'],['center_segment_count_gte_9','中枢≥9段'],['both','双冲突']]){const option=document.createElement('option');option.value=value;option.textContent=label;select.append(option)}}
function setCase(item){const list=currentList();const index=list.findIndex(row=>row.case_id===item.case_id);casePosition=index<0?0:index;render()}
function updateLabelCount(count){const enabled=$('prices').checked||$('segIds').checked;const node=$('labelCount');if(enabled&&!count){node.textContent='错误：标签已勾选但当前标签数为 0';node.classList.add('error')}else{node.textContent=enabled?`标签 ${count}`:'标签已关闭';node.classList.remove('error')}}
function draw(){const item=currentCase();if(!item)return;const viewport=$('viewport');const svg=$('chart');const rows=item.segments||[];const start=item.context_range[0],end=item.context_range[1];const x0=64;const width=Math.max(viewport.clientWidth-12,Math.round((end-start+1)*zoomPx+120));const height=Math.max(430,viewport.clientHeight||560);svg.setAttribute('width',width);svg.setAttribute('height',height);svg.style.width=width+'px';svg.style.height=height+'px';svg.replaceChildren();const allPrices=rows.flatMap(row=>[Number(row.p1),Number(row.p2),Number(row.low),Number(row.high)]).filter(Number.isFinite);let lo=Math.min(...allPrices),hi=Math.max(...allPrices);if(!Number.isFinite(lo)||!Number.isFinite(hi)){lo=0;hi=1}const pad=(hi-lo)*.08||1;lo-=pad;hi+=pad;const top=34,bottom=70;const x=index=>x0+(index-start)*zoomPx;const y=price=>top+(hi-Number(price))/(hi-lo)*(height-top-bottom);const rowMap=new Map(rows.map(row=>[Number(row.global_idx),row]));const mainStart=item.main_range[0],mainEnd=item.main_range[1];
  svg.append(svgEl('rect',{x:x(mainStart),y:top,width:Math.max(1,x(mainEnd+1)-x(mainStart)),height:height-top-bottom,fill:'#14314a',opacity:.32}));
  for(const row of rows){const index=Number(row.global_idx);svg.append(svgEl('line',{x1:x(index),y1:y(row.p1),x2:x(index+1),y2:y(row.p2),stroke:index>=mainStart&&index<=mainEnd?'#8aa5bb':'#455e72','stroke-width:index>=mainStart&&index<=mainEnd?2.3:1.3,opacity:index>=mainStart&&index<=mainEnd?1:.58}))}
  const memberSet=new Set(item.ddgg_input_global_indices||[]);for(const row of rows)if(memberSet.has(Number(row.global_idx)))svg.append(svgEl('line',{x1:x(row.global_idx),y1:y(row.p1),x2:x(row.global_idx+1),y2:y(row.p2),stroke:'#68e8f9','stroke-width':4,opacity:.82}));
  const centers=new Map((item.centers||[]).map(center=>[Number(center.center_id),center]));for(const issue of item.conflict_pairs||[]){const left=centers.get(Number(issue.center_ids[0])),right=centers.get(Number(issue.center_ids[1]));if(!left||!right)continue;const leftX=x(Math.min(left.start_seg_idx,right.start_seg_idx)),rightX=x(Math.max(left.end_seg_idx,right.end_seg_idx)+1);const topY=y(issue.overlap_gg),bottomY=y(issue.overlap_dd);svg.append(svgEl('rect',{x:leftX,y:Math.min(topY,bottomY),width:Math.max(2,rightX-leftX),height:Math.max(2,Math.abs(bottomY-topY)),fill:'#fb7185',opacity:.18,stroke:'#fb7185','stroke-dasharray':'4 3'}))}
  for(const index of item.connector_global_indices||[]){const row=rowMap.get(Number(index));if(row)svg.append(svgEl('line',{x1:x(index),y1:y(row.p1),x2:x(index+1),y2:y(row.p2),stroke:'#f59e0b','stroke-width':4,'stroke-dasharray':'7 4',opacity:.9}))}for(const index of item.leave_global_indices||[]){const row=rowMap.get(Number(index));if(row)svg.append(svgEl('line',{x1:x(index),y1:y(row.p1),x2:x(index+1),y2:y(row.p2),stroke:'#c084fc','stroke-width':4,'stroke-dasharray':'2 5',opacity:.9}))}
  for(const boundary of item.mechanical_boundaries||[]){const index=Number(boundary.endpoint_global_idx);if(index>=start&&index<=end)svg.append(svgEl('line',{x1:x(index+1),y1:top,x2:x(index+1),y2:height-bottom,stroke:'#60a5fa','stroke-width':1.4,'stroke-dasharray':'5 5'}))}for(const boundary of item.manual_boundaries||[]){const index=Number(boundary.boundary_after_global_idx);if(index>=start&&index<=end)svg.append(svgEl('line',{x1:x(index+1),y1:top,x2:x(index+1),y2:height-bottom,stroke:'#fbbf24','stroke-width':boundary.is_case_boundary?3:1.5,'stroke-dasharray':boundary.is_case_boundary?'':'3 4'}))}
  const annotation=annotationFor(item);for(const index of annotation.c_boundaries||[]){if(index>=mainStart&&index<=mainEnd)svg.append(svgEl('line',{x1:x(index+1),y1:top,x2:x(index+1),y2:height-bottom,stroke:'#e9b5ff','stroke-width':3}))}
  // Labels are deliberately appended last so they stay above every geometry layer.
  const labels=svgEl('g',{id:'labels'});const mainRows=rows.filter(row=>Number(row.global_idx)>=mainStart&&Number(row.global_idx)<=mainEnd);if($('segIds').checked)for(const row of mainRows)labels.append(svgEl('text',{x:x(Number(row.global_idx)+.5),y:height-20,fill:'#e5f1fb','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},String(row.global_idx)));if($('prices').checked&&mainRows.length){const first=mainRows[0];labels.append(svgEl('text',{x:x(Number(first.global_idx)),y:y(first.p1)-8,fill:'#ffe0a3','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(first.p1).toFixed(2)));for(const row of mainRows){const up=Number(row.p2)>=Number(row.p1);labels.append(svgEl('text',{x:x(Number(row.global_idx)+1),y:y(row.p2)+(up?-8:16),fill:up?'#baf8d3':'#ffc7cf','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','font-weight':'600','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(row.p2).toFixed(2)))}}svg.append(labels);updateLabelCount(labels.childElementCount);svg.onclick=event=>{if(moved||!$('cMode').checked)return;const box=svg.getBoundingClientRect();const index=Math.round((event.clientX-box.left-x0)/zoomPx+start-1);if(index<mainStart||index>mainEnd)return;const a=annotationFor(item);const set=new Set(a.c_boundaries||[]);set.has(index)?set.delete(index):set.add(index);a.c_boundaries=[...set].sort((left,right)=>left-right);saveAnnotations();render()}}
function updateAnnotation(){const item=currentCase();if(!item)return;const a=annotationFor(item);$('note').value=a.note||'';document.querySelectorAll('[data-verdict]').forEach(button=>button.classList.toggle('active',button.dataset.verdict===a.verdict));$('annotationStatus').textContent=`${item.case_id} · 已标注 ${a.verdict||'未选'} · C边界 ${(a.c_boundaries||[]).join(', ')||'无'}`}
function updateSummary(){const item=currentCase();if(!item)return;const counts=item.issue_kinds.join(' + ');$('casebar').textContent=`第 ${casePosition+1}/${currentList().length} 例 · ${item.case_id} · 主范围 ${item.main_range[0]}–${item.main_range[1]}（${item.manual.segment_count}段） · ${counts}`;const centerText=(item.centers||[]).map(center=>`C${center.center_id} ${center.start_seg_idx}–${center.end_seg_idx} / ${center.segment_count}段 / DD ${Number(center.dd).toFixed(2)} GG ${Number(center.gg).toFixed(2)}`).join('<br>');const boundaryText=(item.mechanical_boundaries||[]).map(row=>`${row.endpoint_global_idx} · ${row.source_layer||'无source_layer'}`).join('<br>')||'无机械边界落在当前上下文';const roleText=`connector: ${(item.connector_global_indices||[]).join(', ')||'无'}<br>leave: ${(item.leave_global_indices||[]).join(', ')||'无'}<br>DD/GG输入成员: ${(item.ddgg_input_global_indices||[]).length}段`;$('summary').innerHTML=`<b>人工范围</b> <span class="num">${item.main_range[0]}–${item.main_range[1]}</span><br><b>冲突</b> ${counts}<br><b>冻结中枢几何</b><br>${centerText}<br><b>角色（显示来源）</b><br>${roleText}<br><b>机械边界/source_layer</b><br>${boundaryText}`}
function render(){updateSummary();updateAnnotation();draw()}
function move(delta){const list=currentList();if(!list.length)return;casePosition=(casePosition+delta+list.length)%list.length;render()}
function exportReview(){const result={schema_version:'chan_l0_center_conflict_manual_review_annotations_v1',storage_fingerprint:data.storage_fingerprint,source:{symbol:data.symbol,base_level:data.base_level,domain:data.domain,case_ids:cases.map(item=>item.case_id)},annotations};const blob=new Blob([JSON.stringify(result,null,2)],{type:'application/json;charset=utf-8'});const url=URL.createObjectURL(blob);const anchor=document.createElement('a');anchor.href=url;anchor.download='xauusd_l0_center_conflict_manual_review_annotations.json';anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
async function importReview(file){try{const obj=JSON.parse(await file.text());if(!obj||obj.schema_version!=='chan_l0_center_conflict_manual_review_annotations_v1')throw new Error('schema_version不匹配');if(obj.storage_fingerprint!==data.storage_fingerprint)throw new Error('来源fingerprint不匹配');if(!obj.annotations||typeof obj.annotations!=='object')throw new Error('annotations不是对象');const next={};for(const [id,row] of Object.entries(obj.annotations)){if(!byId.has(id)||!row||typeof row!=='object')continue;next[id]={verdict:['A','B','C','D'].includes(row.verdict)?row.verdict:'',note:safeString(row.note).slice(0,4000),c_boundaries:Array.isArray(row.c_boundaries)?row.c_boundaries.map(Number).filter(Number.isInteger):[]}}annotations=next;saveAnnotations();render()}catch(error){$('annotationStatus').textContent='导入失败：'+safeString(error&&error.message)||'未知错误'}}
function fit(){const item=currentCase();if(!item)return;const usable=Math.max(120,$('viewport').clientWidth-100);zoomPx=Math.max(8,Math.min(90,usable/Math.max(1,item.context_range[1]-item.context_range[0]+1)));$('zoom').value=Math.round(zoomPx);$('viewport').scrollLeft=0;draw()}
populateFilter();loadAnnotations();$('caseFilter').onchange=()=>{casePosition=0;render()};$('prevCase').onclick=()=>move(-1);$('nextCase').onclick=()=>move(1);$('jumpCase').onkeydown=event=>{if(event.key==='Enter')$('jumpCase').click()};$('jumpCase').onclick=()=>{const query=$('caseJump').value.trim();const target=cases.find(item=>item.case_id===query||String(item.manual.manual_segment_id)===query||`${item.main_range[0]}-${item.main_range[1]}`===query);if(target)setCase(target);else $('casebar').textContent='未找到该 case id 或范围'};$('zoom').oninput=event=>{zoomPx=Number(event.target.value);draw()};$('zoomIn').onclick=()=>{zoomPx=Math.min(90,zoomPx+3);$('zoom').value=Math.round(zoomPx);draw()};$('zoomOut').onclick=()=>{zoomPx=Math.max(8,zoomPx-3);$('zoom').value=Math.round(zoomPx);draw()};$('fit').onclick=fit;for(const id of ['prices','segIds'])$(id).onchange=draw;document.querySelectorAll('[data-verdict]').forEach(button=>button.onclick=()=>{const a=annotationFor(currentCase());a.verdict=button.dataset.verdict;saveAnnotations();updateAnnotation()});$('note').oninput=()=>{annotationFor(currentCase()).note=$('note').value.slice(0,4000);saveAnnotations();updateAnnotation()};$('exportReview').onclick=exportReview;$('importReview').onchange=event=>{const file=event.target.files&&event.target.files[0];if(file)importReview(file);event.target.value=''};const viewport=$('viewport');viewport.onmousedown=event=>{dragging=true;moved=false;dragX=event.clientX;scrollStart=viewport.scrollLeft;viewport.classList.add('dragging')};window.onmousemove=event=>{if(!dragging)return;const delta=event.clientX-dragX;if(Math.abs(delta)>3)moved=true;viewport.scrollLeft=scrollStart-delta};window.onmouseup=()=>{dragging=false;viewport.classList.remove('dragging')};viewport.onwheel=event=>{if(event.shiftKey){viewport.scrollLeft+=event.deltaY;event.preventDefault();return}event.preventDefault();const old=zoomPx;const mouse=event.clientX-viewport.getBoundingClientRect().left;const anchor=(viewport.scrollLeft+mouse)/old;zoomPx=Math.max(8,Math.min(90,zoomPx*(event.deltaY<0?1.14:.88)));$('zoom').value=Math.round(zoomPx);draw();viewport.scrollLeft=anchor*zoomPx-mouse};window.onresize=()=>draw();render();
</script>
</body>
</html>
'''


NEW_SCRIPT = r'''<script>
const data=JSON.parse(document.getElementById('review-data').textContent);
const NS='http://www.w3.org/2000/svg';
const $=id=>document.getElementById(id);
const REVIEW_SCHEMA='chan_l0_center_conflict_manual_review_v1';
const cases=data.cases||[];
const caseById=new Map(cases.map(item=>[item.case_id,item]));
const storageKey=`chan_l0_center_conflict_manual_review_v1_${data.storage_fingerprint}`;
let reviewCases=cases.map(makeReviewCase);
let reviewById=new Map(reviewCases.map(item=>[item.case_id,item]));
let casePosition=0;let zoomPx=30;let dragging=false;let dragX=0;let scrollStart=0;let moved=false;
function svgEl(name,attrs,text){const node=document.createElementNS(NS,name);for(const [key,value] of Object.entries(attrs||{}))node.setAttribute(key,String(value));if(text!==undefined)node.textContent=String(text);return node}
/* REVIEW_VALIDATOR_START */
function isRecord(value){return value!==null&&typeof value==='object'&&!Array.isArray(value)}
function strictInteger(value){return typeof value==='number'&&Number.isSafeInteger(value)}
function safeText(value){return typeof value==='string'?value:''}
function sourceSignature(){return {symbol:data.symbol,base_level:data.base_level,domain:[data.domain[0],data.domain[1]],manual_sha256:data.source.manual_sha256,html_sha256:data.source.html_sha256,fingerprint:data.storage_fingerprint}}
function centerExport(center){return {center_id:center.center_id,start_seg_idx:center.start_seg_idx,end_seg_idx:center.end_seg_idx,member_global_indices:[...center.member_global_indices],connector_global_indices:[...center.connector_global_indices],leave_global_indices:[...center.leave_global_indices],count:center.count,dd:center.dd,gg:center.gg}}
function makeReviewCase(item){return {case_id:item.case_id,range:[item.main_range[0],item.main_range[1]],choice:null,revised_boundary_after_segment_indices:[],original_issues:[...(item.original_issues||item.issues||[])],centers:(item.centers||[]).map(centerExport),conflict_pairs:[...(item.conflict_pairs||[])],note:'',timestamp:null,revised_boundary_mode:null}}
function reviewFor(item){return reviewById.get(item.case_id)}
function editableBoundaries(item){const range=item.editable_context_range||item.context_range;return (item.manual_boundaries||[]).map(row=>row.boundary_after_global_idx).filter(value=>strictInteger(value)&&value>=range[0]&&value<=range[1])}
function cloneReviewCase(item,row){const fresh=makeReviewCase(item);fresh.choice=row.choice;fresh.revised_boundary_after_segment_indices=[...row.revised_boundary_after_segment_indices];fresh.note=row.note;fresh.timestamp=row.timestamp;fresh.revised_boundary_mode=row.revised_boundary_mode;return fresh}
function validateReviewObject(obj){
  if(!isRecord(obj)||obj.schema_version!==REVIEW_SCHEMA)throw new Error('schema_version不匹配');
  if(!isRecord(obj.source))throw new Error('source缺失');
  const expected=sourceSignature();for(const key of ['symbol','base_level','manual_sha256','html_sha256','fingerprint'])if(obj.source[key]!==expected[key])throw new Error(`source.${key}不匹配`);if(!Array.isArray(obj.source.domain)||obj.source.domain.length!==2||!strictInteger(obj.source.domain[0])||!strictInteger(obj.source.domain[1])||obj.source.domain[0]!==expected.domain[0]||obj.source.domain[1]!==expected.domain[1])throw new Error('source.domain不匹配');
  if(!isRecord(obj.progress)||!strictInteger(obj.progress.total_cases)||obj.progress.total_cases!==cases.length)throw new Error('progress.total_cases无效');
  if(!strictInteger(obj.progress.reviewed_cases)||!strictInteger(obj.progress.unreviewed_cases)||typeof obj.progress.complete!=='boolean')throw new Error('progress字段无效');
  if(typeof obj.exported_at!=='string'||!Array.isArray(obj.cases)||obj.cases.length!==cases.length)throw new Error('必须包含完整62例');
  const seen=new Set();const validated=[];
  for(const row of obj.cases){
    if(!isRecord(row)||typeof row.case_id!=='string'||!caseById.has(row.case_id)||seen.has(row.case_id))throw new Error('存在未知或重复case');
    seen.add(row.case_id);const item=caseById.get(row.case_id);const expectedCase=makeReviewCase(item);
    if(!Array.isArray(row.range)||row.range.length!==2||row.range[0]!==expectedCase.range[0]||row.range[1]!==expectedCase.range[1])throw new Error(`case ${row.case_id} range不匹配`);
    if(!(row.choice===null||row.choice==='A'||row.choice==='B'||row.choice==='C'||row.choice==='D'))throw new Error(`case ${row.case_id} choice无效`);
    if(!Array.isArray(row.revised_boundary_after_segment_indices))throw new Error(`case ${row.case_id}边界不是数组`);
    const editable=item.editable_context_range||item.context_range;const boundarySeen=new Set();
    for(const boundary of row.revised_boundary_after_segment_indices){if(!strictInteger(boundary)||boundary<editable[0]||boundary>editable[1])throw new Error(`case ${row.case_id}存在越界或非整数边界`);if(boundarySeen.has(boundary))throw new Error(`case ${row.case_id}存在重复边界`);boundarySeen.add(boundary)}
    if(typeof row.note!=='string'||row.note.length>4000)throw new Error(`case ${row.case_id}备注无效`);
    if(row.timestamp!==null&&typeof row.timestamp!=='string')throw new Error(`case ${row.case_id}时间戳无效`);
    if(!(row.revised_boundary_mode===null||row.revised_boundary_mode==='context_copy'))throw new Error(`case ${row.case_id}边界模式无效`);
    if(!Array.isArray(row.original_issues)||!Array.isArray(row.centers)||!Array.isArray(row.conflict_pairs))throw new Error(`case ${row.case_id}原始诊断缺失`);
    if(JSON.stringify(row.original_issues)!==JSON.stringify(expectedCase.original_issues)||JSON.stringify(row.centers)!==JSON.stringify(expectedCase.centers)||JSON.stringify(row.conflict_pairs)!==JSON.stringify(expectedCase.conflict_pairs))throw new Error(`case ${row.case_id}原始诊断被修改`);
    validated.push(row);
  }
  if(seen.size!==cases.length)throw new Error('case集合不完整');
  const reviewed=validated.filter(row=>row.choice!==null).length;if(obj.progress.reviewed_cases!==reviewed||obj.progress.unreviewed_cases!==cases.length-reviewed||obj.progress.complete!==(reviewed===cases.length))throw new Error('progress与case标注不一致');
  return {schema_version:obj.schema_version,source:obj.source,progress:obj.progress,exported_at:obj.exported_at,cases:validated};
}
/* REVIEW_VALIDATOR_END */
function reviewDocument(){const reviewed=reviewCases.filter(row=>row.choice!==null).length;return {schema_version:REVIEW_SCHEMA,source:sourceSignature(),progress:{total_cases:cases.length,reviewed_cases:reviewed,unreviewed_cases:cases.length-reviewed,complete:reviewed===cases.length},exported_at:new Date().toISOString(),cases:reviewCases.map(row=>({case_id:row.case_id,range:[row.range[0],row.range[1]],choice:row.choice,revised_boundary_after_segment_indices:[...row.revised_boundary_after_segment_indices],original_issues:row.original_issues,centers:row.centers,conflict_pairs:row.conflict_pairs,note:row.note,timestamp:row.timestamp,revised_boundary_mode:row.revised_boundary_mode}))}}
function applyReviewDocument(obj){const incoming=new Map(obj.cases.map(row=>[row.case_id,row]));reviewCases=cases.map(item=>cloneReviewCase(item,incoming.get(item.case_id)));reviewById=new Map(reviewCases.map(row=>[row.case_id,row]))}
function showError(message){$('annotationStatus').textContent=message;$('saved').textContent='标注文件已拒绝'}
function saveReview(){try{const obj=reviewDocument();localStorage.setItem(storageKey,JSON.stringify(obj));$('saved').textContent='已保存 '+new Date().toLocaleTimeString();updateProgress()}catch(error){showError('本地保存失败：'+safeText(error&&error.message))}}
function loadReview(){try{const raw=localStorage.getItem(storageKey);if(!raw)return;const obj=validateReviewObject(JSON.parse(raw));applyReviewDocument(obj)}catch(error){showError('本地标注已拒绝：'+safeText(error&&error.message))}}
function ensureContextCopy(item,row){if(row.revised_boundary_mode===null){row.revised_boundary_after_segment_indices=editableBoundaries(item);row.revised_boundary_mode='context_copy'}}
function setChoice(choice){const item=currentCase();if(!item)return;const row=reviewFor(item);if(choice==='C')ensureContextCopy(item,row);row.choice=choice;row.timestamp=new Date().toISOString();saveReview();render()}
function currentList(){const filter=$('caseFilter').value;return cases.filter(item=>filter==='all'||(filter==='priority_adjacent_combined_lt9'?(item.conflict_pairs||[]).some(pair=>pair.relation==='adjacent'&&!pair.combined_member_gte9):(filter==='unreviewed'?reviewFor(item).choice===null:(filter==='both'?new Set(item.issue_kinds).size>1:item.issue_kinds.includes(filter))))) }
function currentCase(){const list=currentList();if(!list.length)return null;casePosition=Math.max(0,Math.min(casePosition,list.length-1));return list[casePosition]}
function populateFilter(){const select=$('caseFilter');select.replaceChildren();for(const [value,label] of [['all','全部冲突'],['priority_adjacent_combined_lt9','优先：相邻且合并<9（28 pair / 26 case）'],['unreviewed','仅看未复核'],['center_dd_gg_overlap','DD/GG重叠'],['center_segment_count_gte_9','中枢≥9段'],['both','双冲突']]){const option=document.createElement('option');option.value=value;option.textContent=label;select.append(option)}}
function updateProgress(){const reviewed=reviewCases.filter(row=>row.choice!==null).length;$('progress').textContent=`已复核 ${reviewed}/${cases.length} · 未复核 ${cases.length-reviewed}`}
function updateLabelCount(priceCount,segCount){const priceNode=$('priceLabelCount'),segNode=$('segLabelCount');priceNode.textContent=$('prices').checked?`价格标签 ${priceCount}`:'价格标签已关闭';segNode.textContent=$('segIds').checked?`序号标签 ${segCount}`:'序号标签已关闭';priceNode.classList.toggle('error',$('prices').checked&&priceCount===0);segNode.classList.toggle('error',$('segIds').checked&&segCount===0);$('labelCount').textContent=`总标签 ${priceCount+segCount}`}
function draw(){
  const item=currentCase();if(!item)return;const viewport=$('viewport'),svg=$('chart'),rows=item.segments||[],start=item.context_range[0],end=item.context_range[1],mainStart=item.main_range[0],mainEnd=item.main_range[1],x0=64,width=Math.max(viewport.clientWidth-12,Math.round((end-start+1)*zoomPx+120)),height=Math.max(430,viewport.clientHeight||560);svg.setAttribute('width',width);svg.setAttribute('height',height);svg.style.width=width+'px';svg.style.height=height+'px';svg.replaceChildren();const allPrices=rows.flatMap(row=>[row.p1,row.p2,row.low,row.high]).filter(value=>typeof value==='number'&&Number.isFinite(value));let lo=Math.min(...allPrices),hi=Math.max(...allPrices);if(!Number.isFinite(lo)||!Number.isFinite(hi)){lo=0;hi=1}const pad=(hi-lo)*.08||1;lo-=pad;hi+=pad;const top=34,bottom=70,x=index=>x0+(index-start)*zoomPx,y=price=>top+(hi-price)/(hi-lo)*(height-top-bottom),rowMap=new Map(rows.map(row=>[row.global_idx,row]));
  svg.append(svgEl('rect',{x:x(mainStart),y:top,width:Math.max(1,x(mainEnd+1)-x(mainStart)),height:height-top-bottom,fill:'#14314a',opacity:.32}));
  for(const row of rows){const index=row.global_idx;svg.append(svgEl('line',{x1:x(index),y1:y(row.p1),x2:x(index+1),y2:y(row.p2),stroke:index>=mainStart&&index<=mainEnd?'#8aa5bb':'#455e72','stroke-width':index>=mainStart&&index<=mainEnd?2.3:1.3,opacity:index>=mainStart&&index<=mainEnd?1:.58}))}
  const centers=new Map((item.centers||[]).map(center=>[center.center_id,center]));
  for(const center of item.centers||[]){const centerX1=x(center.start_seg_idx),centerX2=x(center.end_seg_idx+1);svg.append(svgEl('line',{x1:centerX1,y1:y(center.dd),x2:centerX2,y2:y(center.dd),stroke:'#68e8f9','stroke-width':1.7,'stroke-dasharray':'6 3'}));svg.append(svgEl('line',{x1:centerX1,y1:y(center.gg),x2:centerX2,y2:y(center.gg),stroke:'#68e8f9','stroke-width':1.7,'stroke-dasharray':'6 3'}));for(const index of center.member_global_indices||[]){const row=rowMap.get(index);if(row)svg.append(svgEl('line',{x1:x(index),y1:y(row.p1),x2:x(index+1),y2:y(row.p2),stroke:'#68e8f9','stroke-width':4,opacity:.85}))}for(const index of center.connector_global_indices||[]){const row=rowMap.get(index);if(row)svg.append(svgEl('line',{x1:x(index),y1:y(row.p1),x2:x(index+1),y2:y(row.p2),stroke:'#f59e0b','stroke-width':4,'stroke-dasharray':'7 4',opacity:.9}))}for(const index of center.leave_global_indices||[]){const row=rowMap.get(index);if(row)svg.append(svgEl('line',{x1:x(index),y1:y(row.p1),x2:x(index+1),y2:y(row.p2),stroke:'#c084fc','stroke-width':4,'stroke-dasharray':'2 5',opacity:.9}))}}
  for(const issue of item.conflict_pairs||[]){const left=centers.get(issue.center_ids[0]),right=centers.get(issue.center_ids[1]);if(!left||!right)continue;const leftX=x(Math.min(left.start_seg_idx,right.start_seg_idx)),rightX=x(Math.max(left.end_seg_idx,right.end_seg_idx)+1),topY=y(issue.overlap_gg),bottomY=y(issue.overlap_dd),touch=Math.abs(issue.overlap_dd-issue.overlap_gg)<1e-9;if(touch){svg.append(svgEl('line',{x1:leftX,y1:topY,x2:rightX,y2:topY,stroke:'#fb7185','stroke-width':4}));svg.append(svgEl('circle',{cx:(leftX+rightX)/2,cy:topY,r:6,fill:'#fb7185',stroke:'#ffe4e8','stroke-width':1}))}else{svg.append(svgEl('rect',{x:leftX,y:Math.min(topY,bottomY),width:Math.max(2,rightX-leftX),height:Math.max(2,Math.abs(bottomY-topY)),fill:'#fb7185',opacity:.18,stroke:'#fb7185','stroke-dasharray':'4 3'}));svg.append(svgEl('line',{x1:leftX,y1:topY,x2:rightX,y2:topY,stroke:'#fb7185','stroke-width':1.8}));svg.append(svgEl('line',{x1:leftX,y1:bottomY,x2:rightX,y2:bottomY,stroke:'#fb7185','stroke-width':1.8}))}}
  for(const boundary of item.mechanical_boundaries||[]){const index=boundary.endpoint_global_idx;if(index>=start&&index<=end)svg.append(svgEl('line',{x1:x(index+1),y1:top,x2:x(index+1),y2:height-bottom,stroke:'#60a5fa','stroke-width':1.4,'stroke-dasharray':'5 5'}))}for(const boundary of item.manual_boundaries||[]){const index=boundary.boundary_after_global_idx;if(index>=start&&index<=end)svg.append(svgEl('line',{x1:x(index+1),y1:top,x2:x(index+1),y2:height-bottom,stroke:'#fbbf24','stroke-width':boundary.is_case_boundary?3:1.5,'stroke-dasharray':boundary.is_case_boundary?'':'3 4'}))}
  const row=reviewFor(item);for(const index of row.revised_boundary_after_segment_indices||[]){if(index>=start&&index<=end)svg.append(svgEl('line',{x1:x(index+1),y1:top,x2:x(index+1),y2:height-bottom,stroke:'#e9b5ff','stroke-width':3}))}
  const labels=svgEl('g',{id:'labels'}),segLabels=svgEl('g',{id:'seg-labels'}),priceLabels=svgEl('g',{id:'price-labels'}),mainRows=rows.filter(value=>value.global_idx>=mainStart&&value.global_idx<=mainEnd);for(const center of item.centers||[])labels.append(svgEl('text',{x:x(center.start_seg_idx)+3,y:top+14+center.center_id*14,fill:'#8df4ff','font-size':11,'font-family':'Times New Roman'},`C${center.center_id} ${center.count}seg DD${center.dd.toFixed(2)} GG${center.gg.toFixed(2)}`));if($('segIds').checked)for(const value of mainRows)segLabels.append(svgEl('text',{x:x(value.global_idx+.5),y:height-20,fill:'#e5f1fb','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},value.global_idx));if($('prices').checked&&mainRows.length){const first=mainRows[0];priceLabels.append(svgEl('text',{x:x(first.global_idx),y:y(first.p1)-8,fill:'#ffe0a3','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},first.p1.toFixed(2)));for(const value of mainRows){const up=value.p2>=value.p1;priceLabels.append(svgEl('text',{x:x(value.global_idx+1),y:y(value.p2)+(up?-8:16),fill:up?'#baf8d3':'#ffc7cf','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','font-weight':'600','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},value.p2.toFixed(2)))}}labels.append(segLabels);labels.append(priceLabels);svg.append(labels);updateLabelCount(priceLabels.childElementCount,segLabels.childElementCount);svg.onclick=event=>{if(moved||!$('cMode').checked)return;const box=svg.getBoundingClientRect(),index=Math.round((event.clientX-box.left-x0)/zoomPx+start-1),editable=item.editable_context_range||item.context_range;if(!strictInteger(index)||index<editable[0]||index>editable[1])return;const a=reviewFor(item);ensureContextCopy(item,a);const boundarySet=new Set(a.revised_boundary_after_segment_indices);boundarySet.has(index)?boundarySet.delete(index):boundarySet.add(index);a.revised_boundary_after_segment_indices=[...boundarySet].sort((left,right)=>left-right);a.choice='C';a.timestamp=new Date().toISOString();saveReview();render()}
}
function addSummaryLine(parent,label,text,number=false){const line=document.createElement('div'),title=document.createElement('b'),value=document.createElement('span');title.textContent=label+' ';value.textContent=text;if(number)value.className='num';line.append(title,value);parent.append(line)}
function updateSummary(){const item=currentCase();if(!item)return;const box=$('summary');box.replaceChildren();addSummaryLine(box,'人工范围',`${item.main_range[0]}–${item.main_range[1]}（${item.manual.segment_count}段）`,true);addSummaryLine(box,'冲突',item.issue_kinds.join(' + '));const heading=document.createElement('b');heading.textContent='冻结中枢几何';box.append(heading);for(const center of item.centers||[])addSummaryLine(box,`C${center.center_id}`,`${center.start_seg_idx}–${center.end_seg_idx} / ${center.count}段 / DD ${center.dd.toFixed(2)} GG ${center.gg.toFixed(2)}`,true);addSummaryLine(box,'case connector', (item.connector_global_indices||[]).join(', ')||'无',true);addSummaryLine(box,'case leave',(item.leave_global_indices||[]).join(', ')||'无',true);addSummaryLine(box,'机械角色来源',item.mechanical_display_roles.source);const pairHeading=document.createElement('b');pairHeading.textContent='冲突 pair 诊断（辅助，不作为生产合并判据）';box.append(pairHeading);for(const pair of item.conflict_pairs||[]){const merged=pair.combined_all_member_common_overlap==='empty'?'empty':`DD ${Number(pair.combined_all_member_common_overlap.dd).toFixed(2)} GG ${Number(pair.combined_all_member_common_overlap.gg).toFixed(2)}`;const touches=(pair.right_member_fixed_touch||[]).map(member=>`${member.global_idx}:ZD${member.touches_left_fixed_zd?'Y':'N'}/ZG${member.touches_left_fixed_zg?'Y':'N'}/band${member.touches_left_fixed_band?'Y':'N'}`).join(', ')||'无';const line=document.createElement('div');line.textContent=`C${pair.center_ids[0]}→C${pair.center_ids[1]} · ${pair.relation} · member gap ${pair.member_gap_count} [${(pair.gap_global_indices||[]).join(', ')||'无'}] · combined ${pair.combined_member_count} (${pair.combined_member_gte9?'>=9':'<9'}) · merged core ${merged} · fixed ZD/ZG ${Number(pair.left_fixed_zd).toFixed(2)}–${Number(pair.left_fixed_zg).toFixed(2)} = ${pair.fixed_zd_zg_relation} · right member touch ${pair.right_member_fixed_touch_count}/${(pair.right_member_fixed_touch||[]).length} all=${pair.right_member_fixed_touch_all?'Y':'N'} [${touches}]`;box.append(line)}const note=document.createElement('div');note.className='hint';note.textContent='merged core empty只排除全部成员共同相交的简单合并，不证明不能固定核心延伸；该字段 auxiliary_not_production_merge_rule=true，仅作辅助诊断。';box.append(note);const line=document.createElement('div');line.textContent=(item.mechanical_boundaries||[]).map(value=>`${value.endpoint_global_idx} · ${value.source_layer||'无source_layer'}`).join('；')||'无机械边界落在当前上下文';box.append(line)}
function updateCasebar(){const item=currentCase();if(!item)return;const list=currentList();const suffix=$('caseFilter').value==='priority_adjacent_combined_lt9'?` · 优先 ${data.stats.adjacent_combined_lt9_pair_count} pair / ${data.stats.adjacent_combined_lt9_case_count} case` :'';$('casebar').textContent=`第 ${casePosition+1}/${list.length} 例 · ${item.case_id} · 主范围 ${item.main_range[0]}–${item.main_range[1]}（${item.manual.segment_count}段） · ${item.issue_kinds.join(' + ')}${suffix}`}
function updateAnnotation(){const item=currentCase();if(!item)return;const row=reviewFor(item);$('note').value=row.note||'';document.querySelectorAll('[data-verdict]').forEach(button=>button.classList.toggle('active',button.dataset.verdict===row.choice));$('annotationStatus').textContent=`${item.case_id} · 结论 ${row.choice||'未复核'} · 修订边界 ${(row.revised_boundary_after_segment_indices||[]).join(', ')||'无'} · 模式 ${row.revised_boundary_mode||'无'}`}
function showEmptyState(){ $('casebar').textContent='当前筛选没有可显示的案例';$('summary').textContent='当前筛选为空：没有未复核 case。切换筛选后继续。';$('annotationStatus').textContent='当前筛选为空';$('note').value='';document.querySelectorAll('[data-verdict]').forEach(button=>button.classList.remove('active'));$('chart').replaceChildren();$('chart').setAttribute('width','0');updateLabelCount(0,0)}
function render(){if(!currentCase()){showEmptyState();updateProgress();return}updateCasebar();updateSummary();updateAnnotation();updateProgress();draw()}
function move(delta){const list=currentList();if(!list.length)return;casePosition=(casePosition+delta+list.length)%list.length;render()}
function setCase(item){const list=currentList(),index=list.findIndex(value=>value.case_id===item.case_id);casePosition=index<0?0:index;render()}
function fit(){const item=currentCase();if(!item)return;const usable=Math.max(120,$('viewport').clientWidth-100);zoomPx=Math.max(8,Math.min(90,usable/Math.max(1,item.context_range[1]-item.context_range[0]+1)));$('zoom').value=Math.round(zoomPx);$('viewport').scrollLeft=0;draw()}
function exportReview(){const result=reviewDocument();const blob=new Blob([JSON.stringify(result,null,2)],{type:'application/json;charset=utf-8'}),url=URL.createObjectURL(blob),anchor=document.createElement('a');anchor.href=url;anchor.download='xauusd_l0_center_conflict_manual_review.json';anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
async function importReview(file){try{const obj=validateReviewObject(JSON.parse(await file.text()));applyReviewDocument(obj);saveReview();render()}catch(error){showError('导入失败，文件整体拒绝：'+safeText(error&&error.message))}}
populateFilter();loadReview();$('caseFilter').addEventListener('change',()=>{casePosition=0;render()});$('prevCase').addEventListener('click',()=>move(-1));$('nextCase').addEventListener('click',()=>move(1));$('caseJump').addEventListener('keydown',event=>{if(event.key==='Enter')$('jumpCase').click()});$('jumpCase').addEventListener('click',()=>{const query=$('caseJump').value.trim(),target=cases.find(item=>item.case_id===query||String(item.manual.manual_segment_id)===query||`${item.main_range[0]}-${item.main_range[1]}`===query);if(target)setCase(target);else $('casebar').textContent='未找到该 case id 或范围'});$('zoom').addEventListener('input',event=>{zoomPx=event.target.valueAsNumber;draw()});$('zoomIn').addEventListener('click',()=>{zoomPx=Math.min(90,zoomPx+3);$('zoom').value=Math.round(zoomPx);draw()});$('zoomOut').addEventListener('click',()=>{zoomPx=Math.max(8,zoomPx-3);$('zoom').value=Math.round(zoomPx);draw()});$('fit').addEventListener('click',fit);for(const id of ['prices','segIds']){ $(id).addEventListener('input',draw);$(id).addEventListener('change',draw)}document.querySelectorAll('[data-verdict]').forEach(button=>button.addEventListener('click',()=>setChoice(button.dataset.verdict)));$('note').addEventListener('input',()=>{const row=reviewFor(currentCase());row.note=$('note').value.slice(0,4000);row.timestamp=new Date().toISOString();saveReview();updateAnnotation()});$('exportReview').addEventListener('click',exportReview);$('importReview').addEventListener('change',event=>{const file=event.target.files&&event.target.files[0];if(file)importReview(file);event.target.value=''});const viewport=$('viewport');viewport.addEventListener('mousedown',event=>{dragging=true;moved=false;dragX=event.clientX;scrollStart=viewport.scrollLeft;viewport.classList.add('dragging')});window.addEventListener('mousemove',event=>{if(!dragging)return;const delta=event.clientX-dragX;if(Math.abs(delta)>3)moved=true;viewport.scrollLeft=scrollStart-delta});window.addEventListener('mouseup',()=>{dragging=false;viewport.classList.remove('dragging')});viewport.addEventListener('wheel',event=>{if(event.shiftKey){viewport.scrollLeft+=event.deltaY;event.preventDefault();return}event.preventDefault();const old=zoomPx,mouse=event.clientX-viewport.getBoundingClientRect().left,anchor=(viewport.scrollLeft+mouse)/old;zoomPx=Math.max(8,Math.min(90,zoomPx*(event.deltaY<0?1.14:.88)));$('zoom').value=Math.round(zoomPx);draw();viewport.scrollLeft=anchor*zoomPx-mouse});window.addEventListener('resize',()=>draw());render();
</script>'''


def _render(payload: Mapping[str, Any]) -> str:
    embedded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    embedded = embedded.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    rendered = HTML_TEMPLATE.replace("__REVIEW_DATA__", embedded)
    legacy_start = rendered.index("<script>\nconst data=")
    legacy_end = rendered.index("</script>", legacy_start) + len("</script>")
    return rendered[:legacy_start] + NEW_SCRIPT + rendered[legacy_end:]


def main() -> int:
    payload = _build_payload()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(_render(payload), encoding="utf-8")
    print(f"wrote {OUTPUT}")
    print(f"cases={payload['stats']['case_count']} effective={payload['stats']['manual_effective_count']} hard_conflict={payload['stats']['hard_conflict_count']}")
    print(f"issues={payload['stats']['issue_counts']} both={payload['stats']['both_issue_case_count']}")
    print(f"bytes={OUTPUT.stat().st_size} fingerprint={payload['storage_fingerprint']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
