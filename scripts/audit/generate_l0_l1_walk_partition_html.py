"""Generate a self-contained L0 -> L1 walk-partition review page.

This is a review artifact, not a second classifier.  The source of truth is
the current recursive L0 classifier and its read-only final-walk audit.  The
HTML generator only normalizes provenance for display and adds assertions that
the formal projection did not bypass the current L0 -> L1 contract.
"""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import datetime
import os
from pathlib import Path
from typing import Any, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "delivery" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chan_recursive_engine.pipeline.final_walk_audit import (  # noqa: E402
    audit_final_same_level_walks,
    formal_structure_issue_types,
)
from chan_recursive_engine.pipeline.same_level_recursive import (  # noqa: E402
    classify_same_level_recursive,
)


INPUT_PATH = Path(os.environ.get("MT5_FILES_DIR") or ROOT / "artifacts" / "mt5_sync_v24" / "XAUUSD_KL_TYPE_K_1M") / "XAUUSD_KL_TYPE_K_1M_L0.json"
OUTPUT_PATH = ROOT / "output" / "l0_l1_review_current_rules" / "xauusd500_L0_to_L1_partition_20260828.html"
SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
LIMIT = 500
EPSILON = 1e-9


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _direction(row: Mapping[str, Any]) -> str:
    token = str(row.get("direction") or row.get("dir") or "").strip().lower()
    if token in {"up", "down"}:
        return token
    return "up" if _float(row.get("p2")) >= _float(row.get("p1")) else "down"


def _low(row: Mapping[str, Any]) -> float:
    value = row.get("low")
    return _float(value) if value is not None else min(_float(row.get("p1")), _float(row.get("p2")))


def _high(row: Mapping[str, Any]) -> float:
    value = row.get("high")
    return _float(value) if value is not None else max(_float(row.get("p1")), _float(row.get("p2")))


def _source_index(row: Mapping[str, Any], fallback: int) -> int:
    value = row.get("idx")
    if value is not None:
        try:
            return int(value)
        except (TypeError, ValueError):
            pass
    match = re.search(r"(\d+)$", str(row.get("name") or ""))
    if match:
        return int(match.group(1))
    return int(fallback)


def _root_indices(row: Mapping[str, Any]) -> list[int]:
    values = row.get("source_root_l0_segment_indices") or row.get("source_l0_segment_indices") or []
    result: list[int] = []
    for value in values:
        try:
            result.append(int(value))
        except (TypeError, ValueError):
            continue
    if not result and row.get("idx") is not None:
        result.append(int(row["idx"]))
    return result


def _compact_ranges(values: Sequence[int]) -> str:
    ordered = sorted(set(int(value) for value in values))
    if not ordered:
        return "—"
    ranges: list[str] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value == previous + 1:
            previous = value
            continue
        ranges.append(str(start) if start == previous else f"{start}–{previous}")
        start = previous = value
    ranges.append(str(start) if start == previous else f"{start}–{previous}")
    return ", ".join(ranges)


def _json_number(value: Any) -> float | int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return int(number) if number.is_integer() else number


def _prepare_input() -> tuple[list[dict[str, Any]], list[int], int]:
    if not INPUT_PATH.exists():
        raise FileNotFoundError(f"missing source L0: {INPUT_PATH}")
    raw = json.loads(INPUT_PATH.read_text(encoding="utf-8-sig"))
    source_rows = raw.get("segments") if isinstance(raw, Mapping) else None
    if not isinstance(source_rows, list):
        raise ValueError("source JSON does not contain a segments list")
    if len(source_rows) < LIMIT:
        raise ValueError(f"source L0 contains {len(source_rows)} segments; need {LIMIT}")
    all_rows: list[dict[str, Any]] = []
    for position, source in enumerate(source_rows, start=1):
        if not isinstance(source, Mapping):
            raise ValueError(f"source segment {position} is not an object")
        row = dict(source)
        # The recursive classifier canonicalizes these to level-local indices
        # while retaining this value as root-L0 provenance.
        row["idx"] = _source_index(source, position)
        all_rows.append(row)
    global_indices = [int(row["idx"]) for row in all_rows]
    if len(set(global_indices)) != len(global_indices):
        raise AssertionError("source L0 global indices are not unique")
    selected_global_indices = global_indices[-LIMIT:]
    return all_rows, selected_global_indices, len(source_rows)


def _global_indices_for_local(
    local_indices: Sequence[int],
    segment_by_local: Mapping[int, Mapping[str, Any]],
) -> list[int]:
    result: list[int] = []
    for local_idx in local_indices:
        row = segment_by_local.get(int(local_idx))
        if row is None:
            continue
        result.extend(_root_indices(row))
    return sorted(set(result))


def _assert_continuous_odd(local_indices: Sequence[int], *, label: str) -> None:
    values = [int(value) for value in local_indices]
    if not values:
        raise AssertionError(f"{label}: no segment indices")
    if values != list(range(values[0], values[-1] + 1)):
        raise AssertionError(f"{label}: non-contiguous segment indices {values}")
    if len(values) < 3 or len(values) % 2 == 0:
        raise AssertionError(f"{label}: expected continuous odd segment count >=3, got {len(values)}")


