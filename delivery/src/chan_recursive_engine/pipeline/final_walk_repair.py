"""Fallback repair for final L0 same-level walks.

The accepted result is never mutated.  Only windows reported by
``final_walk_audit`` are eligible for repartition.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .final_walk_audit import audit_final_same_level_walks
from .l0_movement_classifier import (
    _block_to_final_unit,
    _candidate_favorable_move,
    _legal_simple_walk_candidate,
)
from .l0_same_level_partition_solver import (
    PartitionDecision,
    PartitionRuleProfile,
    solve_partition_window,
)


STRUCTURAL_ISSUES = {
    "unresolved_upgrade_a_center_gte_9",
    "unresolved_upgrade_b_ggdd_overlap",
}
COARSENING_SOURCE_LEVELS = frozenset({"L0", "L1", "L2", "L3"})


def _direction_guard(units: Sequence[Mapping[str, Any]], position: int) -> str:
    """Return an alternating guard only for a confirmed walk neighbour.

    Boundary-pending and residual units deliberately have no directional
    commitment.  Using their provisional geometry as a frozen predecessor or
    successor can reject a valid repair immediately next to an unfinished
    edge, even though that edge is excluded from recursive projection.
    """
    if position < 0 or position >= len(units):
        return ""
    row = units[position]
    if str(row.get("unit_type") or "") != "walk":
        return ""
    return str(row.get("direction") or "")


def _single_family_provenance(
    source_units: Sequence[Mapping[str, Any]],
) -> tuple[list[int], list[int]]:
    """Return one exact family identity only when every row agrees on it."""
    if not source_units:
        return [], []
    normalized: list[tuple[int, tuple[int, int]]] = []
    for unit in source_units:
        raw_ids = unit.get("fallback_structural_family_ids")
        raw_outer = unit.get("fallback_structural_outer_range")
        if not isinstance(raw_ids, Sequence) or isinstance(raw_ids, (str, bytes, bytearray)):
            return [], []
        if len(raw_ids) != 1:
            return [], []
        try:
            family_id = int(raw_ids[0])
        except (TypeError, ValueError):
            return [], []
        if family_id <= 0:
            return [], []
        if not isinstance(raw_outer, Sequence) or isinstance(raw_outer, (str, bytes, bytearray)):
            return [], []
        if len(raw_outer) != 2:
            return [], []
        try:
            outer = (int(raw_outer[0]), int(raw_outer[1]))
        except (TypeError, ValueError):
            return [], []
        if outer[0] < 0 or outer[1] < outer[0]:
            return [], []
        normalized.append((family_id, outer))
    if any(item != normalized[0] for item in normalized[1:]):
        return [], []
    family_id, outer = normalized[0]
    return [int(family_id)], [int(outer[0]), int(outer[1])]


def _apply_visual_endpoint_score(
    candidate: dict[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> None:
    rows = [segment_by_idx[int(value)] for value in candidate.get("segment_indices") or []]
    if not rows:
        return
    block_low = min(min(float(row["p1"]), float(row["p2"])) for row in rows)
    block_high = max(max(float(row["p1"]), float(row["p2"])) for row in rows)
    start_price, end_price = float(rows[0]["p1"]), float(rows[-1]["p2"])
    if str(candidate.get("direction") or "") == "up":
        start_ok = abs(start_price - block_low) <= 1e-10
        end_ok = abs(end_price - block_high) <= 1e-10
    else:
        start_ok = abs(start_price - block_high) <= 1e-10
        end_ok = abs(end_price - block_low) <= 1e-10
    score = int(start_ok) + int(end_ok)
    candidate["strict_endpoint_extreme_score"] = score
    candidate["strict_endpoint_extreme_level"] = (
        "both_strict" if score == 2 else "one_strict" if score == 1 else "none_strict"
    )
    candidate["endpoint_extreme_basis"] = "visual_p1_p2_endpoints"


def _solve_window_decision(
    indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    previous_direction: str = "",
    next_direction: str = "",
    strict_long_endpoints: bool,
    max_output_blocks: int | None = None,
    allow_long_blocks: bool = False,
    use_visual_endpoints: bool = False,
    allow_right_boundary_pending: bool = False,
    require_right_boundary_pending: bool = False,
    allowed_right_pending_lengths: Sequence[int] = (),
) -> PartitionDecision | None:
    domain = [int(value) for value in indices if int(value) in segment_by_idx]
    if len(domain) < 3:
        return None
    # No block longer than seven segments is admitted in the fallback
    # structural pass.  Therefore a detected >=9-seg center cannot simply be
    # copied into one replacement block.
    max_length = min(len(domain), 31)
    allowed_lengths = (
        tuple(range(3, max_length + 1, 2))
        if allow_long_blocks
        else (3, 5, 7)
    )
    profile = PartitionRuleProfile(
        name="final_fallback_structural" if not strict_long_endpoints else "final_fallback_endpoint",
        allowed_block_lengths=allowed_lengths,
        require_strict_long_endpoints=bool(strict_long_endpoints),
        allow_first_segment_full_range_terminal_exception=True,
        max_output_blocks=max_output_blocks,
        allow_right_boundary_pending=bool(allow_right_boundary_pending),
        require_right_boundary_pending=bool(require_right_boundary_pending),
        allowed_right_pending_lengths=tuple(int(value) for value in allowed_right_pending_lengths),
        scoring_mode="default",
    )

    def candidate_factory(start_offset: int, length: int) -> Mapping[str, Any] | None:
        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain,
            segment_by_idx,
            start_offset,
            length,
        )
        if candidate is None:
            return None
        row = dict(candidate)
        if use_visual_endpoints:
            _apply_visual_endpoint_score(row, segment_by_idx)
        first = segment_by_idx[int(row["start_seg_idx"])]
        last = segment_by_idx[int(row["end_seg_idx"])]
        geometric_direction = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
        if str(row.get("direction") or "") != geometric_direction:
            return None
        row["favorable_move"] = float(_candidate_favorable_move(row, segment_by_idx))
        return row

    decision = solve_partition_window(
        domain,
        candidate_factory=candidate_factory,
        profile=profile,
        previous_direction=previous_direction,
        next_direction=next_direction,
    )
    if decision is None:
        return None

    return decision


def _partition_decision_blocks(decision: PartitionDecision) -> list[dict[str, Any]]:
    blocks = [dict(row) for row in decision.blocks]
    for pos, block in enumerate(blocks):
        block["partition_profile"] = decision.profile_name
        block["partition_endpoint_status"] = decision.block_endpoint_statuses[pos]
    return blocks


def _solve_window(
    indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    previous_direction: str = "",
    next_direction: str = "",
    strict_long_endpoints: bool,
    max_output_blocks: int | None = None,
    allow_long_blocks: bool = False,
    use_visual_endpoints: bool = False,
) -> list[dict[str, Any]] | None:
    decision = _solve_window_decision(
        indices,
        segment_by_idx=segment_by_idx,
        previous_direction=previous_direction,
        next_direction=next_direction,
        strict_long_endpoints=strict_long_endpoints,
        max_output_blocks=max_output_blocks,
        allow_long_blocks=allow_long_blocks,
        use_visual_endpoints=use_visual_endpoints,
    )
    if decision is None:
        return None
    return _partition_decision_blocks(decision)


def _rebuild_units(
    blocks: Sequence[Mapping[str, Any]],
    *,
    source_units: Sequence[Mapping[str, Any]],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    source_layer: str,
) -> list[dict[str, Any]]:
    stage_ids: list[int] = []
    for unit in source_units:
        for value in unit.get("source_stage1_trend_ids") or []:
            value = int(value)
            if value not in stage_ids:
                stage_ids.append(value)
    source_ids = [int(row.get("final_unit_id", -1)) for row in source_units]

    # ``final_unit_id`` is renumbered after every rebuild.  Preserve a family
    # only when all source rows carry exactly one identical positive id and
    # exactly one identical outer range.  A single structural A/B split is the
    # sole creator of a new family; neighbour rescues never synthesize a
    # composite identity from their source rows.
    family_ids, outer_range = _single_family_provenance(source_units)
    if (
        not family_ids
        and str(source_layer or "") == "fallback_structural_a_b_split"
        and len(source_units) == 1
    ):
        parent = source_units[0]
        try:
            parent_id = int(parent.get("final_unit_id", -1))
            parent_start = int(parent["start_seg_idx"])
            parent_end = int(parent["end_seg_idx"])
        except (KeyError, TypeError, ValueError):
            parent_id, parent_start, parent_end = -1, -1, -1
        if parent_id > 0 and parent_start >= 0 and parent_end >= parent_start:
            family_ids = [parent_id]
            outer_range = [parent_start, parent_end]
    result: list[dict[str, Any]] = []
    for block in blocks:
        row = _block_to_final_unit(
            unit_id=0,
            label=f"FB{int(block['start_seg_idx'])}-{int(block['end_seg_idx'])}",
            source_layer=source_layer,
            source_stage1_trend_ids=stage_ids,
            block=block,
            segment_by_idx=segment_by_idx,
            frozen=True,
        )
        row.update(
            {
                "source_final_unit_ids": source_ids,
                "fallback_repair_rule": source_layer,
                "partition_profile": str(block.get("partition_profile") or ""),
                "partition_endpoint_status": str(block.get("partition_endpoint_status") or ""),
            }
        )
        if family_ids and outer_range:
            row["fallback_structural_family_ids"] = list(family_ids)
            row["fallback_structural_outer_range"] = list(outer_range)
        result.append(row)
    return result


def _try_ggdd_five_one_three(
    indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    previous_direction: str = "",
    next_direction: str = "",
) -> list[dict[str, Any]] | None:
    """Narrow exception for an otherwise unsplittable nine-seg GG/DD walk."""
    domain = [int(value) for value in indices if int(value) in segment_by_idx]
    if len(domain) != 9:
        return None
    left = _legal_simple_walk_candidate(
        {"center_id": -1, "parent_trend_id": -1}, domain, segment_by_idx, 0, 5
    )
    right = _legal_simple_walk_candidate(
        {"center_id": -1, "parent_trend_id": -1}, domain, segment_by_idx, 6, 3
    )
    if left is None or right is None:
        return None
    left, right = dict(left), dict(right)
    middle_idx = domain[5]
    middle_segment = segment_by_idx[middle_idx]
    middle_direction = "up" if float(middle_segment["p2"]) >= float(middle_segment["p1"]) else "down"
    if str(left["direction"]) != str(right["direction"]):
        return None
    if middle_direction == str(left["direction"]):
        return None
    if previous_direction and previous_direction == str(left["direction"]):
        return None
    if next_direction and next_direction == str(right["direction"]):
        return None
    middle = {
        "start_offset": 5,
        "end_offset": 5,
        "start_seg_idx": middle_idx,
        "end_seg_idx": middle_idx,
        "segment_indices": [middle_idx],
        "segment_count": 1,
        "direction": middle_direction,
        "strict_endpoint_extreme_score": 2,
        "strict_endpoint_extreme_level": "singleton_both_endpoints",
        "pivot_window_count": 0,
        "partition_profile": "ggdd_five_one_three_exception",
        "partition_endpoint_status": "ggdd_single_segment_turn",
    }
    for row in (left, right):
        row["partition_profile"] = "ggdd_five_one_three_exception"
        row["partition_endpoint_status"] = "short_block" if int(row["segment_count"]) == 3 else "simple_walk"
    return [left, middle, right]


def _solve_endpoint_window_with_singleton(
    indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    previous_direction: str = "",
    next_direction: str = "",
    max_output_blocks: int,
    max_singletons: int = 1,
    use_visual_endpoints: bool = False,
) -> list[dict[str, Any]] | None:
    """Last-resort middle-window partition with one internal turn segment.

    This generalizes the accepted GG/DD 5+1+3 association rule without
    allowing singleton proliferation: exactly zero or one singleton may be
    used, never at a window edge, and all other blocks remain legal odd simple
    walks.  It is called only after the ordinary endpoint solver failed.
    """
    domain = [int(value) for value in indices if int(value) in segment_by_idx]
    if len(domain) < 7:
        return None
    memo: dict[tuple[int, str, int, bool], tuple[tuple[int, ...], list[dict[str, Any]]] | None] = {}

    def solve(
        offset: int,
        prior: str,
        singleton_count: int,
        previous_singleton: bool,
    ) -> tuple[tuple[int, ...], list[dict[str, Any]]] | None:
        key = (offset, prior, singleton_count, previous_singleton)
        if key in memo:
            return memo[key]
        if offset == len(domain):
            result = (0, 0, 0, 0), []
            memo[key] = result
            return result
        best: tuple[tuple[int, ...], list[dict[str, Any]]] | None = None
        for length in (1, 3, 5, 7):
            if offset + length > len(domain):
                continue
            if length == 1:
                if (
                    singleton_count >= int(max_singletons)
                    or previous_singleton
                    or offset == 0
                    or offset + 1 == len(domain)
                ):
                    continue
                row = segment_by_idx[domain[offset]]
                direction = "up" if float(row["p2"]) >= float(row["p1"]) else "down"
                candidate = {
                    "start_offset": offset,
                    "end_offset": offset,
                    "start_seg_idx": domain[offset],
                    "end_seg_idx": domain[offset],
                    "segment_indices": [domain[offset]],
                    "segment_count": 1,
                    "direction": direction,
                    "strict_endpoint_extreme_score": 2,
                    "strict_endpoint_extreme_level": "singleton_both_endpoints",
                    "pivot_window_count": 0,
                    "partition_profile": "endpoint_singleton_turn_exception",
                    "partition_endpoint_status": "singleton_turn",
                }
            else:
                raw = _legal_simple_walk_candidate(
                    {"center_id": -1, "parent_trend_id": -1},
                    domain,
                    segment_by_idx,
                    offset,
                    length,
                )
                if raw is None:
                    continue
                candidate = dict(raw)
                if use_visual_endpoints:
                    _apply_visual_endpoint_score(candidate, segment_by_idx)
                first = segment_by_idx[int(candidate["start_seg_idx"])]
                last = segment_by_idx[int(candidate["end_seg_idx"])]
                geometric_direction = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
                if str(candidate.get("direction") or "") != geometric_direction:
                    continue
                if length >= 5 and int(candidate.get("strict_endpoint_extreme_score") or 0) < 2:
                    continue
                if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                    continue
                direction = str(candidate["direction"])
                candidate["partition_profile"] = "endpoint_singleton_turn_exception"
                candidate["partition_endpoint_status"] = "strict_both_endpoints" if length >= 5 else "short_block"
            if prior and direction == prior:
                continue
            if offset == 0 and previous_direction and direction == previous_direction:
                continue
            tail = solve(
                offset + length,
                direction,
                singleton_count + int(length == 1),
                length == 1,
            )
            if tail is None:
                continue
            blocks = [candidate, *tail[1]]
            if len(blocks) > int(max_output_blocks):
                continue
            if offset + length == len(domain) and next_direction and direction == next_direction:
                continue
            score = (
                -sum(int(row.get("segment_count") or 0) == 1 for row in blocks),
                -len(blocks),
                -sum(int(row.get("segment_count") or 0) == 3 for row in blocks),
                sum(int(row.get("pivot_window_count") or 0) for row in blocks),
                sum(int(row.get("strict_endpoint_extreme_score") or 0) for row in blocks),
            )
            if best is None or score > best[0]:
                best = (score, blocks)
        memo[key] = best
        return best

    solved = solve(0, "", 0, False)
    if solved is None or not any(int(row.get("segment_count") or 0) == 1 for row in solved[1]):
        return None
    return solved[1]


def _renumber(units: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    result = [dict(row) for row in units]
    result.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])))
    for pos, row in enumerate(result):
        row["final_unit_id"] = pos
    return result


def _payload_for_audit(source: Mapping[str, Any], units: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    # The audit function already copies rows before reading them.  Avoid
    # repeatedly cloning the classifier's large nested diagnostic payload.
    return {
        "base_level": str(source.get("base_level") or "L0"),
        "segments": source.get("segments") or [],
        "final_units": list(units),
    }


def _structural_family_key(unit: Mapping[str, Any]) -> tuple[int, ...]:
    family_ids, outer_range = _single_family_provenance([unit])
    if not family_ids:
        return ()
    return (int(family_ids[0]), int(outer_range[0]), int(outer_range[1]))


def _expand_over_structural_families(
    units: Sequence[Mapping[str, Any]],
    start_pos: int,
    end_pos: int,
) -> tuple[int, int]:
    """Never reopen only one child of a prior structural split.

    Endpoint repair may recombine children (the user explicitly allows that),
    but every touched structural family is admitted as a complete contiguous
    family so its outer coverage remains frozen and no orphan child is left.
    """
    start, end = int(start_pos), int(end_pos)
    changed = True
    while changed:
        changed = False
        keys = {_structural_family_key(row) for row in units[start : end + 1]}
        keys.discard(())
        for key in keys:
            positions = [i for i, row in enumerate(units) if _structural_family_key(row) == key]
            if not positions:
                continue
            new_start, new_end = min(start, min(positions)), max(end, max(positions))
            if (new_start, new_end) != (start, end):
                start, end = new_start, new_end
                changed = True
    return start, end


def _family_ids(unit: Mapping[str, Any]) -> list[int]:
    """Return normalized structural-family ids for one repaired unit."""
    family_ids, _ = _single_family_provenance([unit])
    return family_ids


def _family_outer_range(units: Sequence[Mapping[str, Any]]) -> list[int]:
    _, outer_range = _single_family_provenance(units)
    return outer_range


def _strict_unit_indices(unit: Mapping[str, Any]) -> list[int] | None:
    try:
        start = int(unit["start_seg_idx"])
        end = int(unit["end_seg_idx"])
        indices = [int(value) for value in unit.get("segment_indices") or []]
    except (KeyError, TypeError, ValueError):
        return None
    expected = list(range(start, end + 1))
    return indices if indices == expected else None


def _exact_unit_coverage(
    before: Sequence[Mapping[str, Any]],
    after: Sequence[Mapping[str, Any]],
) -> bool:
    before_indices = [int(value) for row in before for value in row.get("segment_indices") or []]
    after_indices = [int(value) for row in after for value in row.get("segment_indices") or []]
    return (
        before_indices == after_indices
        and len(after_indices) == len(set(after_indices))
    )


def _adjacent_walk_directions_alternate(units: Sequence[Mapping[str, Any]]) -> bool:
    walks = [row for row in units if str(row.get("unit_type") or "") == "walk"]
    return all(
        str(left.get("direction") or "").lower() != str(right.get("direction") or "").lower()
        for left, right in zip(walks, walks[1:])
    )


def _select_max_non_overlapping_triplets(
    candidates: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Choose a deterministic maximum-cardinality non-overlapping set.

    Candidate windows are collected from one immutable snapshot.  Sliding
    windows can overlap, so a left-to-right greedy choice would make the
    result depend on iteration order.  This small weighted-interval DP first
    maximizes the number of coarsenings, then covered segment count, and finally
    chooses the lexicographically earliest start positions.
    """
    ordered = sorted(
        (dict(candidate) for candidate in candidates),
        key=lambda row: (int(row["end_pos"]), int(row["start_pos"])),
    )
    if not ordered:
        return []

    def state_key(state: Sequence[Mapping[str, Any]]) -> tuple[Any, ...]:
        starts = tuple(-int(row["start_pos"]) for row in sorted(state, key=lambda item: int(item["start_pos"])))
        covered = sum(len(row.get("domain") or []) for row in state)
        return (len(state), covered, starts)

    best: list[list[dict[str, Any]]] = [[]]
    for index, candidate in enumerate(ordered, start=1):
        predecessor = 0
        for prior_index, prior in enumerate(ordered[: index - 1], start=1):
            if int(prior["end_pos"]) < int(candidate["start_pos"]):
                predecessor = prior_index
        without = best[index - 1]
        with_candidate = [*best[predecessor], candidate]
        best.append(with_candidate if state_key(with_candidate) > state_key(without) else without)
    return sorted(best[-1], key=lambda row: int(row["start_pos"]))


