"""Recursive same-level L0→L4 analysis built from the accepted L0 rule flow.

The lower-level classifier remains the single source of truth.  This module
does not create a second L1/L2 algorithm: it canonicalizes confirmed final
walks from one level into atomic segments for the next, preserves provenance to
root L0, and repeats the same classifier.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence
from time import perf_counter

from .l0_movement_classifier import classify_l0_same_level_walks
from .final_walk_repair import repair_final_same_level_walks
from .final_walk_audit import (
    audit_final_same_level_walks,
    classify_final_walk_issue_severity,
)


MIN_RECURSIVE_LEVEL = 1
MAX_RECURSIVE_LEVEL = 4
# Guard expansion is a proof aid, not a historical replay loop.  If a few
# complete confirmed predecessors cannot reproduce the persisted seam, the
# level's full repair fallback is cheaper and safer than walking to the left
# one unit at a time (the EUR append exposed that pathological path).
MAX_CONFIRMED_GUARD_ATTEMPTS = 3

_RECURSIVE_RULES = {
    "classifier": "reuse_classify_l0_same_level_walks_then_final_fallback_repair_at_every_level",
    "projection": "every_confirmed_same_level_walk_including_ggdd_single_segment_turn_projects_to_one_atomic_segment_at_next_level",
    "provenance": "each higher-level segment retains source_level_local_indices_and_source_root_l0_segment_indices",
    "boundary_pending": "unconfirmed boundary fragments stop_projection_and_never_become_higher_level_segments",
    "no_reverse_mutation": "higher_level_results_do_not_modify_lower_level_final_units",
}


def _direction_token(direction: str) -> str:
    return "UP" if str(direction).lower() == "up" else "DOWN"


def _root_l0_indices(segment: Mapping[str, Any]) -> list[int]:
    """Return root-L0 provenance from a canonical recursive segment."""
    values = (
        segment.get("source_root_l0_segment_indices")
        or segment.get("source_l0_segment_indices")
        or []
    )
    if values:
        return [int(value) for value in values]
    idx = segment.get("idx")
    return [int(idx)] if idx is not None else []


def canonicalize_root_l0_segments(source_segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Create level-local, contiguous L0 atoms while retaining input metadata."""
    rows: list[dict[str, Any]] = []
    raw_indices = [
        int(source.get("idx"))
        for source in source_segments
        if isinstance(source, Mapping) and source.get("idx") is not None
    ]
    # Production MT5 normalization and the compact state both use the same
    # one-based root identity.  Raw Rust fixtures are historically zero-based;
    # translate that input once at the boundary instead of letting a zero root
    # leak into dependency closure/provenance.
    source_index_offset = 1 if raw_indices and min(raw_indices) == 0 else 0
    for local_idx, source in enumerate(source_segments, start=1):
        row = dict(source)
        source_idx = int(row.get("idx", local_idx)) + source_index_offset
        row["idx"] = int(local_idx)
        # Root identity is a publication contract, not inherited display
        # metadata.  Incremental stitching may carry a tail-local bridge name
        # such as ``seg541.540``; retaining it makes the same market rows hash
        # differently from a cold/full run and leaks local coordinates into
        # downstream signal joins.  Rebuild the canonical one-based name at
        # this boundary for every run.
        row["name"] = f"seg{local_idx}"
        row["source_level"] = "L0_input"
        row["source_level_local_indices"] = [int(source_idx)]
        row["source_root_l0_segment_indices"] = [int(source_idx)]
        row.setdefault("high", max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0))))
        row.setdefault("low", min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0))))
        if not row.get("dir"):
            row["dir"] = "UP" if float(row.get("p2", 0.0)) >= float(row.get("p1", 0.0)) else "DOWN"
        rows.append(row)
    return rows


def project_confirmed_walks_to_next_level(
    *,
    level_payload: Mapping[str, Any],
    input_segments: Sequence[Mapping[str, Any]],
    input_level: str,
    output_level: str,
) -> list[dict[str, Any]]:
    """Project confirmed same-level walks into contiguous atoms for next level.

    ``final_units`` supply the selected boundaries; the input canonical atoms
    supply the true price/time range and recursive root-L0 provenance.  Pending
    boundary fragments are intentionally absent because they are not same-level
    walks.  A walk whose lifecycle is not yet confirmed is also *not* a
    higher-level input: it remains available in ``final_units`` and the
    diagnostic/report payload for watch/display consumers, but must never be
    recursively projected or fed to BSP.  This keeps the formal level
    contract explicitly confirmed while preserving the append/replay seam in
    the lower-level classifier.
    """
    by_idx = {int(row["idx"]): dict(row) for row in input_segments if row.get("idx") is not None}
    min_input_idx = min(by_idx, default=0)
    max_input_idx = max(by_idx, default=0)
    ordered_final_units = [
        dict(row)
        for row in level_payload.get("final_units") or []
        if row.get("start_seg_idx") is not None and row.get("end_seg_idx") is not None
    ]
    ordered_final_units.sort(
        key=lambda row: (
            int(row.get("start_seg_idx", 0)),
            int(row.get("end_seg_idx", 0)),
            int(row.get("final_unit_id", 0)),
        )
    )
    all_walks = [
        dict(row)
        for row in ordered_final_units
        if str(row.get("unit_type") or "") == "walk"
    ]
    suffix_pending_units = [
        row
        for row in ordered_final_units
        if str(row.get("unit_type") or "") == "boundary_pending"
        and int(row.get("end_seg_idx", -1)) == max_input_idx
    ]
    suffix_pending_start = min(
        (int(row.get("start_seg_idx", max_input_idx + 1)) for row in suffix_pending_units),
        default=None,
    )
    middle_projection_hard_gap = [
        row
        for row in all_walks
        if bool(row.get("recursive_projection_blocked"))
        and int(row.get("start_seg_idx", -1)) > min_input_idx
        and int(row.get("end_seg_idx", -1)) < max_input_idx
    ]
    if middle_projection_hard_gap:
        return []
    projected: list[dict[str, Any]] = []
    walks = [
        row
        for row in all_walks
        if not bool(row.get("recursive_projection_blocked"))
    ]
    walks.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))

    def direct_suffix_pending_predecessor(
        walk: Mapping[str, Any],
    ) -> tuple[bool, dict[str, Any] | None]:
        """Return whether ``walk`` is immediately before the physical tail.

        A pending suffix invalidates only its direct predecessor.  Earlier
        historical walks remain confirmed; propagating one frontier flag over
        the whole level would repaint every prior atom.
        """
        if suffix_pending_start is None:
            return False, None
        walk_end = int(walk.get("end_seg_idx", -1))
        if walk_end + 1 != int(suffix_pending_start):
            return False, None
        pending = next(
            (
                row
                for row in suffix_pending_units
                if int(row.get("start_seg_idx", -1)) == int(suffix_pending_start)
            ),
            None,
        )
        return True, pending

    for walk in walks:
        source_indices = [int(value) for value in walk.get("segment_indices") or [] if int(value) in by_idx]
        if not source_indices:
            continue
        source_rows = [by_idx[value] for value in source_indices]
        unconfirmed_source_indices = [
            int(source.get("idx"))
            for source in source_rows
            if source.get("is_sure") is False
            and source.get("idx") is not None
        ]
        source_atoms_all_confirmed = not unconfirmed_source_indices
        right_suffix_pending, right_pending_unit = direct_suffix_pending_predecessor(walk)
        root_indices: list[int] = []
        for source in source_rows:
            for root_idx in _root_l0_indices(source):
                if root_idx not in root_indices:
                    root_indices.append(root_idx)
        first, last = source_rows[0], source_rows[-1]
        source_walk_direction = str(walk.get("direction") or "")
        direction = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
        # A boundary walk whose label disagrees with its net geometry is not a
        # confirmed higher-level atom.  Projecting it would manufacture a
        # wrong-direction segment and often create adjacent same-direction L1.
        if source_walk_direction != direction:
            continue
        confirmation_reasons: list[str] = []
        if unconfirmed_source_indices:
            confirmation_reasons.append("contains_unconfirmed_source_atom")
        if right_suffix_pending:
            confirmation_reasons.append("direct_physical_suffix_boundary_pending")
        is_sure = bool(source_atoms_all_confirmed and not right_suffix_pending)
        # Keep pending rows in this diagnostic projection so callers can draw
        # a revocable tail/watch segment.  The authoritative recursive loop
        # filters them through ``_formal_next_segments`` before using them as
        # the next level's input; they therefore never reach formal levels or
        # BSP despite remaining visible in the report.
        confirmation_status = "confirmed" if is_sure else "pending"
        right_pending_range = (
            [
                int(right_pending_unit.get("start_seg_idx", -1)),
                int(right_pending_unit.get("end_seg_idx", -1)),
            ]
            if right_pending_unit is not None
            else None
        )
        local_idx = len(projected) + 1
        projected.append(
            {
                "idx": int(local_idx),
                "name": f"{output_level}.{local_idx - 1}",
                "t1": str(first.get("t1", "")),
                "t2": str(last.get("t2", "")),
                "p1": float(first.get("p1", 0.0)),
                "p2": float(last.get("p2", 0.0)),
                "high": max(float(row.get("high", max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0))))) for row in source_rows),
                "low": min(float(row.get("low", min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0))))) for row in source_rows),
                "dir": _direction_token(direction),
                "direction": direction,
                "is_sure": is_sure,
                "confirmation_status": confirmation_status,
                "confirmation_reason": "+".join(confirmation_reasons) or "all_source_atoms_confirmed",
                # Compact delivery names are part of the audited contract;
                # retain the longer aliases above for compatibility.
                "source_all_atoms_sure": bool(source_atoms_all_confirmed),
                "source_followed_by_boundary_pending": bool(right_suffix_pending),
                "confirmation_state": confirmation_status,
                "source_atoms_all_confirmed": bool(source_atoms_all_confirmed),
                "source_atom_unconfirmed_indices": unconfirmed_source_indices,
                "source_walk_right_boundary_pending": bool(right_suffix_pending),
                "source_walk_right_boundary_pending_range": right_pending_range,
                "confirmation_metadata": {
                    "rule": (
                        "source_atoms_non_false_and_no_direct_physical_suffix_"
                        "boundary_pending"
                    ),
                    "status": confirmation_status,
                    "confirmation_state": confirmation_status,
                    "source_all_atoms_sure": bool(source_atoms_all_confirmed),
                    "source_followed_by_boundary_pending": bool(right_suffix_pending),
                    "source_atoms_all_confirmed": bool(source_atoms_all_confirmed),
                    "source_atom_unconfirmed_indices": unconfirmed_source_indices,
                    "direct_suffix_pending_predecessor": bool(right_suffix_pending),
                    "direct_suffix_pending_range": right_pending_range,
                },
                "source": "recursive_same_level_confirmed_walk",
                "source_level": str(input_level),
                "source_level_local_indices": source_indices,
                "source_root_l0_segment_indices": root_indices,
                "source_final_unit_id": int(walk.get("final_unit_id", -1)),
                "source_final_unit_label": str(walk.get("label") or ""),
                "source_walk_direction": source_walk_direction,
                "source_layer": str(walk.get("source_layer") or ""),
                "segment_count": int(len(source_indices)),
                "source_is_ggdd_single_segment_turn": bool(walk.get("ggdd_single_segment_turn")),
                "ggdd_single_segment_turn": bool(walk.get("ggdd_single_segment_turn")),
                "source_is_single_segment_turn": bool(
                    walk.get("ggdd_single_segment_turn") or walk.get("endpoint_single_segment_turn")
                ),
                "single_segment_turn": bool(
                    walk.get("ggdd_single_segment_turn") or walk.get("endpoint_single_segment_turn")
                ),
                "rule": "one_confirmed_same_level_walk_becomes_one_atomic_segment_at_the_next_level",
            }
        )
    return projected