def _center_views(
    audit_row: Mapping[str, Any],
    unit: Mapping[str, Any],
    segment_by_local: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], set[int], set[int], set[int]]:
    unit_indices = {
        int(value)
        for value in unit.get("segment_indices") or []
        if int(value) in segment_by_local
    }
    raw_centers = sorted(
        [dict(center) for center in audit_row.get("centers") or []],
        key=lambda center: min((int(value) for value in center.get("segment_indices") or []), default=10**12),
    )
    member_union: set[int] = set()
    raw_connectors: set[int] = set()
    raw_leaves: set[int] = set()
    center_views: list[dict[str, Any]] = []
    for position, center in enumerate(raw_centers):
        raw_member_indices = {
            int(value)
            for value in center.get("segment_indices") or []
            if int(value) in unit_indices and int(value) in segment_by_local
        }
        explicit_connector_values = center.get("connector_segment_indices") or []
        if not isinstance(explicit_connector_values, (list, tuple, set)):
            explicit_connector_values = [explicit_connector_values]
        explicit_leave_values: list[Any] = []
        for field in ("leave_seg_idx", "leave_segment_indices"):
            values = center.get(field)
            if isinstance(values, (list, tuple, set)):
                explicit_leave_values.extend(values)
            elif values is not None:
                explicit_leave_values.append(values)
        raw_connector_indices = {
            int(value)
            for value in explicit_connector_values
            if value is not None and int(value) in unit_indices
        }
        raw_leave_indices = {
            int(value)
            for value in explicit_leave_values
            if value is not None and int(value) in unit_indices
        }
        if raw_member_indices & raw_connector_indices:
            raise AssertionError(
                f"unit {unit.get('final_unit_id')}: raw connector intersects raw center members "
                f"{sorted(raw_member_indices & raw_connector_indices)}"
            )
        if raw_member_indices & raw_leave_indices:
            raise AssertionError(
                f"unit {unit.get('final_unit_id')}: raw leave intersects raw center members "
                f"{sorted(raw_member_indices & raw_leave_indices)}"
            )
        if raw_connector_indices & raw_leave_indices:
            raise AssertionError(
                f"unit {unit.get('final_unit_id')}: raw connector/leave overlap "
                f"{sorted(raw_connector_indices & raw_leave_indices)}"
            )
        member_indices = sorted(raw_member_indices)
        if not member_indices:
            raise AssertionError(
                f"unit {unit.get('final_unit_id')}: center {center.get('center_id')} has no explicit members"
            )
        member_union.update(member_indices)
        raw_leaves.update(raw_leave_indices)
        raw_connectors.update(raw_connector_indices)

        member_rows = [segment_by_local[index] for index in member_indices]
        expected_dd = min(_low(row) for row in member_rows)
        expected_gg = max(_high(row) for row in member_rows)
        supplied_dd = _float(center.get("dd"), expected_dd)
        supplied_gg = _float(center.get("gg"), expected_gg)
        if abs(expected_dd - supplied_dd) > EPSILON or abs(expected_gg - supplied_gg) > EPSILON:
            raise AssertionError(
                f"unit {unit.get('final_unit_id')}: center {center.get('center_id')} DD/GG "
                f"{supplied_dd}/{supplied_gg} != explicit-member extremes {expected_dd}/{expected_gg}"
            )
        member_global = _global_indices_for_local(member_indices, segment_by_local)
        center_views.append(
            {
                "center_id": int(center.get("center_id", position)),
                "member_local_indices": member_indices,
                "member_global_indices": member_global,
                "member_range": _compact_ranges(member_global),
                "dd": expected_dd,
                "gg": expected_gg,
                "zd": _float(center.get("zd")),
                "zg": _float(center.get("zg")),
                "leave_local_indices": [],
                "leave_global_indices": [],
            }
        )

    # Raw display metadata must already be disjoint from explicit center
    # members.  Do this check before any set subtraction; silently dropping a
    # collision would make the visual audit disagree with the center facts.
    raw_connector_indices = raw_connectors & member_union
    if raw_connector_indices:
        raise AssertionError(
            f"unit {unit.get('final_unit_id')}: raw connector intersects center members "
            f"{sorted(raw_connector_indices)}"
        )
    raw_leave_indices = raw_leaves & member_union
    if raw_leave_indices:
        raise AssertionError(
            f"unit {unit.get('final_unit_id')}: raw leave intersects center members "
            f"{sorted(raw_leave_indices)}"
        )
    if raw_leaves & raw_connectors:
        raise AssertionError(
            f"unit {unit.get('final_unit_id')}: raw connector/leave overlap "
            f"{sorted(raw_leaves & raw_connectors)}"
        )

    # A leave is the first non-overlapping segment after a center.  The next
    # center may legitimately begin on that same segment; the audit normalizer
    # reclassifies that boundary as a next-center member before this point.
    leave_indices = set(raw_leaves)
    connector_indices: set[int] = set(raw_connectors)
    for left, right in zip(center_views, center_views[1:]):
        left_end = max(left["member_local_indices"])
        right_start = min(right["member_local_indices"])
        connector_indices.update(
            index
            for index in range(left_end + 1, right_start)
            if index in unit_indices
        )
    connector_indices -= member_union
    connector_indices -= leave_indices

    if connector_indices & member_union:
        raise AssertionError(f"unit {unit.get('final_unit_id')}: connector intersects center members")
    if leave_indices & member_union:
        raise AssertionError(f"unit {unit.get('final_unit_id')}: leave intersects center members")

    for view in center_views:
        local_members = set(view["member_local_indices"])
        # Attach only disjoint leaves to the nearest preceding center.  This is
        # presentation metadata; it is never included in DD/GG.
        owned = sorted(value for value in leave_indices if value > max(local_members))
        if center_views.index(view) + 1 < len(center_views):
            next_start = min(center_views[center_views.index(view) + 1]["member_local_indices"])
            owned = [value for value in owned if value < next_start]
        else:
            owned = [value for value in owned if value in unit_indices]
        view["leave_local_indices"] = owned
        view["leave_global_indices"] = _global_indices_for_local(owned, segment_by_local)

    return center_views, member_union, connector_indices, leave_indices


def _unit_status(
    unit: Mapping[str, Any],
    audit_row: Mapping[str, Any] | None,
    formal_ids: set[int],
) -> tuple[str, str, bool, str]:
    unit_id = int(unit.get("final_unit_id", -1))
    projects_to_formal_l1 = unit_id in formal_ids
    audit_status = str(audit_row.get("status") or "not_audited") if audit_row else "not_audited"
    if bool(unit.get("recursive_projection_blocked")):
        reason = str(unit.get("recursive_projection_block_reason") or "recursive_projection_blocked")
        issues = ", ".join(str(item) for item in unit.get("recursive_projection_block_issue_types") or [])
        return "blocked", f"{reason}{f': {issues}' if issues else ''}", projects_to_formal_l1, audit_status
    if str(unit.get("unit_type") or "") == "boundary_pending":
        return "pending", str(unit.get("boundary_pending_reason") or "boundary_pending"), projects_to_formal_l1, audit_status
    if str(unit.get("unit_type") or "") == "historical_prefix_residual":
        return "excluded", str(unit.get("historical_prefix_original_boundary_pending_reason") or "historical_prefix_residual"), projects_to_formal_l1, audit_status
    if projects_to_formal_l1:
        return "formal", "confirmed_unblocked", projects_to_formal_l1, audit_status
    if audit_status == "fail":
        issues = ", ".join(str(item) for item in audit_row.get("issue_types") or [])
        return "audit-fail", issues or "final_walk_audit_fail", projects_to_formal_l1, audit_status
    if str(unit.get("unit_type") or "") == "walk":
        return "diagnostic", "not_in_formal_next_segments", projects_to_formal_l1, audit_status
    return "pending", str(unit.get("unit_type") or "pending"), projects_to_formal_l1, audit_status


