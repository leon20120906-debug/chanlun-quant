"""Exact whole-priority selection for final L1 walk domains.

The staged higher-level classifier remains the producer of candidate coverage
and lifecycle boundaries.  Inside each contiguous, formally confirmed L1 walk
domain this module forgets the producer's cuts, rebuilds every legal odd walk
from the original L1 segments, and chooses the fewest-walk exact cover.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .final_walk_audit import audit_final_same_level_walks
from .formal_walk_confirmation import (
    assess_formal_walk_confirmation,
    physical_suffix_pending_chain,
)
from .l0_movement_classifier import (
    _block_to_final_unit,
    _overlap_bounds,
    _seg_high,
    _seg_low,
    _segment_direction_label,
    _segment_overlaps_interval,
    classify_l0_internal_center_shapes,
    rescan_l0_centers_within_preliminary_trends,
)
from .l1_third_bsp import (
    L1ThirdBspContext,
    L1_THIRD_BSP_REQUIRED_CUT,
    L1_THIRD_BSP_RETURN_TO_CENTER,
)
from .l1_role_reinterpretation import select_l1_complete_walk_roles


L1_WHOLE_PRIORITY_VERSION = "ver9_legal_whole_priority_v17_l1_role_reinterpretation"
_TOLERANCE = 1e-10
_L1_ROLE_REPAIR_ISSUES = frozenset(
    {
        "center_segment_count_gte_9",
        "center_dd_gg_overlap",
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "entry_contains_complete_center",
        "inter_center_connector_contains_complete_center",
        "terminal_leave_contains_complete_center",
        "connector_only_walk_contains_complete_center",
    }
)


@dataclass(frozen=True, slots=True)
class L1WholeCandidate:
    start_offset: int
    end_offset: int
    direction: str
    pivot_window_count: int
    center_count: int
    strict_start: bool
    strict_end: bool
    strict_score: int
    first_spans_full_range: bool
    last_spans_full_range: bool
    role_facts: Mapping[str, Any]

    @property
    def segment_count(self) -> int:
        return int(self.end_offset - self.start_offset + 1)

    @property
    def endpoint_penalty(self) -> int:
        return int(2 - self.strict_score)


def _visual_bounds(row: Mapping[str, Any]) -> tuple[float, float]:
    p1, p2 = float(row.get("p1", 0.0)), float(row.get("p2", 0.0))
    return min(p1, p2), max(p1, p2)


def _endpoint_facts(
    rows: Sequence[Mapping[str, Any]],
    *,
    start: int,
    end: int,
    direction: str,
    block_low: float,
    block_high: float,
) -> tuple[bool, bool, int, bool, bool]:
    first, last = rows[start], rows[end]
    first_low, first_high = _visual_bounds(first)
    last_low, last_high = _visual_bounds(last)
    start_price, end_price = float(first.get("p1", 0.0)), float(last.get("p2", 0.0))
    if direction == "up":
        start_ok = abs(start_price - block_low) <= _TOLERANCE
        end_ok = abs(end_price - block_high) <= _TOLERANCE
    else:
        start_ok = abs(start_price - block_high) <= _TOLERANCE
        end_ok = abs(end_price - block_low) <= _TOLERANCE
    return (
        bool(start_ok),
        bool(end_ok),
        int(start_ok) + int(end_ok),
        bool(
            abs(first_low - block_low) <= _TOLERANCE
            and abs(first_high - block_high) <= _TOLERANCE
        ),
        bool(
            abs(last_low - block_low) <= _TOLERANCE
            and abs(last_high - block_high) <= _TOLERANCE
        ),
    )


def _l1_endpoint_qualified(candidate: L1WholeCandidate) -> bool:
    if candidate.segment_count < 5:
        return True
    if candidate.strict_score == 2:
        return True
    if candidate.first_spans_full_range and candidate.strict_start:
        return True
    return bool(candidate.last_spans_full_range and candidate.strict_end)


def build_l1_whole_candidates(
    rows: Sequence[Mapping[str, Any]],
    *,
    confirmation_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[int, list[L1WholeCandidate]]:
    """Enumerate every L1-legal odd candidate without a length cap.

    The center state is an incremental form of the existing single-parent
    ``rescan_l0_centers_within_preliminary_trends`` algorithm.  Once a center
    reaches nine members, or two adjacent center DD/GG envelopes touch, every
    longer candidate from the same start is permanently illegal and scanning
    can stop without imposing an artificial maximum length.
    """
    ordered = [dict(row) for row in rows]
    bsp_context = L1ThirdBspContext(confirmation_rows or ordered)
    result: dict[int, list[L1WholeCandidate]] = {}
    row_count = len(ordered)
    for start in range(row_count):
        first_direction = _segment_direction_label(ordered[start])
        if first_direction not in {"up", "down"}:
            continue
        required_center_direction = "down" if first_direction == "up" else "up"
        start_price = float(ordered[start].get("p1", 0.0))
        block_low, block_high = _visual_bounds(ordered[start])
        pivot_count = 0
        search_cursor = start
        previous_center: dict[str, Any] | None = None
        active_center: dict[str, Any] | None = None
        closed_centers: list[dict[str, Any]] = []
        pending_extension_start: int | None = None
        center_count = 0
        hard_rejected = False
        candidates: list[L1WholeCandidate] = []

        for end in range(start, row_count):
            current = ordered[end]
            current_low, current_high = _visual_bounds(current)
            block_low = min(block_low, current_low)
            block_high = max(block_high, current_high)

            if end - start >= 2:
                triple = ordered[end - 2 : end + 1]
                if _overlap_bounds(triple) is not None:
                    pivot_count += 1

            if active_center is not None and end > int(active_center["end"]):
                current_touches = _segment_overlaps_interval(
                    current,
                    zd=float(active_center["zd"]),
                    zg=float(active_center["zg"]),
                )
                if pending_extension_start is None and current_touches:
                    # The first half remains provisional.  Candidate prefixes
                    # ending here see it as the leave, never as one member.
                    pending_extension_start = int(end)
                elif pending_extension_start is None:
                    closed_centers.append(dict(active_center))
                    previous_center = active_center
                    active_center = None
                    search_cursor = int(end)
                else:
                    first_pending = ordered[pending_extension_start]
                    first_touches = _segment_overlaps_interval(
                        first_pending,
                        zd=float(active_center["zd"]),
                        zg=float(active_center["zg"]),
                    )
                    if first_touches and current_touches:
                        active_center["end"] = int(end)
                        active_center["member_count"] = int(active_center["member_count"]) + 2
                        active_center["dd"] = min(
                            float(active_center["dd"]),
                            _seg_low(first_pending),
                            _seg_low(current),
                        )
                        active_center["gg"] = max(
                            float(active_center["gg"]),
                            _seg_high(first_pending),
                            _seg_high(current),
                        )
                        pending_extension_start = None
                        if int(active_center["member_count"]) >= 9:
                            hard_rejected = True
                        if previous_center is not None and (
                            max(float(previous_center["dd"]), float(active_center["dd"]))
                            <= min(float(previous_center["gg"]), float(active_center["gg"]))
                        ):
                            hard_rejected = True
                    else:
                        closed_centers.append(dict(active_center))
                        previous_center = active_center
                        active_center = None
                        search_cursor = int(pending_extension_start)
                        pending_extension_start = None

            if active_center is None and end - 2 >= search_cursor:
                triple = ordered[end - 2 : end + 1]
                bounds = _overlap_bounds(triple)
                if (
                    bounds is not None
                    and _segment_direction_label(triple[0]) == required_center_direction
                ):
                    zd, zg = bounds
                    active_center = {
                        "start": int(end - 2),
                        "end": int(end),
                        "member_count": 3,
                        "zd": float(zd),
                        "zg": float(zg),
                        "dd": float(min(_seg_low(row) for row in triple)),
                        "gg": float(max(_seg_high(row) for row in triple)),
                    }
                    pending_extension_start = None
                    center_count += 1
                    if previous_center is not None and (
                        max(float(previous_center["dd"]), float(active_center["dd"]))
                        <= min(float(previous_center["gg"]), float(active_center["gg"]))
                    ):
                        hard_rejected = True

            segment_count = end - start + 1
            if segment_count < 3 or segment_count % 2 == 0 or pivot_count == 0:
                continue
            if _segment_direction_label(current) != first_direction:
                continue
            geometric_direction = (
                "up" if float(current.get("p2", 0.0)) >= start_price else "down"
            )
            if geometric_direction != first_direction:
                continue
            favorable_move = (
                float(current.get("p2", 0.0)) - start_price
                if first_direction == "up"
                else start_price - float(current.get("p2", 0.0))
            )
            if favorable_move <= _TOLERANCE:
                continue
            start_ok, end_ok, strict_score, first_full, last_full = _endpoint_facts(
                ordered,
                start=start,
                end=end,
                direction=first_direction,
                block_low=block_low,
                block_high=block_high,
            )
            endpoint_probe = L1WholeCandidate(
                start_offset=int(start),
                end_offset=int(end),
                direction=str(first_direction),
                pivot_window_count=int(pivot_count),
                center_count=int(center_count),
                strict_start=bool(start_ok),
                strict_end=bool(end_ok),
                strict_score=int(strict_score),
                first_spans_full_range=bool(first_full),
                last_spans_full_range=bool(last_full),
                role_facts={},
            )
            if not _l1_endpoint_qualified(endpoint_probe):
                continue
            center_states = [dict(center) for center in closed_centers]
            if active_center is not None:
                center_states.append(dict(active_center))
            centers = [
                {
                    "core_segment_indices": [
                        int(ordered[pos]["idx"])
                        for pos in range(int(center["start"]), int(center["start"]) + 3)
                    ],
                    "segment_indices": [
                        int(ordered[pos]["idx"])
                        for pos in range(int(center["start"]), int(center["end"]) + 1)
                    ],
                    "zd": float(center["zd"]),
                    "zg": float(center["zg"]),
                    "dd": float(center["dd"]),
                    "gg": float(center["gg"]),
                    "start_seg_idx": int(ordered[int(center["start"])]["idx"]),
                    "end_seg_idx": int(ordered[int(center["end"])]["idx"]),
                    "core_start_seg_idx": int(ordered[int(center["start"])]["idx"]),
                    "core_end_seg_idx": int(ordered[int(center["start"]) + 2]["idx"]),
                    "segment_count": int(center["member_count"]),
                }
                for center in center_states
            ]
            role_facts = select_l1_complete_walk_roles(
                ordered[start : end + 1],
                preferred_centers=centers,
                confirmation_rows=confirmation_rows or ordered,
                bsp_context=bsp_context,
            )
            if not role_facts["valid"]:
                continue
            candidate = L1WholeCandidate(
                start_offset=int(start),
                end_offset=int(end),
                direction=str(first_direction),
                pivot_window_count=int(pivot_count),
                center_count=int(len(role_facts["centers"])),
                strict_start=bool(start_ok),
                strict_end=bool(end_ok),
                strict_score=int(strict_score),
                first_spans_full_range=bool(first_full),
                last_spans_full_range=bool(last_full),
                role_facts=dict(role_facts),
            )
            candidates.append(candidate)
        if candidates:
            result[int(start)] = candidates
    return result


def _path_objective(path: Sequence[L1WholeCandidate]) -> tuple[Any, ...]:
    return (
        int(len(path)),
        int(sum(candidate.endpoint_penalty for candidate in path)),
        tuple(-int(candidate.segment_count) for candidate in path),
        tuple(int(candidate.end_offset) for candidate in path),
    )


def solve_l1_whole_domain(
    rows: Sequence[Mapping[str, Any]],
    *,
    previous_direction: str = "",
    next_direction: str = "",
    confirmation_rows: Sequence[Mapping[str, Any]] | None = None,
) -> list[L1WholeCandidate] | None:
    """Return the exact minimum-walk cover of one confirmed L1 domain."""
    candidates_by_start = build_l1_whole_candidates(
        rows,
        confirmation_rows=confirmation_rows,
    )
    domain_count = len(rows)
    directions = ("", "up", "down")
    dynamic: dict[tuple[int, str], tuple[L1WholeCandidate, ...] | None] = {
        (domain_count, prior): () for prior in directions
    }
    for offset in range(domain_count - 1, -1, -1):
        for prior_direction in directions:
            best: tuple[L1WholeCandidate, ...] | None = None
            for candidate in candidates_by_start.get(int(offset), ()):
                if prior_direction and candidate.direction == prior_direction:
                    continue
                if candidate.end_offset + 1 == domain_count and (
                    next_direction and candidate.direction == next_direction
                ):
                    continue
                tail = dynamic.get(
                    (candidate.end_offset + 1, candidate.direction)
                )
                if tail is None:
                    continue
                path = (candidate, *tail)
                if best is None or _path_objective(path) < _path_objective(best):
                    best = path
            dynamic[(offset, prior_direction)] = best
    solved = dynamic.get((0, str(previous_direction or "")))
    return None if solved is None else list(solved)


def _candidate_block(
    candidate: L1WholeCandidate,
    domain_indices: Sequence[int],
) -> dict[str, Any]:
    indices = [
        int(value)
        for value in domain_indices[candidate.start_offset : candidate.end_offset + 1]
    ]
    return {
        "start_seg_idx": int(indices[0]),
        "end_seg_idx": int(indices[-1]),
        "segment_indices": indices,
        "segment_count": int(len(indices)),
        "direction": str(candidate.direction),
        "strict_start_endpoint_is_extreme": bool(candidate.strict_start),
        "strict_end_endpoint_is_extreme": bool(candidate.strict_end),
        "start_is_expected_strict_extreme": bool(candidate.strict_start),
        "end_is_expected_strict_extreme": bool(candidate.strict_end),
        "strict_endpoint_extreme_score": int(candidate.strict_score),
        "strict_endpoint_extreme_level": (
            "both_strict"
            if candidate.strict_score == 2
            else "one_strict"
            if candidate.strict_score == 1
            else "none_strict"
        ),
        "first_segment_spans_full_range": bool(candidate.first_spans_full_range),
        "last_segment_spans_full_range": bool(candidate.last_spans_full_range),
        "pivot_window_count": int(candidate.pivot_window_count),
        "l1_complete_walk_role_facts": dict(candidate.role_facts),
        "partition_profile": L1_WHOLE_PRIORITY_VERSION,
        "partition_endpoint_status": (
            "short_walk_endpoint_quality_only"
            if candidate.segment_count == 3
            else "strict_both_endpoints"
            if candidate.strict_score == 2
            else "allowed_first_segment_full_range_exception"
            if candidate.first_spans_full_range and candidate.strict_start
            else "allowed_last_segment_full_range_exception"
        ),
    }


def _pending_l1_bsp_evidence(
    source_rows: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    bsp_context: L1ThirdBspContext,
) -> tuple[dict[str, Any], dict[str, Any]]:
    from .l0_whole_priority import selected_endpoint_policy

    indices = [int(row["idx"]) for row in source_rows]
    rescanned = rescan_l0_centers_within_preliminary_trends(
        source_rows,
        [{
            "normalized_trend_id": 0,
            "trend_id": 0,
            "direction": direction,
            "start_seg_idx": int(indices[0]),
            "end_seg_idx": int(indices[-1]),
        }],
        core_segment_count=3,
        paired_extension_members=True,
        allow_failed_breakout_return=(
            selected_endpoint_policy() == "legacy_compatible"
        ),
    )
    return rescanned, bsp_context.evaluate(
        candidate_rows=source_rows,
        centers=rescanned.get("centers") or [],
        walk_direction=direction,
    )


def _eligible_domains(
    units: Sequence[Mapping[str, Any]],
    *,
    segments: Sequence[Mapping[str, Any]],
    baseline_audit: Mapping[str, Any],
) -> list[tuple[int, int]]:
    ordered = [dict(row) for row in units]
    by_idx = {int(row["idx"]): dict(row) for row in segments if row.get("idx") is not None}
    max_idx = max(by_idx, default=0)
    _, suffix_pending_start = physical_suffix_pending_chain(ordered, max_input_idx=max_idx)
    audit_by_range = {
        (int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))): row
        for row in baseline_audit.get("unit_audits") or []
        if isinstance(row, Mapping)
    }

    bsp_issues = {
        L1_THIRD_BSP_REQUIRED_CUT,
        L1_THIRD_BSP_RETURN_TO_CENTER,
    }
    bsp_context = L1ThirdBspContext(segments)

    def eligible(unit: Mapping[str, Any]) -> bool:
        if bool(unit.get("recursive_projection_blocked")):
            return False
        indices = [int(value) for value in unit.get("segment_indices") or []]
        unit_type = str(unit.get("unit_type") or "")
        if len(indices) < 3:
            return False
        if unit_type == "walk" and len(indices) % 2 == 0:
            return False
        if indices != list(range(indices[0], indices[-1] + 1)):
            return False
        source_rows = [by_idx[value] for value in indices if value in by_idx]
        if len(source_rows) != len(indices):
            return False
        audit = audit_by_range.get((indices[0], indices[-1]), {})
        issues = {str(value) for value in audit.get("issue_types") or []}
        if unit_type == "walk":
            repairing_structure = str(audit.get("status") or "") == "fail"
            if repairing_structure:
                # The old walk can violate endpoints or net direction as well
                # as BSP.  These are facts to repair, not frozen domain edges.
                # Every replacement still passes candidate and final audits.
                repairable = bsp_issues | _L1_ROLE_REPAIR_ISSUES | {
                    "endpoint_not_at_required_extremes", "net_direction_mismatch",
                }
                if not issues.intersection(bsp_issues | _L1_ROLE_REPAIR_ISSUES) or not issues.issubset(repairable):
                    return False
            elif str(audit.get("status") or "") != "pass":
                return False
            direct_suffix_pending = bool(
                suffix_pending_start is not None and indices[-1] + 1 == suffix_pending_start
            )
            confirmation = assess_formal_walk_confirmation(
                unit, source_rows, direct_suffix_pending=direct_suffix_pending,
            )
            if repairing_structure:
                # A mislabelled old walk is not itself confirmed.  Only its
                # confirmed source atoms may enter a fresh exact-cover solve.
                return bool(
                    confirmation["not_blocked"]
                    and confirmation["source_atoms_all_confirmed"]
                    and not confirmation["source_atom_missing_indices"]
                    and not direct_suffix_pending
                )
            return bool(confirmation["confirmed"])
        if unit_type != "boundary_pending" or indices[-1] != max_idx:
            return False
        # A wholly pending physical tail is reconsidered only when the same
        # rows already contain a confirmed L1 third-class boundary.  This keeps
        # ordinary unresolved tails isolated.
        direction = str(unit.get("direction") or _segment_direction_label(source_rows[0]))
        rescanned, evidence = _pending_l1_bsp_evidence(
            source_rows,
            direction=direction,
            bsp_context=bsp_context,
        )
        if evidence["violations"]:
            return True
        preferred_centers = classify_l0_internal_center_shapes(rescanned).get(
            "centers"
        ) or []
        role_facts = select_l1_complete_walk_roles(
            source_rows,
            preferred_centers=preferred_centers,
            confirmation_rows=segments,
        )
        source_confirmation = assess_formal_walk_confirmation(
            unit,
            source_rows,
            direct_suffix_pending=True,
        )
        return bool(
            source_confirmation["not_blocked"]
            and source_confirmation["source_atoms_all_confirmed"]
            and not source_confirmation["source_atom_missing_indices"]
            and role_facts["valid"]
            and role_facts["role_reallocation_applied"]
            and set(role_facts["preferred_structure_violations"]).intersection(
                {
                    "center_segment_count_gte_9",
                    "center_dd_gg_overlap",
                    "entry_contains_complete_center",
                    "inter_center_connector_contains_complete_center",
                    "terminal_leave_contains_complete_center",
                    "connector_only_walk_contains_complete_center",
                }
            )
        )

    domains: list[tuple[int, int]] = []
    start: int | None = None
    for position, unit in enumerate(ordered):
        contiguous = bool(
            start is not None
            and position > 0
            and int(ordered[position - 1].get("end_seg_idx", -1)) + 1
            == int(unit.get("start_seg_idx", -2))
        )
        if eligible(unit) and (start is None or contiguous):
            if start is None:
                start = position
            continue
        if start is not None:
            domains.append((int(start), int(position - 1)))
            start = None
        if eligible(unit):
            start = position
    if start is not None:
        domains.append((int(start), int(len(ordered) - 1)))
    return domains


def optimize_l1_whole_priority(
    same_level_payload: Mapping[str, Any],
    units: Sequence[Mapping[str, Any]],
    *,
    baseline_audit: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Replace L1 domains by legal cover, repairing BSP failures before scoring."""
    source_units = sorted(
        (dict(row) for row in units),
        key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])),
    )
    segments = [dict(row) for row in same_level_payload.get("segments") or []]
    if str(same_level_payload.get("base_level") or "").upper() != "L1":
        return {"final_units": source_units, "repairs": [], "audit": baseline_audit}
    audit_before = dict(
        baseline_audit
        or audit_final_same_level_walks(
            {"base_level": "L1", "segments": segments, "final_units": source_units}
        )
    )
    by_idx = {int(row["idx"]): row for row in segments if row.get("idx") is not None}
    domains = _eligible_domains(
        source_units,
        segments=segments,
        baseline_audit=audit_before,
    )
    current = [dict(row) for row in source_units]
    domain_bsp_context = L1ThirdBspContext(segments)
    repairs: list[dict[str, Any]] = []
    rejected_domains: list[dict[str, Any]] = []
    position_shift = 0

    for original_start, original_end in domains:
        start_pos = original_start + position_shift
        end_pos = original_end + position_shift
        source_domain_units = [dict(row) for row in current[start_pos : end_pos + 1]]
        domain_indices = [
            int(value)
            for unit in source_domain_units
            for value in unit.get("segment_indices") or []
        ]
        if not domain_indices or domain_indices != list(
            range(domain_indices[0], domain_indices[-1] + 1)
        ):
            continue
        rows = [by_idx[value] for value in domain_indices if value in by_idx]
        if len(rows) != len(domain_indices):
            continue
        previous_direction = (
            str(current[start_pos - 1].get("direction") or "")
            if start_pos > 0
            and str(current[start_pos - 1].get("unit_type") or "") == "walk"
            else ""
        )
        next_direction = (
            str(current[end_pos + 1].get("direction") or "")
            if end_pos + 1 < len(current)
            and str(current[end_pos + 1].get("unit_type") or "") == "walk"
            else ""
        )
        audit_by_range = {
            (int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))): row
            for row in audit_before.get("unit_audits") or []
            if isinstance(row, Mapping)
        }
        bsp_issues = {
            L1_THIRD_BSP_REQUIRED_CUT,
            L1_THIRD_BSP_RETURN_TO_CENTER,
        }
        source_has_bsp_failure = any(
            bool(
                {
                    str(value)
                    for value in audit_by_range.get(
                        (int(unit["start_seg_idx"]), int(unit["end_seg_idx"])), {}
                    ).get("issue_types")
                    or []
                }
                & bsp_issues
            )
            for unit in source_domain_units
        )
        source_has_role_failure = any(
            bool(
                {
                    str(value)
                    for value in audit_by_range.get(
                        (int(unit["start_seg_idx"]), int(unit["end_seg_idx"])), {}
                    ).get("issue_types")
                    or []
                }
                & _L1_ROLE_REPAIR_ISSUES
            )
            for unit in source_domain_units
        )
        source_has_pending = any(
            str(unit.get("unit_type") or "") == "boundary_pending"
            for unit in source_domain_units
        )
        selected = solve_l1_whole_domain(
            rows,
            previous_direction=previous_direction,
            next_direction=next_direction,
            confirmation_rows=segments,
        )
        trailing_pending_count = 0
        domain_has_confirmed_bsp = False
        if source_has_pending:
            for pending_unit in source_domain_units:
                if str(pending_unit.get("unit_type") or "") != "boundary_pending":
                    continue
                pending_indices = [
                    int(value) for value in pending_unit.get("segment_indices") or []
                ]
                pending_rows = [by_idx[value] for value in pending_indices]
                pending_direction = str(
                    pending_unit.get("direction")
                    or _segment_direction_label(pending_rows[0])
                )
                _, pending_evidence = _pending_l1_bsp_evidence(
                    pending_rows,
                    direction=pending_direction,
                    bsp_context=domain_bsp_context,
                )
                if pending_evidence["violations"]:
                    domain_has_confirmed_bsp = True
                    break
        if (
            selected is None
            and (source_has_bsp_failure or domain_has_confirmed_bsp)
            and domain_indices[-1] == max(by_idx, default=0)
            and len(rows) >= 5
        ):
            # A confirmed BSP can expose one complete three-seg walk while the
            # physical snapshot still ends with one or two atoms of the next
            # unfinished walk.  Prefer the shortest such pending suffix.
            for pending_count in (1, 2):
                if len(rows) - pending_count < 3:
                    continue
                selected = solve_l1_whole_domain(
                    rows[:-pending_count],
                    previous_direction=previous_direction,
                    next_direction="",
                    confirmation_rows=segments,
                )
                if selected is not None:
                    trailing_pending_count = int(pending_count)
                    break
        if selected is None:
            rejected_domains.append(
                {
                    "source_range": [int(domain_indices[0]), int(domain_indices[-1])],
                    "reason": "no_legal_exact_cover",
                }
            )
            continue
        baseline_penalty = 0
        baseline_lengths: list[int] = []
        baseline_end_offsets: list[int] = []
        consumed = 0
        for unit in source_domain_units:
            unit_indices = [int(value) for value in unit.get("segment_indices") or []]
            unit_rows = [by_idx[value] for value in unit_indices]
            unit_direction = str(unit.get("direction") or "")
            unit_low = min(_visual_bounds(row)[0] for row in unit_rows)
            unit_high = max(_visual_bounds(row)[1] for row in unit_rows)
            _, _, unit_score, _, _ = _endpoint_facts(
                unit_rows,
                start=0,
                end=len(unit_rows) - 1,
                direction=unit_direction,
                block_low=unit_low,
                block_high=unit_high,
            )
            baseline_penalty += 2 - min(2, max(0, int(unit_score)))
            baseline_lengths.append(len(unit_indices))
            consumed += len(unit_indices)
            baseline_end_offsets.append(consumed - 1)
        selected_objective = _path_objective(selected)
        baseline_objective = (
            len(source_domain_units),
            int(baseline_penalty),
            tuple(-int(length) for length in baseline_lengths),
            tuple(int(value) for value in baseline_end_offsets),
        )
        if (
            selected_objective >= baseline_objective
            and not source_has_bsp_failure
            and not source_has_role_failure
            and not source_has_pending
            and trailing_pending_count == 0
        ):
            continue

        stage_ids = list(
            dict.fromkeys(
                int(value)
                for unit in source_domain_units
                for value in unit.get("source_stage1_trend_ids") or []
            )
        )
        source_ids = [int(unit.get("final_unit_id", -1)) for unit in source_domain_units]
        replacement: list[dict[str, Any]] = []
        for candidate in selected:
            block = _candidate_block(candidate, domain_indices)
            unit = _block_to_final_unit(
                unit_id=0,
                label=f"L1WP.{block['start_seg_idx']}-{block['end_seg_idx']}",
                source_layer="l1_whole_priority_v17",
                source_stage1_trend_ids=stage_ids,
                block=block,
                segment_by_idx=by_idx,
                frozen=False,
            )
            unit["source_final_unit_ids"] = list(source_ids)
            unit["fallback_repair_rule"] = "l1_whole_priority_v17"
            replacement.append(unit)
        if trailing_pending_count:
            tail_indices = domain_indices[-trailing_pending_count:]
            tail_rows = [by_idx[value] for value in tail_indices]
            if replacement:
                replacement[-1][
                    "l1_bsp_terminal_confirmation_by_next_confirmed_seg"
                ] = int(tail_indices[-1])
            replacement.append(
                {
                    "final_unit_id": 0,
                    "label": f"L1BSP.PENDING.{tail_indices[0]}-{tail_indices[-1]}",
                    "source_layer": "l1_third_bsp_physical_tail_v16",
                    "source_stage1_trend_ids": list(stage_ids),
                    "source_final_unit_ids": list(source_ids),
                    "frozen": False,
                    "unit_type": "boundary_pending",
                    "start_seg_idx": int(tail_indices[0]),
                    "end_seg_idx": int(tail_indices[-1]),
                    "segment_indices": [int(value) for value in tail_indices],
                    "segment_count": int(len(tail_indices)),
                    "direction": str(_segment_direction_label(tail_rows[0])),
                    "start_price": float(tail_rows[0].get("p1", 0.0)),
                    "end_price": float(tail_rows[-1].get("p2", 0.0)),
                    "is_sure": False,
                    "boundary_pending_side": "right",
                    "boundary_pending_reason": (
                        "minimal_physical_suffix_after_confirmed_l1_third_bsp_cut"
                    ),
                    "causal_boundary_isolated": True,
                    "causal_boundary_isolation_rule": (
                        "v16_l1_third_bsp_preserves_only_unfinished_terminal_leg"
                    ),
                }
            )

        trial = [
            *[dict(row) for row in current[:start_pos]],
            *[dict(row) for row in replacement],
            *[dict(row) for row in current[end_pos + 1 :]],
        ]
        for position, unit in enumerate(trial):
            unit["final_unit_id"] = int(position)
        trial_audit = audit_final_same_level_walks(
            {"base_level": "L1", "segments": segments, "final_units": trial}
        )
        replacement_ranges = {
            (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
            for row in replacement
            if str(row.get("unit_type") or "") == "walk"
        }
        replacement_passes = all(
            str(row.get("status") or "") == "pass"
            for row in trial_audit.get("unit_audits") or []
            if (int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1)))
            in replacement_ranges
        )
        if (
            int(trial_audit.get("fail_count") or 0)
            > int(audit_before.get("fail_count") or 0)
            or not replacement_passes
        ):
            rejected_domains.append(
                {
                    "source_range": [int(domain_indices[0]), int(domain_indices[-1])],
                    "reason": "selected_cover_failed_independent_final_audit",
                    "fail_count": int(trial_audit.get("fail_count") or 0),
                    "issue_counts": dict(trial_audit.get("issue_counts") or {}),
                }
            )
            continue
        repairs.append(
            {
                "repair_type": "l1_whole_priority_exact_cover",
                "rule_version": L1_WHOLE_PRIORITY_VERSION,
                "source_ranges": [
                    [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                    for row in source_domain_units
                ],
                "replacement_ranges": [
                    [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                    for row in replacement
                ],
                "walk_count_before": int(len(source_domain_units)),
                "walk_count_after": int(len(selected)),
                "trailing_pending_segment_count": int(trailing_pending_count),
                "repaired_bsp_failure": bool(source_has_bsp_failure),
                "endpoint_penalty_before": int(baseline_penalty),
                "endpoint_penalty_after": int(selected_objective[1]),
                "candidate_boundary_source": "original_l1_segments_not_incoming_cuts",
            }
        )
        current = trial
        position_shift += len(replacement) - len(source_domain_units)
        audit_before = trial_audit

    final_audit = audit_final_same_level_walks(
        {"base_level": "L1", "segments": segments, "final_units": current}
    )
    return {
        "final_units": current,
        "repairs": repairs,
        "audit": final_audit,
        "diagnostics": {
            "rule_version": L1_WHOLE_PRIORITY_VERSION,
            "domain_count": int(len(domains)),
            "changed_domain_count": int(len(repairs)),
            "rejected_domain_count": int(len(rejected_domains)),
            "rejected_domains": rejected_domains,
            "selection": "exact_cover_minimum_walk_count_then_endpoint_quality",
            "candidate_lengths": "all_contiguous_odd_lengths_ge3_without_upper_bound",
            "isolated": (
                "nonwalk_controlled_singleton_blocked_or_direct_suffix_pending_except_confirmed_v16_bsp_physical_tail"
            ),
        },
    }


__all__ = [
    "L1_WHOLE_PRIORITY_VERSION",
    "L1WholeCandidate",
    "build_l1_whole_candidates",
    "solve_l1_whole_domain",
    "optimize_l1_whole_priority",
]