def _coarsen_fallback_family_triplets(
    units: Sequence[Mapping[str, Any]],
    *,
    source: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Coarsen validated D-U-D/U-D-U triplets inside one structural family.

    The candidate enumeration and all audits operate on an immutable snapshot;
    selected replacements are then applied right-to-left.  This prevents one
    accepted merge from changing the eligibility of a neighboring candidate.
    """
    source_level = str(source.get("base_level") or "").upper()
    if source_level not in COARSENING_SOURCE_LEVELS:
        return [dict(row) for row in units], []
    use_visual_endpoints = source_level != "L0"
    snapshot = [dict(row) for row in units]
    baseline_audit = audit_final_same_level_walks(_payload_for_audit(source, snapshot))
    baseline_fail_count = int(baseline_audit.get("fail_count") or 0)
    max_input_idx = max((int(row["idx"]) for row in segment_by_idx.values()), default=-1)
    candidates: list[dict[str, Any]] = []
    for start_pos in range(max(0, len(snapshot) - 2)):
        triplet = snapshot[start_pos : start_pos + 3]
        if len(triplet) != 3:
            continue
        if any(str(row.get("unit_type") or "") != "walk" for row in triplet):
            continue
        if any(int(row.get("segment_count") or len(row.get("segment_indices") or [])) < 3 for row in triplet):
            continue
        if any(
            bool(
                row.get("single_segment_turn")
                or row.get("ggdd_single_segment_turn")
                or row.get("endpoint_single_segment_turn")
            )
            for row in triplet
        ):
            continue
        triplet_indices = [_strict_unit_indices(row) for row in triplet]
        if any(indices is None or len(indices) < 3 for indices in triplet_indices):
            continue
        family_keys = [_structural_family_key(row) for row in triplet]
        if not family_keys[0] or family_keys[0] != family_keys[1] or family_keys[1] != family_keys[2]:
            continue
        family_ids = _family_ids(triplet[0])
        outer_range = _family_outer_range(triplet)
        if len(family_ids) != 1 or family_ids[0] <= 0 or len(outer_range) != 2:
            continue
        if outer_range[1] >= max_input_idx:
            continue
        if any(_family_ids(row) != family_ids or _family_outer_range([row]) != outer_range for row in triplet):
            continue
        directions = tuple(str(row.get("direction") or "").lower() for row in triplet)
        if directions not in {("down", "up", "down"), ("up", "down", "up")}:
            continue
        if any(
            int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2))
            for left, right in zip(triplet, triplet[1:])
        ):
            continue
        domain = [int(value) for indices in triplet_indices for value in (indices or [])]
        expected_domain = list(
            range(int(triplet[0]["start_seg_idx"]), int(triplet[-1]["end_seg_idx"]) + 1)
        )
        if domain != expected_domain or len(domain) != len(set(domain)):
            continue
        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain,
            segment_by_idx,
            0,
            len(domain),
        )
        if candidate is None:
            continue
        candidate = dict(candidate)
        if use_visual_endpoints:
            _apply_visual_endpoint_score(candidate, segment_by_idx)
        first = segment_by_idx[int(candidate["start_seg_idx"])]
        last = segment_by_idx[int(candidate["end_seg_idx"])]
        geometric_direction = "up" if float(last["p2"]) >= float(first["p1"]) else "down"
        if str(candidate.get("direction") or "") != geometric_direction:
            continue
        if not (
            int(outer_range[0]) <= int(candidate["start_seg_idx"])
            and int(candidate["end_seg_idx"]) <= int(outer_range[1])
        ):
            continue
        if str(candidate.get("direction") or "").lower() not in {directions[0], directions[2]}:
            continue
        if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
            continue
        previous_direction = _direction_guard(snapshot, start_pos - 1)
        next_direction = _direction_guard(snapshot, start_pos + 3)
        if (previous_direction and previous_direction.lower() == str(candidate["direction"]).lower()) or (
            next_direction and next_direction.lower() == str(candidate["direction"]).lower()
        ):
            continue
        source_for_rebuild = [dict(row) for row in triplet]
        if family_ids:
            for row in source_for_rebuild:
                row.setdefault("fallback_structural_family_ids", list(family_ids))
                if outer_range:
                    row.setdefault("fallback_structural_outer_range", list(outer_range))
        replacement_rows = _rebuild_units(
            [candidate],
            source_units=source_for_rebuild,
            segment_by_idx=segment_by_idx,
            source_layer="fallback_family_triplet_coarsen",
        )
        if len(replacement_rows) != 1:
            continue
        replacement = replacement_rows[0]
        trial_units = [*snapshot[:start_pos], replacement, *snapshot[start_pos + 3 :]]
        trial_units = _renumber(trial_units)
        trial_audit = audit_final_same_level_walks(_payload_for_audit(source, trial_units))
        merged_audit = next(
            (
                row
                for row in trial_audit.get("unit_audits") or []
                if int(row.get("start_seg_idx", -1)) == int(candidate["start_seg_idx"])
                and int(row.get("end_seg_idx", -1)) == int(candidate["end_seg_idx"])
            ),
            None,
        )
        if not merged_audit or str(merged_audit.get("status") or "") != "pass":
            continue
        if int(trial_audit.get("fail_count") or 0) > baseline_fail_count:
            continue
        candidates.append(
            {
                "start_pos": int(start_pos),
                "end_pos": int(start_pos + 2),
                "domain": domain,
                "replacement": replacement,
                "source_ranges": [
                    [int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in triplet
                ],
                "family_ids": family_ids,
                "outer_range": outer_range,
            }
        )

    selected = _select_max_non_overlapping_triplets(candidates)
    if not selected:
        return snapshot, []
    result = snapshot
    for candidate in reversed(selected):
        start_pos, end_pos = int(candidate["start_pos"]), int(candidate["end_pos"])
        result[start_pos : end_pos + 1] = [dict(candidate["replacement"])]
    result = _renumber(result)
    # Re-audit the complete selected batch.  A candidate can be safe in
    # isolation yet interact with another replacement through coverage or
    # neighbour direction, so reject the whole batch conservatively if any
    # global invariant changes.
    if not _exact_unit_coverage(snapshot, result):
        return snapshot, []
    if not _adjacent_walk_directions_alternate(result):
        return snapshot, []
    final_audit = audit_final_same_level_walks(_payload_for_audit(source, result))
    if int(final_audit.get("fail_count") or 0) > baseline_fail_count:
        return snapshot, []
    for candidate in selected:
        replacement_range = (
            int(candidate["replacement"]["start_seg_idx"]),
            int(candidate["replacement"]["end_seg_idx"]),
        )
        merged_audit = next(
            (
                row
                for row in final_audit.get("unit_audits") or []
                if int(row.get("start_seg_idx", -1)) == replacement_range[0]
                and int(row.get("end_seg_idx", -1)) == replacement_range[1]
                and str(row.get("source_layer") or "") == "fallback_family_triplet_coarsen"
            ),
            None,
        )
        if not merged_audit or str(merged_audit.get("status") or "") != "pass":
            return snapshot, []
    repairs = [
        {
            "repair_type": "family_triplet_coarsen",
            "source_ranges": [list(row) for row in candidate["source_ranges"]],
            "replacement_range": [
                int(candidate["replacement"]["start_seg_idx"]),
                int(candidate["replacement"]["end_seg_idx"]),
            ],
            "family_ids": list(candidate["family_ids"]),
            "outer_range": list(candidate["outer_range"]),
        }
        for candidate in selected
    ]
    return result, repairs


def repair_final_same_level_walks(
    same_level_payload: Mapping[str, Any],
    *,
    _endpoint_round: int = 0,
) -> dict[str, Any]:
    """Apply structural repair first, then endpoint repair, in frozen windows."""
    # Only these two surfaces are required.  Copying the complete classifier
    # payload (centers, all intermediate stages and diagnostics) at every
    # recursive level was both slow and memory-heavy.
    source = {
        "base_level": str(same_level_payload.get("base_level") or "L0"),
        "segments": [dict(row) for row in same_level_payload.get("segments") or []],
        "final_units": [dict(row) for row in same_level_payload.get("final_units") or []],
    }
    source_units = _renumber(source.get("final_units") or [])
    segments = [dict(row) for row in source.get("segments") or []]
    segment_by_idx = {int(row["idx"]): row for row in segments}
    use_visual_endpoints = str(source["base_level"]).upper() != "L0"
    units = [dict(row) for row in source_units]
    repairs: list[dict[str, Any]] = []

    # Pass 0: internal uncovered fragments are not allowed to survive into a
    # higher level. Re-associate them with a minimal neighbouring window. A
    # genuine one-atom turn between two same-direction walks is retained as
    # the already accepted controlled singleton exception.
    residual_ranges = [
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in units
        if str(row.get("unit_type") or "") not in {"walk", "boundary_pending"}
        and int(row.get("start_seg_idx", -1)) > 1
        and int(row.get("end_seg_idx", -1)) < len(segments)
    ]
    for target_start, target_end in sorted(residual_ranges, reverse=True):
        pos = next(
            (
                i
                for i, row in enumerate(units)
                if int(row.get("start_seg_idx", -1)) == target_start
                and int(row.get("end_seg_idx", -1)) == target_end
            ),
            None,
        )
        if pos is None or pos == 0 or pos + 1 >= len(units):
            continue
        residual = units[pos]
        residual_indices = [int(value) for value in residual.get("segment_indices") or []]
        if len(residual_indices) == 1:
            atom = segment_by_idx[residual_indices[0]]
            geometry = "up" if float(atom["p2"]) >= float(atom["p1"]) else "down"
            left_direction = str(units[pos - 1].get("direction") or "")
            right_direction = str(units[pos + 1].get("direction") or "")
            if left_direction == right_direction and geometry != left_direction:
                residual.update(
                    {
                        "unit_type": "walk",
                        "direction": geometry,
                        "endpoint_single_segment_turn": True,
                        "single_segment_turn": True,
                        "source_layer": "fallback_endpoint_singleton_repartition",
                    }
                )
                repairs.append(
                    {
                        "repair_type": "internal_residual_singleton_turn",
                        "source_range": [target_start, target_end],
                    }
                )
                continue
        windows = [(pos, pos + 1), (pos - 1, pos), (pos - 1, pos + 1)]
        if pos > 1 and pos + 2 < len(units):
            windows.append((pos - 2, pos + 2))
        chosen_residual: tuple[int, int, list[dict[str, Any]], bool] | None = None
        for start_pos, end_pos in windows:
            window = units[start_pos : end_pos + 1]
            domain = [int(value) for row in window for value in row.get("segment_indices") or []]
            # A boundary-pending predecessor is not a confirmed walk and
            # therefore must not act as an alternating-direction guard.  Its
            # provisional direction is an input-tail hint only; treating it
            # as frozen here can reject the legal prefix partition that
            # follows a quarantined boundary.
            previous_direction = (
                str(units[start_pos - 1].get("direction") or "")
                if start_pos > 0
                and str(units[start_pos - 1].get("unit_type") or "") == "walk"
                else ""
            )
            next_direction = _direction_guard(units, end_pos + 1)
            blocks = _solve_window(
                domain,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                strict_long_endpoints=True,
                max_output_blocks=max(len(window) + 2, len(domain) // 3),
                allow_long_blocks=True,
                use_visual_endpoints=use_visual_endpoints,
            )
            used_singletons = False
            if blocks is None:
                blocks = _solve_endpoint_window_with_singleton(
                    domain,
                    segment_by_idx=segment_by_idx,
                    previous_direction=previous_direction,
                    next_direction=next_direction,
                    max_output_blocks=max(len(window) + 2, len(domain) // 3),
                    max_singletons=2,
                    use_visual_endpoints=use_visual_endpoints,
                )
                used_singletons = blocks is not None
            if blocks is not None:
                chosen_residual = (start_pos, end_pos, blocks, used_singletons)
                break
        if chosen_residual is None:
            repairs.append({"repair_type": "internal_residual_unresolved", "source_range": [target_start, target_end]})
            continue
        start_pos, end_pos, blocks, used_singletons = chosen_residual
        old = units[start_pos : end_pos + 1]
        rebuilt = _rebuild_units(
            blocks,
            source_units=old,
            segment_by_idx=segment_by_idx,
            source_layer="fallback_internal_residual_repartition",
        )
        if used_singletons:
            for child in rebuilt:
                if int(child.get("segment_count") or 0) == 1:
                    child["unit_type"] = "walk"
                    child["endpoint_single_segment_turn"] = True
                    child["single_segment_turn"] = True
                    child["source_layer"] = "fallback_endpoint_singleton_repartition"
        units[start_pos : end_pos + 1] = rebuilt
        units = _renumber(units)
        repairs.append(
            {
                "repair_type": "internal_residual_repartition",
                "source_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in old],
                "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                "used_singleton_exception": used_singletons,
            }
        )

    units = _renumber(units)
    before_audit = audit_final_same_level_walks(_payload_for_audit(source, units))
    structural_fail_ids = {
        int(row["final_unit_id"])
        for row in before_audit["failed_units"]
        if STRUCTURAL_ISSUES.intersection(row.get("issue_types") or [])
    }

    # Pass 1: each A/B failure is split strictly inside its accepted outer
    # boundary.  Neighbouring accepted units are direction guards only.
    for original_id in sorted(structural_fail_ids, reverse=True):
        pos = next(
            (
                i
                for i, row in enumerate(units)
                if int(row.get("final_unit_id", -1)) == original_id
                and str(row.get("source_layer") or "") != "fallback_structural_a_b_split"
            ),
            None,
        )
        if pos is None:
            continue
        unit = units[pos]
        indices = [int(value) for value in unit.get("segment_indices") or []]
        previous_direction = _direction_guard(units, pos - 1)
        next_direction = _direction_guard(units, pos + 1)
        blocks = _solve_window(
            indices,
            segment_by_idx=segment_by_idx,
            previous_direction=previous_direction,
            next_direction=next_direction,
            strict_long_endpoints=False,
            max_output_blocks=5,
            use_visual_endpoints=use_visual_endpoints,
        )
        used_singleton_exception = False
        if (
            str(unit.get("source_layer") or "")
            in {"fallback_endpoint_repartition", "fallback_false_opposite_bridge_collapse"}
            and blocks is not None
            and any(
            int(row.get("segment_count") or 0) >= 5
            and int(row.get("strict_endpoint_extreme_score") or 0) < 2
            for row in blocks
            )
        ):
            strict_singleton_blocks = _solve_endpoint_window_with_singleton(
                indices,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                max_output_blocks=5,
                max_singletons=2,
                use_visual_endpoints=use_visual_endpoints,
            )
            if strict_singleton_blocks is not None:
                blocks = strict_singleton_blocks
                used_singleton_exception = True
        if blocks is None:
            blocks = _try_ggdd_five_one_three(
                indices,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
            )
            used_singleton_exception = blocks is not None
        if blocks is None:
            blocks = _solve_endpoint_window_with_singleton(
                indices,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                max_output_blocks=5,
                use_visual_endpoints=use_visual_endpoints,
            )
            used_singleton_exception = blocks is not None
        if blocks is None or len(blocks) < 3:
            # The parent alone has no legal alternating decomposition. Open
            # progressively wider complete-neighbour windows while freezing
            # each window's outer coverage. Long complex blocks often need
            # more than the historical seven-output cap.
            rescue_choice: tuple[int, int, list[dict[str, Any]], list[dict[str, Any]], bool] | None = None
            for radius in (1, 2, 3):
                rescue_start, rescue_end = max(0, pos - radius), min(len(units) - 1, pos + radius)
                rescue_start, rescue_end = _expand_over_structural_families(units, rescue_start, rescue_end)
                rescue_units = units[rescue_start : rescue_end + 1]
                rescue_domain = [
                    int(value)
                    for row in rescue_units
                    for value in row.get("segment_indices") or []
                ]
                rescue_previous = str(units[rescue_start - 1].get("direction") or "") if rescue_start > 0 else ""
                rescue_next = str(units[rescue_end + 1].get("direction") or "") if rescue_end + 1 < len(units) else ""
                max_blocks = max(len(rescue_units) + 4, len(rescue_domain) // 3)
                rescue_blocks = _solve_window(
                    rescue_domain,
                    segment_by_idx=segment_by_idx,
                    previous_direction=rescue_previous,
                    next_direction=rescue_next,
                    strict_long_endpoints=False,
                    max_output_blocks=max_blocks,
                    use_visual_endpoints=use_visual_endpoints,
                )
                rescue_singletons = False
                if (
                    str(unit.get("source_layer") or "")
                    in {"fallback_endpoint_repartition", "fallback_false_opposite_bridge_collapse"}
                    and rescue_blocks is not None
                    and any(
                    int(row.get("segment_count") or 0) >= 5
                    and int(row.get("strict_endpoint_extreme_score") or 0) < 2
                    for row in rescue_blocks
                    )
                ):
                    strict_rescue = _solve_endpoint_window_with_singleton(
                        rescue_domain,
                        segment_by_idx=segment_by_idx,
                        previous_direction=rescue_previous,
                        next_direction=rescue_next,
                        max_output_blocks=max_blocks,
                        max_singletons=2,
                        use_visual_endpoints=use_visual_endpoints,
                    )
                    if strict_rescue is not None:
                        rescue_blocks = strict_rescue
                        rescue_singletons = True
                if rescue_blocks is None:
                    rescue_blocks = _solve_endpoint_window_with_singleton(
                        rescue_domain,
                        segment_by_idx=segment_by_idx,
                        previous_direction=rescue_previous,
                        next_direction=rescue_next,
                        max_output_blocks=max_blocks,
                        max_singletons=2,
                        use_visual_endpoints=use_visual_endpoints,
                    )
                    rescue_singletons = rescue_blocks is not None
                if rescue_blocks is not None and len(rescue_blocks) >= 3:
                    rescue_choice = (rescue_start, rescue_end, rescue_units, rescue_blocks, rescue_singletons)
                    break
            if rescue_choice is None:
                rescue_blocks = None
                rescue_units = []
                rescue_singletons = False
            else:
                rescue_start, rescue_end, rescue_units, rescue_blocks, rescue_singletons = rescue_choice
            if rescue_blocks is None or len(rescue_blocks) < 3:
                repairs.append({"repair_type": "structural_unresolved", "source_final_unit_id": original_id})
                continue
            rebuilt = _rebuild_units(
                rescue_blocks,
                source_units=rescue_units,
                segment_by_idx=segment_by_idx,
                source_layer="fallback_structural_neighbor_repartition",
            )
            if rescue_singletons:
                for child in rebuilt:
                    if int(child.get("segment_count") or 0) == 1:
                        child["unit_type"] = "walk"
                        child["ggdd_single_segment_turn"] = True
                        # Audit treats this same controlled structural fallback
                        # as the established A/B singleton exception.
                        child["source_layer"] = "fallback_structural_a_b_split"
            units[rescue_start : rescue_end + 1] = rebuilt
            repairs.append(
                {
                    "repair_type": "structural_neighbor_repartition",
                    "source_final_unit_id": original_id,
                    "source_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rescue_units],
                    "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                    "used_singleton_exception": rescue_singletons,
                }
            )
            continue
        rebuilt = _rebuild_units(
            blocks,
            source_units=[unit],
            segment_by_idx=segment_by_idx,
            source_layer="fallback_structural_a_b_split",
        )
        if used_singleton_exception:
            for child in rebuilt:
                if int(child.get("segment_count") or 0) == 1:
                    child["unit_type"] = "walk"
                    child["ggdd_single_segment_turn"] = True
                    child["fallback_repair_rule"] = "ggdd_structural_singleton_turn_exception"
        units[pos : pos + 1] = rebuilt
        repairs.append(
            {
                "repair_type": "structural_a_b_split",
                "source_final_unit_id": original_id,
                "source_range": [int(unit["start_seg_idx"]), int(unit["end_seg_idx"])],
                "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                "used_ggdd_five_one_three_exception": bool(used_singleton_exception),
            }
        )

    units = _renumber(units)
    structural_audit = audit_final_same_level_walks(_payload_for_audit(source, units))

    # Pass 2: endpoint-only failures may use themselves first, then exactly one
    # adjacent unit.  Structural replacements remain frozen and are not crossed.
    endpoint_fail_ranges = [
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in structural_audit["failed_units"]
        if set(row.get("issue_types") or []).issubset(
            {"endpoint_not_at_required_extremes", "net_direction_mismatch"}
        )
        and bool(row.get("issue_types"))
    ]
    for target_start, target_end in sorted(endpoint_fail_ranges, reverse=True):
        pos = next(
            (
                i
                for i, row in enumerate(units)
                if int(row.get("start_seg_idx", -1)) == target_start
                and int(row.get("end_seg_idx", -1)) == target_end
            ),
            None,
        )
        if pos is None:
            continue
        # A nominal opposite block whose net geometry continues both adjacent
        # walks is not a real turn. Collapse the three odd blocks into one
        # same-direction walk; any complex center created by the longer block
        # is handled by the structural fixpoint pass below.
        if pos > 0 and pos + 1 < len(units):
            left, target, right = units[pos - 1], units[pos], units[pos + 1]
            if str(left.get("direction") or "") == str(right.get("direction") or ""):
                target_indices = [int(value) for value in target.get("segment_indices") or []]
                if target_indices:
                    target_first = segment_by_idx[target_indices[0]]
                    target_last = segment_by_idx[target_indices[-1]]
                    target_geometry = "up" if float(target_last["p2"]) >= float(target_first["p1"]) else "down"
                    if target_geometry == str(left.get("direction") or ""):
                        collapse_domain = [
                            int(value)
                            for row in (left, target, right)
                            for value in row.get("segment_indices") or []
                        ]
                        raw = _legal_simple_walk_candidate(
                            {"center_id": -1, "parent_trend_id": -1},
                            collapse_domain,
                            segment_by_idx,
                            0,
                            len(collapse_domain),
                        )
                        if raw is not None:
                            collapse = dict(raw)
                            if use_visual_endpoints:
                                _apply_visual_endpoint_score(collapse, segment_by_idx)
                            strict_ok = (
                                len(collapse_domain) < 5
                                or int(collapse.get("strict_endpoint_extreme_score") or 0) >= 2
                            )
                            if (
                                str(collapse.get("direction") or "") == target_geometry
                                and strict_ok
                                and _candidate_favorable_move(collapse, segment_by_idx) > 1e-10
                            ):
                                rebuilt = _rebuild_units(
                                    [collapse],
                                    source_units=[left, target, right],
                                    segment_by_idx=segment_by_idx,
                                    source_layer="fallback_false_opposite_bridge_collapse",
                                )
                                units[pos - 1 : pos + 2] = rebuilt
                                units = _renumber(units)
                                repairs.append(
                                    {
                                        "repair_type": "false_opposite_bridge_collapse",
                                        "source_ranges": [
                                            [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                                            for row in (left, target, right)
                                        ],
                                        "replacement_ranges": [
                                            [int(rebuilt[0]["start_seg_idx"]), int(rebuilt[0]["end_seg_idx"])]
                                        ],
                                    }
                                )
                                continue
        candidate_windows = [(pos, pos)]
        if pos + 1 < len(units) and str(units[pos + 1].get("source_layer") or "") != "fallback_structural_a_b_split":
            candidate_windows.append((pos, pos + 1))
        if pos > 0 and str(units[pos - 1].get("source_layer") or "") != "fallback_structural_a_b_split":
            candidate_windows.append((pos - 1, pos))
        # Internal failures that cannot be repaired with one neighbour may
        # open one unit on each side.  This is deliberately evaluated after
        # the narrower windows and never crosses a structural A/B replacement.
        if (
            pos > 0
            and pos + 1 < len(units)
            and all(
                str(row.get("source_layer") or "") != "fallback_structural_a_b_split"
                for row in units[pos - 1 : pos + 2]
            )
        ):
            candidate_windows.append((pos - 1, pos + 1))
        wider_candidates = [
            (pos, pos + 2),
            (pos - 2, pos),
            (pos - 2, pos + 2),
        ]
        for start_pos, end_pos in wider_candidates:
            if start_pos < 0 or end_pos >= len(units):
                continue
            window = units[start_pos : end_pos + 1]
            if any(str(row.get("source_layer") or "") == "fallback_structural_a_b_split" for row in window):
                continue
            if any(
                int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2))
                for left, right in zip(window, window[1:])
            ):
                continue
            candidate_windows.append((start_pos, end_pos))
        chosen: tuple[int, int, list[dict[str, Any]]] | None = None
        used_endpoint_singleton = False
        for start_pos, end_pos in candidate_windows:
            domain: list[int] = []
            for row in units[start_pos : end_pos + 1]:
                domain.extend(int(value) for value in row.get("segment_indices") or [])
            previous_direction = (
                str(units[start_pos - 1].get("direction") or "")
                if start_pos > 0
                and str(units[start_pos - 1].get("unit_type") or "") == "walk"
                else ""
            )
            next_direction = _direction_guard(units, end_pos + 1)
            blocks = _solve_window(
                domain,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction=next_direction,
                strict_long_endpoints=True,
                max_output_blocks=(end_pos - start_pos + 1) + 2,
                use_visual_endpoints=use_visual_endpoints,
            )
            if blocks is not None:
                chosen = (start_pos, end_pos, blocks)
                break
        if chosen is None and target_start > 1 and target_end < len(segments):
            singleton_windows = list(candidate_windows)
            for radius in (3,):
                start_pos, end_pos = pos - radius, pos + radius
                if start_pos < 0 or end_pos >= len(units):
                    continue
                window = units[start_pos : end_pos + 1]
                if any(str(row.get("source_layer") or "") == "fallback_structural_a_b_split" for row in window):
                    continue
                if any(
                    int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2))
                    for left, right in zip(window, window[1:])
                ):
                    continue
                singleton_windows.append((start_pos, end_pos))
            for start_pos, end_pos in singleton_windows:
                domain = [
                    int(value)
                    for row in units[start_pos : end_pos + 1]
                    for value in row.get("segment_indices") or []
                ]
                previous_direction = _direction_guard(units, start_pos - 1)
                next_direction = _direction_guard(units, end_pos + 1)
                blocks = _solve_endpoint_window_with_singleton(
                    domain,
                    segment_by_idx=segment_by_idx,
                    previous_direction=previous_direction,
                    next_direction=next_direction,
                    max_output_blocks=(end_pos - start_pos + 1) + 2,
                    use_visual_endpoints=use_visual_endpoints,
                )
                if blocks is not None:
                    chosen = (start_pos, end_pos, blocks)
                    used_endpoint_singleton = True
                    break
        # Final rescue only: if the established narrow repair could not solve
        # the anomaly, reopen complete structural child families together with
        # the target.  Existing successful outputs never enter this branch.
        if chosen is None and target_start > 1 and target_end < len(segments):
            rescue_windows: list[tuple[int, int]] = [
                (pos, min(len(units) - 1, pos + 1)),
                (max(0, pos - 1), pos),
            ]
            for radius in (0, 1, 2, 3, 4, 5, 6):
                raw_start, raw_end = max(0, pos - radius), min(len(units) - 1, pos + radius)
                rescue_windows.append(_expand_over_structural_families(units, raw_start, raw_end))
            for start_pos, end_pos in dict.fromkeys(rescue_windows):
                window = units[start_pos : end_pos + 1]
                if any(
                    int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2))
                    for left, right in zip(window, window[1:])
                ):
                    continue
                domain = [
                    int(value)
                    for row in window
                    for value in row.get("segment_indices") or []
                ]
                previous_direction = _direction_guard(units, start_pos - 1)
                next_direction = _direction_guard(units, end_pos + 1)
                blocks = _solve_window(
                    domain,
                    segment_by_idx=segment_by_idx,
                    previous_direction=previous_direction,
                    next_direction=next_direction,
                    strict_long_endpoints=True,
                    max_output_blocks=len(window) + 2,
                    allow_long_blocks=True,
                    use_visual_endpoints=use_visual_endpoints,
                )
                if blocks is None:
                    blocks = _solve_endpoint_window_with_singleton(
                        domain,
                        segment_by_idx=segment_by_idx,
                        previous_direction=previous_direction,
                        next_direction=next_direction,
                        max_output_blocks=len(window) + 2,
                        max_singletons=3,
                        use_visual_endpoints=use_visual_endpoints,
                    )
                    used_endpoint_singleton = blocks is not None
                if blocks is not None:
                    chosen = (start_pos, end_pos, blocks)
                    break
        # If the only legal extreme-aligned partition reaches the unfinished
        # input tail, confirm the solvable prefix and leave the unresolved
        # suffix as boundary_pending instead of keeping a false middle endpoint.
        tail_repaired = False
        if (
            chosen is None
            and pos + 1 < len(units)
            and int(units[-1].get("end_seg_idx", -1)) == len(segments)
        ):
            start_pos, end_pos = pos, len(units) - 1
            old = units[start_pos : end_pos + 1]
            full_domain = [int(value) for row in old for value in row.get("segment_indices") or []]
            previous_direction = (
                str(units[start_pos - 1].get("direction") or "")
                if start_pos > 0
                and str(units[start_pos - 1].get("unit_type") or "") == "walk"
                else ""
            )
            # Solve the complete physical window once.  The solver's required
            # boundary-pending mode explores every legal suffix in one DP and
            # compares complete results by shortest positive pending suffix,
            # then by the legacy partition score.  The previous loop rebuilt
            # the full candidate table once per tail length, which made a
            # pathological XAUUSD window effectively quadratic in the number
            # of suffixes.
            max_tail_count = len(full_domain) - 3
            decision = _solve_window_decision(
                full_domain,
                segment_by_idx=segment_by_idx,
                previous_direction=previous_direction,
                next_direction="",
                strict_long_endpoints=True,
                max_output_blocks=max(len(old) + 2, max(1, (len(full_domain) - 1) // 3)),
                allow_long_blocks=True,
                use_visual_endpoints=use_visual_endpoints,
                allow_right_boundary_pending=True,
                require_right_boundary_pending=True,
                allowed_right_pending_lengths=range(1, max_tail_count + 1),
            )
            if decision is not None and int(decision.right_boundary_pending_count) > 0:
                tail_count = int(decision.right_boundary_pending_count)
                blocks = _partition_decision_blocks(decision)
                rebuilt = _rebuild_units(
                    blocks,
                    source_units=old,
                    segment_by_idx=segment_by_idx,
                    source_layer="fallback_tail_prefix_repartition",
                )
                pending_indices = full_domain[-tail_count:]
                pending_first = segment_by_idx[pending_indices[0]]
                pending_last = segment_by_idx[pending_indices[-1]]
                pending = dict(old[-1])
                pending.update(
                    {
                        "unit_type": "boundary_pending",
                        "label": f"TAIL{pending_indices[0]}-{pending_indices[-1]}",
                        "source_layer": "fallback_tail_boundary_pending",
                        "start_seg_idx": pending_indices[0],
                        "end_seg_idx": pending_indices[-1],
                        "segment_indices": pending_indices,
                        "segment_count": len(pending_indices),
                        "direction": (
                            "up" if float(pending_last["p2"]) >= float(pending_first["p1"]) else "down"
                        ),
                    }
                )
                for key in (
                    "ggdd_single_segment_turn",
                    "endpoint_single_segment_turn",
                    "single_segment_turn",
                ):
                    pending.pop(key, None)
                units[start_pos : end_pos + 1] = [*rebuilt, pending]
                units = _renumber(units)
                repairs.append(
                    {
                        "repair_type": "tail_prefix_repartition",
                        "source_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in old],
                        "replacement_ranges": [
                            [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                            for row in [*rebuilt, pending]
                        ],
                        "pending_tail_count": tail_count,
                    }
                )
                tail_repaired = True
        if tail_repaired:
            continue
        if chosen is None:
            repairs.append({"repair_type": "endpoint_unresolved", "source_range": [target_start, target_end]})
            continue
        start_pos, end_pos, blocks = chosen
        old = units[start_pos : end_pos + 1]
        rebuilt = _rebuild_units(
            blocks,
            source_units=old,
            segment_by_idx=segment_by_idx,
            source_layer=(
                "fallback_endpoint_singleton_repartition"
                if used_endpoint_singleton
                else "fallback_endpoint_repartition"
            ),
        )
        if used_endpoint_singleton:
            for row in rebuilt:
                if int(row.get("segment_count") or 0) == 1:
                    row["unit_type"] = "walk"
                    row["single_segment_turn"] = True
                    row["endpoint_single_segment_turn"] = True
        units[start_pos : end_pos + 1] = rebuilt
        units = _renumber(units)
        repairs.append(
            {
                "repair_type": "endpoint_repartition",
                "source_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in old],
                "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                "used_endpoint_singleton_exception": bool(used_endpoint_singleton),
            }
        )

    units = _renumber(units)
    # A structural split can leave three alternating child walks that are all
    # individually legal but only exist because the pre-fallback family was
    # repaired.  Coarsen such triplets after endpoint repair, before the final
    # audit, using the level's established endpoint basis (segment high/low
    # for L0 and visual p1/p2 endpoints for L1-L3).
    units, family_repairs = _coarsen_fallback_family_triplets(
        units,
        source=source,
        segment_by_idx=segment_by_idx,
    )
    repairs.extend(family_repairs)
    after_audit = audit_final_same_level_walks(_payload_for_audit(source, units))
    def middle_repairable_failure_count(audit: Mapping[str, Any], segment_count: int) -> int:
        return sum(
            bool(
                STRUCTURAL_ISSUES.intersection(row.get("issue_types") or [])
                or set(row.get("issue_types") or []).intersection(
                    {"endpoint_not_at_required_extremes", "net_direction_mismatch"}
                )
            )
            and int(row.get("start_seg_idx", -1)) > 1
            and int(row.get("end_seg_idx", -1)) < int(segment_count)
            for row in audit.get("failed_units") or []
        )

    current_middle_failures = middle_repairable_failure_count(after_audit, len(segments))
    if current_middle_failures and int(_endpoint_round) < 3:
        follow_up = repair_final_same_level_walks(
            {"base_level": source["base_level"], "segments": segments, "final_units": units},
            _endpoint_round=int(_endpoint_round) + 1,
        )
        follow_up_audit = follow_up["audit"]
        follow_up_middle_failures = middle_repairable_failure_count(follow_up_audit, len(segments))
        if follow_up_middle_failures < current_middle_failures:
            repairs.append(
                {
                    "repair_type": "endpoint_fixpoint_follow_up",
                    "round": int(_endpoint_round) + 1,
                    "middle_failures_before": int(current_middle_failures),
                    "middle_failures_after": int(follow_up_middle_failures),
                }
            )
            repairs.extend(dict(row) for row in follow_up.get("repairs") or [])
            units = [dict(row) for row in follow_up["final_units"]]
            after_audit = follow_up_audit
    return {
        "schema_version": "final_same_level_walk_fallback_repair_v1",
        "rules": {
            "source_is_immutable": True,
            "order": ["upgrade_a_or_ggdd_structural_split", "endpoint_local_or_one_neighbor_repartition"],
            "structural_outer_boundaries": "hard_frozen",
            "replacement": "full_cover_odd_ge3_alternating_positive_move",
        },
        "before_audit": {key: before_audit[key] for key in ("pass_count", "fail_count", "pending_count", "issue_counts")},
        "after_audit": {key: after_audit[key] for key in ("pass_count", "fail_count", "pending_count", "issue_counts")},
        "repairs": repairs,
        "final_units": units,
        "segments": segments,
        "audit": after_audit,
    }


__all__ = ["repair_final_same_level_walks"]