def _build_review_payload() -> dict[str, Any]:
    all_input, selected_global_indices, full_count = _prepare_input()
    selected_global_set = set(selected_global_indices)
    view_global_start = min(selected_global_indices)
    view_global_end = max(selected_global_indices)
    report = classify_same_level_recursive(all_input, symbol=SYMBOL, max_level=1)
    levels = report.get("levels") or []
    if not levels:
        raise ValueError("recursive classifier did not materialize L0")
    level = levels[0]
    payload = level.get("payload") or {}
    final_units = [dict(row) for row in payload.get("final_units") or [] if isinstance(row, Mapping)]
    next_segments = [dict(row) for row in (level.get("next_segments") or payload.get("next_segments") or []) if isinstance(row, Mapping)]
    formal_next_segments = [
        dict(row)
        for row in (level.get("formal_next_segments") or payload.get("formal_next_segments") or [])
        if isinstance(row, Mapping)
    ]
    audit = audit_final_same_level_walks(payload)
    audit_rows = {
        int(row["final_unit_id"]): dict(row)
        for row in audit.get("unit_audits") or []
        if isinstance(row, Mapping) and row.get("final_unit_id") is not None
    }

    if len(payload.get("segments") or []) != full_count:
        raise AssertionError(
            f"canonical L0 segment count is {len(payload.get('segments') or [])}, "
            f"expected full history {full_count}"
        )

    # The public L0 payload intentionally strips private root-provenance keys.
    # Reattach the original MT5 global index only to this display copy.  The
    # classifier and audit both ran once over the full history above.
    source_global_by_local = {
        local_idx: int(row["idx"])
        for local_idx, row in enumerate(all_input, start=1)
    }
    segment_by_local: dict[int, dict[str, Any]] = {}
    for row in payload.get("segments") or []:
        if not isinstance(row, Mapping) or row.get("idx") is None:
            continue
        local_idx = int(row["idx"])
        display_row = dict(row)
        if local_idx in source_global_by_local:
            display_row["source_root_l0_segment_indices"] = [source_global_by_local[local_idx]]
        segment_by_local[local_idx] = display_row
    if len(segment_by_local) != full_count:
        raise AssertionError(
            f"canonical L0 segment count is {len(segment_by_local)}, expected {full_count}"
        )

    formal_ids: set[int] = set()
    for row in formal_next_segments:
        if row.get("source_final_unit_id") is None:
            raise AssertionError("formal L1 row has no source_final_unit_id")
        source_id = int(row["source_final_unit_id"])
        if source_id in formal_ids:
            raise AssertionError(f"formal L1 has duplicate source unit {source_id}")
        formal_ids.add(source_id)
    unit_by_id = {
        int(unit["final_unit_id"]): unit
        for unit in final_units
        if unit.get("final_unit_id") is not None
    }
    blocked_ids = {
        int(unit["final_unit_id"])
        for unit in final_units
        if bool(unit.get("recursive_projection_blocked")) and unit.get("final_unit_id") is not None
    }
    if blocked_ids & formal_ids:
        raise AssertionError(f"blocked units entered formal L1: {sorted(blocked_ids & formal_ids)}")

    # Unblocked walks must be legal continuous odd candidates.  A blocked
    # diagnostic walk may retain the invalid source shape that caused the
    # block; it is displayed for review but can never enter formal L1.
    for unit in final_units:
        if str(unit.get("unit_type") or "") != "walk":
            continue
        indices = [int(value) for value in unit.get("segment_indices") or []]
        try:
            _assert_continuous_odd(indices, label=f"final unit {unit.get('final_unit_id')}")
        except AssertionError:
            if bool(unit.get("recursive_projection_blocked")):
                continue
            raise
        unit_id = int(unit.get("final_unit_id", -1))
        audit_row = audit_rows.get(unit_id)
        if audit_row is None:
            raise AssertionError(f"walk {unit_id} has no final audit row")
        audit_structure_issues = formal_structure_issue_types(
            {"structure_violations": audit_row.get("structure_violations") or []}
        )
        if audit_structure_issues and not bool(unit.get("recursive_projection_blocked")):
            raise AssertionError(
                f"structurally invalid walk {unit_id} was not blocked before formal projection: "
                f"{audit_structure_issues}"
            )

    center_data_by_unit: dict[
        int, tuple[list[dict[str, Any]], set[int], set[int], set[int]]
    ] = {}
    for unit in final_units:
        if str(unit.get("unit_type") or "") != "walk":
            continue
        unit_id = int(unit.get("final_unit_id", -1))
        center_data_by_unit[unit_id] = _center_views(
            audit_rows[unit_id], unit, segment_by_local
        )

    def _assert_formal_center_contract(
        source: Mapping[str, Any],
        audit_row: Mapping[str, Any],
        center_views: Sequence[Mapping[str, Any]],
    ) -> None:
        structure_issues = formal_structure_issue_types(
            {"structure_violations": audit_row.get("structure_violations") or []}
        )
        if structure_issues:
            raise AssertionError(
                f"formal L1 source {source.get('final_unit_id')} has structural audit failures: "
                f"{structure_issues}"
            )
        for center in audit_row.get("centers") or []:
            center_count = int(
                center.get("segment_count") or len(center.get("segment_indices") or [])
            )
            if center_count >= 9:
                raise AssertionError(
                    f"formal L1 source {source.get('final_unit_id')} has center with "
                    f"{center_count} members"
                )
        for left_pos, left in enumerate(center_views):
            for right in center_views[left_pos + 1 :]:
                # Inclusive overlap: DD/GG boundary contact is also illegal.
                if max(float(left["dd"]), float(right["dd"])) <= min(
                    float(left["gg"]), float(right["gg"])
                ) + EPSILON:
                    raise AssertionError(
                        f"formal L1 source {source.get('final_unit_id')} has member "
                        f"DD/GG overlap/contact between C{left.get('center_id')} "
                        f"and C{right.get('center_id')}"
                    )

    # Formal rows must point to a confirmed, unblocked source walk and retain
    # the source walk's continuous odd L0 sequence.
    for row in formal_next_segments:
        source_id = int(row["source_final_unit_id"])
        source = unit_by_id.get(source_id)
        if source is None:
            raise AssertionError(f"formal L1 source unit {source_id} is missing")
        if bool(source.get("recursive_projection_blocked")):
            raise AssertionError(f"formal L1 source unit {source_id} is blocked")
        if str(source.get("unit_type") or "") != "walk":
            raise AssertionError(f"formal L1 source unit {source_id} is not a walk")
        _assert_continuous_odd(
            [int(value) for value in source.get("segment_indices") or []],
            label=f"formal L1 source unit {source_id}",
        )
        if row.get("is_sure") is False:
            raise AssertionError(f"formal L1 row {row.get('name') or row.get('idx')} is not confirmed")
        audit_row = audit_rows.get(source_id)
        if audit_row is None:
            raise AssertionError(f"formal L1 source unit {source_id} has no audit row")
        _assert_formal_center_contract(
            source,
            audit_row,
            center_data_by_unit[source_id][0],
        )

    l0_rows_all: list[dict[str, Any]] = []
    for local_idx in sorted(segment_by_local):
        row = segment_by_local[local_idx]
        roots = _root_indices(row)
        if not roots:
            raise AssertionError(f"L0 local segment {local_idx} has no global root index")
        l0_rows_all.append(
            {
                "local_idx": local_idx,
                "global_idx": min(roots),
                "t1": str(row.get("t1") or ""),
                "t2": str(row.get("t2") or ""),
                "p1": _float(row.get("p1")),
                "p2": _float(row.get("p2")),
                "low": _low(row),
                "high": _high(row),
                "direction": _direction(row),
                "is_sure": row.get("is_sure"),
            }
        )
    l0_rows = [
        row for row in l0_rows_all if int(row["global_idx"]) in selected_global_set
    ]
    if len(l0_rows) != LIMIT:
        raise AssertionError(
            f"selected L0 view contains {len(l0_rows)} segments, expected {LIMIT}"
        )
    full_data_start_time = str(l0_rows_all[0]["t1"] or "—")
    full_data_end_time = str(l0_rows_all[-1]["t2"] or "—")
    view_data_start_time = str(l0_rows[0]["t1"] or "—")
    view_data_end_time = str(l0_rows[-1]["t2"] or "—")

    full_center_count = full_connector_count = full_leave_count = 0
    unit_views_all: list[dict[str, Any]] = []
    for unit in sorted(final_units, key=lambda row: (int(row.get("start_seg_idx", 0)), int(row.get("end_seg_idx", 0)))):
        unit_id = int(unit.get("final_unit_id", -1))
        local_indices = [int(value) for value in unit.get("segment_indices") or []]
        global_indices = _global_indices_for_local(local_indices, segment_by_local)
        audit_row = audit_rows.get(unit_id)
        status, status_reason, projects_to_formal_l1, audit_status = _unit_status(
            unit, audit_row, formal_ids
        )
        center_views, _, connector_indices, leave_indices = center_data_by_unit.get(
            unit_id,
            ([], set(), set(), set()),
        )
        full_center_count += len(center_views)
        full_connector_count += len(connector_indices)
        full_leave_count += len(leave_indices)
        center_member_global = sorted(
            {
                global_idx
                for center in center_views
                for global_idx in center["member_global_indices"]
            }
        )
        unit_views_all.append(
            {
                "final_unit_id": unit_id,
                "label": str(unit.get("label") or f"U{unit_id}"),
                "unit_type": str(unit.get("unit_type") or ""),
                "source_layer": str(unit.get("source_layer") or ""),
                "local_start": min(local_indices) if local_indices else None,
                "local_end": max(local_indices) if local_indices else None,
                "global_start": min(global_indices) if global_indices else None,
                "global_end": max(global_indices) if global_indices else None,
                "global_indices": global_indices,
                "segment_count": int(unit.get("segment_count") or len(local_indices)),
                "direction": _direction(unit),
                "start_price": _float(unit.get("start_price"), _float(segment_by_local.get(local_indices[0], {}).get("p1")) if local_indices else 0.0),
                "end_price": _float(unit.get("end_price"), _float(segment_by_local.get(local_indices[-1], {}).get("p2")) if local_indices else 0.0),
                "status": status,
                "status_reason": status_reason,
                "projects_to_formal_l1": bool(projects_to_formal_l1),
                "audit_status": audit_status,
                "audit_issue_types": [str(item) for item in (audit_row or {}).get("issue_types") or []],
                "center_count": len(center_views),
                "center_member_global_indices": center_member_global,
                "center_member_range": _compact_ranges(center_member_global),
                "centers": center_views,
                "connector_local_indices": sorted(connector_indices),
                "connector_global_indices": _global_indices_for_local(sorted(connector_indices), segment_by_local),
                "leave_local_indices": sorted(leave_indices),
                "leave_global_indices": _global_indices_for_local(sorted(leave_indices), segment_by_local),
                "connector_range": _compact_ranges(_global_indices_for_local(sorted(connector_indices), segment_by_local)),
                "leave_range": _compact_ranges(_global_indices_for_local(sorted(leave_indices), segment_by_local)),
                "block_reason": str(unit.get("recursive_projection_block_reason") or "")
                or (status_reason if status in {"blocked", "pending", "audit-fail"} else ""),
                "view_intersects": bool(set(global_indices) & selected_global_set),
                "boundary_context": bool(
                    global_indices and not set(global_indices).issubset(selected_global_set)
                ),
            }
        )

    def projection_view(row: Mapping[str, Any], *, formal: bool) -> dict[str, Any]:
        roots = _root_indices(row)
        local = [int(value) for value in row.get("source_level_local_indices") or []]
        source_id = row.get("source_final_unit_id")
        source_unit = unit_by_id.get(int(source_id)) if source_id is not None else None
        return {
            "idx": int(row.get("idx") or 0),
            "name": str(row.get("name") or ""),
            "global_start": min(roots) if roots else None,
            "global_end": max(roots) if roots else None,
            "global_indices": sorted(set(roots)),
            "local_indices": local,
            "p1": _float(row.get("p1")),
            "p2": _float(row.get("p2")),
            "high": _high(row),
            "low": _low(row),
            "direction": _direction(row),
            "is_sure": row.get("is_sure"),
            "confirmation_status": str(row.get("confirmation_status") or ""),
            "formal": formal,
            "source_final_unit_id": int(source_id) if source_id is not None else None,
            "source_final_unit_label": str(row.get("source_final_unit_label") or ""),
            "source_blocked": bool(source_unit and source_unit.get("recursive_projection_blocked")),
        }

    formal_views_all = [projection_view(row, formal=True) for row in formal_next_segments]
    next_views_all = [
        projection_view(
            row,
            formal=int(row.get("source_final_unit_id", -1)) in formal_ids,
        )
        for row in next_segments
    ]

    for row in formal_views_all:
        if row["source_blocked"]:
            raise AssertionError(f"formal view source {row['source_final_unit_id']} is blocked")

    def _visible(row: Mapping[str, Any]) -> bool:
        return bool(
            set(int(value) for value in row.get("global_indices") or [])
            & selected_global_set
        )

    unit_views = [row for row in unit_views_all if row.get("view_intersects")]
    formal_views = [row for row in formal_views_all if _visible(row)]
    next_views = [row for row in next_views_all if _visible(row)]

    audit_summary = {
        key: audit.get(key)
        for key in (
            "schema_version",
            "final_unit_count",
            "audited_walk_count",
            "pass_count",
            "fail_count",
            "pending_count",
            "excluded_count",
            "issue_counts",
            "center_shapes",
        )
    }
    global_range = [view_global_start, view_global_end]
    formal_source_audit_status = "pass" if all(
        not formal_structure_issue_types(
            {
                "structure_violations": audit_rows[
                    int(row["source_final_unit_id"])
                ].get("structure_violations")
                or []
            }
        )
        for row in formal_next_segments
        if row.get("source_final_unit_id") is not None
    ) else "fail"
    return {
        "schema_version": "l0_l1_walk_partition_review_v1",
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "source": {
            "filename": INPUT_PATH.name,
            "logical_source": "MT5 synced XAUUSD 1M L0 JSON",
            "full_l0_count": full_count,
            "selected_l0_count": len(l0_rows),
            "global_idx_range": global_range,
            "tail_window": "latest_500_view",
            "recomputation_scope": "full_history_batch_then_latest_500_view",
            "realtime": False,
            "full_data_start_time": full_data_start_time,
            "full_data_end_time": full_data_end_time,
            "view_data_start_time": view_data_start_time,
            "view_data_end_time": view_data_end_time,
        },
        "rules": {
            "walk_length": "continuous odd segment sequence with at least 3 segments; no fixed 3/5/7/9 whitelist",
            "upgrade_a": "any explicit internal center with at least 9 member segments is invalid",
            "upgrade_b": "any pair of centers whose full member-only [DD, GG] envelopes overlap, including boundary touch, is invalid",
            "dd_gg": "DD=min(low) and GG=max(high) over center.segment_indices only",
            "connectors": "segments between centers are visual connector segments and are excluded from DD/GG",
            "leave": "leave segments are visual metadata and are excluded from DD/GG",
            "projection": "only confirmed, unblocked same-level walks enter formal_next_segments and become formal L1 atoms",
            "pending": "pending or blocked diagnostics remain visible but do not enter formal L1",
            "audit": "formal L1 requires the structural hard audit; endpoint/direction audit findings are diagnostics and do not independently block projection",
            "view": "classify the full history first, then display the latest 500 global L0 segments; this is not realtime known-at-the-time data",
        },
        "stats": {
            "full_l0_count": full_count,
            "selected_l0_count": len(l0_rows),
            "final_unit_count": len(unit_views),
            "full_final_unit_count": len(unit_views_all),
            "walk_count": sum(view["unit_type"] == "walk" for view in unit_views),
            "formal_l1_count": len(formal_views),
            "full_formal_l1_count": len(formal_views_all),
            "next_projection_count": len(next_views),
            "blocked_count": sum(view["status"] == "blocked" for view in unit_views),
            "pending_count": sum(view["status"] == "pending" for view in unit_views),
            "audit_fail_count": sum(view["audit_status"] == "fail" for view in unit_views),
            "full_blocked_count": sum(view["status"] == "blocked" for view in unit_views_all),
            "full_pending_count": sum(view["status"] == "pending" for view in unit_views_all),
            "full_audit_fail_count": sum(view["audit_status"] == "fail" for view in unit_views_all),
            "center_count": sum(view["center_count"] for view in unit_views),
            "full_center_count": full_center_count,
            "connector_segment_count": sum(
                len(view["connector_global_indices"]) for view in unit_views
            ),
            "leave_segment_count": sum(
                len(view["leave_global_indices"]) for view in unit_views
            ),
            "full_connector_segment_count": full_connector_count,
            "full_leave_segment_count": full_leave_count,
            "formal_source_audit_status": formal_source_audit_status,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "l0": l0_rows,
        "units": unit_views,
        "next_segments": next_views,
        "formal_l1": formal_views,
        "audit": {**audit_summary, "formal_source_audit_status": formal_source_audit_status},
    }


def _render_html(review: Mapping[str, Any]) -> str:
    embedded = json.dumps(review, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    pretty_rules = [
        "最终 L0 走势必须是连续、奇数段且不少于 3 段；11、13 段等更长奇数段允许，不使用 3/5/7/9 白名单。",
        "走势内任一中枢的显式成员数 ≥ 9，走势视为结构阻断。",
        "任意两个中枢的完整成员振荡区间 [DD,GG] 重叠（边界接触也算）时，走势视为结构阻断。",
        "DD/GG 只由 center.segment_indices 的成员极值计算；中枢之间的 connector 和 leave 仅用于显示，不参与 DD/GG。",
        "正式 L1 必须通过结构硬审计（连续、奇数且不少于 3 段；中枢成员数 < 9；中枢成员 DD/GG 不重叠且不接触）并且未 blocked；endpoint/direction 审计仅作诊断，不因其单独阻断。blocked、pending 只保留在审查图层。",
        "数据先对全历史 L0 批量回算，再展示最近 500 段视窗；页面不是实时、当时已知口径。",
    ]
    rules_html = "".join(f"<li>{html.escape(text)}</li>" for text in pretty_rules)
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>L0 → L1 走势划分审查 · XAUUSD 最近500段视窗</title>
<style>
:root{{--bg:#07111d;--panel:#0d1b2a;--line:#29445e;--text:#e8f0f8;--muted:#9bb0c3;--up:#39d98a;--down:#ff6b7a;--cyan:#67e8f9;--formal:#5bb8ff;--blocked:#ff405c;--pending:#ffd166;--connector:#f43f5e;--leave:#c084fc;--audit:#fb923c}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 "KaiTi","STKaiti","Times New Roman",serif}}
.wrap{{max-width:1780px;margin:auto;padding:18px}}h1{{margin:0;font-size:25px;letter-spacing:.2px}}h2{{margin:0 0 9px;font-size:18px}}h3{{margin:10px 0 5px;font-size:15px}}.sub{{color:var(--muted);margin:6px 0 14px}}
.banner{{background:#102338;border:1px solid #35617e;border-radius:10px;padding:11px 13px;margin:10px 0;color:#dceafa}}.banner code,.mono,code{{font-family:"Times New Roman",Consolas,monospace;color:#9edbff}}
.metrics{{display:grid;grid-template-columns:repeat(9,minmax(100px,1fr));gap:8px;margin:10px 0}}.metric,.panel{{background:var(--panel);border:1px solid var(--line);border-radius:12px}}.metric{{padding:9px 11px}}.metric span{{display:block;color:var(--muted);font-size:12px}}.metric b{{font:21px "Times New Roman",serif}}
.panel{{padding:14px;margin:12px 0}}.toolbar{{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:8px}}.toolbar button,.toggle{{border:1px solid #355873;background:#102338;color:#dceafa;padding:7px 10px;border-radius:8px;cursor:pointer;font-family:inherit}}.toolbar button.active{{border-color:var(--up);color:var(--up)}}.toggle input{{vertical-align:-2px}}
#chart{{display:block;width:100%;height:auto;background:#071521;border-radius:8px}}.legend{{display:flex;gap:13px;flex-wrap:wrap;color:var(--muted);font-size:12px;margin-top:8px}}.swatch{{display:inline-block;width:18px;height:4px;margin-right:5px;vertical-align:3px}}
.rules{{margin:4px 0 0;padding-left:23px;color:#dceafa}}.rules li{{margin:4px 0}}.note{{color:var(--muted);font-size:12px}}
table{{width:100%;border-collapse:collapse}}th,td{{padding:7px 8px;border-bottom:1px solid #223b52;text-align:left;vertical-align:top}}th{{color:var(--muted);font-weight:500;position:sticky;top:0;background:#0d1b2a}}.table-scroll{{overflow:auto;max-height:650px}}td.range,td.count,td.dir,td.status{{white-space:nowrap}}.status-formal{{color:var(--formal)}}.status-blocked{{color:var(--blocked);font-weight:700}}.status-pending{{color:var(--pending);font-weight:700}}.status-audit-fail{{color:var(--audit)}}.status-excluded{{color:var(--muted)}}.status-diagnostic{{color:var(--cyan)}}
.detail{{font-size:12px;color:#c8dae8;margin-top:3px}}.center-line{{display:block;color:#9debf6}}.bad{{color:var(--blocked)}}.warn{{color:var(--pending)}}.ok{{color:var(--up)}}
@media(max-width:1280px){{.metrics{{grid-template-columns:repeat(5,minmax(100px,1fr))}}}}@media(max-width:720px){{.wrap{{padding:10px}}.metrics{{grid-template-columns:repeat(2,1fr)}}th,td{{padding:6px;font-size:12px}}}}
</style></head><body><main class="wrap">
<h1>L0 → L1 走势划分审查 · XAUUSD 最近500段视窗</h1>
<div class="sub">当前递归链路：<code>classify_same_level_recursive(..., max_level=1)</code>；全历史先批量回算，当前视窗保留 MT5 全局 L0 序号 <code>{int(review['source']['global_idx_range'][0])}–{int(review['source']['global_idx_range'][1])}</code>。</div>
<div class="banner"><b>页面口径：</b>先对全历史 <code>{int(review['source']['full_l0_count'])}</code> 段执行一次当前 classifier，再展示最近 <code>{int(review['source']['selected_l0_count'])}</code> 段视窗；视窗边界 unit 保留完整范围。折线和表格来自 <code>final_units</code>、<code>next_segments</code>、<code>formal_next_segments</code>，中枢与结构状态来自只读 <code>audit_final_same_level_walks(payload)</code>。本页不重新拼装走势、不调用旧 fallback。<br><span class="note">这是全历史批量回算快照，不是实时/当时已知数据；红色 blocked / 黄色 pending 只代表诊断状态，正式 L1 粗线只绘制 formal_next_segments。</span></div>
<section class="metrics">
<div class="metric"><span>视窗 L0</span><b>{int(review['stats']['selected_l0_count'])}</b></div>
<div class="metric"><span>全历史 L0</span><b>{int(review['stats']['full_l0_count'])}</b></div>
<div class="metric"><span>视窗 unit</span><b>{int(review['stats']['final_unit_count'])}</b></div>
<div class="metric"><span>L0 walk</span><b>{int(review['stats']['walk_count'])}</b></div>
<div class="metric"><span>正式 L1（视窗/全量）</span><b>{int(review['stats']['formal_l1_count'])} / {int(review['stats']['full_formal_l1_count'])}</b></div>
<div class="metric"><span>blocked（视窗/全量）</span><b class="bad">{int(review['stats']['blocked_count'])} / {int(review['stats']['full_blocked_count'])}</b></div>
<div class="metric"><span>pending（视窗/全量）</span><b class="warn">{int(review['stats']['pending_count'])} / {int(review['stats']['full_pending_count'])}</b></div>
<div class="metric"><span>audit fail（视窗/全量）</span><b>{int(review['stats']['audit_fail_count'])} / {int(review['stats']['full_audit_fail_count'])}</b></div>
<div class="metric"><span>中枢</span><b>{int(review['stats']['center_count'])}</b></div>
<div class="metric"><span>connector / leave</span><b>{int(review['stats']['connector_segment_count'])} / {int(review['stats']['leave_segment_count'])}</b></div>
</section>
<section class="panel"><h2>当前 L0 → L1 规则</h2><ul class="rules">{rules_html}</ul><div class="note">connector/leave 在图上保留颜色定位；生成器先断言 raw connector/leave 与中心成员不交，再计算显示集合。DD/GG 断言等于显式成员极值。</div></section>
<section class="panel"><div class="toolbar">
<button data-window="500" class="active">视窗最近500</button><button data-window="250">视窗最近250</button><button data-window="120">视窗最近120</button><button data-window="all">当前视窗全量</button>
<label class="toggle"><input type="checkbox" data-layer="l0" checked> L0细线</label><label class="toggle"><input type="checkbox" data-layer="units" checked> 最终unit</label><label class="toggle"><input type="checkbox" data-layer="formal" checked> 正式L1粗线</label><label class="toggle"><input type="checkbox" data-layer="centers" checked> 中枢成员</label><label class="toggle"><input type="checkbox" data-layer="ddgg" checked> DD/GG</label><label class="toggle"><input type="checkbox" data-layer="zdzg" checked> ZD/ZG</label><label class="toggle"><input type="checkbox" data-layer="connectors" checked> connector</label><label class="toggle"><input type="checkbox" data-layer="leaves" checked> leave</label><label class="toggle"><input type="checkbox" data-layer="labels" checked> 标签</label>
</div><svg id="chart" viewBox="0 0 1640 900" role="img" aria-label="L0到L1走势划分"></svg>
<div class="legend"><span><i class="swatch" style="background:#748ba1"></i>L0输入</span><span><i class="swatch" style="background:#5bb8ff"></i>正式L1</span><span><i class="swatch" style="background:#67e8f9"></i>中枢成员</span><span><i class="swatch" style="background:#f43f5e"></i>connector（不参与DD/GG）</span><span><i class="swatch" style="background:#c084fc"></i>leave（不参与DD/GG）</span><span><i class="swatch" style="background:#ff405c"></i>blocked</span><span><i class="swatch" style="background:#ffd166"></i>pending</span></div></section>
<section class="panel"><h2>最终 unit / L1 来源明细</h2><div class="table-scroll"><table><thead><tr><th>unit</th><th>local 范围</th><th>global 范围</th><th>段数</th><th>方向</th><th>状态 / 投影 / audit</th><th>中枢成员</th><th>DD/GG · ZD/ZG</th><th>connector</th><th>leave</th><th>阻断/审计原因</th></tr></thead><tbody id="unit-table"></tbody></table></div></section>
<section class="panel"><h2>快照与审计统计</h2><div class="detail">源文件名：<code>{html.escape(str(review['source']['filename']))}</code>；逻辑来源：<code>{html.escape(str(review['source']['logical_source']))}</code><br>全历史数据：<code>{html.escape(str(review['source']['full_data_start_time']))}</code> → <code>{html.escape(str(review['source']['full_data_end_time']))}</code>；当前视窗：<code>{html.escape(str(review['source']['view_data_start_time']))}</code> → <code>{html.escape(str(review['source']['view_data_end_time']))}</code>。<br>数据口径：全历史 <code>{int(review['source']['full_l0_count'])}</code> 段批量回算 → 最近 <code>{int(review['source']['selected_l0_count'])}</code> 段视窗（global <code>{int(review['source']['global_idx_range'][0])}–{int(review['source']['global_idx_range'][1])}</code>）；非实时当时已知数据。<br>formal 来源结构审计：<code>{html.escape(str(review['stats']['formal_source_audit_status']))}</code>；生成时间：<code>{html.escape(str(review['stats']['generated_at']))}</code><br>audit：<code>{html.escape(json.dumps(review['audit'], ensure_ascii=False))}</code></div></section>
</main><div id="tooltip" style="display:none;position:fixed;z-index:10;pointer-events:none;max-width:380px;background:#0b1c2a;border:1px solid #4e7894;border-radius:8px;padding:8px 10px;color:#e8f0f8;white-space:pre-line;font:13px/1.4 'KaiTi','STKaiti','Times New Roman',serif"></div>
<script id="payload" type="application/json">{embedded}</script><script>
const data=JSON.parse(document.getElementById('payload').textContent),svg=document.getElementById('chart'),NS='http://www.w3.org/2000/svg',tip=document.getElementById('tooltip');
const visible={{l0:true,units:true,formal:true,centers:true,ddgg:true,zdzg:true,connectors:true,leaves:true,labels:true}};let windowCount=500;
function el(tag,attrs={{}},text=''){{const node=document.createElementNS(NS,tag);for(const [key,value] of Object.entries(attrs))node.setAttribute(key,value);if(text)node.textContent=text;return node}}
function fmt(value){{return value===null||value===undefined?'—':Number(value).toFixed(2)}}
function showTip(text,event){{tip.textContent=text;tip.style.display='block';tip.style.left=(event.clientX+14)+'px';tip.style.top=(event.clientY+14)+'px'}}function moveTip(event){{tip.style.left=(event.clientX+14)+'px';tip.style.top=(event.clientY+14)+'px'}}function hideTip(){{tip.style.display='none'}}
function hover(node,text){{node.addEventListener('mouseenter',event=>showTip(text,event));node.addEventListener('mousemove',moveTip);node.addEventListener('mouseleave',hideTip);node.append(el('title',{{}},text))}}
function unitColor(status,dir){{if(status==='blocked')return '#ff405c';if(status==='pending')return '#ffd166';if(status==='audit-fail')return '#fb923c';if(status==='excluded')return '#64748b';return dir==='up'?'#39d98a':'#ff6b7a'}}
function sourceX(row){{return Number(row.global_idx)}}
function render(){{
 svg.replaceChildren();const allL0=data.l0||[];if(!allL0.length){{svg.append(el('text',{{x:100,y:100,fill:'#e8f0f8'}},'无L0数据'));return}}
 const loAll=sourceX(allL0[0]),hiAll=sourceX(allL0[allL0.length-1]),count=windowCount==='all'?hiAll-loAll+1:Number(windowCount),xmin=Math.max(loAll,hiAll-count+1),xmax=hiAll;
 const W=1640,H=900,L=84,R=30,T=36,B=70;const x=root=>L+(Number(root)-xmin)/Math.max(1,xmax-xmin+1)*(W-L-R);
 const prices=[];for(const row of allL0)if(sourceX(row)>=xmin&&sourceX(row)<=xmax)prices.push(Number(row.p1),Number(row.p2),Number(row.low),Number(row.high));for(const f of data.formal_l1||[])if(Number(f.global_end)>=xmin&&Number(f.global_start)<=xmax)prices.push(Number(f.p1),Number(f.p2),Number(f.low),Number(f.high));for(const u of data.units||[])for(const c of u.centers||[])prices.push(Number(c.dd),Number(c.gg),Number(c.zd),Number(c.zg));let ymin=Math.min(...prices.filter(Number.isFinite)),ymax=Math.max(...prices.filter(Number.isFinite));if(!Number.isFinite(ymin)||!Number.isFinite(ymax)){{svg.append(el('text',{{x:100,y:100,fill:'#e8f0f8'}},'无可绘制价格'));return}}const pad=(ymax-ymin)*.08||1;ymin-=pad;ymax+=pad;const y=price=>T+(ymax-Number(price))/(ymax-ymin)*(H-T-B);
 svg.append(el('rect',{{x:0,y:0,width:W,height:H,fill:'#071521'}}));for(let i=0;i<=8;i++){{const price=ymin+(ymax-ymin)*i/8,yy=y(price);svg.append(el('line',{{x1:L,y1:yy,x2:W-R,y2:yy,stroke:'#173047'}}));svg.append(el('text',{{x:9,y:yy+4,fill:'#7890a8','font-size':11}},price.toFixed(2)))}}for(let i=0;i<=10;i++){{const root=Math.round(xmin+(xmax-xmin)*i/10),xx=x(root);svg.append(el('line',{{x1:xx,y1:T,x2:xx,y2:H-B,stroke:'#102b40'}}));svg.append(el('text',{{x:xx-22,y:H-28,fill:'#7890a8','font-size':11}},String(root)))}}
 if(visible.l0)for(const row of allL0)if(sourceX(row)>=xmin&&sourceX(row)<=xmax){{const line=el('line',{{x1:x(row.global_idx),y1:y(row.p1),x2:x(row.global_idx+1),y2:y(row.p2),stroke:row.direction==='up'?'#34d399':'#f87171','stroke-width':1.15,opacity:.45,'stroke-linecap':'round'}});hover(line,`L0 seg ${{row.global_idx}} ${{row.direction}}\\n${{row.t1}} → ${{row.t2}}\\np1 ${{fmt(row.p1)}} → p2 ${{fmt(row.p2)}}`);svg.append(line)}}
 if(visible.units)for(const unit of data.units||[]){{const indices=unit.global_indices||[];for(const root of indices){{const row=allL0.find(item=>Number(item.global_idx)===Number(root));if(!row||root<xmin||root>xmax)continue;const line=el('line',{{x1:x(root),y1:y(row.p1),x2:x(root+1),y2:y(row.p2),stroke:unitColor(unit.status,unit.direction),'stroke-width':unit.status==='blocked'?3.8:unit.status==='pending'?3.4:2.15,opacity:.8,'stroke-linecap':'round'}});hover(line,`unit ${{unit.label}} · ${{unit.status}}\\nglobal ${{unit.global_start}}–${{unit.global_end}} · ${{unit.segment_count}}段\\n${{unit.status_reason||''}}`);svg.append(line)}}}}
 if(visible.connectors)for(const unit of data.units||[])for(const root of unit.connector_global_indices||[]){{const row=allL0.find(item=>Number(item.global_idx)===Number(root));if(!row||root<xmin||root>xmax)continue;const line=el('line',{{x1:x(root),y1:y(row.p1),x2:x(root+1),y2:y(row.p2),stroke:'#f43f5e','stroke-width':4.2,opacity:.95,'stroke-linecap':'round'}});hover(line,`connector · ${{unit.label}}\\nseg ${{root}}\\n不参与任何中枢 DD/GG`);svg.append(line)}}
 if(visible.leaves)for(const unit of data.units||[])for(const root of unit.leave_global_indices||[]){{const row=allL0.find(item=>Number(item.global_idx)===Number(root));if(!row||root<xmin||root>xmax)continue;const line=el('line',{{x1:x(root),y1:y(row.p1),x2:x(root+1),y2:y(row.p2),stroke:'#c084fc','stroke-width':4.2,opacity:.95,'stroke-linecap':'round'}});hover(line,`leave · ${{unit.label}}\\nseg ${{root}}\\n不参与任何中枢 DD/GG`);svg.append(line)}}
 if(visible.centers||visible.ddgg||visible.zdzg)for(const unit of data.units||[])for(const center of unit.centers||[]){{const members=center.member_global_indices||[];if(!members.length)continue;const left=Math.min(...members),right=Math.max(...members)+1;if(visible.centers)for(const root of members){{const row=allL0.find(item=>Number(item.global_idx)===Number(root));if(!row||root<xmin||root>xmax)continue;const line=el('line',{{x1:x(root),y1:y(row.p1),x2:x(root+1),y2:y(row.p2),stroke:'#67e8f9','stroke-width':3.1,opacity:.95,'stroke-linecap':'round'}});hover(line,`center C${{center.center_id}} member · unit ${{unit.label}}\\nseg ${{root}}`);svg.append(line)}}if(visible.ddgg){{for(const [name,price,color] of [['DD',center.dd,'#38bdf8'],['GG',center.gg,'#38bdf8']]){{const line=el('line',{{x1:x(left),y1:y(price),x2:x(right),y2:y(price),stroke:color,'stroke-width':1.8,'stroke-dasharray':'6 4',opacity:.85}});hover(line,`center C${{center.center_id}} ${{name}} = ${{fmt(price)}}\\n显式成员 ${{center.member_range}}`);svg.append(line)}}}}if(visible.zdzg){{for(const [name,price,color] of [['ZD',center.zd,'#a78bfa'],['ZG',center.zg,'#a78bfa']]){{const line=el('line',{{x1:x(left),y1:y(price),x2:x(right),y2:y(price),stroke:color,'stroke-width':1.5,'stroke-dasharray':'2 5',opacity:.8}});hover(line,`center C${{center.center_id}} ${{name}} = ${{fmt(price)}}\\n中枢区间 ${{center.zd.toFixed(2)}}–${{center.zg.toFixed(2)}}`);svg.append(line)}}}}if(visible.labels){{const label=el('text',{{x:(x(left)+x(right))/2,y:y(center.zg)-7,fill:'#b9f4fb','font-size':11,'text-anchor':'middle'}},`C${{center.center_id}}`);hover(label,`center C${{center.center_id}}\\n成员 ${{center.member_range}}\\nDD/GG ${{fmt(center.dd)}} / ${{fmt(center.gg)}}\\nZD/ZG ${{fmt(center.zd)}} / ${{fmt(center.zg)}}`);svg.append(label)}}}}
 if(visible.formal)for(const row of data.formal_l1||[])if(Number(row.global_end)>=xmin&&Number(row.global_start)<=xmax){{const line=el('line',{{x1:x(row.global_start),y1:y(row.p1),x2:x(Number(row.global_end)+1),y2:y(row.p2),stroke:'#5bb8ff','stroke-width':5.3,opacity:.95,'stroke-linecap':'round'}});hover(line,`formal L1 ${{row.name}}\\nsource unit ${{row.source_final_unit_label}} · global ${{row.global_start}}–${{row.global_end}}\\n${{row.direction}} · confirmed/unblocked`);svg.append(line);if(visible.labels){{const label=el('text',{{x:(x(row.global_start)+x(Number(row.global_end)+1))/2,y:Math.min(y(row.p1),y(row.p2))-8,fill:'#e5f3ff','font-size':11,'text-anchor':'middle'}},row.name);hover(label,`formal L1 ${{row.name}}`);svg.append(label)}}}}
 svg.append(el('text',{{x:L,y:20,fill:'#91a8bc','font-size':12}},`global ${{xmin}}–${{xmax}} · L0 ${{allL0.filter(row=>sourceX(row)>=xmin&&sourceX(row)<=xmax).length}} · final unit ${{data.units.length}} · formal L1 ${{data.formal_l1.length}}`));
 }}
 document.querySelectorAll('[data-window]').forEach(button=>button.onclick=()=>{{windowCount=button.dataset.window==='all'?'all':Number(button.dataset.window);document.querySelectorAll('[data-window]').forEach(item=>item.classList.toggle('active',item===button));render()}});document.querySelectorAll('[data-layer]').forEach(box=>box.onchange=()=>{{visible[box.dataset.layer]=box.checked;render()}});render();
</script><script>
const table=document.getElementById('unit-table');function esc(value){{return String(value??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]))}}function centerMembers(unit){{return (unit.centers||[]).map(center=>`<span class="center-line">C${{center.center_id}}: 成员 ${{esc(center.member_range)}}</span>`).join('')||'—'}}function centerRanges(unit){{return (unit.centers||[]).map(center=>`<span class="center-line">C${{center.center_id}}: DD/GG ${{Number(center.dd).toFixed(2)}} / ${{Number(center.gg).toFixed(2)}}<br>ZD/ZG ${{Number(center.zd).toFixed(2)}} / ${{Number(center.zg).toFixed(2)}}</span>`).join('')||'—'}}for(const unit of data.units||[]){{const tr=document.createElement('tr');const statusClass='status-'+unit.status;tr.innerHTML=`<td><b>${{esc(unit.label)}}</b><div class="detail">${{esc(unit.source_layer)}} · id ${{unit.final_unit_id}}</div></td><td class="range">${{unit.local_start??'—'}}–${{unit.local_end??'—'}}</td><td class="range">${{unit.global_start??'—'}}–${{unit.global_end??'—'}}${{unit.boundary_context?'<div class="detail">边界完整unit</div>':''}}</td><td class="count">${{unit.segment_count}}</td><td class="dir">${{esc(unit.direction)}}</td><td class="status ${{statusClass}}">${{esc(unit.status)}}<div class="detail">project→formal L1 ${{unit.projects_to_formal_l1?'yes':'no'}} · audit ${{esc(unit.audit_status||'—')}}</div></td><td>${{centerMembers(unit)}}</td><td>${{centerRanges(unit)}}</td><td>${{esc(unit.connector_range)}}<div class="detail">${{(unit.connector_global_indices||[]).length}}段</div></td><td>${{esc(unit.leave_range)}}<div class="detail">${{(unit.leave_global_indices||[]).length}}段</div></td><td>${{esc(unit.block_reason||unit.audit_issue_types?.join(', ')||'—')}}</td>`;table.append(tr)}}
</script></body></html>'''


def main() -> int:
    review = _build_review_payload()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(_render_html(review), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": "ok",
                "html": str(OUTPUT_PATH),
                "bytes": OUTPUT_PATH.stat().st_size,
                "stats": review["stats"],
                "global_idx_range": review["source"]["global_idx_range"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
