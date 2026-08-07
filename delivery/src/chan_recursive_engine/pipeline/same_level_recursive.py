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


MIN_RECURSIVE_LEVEL = 1
MAX_RECURSIVE_LEVEL = 4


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
    for local_idx, source in enumerate(source_segments, start=1):
        row = dict(source)
        source_idx = int(row.get("idx", local_idx))
        row["idx"] = int(local_idx)
        row.setdefault("name", f"L0.{local_idx - 1}")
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
    boundary fragments are intentionally absent because they are not confirmed
    same-level walks and therefore cannot become higher-level segments.
    """
    by_idx = {int(row["idx"]): dict(row) for row in input_segments if row.get("idx") is not None}
    projected: list[dict[str, Any]] = []
    walks = [
        dict(row)
        for row in level_payload.get("final_units") or []
        if str(row.get("unit_type") or "") == "walk"
    ]
    walks.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))

    for walk in walks:
        source_indices = [int(value) for value in walk.get("segment_indices") or [] if int(value) in by_idx]
        if not source_indices:
            continue
        source_rows = [by_idx[value] for value in source_indices]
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
                "is_sure": True,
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


def _validate_recursive_level(
    *,
    level_payload: Mapping[str, Any],
    input_segments: Sequence[Mapping[str, Any]],
    next_segments: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    units = [dict(row) for row in level_payload.get("final_units") or []]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])))
    walks = [row for row in units if str(row.get("unit_type") or "") == "walk"]
    residuals = [
        row
        for row in units
        if str(row.get("unit_type") or "") not in {"walk", "boundary_pending"}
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
    for walk in walks:
        indices = [int(value) for value in walk.get("segment_indices") or [] if int(value) in by_idx]
        if not indices:
            nonprojectable_ids.append(int(walk.get("final_unit_id", -1)))
            continue
        first, last = by_idx[indices[0]], by_idx[indices[-1]]
        geometry = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
        if str(walk.get("direction") or "") != geometry:
            nonprojectable_ids.append(int(walk.get("final_unit_id", -1)))
    max_input_idx = max(by_idx, default=0)
    nonprojectable_rows = [row for row in walks if int(row.get("final_unit_id", -1)) in nonprojectable_ids]
    only_edge_nonprojectable = all(
        int(row.get("start_seg_idx", -1)) == 1 or int(row.get("end_seg_idx", -1)) == max_input_idx
        for row in nonprojectable_rows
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
        "boundary_pending_count": int(len(pending_positions)),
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
            row.update(
                {
                    "unit_type": "boundary_pending",
                    "source_layer": "recursive_edge_direction_pending",
                    "boundary_pending_reason": "declared_direction_disagrees_with_endpoint_geometry",
                    "geometric_direction": geometry,
                }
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

    The fallback solver is allowed to repair the interior, but an unresolved
    prefix/suffix is still an unfinished input boundary.  Promoting that
    boundary to the next level creates an edge singleton that the recursive
    contract explicitly rejects.  Normalize only the physical edge failures
    and the first/last *confirmed* walk when it is a controlled singleton;
    middle singleton turns remain confirmed and retain their provenance.

    No coverage or provenance field is removed from a demoted unit.  The row
    remains in ``final_units`` as ``boundary_pending`` so the level validator
    can account for every source atom while projection ignores it.
    """
    normalized = [dict(row) for row in units]
    if not normalized:
        return normalized
    max_input_idx = max(
        (int(row.get("idx")) for row in input_segments if row.get("idx") is not None),
        default=0,
    )
    audit_rows = [
        dict(row)
        for row in (dict(audit or {}).get("unit_audits") or [])
        if isinstance(row, Mapping)
    ]
    failed_edge_ids = {
        int(row.get("final_unit_id", -1))
        for row in audit_rows
        if str(row.get("status") or "") == "fail"
        and (
            int(row.get("start_seg_idx", -1)) == 1
            or int(row.get("end_seg_idx", -1)) == max_input_idx
        )
    }
    def _demote(unit: Mapping[str, Any], reasons: Sequence[str]) -> bool:
        """Demote one confirmed edge walk without touching provenance."""
        row = dict(unit)
        if str(row.get("unit_type") or "") != "walk":
            return False
        start = int(row.get("start_seg_idx", -1))
        end = int(row.get("end_seg_idx", -1))
        if start == 1 and end == max_input_idx:
            side = "both"
        elif start == 1:
            side = "prefix"
        elif end == max_input_idx:
            side = "suffix"
        else:
            # This is an exposed sequence edge after a previous physical edge
            # was demoted.  It is deliberately retained as pending rather
            # than moving a boundary or demoting middle singleton turns.
            side = "sequence_edge"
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
        if unit_id in failed_edge_ids and str(row.get("unit_type") or "") == "walk":
            _demote(row, ("fallback_audit_edge_failure",))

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
    # single-segment exception, demote it and repeat.  This converges because
    # each pass only changes a walk to pending; middle singleton turns are
    # never examined and therefore keep their coverage/provenance.
    while True:
        walk_positions = [
            pos
            for pos, row in enumerate(normalized)
            if str(row.get("unit_type") or "") == "walk"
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
    projection_ms = (perf_counter() - projection_started) * 1000.0
    return {
        "level": level_name,
        "next_level": next_level_name,
        "input_segment_count": int(len(current_segments)),
        "output_segment_count": int(len(next_segments)),
        "validation": _validate_recursive_level(
            level_payload=payload,
            input_segments=current_segments,
            next_segments=next_segments,
        ),
        "payload": payload,
        "next_segments": next_segments,
        "timings_ms": {
            "classifier": round(classifier_ms, 3),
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
        next_segments = entry["next_segments"]
        if not next_segments:
            break
        current_segments = next_segments
        current_level += 1

    return {
        "schema_version": "same_level_recursive_l0_to_l4_v2",
        "symbol": str(symbol),
        "requested_max_level": int(target_level),
        "rules": {
            "classifier": "reuse_classify_l0_same_level_walks_then_final_fallback_repair_at_every_level",
            "projection": "every_confirmed_same_level_walk_including_ggdd_single_segment_turn_projects_to_one_atomic_segment_at_next_level",
            "provenance": "each higher-level segment retains source_level_local_indices_and_source_root_l0_segment_indices",
            "boundary_pending": "unconfirmed boundary fragments stop_projection_and_never_become_higher_level_segments",
            "no_reverse_mutation": "higher_level_results_do_not_modify_lower_level_final_units",
        },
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

_STATE_SCHEMA_VERSION = "same_level_sidepath_state_v2"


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
    return [_revision(dict(row)) for row in rows]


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
        if start <= 0 or end < start:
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
                if ranges[-1][1] < terminal_start:
                    ranges.pop()

        # Only the tail units are mutable on an append.  Their provenance can
        # expand into lower-level families, so every supplied root range is
        # retained and closed below by the caller.
        for key in ("boundary_pending", "residual", "dynamic_units"):
            for row in raw_level.get(key) or []:
                if isinstance(row, Mapping):
                    add_range(_segment_root_range(row))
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
    start = min(row[0] for row in ranges)
    end = max(row[1] for row in ranges)
    # The persisted terminal unit already carries the classifier's complete
    # seam state.  Do not add a fixed predecessor index/count here: if the
    # local replay cannot reproduce the seam, the caller will fall back to a
    # full replay rather than silently widening the closure.
    recompute_start = start
    return {
        "ranges": all_ranges,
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
    for position, row in enumerate(next_segments):
        root_range = _segment_root_range(row)
        if root_range:
            roots.append({
                "root_range": list(root_range),
                "source_root_l0_segment_indices": list(_root_l0_indices(row)),
                "dynamic": bool(position == len(next_segments) - 1),
            })
    return {
        "level": str(entry.get("level") or ""),
        "next_level": str(entry.get("next_level") or ""),
        "input_segment_count": int(entry.get("input_segment_count") or len(payload.get("segments") or [])),
        "output_segment_count": int(entry.get("output_segment_count") or len(entry.get("next_segments") or [])),
        "segments": segments,
        "classifier_segments": [
            dict(row) for row in payload.get("segments") or [] if isinstance(row, Mapping)
        ],
        "final_units": units,
        "boundary_pending": pending,
        "residual": residual,
        "audit": dict((payload.get("fallback_repair") or {}).get("after_audit") or {}),
        "fallback_repair": dict(payload.get("fallback_repair") or {}),
        "next_segments": [dict(row) for row in entry.get("next_segments") or [] if isinstance(row, Mapping)],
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
                for row in previous_entry.get("next_segments") or []
                if isinstance(row, Mapping)
            ]
        level_state = _state_level_from_entry(entry, segments_override=level_segments)
        levels[str(entry.get("level") or "")] = level_state
    core: dict[str, Any] = {
        "schema_version": _STATE_SCHEMA_VERSION,
        "symbol": str(symbol),
        "base_level": str(base_level),
        "algorithm_revision": str(algorithm_revision),
        "input_revision": _revision([dict(row) for row in rows]),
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
    if symbol and str(state.get("symbol") or "") != str(symbol):
        return {"valid": False, "reason": "state_symbol_mismatch"}
    if base_level and str(state.get("base_level") or "") != str(base_level):
        return {"valid": False, "reason": "state_base_level_mismatch"}
    if algorithm_revision and str(state.get("algorithm_revision") or "") != str(algorithm_revision):
        return {"valid": False, "reason": "state_algorithm_revision_mismatch"}
    revision = state.get("revision")
    core = {key: value for key, value in state.items() if key != "revision"}
    if str(revision or "") != _revision(core):
        return {"valid": False, "reason": "state_revision_mismatch"}
    previous_prefix = list(state.get("input_prefix_revisions") or [])
    if len(previous_prefix) != int(state.get("input_segment_count") or 0):
        return {"valid": False, "reason": "state_input_prefix_length_mismatch"}
    current_prefix = _state_input_prefix_revisions(rows)
    if len(current_prefix) < len(previous_prefix) or current_prefix[: len(previous_prefix)] != previous_prefix:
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
        if "name" in row:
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


def _report_from_state(state: Mapping[str, Any]) -> dict[str, Any]:
    levels: list[dict[str, Any]] = []
    for level_name in sorted((state.get("levels") or {}).keys(), key=lambda value: int(str(value).lstrip("L") or 0)):
        raw = state["levels"][level_name]
        payload = {
            "schema_version": "same_level_state_payload_v1",
            "base_level": str(level_name),
            "segments": [
                dict(row)
                for row in (raw.get("classifier_segments") or raw.get("segments") or [])
            ],
            "final_units": [dict(row) for row in raw.get("final_units") or []],
            "fallback_repair": dict(raw.get("fallback_repair") or {}),
        }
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
        selected_tail_units,
        segment_offset=len(prefix_input),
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
    for row in output_rows[len(prefix_output):]:
        local_id = row.get("source_final_unit_id")
        if local_id is None:
            continue
        try:
            global_id = int(local_id) + tail_unit_offset
        except (TypeError, ValueError):
            continue
        row["source_final_unit_id"] = global_id
        unit = unit_by_id.get(global_id)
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
    payload["final_units"] = units
    payload["fallback_repair"] = dict(tail_payload.get("fallback_repair") or {})
    validation = _validate_recursive_level(
        level_payload=payload,
        input_segments=input_rows,
        next_segments=output_rows,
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
    return {
        "level": level_name,
        "next_level": f"L{int(str(level_name).lstrip('L') or 0) + 1}",
        "input_segment_count": len(input_rows),
        "output_segment_count": len(output_rows),
        "validation": validation,
        "payload": payload,
        "next_segments": output_rows,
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
        if level == "L0":
            input_rows = canonicalize_root_l0_segments(rows)
        if not input_rows and (old_input or tail_input):
            return None
        payload = dict(tail_payload)
        payload["segments"] = input_rows
        payload["final_units"] = units
        payload["fallback_repair"] = dict(tail_payload.get("fallback_repair") or {})
        validation = _validate_recursive_level(
            level_payload=payload,
            input_segments=input_rows,
            next_segments=output_rows,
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
                "output_segment_count": len(output_rows),
                "validation": validation,
                "payload": payload,
                "next_segments": output_rows,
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


def _classify_incremental_report(
    previous_state: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    root_start: int,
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
    for level_number in range(MAX_RECURSIVE_LEVEL):
        level_name = f"L{level_number}"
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
        else:
            mutable_positions = [
                position
                for position, row in enumerate(current_input)
                if _row_overlaps_root(row, root_start)
            ]
            broad_pending = any(
                str(unit.get("unit_type") or "") in {"boundary_pending", "residual"}
                and (_segment_root_range(unit) or (10**18, 10**18))[0] < root_start
                for unit in (old_entry.get("payload") or {}).get("final_units") or []
                if isinstance(unit, Mapping)
            )
            if broad_pending:
                # The input at this level is already a compact projection of
                # L0.  Reclassifying that small level is still incremental in
                # root complexity and avoids fabricating a pending seam from
                # an aggregate that spans the stable prefix.
                entry = _classify_recursive_level(
                    current_input,
                    symbol=symbol,
                    level_name=level_name,
                )
                stitched_levels.append(entry)
                current_input = [dict(row) for row in entry.get("next_segments") or []]
                continue
            if not mutable_positions:
                entry = dict(old_entry)
                entry["payload"] = dict(old_entry.get("payload") or {})
                entry["next_segments"] = [
                    dict(row) for row in old_entry.get("next_segments") or []
                ]
            else:
                tail_begin = max(0, min(mutable_positions))
                # Classifier indices are level-local.  Preserve recursive
                # root provenance while renumbering the dependency slice so
                # projected units can be offset exactly once at the seam.
                tail_input = _reindex_rows(current_input[tail_begin:])
                tail_entry = _classify_recursive_level(
                    tail_input,
                    symbol=symbol,
                    level_name=level_name,
                )
                if (
                    not tail_entry.get("next_segments")
                    and old_entry.get("next_segments")
                    and any(
                        str(unit.get("unit_type") or "") == "walk"
                        and (_segment_root_range(unit) or (0, 0))[1] >= root_start
                        for unit in (old_entry.get("payload") or {}).get("final_units") or []
                        if isinstance(unit, Mapping)
                    )
                ):
                    # A terminal walk collapsing to a fresh pending tail is
                    # exactly the case where the prior partition boundary may
                    # absorb the append.  Without a persisted solver frontier
                    # the seam is not provable; force a safe full replay.
                    return None
                entry = _stitch_level_entry(
                    old_entry,
                    tail_entry,
                    root_start=root_start,
                    level_name=level_name,
                    tail_input_with_provenance=tail_input,
                )
                if entry is None:
                    return None
                prefix_rows = [
                    row for row in entry.get("next_segments") or []
                    if _root_indices(row) and max(_root_indices(row)) < root_start
                ]
                tail_rows = [
                    row for row in entry.get("next_segments") or []
                    if _root_indices(row) and max(_root_indices(row)) >= root_start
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
    if not can_increment:
        report = classify_same_level_recursive(rows, symbol=symbol, max_level=MAX_RECURSIVE_LEVEL)
        reason = "forced_full" if force_full else str(state_validation.get("reason") or "initial_full")
        update_mode = "forced_full_recompute" if force_full else ("fallback_full" if previous_state else "full_recompute")
        diagnostics.update({"reason": reason, "state_validation": state_validation})
        dependency = None
        return {
            "report": report,
            "update_mode": update_mode,
            "requires_full_audit": True,
            "diagnostics": diagnostics,
            "next_state": _build_next_state(
                report,
                rows,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
                dependency=dependency,
            ),
        }

    dependency = _dependency_closure(previous_state, len(rows))
    if dependency is None or int(dependency.get("root_start") or 0) > len(rows):
        diagnostics.update({"reason": "dependency_closure_uncertain", "state_validation": state_validation})
        report = classify_same_level_recursive(rows, symbol=symbol, max_level=MAX_RECURSIVE_LEVEL)
        return {
            "report": report,
            "update_mode": "fallback_full",
            "requires_full_audit": True,
            "diagnostics": diagnostics,
            "next_state": _build_next_state(report, rows, symbol=symbol, base_level=base_level, algorithm_revision=algorithm_revision, dependency=None),
        }

    root_start = int(dependency["root_start"])
    stitched = _classify_incremental_report(
        previous_state,
        rows,
        symbol=symbol,
        root_start=root_start,
    )
    if stitched is None:
        diagnostics.update({"reason": "incremental_seam_uncertain", "root_recompute_range": [root_start, len(rows)], "state_validation": state_validation})
        report = classify_same_level_recursive(rows, symbol=symbol, max_level=MAX_RECURSIVE_LEVEL)
        return {
            "report": report,
            "update_mode": "fallback_full",
            "requires_full_audit": True,
            "diagnostics": diagnostics,
            "next_state": _build_next_state(report, rows, symbol=symbol, base_level=base_level, algorithm_revision=algorithm_revision, dependency=dependency),
        }
    diagnostics.update({
        "state_validation": state_validation,
        "dependency_closure": dependency,
        "root_recompute_range": [root_start, len(rows)],
        "recomputed_root_segment_count": len(rows[root_start - 1 :]),
    })
    return {
        "report": stitched,
        "update_mode": "incremental",
        "requires_full_audit": False,
        "diagnostics": diagnostics,
        "next_state": _build_next_state(stitched, rows, symbol=symbol, base_level=base_level, algorithm_revision=algorithm_revision, dependency=dependency),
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
    "project_confirmed_walks_to_next_level",
]