def _formal_next_segments(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return only explicitly confirmed rows eligible for recursion/publication.

    Pending terminal/tail projections stay in the per-level report for
    watch/display diagnostics, but the recursive state machine and the formal
    sidepath bundle must consume a confirmed-only sequence.  Missing
    ``is_sure`` is retained for backward-compatible compact fixtures; only an
    explicit ``False`` is an unconfirmed lifecycle state.
    """
    return [
        dict(row)
        for row in rows
        if isinstance(row, Mapping) and row.get("is_sure") is not False
    ]


def _validate_recursive_level(
    *,
    level_payload: Mapping[str, Any],
    input_segments: Sequence[Mapping[str, Any]],
    next_segments: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    units = [dict(row) for row in level_payload.get("final_units") or []]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])))
    by_idx = {int(row["idx"]): row for row in input_segments if row.get("idx") is not None}
    min_input_idx = min(by_idx, default=0)
    max_input_idx = max(by_idx, default=0)
    walks = [row for row in units if str(row.get("unit_type") or "") == "walk"]
    historical_prefix_excluded = [
        row
        for row in units
        if (
            str(row.get("unit_type") or "") == "historical_prefix_residual"
            and bool(row.get("historical_prefix_excluded"))
            and int(row.get("start_seg_idx", -1)) == min_input_idx
            and int(row.get("end_seg_idx", -1)) < max_input_idx
        )
    ]
    residuals = [
        row
        for row in units
        if str(row.get("unit_type") or "") not in {"walk", "boundary_pending"}
        and row not in historical_prefix_excluded
    ]
    pending_positions = [
        pos for pos, row in enumerate(units) if str(row.get("unit_type") or "") == "boundary_pending"
    ]
    walk_positions = [pos for pos, row in enumerate(units) if str(row.get("unit_type") or "") == "walk"]
    first_walk_pos = min(walk_positions, default=len(units))
    last_walk_pos = max(walk_positions, default=-1)
    internal_pending_positions = [
        pos for pos in pending_positions if first_walk_pos < pos < last_walk_pos
    ]
    illegal_counts = [
        int(row.get("final_unit_id", -1))
        for row in walks
        if not (
            (int(row.get("segment_count") or 0) >= 3 and int(row.get("segment_count") or 0) % 2 == 1)
            or (
                int(row.get("segment_count") or 0) == 1
                and bool(row.get("ggdd_single_segment_turn") or row.get("endpoint_single_segment_turn"))
            )
        )
    ]
    same_direction = [
        [int(left.get("final_unit_id", -1)), int(right.get("final_unit_id", -1))]
        for left, right in zip(walks, walks[1:])
        if str(left.get("direction") or "") == str(right.get("direction") or "")
    ]
    projected_directions = [str(row.get("direction") or "") for row in next_segments]
    projection_sequence_valid = all(
        left != right for left, right in zip(projected_directions, projected_directions[1:])
    )
    by_idx = {int(row["idx"]): row for row in input_segments if row.get("idx") is not None}
    hard_gap_rows = [
        row
        for row in walks
        if bool(row.get("recursive_projection_blocked"))
        and int(row.get("start_seg_idx", -1)) > min_input_idx
        and int(row.get("end_seg_idx", -1)) < max_input_idx
    ]
    hard_gap_ids = [int(row.get("final_unit_id", -1)) for row in hard_gap_rows]
    suffix_pending_starts = [
        int(row.get("start_seg_idx", max_input_idx + 1))
        for row in units
        if str(row.get("unit_type") or "") == "boundary_pending"
        and int(row.get("end_seg_idx", -1)) == max_input_idx
    ]
    coverage_counts: dict[int, int] = {}
    for unit in units:
        for value in unit.get("segment_indices") or []:
            idx = int(value)
            coverage_counts[idx] = coverage_counts.get(idx, 0) + 1
    input_indices = set(by_idx)
    covered_indices = set(coverage_counts)
    missing_indices = sorted(input_indices - covered_indices)
    unknown_indices = sorted(covered_indices - input_indices)
    duplicate_indices = sorted(idx for idx, count in coverage_counts.items() if count > 1)
    exact_input_coverage = not missing_indices and not unknown_indices and not duplicate_indices
    nonprojectable_ids: list[int] = []
    if hard_gap_ids:
        nonprojectable_ids = [int(row.get("final_unit_id", -1)) for row in walks]
    else:
        for walk in walks:
            if bool(walk.get("recursive_projection_blocked")):
                nonprojectable_ids.append(int(walk.get("final_unit_id", -1)))
                continue
            indices = [int(value) for value in walk.get("segment_indices") or [] if int(value) in by_idx]
            if not indices:
                nonprojectable_ids.append(int(walk.get("final_unit_id", -1)))
                continue
            # A walk containing an explicitly unconfirmed source atom, or the
            # direct predecessor of a physical suffix-pending unit, remains a
            # watch/display diagnostic and is intentionally omitted from the
            # formal next-level projection.
            if any(by_idx[idx].get("is_sure") is False for idx in indices):
                nonprojectable_ids.append(int(walk.get("final_unit_id", -1)))
                continue
            if any(int(indices[-1]) + 1 == start for start in suffix_pending_starts):
                nonprojectable_ids.append(int(walk.get("final_unit_id", -1)))
                continue
            first, last = by_idx[indices[0]], by_idx[indices[-1]]
            geometry = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
            if str(walk.get("direction") or "") != geometry:
                nonprojectable_ids.append(int(walk.get("final_unit_id", -1)))
    nonprojectable_rows = [row for row in walks if int(row.get("final_unit_id", -1)) in nonprojectable_ids]
    only_edge_nonprojectable = (
        False
        if hard_gap_ids
        else all(
            int(row.get("start_seg_idx", -1)) == min_input_idx
            or int(row.get("end_seg_idx", -1)) == max_input_idx
            or any(
                int(row.get("end_seg_idx", -1)) + 1 == int(start)
                for start in suffix_pending_starts
            )
            for row in nonprojectable_rows
        )
    )
    return {
        "no_internal_residual": not residuals,
        "boundary_pending_only_at_edges": not internal_pending_positions,
        "no_internal_pending_gap": not internal_pending_positions,
        "confirmed_plus_pending_exactly_covers_input": bool(exact_input_coverage),
        "missing_input_segment_indices": missing_indices,
        "duplicate_input_segment_indices": duplicate_indices,
        "unknown_input_segment_indices": unknown_indices,
        "internal_boundary_pending_positions": internal_pending_positions,
        "no_even_confirmed_unit": not illegal_counts,
        "no_same_direction_adjacent_walk": not same_direction,
        "l1_projection_sequence_valid": bool(projection_sequence_valid),
        "projected_count_matches_final_walks": int(len(next_segments)) == len(walks) - len(nonprojectable_ids),
        "projected_direction_matches_source_walk": all(
            str(row.get("direction") or "") == str(row.get("source_walk_direction") or "")
            for row in next_segments
        ),
        "skipped_nonprojectable_walk_count": len(nonprojectable_ids),
        "nonprojectable_walk_ids": nonprojectable_ids,
        "only_edge_nonprojectable_walks": only_edge_nonprojectable,
        "recursive_projection_hard_gap_count": len(hard_gap_ids),
        "recursive_projection_hard_gap_ids": hard_gap_ids,
        "boundary_pending_count": int(len(pending_positions)),
        "historical_prefix_excluded_count": int(len(historical_prefix_excluded)),
        "historical_prefix_excluded_ranges": [
            [int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))]
            for row in historical_prefix_excluded
        ],
        "excluded_count": int(len(historical_prefix_excluded)),
        "excluded_ranges": [
            [int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))]
            for row in historical_prefix_excluded
        ],
        "final_residual_count": int(len(residuals)),
        "allowed_single_segment_turn_count": int(
            sum(
                int(row.get("segment_count") or 0) == 1
                and bool(row.get("ggdd_single_segment_turn") or row.get("endpoint_single_segment_turn"))
                for row in walks
            )
        ),
        "illegal_unit_ids": illegal_counts,
        "same_direction_adjacent_pairs": same_direction,
    }


def _mark_recursive_projection_blocked(
    unit: Mapping[str, Any],
    *,
    reason: str,
    issue_types: Sequence[str] = (),
    side: str = "middle",
) -> bool:
    """Keep a historical walk locally while preventing recursive promotion."""
    row = dict(unit)
    if str(row.get("unit_type") or "") != "walk":
        return False
    if bool(row.get("recursive_projection_blocked")):
        return False
    normalized_issues = list(dict.fromkeys(str(item) for item in issue_types if str(item)))
    row.update(
        {
            "recursive_projection_blocked": True,
            "recursive_projection_block_reason": str(reason),
            "recursive_projection_block_side": str(side),
            "is_sure": False,
        }
    )
    if normalized_issues:
        row["recursive_projection_block_issue_types"] = normalized_issues
    unit.clear()  # type: ignore[attr-defined]
    unit.update(row)  # type: ignore[attr-defined]
    return True


def _demote_edge_direction_mismatches_to_pending(
    units: Sequence[Mapping[str, Any]],
    *,
    input_segments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Keep a provably wrong edge walk out of the next recursive level.

    At an unfinished input edge the honest state is pending, not a confirmed
    walk whose declared direction contradicts its endpoints.  This does not
    move any boundary; it only prevents an abnormal edge group from being
    published or recursively promoted.
    """
    by_idx = {int(row["idx"]): row for row in input_segments if row.get("idx") is not None}
    max_idx = max(by_idx, default=0)
    normalized: list[dict[str, Any]] = []
    for source in units:
        row = dict(source)
        if str(row.get("unit_type") or "") != "walk":
            normalized.append(row)
            continue
        indices = [int(value) for value in row.get("segment_indices") or [] if int(value) in by_idx]
        if not indices:
            normalized.append(row)
            continue
        first, last = by_idx[indices[0]], by_idx[indices[-1]]
        geometry = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
        is_edge = int(row.get("start_seg_idx", -1)) == 1 or int(row.get("end_seg_idx", -1)) == max_idx
        if is_edge and str(row.get("direction") or "") != geometry:
            if int(row.get("end_seg_idx", -1)) == max_idx:
                row.update(
                    {
                        "unit_type": "boundary_pending",
                        "source_layer": "recursive_edge_direction_pending",
                        "boundary_pending_reason": "declared_direction_disagrees_with_endpoint_geometry",
                        "geometric_direction": geometry,
                    }
                )
            else:
                _mark_recursive_projection_blocked(
                    row,
                    reason="non_suffix_edge_direction_mismatch",
                    issue_types=("net_direction_mismatch",),
                    side="prefix" if int(row.get("start_seg_idx", -1)) == 1 else "sequence_edge",
                )
        normalized.append(row)
    return normalized


def _normalize_boundary_units_after_fallback(
    units: Sequence[Mapping[str, Any]],
    *,
    audit: Mapping[str, Any] | None,
    input_segments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Quarantine unconfirmed edge walks before recursive projection.

    The fallback solver is allowed to repair the interior, but only an
    unresolved physical suffix is unfinished input.  Promoting that suffix to
    the next level creates an edge singleton that the recursive contract
    explicitly rejects.  Historical prefix endpoint-only failures remain
    walks and may project; other non-suffix failures remain visible locally
    but are marked projection-blocked.  Middle singleton turns retain their
    provenance unless they are exposed as a non-suffix edge singleton.

    No coverage or provenance field is removed from a demoted or blocked unit.
    Only a physical suffix becomes ``boundary_pending``; blocked historical
    walks remain in ``final_units`` while projection ignores them.
    """
    normalized = [dict(row) for row in units]
    if not normalized:
        return normalized
    max_input_idx = max(
        (int(row.get("idx")) for row in input_segments if row.get("idx") is not None),
        default=0,
    )
    min_input_idx = min(
        (int(row.get("idx")) for row in input_segments if row.get("idx") is not None),
        default=0,
    )
    audit_rows = [
        dict(row)
        for row in (dict(audit or {}).get("unit_audits") or [])
        if isinstance(row, Mapping)
    ]

    source_by_idx = {
        int(row.get("idx")): dict(row)
        for row in input_segments
        if isinstance(row, Mapping) and row.get("idx") is not None
    }

    # Lifecycle confirmation is causal at the frontier.  A false source atom
    # in a physical suffix walk is not legal historical structure and must be
    # carried as one pending edge.  The same false atom inside the historical
    # body is *not* converted into an internal pending gap: keep the walk for
    # audit/provenance but block only its recursive promotion.
    for row in normalized:
        if str(row.get("unit_type") or "") != "walk":
            continue
        source_indices = [
            int(value)
            for value in row.get("segment_indices") or []
            if int(value) in source_by_idx
        ]
        false_source_indices = [
            int(value)
            for value in source_indices
            if source_by_idx[value].get("is_sure") is False
        ]
        if not false_source_indices:
            continue
        start = int(row.get("start_seg_idx", -1))
        end = int(row.get("end_seg_idx", -1))
        if end == max_input_idx:
            original_layer = str(row.get("source_layer") or "")
            row.update(
                {
                    "unit_type": "boundary_pending",
                    "is_sure": False,
                    "boundary_pending_side": "both" if start == min_input_idx else "suffix",
                    "boundary_pending_reason": "contains_unconfirmed_source_atom_at_physical_suffix",
                    "boundary_pending_original_unit_type": "walk",
                    "boundary_pending_source_atom_indices": false_source_indices,
                    "boundary_pending_original_source_layer": original_layer,
                }
            )
            row.pop("recursive_projection_blocked", None)
            row.pop("recursive_projection_block_reason", None)
            row.pop("recursive_projection_block_issue_types", None)
            continue
        _mark_recursive_projection_blocked(
            row,
            reason="contains_unconfirmed_source_atom_outside_physical_suffix",
            issue_types=("contains_unconfirmed_source_atom",),
            side="prefix" if start == min_input_idx else "middle",
        )
        row["recursive_projection_block_source_atom_indices"] = false_source_indices

    for row in normalized:
        if str(row.get("unit_type") or "") != "boundary_pending":
            continue
        start = int(row.get("start_seg_idx", -1))
        end = int(row.get("end_seg_idx", -1))
        if start != min_input_idx or end >= max_input_idx:
            continue
        original_reason = str(row.get("boundary_pending_reason") or "")
        original_side = str(row.get("boundary_pending_side") or "")
        original_source_layer = str(row.get("source_layer") or "")
        row.update(
            {
                "unit_type": "historical_prefix_residual",
                "historical_prefix_excluded": True,
                "historical_prefix_original_boundary_pending_reason": original_reason,
                "historical_prefix_original_boundary_pending_side": original_side,
                "historical_prefix_original_source_layer": original_source_layer,
                "source_layer": "historical_prefix_residual",
            }
        )
        row.pop("boundary_pending_side", None)
        row.pop("boundary_pending_reason", None)
        row.pop("boundary_pending_original_unit_type", None)
    failed_suffix_ids = {
        int(row.get("final_unit_id", -1))
        for row in audit_rows
        if str(row.get("status") or "") == "fail"
        and int(row.get("end_seg_idx", -1)) == max_input_idx
    }
    def _demote(unit: Mapping[str, Any], reasons: Sequence[str]) -> bool:
        """Demote one confirmed edge walk without touching provenance."""
        row = dict(unit)
        if str(row.get("unit_type") or "") != "walk":
            return False
        start = int(row.get("start_seg_idx", -1))
        end = int(row.get("end_seg_idx", -1))
        if end != max_input_idx:
            return _mark_recursive_projection_blocked(
                unit,
                reason="non_suffix_sequence_edge_singleton",
                issue_types=("single_segment_turn",),
                side="prefix" if start == 1 else "sequence_edge",
            )
        side = "both" if start == 1 else "suffix"
        row.update(
            {
                "unit_type": "boundary_pending",
                "is_sure": False,
                "boundary_pending_side": side,
                "boundary_pending_reason": "+".join(str(item) for item in reasons),
                "boundary_pending_original_unit_type": "walk",
            }
        )
        unit.clear()  # type: ignore[attr-defined]
        unit.update(row)  # type: ignore[attr-defined]
        return True

    # Capture the edge singleton exception from the original fallback result.
    # It is applied once after physical failures; this keeps the established
    # middle-singleton behavior while allowing the fixpoint below to handle a
    # newly exposed true one-source-segment split.
    initial_walk_positions = [
        pos
        for pos, row in enumerate(normalized)
        if str(row.get("unit_type") or "") == "walk"
    ]
    initial_singleton_positions: set[int] = set()
    if initial_walk_positions:
        for pos in {initial_walk_positions[0], initial_walk_positions[-1]}:
            row = normalized[pos]
            if bool(
                row.get("single_segment_turn")
                or row.get("ggdd_single_segment_turn")
                or row.get("endpoint_single_segment_turn")
            ):
                initial_singleton_positions.add(pos)

    # Phase 1: audit failures are physical edge evidence and are demoted
    # before looking at the resulting first/last confirmed walk.  The old
    # implementation selected singleton edges from the pre-demotion list;
    # that allowed a newly exposed fallback A/B split (for example seed1's
    # L1 seg0 [6]) to leak into the next recursive level.
    for row in normalized:
        unit_id = int(row.get("final_unit_id", -1))
        if unit_id in failed_suffix_ids and str(row.get("unit_type") or "") == "walk":
            _demote(row, ("fallback_audit_edge_failure",))

    # A failed historical walk is still useful for the current level.  Only a
    # physical suffix is unfinished input; prefix and middle failures stay
    # visible locally but are explicitly barred from recursive promotion.
    for audit_row in audit_rows:
        if str(audit_row.get("status") or "") != "fail":
            continue
        unit_id = int(audit_row.get("final_unit_id", -1))
        row = next(
            (
                item
                for item in normalized
                if int(item.get("final_unit_id", -1)) == unit_id
                and str(item.get("unit_type") or "") == "walk"
            ),
            None,
        )
        if row is None:
            continue
        start = int(row.get("start_seg_idx", -1))
        end = int(row.get("end_seg_idx", -1))
        issue_types = [str(item) for item in audit_row.get("issue_types") or []]
        if end == max_input_idx:
            continue
        if classify_final_walk_issue_severity(
            audit_row,
            input_segment_count=len(input_segments),
        ) == "minor_endpoint_deviation":
            # A one-segment endpoint displacement is a visible audit finding,
            # not evidence that this confirmed historical walk is unsafe to
            # project.  Keep its coverage/provenance and allow one next-level
            # atom; only severe failures are projection-blocked below.
            continue
        if start == 1 and set(issue_types) == {"endpoint_not_at_required_extremes"}:
            row.update(
                {
                    "left_boundary_clipped": True,
                    "left_boundary_clipped_reason": "historical_prefix_endpoint_only_failure",
                    "left_boundary_clipped_issue_types": issue_types,
                }
            )
            continue
        _mark_recursive_projection_blocked(
            row,
            reason="non_suffix_audit_failure",
            issue_types=issue_types or ("audit_failure",),
            side="prefix" if start == 1 else "middle",
        )

    # Preserve the established edge-singleton rule for the edge that was
    # already visible in the original fallback result.  This intentionally
    # runs once; any newly exposed edge is handled by the strict one-source
    # segment fixpoint below.
    for pos in sorted(initial_singleton_positions):
        if str(normalized[pos].get("unit_type") or "") == "walk":
            _demote(
                normalized[pos],
                ("confirmed_sequence_edge_single_segment_turn",),
            )

    # Phase 2: after every physical edge failure has been normalized, recompute
    # the first and last *currently confirmed* walk.  If either is a declared
    # single-segment exception, demote or block it and repeat.  This converges because
    # each pass only changes a walk to pending; middle singleton turns are
    # never examined and therefore keep their coverage/provenance.
    while True:
        walk_positions = [
            pos
            for pos, row in enumerate(normalized)
            if str(row.get("unit_type") or "") == "walk"
            and not bool(row.get("recursive_projection_blocked"))
        ]
        singleton_edge_positions: set[int] = set()
        if walk_positions:
            for pos in {walk_positions[0], walk_positions[-1]}:
                row = normalized[pos]
                try:
                    segment_count = int(row.get("segment_count"))
                except (TypeError, ValueError):
                    segment_count = len(row.get("segment_indices") or [])
                # ``single_segment_turn`` is also used for a two-atom
                # geometric turn.  Boundary normalization only demotes the
                # true one-source-segment exception; this preserves the
                # middle/synthetic two-atom fixture while catching seed1's
                # fallback A/B split whose source is exactly ``[6]``.
                is_one_segment = segment_count == 1
                if is_one_segment and bool(
                    row.get("single_segment_turn")
                    or row.get("ggdd_single_segment_turn")
                    or row.get("endpoint_single_segment_turn")
                ):
                    singleton_edge_positions.add(pos)
        changed = False
        for pos in sorted(singleton_edge_positions):
            row = normalized[pos]
            changed = _demote(
                row,
                ("confirmed_sequence_edge_single_segment_turn",),
            ) or changed
        if not changed:
            break
    return normalized


def _classify_recursive_level(
    current_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    level_name: str,
) -> dict[str, Any]:
    """Classify one recursive level using the canonical shared rule flow."""
    next_level_name = f"L{int(str(level_name).lstrip('L') or 0) + 1}"
    level_started = perf_counter()
    classifier_started = perf_counter()
    base_payload = classify_l0_same_level_walks(
        current_segments,
        symbol=symbol,
        base_level=level_name,
    )
    classifier_ms = (perf_counter() - classifier_started) * 1000.0
    repair_started = perf_counter()
    fallback = repair_final_same_level_walks(base_payload)
    repair_ms = (perf_counter() - repair_started) * 1000.0
    payload = dict(base_payload)
    payload["pre_fallback_final_units"] = [dict(row) for row in base_payload.get("final_units") or []]
    payload["final_units"] = _demote_edge_direction_mismatches_to_pending(
        fallback.get("final_units") or [],
        input_segments=current_segments,
    )
    payload["final_units"] = _normalize_boundary_units_after_fallback(
        payload["final_units"],
        audit=fallback.get("audit"),
        input_segments=current_segments,
    )
    payload["fallback_repair"] = {
        key: fallback[key]
        for key in ("schema_version", "rules", "before_audit", "after_audit", "repairs")
    }
    projection_started = perf_counter()
    next_segments = project_confirmed_walks_to_next_level(
        level_payload=payload,
        input_segments=current_segments,
        input_level=level_name,
        output_level=next_level_name,
    )
    formal_next_segments = _formal_next_segments(next_segments)
    projection_ms = (perf_counter() - projection_started) * 1000.0
    return {
        "level": level_name,
        "next_level": next_level_name,
        "input_segment_count": int(len(current_segments)),
        "output_segment_count": int(len(formal_next_segments)),
        "validation": _validate_recursive_level(
            level_payload=payload,
            input_segments=current_segments,
            next_segments=formal_next_segments,
        ),
        "payload": payload,
        "next_segments": next_segments,
        "formal_next_segments": formal_next_segments,
        "timings_ms": {
            "classifier": round(classifier_ms, 3),
            "fallback_repair": round(repair_ms, 3),
            "projection": round(projection_ms, 3),
            "total": round((perf_counter() - level_started) * 1000.0, 3),
        },
    }


def _classify_l0_global_tail_entry(
    current_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    level_name: str,
    guard_root_start: int,
    global_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an L0 suffix from a global classifier frontier.

    L0 center/stage1 discovery is stateful: classifying only raw rows after a
    seam can create a new local center family even when the persisted prefix is
    unchanged.  Run the inexpensive global discovery once, then retain only
    the complete tail units for local fallback repair/projection.  This keeps
    the published prefix stitched while preserving the classifier's global
    temporal context.
    """
    level_started = perf_counter()
    if global_payload is None:
        classifier_started = perf_counter()
        global_payload = classify_l0_same_level_walks(
            current_segments,
            symbol=symbol,
            base_level=level_name,
        )
        classifier_ms = (perf_counter() - classifier_started) * 1000.0
    else:
        classifier_ms = 0.0

    # ``guard_root_start`` is a root-L0 coordinate.  Use it only to locate the
    # affected rows; all classifier boundaries below are local to this level.
    source_rows = [
        dict(row)
        for row in current_segments
        if _row_overlaps_root(row, int(guard_root_start))
    ]
    if not source_rows:
        source_rows = [dict(row) for row in current_segments]
    first_local_idx = min(
        (
            int(row["idx"])
            for row in source_rows
            if row.get("idx") is not None
        ),
        default=1,
    )
    # The helper receives a complete unit boundary.  If the caller supplied a
    # root inside a global unit, move to that unit's actual start rather than
    # manufacturing a partial coverage row.
    global_units = [
        dict(row)
        for row in global_payload.get("final_units") or []
        if isinstance(row, Mapping)
    ]
    first_unit = next(
        (
            row for row in global_units
            if int(row.get("end_seg_idx", -1)) >= int(first_local_idx)
        ),
        None,
    )
    if first_unit is not None:
        first_local_idx = int(first_unit.get("start_seg_idx", first_local_idx))
        source_rows = [
            dict(row)
            for row in current_segments
            if row.get("idx") is not None and int(row["idx"]) >= first_local_idx
        ]
    if not source_rows:
        source_rows = [dict(row) for row in current_segments]
        first_local_idx = min(
            (
                int(row["idx"])
                for row in source_rows
                if row.get("idx") is not None
            ),
            default=1,
        )

    tail_input = _reindex_rows(source_rows)
    local_offset = int(first_local_idx) - 1
    tail_units_source = [
        row for row in global_units
        if int(row.get("end_seg_idx", -1)) >= int(first_local_idx)
    ]
    tail_units = _reindex_units(
        tail_units_source,
        segment_offset=-local_offset,
        unit_offset=0,
    )
    tail_payload: dict[str, Any] = {
        "base_level": str(level_name),
        "segments": tail_input,
        "final_units": tail_units,
    }
    repair_started = perf_counter()
    fallback = repair_final_same_level_walks(tail_payload)
    repair_ms = (perf_counter() - repair_started) * 1000.0
    payload = dict(global_payload)
    payload["segments"] = tail_input
    payload["classifier_segments"] = [
        dict(row) for row in (global_payload.get("segments") or [])
        if isinstance(row, Mapping)
    ]
    payload["classifier_final_units"] = [
        dict(row) for row in (global_payload.get("final_units") or [])
        if isinstance(row, Mapping)
    ]
    payload["pre_fallback_final_units"] = [dict(row) for row in tail_units]
    payload["final_units"] = _demote_edge_direction_mismatches_to_pending(
        fallback.get("final_units") or [],
        input_segments=tail_input,
    )
    payload["final_units"] = _normalize_boundary_units_after_fallback(
        payload["final_units"],
        audit=fallback.get("audit"),
        input_segments=tail_input,
    )
    payload["fallback_repair"] = {
        key: fallback[key]
        for key in ("schema_version", "rules", "before_audit", "after_audit", "repairs")
    }
    next_level_name = f"L{int(str(level_name).lstrip('L') or 0) + 1}"
    projection_started = perf_counter()
    next_segments = project_confirmed_walks_to_next_level(
        level_payload=payload,
        input_segments=tail_input,
        input_level=level_name,
        output_level=next_level_name,
    )
    formal_next_segments = _formal_next_segments(next_segments)
    projection_ms = (perf_counter() - projection_started) * 1000.0
    return {
        "level": level_name,
        "next_level": next_level_name,
        "input_segment_count": len(tail_input),
        "output_segment_count": len(formal_next_segments),
        "validation": _validate_recursive_level(
            level_payload=payload,
            input_segments=tail_input,
            next_segments=formal_next_segments,
        ),
        "payload": payload,
        "next_segments": next_segments,
        "formal_next_segments": formal_next_segments,
        "timings_ms": {
            "classifier": round(classifier_ms, 3),
            "fallback_repair": round(repair_ms, 3),
            "projection": round(projection_ms, 3),
            "total": round((perf_counter() - level_started) * 1000.0, 3),
        },
    }


def _stable_unit_geometry_signature(
    row: Mapping[str, Any],
    *,
    root_range: tuple[int, int] | None = None,
) -> tuple[Any, ...]:
    """Return the persisted structural identity of one final unit.

    The classifier's global (pre-fallback) partition is allowed to carry
    different labels/source diagnostics.  Those are not seam evidence.  Root
    coverage, direction, unit kind, segment cardinality and endpoint geometry
    are the evidence that a frozen prefix is still the same partition.
    """
    root_range = root_range or _segment_root_range(row) or (None, None)
    segment_indices = tuple(
        int(value)
        for value in (row.get("segment_indices") or [])
        if value is not None
    )
    def number(*keys: str) -> Any:
        for key in keys:
            if row.get(key) is not None:
                return row.get(key)
        return None
    return (
        root_range,
        segment_indices,
        str(row.get("unit_type") or ""),
        str(row.get("direction") or ""),
        int(row.get("segment_count") or len(segment_indices) or 0),
        number("start_price", "p1"),
        number("end_price", "p2"),
        number("high"),
        number("low"),
    )


def _compare_global_base_stable_prefix(
    old_entry: Mapping[str, Any],
    global_payload: Mapping[str, Any],
    *,
    seam_root_start: int,
) -> tuple[bool, dict[str, Any]]:
    """Compare the global base partition with the persisted frozen prefix.

    This is deliberately stricter than the one-unit guard check.  If the
    classifier has repartitioned *any* unit wholly before the live seam, a
    suffix-only fallback repair is not proof-safe: endpoint repair can move
    the boundary again.  The caller then repairs this compact level in full,
    while keeping the lower-level input and all other symbols incremental.
    """
    old_payload = old_entry.get("payload") or {}
    persisted_base_units = old_payload.get("pre_fallback_final_units")
    if not isinstance(persisted_base_units, list):
        # Backward-compatible read of states written before the base frontier
        # was persisted.  New states always take the pre-fallback partition.
        persisted_base_units = old_payload.get("final_units") or []
    old_units = [
        dict(row)
        for row in persisted_base_units
        if isinstance(row, Mapping)
    ]
    base_units = [
        dict(row)
        for row in global_payload.get("final_units") or []
        if isinstance(row, Mapping)
    ]
    base_segments = {
        int(row["idx"]): row
        for row in global_payload.get("segments") or []
        if isinstance(row, Mapping) and row.get("idx") is not None
    }
    def unit_root_range(unit: Mapping[str, Any]) -> tuple[int, int] | None:
        existing = _segment_root_range(unit)
        if existing is not None:
            return existing
        roots: list[int] = []
        for value in unit.get("segment_indices") or []:
            try:
                segment = base_segments.get(int(value))
            except (TypeError, ValueError):
                segment = None
            if segment is not None:
                roots.extend(_root_l0_indices(segment))
        if roots:
            return min(roots), max(roots)
        start, end = unit.get("start_seg_idx"), unit.get("end_seg_idx")
        try:
            if start is not None and end is not None:
                return int(start), int(end)
        except (TypeError, ValueError):
            pass
        return None
    def before_seam(unit: Mapping[str, Any]) -> bool:
        span = unit_root_range(unit)
        return span is not None and int(span[1]) < int(seam_root_start)
    old_frozen = [row for row in old_units if before_seam(row)]
    base_frozen = [row for row in base_units if before_seam(row)]
    if len(old_frozen) != len(base_frozen):
        return False, {
            "reason": "unit_count_changed",
            "old_unit_count": len(old_frozen),
            "base_unit_count": len(base_frozen),
        }
    for position, (old_row, base_row) in enumerate(zip(old_frozen, base_frozen)):
        old_span = _segment_root_range(old_row)
        base_span = unit_root_range(base_row)
        old_sig = _stable_unit_geometry_signature(old_row, root_range=old_span)
        base_sig = _stable_unit_geometry_signature(base_row, root_range=base_span)
        if old_sig == base_sig:
            continue
        return False, {
            "reason": "unit_geometry_changed",
            "unit_position": int(position),
            "old_range": list(old_span) if old_span else None,
            "base_range": list(base_span) if base_span else None,
            "old_signature": list(old_sig),
            "base_signature": list(base_sig),
        }
    return True, {
        "reason": "stable_prefix_equal",
        "unit_count": len(old_frozen),
    }


def _classify_global_full_repair_entry(
    current_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    level_name: str,
    global_payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Repair one compact level globally after its frozen base changed.

    This is a level-local safety valve, not a symbol/input full fallback.  A
    global classifier pass preserves the complete historical context; only
    the fallback partition repair is widened to the whole compact level.
    """
    level_started = perf_counter()
    payload = dict(global_payload)
    base_units = [dict(row) for row in global_payload.get("final_units") or []]
    payload["classifier_final_units"] = [dict(row) for row in base_units]
    payload["pre_fallback_final_units"] = base_units
    repair_started = perf_counter()
    fallback = repair_final_same_level_walks(global_payload)
    repair_ms = (perf_counter() - repair_started) * 1000.0
    payload["final_units"] = _demote_edge_direction_mismatches_to_pending(
        fallback.get("final_units") or [],
        input_segments=current_segments,
    )
    payload["final_units"] = _normalize_boundary_units_after_fallback(
        payload["final_units"],
        audit=fallback.get("audit"),
        input_segments=current_segments,
    )
    payload["fallback_repair"] = {
        key: fallback[key]
        for key in ("schema_version", "rules", "before_audit", "after_audit", "repairs")
    }
    next_level_name = f"L{int(str(level_name).lstrip('L') or 0) + 1}"
    projection_started = perf_counter()
    next_segments = project_confirmed_walks_to_next_level(
        level_payload=payload,
        input_segments=current_segments,
        input_level=level_name,
        output_level=next_level_name,
    )
    formal_next_segments = _formal_next_segments(next_segments)
    projection_ms = (perf_counter() - projection_started) * 1000.0
    return {
        "level": level_name,
        "next_level": next_level_name,
        "input_segment_count": int(len(current_segments)),
        "output_segment_count": len(formal_next_segments),
        "validation": _validate_recursive_level(
            level_payload=payload,
            input_segments=current_segments,
            next_segments=formal_next_segments,
        ),
        "payload": payload,
        "next_segments": next_segments,
        "formal_next_segments": formal_next_segments,
        "timings_ms": {
            "classifier": 0.0,
            "fallback_repair": round(repair_ms, 3),
            "projection": round(projection_ms, 3),
            "total": round((perf_counter() - level_started) * 1000.0, 3),
        },
    }


def classify_same_level_recursive(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    max_level: int = 4,
) -> dict[str, Any]:
    """Run the accepted same-level rule flow recursively from L0 through L4.

    ``max_level=4`` means: classify L0, L1, L2 and L3, producing candidate
    segments through L4.  If a level has fewer than three confirmed atoms or
    only boundary-pending residue, recursion stops honestly; it does not create
    a synthetic higher-level segment.
    """
    target_level = int(max_level)
    if not MIN_RECURSIVE_LEVEL <= target_level <= MAX_RECURSIVE_LEVEL:
        raise ValueError(
            f"max_level must be between L{MIN_RECURSIVE_LEVEL} and L{MAX_RECURSIVE_LEVEL}; "
            "this project intentionally does not materialize L5 or above"
        )
    current_level = 0
    current_segments = canonicalize_root_l0_segments(l0_segments)
    levels: list[dict[str, Any]] = []

    while current_level < target_level:
        level_name = f"L{current_level}"
        if not current_segments:
            break
        entry = _classify_recursive_level(current_segments, symbol=symbol, level_name=level_name)
        levels.append(entry)
        # The classifier/report contract retains the pending predecessor as a
        # white-line diagnostic atom so append-prefix replay can confirm it
        # causally later.  Publication adapters use ``formal_next_segments``
        # and never expose that row as an official higher-level segment.
        next_segments = entry.get("next_segments") or []
        if not next_segments:
            break
        current_segments = next_segments
        current_level += 1

    return {
        "schema_version": "same_level_recursive_l0_to_l4_v2",
        "symbol": str(symbol),
        "requested_max_level": int(target_level),
        "rules": dict(_RECURSIVE_RULES),
        "levels": levels,
        "highest_materialized_level": f"L{len(levels)}" if levels and levels[-1]["output_segment_count"] else levels[-1]["level"] if levels else "L0",
    }


def classify_l0_to_l4(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
) -> dict[str, Any]:
    """Stable production facade: analyze L0 and materialize at most L4."""
    return classify_same_level_recursive(
        l0_segments,
        symbol=symbol,
        max_level=MAX_RECURSIVE_LEVEL,
    )


# ---------------------------------------------------------------------------
# Authoritative full/incremental entry point
# ---------------------------------------------------------------------------

_STATE_SCHEMA_VERSION = "same_level_sidepath_state_v4"
_ROOT_INDEX_BASE = 1
_STATE_EPHEMERAL_BINDING_KEYS = frozenset({"current_manifest_revision"})


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _revision(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _segment_root_range(row: Mapping[str, Any]) -> tuple[int, int] | None:
    roots = _root_l0_indices(row)
    if not roots:
        return None
    return min(roots), max(roots)


def _state_input_prefix_revisions(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    # Root rows from Rust and the stitched sidepath may carry different
    # derived source fields.  Canonicalize the complete sequence first so
    # one-based idx/name/source provenance are regenerated identically, then
    # hash the full canonical row (including geometry and lifecycle flags).
    canonical_rows = canonicalize_root_l0_segments(rows)
    return [
        _revision(
            {
                **dict(row),
                "idx": index,
                "name": f"seg{index}",
            }
        )
        for index, row in enumerate(canonical_rows, start=1)
    ]


def canonical_input_revision(rows: Sequence[Mapping[str, Any]]) -> str:
    """Hash canonical root identities for state/manifest binding."""
    return _revision(_state_input_prefix_revisions(rows))


def bind_market_input_revision(
    state: Mapping[str, Any],
    market_input_revision: str,
) -> dict[str, Any]:
    """Bind the causal closed-Kline revision to a compact state."""
    bound = dict(state)
    bound["market_input_revision"] = str(market_input_revision or "")
    core = {
        key: value
        for key, value in bound.items()
        if key != "revision" and key not in _STATE_EPHEMERAL_BINDING_KEYS
    }
    bound["revision"] = _revision(core)
    return bound


def _terminal_input_lifecycle_change_is_append_safe(
    state: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    previous_count: int,
) -> bool:
    """Allow only the live root atom's confirmation flag to change on append.

    MT5/Rust can promote the last closed L0 atom from ``is_sure=False`` to
    ``True`` once the next bars arrive.  That is expected frontier lifecycle,
    not a mutation of a frozen prefix.  Every other terminal-field change (and
    any change before the terminal atom) remains a safe full-fallback signal.
    """
    if previous_count <= 0 or len(rows) < previous_count:
        return False
    levels = state.get("levels") or {}
    l0_state = levels.get("L0") if isinstance(levels, Mapping) else None
    previous_rows = l0_state.get("segments") if isinstance(l0_state, Mapping) else None
    if not isinstance(previous_rows, list) or len(previous_rows) < previous_count:
        return False
    # The fetch seam is deliberately wider than the terminal Rust atom (the
    # last few L2 units are replayed with warm-up).  A real append can
    # therefore replace confirmed L0 rows inside the persisted dependency
    # closure.  Only the prefix *before* that closure is immutable; comparing
    # the whole previous prefix would incorrectly turn every legitimate tail
    # replay into a full fallback.  This is the state-v4 invariant: closure
    # mutations are allowed, closure-prefix mutations are not.
    dependency = _dependency_closure(state, len(rows))
    closure_start = int((dependency or {}).get("root_start") or 0)
    if closure_start < _ROOT_INDEX_BASE or closure_start > previous_count:
        closure_start = previous_count
    immutable_count = max(0, closure_start - _ROOT_INDEX_BASE)
    if current_prefix := _state_input_prefix_revisions(rows[:immutable_count]):
        previous_immutable = _state_input_prefix_revisions(previous_rows[:immutable_count])
        if current_prefix != previous_immutable:
            return False
    elif immutable_count:
        return False

    # A Rust L0 pass can leave more than one unconfirmed edge atom in the
    # persisted window.  When no dependency closure is available, retain the
    # conservative lifecycle-only check for that terminal suffix.  With a
    # closure, all rows in the closure are explicitly replayable and need no
    # byte-level equality check here; the incremental seam/coverage checks
    # below remain the proof boundary.
    # A closure rooted at the first atom means no immutable prefix was
    # proven.  Keep the conservative lifecycle-only path in that case rather
    # than accepting an arbitrary historical mutation as an append.
    if dependency and closure_start > _ROOT_INDEX_BASE and closure_start < previous_count:
        return True
    live_start = previous_count
    while live_start > 0 and previous_rows[live_start - 1].get("is_sure") is False:
        live_start -= 1
    if live_start == previous_count:
        live_start = previous_count - 1
        allowed_keys = {"is_sure"}
    else:
        allowed_keys = None
    for position in range(live_start, previous_count):
        previous_row = dict(previous_rows[position])
        current_row = dict(rows[position])
        # Root identity must not jump while lifecycle/geometry is repaired.
        if previous_row.get("idx") != current_row.get("idx"):
            return False
        previous_roots = previous_row.get("source_root_l0_segment_indices") or [previous_row.get("idx")]
        current_roots = current_row.get("source_root_l0_segment_indices") or [current_row.get("idx")]
        if list(previous_roots) != list(current_roots):
            return False
        if allowed_keys is not None:
            differences = {
                key
                for key in set(previous_row) | set(current_row)
                if previous_row.get(key) != current_row.get(key)
            }
            if differences - allowed_keys:
                return False
    return True


def _dependency_ranges_from_state(state: Mapping[str, Any], input_count: int) -> list[list[int]]:
    """Collect the smallest root ranges whose result can move on append.

    The range is deliberately derived from the persisted final units, pending
    residue, fallback repair ranges and root provenance.  It is not a fixed
    ``N``-segment warm-up.  Missing/invalid ranges are treated as uncertainty by
    the caller and cause a safe full fallback.
    """
    ranges: list[list[int]] = []
    levels = state.get("levels") or {}
    if not isinstance(levels, Mapping):
        return ranges

    def add_range(value: Any) -> None:
        if not isinstance(value, (list, tuple)) or len(value) < 2:
            return
        try:
            start, end = int(value[0]), int(value[1])
        except (TypeError, ValueError):
            return
        if start < _ROOT_INDEX_BASE or end < start:
            return
        ranges.append([start, end])

    for raw_level in levels.values():
        if not isinstance(raw_level, Mapping):
            continue
        final_units = [row for row in raw_level.get("final_units") or [] if isinstance(row, Mapping)]
        terminal_root = _segment_root_range(final_units[-1]) if final_units else None
        terminal_start = terminal_root[0] if terminal_root else None

        def add_live_range(value: Any) -> None:
            """Keep repairs/audits that intersect the live terminal frontier.

            ``fallback_repair`` and audit payloads are historical append-only
            diagnostics.  They are not dependencies merely because they are
            present in the compact state.  A historical repair can influence
            an append only when it reaches the current terminal unit; older
            records remain frozen and must not pull the root closure to 1.
            """
            before = len(ranges)
            add_range(value)
            if terminal_start is not None and len(ranges) > before:
                # A repair immediately abutting the terminal unit can be
                # recomposed with the first appended atom.  Retain that
                # one-edge predecessor instead of freezing it as historical;
                # older repairs remain outside the live closure.
                if ranges[-1][1] < terminal_start - 1:
                    ranges.pop()

        # Only the tail units are mutable on an append.  Their provenance can
        # expand into lower-level families, so every supplied root range is
        # retained and closed below by the caller.
        for key in ("boundary_pending", "residual", "dynamic_units"):
            for row in raw_level.get(key) or []:
                if isinstance(row, Mapping):
                    # A compact pending record may carry a conservative
                    # dependency ``root_range`` that intentionally starts
                    # before the source atoms retained on the unit itself.
                    # Prefer that explicit range for closure accounting.
                    add_range(row.get("root_range") or _segment_root_range(row))
        for position, row in enumerate(final_units):
            # The terminal unit is the only confirmed walk whose right edge
            # can move on an append.  Additional units are included only when
            # the state explicitly marked them dynamic (e.g. a repair).
            if position == len(final_units) - 1 or bool(row.get("dynamic")):
                add_range(_segment_root_range(row))
        audit = raw_level.get("audit") or {}
        for row in audit.get("unit_audits") or [] if isinstance(audit, Mapping) else []:
            if isinstance(row, Mapping) and str(row.get("status") or "") != "pass":
                add_live_range([row.get("root_start"), row.get("root_end")])
                add_live_range([row.get("start_root_l0_idx"), row.get("end_root_l0_idx")])
        repair = raw_level.get("fallback_repair") or {}
        for row in repair.get("repairs") or [] if isinstance(repair, Mapping) else []:
            if not isinstance(row, Mapping):
                continue
            for key in (
                "replacement_range",
                "replacement_ranges",
                "fallback_structural_outer_range",
                "source_range",
            ):
                value = row.get(key)
                if key.endswith("ranges"):
                    for replacement_range in value or []:
                        add_live_range(replacement_range)
                    continue
                add_live_range(value)
            for source_range in row.get("source_ranges") or []:
                add_live_range(source_range)
        # ``root_provenance`` is retained for diagnostics, but the persisted
        # list contains every historical output atom.  Only its mutable tail
        # can change on an append; including the complete list would make the
        # closure degenerate to root 1 for every state.
        root_provenance = [row for row in raw_level.get("root_provenance") or [] if isinstance(row, Mapping)]
        for position, row in enumerate(root_provenance):
            if position == len(root_provenance) - 1 or bool(row.get("dynamic")):
                add_range(row.get("root_range"))
                add_range(_segment_root_range(row))

    # At least the terminal root atom is dynamic when no explicit pending or
    # repair metadata survived a previous release.
    if not ranges and input_count > 0:
        ranges.append([input_count, input_count])
    return ranges


def _dependency_closure(state: Mapping[str, Any], input_count: int) -> dict[str, Any] | None:
    all_ranges = _dependency_ranges_from_state(state, input_count)
    if not all_ranges:
        return None
    # Root recomputation is anchored by L0's mutable terminal units.  A
    # higher-level boundary-pending aggregate can legitimately span the
    # entire historical L1/L2 input (for example while waiting for a third
    # atom), but that does not require replaying every root bar: the compact
    # lower-level output is persisted and the higher-level classifier can
    # consume the stitched tail.  If L0 metadata is unavailable, retain the
    # conservative all-level closure and let the caller fall back safely.
    l0_state = dict(state)
    l0_state["levels"] = {"L0": (state.get("levels") or {}).get("L0")}
    root_ranges = _dependency_ranges_from_state(l0_state, input_count)
    ranges = root_ranges or all_ranges
    level_root_starts: dict[str, int] = {}
    level_ranges: dict[str, list[list[int]]] = {}
    for level_name, raw_level in (state.get("levels") or {}).items():
        if not isinstance(raw_level, Mapping):
            continue
        scoped = _dependency_ranges_from_state(
            {"levels": {str(level_name): raw_level}},
            input_count,
        )
        if scoped:
            level_ranges[str(level_name)] = scoped
            level_root_starts[str(level_name)] = min(row[0] for row in scoped)
    l1_state = (state.get("levels") or {}).get("L1")
    l1_requires_root_replay = bool(
        isinstance(l1_state, Mapping)
        and any(
            str(row.get("boundary_pending_side") or "") == "both"
            for row in l1_state.get("boundary_pending") or ()
            if isinstance(row, Mapping)
        )
    )
    # A lower-level projection is also the input atom that can move the next
    # recursive level.  Propagate only one adjacent level of that dependency
    # downwards: L0 must cover the live L1 frontier, L1 must cover L2, etc.
    # Iterate from low to high so a distant L2/L3 closure cannot cascade back
    # through multiple levels and accidentally turn an append into a root-1
    # replay.  Higher levels that cannot prove a local seam are handled by the
    # per-level full fallback in ``_classify_incremental_report``.
    ordered_levels = sorted(
        level_root_starts,
        key=lambda value: int(str(value).lstrip("L") or 0),
    )
    for level_name in ordered_levels:
        if level_name == "L0" and not l1_requires_root_replay:
            # Do not let a historical L2 head residue widen an otherwise local
            # L0 tail replay.  The L1-both case above is the explicit seam that
            # requires root-one recovery.
            continue
        level_number = int(str(level_name).lstrip("L") or 0)
        child_name = f"L{level_number + 1}"
        child_root = level_root_starts.get(child_name)
        if child_root is None:
            continue
        level_root_starts[level_name] = min(
            int(level_root_starts[level_name]),
            int(child_root),
        )
    # Root replay is anchored by the mutable L0 frontier.  A completely
    # unresolved L1 boundary (``side=both``) is the one exception: its source
    # projection omitted a physical prefix, so the next append must replay from
    # root one to prove that seam.  Higher-level head residues (for example an
    # L2 two-atom prefix) are already isolated by the persisted lower-level
    # projections and must not widen a local tail replay back into history.
    if l1_requires_root_replay:
        start = _ROOT_INDEX_BASE
    else:
        start = min((int(row[0]) for row in ranges), default=_ROOT_INDEX_BASE)
        # A suffix pending unit still needs a causal guard from the nearest
        # earlier walk with the same direction.  Derive that whole-unit seam
        # from the persisted partition (never a fixed bar warm-up) so the
        # incremental classifier can preserve alternating direction at the
        # append boundary.
        l0_state = (state.get("levels") or {}).get("L0")
        if isinstance(l0_state, Mapping):
            units = [
                row
                for row in l0_state.get("final_units") or ()
                if isinstance(row, Mapping)
            ]
            if units and str(units[-1].get("unit_type") or "") in {
                "boundary_pending",
                "residual",
            }:
                predecessor_index = len(units) - 2
                predecessor = (
                    units[predecessor_index]
                    if predecessor_index >= 0
                    else None
                )
                direction = str((predecessor or {}).get("direction") or "")
                if direction:
                    for row in reversed(units[: max(0, predecessor_index)]):
                        if str(row.get("unit_type") or "") != "walk":
                            continue
                        if str(row.get("direction") or "") != direction:
                            continue
                        span = _segment_root_range(row)
                        if span is not None:
                            start = min(start, int(span[0]))
                            break
    if "L0" in level_root_starts:
        level_root_starts["L0"] = min(int(level_root_starts["L0"]), int(start))
    end = max(row[1] for row in ranges)
    # The persisted terminal unit already carries the classifier's complete
    # seam state.  Do not add a fixed predecessor index/count here: if the
    # local replay cannot reproduce the seam, the caller will fall back to a
    # full replay rather than silently widening the closure.
    recompute_start = start
    return {
        "ranges": all_ranges,
        "level_ranges": level_ranges,
        "level_root_starts": level_root_starts,
        "root_start": recompute_start,
        "root_end": max(end, input_count),
        "stable_prefix_root_end": recompute_start - 1,
    }


def _state_level_from_entry(
    entry: Mapping[str, Any],
    *,
    segments_override: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    payload = dict(entry.get("payload") or {})
    source_segments = segments_override if segments_override is not None else payload.get("segments") or []
    segments = [dict(row) for row in source_segments if isinstance(row, Mapping)]
    segment_by_idx = {
        int(row["idx"]): row
        for row in segments
        if row.get("idx") is not None
    }

    def enrich_unit(source: Mapping[str, Any]) -> dict[str, Any]:
        row = dict(source)
        roots: list[int] = []
        for segment_idx in row.get("segment_indices") or []:
            try:
                segment = segment_by_idx.get(int(segment_idx))
            except (TypeError, ValueError):
                segment = None
            if segment is not None:
                roots.extend(_root_l0_indices(segment))
        if roots:
            root_values = sorted(set(int(value) for value in roots))
            row.setdefault("source_root_l0_segment_indices", root_values)
            row.setdefault("root_range", [root_values[0], root_values[-1]])
        return row

    units = [
        enrich_unit(row)
        for row in payload.get("final_units") or []
        if isinstance(row, Mapping)
    ]
    classifier_final_units = [
        enrich_unit(row)
        for row in payload.get("classifier_final_units") or []
        if isinstance(row, Mapping)
    ]
    pre_fallback_source = classifier_final_units or payload.get("pre_fallback_final_units") or []
    pre_fallback_units = [
        enrich_unit(row)
        for row in pre_fallback_source
        if isinstance(row, Mapping)
    ]
    # Append-only input can only move the rightmost unresolved unit.  A
    # boundary-pending/gap unit at the *left* edge is already outside the
    # mutable frontier; treating every historical pending atom as dynamic
    # collapses the dependency closure back to root 1.  Preserve the unit
    # kind for diagnostics, but expose only the terminal pending/residual
    # atom as a live dependency.
    for position, row in enumerate(units):
        row["dynamic"] = bool(position == len(units) - 1)
    pending = [
        dict(row)
        for row in units
        if row.get("dynamic") and str(row.get("unit_type") or "") == "boundary_pending"
    ]
    residual = [
        dict(row)
        for row in units
        if row.get("dynamic") and str(row.get("unit_type") or "") == "residual"
    ]
    roots: list[dict[str, Any]] = []
    next_segments = [row for row in entry.get("next_segments") or [] if isinstance(row, Mapping)]
    formal_next_segments = _formal_next_segments(next_segments)
    for position, row in enumerate(next_segments):
        root_range = _segment_root_range(row)
        if root_range:
            roots.append({
                "root_range": list(root_range),
                "source_root_l0_segment_indices": list(_root_l0_indices(row)),
                "dynamic": bool(position == len(next_segments) - 1),
            })
    classifier_source = payload.get("classifier_segments") or payload.get("segments") or []
    return {
        "level": str(entry.get("level") or ""),
        "next_level": str(entry.get("next_level") or ""),
        "input_segment_count": int(entry.get("input_segment_count") or len(payload.get("segments") or [])),
        "output_segment_count": int(entry.get("output_segment_count") or len(formal_next_segments)),
        "segments": segments,
        "classifier_segments": [
            dict(row) for row in classifier_source if isinstance(row, Mapping)
        ],
        "classifier_final_units": classifier_final_units,
        "pre_fallback_final_units": pre_fallback_units,
        "final_units": units,
        "boundary_pending": pending,
        "residual": residual,
        "audit": dict((payload.get("fallback_repair") or {}).get("after_audit") or {}),
        "fallback_repair": dict(payload.get("fallback_repair") or {}),
        "next_segments": [dict(row) for row in entry.get("next_segments") or [] if isinstance(row, Mapping)],
        "formal_next_segments": formal_next_segments,
        "root_provenance": roots,
    }


def _build_next_state(
    report: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    algorithm_revision: str,
    dependency: Mapping[str, Any] | None,
) -> dict[str, Any]:
    report_levels = [
        entry for entry in report.get("levels") or [] if isinstance(entry, Mapping)
    ]
    levels: dict[str, dict[str, Any]] = {}
    for level_index, entry in enumerate(report_levels):
        # The classifier's level-local payload intentionally contains only
        # classifier-owned fields.  Recursive provenance lives on the
        # projected atoms from the preceding level, so persist those atoms as
        # the authoritative input segments used to resolve future closures.
        if level_index == 0:
            level_segments = canonicalize_root_l0_segments(rows)
        else:
            previous_entry = report_levels[level_index - 1]
            level_segments = [
                dict(row)
                for row in (previous_entry.get("formal_next_segments") or previous_entry.get("next_segments") or [])
                if isinstance(row, Mapping)
            ]
        level_state = _state_level_from_entry(entry, segments_override=level_segments)
        # When the first recursive level is entirely a physical boundary
        # residual, the omitted L0 prefix is part of the append dependency even
        # though the pending unit's direct provenance starts later.  Persist
        # that conservative root closure in the compact dependency lane; keep
        # ``final_units`` provenance untouched for public structure consumers.
        if str(entry.get("level") or "") == "L1":
            pending_rows = level_state.get("boundary_pending") or []
            if any(
                str(row.get("boundary_pending_side") or "") == "both"
                for row in pending_rows
                if isinstance(row, Mapping)
            ):
                for row in pending_rows:
                    if isinstance(row, dict):
                        row["root_range"] = [_ROOT_INDEX_BASE, len(rows)]
        levels[str(entry.get("level") or "")] = level_state
    core: dict[str, Any] = {
        "schema_version": _STATE_SCHEMA_VERSION,
        "root_index_base": _ROOT_INDEX_BASE,
        "symbol": str(symbol),
        "base_level": str(base_level),
        "algorithm_revision": str(algorithm_revision),
        "input_revision": canonical_input_revision(rows),
        "input_segment_count": len(rows),
        "input_prefix_revisions": _state_input_prefix_revisions(rows),
        "highest_materialized_level": report.get("highest_materialized_level"),
        "dependency": dict(dependency or {}),
        "levels": levels,
    }
    return {**core, "revision": _revision(core)}


def validate_same_level_state(
    state: Mapping[str, Any] | None,
    rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "",
    algorithm_revision: str = "",
) -> dict[str, Any]:
    """Validate compact state revisions and append-only input identity."""
    if not isinstance(state, Mapping):
        return {"valid": False, "reason": "state_missing"}
    if str(state.get("schema_version") or "") != _STATE_SCHEMA_VERSION:
        return {"valid": False, "reason": "state_schema_mismatch"}
    try:
        root_index_base = int(state.get("root_index_base") or 0)
    except (TypeError, ValueError):
        return {"valid": False, "reason": "state_root_index_base_mismatch"}
    if root_index_base != _ROOT_INDEX_BASE:
        return {"valid": False, "reason": "state_root_index_base_mismatch"}
    if symbol and str(state.get("symbol") or "") != str(symbol):
        return {"valid": False, "reason": "state_symbol_mismatch"}
    if base_level and str(state.get("base_level") or "") != str(base_level):
        return {"valid": False, "reason": "state_base_level_mismatch"}
    if algorithm_revision and str(state.get("algorithm_revision") or "") != str(algorithm_revision):
        return {"valid": False, "reason": "state_algorithm_revision_mismatch"}
    revision = state.get("revision")
    # The manifest binding is a publication/commit marker.  It is deliberately
    # excluded from the compact classifier revision so the manifest revision
    # can be recorded after the recursive state has already been hashed
    # without creating a circular state<->manifest revision dependency.
    core = {
        key: value
        for key, value in state.items()
        if key != "revision" and key not in _STATE_EPHEMERAL_BINDING_KEYS
    }
    if str(revision or "") != _revision(core):
        return {"valid": False, "reason": "state_revision_mismatch"}
    previous_prefix = list(state.get("input_prefix_revisions") or [])
    if len(previous_prefix) != int(state.get("input_segment_count") or 0):
        return {"valid": False, "reason": "state_input_prefix_length_mismatch"}
    current_prefix = _state_input_prefix_revisions(rows)
    previous_count = len(previous_prefix)
    prefix_matches = current_prefix[:previous_count] == previous_prefix
    if not prefix_matches and previous_count and len(current_prefix) > previous_count:
        # The rightmost persisted root atom is a live lifecycle frontier.  It
        # may acquire confirmation when the append supplies its successor;
        # do not relax identity checks for any earlier atom or field.
        prefix_matches = _terminal_input_lifecycle_change_is_append_safe(
            state,
            rows,
            previous_count,
        )
    if len(current_prefix) < previous_count or not prefix_matches:
        return {"valid": False, "reason": "input_not_append_only"}
    return {
        "valid": True,
        "append_only": len(current_prefix) > len(previous_prefix),
        "previous_input_segment_count": len(previous_prefix),
    }


def _root_indices(row: Mapping[str, Any]) -> list[int]:
    return _root_l0_indices(row)


def _row_overlaps_root(row: Mapping[str, Any], root_start: int) -> bool:
    roots = _root_indices(row)
    return bool(roots and max(roots) >= root_start)


def _expand_root_start_to_live_seam(
    old_entry: Mapping[str, Any],
    root_start: int,
) -> int:
    """Expand a candidate seam to complete predecessor units when needed.

    A dependency range can begin in the middle of a persisted final unit.  A
    replay that starts there can leave an uncovered prefix or create two
    same-direction walks at the seam.  Walk backward through the actual
    persisted unit family (never a fixed bar count) while the predecessor has
    the same direction as the first mutable unit; this is the smallest seam
    that preserves the classifier's alternating invariant.
    """
    candidate = int(root_start)
    units = [
        row for row in (old_entry.get("payload") or {}).get("final_units") or []
        if isinstance(row, Mapping)
    ]
    if not units:
        return candidate
    indexed: list[tuple[int, Mapping[str, Any], tuple[int, int]]] = []
    for position, unit in enumerate(units):
        root_range = _segment_root_range(unit)
        if root_range is not None:
            indexed.append((position, unit, root_range))
    if not indexed:
        return candidate
    # Find the first complete persisted unit touched by the candidate.
    first = next((item for item in indexed if item[2][1] >= candidate), None)
    if first is None:
        return candidate
    position, first_unit, first_range = first
    if first_range[0] < candidate:
        candidate = first_range[0]
    current_direction = str(first_unit.get("direction") or "")
    while position > 0:
        previous = next((item for item in reversed(indexed) if item[0] < position), None)
        if previous is None:
            break
        previous_position, previous_unit, previous_range = previous
        previous_direction = str(previous_unit.get("direction") or "")
        if not current_direction or previous_direction != current_direction:
            break
        candidate = min(candidate, previous_range[0])
        position = previous_position
    return candidate


def _is_confirmed_guard_unit(unit: Mapping[str, Any]) -> bool:
    """Return whether a persisted unit is safe to use as a left guard.

    A guard is classifier context only.  It must therefore be a complete,
    projected walk rather than a pending/residual edge or a dynamic terminal
    unit whose partition is still allowed to move on append.
    """
    if str(unit.get("unit_type") or "") != "walk":
        return False
    if bool(unit.get("dynamic")):
        return False
    indices = unit.get("segment_indices") or []
    return bool(indices) and unit.get("start_seg_idx") is not None and unit.get("end_seg_idx") is not None


def _confirmed_guard_candidates(
    old_entry: Mapping[str, Any],
    root_start: int,
) -> list[tuple[int, Mapping[str, Any]]]:
    """Return confirmed units immediately to the left of a live seam.

    The list is ordered nearest-first.  Moving through this list is a
    dependency-derived expansion: it consumes whole persisted final units and
    never a fixed number of bars or atoms.
    """
    units = [
        row
        for row in (old_entry.get("payload") or {}).get("final_units") or []
        if isinstance(row, Mapping)
    ]
    indexed: list[tuple[int, Mapping[str, Any], tuple[int, int]]] = []
    for position, unit in enumerate(units):
        root_range = _segment_root_range(unit)
        if root_range is None:
            continue
        indexed.append((position, unit, root_range))
    if not indexed:
        return []
    # The live seam is expanded to a complete unit before this helper is
    # called.  Find the first unit touched by it, then walk only backward.
    first = next((item for item in indexed if item[2][1] >= int(root_start)), None)
    if first is None:
        return []
    position = first[0]
    candidates: list[tuple[int, Mapping[str, Any]]] = []
    for previous in reversed([item for item in indexed if item[0] < position]):
        _, unit, root_range = previous
        # A guard must be the complete predecessor of the seam.  If a pending
        # or uncovered range sits between it and the seam, there is no
        # confirmed boundary to anchor a suffix classifier.
        if not candidates and root_range[1] != int(root_start) - 1:
            return []
        if not _is_confirmed_guard_unit(unit):
            if not candidates:
                return []
            continue
        candidates.append((int(root_range[0]), unit))
    return candidates


def _projection_geometry_signature(row: Mapping[str, Any]) -> tuple[Any, ...]:
    """Signature for a projected guard atom, excluding label-only metadata."""
    root_range = _segment_root_range(row) or (None, None)
    return (
        root_range,
        row.get("p1"),
        row.get("p2"),
        row.get("high"),
        row.get("low"),
        str(row.get("direction") or ""),
        str(row.get("dir") or ""),
        int(row.get("segment_count") or 0),
    )


def _guard_projection_matches(
    old_entry: Mapping[str, Any],
    tail_entry: Mapping[str, Any],
    *,
    guard_root_start: int,
    seam_root_start: int,
) -> bool:
    """Check that the recomputed guard projects exactly like the old prefix.

    The guard row itself is never published from the tail.  This check only
    proves that the classifier entered the suffix with the same confirmed
    direction and projected geometry; labels/source-layer diagnostics are not
    part of the seam proof.
    """
    old_output = [
        row for row in old_entry.get("next_segments") or [] if isinstance(row, Mapping)
    ]
    tail_output = [
        row for row in tail_entry.get("next_segments") or [] if isinstance(row, Mapping)
    ]
    old_guard = [
        row for row in old_output
        if (_segment_root_range(row) or (0, 0)) == (int(guard_root_start), int(seam_root_start) - 1)
    ]
    tail_guard = [
        row for row in tail_output
        if (_segment_root_range(row) or (0, 0)) == (int(guard_root_start), int(seam_root_start) - 1)
    ]
    if len(old_guard) != 1 or len(tail_guard) != 1:
        return False
    return _projection_geometry_signature(old_guard[0]) == _projection_geometry_signature(tail_guard[0])


def _reindex_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    local_offset: int = 0,
    source_offset: int | None = None,
) -> list[dict[str, Any]]:
    if source_offset is None:
        source_offset = int(local_offset)
    output: list[dict[str, Any]] = []
    for local_idx, source in enumerate(rows, start=1):
        row = dict(source)
        idx = local_idx + int(local_offset)
        row["idx"] = idx
        if str(row.get("source_level") or "") == "L0_input":
            # Root L0 names are global publication identities.  The generic
            # reindexer is also used for tail-local seams; its historical
            # ``segN.prev`` form leaked local coordinates into the stitched
            # state and diverged from a cold/full run.
            row["name"] = f"seg{idx}"
        elif "name" in row:
            row["name"] = f"{str(row.get('name') or 'L').split('.')[0]}.{idx - 1}"
        if source_offset:
            for key in ("source_level_local_indices", "segment_indices"):
                if isinstance(row.get(key), list):
                    row[key] = [int(value) + int(source_offset) for value in row[key]]
        output.append(row)
    return output


def _reindex_units(
    units: Sequence[Mapping[str, Any]],
    *,
    local_offset: int = 0,
    segment_offset: int | None = None,
    unit_offset: int | None = None,
) -> list[dict[str, Any]]:
    if segment_offset is None:
        segment_offset = int(local_offset)
    if unit_offset is None:
        unit_offset = int(local_offset)
    output: list[dict[str, Any]] = []
    for local_idx, source in enumerate(units, start=1):
        row = dict(source)
        row["final_unit_id"] = (local_idx - 1) + int(unit_offset)
        if segment_offset and isinstance(row.get("segment_indices"), list):
            row["segment_indices"] = [int(value) + int(segment_offset) for value in row["segment_indices"]]
        if segment_offset:
            for key in ("start_seg_idx", "end_seg_idx"):
                if row.get(key) is not None:
                    row[key] = int(row[key]) + int(segment_offset)
        output.append(row)
    return output


def _remap_projected_unit_ids(
    rows: Sequence[Mapping[str, Any]],
    *,
    selected_units: Sequence[Mapping[str, Any]],
    prefix_unit_count: int,
) -> list[dict[str, Any]]:
    """Map tail-local projected unit ids onto the stitched unit sequence.

    A tail classifier may include confirmed guard units before the selected
    mutable suffix.  Adding ``prefix_unit_count`` to the raw local id counts
    those dropped guards twice (the XAU production mismatch).  Build the map
    from the actual selected-unit order instead.
    """
    unit_id_map: dict[int, int] = {}
    for position, unit in enumerate(selected_units):
        source_id = unit.get("final_unit_id")
        if source_id is None:
            continue
        try:
            unit_id_map[int(source_id)] = int(prefix_unit_count) + position
        except (TypeError, ValueError):
            continue
    output: list[dict[str, Any]] = []
    for raw in rows:
        row = dict(raw)
        if row.get("source_final_unit_id") is not None:
            try:
                mapped = unit_id_map.get(int(row["source_final_unit_id"]))
            except (TypeError, ValueError):
                mapped = None
            if mapped is not None:
                row["source_final_unit_id"] = mapped
        output.append(row)
    return output


def _refresh_stitched_fallback_audit(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Re-audit the complete stitched level, not only the recomputed suffix."""
    result = dict(payload)
    fallback = dict(result.get("fallback_repair") or {})
    try:
        fallback["after_audit"] = audit_final_same_level_walks(result)
    except Exception as exc:
        # The structural validator remains authoritative; preserve the exact
        # failure as an explicit audit status instead of inheriting stale tail
        # counts from the suffix classifier.
        fallback["after_audit"] = {
            "pass_count": 0,
            "fail_count": 1,
            "pending_count": 0,
            "issue_counts": {"stitched_audit_exception": 1},
            "error": f"{type(exc).__name__}: {exc}",
        }
    result["fallback_repair"] = fallback
    return result


def _report_from_state(state: Mapping[str, Any]) -> dict[str, Any]:
    levels: list[dict[str, Any]] = []
    for level_name in sorted((state.get("levels") or {}).keys(), key=lambda value: int(str(value).lstrip("L") or 0)):
        raw = state["levels"][level_name]
        # Keep the exact classifier payload as the base (delivery metadata and
        # numeric fields must remain byte/structure-compatible with a cold
        # replay), then graft only the persisted root provenance onto each
        # level-local row.  Using provenance rows wholesale would alter the
        # classifier's input shape; using raw rows alone would make higher
        # levels look root-local and lose the live seam.
        raw_segments = [
            dict(row)
            for row in (raw.get("classifier_segments") or raw.get("segments") or [])
            if isinstance(row, Mapping)
        ]
        provenance_by_idx = {
            int(row["idx"]): row
            for row in (raw.get("segments") or [])
            if isinstance(row, Mapping) and row.get("idx") is not None
        }
        state_segments: list[dict[str, Any]] = []
        for row in raw_segments:
            merged = dict(row)
            try:
                provenance = provenance_by_idx.get(int(row.get("idx")))
            except (TypeError, ValueError):
                provenance = None
            if provenance is not None:
                for key in (
                    "source_root_l0_segment_indices",
                    "source_l0_segment_indices",
                    "source_level_local_indices",
                ):
                    if not merged.get(key) and provenance.get(key):
                        merged[key] = list(provenance[key])
            state_segments.append(merged)
        payload = {
            "schema_version": "same_level_state_payload_v1",
            "base_level": str(level_name),
            "segments": [
                dict(row)
                for row in state_segments
            ],
            "classifier_final_units": [
                dict(row)
                for row in raw.get("classifier_final_units") or []
                if isinstance(row, Mapping)
            ] if raw.get("classifier_final_units") else None,
            "pre_fallback_final_units": [
                dict(row)
                for row in raw.get("pre_fallback_final_units") or []
                if isinstance(row, Mapping)
            ] if "pre_fallback_final_units" in raw else None,
            "final_units": [dict(row) for row in raw.get("final_units") or []],
            "fallback_repair": dict(raw.get("fallback_repair") or {}),
        }
        if not raw.get("classifier_final_units"):
            payload.pop("classifier_final_units", None)
        next_segments = [dict(row) for row in raw.get("next_segments") or []]
        levels.append(
            {
                "level": str(level_name),
                "next_level": str(raw.get("next_level") or f"L{int(str(level_name).lstrip('L') or 0) + 1}"),
                "input_segment_count": len(payload["segments"]),
                "output_segment_count": len(next_segments),
                "validation": {},
                "payload": payload,
                "next_segments": next_segments,
                "timings_ms": {},
            }
        )
    return {
        "schema_version": "same_level_recursive_l0_to_l4_v2",
        "symbol": str(state.get("symbol") or ""),
        "requested_max_level": MAX_RECURSIVE_LEVEL,
        "levels": levels,
        "highest_materialized_level": state.get("highest_materialized_level") or "L0",
    }


def _row_overlaps_root_with_context(
    row: Mapping[str, Any],
    root_start: int,
    *,
    context_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> bool:
    roots = _root_indices(row)
    if not roots and context_by_idx is not None:
        for value in row.get("segment_indices") or []:
            try:
                context = context_by_idx.get(int(value))
            except (TypeError, ValueError):
                context = None
            if context is not None:
                roots.extend(_root_indices(context))
        if not roots and row.get("idx") is not None:
            try:
                context = context_by_idx.get(int(row["idx"]))
            except (TypeError, ValueError):
                context = None
            if context is not None:
                roots.extend(_root_indices(context))
    return bool(roots and max(roots) >= root_start)


def _stitch_level_entry(
    old_entry: Mapping[str, Any],
    tail_entry: Mapping[str, Any],
    *,
    root_start: int,
    level_name: str,
    tail_input_with_provenance: Sequence[Mapping[str, Any]],
    global_classifier_segments: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Merge one dependency-closed classifier result with its stable prefix."""
    old_payload = dict(old_entry.get("payload") or {})
    tail_payload = dict(tail_entry.get("payload") or {})
    old_input = [dict(row) for row in old_payload.get("segments") or []]
    tail_input = [dict(row) for row in tail_payload.get("segments") or []]
    old_output = [dict(row) for row in old_entry.get("next_segments") or []]
    tail_output = [dict(row) for row in tail_entry.get("next_segments") or []]
    old_units = [dict(row) for row in old_payload.get("final_units") or []]
    tail_units = [dict(row) for row in tail_payload.get("final_units") or []]
    tail_context_by_idx = {
        int(row["idx"]): dict(row)
        for row in tail_input_with_provenance
        if isinstance(row, Mapping) and row.get("idx") is not None
    }

    overlaps = lambda row: _row_overlaps_root_with_context(
        row,
        root_start,
        context_by_idx=tail_context_by_idx,
    )
    selected_tail_units = [row for row in tail_units if overlaps(row)]
    selected_tail_indices: set[int] = set()
    for unit in selected_tail_units:
        for value in unit.get("segment_indices") or []:
            try:
                selected_tail_indices.add(int(value))
            except (TypeError, ValueError):
                continue
    # A seam unit may contain the predecessor context atom (for example a
    # walk [23,25] whose mutable root begins at 24).  Move that complete atom
    # into the recomputed suffix instead of duplicating it in the stable
    # prefix.  This derives the seam from actual unit coverage, not a fixed
    # warm-up count.
    tail_input_selected = [
        row for row in tail_input
        if row.get("idx") is not None and int(row["idx"]) in selected_tail_indices
    ]
    consumed_roots: set[int] = set()
    for row in tail_input_selected:
        consumed_roots.update(_root_indices(tail_context_by_idx.get(int(row["idx"]), row)))

    def prefix_survives(row: Mapping[str, Any]) -> bool:
        roots = set(_root_indices(row))
        return not roots.intersection(consumed_roots) and not _row_overlaps_root(row, root_start)

    prefix_input = [row for row in old_input if prefix_survives(row)]
    prefix_output = [row for row in old_output if prefix_survives(row)]
    tail_output_selected = [row for row in tail_output if overlaps(row)]
    prefix_units = [row for row in old_units if prefix_survives(row)]
    # ``tail_input`` may contain the confirmed guard rows before the first
    # selected mutable unit.  The classifier's local segment indices still
    # include that context, while the stitched payload intentionally drops it
    # because the persisted prefix already owns the guard.  Offset projected
    # indices by the number of dropped context rows, not by the full prefix
    # length, or the first mutable walk will be shifted across the seam.
    first_selected_tail_idx = min(selected_tail_indices, default=1)
    tail_context_prefix_count = max(0, int(first_selected_tail_idx) - 1)
    tail_segment_offset = max(0, len(prefix_input) - tail_context_prefix_count)

    input_rows = _reindex_rows(prefix_input) + _reindex_rows(
        tail_input_selected,
        local_offset=len(prefix_input),
        source_offset=tail_segment_offset,
    )
    output_rows = _reindex_rows(prefix_output) + _reindex_rows(
        tail_output_selected,
        local_offset=len(prefix_output),
        source_offset=tail_segment_offset,
    )
    units = _reindex_units(prefix_units) + _reindex_units(
        selected_tail_units,
        segment_offset=tail_segment_offset,
        unit_offset=len(prefix_units),
    )
    for unit in units:
        start = unit.get("start_seg_idx")
        end = unit.get("end_seg_idx")
        layer = str(unit.get("source_layer") or "")
        if start is None or end is None:
            continue
        if layer == "terminal_extreme_rebalance":
            unit["label"] = f"TE{int(start)}-{int(end)}"
        elif layer == "terminal_real_extreme_boundary_pending":
            unit["label"] = f"TAIL{int(start)}-{int(end)}"
    unit_by_id = {
        int(unit.get("final_unit_id")): unit
        for unit in units
        if unit.get("final_unit_id") is not None
    }
    tail_unit_offset = len(prefix_units)
    remapped_tail_rows = _remap_projected_unit_ids(
        output_rows[len(prefix_output):],
        selected_units=selected_tail_units,
        prefix_unit_count=tail_unit_offset,
    )
    output_rows[len(prefix_output):] = remapped_tail_rows
    for row in output_rows[len(prefix_output):]:
        global_id = row.get("source_final_unit_id")
        if global_id is None:
            continue
        unit = unit_by_id.get(int(global_id))
        if unit is not None and unit.get("label") is not None:
            row["source_final_unit_label"] = unit.get("label")
    # A persisted boundary-pending unit can span the old seam while the tail
    # classifier emits a fresh pending suffix.  Merge that edge residue over
    # the uncovered prefix/suffix when it does not cross a confirmed unit;
    # otherwise the seam is genuinely uncertain and the caller falls back to
    # a full replay.
    covered = {
        int(value)
        for unit in units
        for value in (unit.get("segment_indices") or [])
        if value is not None
    }
    missing = set(range(1, len(input_rows) + 1)).difference(covered)
    if missing:
        pending = next(
            (
                unit for unit in units
                if str(unit.get("unit_type") or "") in {"boundary_pending", "residual"}
            ),
            None,
        )
        if pending is not None:
            pending_indices = {
                int(value) for value in pending.get("segment_indices") or [] if value is not None
            }
            target_indices = pending_indices.union(missing)
            target_start, target_end = min(target_indices), max(target_indices)
            other_covered = covered.difference(pending_indices)
            if not any(target_start <= value <= target_end for value in other_covered):
                pending["segment_indices"] = list(range(target_start, target_end + 1))
                pending["start_seg_idx"] = target_start
                pending["end_seg_idx"] = target_end
                pending["segment_count"] = target_end - target_start + 1
                pending["boundary_pending_side"] = (
                    "both" if target_start == 1 and target_end == len(input_rows)
                    else "prefix" if target_start == 1
                    else "suffix" if target_end == len(input_rows)
                    else pending.get("boundary_pending_side")
                )
    if not input_rows and (old_input or tail_input):
        return None
    payload = dict(tail_payload)
    payload["segments"] = input_rows
    if global_classifier_segments is not None:
        # Keep the complete current classifier frontier alongside the stitched
        # payload.  State/audit consumers need enriched center metadata from
        # this global pass; ``segments`` remains the stitched identity/provenance
        # view used for seam validation.
        payload["classifier_segments"] = [
            dict(row) for row in global_classifier_segments
            if isinstance(row, Mapping)
        ]
    if tail_payload.get("classifier_final_units"):
        payload["classifier_final_units"] = [
            dict(row)
            for row in tail_payload.get("classifier_final_units") or []
            if isinstance(row, Mapping)
        ]
    payload["final_units"] = units
    payload["fallback_repair"] = dict(tail_payload.get("fallback_repair") or {})
    payload = _refresh_stitched_fallback_audit(payload)
    # ``next_segments`` deliberately retains unresolved terminal/watch rows so
    # the public incremental report is structurally equivalent to a cold
    # replay (and diagnostic consumers can still display the pending tail).
    # Recursive projection/coverage contracts, however, are defined only over
    # confirmed atoms: a pending row must not be counted as a formal input to
    # the next level.  Validate the same formal projection that
    # ``_classify_recursive_level`` uses while preserving the complete watch
    # list in the returned entry.
    formal_output_rows = _formal_next_segments(output_rows)
    validation = _validate_recursive_level(
        level_payload=payload,
        input_segments=input_rows,
        next_segments=formal_output_rows,
    )
    required = (
        "boundary_pending_only_at_edges",
        "no_internal_pending_gap",
        "confirmed_plus_pending_exactly_covers_input",
        "no_same_direction_adjacent_walk",
        "no_internal_residual",
        "no_even_confirmed_unit",
        "l1_projection_sequence_valid",
        "only_edge_nonprojectable_walks",
        "projected_count_matches_final_walks",
        "projected_direction_matches_source_walk",
    )
    if any(not bool(validation.get(key)) for key in required):
        return None
    return {
        "level": level_name,
        "next_level": f"L{int(str(level_name).lstrip('L') or 0) + 1}",
        "input_segment_count": len(input_rows),
        "output_segment_count": len(formal_output_rows),
        "validation": validation,
        "payload": payload,
        "next_segments": output_rows,
        "formal_next_segments": formal_output_rows,
        "timings_ms": dict(tail_entry.get("timings_ms") or {}),
    }


def _stitch_incremental_report(
    previous_state: Mapping[str, Any],
    tail_report: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    root_start: int,
) -> dict[str, Any] | None:
    """Stitch a dependency-closed tail report onto persisted stable prefixes."""
    previous_report = _report_from_state(previous_state)
    tail_levels = {
        str(entry.get("level") or ""): entry
        for entry in tail_report.get("levels") or []
        if isinstance(entry, Mapping)
    }
    previous_levels = {
        str(entry.get("level") or ""): entry
        for entry in previous_report.get("levels") or []
        if isinstance(entry, Mapping)
    }
    stitched_levels: list[dict[str, Any]] = []
    for level_number in range(MAX_RECURSIVE_LEVEL):
        level = f"L{level_number}"
        old = previous_levels.get(level)
        tail = tail_levels.get(level)
        if old is None and tail is None:
            break
        if old is None or tail is None:
            return None
        old_payload = dict(old.get("payload") or {})
        tail_payload = dict(tail.get("payload") or {})
        old_input = [dict(row) for row in old_payload.get("segments") or []]
        tail_input = [dict(row) for row in tail_payload.get("segments") or []]
        old_output = [dict(row) for row in old.get("next_segments") or []]
        tail_output = [dict(row) for row in tail.get("next_segments") or []]
        old_units = [dict(row) for row in old_payload.get("final_units") or []]
        tail_units = [dict(row) for row in tail_payload.get("final_units") or []]

        prefix_input = [row for row in old_input if not _row_overlaps_root(row, root_start)]
        tail_input_selected = [row for row in tail_input if _row_overlaps_root(row, root_start)]
        prefix_output = [row for row in old_output if not _row_overlaps_root(row, root_start)]
        tail_output_selected = [row for row in tail_output if _row_overlaps_root(row, root_start)]
        prefix_units = [row for row in old_units if not _row_overlaps_root(row, root_start)]
        tail_units_selected = [row for row in tail_units if _row_overlaps_root(row, root_start)]

        input_rows = _reindex_rows(prefix_input) + _reindex_rows(
            tail_input_selected,
            local_offset=len(prefix_input),
        )
        output_rows = _reindex_rows(prefix_output) + _reindex_rows(
            tail_output_selected,
            local_offset=len(prefix_output),
            source_offset=len(prefix_input),
        )
        units = _reindex_units(prefix_units) + _reindex_units(
            tail_units_selected,
            segment_offset=len(prefix_input),
            unit_offset=len(prefix_units),
        )
        output_rows[len(prefix_output):] = _remap_projected_unit_ids(
            output_rows[len(prefix_output):],
            selected_units=tail_units_selected,
            prefix_unit_count=len(prefix_units),
        )
        if level == "L0":
            input_rows = canonicalize_root_l0_segments(rows)
        if not input_rows and (old_input or tail_input):
            return None
        payload = dict(tail_payload)
        payload["segments"] = input_rows
        payload["final_units"] = units
        payload["fallback_repair"] = dict(tail_payload.get("fallback_repair") or {})
        payload = _refresh_stitched_fallback_audit(payload)
        formal_output_rows = _formal_next_segments(output_rows)
        validation = _validate_recursive_level(
            level_payload=payload,
            input_segments=input_rows,
            next_segments=formal_output_rows,
        )
        required = (
            "boundary_pending_only_at_edges",
            "no_internal_pending_gap",
            "confirmed_plus_pending_exactly_covers_input",
            "no_same_direction_adjacent_walk",
            "projected_count_matches_final_walks",
            "projected_direction_matches_source_walk",
        )
        if any(not bool(validation.get(key)) for key in required):
            return None
        stitched_levels.append(
            {
                "level": level,
                "next_level": f"L{level_number + 1}",
                "input_segment_count": len(input_rows),
                "output_segment_count": len(formal_output_rows),
                "validation": validation,
                "payload": payload,
                "next_segments": output_rows,
                "formal_next_segments": formal_output_rows,
                "timings_ms": dict(tail.get("timings_ms") or {}),
            }
        )
        if not output_rows and level_number < MAX_RECURSIVE_LEVEL - 1:
            break
    if not stitched_levels:
        return None
    return {
        "schema_version": "same_level_recursive_l0_to_l4_v2",
        "symbol": str(tail_report.get("symbol") or previous_report.get("symbol") or ""),
        "requested_max_level": MAX_RECURSIVE_LEVEL,
        "levels": stitched_levels,
        "highest_materialized_level": f"L{len(stitched_levels)}" if stitched_levels[-1]["output_segment_count"] else stitched_levels[-1]["level"],
    }


def _level_full_fallback_reason(
    old_entry: Mapping[str, Any],
    current_input: Sequence[Mapping[str, Any]],
    *,
    level_root_start: int,
) -> str | None:
    """Return a reason when a higher-level tail seam is not locally provable.

    A recursive level may contain repair metadata whose source range is far
    behind the live root frontier.  That metadata is not evidence that L0
    must be replayed, but it *is* evidence that this compact higher-level
    input cannot be safely stitched from a tail alone: a newly projected L0
    atom can change the historical partition.  Reclassify only this level
    from its already-updated lower-level input and let subsequent levels
    consume that result.
    """
    payload = old_entry.get("payload") or {}
    if not isinstance(payload, Mapping):
        return None
    by_idx = {
        int(row["idx"]): row
        for row in current_input
        if isinstance(row, Mapping) and row.get("idx") is not None
    }

    def root_span(raw_range: Any) -> tuple[int, int] | None:
        if not isinstance(raw_range, (list, tuple)) or len(raw_range) < 2:
            return None
        try:
            start, end = int(raw_range[0]), int(raw_range[1])
        except (TypeError, ValueError):
            return None
        if start <= 0 or end < start:
            return None
        rows = [by_idx[idx] for idx in range(start, end + 1) if idx in by_idx]
        roots: list[int] = []
        for row in rows:
            roots.extend(_root_l0_indices(row))
        if not roots:
            return None
        return min(roots), max(roots)

    def repair_ranges(repair: Mapping[str, Any]) -> list[Any]:
        ranges: list[Any] = []
        for key in (
            "replacement_range",
            "fallback_structural_outer_range",
            "source_range",
        ):
            if repair.get(key) is not None:
                ranges.append(repair.get(key))
        for key in ("replacement_ranges", "source_ranges"):
            value = repair.get(key)
            if isinstance(value, (list, tuple)):
                ranges.extend(value)
        return ranges

    fallback = payload.get("fallback_repair") or {}
    repairs = fallback.get("repairs") if isinstance(fallback, Mapping) else None
    for repair in repairs or []:
        if not isinstance(repair, Mapping):
            continue
        for raw_range in repair_ranges(repair):
            span = root_span(raw_range)
            if span is None:
                # A range that cannot be mapped to this level's compact
                # input is not safely stitchable.  Ignore clearly stale
                # ranges beyond the current input; otherwise fail closed.
                if isinstance(raw_range, (list, tuple)) and len(raw_range) >= 2:
                    try:
                        start, end = int(raw_range[0]), int(raw_range[1])
                    except (TypeError, ValueError):
                        continue
                    if start <= len(by_idx) and end >= start:
                        return "nonlocal_repair_dependency"
                continue
            # A repair crossing or preceding the live seam can absorb an
            # appended atom.  Recompute this compact level in full instead
            # of pretending that a tail stitch is equivalent.
            if span[0] < int(level_root_start):
                return "nonlocal_repair_dependency"

    for unit in payload.get("final_units") or []:
        if not isinstance(unit, Mapping):
            continue
        if str(unit.get("unit_type") or "") not in {"boundary_pending", "residual"}:
            continue
        span = _segment_root_range(unit)
        if span is None or span[0] < int(level_root_start):
            return "nonlocal_pending_dependency"
    return None


def _classify_incremental_report(
    previous_state: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    root_start: int,
    level_root_starts: Mapping[str, int] | None = None,
    level_metrics: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Recompute each recursive level from its own dependency-closed tail.

    Higher levels consume the already stitched output of the lower level;
    they are never rebuilt from a root slice that discarded their stable
    prefix.  This is what makes the append path both incremental and
    structurally equivalent to a cold replay.
    """
    previous_report = _report_from_state(previous_state)
    previous_levels = {
        str(entry.get("level") or ""): entry
        for entry in previous_report.get("levels") or []
        if isinstance(entry, Mapping)
    }
    current_input: list[dict[str, Any]] = canonicalize_root_l0_segments(rows)
    stitched_levels: list[dict[str, Any]] = []
    global_l0_payload: dict[str, Any] | None = None
    for level_number in range(MAX_RECURSIVE_LEVEL):
        level_name = f"L{level_number}"
        level_root_start = int(
            (level_root_starts or {}).get(level_name, root_start)
        )
        if not current_input:
            break
        old_entry = previous_levels.get(level_name)
        if old_entry is None:
            # A new materialized level has no persisted prefix.  Its input is
            # already compressed by lower-level stitching, so classifying the
            # complete (small) level is still incremental in root complexity.
            entry = _classify_recursive_level(
                current_input,
                symbol=symbol,
                level_name=level_name,
            )
            if level_metrics is not None:
                level_metrics.append({
                    "level": level_name,
                    "root_start": level_root_start,
                    "input_count": len(current_input),
                    "recomputed_input_count": len(current_input),
                    "stable_prefix_input_count": 0,
                    "mode": "new_level",
                })
        else:
            expanded_root_start = level_root_start
            expanded_root_start = _expand_root_start_to_live_seam(
                old_entry,
                expanded_root_start,
            )
            if expanded_root_start < level_root_start:
                level_root_start = expanded_root_start
            mutable_positions = [
                position
                for position, row in enumerate(current_input)
                if _row_overlaps_root(row, level_root_start)
            ]
            broad_pending = any(
                str(unit.get("unit_type") or "") in {"boundary_pending", "residual"}
                and bool(unit.get("dynamic"))
                and (_segment_root_range(unit) or (10**18, 10**18))[0] < level_root_start
                for unit in (old_entry.get("payload") or {}).get("final_units") or []
                if isinstance(unit, Mapping)
            )
            level_fallback_reason = None
            if level_number > 0:
                level_fallback_reason = _level_full_fallback_reason(
                    old_entry,
                    current_input,
                    level_root_start=level_root_start,
                )
            if broad_pending:
                level_fallback_reason = "nonlocal_pending_dependency"
            # Build the complete classifier frontier once for this compact
            # level.  Tail repair is allowed only when every frozen unit before
            # the seam is geometrically identical to the persisted state.
            # Otherwise repair the level globally; do not discard the input or
            # force unrelated symbols through a root/full replay.
            global_level_payload: dict[str, Any] | None = None
            base_prefix_diagnostics: dict[str, Any] | None = None
            if mutable_positions:
                if level_number == 0:
                    if global_l0_payload is None:
                        global_l0_payload = classify_l0_same_level_walks(
                            current_input,
                            symbol=symbol,
                            base_level=level_name,
                        )
                    global_level_payload = global_l0_payload
                else:
                    global_level_payload = classify_l0_same_level_walks(
                        current_input,
                        symbol=symbol,
                        base_level=level_name,
                    )
                base_prefix_equal, base_prefix_diagnostics = _compare_global_base_stable_prefix(
                    old_entry,
                    global_level_payload,
                    seam_root_start=level_root_start,
                )
                if not base_prefix_equal and level_fallback_reason is None:
                    level_fallback_reason = "base_prefix_geometry_changed"
            if level_fallback_reason:
                # The input at this level is already a compact projection of
                # L0.  Reclassifying only this level is still incremental in
                # root complexity and avoids fabricating a pending seam from
                # an aggregate that spans the stable prefix.  The lower level
                # remains stitched and the fresh output becomes the input for
                # the next recursive level.
                if global_level_payload is None:
                    global_level_payload = classify_l0_same_level_walks(
                        current_input,
                        symbol=symbol,
                        base_level=level_name,
                    )
                entry = _classify_global_full_repair_entry(
                    current_input,
                    symbol=symbol,
                    level_name=level_name,
                    global_payload=global_level_payload,
                )
                if level_metrics is not None:
                    metric = {
                        "level": level_name,
                        "root_start": level_root_start,
                        "input_count": len(current_input),
                        "recomputed_input_count": len(current_input),
                        "stable_prefix_input_count": 0,
                        "mode": "level_full_repair_fallback",
                        "reason": level_fallback_reason,
                    }
                    if base_prefix_diagnostics is not None:
                        metric["base_prefix"] = base_prefix_diagnostics
                    level_metrics.append(metric)
                stitched_levels.append(entry)
                current_input = [dict(row) for row in entry.get("next_segments") or []]
                continue
            if not mutable_positions:
                entry = dict(old_entry)
                entry["payload"] = dict(old_entry.get("payload") or {})
                entry["next_segments"] = [
                    dict(row) for row in old_entry.get("next_segments") or []
                ]
                if level_metrics is not None:
                    level_metrics.append({
                        "level": level_name,
                        "root_start": level_root_start,
                        "input_count": len(current_input),
                        "recomputed_input_count": 0,
                        "stable_prefix_input_count": len(current_input),
                        "mode": "stable",
                    })
            else:
                tail_begin = max(0, min(mutable_positions))
                # A suffix classifier needs one confirmed predecessor to
                # establish its alternating direction and terminal state.  Do
                # not use a fixed warm-up count: if that whole-unit guard does
                # not project identically to the persisted stable output, move
                # one complete confirmed unit/family further left and retry.
                seam_root_start = int(level_root_start)
                guard_candidates = _confirmed_guard_candidates(
                    old_entry,
                    seam_root_start,
                )
                tail_entry: dict[str, Any] | None = None
                tail_input: list[dict[str, Any]] = []
                guard_root_start: int | None = None
                guard_attempts = 0
                for candidate_root_start, _guard_unit in guard_candidates:
                    candidate_positions = [
                        position
                        for position, row in enumerate(current_input)
                        if _row_overlaps_root(row, candidate_root_start)
                    ]
                    if not candidate_positions:
                        continue
                    guard_attempts += 1
                    candidate_tail_begin = max(0, min(candidate_positions))
                    # Classifier indices are level-local.  Preserve recursive
                    # root provenance while renumbering the dependency slice
                    # so projected units can be offset exactly once at seam.
                    candidate_tail_entry = _classify_l0_global_tail_entry(
                        current_input,
                        symbol=symbol,
                        level_name=level_name,
                        guard_root_start=candidate_root_start,
                        global_payload=global_level_payload,
                    )
                    candidate_tail_input = [
                        dict(row)
                        for row in (candidate_tail_entry.get("payload") or {}).get("segments") or []
                    ]
                    if not _guard_projection_matches(
                        old_entry,
                        candidate_tail_entry,
                        guard_root_start=candidate_root_start,
                        seam_root_start=seam_root_start,
                    ):
                        if guard_attempts >= MAX_CONFIRMED_GUARD_ATTEMPTS:
                            break
                        continue
                    tail_begin = candidate_tail_begin
                    tail_input = candidate_tail_input
                    tail_entry = candidate_tail_entry
                    guard_root_start = int(candidate_root_start)
                    break
                if tail_entry is None and not guard_candidates:
                    # There is no stable prefix at this level (the seam is at
                    # the physical first input atom).  Preserve the historical
                    # initial-window behavior: classify that compact input as
                    # a level-local full slice, but do not call it a seam
                    # failure when nothing could have served as a guard.
                    first_root = min(
                        (min(_root_indices(row)) for row in current_input if _root_indices(row)),
                        default=1,
                    )
                    if seam_root_start <= int(first_root):
                        tail_entry = _classify_l0_global_tail_entry(
                            current_input,
                            symbol=symbol,
                            level_name=level_name,
                            guard_root_start=first_root,
                            global_payload=global_level_payload,
                        )
                        candidate_tail_input = [
                            dict(row)
                            for row in (tail_entry.get("payload") or {}).get("segments") or []
                        ]
                        tail_input = candidate_tail_input
                if tail_entry is None and not old_entry.get("next_segments"):
                    # A terminal materialized level can have no projected
                    # output yet (for example L3 while L4 has not formed).
                    # There is then no published atom against which a guard
                    # projection could be compared; classify the compact
                    # mutable suffix using the pre-guard path and let the
                    # level validator enforce coverage/direction.
                    # No projected guard exists at this terminal level.  A
                    # full repair of the compact current input is the only
                    # proof-safe path; a local classifier would lose the
                    # global frontier just established above.
                    if global_level_payload is None:
                        global_level_payload = classify_l0_same_level_walks(
                            current_input,
                            symbol=symbol,
                            base_level=level_name,
                        )
                    tail_entry = _classify_global_full_repair_entry(
                        current_input,
                        symbol=symbol,
                        level_name=level_name,
                        global_payload=global_level_payload,
                    )
                    tail_input = [dict(row) for row in current_input]
                    if level_metrics is not None:
                        level_metrics.append({
                            "level": level_name,
                            "root_start": level_root_start,
                            "input_count": len(current_input),
                            "recomputed_input_count": len(current_input),
                            "stable_prefix_input_count": 0,
                            "mode": "level_full_repair_fallback",
                            "reason": "terminal_level_without_guard",
                        })
                    stitched_levels.append(tail_entry)
                    current_input = [dict(row) for row in tail_entry.get("next_segments") or []]
                    continue
                if tail_entry is None:
                    # No confirmed seam can be proven from this level's
                    # persisted state.  A higher recursive level can be
                    # safely rebuilt from the already compact lower-level
                    # input; do not discard the whole append update.  L0 has
                    # no cheaper authoritative input, so the caller performs
                    # its explicit full fallback rather than publishing a
                    # guessed tail.
                    if global_level_payload is None:
                        global_level_payload = classify_l0_same_level_walks(
                            current_input,
                            symbol=symbol,
                            base_level=level_name,
                        )
                    entry = _classify_global_full_repair_entry(
                        current_input,
                        symbol=symbol,
                        level_name=level_name,
                        global_payload=global_level_payload,
                    )
                    if level_metrics is not None:
                        level_metrics.append({
                            "level": level_name,
                            "root_start": level_root_start,
                            "input_count": len(current_input),
                            "recomputed_input_count": len(current_input),
                            "stable_prefix_input_count": 0,
                            "mode": "level_full_repair_fallback",
                            "reason": "confirmed_guard_projection_mismatch",
                            "guard_attempts": guard_attempts,
                        })
                    stitched_levels.append(entry)
                    current_input = [dict(row) for row in entry.get("next_segments") or []]
                    continue
                if (
                    not tail_entry.get("next_segments")
                    and old_entry.get("next_segments")
                    and any(
                        str(unit.get("unit_type") or "") == "walk"
                        and (_segment_root_range(unit) or (0, 0))[1] >= level_root_start
                        for unit in (old_entry.get("payload") or {}).get("final_units") or []
                        if isinstance(unit, Mapping)
                    )
                ):
                    # A terminal walk collapsing to a fresh pending tail is
                    # exactly the case where the prior partition boundary may
                    # absorb the append.  Without a persisted solver frontier
                    # repair this compact level globally rather than forcing
                    # a root/input full replay.
                    if global_level_payload is None:
                        global_level_payload = classify_l0_same_level_walks(
                            current_input,
                            symbol=symbol,
                            base_level=level_name,
                        )
                    entry = _classify_global_full_repair_entry(
                        current_input,
                        symbol=symbol,
                        level_name=level_name,
                        global_payload=global_level_payload,
                    )
                    if level_metrics is not None:
                        level_metrics.append({
                            "level": level_name,
                            "root_start": level_root_start,
                            "input_count": len(current_input),
                            "recomputed_input_count": len(current_input),
                            "stable_prefix_input_count": 0,
                            "mode": "level_full_repair_fallback",
                            "reason": "terminal_walk_absorbed_append",
                        })
                    stitched_levels.append(entry)
                    current_input = [dict(row) for row in entry.get("next_segments") or []]
                    continue
                entry = _stitch_level_entry(
                    old_entry,
                    tail_entry,
                    root_start=level_root_start,
                    level_name=level_name,
                    tail_input_with_provenance=tail_input,
                    global_classifier_segments=(
                        (global_level_payload or {}).get("segments")
                        if isinstance(global_level_payload, Mapping)
                        else None
                    ),
                )
                if entry is None:
                    return None
                if level_metrics is not None:
                    level_metrics.append({
                        "level": level_name,
                        "root_start": level_root_start,
                        "input_count": len(current_input),
                        "recomputed_input_count": len(current_input) - tail_begin,
                        "stable_prefix_input_count": tail_begin,
                        "mode": "tail_stitch",
                        "guard_root_start": guard_root_start,
                        "guard_attempts": guard_attempts,
                    })
                prefix_rows = [
                    row for row in entry.get("next_segments") or []
                    if _root_indices(row) and max(_root_indices(row)) < level_root_start
                ]
                tail_rows = [
                    row for row in entry.get("next_segments") or []
                    if _root_indices(row) and max(_root_indices(row)) >= level_root_start
                ]
                if prefix_rows and tail_rows:
                    if str(prefix_rows[-1].get("direction") or "") == str(tail_rows[0].get("direction") or ""):
                        return None
        stitched_levels.append(entry)
        current_input = [dict(row) for row in entry.get("next_segments") or []]
    if not stitched_levels:
        return None
    return {
        "schema_version": "same_level_recursive_l0_to_l4_v2",
        "symbol": str(previous_report.get("symbol") or symbol),
        "requested_max_level": MAX_RECURSIVE_LEVEL,
        "levels": stitched_levels,
        "highest_materialized_level": (
            f"L{len(stitched_levels)}"
            if stitched_levels[-1].get("output_segment_count")
            else stitched_levels[-1].get("level")
        ),
    }


def _strip_internal_state_provenance(report: Mapping[str, Any]) -> dict[str, Any]:
    """Remove seam-only provenance grafts from the externally returned report.

    Persisted state keeps a provenance-rich ``segments`` copy so the next
    append can locate each level's root seam.  The public recursive report,
    however, must retain the exact classifier payload shape produced by a
    cold replay; those internal source-index fields are already present on
    projected ``next_segments`` where consumers expect them.

    The L0 authoritative state also enriches final units with seam-only
    fields (``dynamic``, ``root_range`` and source-unit/root grafts).  Those
    fields are required by the append closure, but are not part of the public
    classifier payload.  Strip them from the public copy only; callers must
    build/persist the next state from the enriched report before invoking
    this projection.
    """
    output = dict(report)
    levels: list[dict[str, Any]] = []
    internal_keys = {
        "source_root_l0_segment_indices",
        "source_l0_segment_indices",
        "source_level_local_indices",
    }
    for entry in report.get("levels") or []:
        if not isinstance(entry, Mapping):
            continue
        cloned = dict(entry)
        payload = dict(entry.get("payload") or {})
        if str(entry.get("level") or "") == "L0" and payload.get("classifier_segments"):
            # Incremental stitching keeps a compact seam/provenance view in
            # ``segments`` and the complete classifier frontier privately.
            # Publish the latter for L0 so the public classifier payload has
            # the same deterministic metadata as a cold replay; formal root
            # provenance remains in the bundle's compact/provenance outputs.
            payload["segments"] = [
                dict(row)
                for row in payload.get("classifier_segments") or []
                if isinstance(row, Mapping)
            ]
        payload["segments"] = [
            {
                key: value
                for key, value in dict(row).items()
                if key not in internal_keys
            }
            for row in payload.get("segments") or []
            if isinstance(row, Mapping)
        ]
        # These fields are state seam metadata, not classifier business
        # structure.  Keep the stripping scoped to L0 final-unit payloads:
        # higher-level rows may carry legitimate root provenance that belongs
        # in the public recursive report/provenance artifacts.
        if str(entry.get("level") or "") == "L0":
            unit_internal_keys = {
                "dynamic",
                "root_range",
                "source_root_l0_segment_indices",
                "source_final_unit_ids",
                "source_final_unit_labels",
                "fallback_structural_family_ids",
                "fallback_structural_outer_range",
            }
            for field in ("final_units", "pre_fallback_final_units"):
                if field not in payload:
                    continue
                payload[field] = [
                    {
                        key: value
                        for key, value in dict(row).items()
                        if key not in unit_internal_keys
                    }
                    for row in payload.get(field) or []
                    if isinstance(row, Mapping)
                ]
            classifier_units = payload.get("classifier_final_units") or []
            if classifier_units:
                # The global classifier frontier was already computed for the
                # seam guard.  Publish that complete, cold-equivalent
                # pre-fallback partition instead of the local tail slice;
                # this does not invoke another repair/classifier pass.
                payload["pre_fallback_final_units"] = [
                    {
                        key: value
                        for key, value in dict(row).items()
                        if key not in unit_internal_keys
                    }
                    for row in classifier_units
                    if isinstance(row, Mapping)
                ]
        # ``classifier_final_units`` is a private global-frontier aid.  It is
        # consumed above for the L0 pre-fallback projection and never belongs
        # in the public report at any recursive level.
        payload.pop("classifier_final_units", None)
        cloned["payload"] = payload
        levels.append(cloned)
    output["levels"] = levels
    # Incremental stitching is intentionally represented as a level list, but
    # the public report contract also carries the static rule declaration used
    # by a cold replay.  Add it to the projection without changing private
    # state or invoking any classifier work.
    output.setdefault("rules", dict(_RECURSIVE_RULES))
    return output


def classify_same_level_authoritative(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
    previous_state: Mapping[str, Any] | None = None,
    algorithm_revision: str = "",
    force_full: bool = False,
) -> dict[str, Any]:
    """Classify one authoritative bundle with dynamic dependency-closed append updates."""
    rows = [dict(row) for row in l0_segments]
    algorithm_revision = str(algorithm_revision or "unversioned")
    diagnostics: dict[str, Any] = {}
    state_validation = validate_same_level_state(
        previous_state,
        rows,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
    )
    can_increment = bool(
        not force_full
        and previous_state
        and state_validation.get("valid")
        and state_validation.get("append_only")
    )
    if (
        not force_full
        and previous_state
        and state_validation.get("valid")
        and not state_validation.get("append_only")
    ):
        # The current input is exactly the state-bound prefix.  Reuse the
        # persisted current report; never reinterpret an old full audit as a
        # current bundle and never spend a periodic tick on a full replay.
        return {
            "report": _strip_internal_state_provenance(_report_from_state(previous_state)),
            "update_mode": "stable_noop",
            "requires_full_audit": False,
            "diagnostics": {
                "reason": "stable_noop_same_input",
                "state_validation": state_validation,
                "global_frontier_input_count": 0,
                "tail_repair_input_count": 0,
            },
            "next_state": dict(previous_state),
        }
    if not can_increment:
        report = classify_same_level_recursive(rows, symbol=symbol, max_level=MAX_RECURSIVE_LEVEL)
        reason = "forced_full" if force_full else str(state_validation.get("reason") or "initial_full")
        update_mode = "forced_full_recompute" if force_full else ("fallback_full" if previous_state else "full_recompute")
        diagnostics.update({"reason": reason, "state_validation": state_validation})
        dependency = None
        next_state = _build_next_state(
            report,
            rows,
            symbol=symbol,
            base_level=base_level,
            algorithm_revision=algorithm_revision,
            dependency=dependency,
        )
        return {
            "report": _strip_internal_state_provenance(report),
            "update_mode": update_mode,
            "requires_full_audit": True,
            "diagnostics": diagnostics,
            "next_state": next_state,
        }

    dependency = _dependency_closure(previous_state, len(rows))
    if dependency is None or int(dependency.get("root_start") or 0) > len(rows):
        diagnostics.update({"reason": "dependency_closure_uncertain", "state_validation": state_validation})
        report = classify_same_level_recursive(rows, symbol=symbol, max_level=MAX_RECURSIVE_LEVEL)
        next_state = _build_next_state(
            report,
            rows,
            symbol=symbol,
            base_level=base_level,
            algorithm_revision=algorithm_revision,
            dependency=None,
        )
        return {
            "report": _strip_internal_state_provenance(report),
            "update_mode": "fallback_full",
            "requires_full_audit": True,
            "diagnostics": diagnostics,
            "next_state": next_state,
        }

    root_start = int(dependency["root_start"])
    level_metrics: list[dict[str, Any]] = []
    stitched = _classify_incremental_report(
        previous_state,
        rows,
        symbol=symbol,
        root_start=root_start,
        level_root_starts=dependency.get("level_root_starts") or {},
        level_metrics=level_metrics,
    )
    if stitched is None:
        diagnostics.update({"reason": "incremental_seam_uncertain", "root_recompute_range": [root_start, len(rows)], "state_validation": state_validation})
        report = classify_same_level_recursive(rows, symbol=symbol, max_level=MAX_RECURSIVE_LEVEL)
        next_state = _build_next_state(
            report,
            rows,
            symbol=symbol,
            base_level=base_level,
            algorithm_revision=algorithm_revision,
            dependency=dependency,
        )
        return {
            "report": _strip_internal_state_provenance(report),
            "update_mode": "fallback_full",
            "requires_full_audit": True,
            "diagnostics": diagnostics,
            "next_state": next_state,
        }
    # A level may widen its seam to an actual persisted repair boundary during
    # stitching (for example an endpoint repartition immediately preceding the
    # terminal unit).  Publish that effective seam, not the pre-classification
    # candidate, so diagnostics and the next compact state describe the work
    # that was really recomputed.
    effective_level_roots = {
        str(metric.get("level") or ""): int(metric["root_start"])
        for metric in level_metrics
        if metric.get("root_start") is not None
    }
    effective_root_start = int(effective_level_roots.get("L0", root_start))
    dependency = dict(dependency)
    persisted_level_roots = dict(dependency.get("level_root_starts") or {})
    persisted_level_roots.update(effective_level_roots)
    dependency["level_root_starts"] = persisted_level_roots
    dependency["root_start"] = effective_root_start
    dependency["stable_prefix_root_end"] = effective_root_start - 1
    dependency["root_end"] = max(int(dependency.get("root_end") or 0), len(rows))
    dependency_ranges = [list(value) for value in dependency.get("ranges") or []]
    effective_range = [effective_root_start, len(rows)]
    if effective_range not in dependency_ranges:
        dependency_ranges.append(effective_range)
    dependency["ranges"] = dependency_ranges
    root_start = effective_root_start
    diagnostics.update({
        "state_validation": state_validation,
        "dependency_closure": dependency,
        "root_recompute_range": [root_start, len(rows)],
        "recomputed_root_segment_count": len(rows[root_start - 1 :]),
        "levels": level_metrics,
        "global_frontier_input_count": len(rows),
        "tail_repair_input_count": sum(
            int(metric.get("recomputed_input_count") or 0)
            for metric in level_metrics
            if str(metric.get("mode") or "") == "tail_stitch"
        ),
    })
    next_state = _build_next_state(
        stitched,
        rows,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
        dependency=dependency,
    )
    return {
        "report": _strip_internal_state_provenance(stitched),
        "update_mode": "incremental",
        "requires_full_audit": False,
        "diagnostics": diagnostics,
        "next_state": next_state,
    }


# Descriptive aliases used by the production adapters and external callers.
authoritative_same_level_outcome = classify_same_level_authoritative
classify_l0_to_l4_authoritative = classify_same_level_authoritative


__all__ = [
    "MAX_RECURSIVE_LEVEL",
    "MIN_RECURSIVE_LEVEL",
    "canonicalize_root_l0_segments",
    "classify_l0_to_l4",
    "classify_same_level_recursive",
    "classify_same_level_authoritative",
    "classify_l0_to_l4_authoritative",
    "authoritative_same_level_outcome",
    "validate_same_level_state",
    "canonical_input_revision",
    "bind_market_input_revision",
    "project_confirmed_walks_to_next_level",
]
