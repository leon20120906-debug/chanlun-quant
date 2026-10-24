"""V9 L0: legal candidates first, minimum-cardinality full partition second.

This module replaces the *root L0* staged cut/freeze/repair producer.  It reuses
V8's complete-walk V2 role semantics and both hard center checks, not the old
parent cuts or manual labels.  V18 reuses this classifier at every input level.

V27 re-solves the last three completed movements plus their following pending
tail while retaining the V24 path as comparison evidence.  A new completed
walk inside the scope must end at its directional p1/p2 extreme and be followed
by an all-confirmed, hard-clean opposite same-level structure of at least three
segments.  One opposite segment is not completion evidence.  The opposite
structure need not itself be complete.  A hard-clean shape at the physical
right remains forming and is never projected.
Three-segment admission is unchanged. Longer legacy-profile walks retain their
existing endpoint channels and additionally accept an old-rule-legal first three
segments when the origin-side extreme is already contained there, is never
broken later, and the terminal remains the candidate directional extreme.
The physical left edge is initialized from the earliest source-confirmed start
having an otherwise legal candidate. The shortest candidate failing only the
head extreme relocates that historical anchor to the rightmost matching origin
boundary; candidate roles and the graph are rebuilt after every relocation.
Earlier atoms remain an explicit historical prefix.
The default profile requires a confirmed reverse successor to complete a walk;
the physical snapshot boundary alone is not completion evidence. A legal shape
without that evidence remains part of the one forming suffix.
V43 additionally lets an independently legal reverse third buy/sell confirm the
preceding strict walk at that event frontier.  All legal completion channels are
compared by earliest effective confirmation; the BSP witness never becomes a
strict root or a recursive qualification source.
V44 requires every legacy-compatible forming suffix and terminal pending proof
to start at its immutable same-level p1/p2 directional extreme.
V45 adds one ordinary, non-root completion witness: after a legal same-direction
third buy/sell, the first confirmed reverse segment returning to that fixed
center confirms the legal prefix at its real directional p2 extreme.  The full
adjacent reverse source through the return frontier passes every forming-tail
hard gate; later source remains free to form its own legal partition.
V46 restores the pre-V44 origin scope for the five non-terminal V43 completion
proof channels.  Their reverse witness may begin away from its own directional
extreme, while actual forming suffixes, terminal pending proofs and the V45
confirmed-return tail keep the true-origin gate.  All other proof, structure,
source, role, timing, ranking and projection gates remain unchanged.
V47 adds one ordinary non-root completion witness for a native strict suffix:
its fixed first-three reference must confirm a same-direction third buy/sell,
and a later confirmed reverse source must overlap the DD/GG range frozen from
the reference members known by that confirmation.  The outer candidate and
suffix keep their original strict,
source, endpoint, role and tail gates; the reference is never a formal center.
V48 adds a terminal-only fallback for a native strict A followed by the full
known one/two-segment reverse tail B.  B must pass every existing pending gate
and strictly break A's origin; A completes at the first actual breaking segment,
while B stays pending and cannot become a root or recursive proof.
A source-confirmed legal same-direction prefix followed by a legal reverse walk
that strictly breaks the prefix origin forbids remerging across that reversal.
    Witness candidates pass the same rule bottom-up; later highs/lows cannot erase it.
    V34 closes the one-way boundary at the live tail: an ordinary strict-terminal
    A may be confirmed by an adjacent, source-confirmed reverse B that passes the
    V28 endpoint exception and strictly breaks A's origin.  B remains forming and
    never enters the strict-root or recursive completion-proof maps.
    V35 keeps the earliest hard-clean physical suffix as one forming movement
    before internal short completion chains; all structural termination gates
    remain mandatory and strict/ver8 dispatch remains unchanged.
In a single role interpretation, the second and later member DD/GG envelopes
must be disjoint from the first atom when its origin is a directional extreme;
partial overlap or contact is rejected without requiring first-atom fullspan.
Terminal eligibility prevents hiding a complete continuation in the forming suffix.
Equal-cost paths deterministically prefer the longer first block.  No
segment-count cap or greedy longest-prefix decision is used.
"""
from __future__ import annotations

import bisect
import math
import os
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Callable, Mapping, Sequence

from .l0_role_prefix import V9OpenRolePrefixIndex, ROLE_FRONTIER_FAILURE
from .l0_third_bsp import (
    L0ThirdBspContext,
    THIRD_BSP_BOUNDARY_OVERRUN,
    THIRD_BSP_RETURN_TO_CENTER,
)
from .formal_walk_confirmation import source_is_sure
from .deferred_completion_selection import (
    active_completion_selection_prefix,
    completion_frontier_capture_active,
    emit_completion_frontier,
    unpartitioned_full_history_scope,
)
from .l0_rule_policy import (
    CompletionPriority,
    RootedCompletionPriority,
    completion_confirmation_upper_bound,
    completion_option_key,
    prefer_legal_path_entries,
    resolve_endpoint_rule_profile,
    select_completion_witness,
)


PREVIOUS_RULE_VERSION = (
    "ver9_legal_whole_priority_v47_isolated_"
    "origin_prefix_member_overlap_completion"
)
RULE_VERSION = (
    "ver9_legal_whole_priority_v51_"
    "cold_recursive_legal_refinement"
)
LEFT_BOUNDARY_POLICY = "historical_left_anchor_dynamic_relocation"
RULESET_ENV = "CHAN_L0_RULESET"
ENDPOINT_ENV = "CHAN_L0_ENDPOINT_POLICY"
PENDING_REVERSE_EXPERIMENT_ENV = "CHAN_EXPERIMENT_PENDING_REVERSE_NO_EXTREME"
EPSILON = 1e-10  # Endpoint arithmetic only; never used to forgive GG/DD overlap.
REVERSE_ORIGIN_FAILURE = "confirmed_reverse_walk_breaks_origin"
REVERSE_ORIGIN_POLICY = "legal_adjacent_prefix_reverse_break_forbids_remerge"
FORMING_ORIGIN_FAILURE = "forming_walk_origin_not_directional_p1_p2_extreme"

def selected_l0_ruleset() -> str:
    value = os.environ.get(RULESET_ENV, "ver9").strip().lower()
    if value not in {"ver9", "ver8"}:
        raise ValueError(f"{RULESET_ENV} must be ver9 or ver8, got {value!r}")
    return value


def selected_endpoint_policy() -> str:
    value = os.environ.get(ENDPOINT_ENV, "legacy_compatible").strip().lower()
    if value not in {"legacy_compatible", "strict"}:
        raise ValueError(f"{ENDPOINT_ENV} must be legacy_compatible or strict")
    return value


def pending_reverse_experiment_enabled() -> bool:
    """Compatibility shim: V39 makes terminal pending-reverse confirmation standard."""
    return True


def _v39_terminal_pending_reverse_enabled(*, endpoint_policy: str) -> bool:
    """Enable the formal V39 witness on its legacy-compatible geometry path."""
    return resolve_endpoint_rule_profile(
        endpoint_policy
    ).allow_terminal_pending_reverse_confirmation


def rule_configuration() -> dict[str, str]:
    return {"ruleset": selected_l0_ruleset(), "endpoint_policy": selected_endpoint_policy(),
            "rule_version": RULE_VERSION}


def same_level_geometry_rows(
    source: Sequence[Mapping[str, Any]], *, base_level: str,
    endpoint_policy: str | None = None,
) -> list[dict[str, Any]]:
    """Use each higher-level atom's full source envelope without moving endpoints."""
    rows = [dict(row) for row in source]
    level = str(base_level).upper()
    policy = endpoint_policy or selected_endpoint_policy()
    use_full_source_envelope = bool(
        selected_l0_ruleset() == "ver9" and policy == "legacy_compatible"
    )
    if level.startswith("L") and level[1:].isdigit() and int(level[1:]) > 0:
        for row in rows:
            p1 = float(row["p1"])
            p2 = float(row["p2"])
            endpoint_low = min(p1, p2)
            endpoint_high = max(p1, p2)
            if not use_full_source_envelope:
                row["low"] = endpoint_low
                row["high"] = endpoint_high
                continue
            try:
                source_low = float(row.get("low"))
            except (TypeError, ValueError):
                source_low = endpoint_low
            try:
                source_high = float(row.get("high"))
            except (TypeError, ValueError):
                source_high = endpoint_high
            row["low"] = min(endpoint_low, source_low) if math.isfinite(source_low) else endpoint_low
            row["high"] = max(endpoint_high, source_high) if math.isfinite(source_high) else endpoint_high
    return rows


def is_uniform_whole_priority(payload: Mapping[str, Any]) -> bool:
    return payload.get("rule_version") == RULE_VERSION


@dataclass(frozen=True)
class PartitionPath:
    """Offsets are half-open; residual edges are explicit, never silent gaps."""
    edges: tuple[tuple[int, int, bool], ...]
    unresolved_segment_count: int
    walk_count: int
    endpoint_penalty: int


def minimum_cover_path(
    size: int,
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    allow_unresolved: bool = True,
    required_cut_groups: Sequence[Mapping[str, Any]] = (),
) -> PartitionPath | None:
    """Exact suffix-DP over a complete candidate DAG, without recursion.

    Candidates must have inclusive start_offset/end_offset and a nonempty
    direction. Adjacent walk directions must alternate. A residual interrupts
    walk adjacency but still costs one unresolved source atom. State includes
    the previous direction so arbitrary candidate graphs are supported in
    tests as well as the alternating L0 source.
    """
    if size < 0:
        raise ValueError("size must be nonnegative")
    if required_cut_groups:
        normalized_groups: list[frozenset[int]] = []
        deadlines: list[int] = []
        for raw_group in required_cut_groups:
            allowed = frozenset(
                int(value) for value in raw_group.get("allowed_end_offsets") or []
            )
            if not allowed or any(value <= 0 or value > size for value in allowed):
                return None
            normalized_groups.append(allowed)
            deadlines.append(max(allowed))
        hit_mask = [0] * (size + 1)
        deadline_mask = [0] * (size + 1)
        for group_index, allowed in enumerate(normalized_groups):
            bit = 1 << group_index
            for end in allowed:
                hit_mask[end] |= bit
            deadline_mask[deadlines[group_index]] |= bit
        deadline_prefix_mask = [0] * (size + 1)
        running_deadlines = 0
        for position in range(1, size + 1):
            running_deadlines |= deadline_mask[position]
            deadline_prefix_mask[position] = running_deadlines

        # Forward exact DP is used only when a selected third-BSP event adds a
        # required boundary.  The state keeps the prior walk direction and the
        # still-live satisfied bits.  Once a group's last legal boundary has
        # passed, an unsatisfied state is discarded and a satisfied bit is
        # cleared, so unrelated historical requirements do not multiply later
        # states.  Residual edges never satisfy a required walk boundary.
        StateValue = tuple[
            tuple[int, int, int],
            tuple[tuple[int, int], ...],
            tuple[tuple[int, int, bool], ...],
        ]
        states_by_position: list[dict[tuple[str, int], StateValue]] = [
            {} for _ in range(size + 1)
        ]
        states_by_position[0][("", 0)] = ((0, 0, 0), (), ())

        def retain(
            position: int,
            key: tuple[str, int],
            value: StateValue,
        ) -> None:
            previous = states_by_position[position].get(key)
            if previous is None or (value[0], value[1]) < (previous[0], previous[1]):
                states_by_position[position][key] = value

        for start in range(size):
            current = list(states_by_position[start].items())
            options = sorted(
                candidates.get(start, ()),
                key=lambda candidate: -int(candidate["end_offset"]),
            )
            for (prior, mask), (cost, tie_key, edges) in current:
                transitions: list[tuple[int, bool, str, int]] = []
                for candidate in options:
                    end = int(candidate["end_offset"]) + 1
                    direction = str(candidate["direction"])
                    if int(candidate["start_offset"]) != start or not start < end <= size:
                        raise ValueError("candidate offsets do not match DAG domain")
                    if direction not in {"up", "down"}:
                        raise ValueError("candidate direction must be up or down")
                    if prior and prior == direction:
                        continue
                    penalty = 2 - min(
                        2,
                        max(0, int(candidate.get("strict_endpoint_extreme_score", 0))),
                    )
                    transitions.append((end, True, direction, penalty))
                if allow_unresolved:
                    transitions.append((start + 1, False, "", 0))
                for end, is_walk, next_prior, penalty in transitions:
                    next_mask = mask
                    if is_walk:
                        next_mask |= hit_mask[end]
                    expiring = (
                        deadline_prefix_mask[end]
                        & ~deadline_prefix_mask[start]
                    )
                    if next_mask & expiring != expiring:
                        continue
                    next_mask &= ~expiring
                    next_cost = (
                        cost[0] + (0 if is_walk else 1),
                        cost[1] + (1 if is_walk else 0),
                        cost[2] + penalty,
                    )
                    # Compare complete prefixes at a state.  This preserves the
                    # original rule: at the first differing block, prefer the
                    # longer block; a walk wins an otherwise identical tie.
                    next_tie = tie_key + ((-(end - start), 0 if is_walk else 1),)
                    next_edges = edges + ((start, end, is_walk),)
                    retain(
                        end,
                        (next_prior, next_mask),
                        (next_cost, next_tie, next_edges),
                    )
        finals = [
            value
            for (_prior, mask), value in states_by_position[size].items()
            if mask == 0
        ]
        if not finals:
            return None
        total, _tie_key, raw_edges = min(finals, key=lambda value: (value[0], value[1]))
        merged: list[tuple[int, int, bool]] = []
        for start, end, is_walk in raw_edges:
            if not is_walk and merged and not merged[-1][2] and merged[-1][1] == start:
                merged[-1] = (merged[-1][0], end, False)
            else:
                merged.append((start, end, is_walk))
        return PartitionPath(tuple(merged), total[0], total[1], total[2])

    directions = ("", "up", "down")
    costs: dict[tuple[int, str], tuple[int, int, int]] = {
        (size, d): (0, 0, 0) for d in directions
    }
    choices: dict[tuple[int, str], tuple[int, bool, str]] = {}
    for start in range(size - 1, -1, -1):
        options = sorted(candidates.get(start, ()), key=lambda c: -int(c["end_offset"]))
        for prior in directions:
            best: tuple[int, int, int] | None = None
            choice: tuple[int, bool, str] | None = None
            for candidate in options:
                end = int(candidate["end_offset"]) + 1
                direction = str(candidate["direction"])
                if int(candidate["start_offset"]) != start or not start < end <= size:
                    raise ValueError("candidate offsets do not match DAG domain")
                if direction not in {"up", "down"}:
                    raise ValueError("candidate direction must be up or down")
                if prior and prior == direction:
                    continue
                tail = costs.get((end, direction))
                if tail is None:
                    continue
                penalty = 2 - min(2, max(0, int(candidate.get("strict_endpoint_extreme_score", 0))))
                score = (tail[0], tail[1] + 1, tail[2] + penalty)
                if best is None or score < best:
                    best, choice = score, (end, True, direction)
            if allow_unresolved:
                tail = costs.get((start + 1, ""))
                if tail is not None:
                    score = (tail[0] + 1, tail[1], tail[2])
                    if best is None or score < best:
                        best, choice = score, (start + 1, False, "")
            if best is not None and choice is not None:
                costs[(start, prior)] = best
                choices[(start, prior)] = choice
    total = costs.get((0, ""))
    if total is None:
        return None
    edges: list[tuple[int, int, bool]] = []
    pos, prior = 0, ""
    while pos < size:
        end, walk, next_prior = choices[(pos, prior)]
        if not walk and edges and not edges[-1][2] and edges[-1][1] == pos:
            edges[-1] = (edges[-1][0], end, False)
        else:
            edges.append((pos, end, walk))
        pos, prior = end, next_prior
    return PartitionPath(tuple(edges), total[0], total[1], total[2])


def _furthest_completed_prefix_path(
    size: int, candidates: Mapping[int, Sequence[Mapping[str, Any]]],
) -> PartitionPath:
    """Select a contiguous legal prefix followed by at most one terminal edge.

    A terminal edge jumps directly to size and never reconnects to later walks.
    Advance the complete prefix first; within that same prefix, minimize walks,
    lexicographically maximize earlier walk lengths, then compare endpoint penalty.
    Suffix feasibility and maximum completed-prefix coverage remain primary.
    """
    directions = ("", "up", "down")
    costs = {(size, direction): (0, 0, (), 0) for direction in directions}
    choices: dict[tuple[int, str], tuple[int, bool, str]] = {}
    for start in range(size - 1, -1, -1):
        options = sorted(candidates.get(start, ()), key=lambda c: -int(c["end_offset"]))
        for prior in directions:
            best, choice = (size - start, 0, (), 0), (size, False, "")
            for candidate in options:
                end = int(candidate["end_offset"]) + 1
                direction = str(candidate["direction"])
                if int(candidate["start_offset"]) != start or not start < end <= size:
                    raise ValueError("candidate offsets do not match prefix domain")
                if direction not in {"up", "down"}:
                    raise ValueError("candidate direction must be up or down")
                if prior == direction:
                    continue
                tail = costs[(end, direction)]
                penalty = 2 - min(2, max(0, int(candidate.get("strict_endpoint_extreme_score", 0))))
                score = (tail[0], tail[1] + 1, (start - end,) + tail[2], tail[3] + penalty)
                if score < best:
                    best, choice = score, (end, True, direction)
            costs[(start, prior)], choices[(start, prior)] = best, choice
    edges: list[tuple[int, int, bool]] = []
    pos, prior = 0, ""
    while pos < size:
        end, walk, direction = choices[(pos, prior)]
        edges.append((pos, end, walk))
        pos, prior = end, direction
    total = costs[(0, "")]
    return PartitionPath(tuple(edges), total[0], total[1], total[3])


def minimum_completed_prefix_path(
    size: int, candidates: Mapping[int, Sequence[Mapping[str, Any]]], *,
    terminal_allowed: Callable[[int], bool] | None = None,
) -> PartitionPath | None:
    """Advance the confirmed complete prefix before minimizing walk count.

    Stopping is forbidden while a legal complete continuation starts here.
    Any full legal path beats every path with a forming suffix. If a forming
    suffix is unavoidable, the shortest suffix wins. Paths reaching the same
    boundary then minimize walks and lexicographically prefer longer earlier
    walks before endpoint quality. Three-segment count is not an objective.
    """
    directions = ("", "up", "down")
    costs = {(size, direction): (0, 0, 0, (), 0) for direction in directions}
    choices: dict[tuple[int, str], tuple[int, bool, str]] = {}
    for start in range(size - 1, -1, -1):
        options = sorted(candidates.get(start, ()), key=lambda c: -int(c["end_offset"]))
        allowed_stop = not options and (terminal_allowed is None or terminal_allowed(start))
        for prior in directions:
            best = (1, size - start, 0, (), 0) if allowed_stop else None
            choice = (size, False, "") if allowed_stop else None
            for candidate in options:
                end, direction = int(candidate["end_offset"]) + 1, str(candidate["direction"])
                if int(candidate["start_offset"]) != start or not start < end <= size:
                    raise ValueError("candidate offsets do not match prefix domain")
                if direction not in {"up", "down"}:
                    raise ValueError("candidate direction must be up or down")
                if prior == direction:
                    continue
                tail = costs.get((end, direction))
                if tail is None:
                    continue
                penalty = 2 - min(2, max(0, int(candidate.get("strict_endpoint_extreme_score", 0))))
                score = (tail[0], tail[1], tail[2] + 1, (start - end,) + tail[3], tail[4] + penalty)
                if best is None or score < best:
                    best, choice = score, (end, True, direction)
            if best is not None and choice is not None:
                costs[(start, prior)], choices[(start, prior)] = best, choice
    total = costs.get((0, ""))
    if total is None:
        return None
    edges: list[tuple[int, int, bool]] = []
    pos, prior = 0, ""
    while pos < size:
        end, walk, direction = choices[(pos, prior)]
        edges.append((pos, end, walk))
        pos, prior = end, direction
    return PartitionPath(tuple(edges), total[1], total[2], total[4])


def _candidate_terminal_is_directional_p1_p2_extreme(
    domain: Sequence[Mapping[str, Any]], candidate: Mapping[str, Any],
) -> bool:
    """Tail completion gate, deliberately independent of cached endpoint flags."""
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    chunk = domain[start : end + 1]
    if not chunk:
        return False
    endpoints = [
        float(value)
        for row in chunk
        for value in (row.get("p1", 0.0), row.get("p2", 0.0))
    ]
    terminal = float(chunk[-1].get("p2", 0.0))
    direction = str(candidate.get("direction") or chunk[0].get("direction") or "")
    expected = max(endpoints) if direction == "up" else min(endpoints)
    return direction in {"up", "down"} and abs(terminal - expected) <= EPSILON


def _candidate_start_is_directional_p1_p2_extreme(
    domain: Sequence[Mapping[str, Any]], candidate: Mapping[str, Any],
) -> bool:
    """Judge origin quality from this level's immutable p1/p2 geometry."""
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    chunk = domain[start : end + 1]
    if not chunk:
        return False
    endpoints = [
        float(value)
        for row in chunk
        for value in (row.get("p1", 0.0), row.get("p2", 0.0))
    ]
    origin = float(chunk[0].get("p1", 0.0))
    direction = str(candidate.get("direction") or chunk[0].get("direction") or "")
    expected = min(endpoints) if direction == "up" else max(endpoints)
    return direction in {"up", "down"} and abs(origin - expected) <= EPSILON


@dataclass
class _V28EndpointProofCache:
    """One immutable-source classification/audit scope; never persisted."""

    third_bsp_context: L0ThirdBspContext
    segment_by_idx: Mapping[int, Mapping[str, Any]]
    source_signature: tuple[tuple[int, float, float, str, bool], ...]
    proofs: dict[tuple[Any, ...], dict[str, Any]]


def _new_v28_endpoint_proof_cache(
    rows: Sequence[Mapping[str, Any]],
    *,
    third_bsp_context: L0ThirdBspContext,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> _V28EndpointProofCache:
    return _V28EndpointProofCache(
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
        source_signature=tuple(
            (
                int(row["idx"]),
                float(row.get("p1", 0.0)),
                float(row.get("p2", 0.0)),
                str(row.get("direction") or row.get("dir") or "").lower(),
                row.get("is_sure") is not False,
            )
            for row in rows
        ),
        proofs={},
    )


def _post3_single_center_endpoint_exception_facts(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None = None,
    apply_third_bsp_gate: bool = True,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
) -> dict[str, Any]:
    """Recompute the V28 endpoint exception from prices and one joint role.

    The first three segs are excluded from the terminal-extreme comparison.
    This exception never relaxes the existing center, DD/GG, BSP/return, or
    reverse-origin structure gates; it only supplies an alternate endpoint
    witness for a hard-clean single-center interpretation.
    """
    from .l0_movement_classifier import _l0_v2_hard_structure_violations

    start = int(candidate.get("start_offset", 0))
    end = int(candidate.get("end_offset", -1))
    cache_key: tuple[Any, ...] | None = None
    if 0 <= start <= end < len(domain):
        cache_key = (
            int(domain[start]["idx"]),
            int(domain[end]["idx"]),
            str(candidate.get("direction") or domain[start].get("direction") or ""),
            bool(apply_third_bsp_gate),
        )
        if proof_cache is not None:
            if (
                third_bsp_context is None
                or proof_cache.third_bsp_context is not third_bsp_context
            ):
                raise ValueError("V28 proof cache used outside its bound BSP context")
            if cache_key in proof_cache.proofs:
                return deepcopy(proof_cache.proofs[cache_key])

    def finish(value: dict[str, Any]) -> dict[str, Any]:
        if proof_cache is not None and cache_key is not None:
            proof_cache.proofs[cache_key] = deepcopy(value)
        return deepcopy(value)

    chunk = list(domain[start : end + 1])
    direction = str(candidate.get("direction") or (
        chunk[0].get("direction") if chunk else ""
    ))
    facts: dict[str, Any] = {
        "policy": "first_segment_full_range_post3_terminal_extreme_single_center",
        "applied": bool(len(chunk) >= 5 and len(chunk) % 2 == 1),
        "passed": False,
        "direction": direction,
        "candidate_range": (
            [int(chunk[0]["idx"]), int(chunk[-1]["idx"])] if chunk else []
        ),
    }
    if len(chunk) < 5 or len(chunk) % 2 == 0 or direction not in {"up", "down"}:
        facts["failure"] = "ineligible_candidate_shape"
        return finish(facts)

    endpoint_values = [
        float(value)
        for row in chunk
        for value in (row.get("p1", 0.0), row.get("p2", 0.0))
    ]
    first_values = [float(chunk[0].get("p1", 0.0)), float(chunk[0].get("p2", 0.0))]
    first_spans_full_range = bool(
        abs(min(first_values) - min(endpoint_values)) <= EPSILON
        and abs(max(first_values) - max(endpoint_values)) <= EPSILON
    )
    comparison_rows = chunk[4::2]
    comparison_prices = [float(row.get("p2", 0.0)) for row in comparison_rows]
    post3_extreme = (
        max(comparison_prices) if direction == "up" else min(comparison_prices)
    )
    terminal = float(chunk[-1].get("p2", 0.0))
    terminal_is_post3_extreme = abs(terminal - post3_extreme) <= EPSILON
    facts.update({
        "first_segment_spans_full_range": first_spans_full_range,
        "excluded_prefix_seg_indices": [int(row["idx"]) for row in chunk[:3]],
        "comparison_seg_indices": [int(row["idx"]) for row in comparison_rows],
        "comparison_prices": comparison_prices,
        "directional_extreme_price": float(post3_extreme),
        "extreme_seg_indices": [
            int(row["idx"])
            for row in comparison_rows
            if abs(float(row.get("p2", 0.0)) - post3_extreme) <= EPSILON
        ],
        "terminal_is_post3_extreme": terminal_is_post3_extreme,
    })
    if not first_spans_full_range or not terminal_is_post3_extreme:
        facts["failure"] = "endpoint_geometry_not_qualified"
        return finish(facts)

    context = third_bsp_context or L0ThirdBspContext(
        domain,
        # This endpoint exception is a legacy-compatible-only channel.
        protect_origin_prefix=True,
    )
    try:
        role_payload = context.select_role_interpretation(
            chunk,
            apply_bsp_gate=apply_third_bsp_gate,
            require_single_center=True,
            preserve_non_extreme_front_members=True,
        )
        centers = list(role_payload.get("centers") or [])
        hard_failures = _l0_v2_hard_structure_violations(
            candidate,
            segment_by_idx=(
                segment_by_idx
                if segment_by_idx is not None
                else proof_cache.segment_by_idx
                if proof_cache is not None
                else {int(row["idx"]): row for row in domain}
            ),
            policy="ver9",
            role_payload=role_payload,
        )
    except (KeyError, TypeError, ValueError, IndexError):
        facts["failure"] = "structure_unjudgeable"
        return finish(facts)

    member_count = int(centers[0].get("member_count") or 0) if len(centers) == 1 else None
    protected = list(role_payload.get("protected_structure_violations") or [])
    single_center_clean = bool(
        role_payload.get("valid")
        and len(centers) == 1
        and member_count is not None
        and member_count < 9
        and not protected
        and hard_failures == []
    )
    facts.update({
        "selected_role_valid": bool(role_payload.get("valid")),
        "selected_center_count": len(centers),
        "selected_center_member_count": member_count,
        "selected_center_member_indices": (
            [int(value) for value in centers[0].get("member_global_indices") or
             centers[0].get("segment_indices") or []]
            if len(centers) == 1 else []
        ),
        "protected_structure_violations": protected,
        "hard_structure_violations": list(hard_failures or []),
        "passed": single_center_clean,
    })
    facts["_selected_role_payload"] = dict(role_payload)
    if not single_center_clean:
        facts["failure"] = "single_center_joint_role_not_hard_clean"
    return finish(facts)


def _candidate_terminal_is_v28_qualified(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
) -> bool:
    """V28 tail endpoint OR gate; keep the old global-extreme helper strict."""
    if _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate):
        return True
    return bool(
        _post3_single_center_endpoint_exception_facts(
            domain,
            candidate,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
        ).get("passed")
    )


def _v27_extreme_reverse_filtered_graph(
    domain: Sequence[Mapping[str, Any]],
    structural_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    retained_complete_edges: frozenset[tuple[int, int]] = frozenset(),
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Apply the V27 tail eligibility order to an independently built graph.

    The input graph must have been enumerated with the legacy reverse-origin
    gate disabled.  Endpoint qualification comes first, then the existing
    bottom-up reverse-origin rule.  Exact retained historical cuts are the only
    endpoint exception.
    """
    endpoint_qualified: dict[int, list[dict[str, Any]]] = {}
    for start, options in structural_candidates.items():
        for candidate in options:
            edge = (int(start), int(candidate["end_offset"]) + 1)
            if (
                _candidate_terminal_is_v28_qualified(
                    domain,
                    candidate,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=proof_cache,
                )
                or edge in retained_complete_edges
            ):
                endpoint_qualified.setdefault(int(start), []).append(
                    dict(candidate)
                )
    return _filter_reverse_origin_candidates(domain, endpoint_qualified)


def _v30_three_seg_strict_successor_qualified_graph(
    domain: Sequence[Mapping[str, Any]],
    structural_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    natural_q0_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    retained_complete_edges: frozenset[tuple[int, int]] = frozenset(),
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
) -> tuple[
    dict[int, list[dict[str, Any]]],
    list[dict[str, Any]],
    dict[tuple[int, int], dict[str, Any]],
]:
    """Add source-sure soft three-seg candidates from a live strict-root chain.

    ``natural_q0_graph`` is the frozen pre-V30 natural qualified graph.  A C
    may qualify B when C is a surviving natural-Q0 strict terminal, or when C
    has an independently derived completion chain ending at such a root.
    Right-to-left traversal makes the proof acyclic.  Every admitted B
    immediately participates in the existing reverse-origin gate.
    """

    def candidate_key(start: int, candidate: Mapping[str, Any]) -> tuple[int, int, str]:
        return (
            int(start),
            int(candidate["end_offset"]) + 1,
            str(candidate.get("direction") or ""),
        )

    natural_q0_keys = {
        candidate_key(int(start), candidate)
        for start, options in natural_q0_graph.items()
        for candidate in options
    }
    accepted: dict[int, list[dict[str, Any]]] = {}
    rejected: list[dict[str, Any]] = []
    qualification_witnesses: dict[tuple[int, int], dict[str, Any]] = {}
    rooted_completion_witnesses: dict[tuple[int, int], dict[str, Any]] = {}
    ordered = sorted(
        (
            dict(candidate)
            for options in structural_candidates.values()
            for candidate in options
        ),
        key=lambda candidate: (
            -int(candidate["start_offset"]),
            int(candidate["end_offset"]),
        ),
    )
    for candidate in ordered:
        start = int(candidate["start_offset"])
        end = int(candidate["end_offset"])
        edge = (start, end + 1)
        qualification_witness: dict[str, Any] | None = None
        natural_endpoint_qualified = _candidate_terminal_is_v28_qualified(
            domain,
            candidate,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
        )
        retained_qualified = edge in retained_complete_edges
        length = end - start + 1
        if (
            not natural_endpoint_qualified
            and length == 3
            and not any(
                row.get("is_sure") is False
                for row in domain[start : end + 1]
            )
        ):
            reverse_start = end + 1
            surviving_reverse_q0 = [
                value
                for value in accepted.get(reverse_start, ())
                if candidate_key(reverse_start, value) in natural_q0_keys
            ]
            surviving_q0 = (
                {reverse_start: surviving_reverse_q0}
                if surviving_reverse_q0 else {}
            )
            strict_c = _v32_rooted_immediate_confirmation_witness(
                domain, surviving_q0, candidate
            )
            if strict_c is None:
                strict_c = _v32_completed_successor_chain_witness(
                    domain,
                    accepted,
                    candidate,
                    rooted_completion_witnesses,
                )
            if strict_c is not None:
                qualification_witness = _v32_three_seg_qualification_witness(
                    domain, candidate, strict_c
                )
        if (
            not natural_endpoint_qualified
            and not retained_qualified
            and qualification_witness is None
        ):
            continue
        origin_witness = _reverse_origin_witness_from_graph(
            domain, accepted, start, end
        )
        if origin_witness is not None:
            rejected.append(
                {
                    "range": [
                        int(domain[start]["idx"]), int(domain[end]["idx"])
                    ],
                    **origin_witness,
                }
            )
            continue
        admitted = dict(candidate)
        if qualification_witness is not None:
            admitted.update(
                {
                    "qualified_by_strict_successor": True,
                    "terminal_endpoint_qualified": False,
                    "three_seg_strict_successor_qualification_witness": dict(
                        qualification_witness
                    ),
                }
            )
            qualification_witnesses[edge] = dict(qualification_witness)
        accepted.setdefault(start, []).append(admitted)
        # A retained cut is never proof by status.  It may enter the rooted map
        # only when current source independently rebuilds the same live chain.
        rooted_witness = qualification_witness
        if rooted_witness is None:
            reverse_start = end + 1
            surviving_reverse_q0 = [
                value
                for value in accepted.get(reverse_start, ())
                if candidate_key(reverse_start, value) in natural_q0_keys
            ]
            surviving_q0 = (
                {reverse_start: surviving_reverse_q0}
                if surviving_reverse_q0 else {}
            )
            rooted_witness = _v32_rooted_immediate_confirmation_witness(
                domain, surviving_q0, admitted
            )
            if rooted_witness is None:
                rooted_witness = _v32_completed_successor_chain_witness(
                    domain,
                    accepted,
                    admitted,
                    rooted_completion_witnesses,
                )
        if rooted_witness is not None:
            rooted_completion_witnesses[edge] = dict(rooted_witness)
    for options in accepted.values():
        options.sort(key=lambda candidate: int(candidate["end_offset"]))
    return accepted, rejected, qualification_witnesses


def _v30_q0_survivor_graph(
    natural_q0_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    final_graph: Mapping[int, Sequence[Mapping[str, Any]]],
) -> dict[int, list[dict[str, Any]]]:
    """Intersect frozen Q0 with the actual final graph by edge and direction."""
    final_keys = {
        (
            int(start),
            int(candidate["end_offset"]) + 1,
            str(candidate.get("direction") or ""),
        )
        for start, options in final_graph.items()
        for candidate in options
    }
    return {
        int(start): [
            dict(candidate)
            for candidate in options
            if (
                int(start),
                int(candidate["end_offset"]) + 1,
                str(candidate.get("direction") or ""),
            )
            in final_keys
        ]
        for start, options in natural_q0_graph.items()
        if any(
            (
                int(start),
                int(candidate["end_offset"]) + 1,
                str(candidate.get("direction") or ""),
            )
            in final_keys
            for candidate in options
        )
    }


def _v27_reverse_structure_confirmation_witness(
    domain: Sequence[Mapping[str, Any]],
    qualified_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Return an independently checkable opposite formed-structure witness."""
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    if any(row.get("is_sure") is False for row in domain[start : end + 1]):
        return None
    reverse_start = end + 1
    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up"
    witnesses: list[Mapping[str, Any]] = []
    for reverse in qualified_structure_graph.get(reverse_start, ()):
        reverse_end = int(reverse["end_offset"])
        if (
            reverse_end - reverse_start + 1 < 3
            or str(reverse.get("direction") or "") != opposite
            or not _candidate_terminal_is_directional_p1_p2_extreme(
                domain, reverse
            )
            or any(
                row.get("is_sure") is False
                for row in domain[reverse_start : reverse_end + 1]
            )
        ):
            continue
        witnesses.append(reverse)
    if not witnesses:
        return None
    reverse = min(
        witnesses,
        key=lambda value: (
            int(value["end_offset"]),
            int(value.get("segment_count") or 0),
        ),
    )
    reverse_end = int(reverse["end_offset"])
    return {
        "policy": "opposite_same_level_formed_structure_required",
        "confirmation_channel": "immediate_strict_reverse",
        "completed_candidate_range": [
            int(domain[start]["idx"]), int(domain[end]["idx"]),
        ],
        "reverse_structure_range": [
            int(domain[reverse_start]["idx"]),
            int(domain[reverse_end]["idx"]),
        ],
        "reverse_structure_segment_count": reverse_end - reverse_start + 1,
        "reverse_structure_direction": opposite,
        "reverse_structure_terminal_is_directional_extreme": True,
        "source_atoms_all_confirmed": True,
        "reverse_structure_requires_own_completion": False,
        "confirmation_effective_seg_idx": int(domain[reverse_end]["idx"]),
        "evidence_confirmation_asof_seg_idx": int(domain[reverse_end]["idx"]),
    }


def _v32_rooted_immediate_confirmation_witness(
    domain: Sequence[Mapping[str, Any]],
    surviving_natural_q0_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Return an immediate proof whose strict terminal root survives Q0."""
    witness = _v27_reverse_structure_confirmation_witness(
        domain, surviving_natural_q0_graph, candidate
    )
    if witness is None:
        return None
    root_range = [int(value) for value in witness["reverse_structure_range"]]
    return {
        **dict(witness),
        "confirmation_root_range": root_range,
        "confirmation_root_direction": str(
            witness["reverse_structure_direction"]
        ),
        "confirmation_root_natural_q0": True,
        "confirmation_root_terminal_is_directional_extreme": True,
        "completion_chain_steps": [
            {
                "range": root_range,
                "direction": str(witness["reverse_structure_direction"]),
                "segment_count": int(
                    witness["reverse_structure_segment_count"]
                ),
                "role": "natural_q0_strict_terminal_root",
            }
        ],
        "nested_confirmation_depth": 0,
    }


def _v32_completed_successor_chain_witness(
    domain: Sequence[Mapping[str, Any]],
    qualified_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    rooted_completion_witnesses: Mapping[
        tuple[int, int], Mapping[str, Any]
    ],
) -> dict[str, Any] | None:
    """Confirm a candidate from an adjacent completed successor with a Q0 root.

    Dependencies always point right.  The serialized witness stays bounded: it
    records the immediate completed successor and terminal root, not recursively
    nested copies of every predecessor proof.
    """
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    if any(row.get("is_sure") is False for row in domain[start : end + 1]):
        return None
    reverse_start = end + 1
    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up"
    witnesses: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    for reverse in qualified_structure_graph.get(reverse_start, ()):
        reverse_end = int(reverse["end_offset"])
        edge = (reverse_start, reverse_end + 1)
        successor_proof = rooted_completion_witnesses.get(edge)
        root_range = (
            successor_proof.get("confirmation_root_range")
            if successor_proof is not None else None
        )
        if (
            reverse_end - reverse_start + 1 < 3
            or str(reverse.get("direction") or "") != opposite
            or any(
                row.get("is_sure") is False
                for row in domain[reverse_start : reverse_end + 1]
            )
            or successor_proof is None
            or successor_proof.get("confirmation_root_natural_q0") is not True
            or successor_proof.get(
                "confirmation_root_terminal_is_directional_extreme"
            ) is not True
            or not isinstance(root_range, Sequence)
            or len(root_range) != 2
            or int(root_range[0]) <= int(domain[reverse_end]["idx"])
            or int(successor_proof.get("confirmation_effective_seg_idx") or -1)
            != int(root_range[1])
        ):
            continue
        witnesses.append((reverse, successor_proof))
    if not witnesses:
        return None
    reverse, successor_proof = min(
        witnesses,
        key=lambda value: (
            int(value[1]["confirmation_effective_seg_idx"]),
            int(value[0]["end_offset"]),
            int(value[0].get("segment_count") or 0),
        ),
    )
    reverse_end = int(reverse["end_offset"])
    reverse_range = [
        int(domain[reverse_start]["idx"]), int(domain[reverse_end]["idx"])
    ]
    root_range = [
        int(value) for value in successor_proof["confirmation_root_range"]
    ]
    steps = [
        {
            "range": reverse_range,
            "direction": opposite,
            "segment_count": reverse_end - reverse_start + 1,
            "role": "completed_immediate_successor",
        }
    ]
    if root_range != reverse_range:
        steps.append(
            {
                "range": root_range,
                "direction": str(
                    successor_proof.get("confirmation_root_direction")
                    or successor_proof.get("reverse_structure_direction")
                    or ""
                ),
                "segment_count": int(root_range[1]) - int(root_range[0]) + 1,
                "role": "natural_q0_strict_terminal_root",
            }
        )
    confirmation_seg_idx = int(
        successor_proof["confirmation_effective_seg_idx"]
    )
    return {
        "policy": "opposite_same_level_acyclic_successor_completion_chain",
        "confirmation_channel": "completed_successor_chain",
        "completed_candidate_range": [
            int(domain[start]["idx"]), int(domain[end]["idx"]),
        ],
        "reverse_structure_range": reverse_range,
        "reverse_structure_segment_count": reverse_end - reverse_start + 1,
        "reverse_structure_direction": opposite,
        "reverse_structure_terminal_is_directional_extreme": bool(
            _candidate_terminal_is_directional_p1_p2_extreme(domain, reverse)
        ),
        "source_atoms_all_confirmed": True,
        "reverse_structure_requires_own_completion": True,
        "reverse_structure_completion_channel": str(
            successor_proof.get("confirmation_channel") or ""
        ),
        "confirmation_root_range": root_range,
        "confirmation_root_direction": str(
            successor_proof.get("confirmation_root_direction")
            or successor_proof.get("reverse_structure_direction")
            or ""
        ),
        "confirmation_root_natural_q0": True,
        "confirmation_root_terminal_is_directional_extreme": True,
        "completion_chain_steps": steps,
        "nested_confirmation_depth": int(
            successor_proof.get("nested_confirmation_depth") or 0
        ) + 1,
        "confirmation_effective_seg_idx": confirmation_seg_idx,
        "evidence_confirmation_asof_seg_idx": confirmation_seg_idx,
    }


def _v32_three_seg_qualification_witness(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    completion_witness: Mapping[str, Any],
) -> dict[str, Any]:
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    return {
        **dict(completion_witness),
        "qualification_policy": (
            "three_segment_terminal_nonextreme_successor_completion_chain"
        ),
        "qualified_candidate_range": [
            int(domain[start]["idx"]), int(domain[end]["idx"])
        ],
        "qualified_candidate_segment_count": 3,
        "qualified_candidate_terminal_endpoint_qualified": False,
        "qualified_by_strict_successor": True,
        "qualification_effective_seg_idx": int(
            completion_witness["confirmation_effective_seg_idx"]
        ),
    }


def _v29_strict_successor_confirmation_witness(
    domain: Sequence[Mapping[str, Any]],
    qualified_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    strict_confirmation_map: Mapping[tuple[int, int], Mapping[str, Any]],
    delayed_reverse_eligible_edges: frozenset[tuple[int, int]],
) -> dict[str, Any] | None:
    """Confirm A only when adjacent legal B has its own frozen strict C.

    ``strict_confirmation_map`` is built before any delayed completion is
    considered.  A delayed A->B->C witness therefore cannot recursively
    become strict evidence for an earlier candidate, and retained status is
    never treated as a strict witness.
    """
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    if any(row.get("is_sure") is False for row in domain[start : end + 1]):
        return None
    reverse_start = end + 1
    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up"
    witnesses: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    for reverse in qualified_structure_graph.get(reverse_start, ()):
        reverse_end = int(reverse["end_offset"])
        if (
            reverse_end - reverse_start + 1 < 3
            or str(reverse.get("direction") or "") != opposite
            or any(
                row.get("is_sure") is False
                for row in domain[reverse_start : reverse_end + 1]
            )
        ):
            continue
        strict_successor = strict_confirmation_map.get(
            (reverse_start, reverse_end + 1)
        )
        if (
            strict_successor is None
            or (reverse_start, reverse_end + 1)
            not in delayed_reverse_eligible_edges
        ):
            continue
        witnesses.append((reverse, strict_successor))
    if not witnesses:
        return None
    reverse, strict_successor = min(
        witnesses,
        key=lambda value: (
            int(value[1]["confirmation_effective_seg_idx"]),
            int(value[0]["end_offset"]),
            int(value[0].get("segment_count") or 0),
        ),
    )
    reverse_end = int(reverse["end_offset"])
    strict_range = [
        int(value) for value in strict_successor["reverse_structure_range"]
    ]
    confirmation_seg_idx = int(
        strict_successor["confirmation_effective_seg_idx"]
    )
    return {
        "policy": "opposite_same_level_strict_successor_confirmed_reverse",
        "confirmation_channel": "delayed_strict_successor_confirmation",
        "completed_candidate_range": [
            int(domain[start]["idx"]), int(domain[end]["idx"]),
        ],
        "reverse_structure_range": [
            int(domain[reverse_start]["idx"]),
            int(domain[reverse_end]["idx"]),
        ],
        "reverse_structure_segment_count": reverse_end - reverse_start + 1,
        "reverse_structure_direction": opposite,
        "reverse_structure_terminal_is_directional_extreme": bool(
            _candidate_terminal_is_directional_p1_p2_extreme(domain, reverse)
        ),
        "source_atoms_all_confirmed": True,
        "reverse_structure_requires_own_completion": True,
        "reverse_structure_completion_channel": "immediate_strict_reverse",
        "reverse_structure_completion_witness": dict(strict_successor),
        "strict_successor_range": strict_range,
        "strict_successor_segment_count": int(
            strict_successor["reverse_structure_segment_count"]
        ),
        "strict_successor_direction": str(
            strict_successor["reverse_structure_direction"]
        ),
        "strict_successor_terminal_is_directional_extreme": True,
        "nested_confirmation_depth": 1,
        "confirmation_effective_seg_idx": confirmation_seg_idx,
        "evidence_confirmation_asof_seg_idx": confirmation_seg_idx,
    }


def _v34_legal_reverse_origin_break_confirmation_witness(
    domain: Sequence[Mapping[str, Any]],
    qualified_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
) -> dict[str, Any] | None:
    """Confirm ordinary A from a legal V28-exception B that breaks A's origin.

    This is deliberately a terminal confirmation channel, not a rooted proof.
    Callers must consult it only after the existing completion channels fail and
    must not place its witness in either rooted completion map.
    """
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    if (
        candidate.get("qualified_by_strict_successor") is True
        or any(row.get("is_sure") is False for row in domain[start : end + 1])
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
    ):
        return None
    direction = str(candidate.get("direction") or "")
    if direction not in {"up", "down"}:
        return None
    reverse_start = edge[1]
    opposite = "down" if direction == "up" else "up"
    origin_price = float(domain[start].get("p1", 0.0))
    witnesses: list[tuple[Mapping[str, Any], dict[str, Any], float]] = []
    for reverse in qualified_structure_graph.get(reverse_start, ()):
        reverse_end = int(reverse["end_offset"])
        if (
            str(reverse.get("direction") or "") != opposite
            or reverse.get("qualified_by_strict_successor") is True
            or any(
                row.get("is_sure") is False
                for row in domain[reverse_start : reverse_end + 1]
            )
            or _candidate_terminal_is_directional_p1_p2_extreme(domain, reverse)
        ):
            continue
        endpoint_exception = _post3_single_center_endpoint_exception_facts(
            domain,
            reverse,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
        )
        if not endpoint_exception.get("passed"):
            continue
        reverse_terminal_price = float(domain[reverse_end].get("p2", 0.0))
        origin_strictly_broken = bool(
            reverse_terminal_price < origin_price - EPSILON
            if direction == "up"
            else reverse_terminal_price > origin_price + EPSILON
        )
        if not origin_strictly_broken:
            continue
        witnesses.append((reverse, endpoint_exception, reverse_terminal_price))
    if not witnesses:
        return None
    reverse, endpoint_exception, reverse_terminal_price = min(
        witnesses,
        key=lambda value: (
            int(value[0]["end_offset"]),
            int(value[0].get("segment_count") or 0),
        ),
    )
    reverse_end = int(reverse["end_offset"])
    confirming_seg_idx = int(domain[reverse_end]["idx"])
    return {
        "policy": "confirmed_legal_reverse_origin_break",
        "confirmation_channel": "confirmed_legal_reverse_origin_break",
        "completed_candidate_range": [
            int(domain[start]["idx"]), int(domain[end]["idx"]),
        ],
        "completed_candidate_terminal_is_directional_extreme": True,
        "reverse_structure_range": [
            int(domain[reverse_start]["idx"]), confirming_seg_idx,
        ],
        "reverse_structure_segment_count": reverse_end - reverse_start + 1,
        "reverse_structure_direction": opposite,
        "reverse_structure_terminal_is_directional_extreme": False,
        "reverse_structure_requires_own_completion": False,
        "reverse_structure_endpoint_admission_channel": (
            "post3_single_center_endpoint_exception"
        ),
        "reverse_structure_endpoint_exception": {
            key: value
            for key, value in endpoint_exception.items()
            if key != "_selected_role_payload"
        },
        "source_atoms_all_confirmed": True,
        "origin_break_evidence": {
            "comparison": "strict",
            "completed_direction": direction,
            "completed_origin_seg_idx": int(domain[start]["idx"]),
            "completed_origin_price": origin_price,
            "reverse_terminal_seg_idx": confirming_seg_idx,
            "reverse_terminal_price": reverse_terminal_price,
            "origin_strictly_broken": True,
        },
        "confirmation_effective_seg_idx": confirming_seg_idx,
        "evidence_confirmation_asof_seg_idx": confirming_seg_idx,
    }


def _v38_terminal_pending_reverse_confirmation_witness(
    domain: Sequence[Mapping[str, Any]],
    strict_candidate_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    raw_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    physical_end_offset: int,
    terminal_pending_allowed: Callable[[int], bool],
    strict_edges: frozenset[tuple[int, int]] | None = None,
) -> dict[str, Any] | None:
    """Confirm strict A from one hard-clean terminal forming reverse B.

    This is terminal-only and non-recursive.  B's maximum odd raw structure
    frontier must exist, while the complete physical suffix independently
    passes every pending hard gate.  B need not end at its directional extreme.
    """
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    if strict_edges is None:
        strict_edges = frozenset(
            (int(strict_start), int(strict_candidate["end_offset"]) + 1)
            for strict_start, options in strict_candidate_graph.items()
            for strict_candidate in options
        )
    if (
        edge not in strict_edges
        or candidate.get("qualified_by_strict_successor") is True
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is False for row in domain[start : end + 1])
    ):
        return None
    reverse_start = end + 1
    if reverse_start >= len(domain) or physical_end_offset != len(domain) - 1:
        return None
    physical_count = physical_end_offset - reverse_start + 1
    if physical_count < 3:
        return None
    frontier_end = (
        physical_end_offset if physical_count % 2 else physical_end_offset - 1
    )
    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up" if direction == "down" else ""
    if not opposite:
        return None
    raw_frontiers = [
        reverse
        for reverse in raw_structure_graph.get(reverse_start, ())
        if int(reverse["end_offset"]) == frontier_end
        and str(reverse.get("direction") or "") == opposite
        and frontier_end - reverse_start + 1 >= 3
        and (frontier_end - reverse_start + 1) % 2 == 1
    ]
    if (
        len(raw_frontiers) != 1
        or any(
            row.get("is_sure") is False
            for row in domain[reverse_start : physical_end_offset + 1]
        )
        or not terminal_pending_allowed(reverse_start)
    ):
        return None
    reverse = raw_frontiers[0]
    if not _candidate_start_is_directional_p1_p2_extreme(
        domain,
        {
            "start_offset": reverse_start,
            "end_offset": physical_end_offset,
            "direction": opposite,
        },
    ):
        return None
    confirming_seg_idx = int(domain[physical_end_offset]["idx"])
    return {
        "policy": "terminal_pending_reverse_no_extreme",
        "confirmation_channel": "terminal_pending_reverse_no_extreme",
        "completed_candidate_range": [
            int(domain[start]["idx"]), int(domain[end]["idx"]),
        ],
        "completed_candidate_terminal_is_directional_extreme": True,
        "reverse_structure_range": [
            int(domain[reverse_start]["idx"]), int(domain[frontier_end]["idx"]),
        ],
        "reverse_structure_segment_count": frontier_end - reverse_start + 1,
        "reverse_structure_direction": opposite,
        "reverse_structure_terminal_is_directional_extreme": bool(
            _candidate_terminal_is_directional_p1_p2_extreme(domain, reverse)
        ),
        "reverse_physical_tail_range": [
            int(domain[reverse_start]["idx"]), confirming_seg_idx,
        ],
        "reverse_physical_tail_segment_count": physical_count,
        "reverse_physical_tail_hard_gates_passed": True,
        "reverse_terminal_extreme_required": False,
        "reverse_structure_requires_own_completion": False,
        "source_atoms_all_confirmed": True,
        "terminal_only_non_recursive": True,
        "eligible_for_rooted_completion": False,
        "confirmation_effective_seg_idx": confirming_seg_idx,
        "evidence_confirmation_asof_seg_idx": confirming_seg_idx,
    }


def _v48_terminal_short_reverse_origin_break_witness(
    domain: Sequence[Mapping[str, Any]],
    strict_candidate_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    physical_end_offset: int,
    terminal_pending_allowed: Callable[[int], bool],
    strict_edges: frozenset[tuple[int, int]] | None = None,
) -> dict[str, Any] | None:
    """Confirm strict A when a one/two-atom terminal reverse B breaks A's origin.

    The complete known B tail must pass the existing pending hard gates.  This
    witness is terminal-only: B stays pending and never becomes a rooted proof.
    """
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    if strict_edges is None:
        strict_edges = frozenset(
            (int(strict_start), int(strict_candidate["end_offset"]) + 1)
            for strict_start, options in strict_candidate_graph.items()
            for strict_candidate in options
        )
    if (
        edge not in strict_edges
        or candidate.get("qualified_by_strict_successor") is True
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is False for row in domain[start : end + 1])
    ):
        return None
    reverse_start = end + 1
    if (
        reverse_start >= len(domain)
        or physical_end_offset != len(domain) - 1
        or physical_end_offset < reverse_start
    ):
        return None
    physical_count = physical_end_offset - reverse_start + 1
    if physical_count not in {1, 2}:
        return None
    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up" if direction == "down" else ""
    physical_tail = domain[reverse_start : physical_end_offset + 1]
    if (
        not opposite
        or str(physical_tail[0].get("direction") or "") != opposite
        or any(row.get("is_sure") is False for row in physical_tail)
        or any(
            str(left.get("direction") or "")
            == str(right.get("direction") or "")
            for left, right in zip(physical_tail, physical_tail[1:])
        )
        or not terminal_pending_allowed(reverse_start)
        or not _candidate_start_is_directional_p1_p2_extreme(
            domain,
            {
                "start_offset": reverse_start,
                "end_offset": physical_end_offset,
                "direction": opposite,
            },
        )
    ):
        return None
    origin_price = float(domain[start].get("p1", 0.0))
    final_price = float(domain[physical_end_offset].get("p2", 0.0))
    final_breaks_origin = bool(
        final_price < origin_price - EPSILON
        if direction == "up"
        else final_price > origin_price + EPSILON
    )
    if not final_breaks_origin:
        return None
    confirming_position = next(
        (
            position
            for position in range(reverse_start, physical_end_offset + 1)
            if (
                float(domain[position].get("p2", 0.0)) < origin_price - EPSILON
                if direction == "up"
                else float(domain[position].get("p2", 0.0)) > origin_price + EPSILON
            )
        ),
        None,
    )
    if confirming_position is None:
        return None
    confirming_seg_idx = int(domain[confirming_position]["idx"])
    return {
        "policy": "terminal_short_reverse_origin_break",
        "confirmation_channel": "terminal_short_reverse_origin_break",
        "completed_candidate_range": [
            int(domain[start]["idx"]), int(domain[end]["idx"]),
        ],
        "completed_candidate_terminal_is_directional_extreme": True,
        "reverse_structure_range": [
            int(domain[reverse_start]["idx"]),
            int(domain[physical_end_offset]["idx"]),
        ],
        "reverse_structure_segment_count": physical_count,
        "reverse_structure_direction": opposite,
        "reverse_structure_terminal_is_directional_extreme": bool(
            _candidate_terminal_is_directional_p1_p2_extreme(
                domain,
                {
                    "start_offset": reverse_start,
                    "end_offset": physical_end_offset,
                    "direction": opposite,
                },
            )
        ),
        "reverse_physical_tail_range": [
            int(domain[reverse_start]["idx"]),
            int(domain[physical_end_offset]["idx"]),
        ],
        "reverse_physical_tail_segment_count": physical_count,
        "reverse_physical_tail_hard_gates_passed": True,
        "reverse_terminal_extreme_required": False,
        "reverse_structure_requires_own_completion": False,
        "source_atoms_all_confirmed": True,
        "terminal_only_non_recursive": True,
        "eligible_for_rooted_completion": False,
        "origin_break_evidence": {
            "comparison": "strict",
            "completed_direction": direction,
            "completed_origin_seg_idx": int(domain[start]["idx"]),
            "completed_origin_price": origin_price,
            "reverse_terminal_seg_idx": int(domain[physical_end_offset]["idx"]),
            "reverse_terminal_price": final_price,
            "origin_strictly_broken": True,
        },
        "confirmation_effective_seg_idx": confirming_seg_idx,
        "evidence_confirmation_asof_seg_idx": confirming_seg_idx,
    }


def _v40_terminal_reverse_third_bsp_confirmation_witness(
    domain: Sequence[Mapping[str, Any]],
    strict_candidate_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    physical_end_offset: int,
    terminal_pending_allowed: Callable[[int], bool],
    third_bsp_context: L0ThirdBspContext | None,
    strict_edges: frozenset[tuple[int, int]] | None = None,
    confirmation_upper_bound: int | None = None,
    domain_position_by_idx: Mapping[int, int] | None = None,
) -> dict[str, Any] | None:
    """Confirm strict A from its adjacent reverse third-BSP forming tail.

    This is a terminal-only, non-recursive completion channel.  Unlike the
    older raw-structure witness, the forming reverse suffix has no minimum
    segment count: the independently reconstructed third-BSP event confirms A,
    while every existing pending hard gate still applies to the whole known
    physical suffix.  The event and all structural facts come from one joint
    role interpretation; facts from different interpretations are never mixed.
    """
    if third_bsp_context is None:
        return None
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    if strict_edges is None:
        strict_edges = frozenset(
            (int(strict_start), int(strict_candidate["end_offset"]) + 1)
            for strict_start, options in strict_candidate_graph.items()
            for strict_candidate in options
        )
    if (
        edge not in strict_edges
        or candidate.get("qualified_by_strict_successor") is True
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is False for row in domain[start : end + 1])
    ):
        return None
    reverse_start = end + 1
    if (
        reverse_start >= len(domain)
        or physical_end_offset != len(domain) - 1
        or physical_end_offset < reverse_start
    ):
        return None
    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up" if direction == "down" else ""
    physical_tail = domain[reverse_start : physical_end_offset + 1]
    if (
        not opposite
        or str(physical_tail[0].get("direction") or "") != opposite
        or any(row.get("is_sure") is False for row in physical_tail)
        or any(
            str(left.get("direction") or "")
            == str(right.get("direction") or "")
            for left, right in zip(physical_tail, physical_tail[1:])
        )
    ):
        return None

    evidence_rows = domain[start : physical_end_offset + 1]
    cut_idx = int(domain[end]["idx"])
    leave_idx = int(domain[reverse_start]["idx"])
    physical_end_idx = int(domain[physical_end_offset]["idx"])
    selected: tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]] | None = None
    # Role evidence is frozen at the earliest complete odd frontier containing
    # the real confirmation.  Later pending atoms may not retroactively supply
    # center membership or a different role interpretation for this event.
    minimum_event_frontier = max(5, end - start + 3)
    frontier_sizes: Sequence[int] = range(
        minimum_event_frontier, len(evidence_rows) + 1, 2
    )
    if domain_position_by_idx is None:
        domain_position_by_idx = {
            int(row["idx"]): position for position, row in enumerate(domain)
        }
    if (
        type(third_bsp_context) is L0ThirdBspContext
        and len(domain_position_by_idx) == len(domain)
        and len(third_bsp_context.position_by_idx)
        == len(third_bsp_context.rows)
    ):
        # Native _first_event consumes a pending leave at every source row, so
        # only the immediately following real source row can confirm it.
        context_leave_position = third_bsp_context.position_by_idx.get(leave_idx)
        domain_leave_position = domain_position_by_idx.get(leave_idx)
        if (
            context_leave_position is not None
            and domain_leave_position == reverse_start
            and 0 <= int(context_leave_position) < len(third_bsp_context.rows) - 1
            and domain[reverse_start]
            == third_bsp_context.rows[int(context_leave_position)]
        ):
            context_confirm_position = int(context_leave_position) + 1
            context_confirm_row = third_bsp_context.rows[context_confirm_position]
            context_confirm_idx = int(context_confirm_row["idx"])
            domain_confirm_position = domain_position_by_idx.get(
                context_confirm_idx
            )
            if (
                third_bsp_context.position_by_idx.get(context_confirm_idx)
                == context_confirm_position
                and domain_confirm_position == reverse_start + 1
                and domain[int(domain_confirm_position)] == context_confirm_row
            ):
                exact_frontier_size = int(domain_confirm_position) - start + 1
                frontier_sizes = (
                    (exact_frontier_size,)
                    if exact_frontier_size >= minimum_event_frontier
                    and exact_frontier_size <= len(evidence_rows)
                    and (
                        exact_frontier_size - minimum_event_frontier
                    ) % 2 == 0
                    and (
                        confirmation_upper_bound is None
                        or int(evidence_rows[exact_frontier_size - 1]["idx"])
                        < int(confirmation_upper_bound)
                    )
                    else ()
                )
    for frontier_size in frontier_sizes:
        if (
            confirmation_upper_bound is not None
            and int(evidence_rows[frontier_size - 1]["idx"])
            >= int(confirmation_upper_bound)
        ):
            break
        role_rows = evidence_rows[:frontier_size]
        role_payload = third_bsp_context.select_role_interpretation(
            role_rows,
            apply_bsp_gate=False,
            preserve_non_extreme_front_members=True,
        )
        role_selection = role_payload.get("candidate_selection") or {}
        if (
            not bool(role_payload.get("valid"))
            or bool(role_payload.get("protected_structure_violations"))
            or role_selection.get("selected_interpretation_hard_clean") is False
        ):
            continue
        role_end_idx = int(role_rows[-1]["idx"])
        events = third_bsp_context.events_for_role_payload(
            candidate_rows=role_rows,
            role_payload=role_payload,
        )
        known_reverse_events = [
            dict(event)
            for event in events
            if event.get("requires_split") is True
            and str(event.get("relation_to_walk") or "") == "reverse"
            and str(event.get("walk_direction") or "") == direction
            and str(event.get("direction") or "") == opposite
            and int(event.get("confirm_global_idx") or -1) <= role_end_idx
        ]
        # A later matching event cannot hide an earlier boundary required by
        # this same role.  The BSP leave must be strictly adjacent to the cut,
        # never already inside A.
        if any(
            int(event.get("leave_global_idx") or -1) <= cut_idx
            or int(event.get("cut_extreme_global_idx") or -1) < cut_idx
            for event in known_reverse_events
        ):
            continue
        matching = [
            dict(event)
            for event in known_reverse_events
            if int(event.get("cut_extreme_global_idx") or -1) == cut_idx
            and int(event.get("leave_global_idx") or -1) == leave_idx
            and leave_idx < int(event.get("confirm_global_idx") or -1)
            and int(event.get("confirm_global_idx") or -1) == role_end_idx
        ]
        if len(matching) != 1:
            continue
        returns = third_bsp_context.return_events_for_role_payload(
            candidate_rows=role_rows,
            role_payload=role_payload,
        )
        if returns:
            continue
        selected = ([dict(row) for row in role_rows], role_payload, matching[0])
        break
    if selected is None:
        return None
    if not _candidate_start_is_directional_p1_p2_extreme(
        domain,
        {
            "start_offset": reverse_start,
            "end_offset": physical_end_offset,
            "direction": opposite,
        },
    ):
        return None
    if not terminal_pending_allowed(reverse_start):
        return None
    role_rows, role_payload, event = selected
    confirming_seg_idx = int(event["confirm_global_idx"])
    return {
        "policy": "terminal_reverse_third_bsp_pending",
        "confirmation_channel": "terminal_reverse_third_bsp_pending",
        "completed_candidate_range": [
            int(domain[start]["idx"]), cut_idx,
        ],
        "completed_candidate_terminal_is_directional_extreme": True,
        "reverse_physical_tail_range": [leave_idx, physical_end_idx],
        "reverse_physical_tail_segment_count": len(physical_tail),
        "reverse_physical_tail_direction": opposite,
        "reverse_physical_tail_hard_gates_passed": True,
        "reverse_structure_requires_own_completion": False,
        "reverse_pending_minimum_segment_count": None,
        "source_atoms_all_confirmed": True,
        "terminal_only_non_recursive": True,
        "eligible_for_rooted_completion": False,
        "third_bsp_event": event,
        "third_bsp_role_frontier_range": [
            int(role_rows[0]["idx"]), int(role_rows[-1]["idx"]),
        ],
        "same_role_witness": role_payload,
        "third_bsp_return_events": [],
        "confirmation_effective_seg_idx": confirming_seg_idx,
        "evidence_confirmation_asof_seg_idx": confirming_seg_idx,
    }


def _v43_reverse_third_bsp_confirmation_witness(
    domain: Sequence[Mapping[str, Any]],
    strict_candidate_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    strict_edges: frozenset[tuple[int, int]] | None = None,
    domain_position_by_idx: Mapping[int, int] | None = None,
    confirmation_upper_bound: int | None = None,
) -> dict[str, Any] | None:
    """Confirm strict A at its earliest independently legal reverse third BSP.

    The witness is reconstructed only from source known through the event's
    confirmation frontier.  It is completion evidence, never a natural-Q0
    root or recursive qualification source.  A later role interpretation
    therefore cannot retroactively create an earlier confirmation.
    """
    if third_bsp_context is None:
        return None
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    if strict_edges is None:
        strict_edges = frozenset(
            (int(strict_start), int(strict_candidate["end_offset"]) + 1)
            for strict_start, options in strict_candidate_graph.items()
            for strict_candidate in options
        )
    if (
        edge not in strict_edges
        or candidate.get("qualified_by_strict_successor") is True
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is False for row in domain[start : end + 1])
    ):
        return None
    reverse_start = end + 1
    if reverse_start >= len(domain):
        return None
    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up" if direction == "down" else ""
    if (
        not opposite
        or str(domain[reverse_start].get("direction") or "") != opposite
    ):
        return None

    evidence_rows = domain[start:]
    cut_idx = int(domain[end]["idx"])
    minimum_event_frontier = max(5, end - start + 3)
    if domain_position_by_idx is None:
        domain_position_by_idx = {
            int(row["idx"]): position for position, row in enumerate(domain)
        }
    # ``build_candidates`` already reconstructs BSP events from this exact
    # legal candidate role against confirmed source.  Use their confirmation
    # positions only as an over-cheap frontier index; every selected frontier
    # is still independently rebuilt and hard-gated below.
    possible_confirm_indices = sorted({
        int(event.get("confirm_global_idx") or -1)
        for event in candidate.get("third_bsp_events") or []
        if event.get("requires_split") is True
        and str(event.get("relation_to_walk") or "") == "reverse"
        and str(event.get("walk_direction") or "") == direction
        and str(event.get("direction") or "") == opposite
        and int(event.get("cut_extreme_global_idx") or -1) == cut_idx
        and cut_idx < int(event.get("leave_global_idx") or -1)
        and int(event.get("leave_global_idx") or -1)
        < int(event.get("confirm_global_idx") or -1)
        and int(event.get("confirm_global_idx") or -1)
        in domain_position_by_idx
        and (
            confirmation_upper_bound is None
            or int(event.get("confirm_global_idx") or -1)
            < int(confirmation_upper_bound)
        )
    })
    frontier_sizes = sorted({
        int(domain_position_by_idx[confirm_idx]) - start + 1
        for confirm_idx in possible_confirm_indices
        if int(domain_position_by_idx[confirm_idx]) - start + 1
        >= minimum_event_frontier
        and (int(domain_position_by_idx[confirm_idx]) - start + 1) % 2 == 1
    })
    for frontier_size in frontier_sizes:
        role_rows = evidence_rows[:frontier_size]
        if any(row.get("is_sure") is False for row in role_rows):
            continue
        role_payload = third_bsp_context.select_role_interpretation(
            role_rows,
            apply_bsp_gate=False,
            preserve_non_extreme_front_members=True,
        )
        role_selection = role_payload.get("candidate_selection") or {}
        if (
            not bool(role_payload.get("valid"))
            or bool(role_payload.get("protected_structure_violations"))
            or role_selection.get("selected_interpretation_hard_clean") is False
        ):
            continue
        role_end_idx = int(role_rows[-1]["idx"])
        events = third_bsp_context.events_for_role_payload(
            candidate_rows=role_rows,
            role_payload=role_payload,
        )
        known_reverse_events = [
            dict(event)
            for event in events
            if event.get("requires_split") is True
            and str(event.get("relation_to_walk") or "") == "reverse"
            and str(event.get("walk_direction") or "") == direction
            and str(event.get("direction") or "") == opposite
            and int(event.get("confirm_global_idx") or -1) <= role_end_idx
        ]
        # A role with a pre-cut reverse boundary cannot be repurposed to
        # manufacture a later confirmation for this candidate.
        if any(
            int(event.get("leave_global_idx") or -1) <= cut_idx
            or int(event.get("cut_extreme_global_idx") or -1) < cut_idx
            for event in known_reverse_events
        ):
            continue
        matching = [
            dict(event)
            for event in known_reverse_events
            if int(event.get("cut_extreme_global_idx") or -1) == cut_idx
            and cut_idx < int(event.get("leave_global_idx") or -1)
            and int(event.get("leave_global_idx") or -1)
            < int(event.get("confirm_global_idx") or -1)
            and int(event.get("confirm_global_idx") or -1) == role_end_idx
        ]
        if len(matching) != 1:
            continue
        returns = third_bsp_context.return_events_for_role_payload(
            candidate_rows=role_rows,
            role_payload=role_payload,
        )
        if returns:
            continue
        event = matching[0]
        confirming_seg_idx = int(event["confirm_global_idx"])
        return {
            "policy": "earliest_reverse_third_bsp_completion",
            "confirmation_channel": "reverse_third_bsp_completion",
            "completed_candidate_range": [
                int(domain[start]["idx"]), cut_idx,
            ],
            "completed_candidate_terminal_is_directional_extreme": True,
            "reverse_structure_range": [
                int(domain[reverse_start]["idx"]), confirming_seg_idx,
            ],
            "reverse_structure_segment_count": (
                len(role_rows) - (end - start + 1)
            ),
            "reverse_structure_direction": opposite,
            "reverse_structure_requires_own_completion": False,
            "source_atoms_all_confirmed": True,
            "terminal_only_non_recursive": False,
            "eligible_for_rooted_completion": False,
            "third_bsp_event": event,
            "third_bsp_role_frontier_range": [
                int(role_rows[0]["idx"]), int(role_rows[-1]["idx"]),
            ],
            "same_role_witness": role_payload,
            "third_bsp_return_events": [],
            "confirmation_effective_seg_idx": confirming_seg_idx,
            "evidence_confirmation_asof_seg_idx": confirming_seg_idx,
        }
    return None


def _v45_confirmed_return_tail_hard_gates_pass(
    tail_rows: Sequence[Mapping[str, Any]],
    *,
    third_bsp_context: L0ThirdBspContext,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None,
) -> bool:
    """Apply the existing forming-tail gates through the return frontier."""
    bounded_context = L0ThirdBspContext(
        tail_rows,
        protect_origin_prefix=third_bsp_context.protect_origin_prefix,
    )
    if (
        not tail_rows
        or any(row.get("is_sure") is False for row in tail_rows)
        or any(
            str(left.get("direction") or "")
            == str(right.get("direction") or "")
            for left, right in zip(tail_rows, tail_rows[1:])
        )
        or not _candidate_start_is_directional_p1_p2_extreme(
            tail_rows,
            {
                "start_offset": 0,
                "end_offset": len(tail_rows) - 1,
                "direction": str(tail_rows[0].get("direction") or ""),
            },
        )
    ):
        return False
    if recompute_v27_reverse_origin_witness(
        tail_rows,
        third_bsp_context=bounded_context,
        endpoint_policy="legacy_compatible",
        include_break_at_end=True,
    ) is not None:
        return False
    if V9OpenRolePrefixIndex(
        tail_rows,
        preserve_non_extreme_front_members=True,
    ).witness() is not None:
        return False
    if stable_terminal_unabsorbable_ddgg_witness(tail_rows) is not None:
        return False
    if len(tail_rows) >= 5 and len(tail_rows) % 2:
        if not V9NineRoleFeasibilityIndex(
            tail_rows
        ).has_nine_clean_role_interpretation(0, len(tail_rows) - 1):
            return False
        from .l0_movement_classifier import (
            _detect_complete_walk_internal_centers_v2,
            _l0_v2_hard_structure_violations,
        )

        role_payload = _detect_complete_walk_internal_centers_v2(
            tail_rows,
            policy="ver9",
            preserve_non_extreme_front_members=True,
        )
        if role_payload.get("valid") and _l0_v2_hard_structure_violations(
            {"segment_indices": [int(row["idx"]) for row in tail_rows]},
            segment_by_idx=(
                segment_by_idx
                if segment_by_idx is not None
                else {int(row["idx"]): row for row in tail_rows}
            ),
            policy="ver9",
            role_payload=role_payload,
        ):
            return False
    return bool(
        _forming_tail_third_bsp_facts(
            tail_rows,
            third_bsp_context=bounded_context,
            preserve_non_extreme_front_members=True,
        )["passed"]
    )


def _v45_same_direction_third_bsp_return_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    strict_candidate_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    strict_edges: frozenset[tuple[int, int]] | None = None,
    domain_position_by_idx: Mapping[int, int] | None = None,
    confirmation_upper_bound: int | None = None,
) -> dict[str, Any] | None:
    """Confirm one legal prefix at the first same-role third-BSP return."""
    if third_bsp_context is None:
        return None
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    if strict_edges is None:
        strict_edges = frozenset(
            (int(strict_start), int(strict_candidate["end_offset"]) + 1)
            for strict_start, options in strict_candidate_graph.items()
            for strict_candidate in options
        )
    if (
        edge not in strict_edges
        or candidate.get("qualified_by_strict_successor") is True
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is False for row in domain[start : end + 1])
    ):
        return None
    return_start = end + 1
    if return_start >= len(domain):
        return None
    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up" if direction == "down" else ""
    if (
        not opposite
        or str(domain[return_start].get("direction") or "") != opposite
    ):
        return None

    prefix_rows = domain[start : end + 1]
    role_payload = third_bsp_context.select_role_interpretation(
        prefix_rows,
        apply_bsp_gate=True,
        preserve_non_extreme_front_members=True,
    )
    role_selection = role_payload.get("candidate_selection") or {}
    if (
        not bool(role_payload.get("valid"))
        or bool(role_payload.get("protected_structure_violations"))
        or role_selection.get("selected_interpretation_hard_clean") is False
    ):
        return None
    if domain_position_by_idx is None:
        domain_position_by_idx = {
            int(row["idx"]): position for position, row in enumerate(domain)
        }
    cut_idx = int(domain[end]["idx"])
    cut_price = float(domain[end]["p2"])
    events = third_bsp_context.same_direction_return_completion_events(
        candidate_rows=prefix_rows,
        role_payload=role_payload,
    )
    for event in events:
        return_idx = int(event.get("return_global_idx") or -1)
        return_position = domain_position_by_idx.get(return_idx)
        if (
            return_position is None
            or int(return_position) < return_start
            or int(event.get("cut_extreme_global_idx") or -1) != cut_idx
            or abs(float(event.get("cut_extreme_price") or 0.0) - cut_price)
            > EPSILON
            or (
                confirmation_upper_bound is not None
                and return_idx >= int(confirmation_upper_bound)
            )
        ):
            continue
        return_tail = domain[return_start : int(return_position) + 1]
        if (
            str(event.get("walk_direction") or "") != direction
            or str(event.get("return_direction") or "") != opposite
            or not _v45_confirmed_return_tail_hard_gates_pass(
                return_tail,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
            )
        ):
            continue
        return {
            "policy": "same_direction_third_bsp_confirmed_return",
            "confirmation_channel": "same_direction_third_bsp_return_completion",
            "completed_candidate_range": [int(domain[start]["idx"]), cut_idx],
            "completed_candidate_terminal_is_directional_extreme": True,
            "cut_extreme_global_idx": cut_idx,
            "cut_extreme_price": cut_price,
            "cut_extreme_basis": "directional_segment_end_vertex_p2_before_return",
            "reverse_structure_range": [
                int(domain[return_start]["idx"]), return_idx,
            ],
            "reverse_structure_segment_count": int(return_position) - return_start + 1,
            "reverse_structure_direction": opposite,
            "reverse_structure_requires_own_completion": False,
            "reverse_structure_hard_gates_passed": True,
            "source_atoms_all_confirmed": True,
            "terminal_only_non_recursive": False,
            "eligible_for_rooted_completion": False,
            "qualified_by_strict_successor": False,
            "third_bsp_event": dict(event["third_bsp_event"]),
            "third_bsp_confirmed_return": dict(event),
            "same_role_witness": role_payload,
            "return_global_idx": return_idx,
            "confirmation_effective_seg_idx": return_idx,
            "evidence_confirmation_asof_seg_idx": return_idx,
        }
    return None


def _v47_origin_prefix_member_overlap_reference(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None,
    domain_position_by_idx: Mapping[int, int],
) -> dict[str, Any] | None:
    """Build the V47 evidence carried by one native strict suffix."""
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    if (
        candidate.get("qualified_by_strict_successor") is True
        or end - start + 1 < 5
        or not _candidate_start_is_directional_p1_p2_extreme(domain, candidate)
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is False for row in domain[start : end + 1])
    ):
        return None
    inner_rows = domain[start : end + 1]
    # Most native strict edges have no fixed-prefix event or no later member
    # overlap.  Rebuild that cheap cached geometry before invoking the full
    # role parser, which keeps historical L0 classification bounded.
    events = third_bsp_context.origin_prefix_member_overlap_completion_events(
        candidate_rows=inner_rows,
    )
    if len(events) != 1:
        return None
    event = dict(events[0])
    return_idx = int(event.get("return_global_idx") or -1)
    return_position = domain_position_by_idx.get(return_idx)
    cut_idx = int(domain[end]["idx"])
    cut_price = float(domain[end]["p2"])
    if (
        return_position is None
        or int(return_position) <= end
        or int(event.get("cut_extreme_global_idx") or -1) != cut_idx
        or abs(float(event.get("cut_extreme_price") or 0.0) - cut_price)
        > EPSILON
    ):
        return None
    role_payload = third_bsp_context.select_role_interpretation(
        inner_rows,
        apply_bsp_gate=True,
        preserve_non_extreme_front_members=True,
    )
    role_selection = role_payload.get("candidate_selection") or {}
    if (
        not bool(role_payload.get("valid"))
        or bool(role_payload.get("protected_structure_violations"))
        or role_selection.get("selected_interpretation_hard_clean") is False
    ):
        return None
    return_tail = domain[end + 1 : int(return_position) + 1]
    if not _v45_confirmed_return_tail_hard_gates_pass(
        return_tail,
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
    ):
        return None
    event.update({
        "inner_candidate_range": [
            int(domain[start]["idx"]), cut_idx,
        ],
        "inner_candidate_direction": str(candidate.get("direction") or ""),
        "inner_candidate_start_is_directional_extreme": True,
        "inner_candidate_terminal_is_directional_extreme": True,
        "inner_candidate_source_atoms_all_confirmed": True,
        "inner_candidate_same_role_hard_clean": True,
        "inner_candidate_role_witness": role_payload,
        "return_tail_hard_gates_passed": True,
    })
    return event


def _v47_origin_prefix_member_overlap_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    reference_options_by_end_direction: Mapping[
        tuple[int, str], Sequence[Mapping[str, Any]]
    ],
    third_bsp_context: L0ThirdBspContext | None,
    strict_edges: frozenset[tuple[int, int]],
    confirmation_upper_bound: int | None,
) -> dict[str, Any] | None:
    """Confirm outer A from a hard-clean contained strict suffix reference."""
    if third_bsp_context is None:
        return None
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    direction = str(candidate.get("direction") or "")
    if (
        (start, end + 1) not in strict_edges
        or candidate.get("qualified_by_strict_successor") is True
        or not _candidate_start_is_directional_p1_p2_extreme(domain, candidate)
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is False for row in domain[start : end + 1])
    ):
        return None

    outer_rows = domain[start : end + 1]
    outer_role = third_bsp_context.select_role_interpretation(
        outer_rows,
        apply_bsp_gate=True,
        preserve_non_extreme_front_members=True,
    )
    outer_selection = outer_role.get("candidate_selection") or {}
    if (
        not bool(outer_role.get("valid"))
        or bool(outer_role.get("protected_structure_violations"))
        or outer_selection.get("selected_interpretation_hard_clean") is False
    ):
        return None
    outer_events = third_bsp_context.events_for_role_payload(
        candidate_rows=outer_rows,
        role_payload=outer_role,
    )
    if any(
        event.get("requires_split") is True
        and int(event.get("leave_global_idx") or -1) <= int(domain[end]["idx"])
        for event in outer_events
    ):
        return None

    options = sorted(
        (
            dict(option)
            for option in reference_options_by_end_direction.get(
                (end, direction), ()
            )
            if int(option.get("inner_start_offset", -1)) >= start
        ),
        key=lambda option: (
            int(option.get("return_global_idx") or -1),
            int(
                (option.get("third_bsp_event") or {}).get(
                    "confirm_global_idx"
                )
                or -1
            ),
            int(option.get("inner_start_offset") or -1),
        ),
    )
    for option in options:
        return_idx = int(option.get("return_global_idx") or -1)
        confirm_idx = int(
            (option.get("third_bsp_event") or {}).get("confirm_global_idx")
            or -1
        )
        inner_start = int(option["inner_start_offset"])
        if (
            return_idx <= int(domain[end]["idx"])
            or return_idx <= confirm_idx
            or (
                confirmation_upper_bound is not None
                and return_idx >= int(confirmation_upper_bound)
            )
            or any(
                event.get("requires_split") is True
                and int(event.get("leave_global_idx") or -1)
                < int(domain[inner_start]["idx"])
                for event in outer_events
            )
        ):
            continue
        cut_idx = int(domain[end]["idx"])
        cut_price = float(domain[end]["p2"])
        persisted_option = {
            key: value
            for key, value in option.items()
            if key not in {"inner_start_offset", "inner_end_offset"}
        }
        return {
            "policy": "origin_prefix_third_bsp_member_overlap",
            "confirmation_channel": (
                "origin_prefix_third_bsp_member_overlap_completion"
            ),
            "completed_candidate_range": [int(domain[start]["idx"]), cut_idx],
            "completed_candidate_direction": direction,
            "completed_candidate_terminal_is_directional_extreme": True,
            "cut_extreme_global_idx": cut_idx,
            "cut_extreme_price": cut_price,
            "cut_extreme_basis": (
                "directional_segment_end_vertex_p2_before_member_overlap"
            ),
            "reverse_structure_range": [int(domain[end + 1]["idx"]), return_idx],
            "reverse_structure_segment_count": (
                return_idx - int(domain[end + 1]["idx"]) + 1
            ),
            "reverse_structure_direction": (
                "down" if direction == "up" else "up"
            ),
            "reverse_structure_requires_own_completion": False,
            "reverse_structure_hard_gates_passed": True,
            "source_atoms_all_confirmed": True,
            "terminal_only_non_recursive": False,
            "eligible_for_rooted_completion": False,
            "qualified_by_strict_successor": False,
            "reference_is_formal_center": False,
            "contained_strict_suffix_reference": persisted_option,
            "outer_same_role_witness": outer_role,
            "return_global_idx": return_idx,
            "confirmation_effective_seg_idx": return_idx,
            "evidence_confirmation_asof_seg_idx": return_idx,
        }
    return None


def _v50_confirmed_reverse_prefix_facts(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    strict_edges: frozenset[tuple[int, int]],
) -> tuple[L0ThirdBspContext, dict[str, Any], Mapping[str, Any]] | None:
    """Rebuild native A and its first confirmed reverse atom as of that atom.

    This grants neither natural-Q0 nor soft-three qualification.  Future
    physical source is deliberately absent from the evidence context.
    """
    start, end = int(candidate["start_offset"]), int(candidate["end_offset"])
    if (
        (start, end + 1) not in strict_edges
        or candidate.get("qualified_by_strict_successor") is True
        or end + 1 >= len(domain)
        or not _candidate_start_is_directional_p1_p2_extreme(domain, candidate)
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is not True for row in domain[start:end + 2])
    ):
        return None
    reverse = domain[end + 1]
    opposite = "down" if candidate["direction"] == "up" else "up"
    if (
        str(reverse.get("direction") or "") != opposite
        or abs(float(reverse["p1"]) - float(domain[end]["p2"])) > EPSILON
    ):
        return None
    bounded = L0ThirdBspContext(domain[start:end + 2], protect_origin_prefix=True)
    prefix = domain[start:end + 1]
    role = bounded.select_role_interpretation(
        prefix, apply_bsp_gate=True, preserve_non_extreme_front_members=True,
    )
    selection = role.get("candidate_selection") or {}
    if (
        not role.get("valid")
        or role.get("protected_structure_violations")
        or selection.get("selected_interpretation_hard_clean") is False
    ):
        return None
    from .l0_movement_classifier import _l0_v2_hard_structure_violations
    failures = _l0_v2_hard_structure_violations(
        {"segment_indices": [int(r["idx"]) for r in prefix]},
        segment_by_idx={int(r["idx"]): r for r in prefix}, policy="ver9", role_payload=role,
    )
    if failures is None or failures:
        return None
    if not _v45_confirmed_return_tail_hard_gates_pass(
        [reverse], third_bsp_context=bounded, segment_by_idx={int(reverse["idx"]): reverse},
    ):
        return None
    return bounded, role, reverse


def _v50_confirmed_reverse_atom_origin_break_witness(
    domain: Sequence[Mapping[str, Any]], candidate: Mapping[str, Any], *,
    strict_edges: frozenset[tuple[int, int]],
) -> dict[str, Any] | None:
    start, end = int(candidate["start_offset"]), int(candidate["end_offset"])
    if end + 1 >= len(domain):
        return None
    reverse = domain[end + 1]
    origin, terminal = float(domain[start]["p1"]), float(reverse["p2"])
    up = candidate["direction"] == "up"
    if not (terminal < origin - EPSILON if up else terminal > origin + EPSILON):
        return None
    facts = _v50_confirmed_reverse_prefix_facts(domain, candidate, strict_edges=strict_edges)
    if facts is None:
        return None
    _bounded, role, reverse = facts
    confirm = int(reverse["idx"])
    return {
        "policy": "confirmed_reverse_atom_origin_break",
        "confirmation_channel": "confirmed_reverse_atom_origin_break",
        "completed_candidate_range": [int(domain[start]["idx"]), int(domain[end]["idx"])],
        "completed_candidate_terminal_is_directional_extreme": True,
        "reverse_structure_range": [confirm, confirm],
        "reverse_structure_segment_count": 1,
        "reverse_structure_direction": "down" if up else "up",
        "reverse_structure_requires_own_completion": False,
        "reverse_structure_hard_gates_passed": True,
        "source_atoms_all_confirmed": True,
        "terminal_only_non_recursive": False,
        "eligible_for_rooted_completion": False,
        "qualified_by_strict_successor": False,
        "same_role_witness": role,
        "origin_break_evidence": {
            "comparison": "strict", "completed_direction": candidate["direction"],
            "completed_origin_seg_idx": int(domain[start]["idx"]), "completed_origin_price": origin,
            "reverse_terminal_seg_idx": confirm, "reverse_terminal_price": terminal,
            "origin_strictly_broken": True,
        },
        "confirmation_effective_seg_idx": confirm,
        "evidence_confirmation_asof_seg_idx": confirm,
    }


def _v50_same_direction_third_bsp_member_contact_witness(
    domain: Sequence[Mapping[str, Any]], candidate: Mapping[str, Any], *,
    strict_edges: frozenset[tuple[int, int]],
) -> dict[str, Any] | None:
    start, end = int(candidate["start_offset"]), int(candidate["end_offset"])
    if end + 1 >= len(domain):
        return None
    confirm = int(domain[end + 1]["idx"])
    possible = [e for e in candidate.get("third_bsp_events") or [] if
        e.get("relation_to_walk") == "same_direction" and not e.get("origin_prefix_reference")
        and int(e.get("center_id", -1)) >= 0 and int(e.get("leave_global_idx", -1)) == int(domain[end]["idx"])
        and int(e.get("confirm_global_idx", -1)) == confirm]
    if not possible:
        return None
    facts = _v50_confirmed_reverse_prefix_facts(domain, candidate, strict_edges=strict_edges)
    if facts is None:
        return None
    bounded, role, reverse = facts
    rebuilt = bounded.events_for_role_payload(candidate_rows=domain[start:end + 1], role_payload=role)
    by_idx = {int(r["idx"]): r for r in domain[start:end + 1]}
    up = candidate["direction"] == "up"
    for event in rebuilt:
        if (
            event.get("relation_to_walk") != "same_direction"
            or event.get("origin_prefix_reference")
            or int(event.get("center_id", -1)) < 0
            or int(event.get("leave_global_idx", -1)) != int(domain[end]["idx"])
            or int(event.get("confirm_global_idx", -1)) != confirm
        ):
            continue
        member_ids = [int(x) for x in event.get("center_member_global_indices") or []]
        if not member_ids or any(x >= int(event["leave_global_idx"]) or x not in by_idx for x in member_ids):
            continue
        dd = min(float(by_idx[x]["low"]) for x in member_ids)
        gg = max(float(by_idx[x]["high"]) for x in member_ids)
        cut = float(domain[end]["p2"])
        if not (cut > gg + EPSILON if up else cut < dd - EPSILON):
            continue
        if float(reverse["low"]) > gg or float(reverse["high"]) < dd:
            continue
        return {
            "policy": "same_direction_third_bsp_member_contact",
            "confirmation_channel": "same_direction_third_bsp_member_contact",
            "completed_candidate_range": [int(domain[start]["idx"]), int(domain[end]["idx"])],
            "completed_candidate_terminal_is_directional_extreme": True,
            "cut_extreme_global_idx": int(domain[end]["idx"]), "cut_extreme_price": cut,
            "reverse_structure_range": [confirm, confirm], "reverse_structure_segment_count": 1,
            "reverse_structure_direction": "down" if up else "up",
            "reverse_structure_requires_own_completion": False, "reverse_structure_hard_gates_passed": True,
            "source_atoms_all_confirmed": True, "terminal_only_non_recursive": False,
            "eligible_for_rooted_completion": False, "qualified_by_strict_successor": False,
            "third_bsp_event": dict(event), "same_role_witness": role,
            "member_contact_evidence": {
                "center_member_global_indices": member_ids, "member_dd_at_bsp_confirmation": dd,
                "member_gg_at_bsp_confirmation": gg, "return_global_idx": confirm,
                "return_low": float(reverse["low"]), "return_high": float(reverse["high"]),
                "return_comparison": "closed_member_overlap_at_third_bsp_confirmation",
            },
            "confirmation_effective_seg_idx": confirm, "evidence_confirmation_asof_seg_idx": confirm,
        }
    return None


def _v27_completed_candidate_graph(
    domain: Sequence[Mapping[str, Any]],
    qualified_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    retained_complete_edges: frozenset[tuple[int, int]] = frozenset(),
    allow_strict_successor_confirmation: bool = True,
    delayed_reverse_eligible_edges: frozenset[tuple[int, int]] | None = None,
    strict_confirmation_graph: Mapping[
        int, Sequence[Mapping[str, Any]]
    ] | None = None,
    strict_successor_qualification_witnesses: Mapping[
        tuple[int, int], Mapping[str, Any]
    ] | None = None,
    allow_legal_reverse_origin_break_confirmation: bool = False,
    allow_reverse_third_bsp_completion: bool = False,
    allow_same_direction_third_bsp_return_completion: bool = False,
    allow_origin_prefix_member_overlap_completion: bool = False,
    allow_terminal_pending_reverse_confirmation: bool = False,
    raw_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]] | None = None,
    terminal_physical_end_offset: int | None = None,
    terminal_pending_allowed: Callable[[int], bool] | None = None,
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
    member_overlap_boundary_sink: dict[
        tuple[int, int], dict[str, Any]
    ] | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], dict[tuple[int, int], dict[str, Any]]]:
    completed: dict[int, list[dict[str, Any]]] = {}
    confirmations: dict[tuple[int, int], dict[str, Any]] = {}
    member_overlap_boundaries = (
        {}
        if member_overlap_boundary_sink is None
        else member_overlap_boundary_sink
    )
    member_overlap_boundaries.clear()
    strict_graph = (
        qualified_structure_graph
        if strict_confirmation_graph is None
        else strict_confirmation_graph
    )
    strict_edges = frozenset(
        (int(strict_start), int(strict_candidate["end_offset"]) + 1)
        for strict_start, options in strict_graph.items()
        for strict_candidate in options
    )
    domain_position_by_idx = {
        int(row["idx"]): position for position, row in enumerate(domain)
    }
    v47_reference_options_by_end_direction: dict[
        tuple[int, str], list[dict[str, Any]]
    ] = {}
    if (
        allow_origin_prefix_member_overlap_completion
        and third_bsp_context is not None
    ):
        # Each native strict suffix is reconstructed once.  Outer candidates
        # only query this same-end/direction cache, avoiding an O(N^3) nested
        # scan across historical candidates.
        for inner_start, inner_options in strict_graph.items():
            for inner_candidate in inner_options:
                inner_end = int(inner_candidate["end_offset"])
                reference = _v47_origin_prefix_member_overlap_reference(
                    domain,
                    inner_candidate,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    domain_position_by_idx=domain_position_by_idx,
                )
                if reference is None:
                    continue
                reference = dict(reference)
                reference["inner_start_offset"] = int(inner_start)
                reference["inner_end_offset"] = inner_end
                v47_reference_options_by_end_direction.setdefault(
                    (
                        inner_end,
                        str(inner_candidate.get("direction") or ""),
                    ),
                    [],
                ).append(reference)
        # Rebuild the irreversible V47 fact independently of completion-witness
        # selection.  A prior channel may confirm the same edge earlier, but it
        # cannot make the later observed member DD/GG overlap cease to exist.
        for outer_start, outer_options in qualified_structure_graph.items():
            for outer_candidate in outer_options:
                boundary_witness = (
                    _v47_origin_prefix_member_overlap_completion_witness(
                        domain,
                        outer_candidate,
                        reference_options_by_end_direction=(
                            v47_reference_options_by_end_direction
                        ),
                        third_bsp_context=third_bsp_context,
                        strict_edges=strict_edges,
                        confirmation_upper_bound=None,
                    )
                )
                if boundary_witness is None:
                    continue
                boundary_edge = (
                    int(outer_start),
                    int(outer_candidate["end_offset"]) + 1,
                )
                member_overlap_boundaries[boundary_edge] = dict(boundary_witness)

    immediate_confirmation_map: dict[tuple[int, int], dict[str, Any]] = {}
    rooted_completion_map: dict[tuple[int, int], dict[str, Any]] = {}
    legacy_strict_confirmation_map: dict[
        tuple[int, int], dict[str, Any]
    ] = {}
    # V32 deliberately does not trust a supplied witness map.  Production and
    # final audit both rebuild the chain from current candidates and source.
    _ = strict_successor_qualification_witnesses
    if delayed_reverse_eligible_edges is None:
        delayed_reverse_eligible_edges = frozenset(
            (int(start), int(candidate["end_offset"]) + 1)
            for start, options in qualified_structure_graph.items()
            for candidate in options
        )
    for start, options in qualified_structure_graph.items():
        for candidate in options:
            end = int(candidate["end_offset"]) + 1
            edge = (int(start), end)
            witness = _v27_reverse_structure_confirmation_witness(
                domain, qualified_structure_graph, candidate
            )
            if witness is not None:
                immediate_confirmation_map[edge] = dict(witness)
    ordered = sorted(
        (
            dict(candidate)
            for options in qualified_structure_graph.values()
            for candidate in options
        ),
        key=lambda candidate: (
            -int(candidate["start_offset"]),
            int(candidate["end_offset"]),
        ),
    )
    for candidate in ordered:
        start = int(candidate["start_offset"])
        end = int(candidate["end_offset"])
        edge = (start, end + 1)
        immediate_rooted_witness = _v32_rooted_immediate_confirmation_witness(
            domain, strict_graph, candidate
        )
        chain_rooted_witness = (
            _v32_completed_successor_chain_witness(
                domain, qualified_structure_graph, candidate,
                rooted_completion_map,
            )
            if allow_reverse_third_bsp_completion
            or immediate_rooted_witness is None
            else None
        )
        if allow_reverse_third_bsp_completion:
            rooted_options = [
                (priority, witness)
                for priority, witness in (
                    (RootedCompletionPriority.IMMEDIATE, immediate_rooted_witness),
                    (RootedCompletionPriority.SUCCESSOR_CHAIN, chain_rooted_witness),
                )
                if witness is not None
            ]
            witness = select_completion_witness(
                rooted_options,
                earliest_confirmation=True,
            )
        else:
            witness = immediate_rooted_witness or chain_rooted_witness
        if witness is None:
            continue
        if candidate.get("qualified_by_strict_successor") is True:
            witness = _v32_three_seg_qualification_witness(
                domain, candidate, witness
            )
        rooted_completion_map[edge] = dict(witness)
        if (
            immediate_rooted_witness is not None
            and immediate_rooted_witness.get("confirmation_channel")
            == "immediate_strict_reverse"
        ):
            legacy_strict_confirmation_map[edge] = dict(
                immediate_rooted_witness
            )
    for start, options in qualified_structure_graph.items():
        for candidate in options:
            end = int(candidate["end_offset"]) + 1
            edge = (int(start), end)
            if edge in retained_complete_edges:
                completed.setdefault(int(start), []).append(dict(candidate))
                continue
            rooted_witness = rooted_completion_map.get(edge)
            primary_witness = (
                rooted_witness
                if rooted_witness is not None
                and (
                    candidate.get("qualified_by_strict_successor") is True
                    or rooted_witness.get("confirmation_channel")
                    == "immediate_strict_reverse"
                )
                else immediate_confirmation_map.get(edge)
            )
            witness_options: list[tuple[int, dict[str, Any]]] = []
            if primary_witness is not None:
                witness_options.append((
                    CompletionPriority.PRIMARY, dict(primary_witness)
                ))
            if allow_strict_successor_confirmation:
                strict_successor_witness = _v29_strict_successor_confirmation_witness(
                    domain,
                    qualified_structure_graph,
                    candidate,
                    legacy_strict_confirmation_map,
                    delayed_reverse_eligible_edges,
                )
                if strict_successor_witness is not None:
                    witness_options.append((
                        CompletionPriority.DELAYED_STRICT_SUCCESSOR,
                        dict(strict_successor_witness),
                    ))
            if (
                allow_strict_successor_confirmation
                and rooted_witness is not None
            ):
                witness_options.append((
                    CompletionPriority.ROOTED_SUCCESSOR, dict(rooted_witness)
                ))
            if allow_legal_reverse_origin_break_confirmation:
                origin_break_witness = _v34_legal_reverse_origin_break_confirmation_witness(
                    domain,
                    qualified_structure_graph,
                    candidate,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=proof_cache,
                )
                if origin_break_witness is not None:
                    witness_options.append((
                        CompletionPriority.REVERSE_ORIGIN_BREAK,
                        dict(origin_break_witness),
                    ))
            if allow_reverse_third_bsp_completion:
                current_confirmation_upper_bound = completion_confirmation_upper_bound(
                    witness_options,
                    before_priority=CompletionPriority.DIRECT_REVERSE_THIRD_BSP,
                )
                reverse_bsp_witness = _v43_reverse_third_bsp_confirmation_witness(
                    domain,
                    strict_graph,
                    candidate,
                    third_bsp_context=third_bsp_context,
                    strict_edges=strict_edges,
                    domain_position_by_idx=domain_position_by_idx,
                    confirmation_upper_bound=current_confirmation_upper_bound,
                )
                if reverse_bsp_witness is not None:
                    witness_options.append((
                        CompletionPriority.DIRECT_REVERSE_THIRD_BSP,
                        dict(reverse_bsp_witness),
                    ))
            if allow_same_direction_third_bsp_return_completion:
                return_witness = (
                    _v45_same_direction_third_bsp_return_completion_witness(
                        domain,
                        strict_graph,
                        candidate,
                        third_bsp_context=third_bsp_context,
                        segment_by_idx=segment_by_idx,
                        strict_edges=strict_edges,
                        domain_position_by_idx=domain_position_by_idx,
                        confirmation_upper_bound=(
                            completion_confirmation_upper_bound(witness_options)
                        ),
                    )
                )
                if return_witness is not None:
                    witness_options.append((
                        CompletionPriority.SAME_DIRECTION_THIRD_BSP_RETURN,
                        dict(return_witness),
                    ))
            if allow_origin_prefix_member_overlap_completion:
                # The boundary was rebuilt before witness ordering and remains
                # available even if an older channel wins the displayed proof.
                member_overlap_witness = member_overlap_boundaries.get(edge)
                if member_overlap_witness is not None:
                    witness_options.append((
                        CompletionPriority.ORIGIN_PREFIX_MEMBER_OVERLAP,
                        dict(member_overlap_witness),
                    ))
            if (
                allow_terminal_pending_reverse_confirmation
                and raw_structure_graph is not None
                and terminal_physical_end_offset is not None
                and terminal_pending_allowed is not None
            ):
                if allow_reverse_third_bsp_completion:
                    current_best = (
                        min(
                            completion_option_key(
                                option, earliest_confirmation=True,
                            )
                            for option in witness_options
                        )
                        if witness_options else None
                    )
                    terminal_pending_key = (
                        int(domain[terminal_physical_end_offset]["idx"]),
                        int(CompletionPriority.TERMINAL_PENDING_REVERSE),
                    )
                    terminal_pending_witness = (
                        _v38_terminal_pending_reverse_confirmation_witness(
                            domain,
                            strict_graph,
                            raw_structure_graph,
                            candidate,
                            physical_end_offset=terminal_physical_end_offset,
                            terminal_pending_allowed=terminal_pending_allowed,
                            strict_edges=strict_edges,
                        )
                        if current_best is None
                        or terminal_pending_key < current_best
                        else None
                    )
                    if terminal_pending_witness is not None:
                        witness_options.append((
                            CompletionPriority.TERMINAL_PENDING_REVERSE,
                            dict(terminal_pending_witness),
                        ))
                    terminal_confirmation_upper_bound = (
                        completion_confirmation_upper_bound(witness_options)
                    )
                    terminal_bsp_witness = (
                        _v40_terminal_reverse_third_bsp_confirmation_witness(
                            domain,
                            strict_graph,
                            candidate,
                            physical_end_offset=terminal_physical_end_offset,
                            terminal_pending_allowed=terminal_pending_allowed,
                            third_bsp_context=third_bsp_context,
                            strict_edges=strict_edges,
                            confirmation_upper_bound=(
                                terminal_confirmation_upper_bound
                            ),
                            domain_position_by_idx=domain_position_by_idx,
                        )
                    )
                else:
                    # Preserve the pre-V43 fallback order and evaluation path.
                    terminal_pending_witness = _v38_terminal_pending_reverse_confirmation_witness(
                        domain,
                        strict_graph,
                        raw_structure_graph,
                        candidate,
                        physical_end_offset=terminal_physical_end_offset,
                        terminal_pending_allowed=terminal_pending_allowed,
                        strict_edges=strict_edges,
                    )
                    if terminal_pending_witness is not None:
                        witness_options.append((
                            CompletionPriority.TERMINAL_PENDING_REVERSE,
                            dict(terminal_pending_witness),
                        ))
                    terminal_bsp_witness = _v40_terminal_reverse_third_bsp_confirmation_witness(
                        domain,
                        strict_graph,
                        candidate,
                        physical_end_offset=terminal_physical_end_offset,
                        terminal_pending_allowed=terminal_pending_allowed,
                        third_bsp_context=third_bsp_context,
                        strict_edges=strict_edges,
                        domain_position_by_idx=domain_position_by_idx,
                    )
                if terminal_bsp_witness is not None:
                    witness_options.append((
                        CompletionPriority.TERMINAL_REVERSE_THIRD_BSP,
                        dict(terminal_bsp_witness),
                    ))
                if allow_legal_reverse_origin_break_confirmation:
                    terminal_short_origin_witness = (
                        _v48_terminal_short_reverse_origin_break_witness(
                            domain,
                            strict_graph,
                            candidate,
                            physical_end_offset=terminal_physical_end_offset,
                            terminal_pending_allowed=terminal_pending_allowed,
                            strict_edges=strict_edges,
                        )
                    )
                    if terminal_short_origin_witness is not None:
                        witness_options.append((
                            CompletionPriority.TERMINAL_SHORT_REVERSE_ORIGIN_BREAK,
                            dict(terminal_short_origin_witness),
                        ))
            if allow_legal_reverse_origin_break_confirmation:
                prefix_break = _v50_confirmed_reverse_atom_origin_break_witness(
                    domain, candidate, strict_edges=strict_edges,
                )
                if prefix_break is not None:
                    witness_options.append((
                        CompletionPriority.CONFIRMED_REVERSE_ATOM_ORIGIN_BREAK,
                        prefix_break,
                    ))
            if allow_origin_prefix_member_overlap_completion:
                member_contact = _v50_same_direction_third_bsp_member_contact_witness(
                    domain, candidate, strict_edges=strict_edges,
                )
                if member_contact is not None:
                    witness_options.append((
                        CompletionPriority.SAME_DIRECTION_THIRD_BSP_MEMBER_CONTACT,
                        member_contact,
                    ))
                    old_boundary = member_overlap_boundaries.get(edge)
                    if old_boundary is None or int(member_contact["confirmation_effective_seg_idx"]) < int(old_boundary["confirmation_effective_seg_idx"]):
                        member_overlap_boundaries[edge] = member_contact
            if not witness_options:
                continue
            witness = select_completion_witness(
                witness_options,
                earliest_confirmation=bool(
                    allow_reverse_third_bsp_completion
                    or allow_same_direction_third_bsp_return_completion
                    or allow_origin_prefix_member_overlap_completion
                ),
            )
            if witness is None:
                continue
            completed_candidate = dict(candidate)
            if witness.get("confirmation_channel") in {
                "terminal_pending_reverse_no_extreme",
                "terminal_reverse_third_bsp_pending",
                "terminal_short_reverse_origin_break",
            }:
                completed_candidate["terminal_pending_reverse_completion"] = True
            completed.setdefault(int(start), []).append(completed_candidate)
            confirmations[edge] = dict(witness)
    return completed, confirmations


def recompute_v27_reverse_origin_witness(
    candidate_rows: Sequence[Mapping[str, Any]], *,
    third_bsp_context: L0ThirdBspContext | None = None,
    endpoint_policy: str = "legacy_compatible",
    include_break_at_end: bool = False,
) -> dict[str, Any] | None:
    """Rebuild a V27-qualified reverse-origin witness from source rows."""
    if endpoint_policy != "legacy_compatible" or not candidate_rows:
        return None
    end = len(candidate_rows) - 1
    if not _possible_reverse_origin_break(
        candidate_rows, 0, end, include_break_at_end=include_break_at_end
    ):
        return None
    raw, _ = build_candidates(
        candidate_rows,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
        _apply_reverse_origin_gate=False,
    )
    q0, _ = _v27_extreme_reverse_filtered_graph(
        candidate_rows,
        raw,
        third_bsp_context=third_bsp_context,
    )
    qualified, _rejections, _qualification_witnesses = (
        _v30_three_seg_strict_successor_qualified_graph(
            candidate_rows,
            raw,
            q0,
            third_bsp_context=third_bsp_context,
        )
    )
    return _reverse_origin_witness_from_graph(
        candidate_rows,
        qualified,
        0,
        end,
        include_break_at_end=include_break_at_end,
    )


def _path_endpoint_penalty(
    edges: Sequence[tuple[int, int, bool]],
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
) -> int:
    penalty = 0
    for start, end, is_walk in edges:
        if not is_walk:
            continue
        candidate = next(
            value for value in candidates.get(start, ())
            if int(value["end_offset"]) + 1 == end
        )
        penalty += 2 - min(
            2, max(0, int(candidate.get("strict_endpoint_extreme_score", 0)))
        )
    return penalty


def _split_last_three_completed_plus_pending(
    edges: Sequence[tuple[int, int, bool]],
) -> tuple[tuple[tuple[int, int, bool], ...], tuple[tuple[int, int, bool], ...]]:
    """Freeze everything before the last three completed edges.

    A following boundary-pending edge remains inside the window and does not
    consume one of the three completed-walk slots.
    """
    frozen = tuple(edges)
    completed_positions = [
        position
        for position, (_start, _end, is_walk) in enumerate(frozen)
        if is_walk
    ]
    window_position = (
        completed_positions[max(0, len(completed_positions) - 3)]
        if completed_positions else 0
    )
    return frozen[:window_position], frozen[window_position:]


def _forming_tail_third_bsp_facts(
    candidate_rows: Sequence[Mapping[str, Any]],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    preserve_non_extreme_front_members: bool,
) -> dict[str, Any]:
    """Audit origin-anchored odd frontiers against the full known tail."""
    ordered = sorted(
        (dict(row) for row in candidate_rows), key=lambda row: int(row["idx"])
    )
    result: dict[str, Any] = {
        "applied": True,
        "passed": True,
        "checked_frontier_ranges": [],
        "violations": [],
        "violation_evidence": [],
    }
    if third_bsp_context is None or len(ordered) < 5:
        return result

    from .l0_movement_classifier import _detect_complete_walk_internal_centers_v2

    full_end_idx = int(ordered[-1]["idx"])
    walk_direction = str(ordered[0].get("direction") or "").lower()
    # Only the current maximal complete odd frontier can decide whether the
    # known tail still has a legal joint role interpretation.  An earlier
    # canonical 5/7-atom parse may be superseded by a later clean role chain;
    # it cannot permanently veto that later evidence.
    frontier_size = len(ordered) if len(ordered) % 2 else len(ordered) - 1
    if frontier_size < 5:
        return result
    frontier = ordered[:frontier_size]

    def validate(centers: Sequence[Mapping[str, Any]]) -> list[str]:
        payload = {
            "valid": True,
            "walk_direction": walk_direction,
            "centers": [
                dict(center, center_id=position)
                for position, center in enumerate(centers)
            ],
        }
        events = third_bsp_context.events_for_role_payload(
            candidate_rows=ordered,
            role_payload=payload,
        )
        returns = third_bsp_context.return_events_for_role_payload(
            candidate_rows=ordered,
            role_payload=payload,
        )
        issues: list[str] = []
        if any(
            bool(event.get("requires_split"))
            and full_end_idx >= int(event["leave_global_idx"])
            for event in events
        ):
            issues.append(THIRD_BSP_BOUNDARY_OVERRUN)
        if returns:
            issues.append(THIRD_BSP_RETURN_TO_CENTER)
        return issues

    role_payload = _detect_complete_walk_internal_centers_v2(
        frontier,
        policy="ver9",
        preserve_non_extreme_front_members=preserve_non_extreme_front_members,
        interpretation_validator=validate,
    )
    result["checked_frontier_ranges"].append(
        [int(frontier[0]["idx"]), int(frontier[-1]["idx"])]
    )
    origin_events = third_bsp_context.events_for_role_payload(
        candidate_rows=ordered,
        role_payload={
            "valid": True,
            "walk_direction": walk_direction,
            "centers": [],
        },
    )
    protected = {
        str(value)
        for value in role_payload.get("protected_structure_violations") or []
    }
    if any(
        bool(event.get("requires_split"))
        and full_end_idx >= int(event["leave_global_idx"])
        for event in origin_events
    ):
        protected.add(THIRD_BSP_BOUNDARY_OVERRUN)
    violations = sorted(
        protected
        & {THIRD_BSP_BOUNDARY_OVERRUN, THIRD_BSP_RETURN_TO_CENTER}
    )
    if violations:
        result["passed"] = False
        result["violations"] = violations
        third_bsp_events = third_bsp_context.events_for_role_payload(
            candidate_rows=ordered,
            role_payload=role_payload,
        )
        third_bsp_events.extend(
            event for event in origin_events if event not in third_bsp_events
        )
        result["violation_evidence"].append({
            "frontier_range": [
                int(frontier[0]["idx"]), int(frontier[-1]["idx"])
            ],
            "known_tail_range": [int(ordered[0]["idx"]), full_end_idx],
            "third_bsp_events": third_bsp_events,
            "third_bsp_return_events": (
                third_bsp_context.return_events_for_role_payload(
                    candidate_rows=ordered,
                    role_payload=role_payload,
                )
            ),
        })
    return result


def _extreme_waiting_evidence(
    domain: Sequence[Mapping[str, Any]],
    start: int,
    qualified_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
) -> dict[str, Any] | None:
    """Prove that a qualified prefix reached its own extreme and is holding."""
    if not 0 <= start < len(domain) - 1:
        return None
    source = domain[start:]
    direction = str(source[0].get("direction") or "")
    if direction not in {"up", "down"}:
        return None
    points = [
        (position, point, float(row.get(f"p{point}", 0.0)))
        for position, row in enumerate(source, start)
        for point in (1, 2)
    ]
    low = min(value for _position, _point, value in points)
    high = max(value for _position, _point, value in points)
    origin = float(domain[start].get("p1", 0.0))
    if direction == "up":
        if abs(origin - low) > EPSILON:
            return None
        extreme_price = high
    else:
        if abs(origin - high) > EPSILON:
            return None
        extreme_price = low
    extreme_position = extreme_point = -1
    for position, point, value in points:
        if abs(value - extreme_price) <= EPSILON:
            extreme_position, extreme_point = position, point
            break
    if extreme_position < start or extreme_position >= len(domain) - 1:
        return None
    waiting = domain[extreme_position + 1 :]
    hold_low, hold_high = sorted((origin, extreme_price))
    if not all(
        hold_low - EPSILON <= float(row.get(f"p{point}", 0.0)) <= hold_high + EPSILON
        for row in waiting
        for point in (1, 2)
    ):
        return None
    witnesses = []
    for candidate in qualified_structure_graph.get(start, ()):
        end = int(candidate.get("end_offset", -1))
        if end < start or end >= len(domain) - 1:
            continue
        witness_points = [
            float(row.get(f"p{point}", 0.0))
            for row in domain[start : end + 1]
            for point in (1, 2)
        ]
        if (
            abs(min(witness_points) - low) <= EPSILON
            and abs(max(witness_points) - high) <= EPSILON
        ):
            witnesses.append(candidate)
    if not witnesses:
        return None
    witness = min(witnesses, key=lambda value: int(value["end_offset"]))
    witness_end = int(witness["end_offset"])
    extreme_row = domain[extreme_position]
    return {
        "policy": "qualified_prefix_own_extreme_then_contained_waiting",
        "source_range": [int(source[0]["idx"]), int(source[-1]["idx"])],
        "source_segment_indices": [int(row["idx"]) for row in source],
        "direction": direction,
        "origin_seg_idx": int(source[0]["idx"]),
        "origin_price": origin,
        "origin_time": str(source[0].get("t1") or ""),
        "qualified_structure_witness_range": [
            int(domain[start]["idx"]), int(domain[witness_end]["idx"])
        ],
        "qualified_structure_witness_direction": str(
            witness.get("direction") or ""
        ),
        "qualified_structure_witness_endpoint_channel": str(
            witness.get("endpoint_admission_channel") or ""
        ),
        "observed_source_price_range": [low, high],
        "hold_price_range": [hold_low, hold_high],
        "own_source_extreme": {
            "seg_idx": int(extreme_row["idx"]),
            "point": f"p{extreme_point}",
            "price": extreme_price,
            "time": str(extreme_row.get(f"t{extreme_point}") or ""),
        },
        "waiting_segment_indices": [int(row["idx"]) for row in waiting],
        "waiting_points_contained": True,
        "source_envelope_matches_qualified_prefix": True,
        "formal_completion": False,
        "recursive_projection_blocked": True,
    }


def _v26_structural_completion_path_pass(
    size: int,
    completed_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    structure_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    domain: Sequence[Mapping[str, Any]],
    window_start: int,
    prior_direction: str,
    formed_live_allowed: Callable[[int, Mapping[str, Any]], bool],
    raw_pending_allowed: Callable[[int], bool],
    retained_complete_edges: frozenset[tuple[int, int]] = frozenset(),
    member_overlap_completed_edges: frozenset[tuple[int, int]] = frozenset(),
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
    candidates_already_endpoint_qualified: bool = False,
    structure_domain_reaches_physical_tail: bool = True,
    selection_prefix: Sequence[tuple[int, int]] = (),
    _prefer_long_forming_tail: bool = False,
    _origin_priority: bool = False,
    _terminal_signature_locked: bool = False,
    _terminal_signature: tuple[int, str, str] | None = None,
    _terminal_pending_required: bool = False,
    _max_structural_units: int | None = None,
    _extreme_first_completed_cut: bool = False,
) -> tuple[PartitionPath | None, dict[str, int]]:
    """Solve a fixed tail as complete walks plus at most one unfinished unit.

    A formed-live edge is backed by a complete legal shape ending at ``size``;
    only its missing reverse successor keeps it unconfirmed.  It carries a
    direction for alternation and counts as one structural unit.  Raw pending
    normally remains a fallback.  V35 may instead rank a hard-clean raw tail
    as one forming unit ahead of internal short completion chains while keeping
    a legal formed-live whole at the same boundary.  A private second pass may
    lock the first pass's
    terminal signature and unit-count ceiling, then retain minimum structural
    units and minimize completed-walk origin defects before the remaining tie
    breakers.
    """
    if not 0 <= window_start <= size:
        raise ValueError("window_start outside tail domain")
    if prior_direction not in {"", "up", "down"}:
        raise ValueError("invalid prior direction")
    if _terminal_signature is not None:
        terminal_start, terminal_kind, terminal_direction = _terminal_signature
        if not window_start <= terminal_start < size:
            raise ValueError("terminal signature outside tail domain")
        if terminal_kind not in {"formed_live", "raw_pending"}:
            raise ValueError("invalid terminal signature kind")
        if terminal_direction not in {"", "up", "down"}:
            raise ValueError("invalid terminal signature direction")
        if terminal_kind == "raw_pending" and terminal_direction:
            raise ValueError("raw pending terminal signature cannot assert direction")
    if _max_structural_units is not None and _max_structural_units < 0:
        raise ValueError("negative structural unit ceiling")
    selection_by_start: dict[int, int] = {}
    selection_end = window_start
    for edge_position, raw_edge in enumerate(selection_prefix):
        start, end = int(raw_edge[0]), int(raw_edge[1])
        if start != selection_end or not start < end <= size:
            raise ValueError(
                "selection prefix must be contiguous from the solver window: "
                f"edge {edge_position} is {start}:{end}, expected start {selection_end}"
            )
        selection_by_start[start] = end
        selection_end = end
    directions = ("", "up", "down")
    v35_terminal_start_priority = bool(
        _prefer_long_forming_tail and not _origin_priority
    )
    # The baseline keeps the V38 feasibility score.  The optimized V39 pass
    # filters completed choices by the current cut's directional p2 before it
    # applies this score as the existing tie-break order.  Hard admission is
    # complete before any price or score is compared.
    terminal_cost = (
        (-size, 0, 0, (), 0, 0)
        if _origin_priority
        else (size, 0, (), 0, 0)
        if v35_terminal_start_priority
        else (0, (), 0, 0)
    )
    costs = (
        {}
        if _terminal_pending_required
        or (_terminal_signature_locked and _terminal_signature is not None)
        else {(size, direction): terminal_cost for direction in directions}
    )
    choices: dict[tuple[int, str], tuple[int, bool, str, str]] = {}
    terminal_pending_options: dict[
        tuple[int, str],
        tuple[tuple[Any, ...], tuple[int, bool, str, str]],
    ] = {}
    forced_terminal_successors: dict[
        tuple[int, str], tuple[int, bool, str, str]
    ] = {}
    origin_quality_cache: dict[tuple[int, int], int] = {}
    considered = accepted = formed_considered = formed_accepted = 0
    dominated_early_cut_count = 0
    extreme_first_comparison_state_count = 0
    extreme_first_rejected_completed_count = 0
    extreme_first_cross_direction_fallback_count = 0
    whole_formed_live_priority_state_count = 0
    member_overlap_completed_override_state_count = 0
    for start in range(size - 1, window_start - 1, -1):
        inside_selection_prefix = start < selection_end
        selected_end = selection_by_start.get(start)
        raw_options = sorted(
            completed_candidates.get(start, ()),
            key=lambda value: -int(value["end_offset"]),
        )
        if inside_selection_prefix:
            raw_options = [
                value for value in raw_options
                if selected_end is not None
                and int(value["end_offset"]) + 1 == selected_end
            ]
        considered += len(raw_options)
        options = [
            value for value in raw_options
            if (
                candidates_already_endpoint_qualified
                or _candidate_terminal_is_v28_qualified(
                    domain,
                    value,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=proof_cache,
                )
                or (
                    int(value["start_offset"]),
                    int(value["end_offset"]) + 1,
                ) in retained_complete_edges
            )
        ]
        accepted += len(options)
        raw_shapes = [
            value
            for value in structure_candidates.get(start, ())
            if not inside_selection_prefix
            if int(value.get("end_offset", -1)) + 1 == size
            and _candidate_terminal_is_v28_qualified(
                domain,
                value,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=proof_cache,
            )
        ]
        formed_considered += len(raw_shapes)
        formed_options = [
            value for value in raw_shapes if formed_live_allowed(start, value)
        ]
        formed_accepted += len(formed_options)
        for prior in directions:
            best = None
            choice = None
            choice_forced_terminal = None
            direct_terminal_best = None
            direct_terminal_choice = None
            viable: list[
                tuple[
                    Mapping[str, Any], int, bool, str, str,
                    tuple[Any, ...], tuple[int, bool, str, str] | None,
                ]
            ] = []
            for candidate in formed_options:
                direction = str(candidate["direction"])
                signature_matches = (
                    not _terminal_signature_locked
                    or _terminal_signature == (start, "formed_live", direction)
                )
                if direction != prior and signature_matches:
                    penalty = 2 - min(
                        2,
                        max(0, int(candidate.get("strict_endpoint_extreme_score", 0))),
                    )
                    score = (
                        (-start, 1, 0, (start - size,), penalty, 0)
                        if _origin_priority
                        else (start, 1, (start - size,), penalty, 0)
                        if v35_terminal_start_priority
                        else (1, (start - size,), penalty, 0)
                    )
                    structural_units = (
                        score[1]
                        if (v35_terminal_start_priority or _origin_priority)
                        else score[0]
                    )
                    if (
                        _max_structural_units is None
                        or structural_units <= _max_structural_units
                    ):
                        viable.append((
                            candidate, size, False, direction, "formed_live", score,
                            None,
                        ))
                        if direct_terminal_best is None or score < direct_terminal_best:
                            direct_terminal_best = score
                            direct_terminal_choice = (
                                size, False, direction, "formed_live",
                            )
            if not inside_selection_prefix and direct_terminal_choice is None and (
                raw_pending_allowed(start)
                and (
                    not _terminal_signature_locked
                    or _terminal_signature == (start, "raw_pending", "")
                )
            ):
                direct_raw_score = (
                    (-start, 1, 0, (start - size,), 0, 1)
                    if _origin_priority
                    else (start, 1, (start - size,), 0, 1)
                    if v35_terminal_start_priority
                    else (1, (start - size,), 0, 1)
                )
                direct_raw_units = (
                    direct_raw_score[1]
                    if (v35_terminal_start_priority or _origin_priority)
                    else direct_raw_score[0]
                )
                if (
                    _max_structural_units is None
                    or direct_raw_units <= _max_structural_units
                ):
                    direct_terminal_best = direct_raw_score
                    direct_terminal_choice = (size, False, "", "raw_pending")
            if direct_terminal_best is not None and direct_terminal_choice is not None:
                terminal_pending_options[(start, prior)] = (
                    direct_terminal_best, direct_terminal_choice,
                )
            for candidate in options:
                end = int(candidate["end_offset"]) + 1
                direction = str(candidate["direction"])
                if direction == prior:
                    continue
                forced_terminal_choice = None
                if candidate.get("terminal_pending_reverse_completion") is True:
                    terminal_option = terminal_pending_options.get((end, direction))
                    if terminal_option is None:
                        continue
                    tail, forced_terminal_choice = terminal_option
                else:
                    tail = costs.get((end, direction))
                    if tail is None:
                        continue
                penalty = 2 - min(
                    2,
                    max(0, int(candidate.get("strict_endpoint_extreme_score", 0))),
                )
                if _origin_priority:
                    edge_key = (start, end)
                    if edge_key not in origin_quality_cache:
                        origin_quality_cache[edge_key] = int(
                            not _candidate_start_is_directional_p1_p2_extreme(
                                domain, candidate
                            )
                        )
                    origin_penalty = origin_quality_cache[edge_key]
                    score = (
                        tail[0],
                        tail[1] + 1,
                        tail[2] + origin_penalty,
                        (start - end,) + tail[3],
                        tail[4] + penalty,
                        tail[5],
                    )
                    structural_units = score[1]
                elif v35_terminal_start_priority:
                    score = (
                        tail[0],
                        tail[1] + 1,
                        (start - end,) + tail[2],
                        tail[3] + penalty,
                        tail[4],
                    )
                    structural_units = score[1]
                else:
                    score = (
                        tail[0] + 1,
                        (start - end,) + tail[1],
                        tail[2] + penalty,
                        tail[3],
                    )
                    structural_units = score[0]
                if (
                    _max_structural_units is not None
                    and structural_units > _max_structural_units
                ):
                    continue
                viable.append((
                    candidate, end, True, direction, "complete", score,
                    forced_terminal_choice,
                ))
            # The whole-continuation rule first preserves a hard-clean
            # formed-live candidate covering the known physical tail.  When no
            # such whole exists, V39 compares only completed cuts that already
            # have a complete legal suffix from this exact DP state.  Raw
            # pending units are not cuts and cannot enter the price ranking.
            # The comparison uses the real geometric p2 at the cut; source
            # low/high envelopes remain hard-gate inputs only.
            completed_viable = [entry for entry in viable if entry[4] == "complete"]
            member_overlap_completed_viable = any(
                (int(start), int(entry[1])) in member_overlap_completed_edges
                for entry in completed_viable
            )
            if member_overlap_completed_viable:
                # The V47 fact belongs to this exact completed edge and this
                # exact DP state already proved a full legal suffix.  It only
                # defeats V41's whole formed-live preference; all completed
                # choices remain for the existing V39 real-p2 ranking.
                viable = [entry for entry in viable if entry[4] != "formed_live"]
                terminal_pending_options.pop((start, prior), None)
                member_overlap_completed_override_state_count += 1
            preference = prefer_legal_path_entries(
                viable,
                terminal_p2_by_end={
                    int(entry[1]): float(domain[int(entry[1]) - 1]["p2"])
                    for entry in viable
                },
                extreme_first_completed_cut=_extreme_first_completed_cut,
                origin_priority=_origin_priority,
                prefer_long_forming_tail=_prefer_long_forming_tail,
                structure_domain_reaches_physical_tail=(
                    structure_domain_reaches_physical_tail
                ),
                v35_terminal_start_priority=v35_terminal_start_priority,
                epsilon=EPSILON,
            )
            undominated = list(preference.entries)
            dominated_early_cut_count += preference.dominated_early_cut_count
            extreme_first_comparison_state_count += (
                preference.extreme_first_comparison_state_count
            )
            extreme_first_rejected_completed_count += (
                preference.extreme_first_rejected_completed_count
            )
            extreme_first_cross_direction_fallback_count += (
                preference.extreme_first_cross_direction_fallback_count
            )
            whole_formed_live_priority_state_count += (
                preference.whole_formed_live_priority_state_count
            )
            for (
                _candidate, end, is_walk, direction, kind, score,
                forced_terminal,
            ) in undominated:
                if best is None or score < best:
                    best = score
                    choice = (end, is_walk, direction, kind)
                    choice_forced_terminal = forced_terminal
            viable_formed_live = any(
                kind == "formed_live"
                for (
                    _candidate, _end, _is_walk, _direction, kind, _score,
                    _forced_terminal,
                )
                in undominated
            )
            # V35 lets a hard-clean raw suffix compete as one forming unit even
            # when internal short walks could complete.  A legal formed-live
            # whole at this boundary remains the stronger interpretation.
            raw_tail_may_compete = (
                _prefer_long_forming_tail
                and not viable_formed_live
                and not member_overlap_completed_viable
                and not (
                    _extreme_first_completed_cut and bool(completed_viable)
                )
            )
            raw_tail_is_legacy_fallback = (
                not _prefer_long_forming_tail
                and best is None
                and not options
                # A shape ending before an unconfirmed physical suffix is not
                # a formed-live whole tail. It must not suppress raw pending.
                and (not raw_shapes or not structure_domain_reaches_physical_tail)
            )
            if (
                (raw_tail_may_compete or raw_tail_is_legacy_fallback)
                and not inside_selection_prefix
                and raw_pending_allowed(start)
                and (
                    not _terminal_signature_locked
                    or _terminal_signature == (start, "raw_pending", "")
                )
            ):
                raw_score = (
                    (-start, 1, 0, (start - size,), 0, 1)
                    if _origin_priority
                    else (start, 1, (start - size,), 0, 1)
                    if v35_terminal_start_priority
                    else (1, (start - size,), 0, 1)
                )
                raw_units = (
                    raw_score[1]
                    if (v35_terminal_start_priority or _origin_priority)
                    else raw_score[0]
                )
                if (
                    _max_structural_units is None
                    or raw_units <= _max_structural_units
                ):
                    if best is None or raw_score < best:
                        best = raw_score
                        choice = (size, False, "", "raw_pending")
                        choice_forced_terminal = None
            if best is not None and choice is not None:
                costs[(start, prior)] = best
                choices[(start, prior)] = choice
                if choice_forced_terminal is not None:
                    forced_terminal_successors[(start, prior)] = (
                        choice_forced_terminal
                    )
    total = costs.get((window_start, prior_direction))
    if total is None:
        return None, {
            "candidate_count_before_terminal_extreme_gate": considered,
            "candidate_count_after_terminal_extreme_gate": accepted,
            "rejected_nonterminal_extreme_candidate_count": considered - accepted,
            "formed_live_candidate_count_before_hard_gate": formed_considered,
            "formed_live_candidate_count_after_hard_gate": formed_accepted,
            "selected_terminal_kind": "",
            "dominated_early_cut_count": dominated_early_cut_count,
            "extreme_first_comparison_state_count": extreme_first_comparison_state_count,
            "extreme_first_rejected_completed_count": extreme_first_rejected_completed_count,
            "extreme_first_cross_direction_fallback_count": extreme_first_cross_direction_fallback_count,
            "whole_formed_live_priority_state_count": whole_formed_live_priority_state_count,
            "member_overlap_completed_override_state_count": (
                member_overlap_completed_override_state_count
            ),
        }
    edges: list[tuple[int, int, bool]] = []
    position, prior = window_start, prior_direction
    selected_terminal_kind = ""
    forced_choice = None
    while position < size:
        state = (position, prior)
        end, is_walk, direction, edge_kind = (
            forced_choice if forced_choice is not None else choices[state]
        )
        next_forced_choice = (
            None
            if forced_choice is not None
            else forced_terminal_successors.get(state)
        )
        edges.append((position, end, is_walk))
        if not is_walk:
            selected_terminal_kind = edge_kind
        position, prior = end, direction
        forced_choice = next_forced_choice
    return (
        PartitionPath(
            tuple(edges),
            (size - edges[-1][0]) if selected_terminal_kind else 0,
            sum(1 for _start, _end, is_walk in edges if is_walk),
            total[4]
            if _origin_priority
            else total[3]
            if v35_terminal_start_priority
            else total[2],
        ),
        {
            "candidate_count_before_terminal_extreme_gate": considered,
            "candidate_count_after_terminal_extreme_gate": accepted,
            "rejected_nonterminal_extreme_candidate_count": considered - accepted,
            "formed_live_candidate_count_before_hard_gate": formed_considered,
            "formed_live_candidate_count_after_hard_gate": formed_accepted,
            "selected_terminal_kind": selected_terminal_kind,
            "dominated_early_cut_count": dominated_early_cut_count,
            "extreme_first_comparison_state_count": extreme_first_comparison_state_count,
            "extreme_first_rejected_completed_count": extreme_first_rejected_completed_count,
            "extreme_first_cross_direction_fallback_count": extreme_first_cross_direction_fallback_count,
            "whole_formed_live_priority_state_count": whole_formed_live_priority_state_count,
            "member_overlap_completed_override_state_count": (
                member_overlap_completed_override_state_count
            ),
        },
    )


def _path_origin_penalty(
    edges: Sequence[tuple[int, int, bool]],
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    domain: Sequence[Mapping[str, Any]],
) -> int:
    penalty = 0
    for start, end, is_walk in edges:
        if not is_walk:
            continue
        candidate = next(
            value
            for value in candidates.get(start, ())
            if int(value["end_offset"]) + 1 == end
        )
        penalty += int(
            not _candidate_start_is_directional_p1_p2_extreme(domain, candidate)
        )
    return penalty


def _v26_structural_completion_path(
    size: int,
    completed_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    structure_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    domain: Sequence[Mapping[str, Any]],
    window_start: int,
    prior_direction: str,
    formed_live_allowed: Callable[[int, Mapping[str, Any]], bool],
    raw_pending_allowed: Callable[[int], bool],
    retained_complete_edges: frozenset[tuple[int, int]] = frozenset(),
    member_overlap_completed_edges: frozenset[tuple[int, int]] = frozenset(),
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
    candidates_already_endpoint_qualified: bool = False,
    structure_domain_reaches_physical_tail: bool = True,
    prefer_long_forming_tail: bool = False,
    selection_prefix: Sequence[tuple[int, int]] = (),
) -> tuple[PartitionPath | None, dict[str, int]]:
    """Find a feasible tail, preserving a hard-clean whole physical tail first."""
    common = dict(
        structure_candidates=structure_candidates,
        domain=domain,
        window_start=window_start,
        prior_direction=prior_direction,
        formed_live_allowed=formed_live_allowed,
        raw_pending_allowed=raw_pending_allowed,
        retained_complete_edges=retained_complete_edges,
        member_overlap_completed_edges=member_overlap_completed_edges,
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
        proof_cache=proof_cache,
        candidates_already_endpoint_qualified=candidates_already_endpoint_qualified,
        structure_domain_reaches_physical_tail=structure_domain_reaches_physical_tail,
        selection_prefix=selection_prefix,
        _prefer_long_forming_tail=prefer_long_forming_tail,
    )
    baseline, diagnostics = _v26_structural_completion_path_pass(
        size, completed_candidates, **common
    )
    if baseline is None:
        return baseline, diagnostics
    baseline_diagnostics = dict(diagnostics)
    terminal_edges = [edge for edge in baseline.edges if not edge[2]]
    baseline_pending_exists = bool(terminal_edges)
    terminal_kind = str(diagnostics.get("selected_terminal_kind") or "")
    terminal_signature = None
    if terminal_edges:
        terminal_start = int(terminal_edges[-1][0])
        terminal_direction = (
            str(domain[terminal_start].get("direction") or "")
            if terminal_kind == "formed_live"
            else ""
        )
        terminal_signature = (
            terminal_start, terminal_kind, terminal_direction
        )
    baseline_origin_penalty = _path_origin_penalty(
        baseline.edges, completed_candidates, domain
    )
    optimized, optimized_diagnostics = _v26_structural_completion_path_pass(
        size,
        completed_candidates,
        **common,
        _origin_priority=True,
        # The first pass proves feasibility and whether a live tail is required.
        # Its signature and unit count cannot constrain a boundary-first pass:
        # a farther legal completed boundary may require more structural units.
        _terminal_signature_locked=False,
        _terminal_signature=None,
        _terminal_pending_required=baseline_pending_exists,
        _max_structural_units=None,
        _extreme_first_completed_cut=True,
    )
    if optimized is None:
        raise RuntimeError("V39 extreme-first pass lost the feasible terminal path")
    optimized_origin_penalty = _path_origin_penalty(
        optimized.edges, completed_candidates, domain
    )
    optimized_terminal_edges = [edge for edge in optimized.edges if not edge[2]]
    optimized_terminal_kind = str(
        optimized_diagnostics.get("selected_terminal_kind") or ""
    )
    optimized_terminal_start = (
        int(optimized_terminal_edges[-1][0]) if optimized_terminal_edges else -1
    )
    optimized_terminal_direction = (
        str(domain[optimized_terminal_start].get("direction") or "")
        if optimized_terminal_start >= 0
        and optimized_terminal_kind == "formed_live"
        else ""
    )
    # Generic diagnostics describe the selected second-pass path.  The first
    # pass is feasibility evidence only and is retained under explicit baseline
    # fields so it cannot mislabel the materialized terminal unit.
    diagnostics = dict(optimized_diagnostics)
    whole_formed_live_priority_enabled = bool(
        prefer_long_forming_tail and structure_domain_reaches_physical_tail
    )
    whole_formed_live_priority_state_count = int(
        optimized_diagnostics.get("whole_formed_live_priority_state_count", 0)
    )
    diagnostics.update({
        "v38_baseline_selected_terminal_kind": str(
            baseline_diagnostics.get("selected_terminal_kind") or ""
        ),
        "v38_baseline_candidate_count_before_terminal_extreme_gate": int(
            baseline_diagnostics.get(
                "candidate_count_before_terminal_extreme_gate", 0
            )
        ),
        "v38_baseline_candidate_count_after_terminal_extreme_gate": int(
            baseline_diagnostics.get(
                "candidate_count_after_terminal_extreme_gate", 0
            )
        ),
        "v38_baseline_formed_live_candidate_count_before_hard_gate": int(
            baseline_diagnostics.get(
                "formed_live_candidate_count_before_hard_gate", 0
            )
        ),
        "v38_baseline_formed_live_candidate_count_after_hard_gate": int(
            baseline_diagnostics.get(
                "formed_live_candidate_count_after_hard_gate", 0
            )
        ),
        "v38_baseline_long_forming_tail_priority_applied": bool(
            prefer_long_forming_tail
        ),
        "v35_long_forming_tail_priority_applied": False,
        "v35_long_forming_tail_objective": (
            "feasibility_baseline_only_not_final_ranking"
            if prefer_long_forming_tail
            else "disabled_legacy_or_strict_terminal_policy"
        ),
        "v31_origin_priority_applied": True,
        "v31_origin_priority_fallback": False,
        "v31_baseline_structural_unit_count": len(baseline.edges),
        "v31_selected_structural_unit_count": len(optimized.edges),
        "v31_baseline_origin_nonextreme_count": baseline_origin_penalty,
        "v31_selected_origin_nonextreme_count": optimized_origin_penalty,
        "v31_origin_quality_improvement_count": (
            baseline_origin_penalty - optimized_origin_penalty
        ),
        "v31_terminal_signature_locked": False,
        "v38_boundary_first_priority_applied": False,
        "v38_boundary_before_unit_count": False,
        "v38_first_pass_unit_cap_removed": True,
        "v39_extreme_first_priority_applied": True,
        "v39_completed_cut_before_pending": not whole_formed_live_priority_enabled,
        "v39_completed_cut_before_raw_pending": True,
        "v39_extreme_before_boundary_and_unit_count": True,
        "whole_formed_live_before_internal_completed_cut_enabled": (
            whole_formed_live_priority_enabled
        ),
        "whole_formed_live_before_internal_completed_cut_applied": (
            whole_formed_live_priority_state_count > 0
        ),
        "whole_formed_live_priority_state_count": (
            whole_formed_live_priority_state_count
        ),
        "v39_extreme_first_comparison_state_count": int(
            optimized_diagnostics.get("extreme_first_comparison_state_count", 0)
        ),
        "v39_extreme_first_rejected_completed_count": int(
            optimized_diagnostics.get("extreme_first_rejected_completed_count", 0)
        ),
        "v39_cross_direction_price_comparison_fallback_count": int(
            optimized_diagnostics.get(
                "extreme_first_cross_direction_fallback_count", 0
            )
        ),
        "v38_baseline_terminal_start_offset": (
            terminal_signature[0] if terminal_signature is not None else -1
        ),
        "v38_baseline_terminal_kind": (
            terminal_signature[1] if terminal_signature is not None else ""
        ),
        "v38_baseline_terminal_direction": (
            terminal_signature[2] if terminal_signature is not None else ""
        ),
        "v31_terminal_start_offset": optimized_terminal_start,
        "v31_terminal_kind": optimized_terminal_kind,
        "v31_terminal_direction": optimized_terminal_direction,
        "v31_origin_pass_dominated_early_cut_count": int(
            optimized_diagnostics.get("dominated_early_cut_count", 0)
        ),
    })
    return optimized, diagnostics


# Kept as a narrow compatibility adapter for V25 report readers and older
# candidate-only tests.  New production and audit paths call the V26 solver.
def _last_three_extreme_completion_path(
    size: int,
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    domain: Sequence[Mapping[str, Any]],
    window_start: int,
    prior_direction: str,
    terminal_allowed: Callable[[int], bool],
) -> tuple[PartitionPath | None, dict[str, int]]:
    return _v26_structural_completion_path(
        size,
        candidates,
        structure_candidates=candidates,
        domain=domain,
        window_start=window_start,
        prior_direction=prior_direction,
        formed_live_allowed=lambda _start, _candidate: False,
        raw_pending_allowed=terminal_allowed,
    )


def normalize_source(source: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Copy and validate data. Sorting never changes source dictionaries."""
    rows: list[dict[str, Any]] = []
    for position, raw in enumerate(source, 1):
        row = dict(raw)
        raw_idx = row.get("idx", position)
        if isinstance(raw_idx, bool) or not isinstance(raw_idx, (int, float)) or int(raw_idx) != raw_idx:
            raise ValueError(f"invalid integer idx at source row {position}")
        row["idx"] = int(raw_idx)
        for key in ("p1", "p2"):
            if key not in row or isinstance(row[key], bool):
                raise ValueError(f"missing/invalid {key} at seg{row['idx']}")
            row[key] = float(row[key])
            if not math.isfinite(row[key]):
                raise ValueError(f"nonfinite {key} at seg{row['idx']}")
        if row["p1"] == row["p2"]:
            raise ValueError(f"zero-direction atom at seg{row['idx']}")
        lo, hi = min(row["p1"], row["p2"]), max(row["p1"], row["p2"])
        row["low"], row["high"] = float(row.get("low", lo)), float(row.get("high", hi))
        if not all(math.isfinite(row[k]) for k in ("low", "high")):
            raise ValueError(f"nonfinite envelope at seg{row['idx']}")
        if row["low"] > lo + EPSILON or row["high"] < hi - EPSILON or row["low"] > row["high"]:
            raise ValueError(f"envelope does not contain endpoints at seg{row['idx']}")
        direction = "up" if row["p2"] > row["p1"] else "down"
        for key in ("dir", "direction"):
            declared = str(row.get(key) or "").lower()
            if declared and declared not in {"up", "down"}:
                raise ValueError(f"unrecognized {key} at seg{row['idx']}")
            if declared and declared != direction:
                raise ValueError(f"direction contradicts prices at seg{row['idx']}")
        if "is_sure" in row:
            try:
                source_is_sure(row)
            except ValueError as exc:
                raise ValueError(
                    f"is_sure must be boolean at seg{row['idx']}"
                ) from exc
        row.update(direction=direction, dir=direction.upper())
        rows.append(row)
    rows.sort(key=lambda row: row["idx"])
    for left, right in zip(rows, rows[1:]):
        if right["idx"] != left["idx"] + 1:
            raise ValueError("source segment indices must be unique and contiguous")
        if left["direction"] == right["direction"]:
            raise ValueError("source segment directions must alternate")
        if abs(left["p2"] - right["p1"]) > EPSILON:
            raise ValueError(f"source endpoint discontinuity before seg{right['idx']}")
    return rows


class NineMemberWitnessIndex:
    """A one-sided, exact rejection proof for the retained V2 nine-member gate.

    On alternating atoms a core and its first three extension pairs prove nine
    members, unless V2 reserves a three-atom bridge for a nearby independent
    core. Only starts through core_start+11 can remove this particular proof;
    later cores cannot truncate its ninth member. A False result is NOT a
    legality certificate: the full V2 validator still runs.

    No prices are rounded and no epsilon is used. Tests compare this shortcut
    with the original parser on random short windows and source windows.
    """
    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.starts: dict[int, list[int]] = {0: [], 1: []}
        self.blocker: dict[int, int | None] = {}
        self.rows = rows
        n = len(rows)
        cores: dict[int, tuple[float, float]] = {}
        for k in range(n - 2):
            zd = max(float(r["low"]) for r in rows[k:k + 3])
            zg = min(float(r["high"]) for r in rows[k:k + 3])
            if zd <= zg:
                cores[k] = (zd, zg)
        for k, (zd, zg) in cores.items():
            if k + 8 >= n or not all(float(r["low"]) <= zg and float(r["high"]) >= zd
                                     for r in rows[k + 3:k + 9]):
                continue
            blocker = None
            for t in range(k + 3, min(k + 12, n - 2)):
                if (t - k) % 2 or t not in cores:
                    continue
                lower, upper = cores[t]
                if (upper < zd or lower > zg) and not (
                    float(rows[t]["low"]) <= zg and float(rows[t]["high"]) >= zd
                ):
                    blocker = t
                    break
            self.starts[k % 2].append(k)
            self.blocker[k] = blocker

    def witness(self, start: int, end: int) -> tuple[int, ...] | None:
        """Window offsets are inclusive; return the exact nine member offsets."""
        starts = self.starts[(start + 1) % 2]
        pos = bisect.bisect_left(starts, start + 1)
        while pos < len(starts):
            core = starts[pos]
            if core + 9 > end:  # V2 reserves the terminal atom as a leave.
                break
            blocker = self.blocker[core]
            if blocker is None or blocker > end - 3:
                return tuple(range(core, core + 9))
            pos += 1
        return None


class V9NineRoleFeasibilityIndex:
    """Cheap exact nine-member feasibility for V9 role reallocation.

    The complete V2 interpreter remains authoritative for DD/GG protection
    and for the selected role payload.  This index answers only a necessary
    admission question: does the candidate window have at least one role
    chain whose selected centers and non-center spans contain no complete
    nine-member center, and whose entry or actual inter-center connectors
    contain no complete center?  A false answer is therefore an exact early
    rejection;
    a true answer still runs the full parser.
    """

    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.rows = rows
        self.core_by_start: dict[int, tuple[float, float]] = {}
        self.raw_nine_starts_by_direction: dict[str, list[int]] = {
            "up": [],
            "down": [],
        }
        self.core_starts_by_direction: dict[str, list[int]] = {
            "up": [],
            "down": [],
        }
        for start in range(len(rows) - 2):
            window = rows[start : start + 3]
            zd = max(float(row["low"]) for row in window)
            zg = min(float(row["high"]) for row in window)
            if zd > zg:
                continue
            self.core_by_start[start] = (float(zd), float(zg))
            direction = str(rows[start].get("direction") or "").lower()
            if direction in self.core_starts_by_direction:
                self.core_starts_by_direction[direction].append(start)
            if start + 8 >= len(rows):
                continue
            if all(
                float(row["low"]) <= float(zg)
                and float(row["high"]) >= float(zd)
                for row in rows[start + 3 : start + 9]
            ):
                if direction in self.raw_nine_starts_by_direction:
                    self.raw_nine_starts_by_direction[direction].append(start)
        self.raw_nine_prefix_by_direction: dict[str, list[int]] = {}
        for direction, starts in self.raw_nine_starts_by_direction.items():
            markers = [0] * (len(rows) + 1)
            for start in starts:
                markers[start + 1] += 1
            for position in range(1, len(markers)):
                markers[position] += markers[position - 1]
            self.raw_nine_prefix_by_direction[direction] = markers

        self._global_tree_size = 1
        while self._global_tree_size < len(rows):
            self._global_tree_size *= 2
        self._global_max_zd_tree: dict[str, list[float]] = {}
        self._global_min_zg_tree: dict[str, list[float]] = {}
        for direction in ("up", "down"):
            max_tree = [float("-inf")] * (2 * self._global_tree_size)
            min_tree = [float("inf")] * (2 * self._global_tree_size)
            for start, (zd, zg) in self.core_by_start.items():
                if str(rows[start].get("direction") or "").lower() != direction:
                    continue
                position = self._global_tree_size + start
                max_tree[position] = float(zd)
                min_tree[position] = float(zg)
            for position in range(self._global_tree_size - 1, 0, -1):
                max_tree[position] = max(max_tree[position * 2], max_tree[position * 2 + 1])
                min_tree[position] = min(min_tree[position * 2], min_tree[position * 2 + 1])
            self._global_max_zd_tree[direction] = max_tree
            self._global_min_zg_tree[direction] = min_tree
        self._strict_successor_cache: dict[
            tuple[str, int, float, float], int | None
        ] = {}

    @staticmethod
    def _intervals_overlap(
        left_zd: float,
        left_zg: float,
        right_zd: float,
        right_zg: float,
    ) -> bool:
        return bool(left_zd <= right_zg and right_zd <= left_zg)

    @staticmethod
    def _strictly_separate(
        left_zd: float,
        left_zg: float,
        right_zd: float,
        right_zg: float,
    ) -> bool:
        return bool(right_zg < left_zd or right_zd > left_zg)

    def _span_has_nine(self, start: int, end: int) -> bool:
        """Treat one inclusive non-center span as a local complete odd walk."""
        if end - start + 1 < 11:
            return False
        direction = str(self.rows[start].get("direction") or "").lower()
        reverse = "down" if direction == "up" else "up" if direction == "down" else ""
        lower = start + 1
        upper = end - 9
        if lower > upper:
            return False
        prefix = self.raw_nine_prefix_by_direction[reverse]
        return bool(prefix[upper + 1] - prefix[lower])

    def _span_has_complete_center(self, start: int, end: int) -> bool:
        """Whether one non-center span contains enter/core/leave structure."""
        if end - start + 1 < 5:
            return False
        direction = str(self.rows[start].get("direction") or "").lower()
        reverse = (
            "down"
            if direction == "up"
            else "up"
            if direction == "down"
            else ""
        )
        starts = self.core_starts_by_direction.get(reverse) or []
        position = bisect.bisect_left(starts, start + 1)
        return bool(
            position < len(starts)
            and int(starts[position]) <= end - 3
        )

    def _first_strictly_separate_global(
        self,
        direction: str,
        lower_index: int,
        previous_zd: float,
        previous_zg: float,
    ) -> int | None:
        """Return the full-source earliest qualifying core, without a window cap."""
        key = (
            str(direction),
            int(lower_index),
            float(previous_zd),
            float(previous_zg),
        )
        if key in self._strict_successor_cache:
            return self._strict_successor_cache[key]
        max_tree = self._global_max_zd_tree[direction]
        min_tree = self._global_min_zg_tree[direction]

        def search(node: int, left: int, right: int) -> int | None:
            if right < lower_index or left >= len(self.rows):
                return None
            if not (
                max_tree[node] > previous_zg
                or min_tree[node] < previous_zd
            ):
                return None
            if left == right:
                return int(left)
            middle = (left + right) // 2
            found = search(node * 2, left, middle)
            if found is not None:
                return found
            return search(node * 2 + 1, middle + 1, right)

        result = search(1, 0, self._global_tree_size - 1)
        self._strict_successor_cache[key] = result
        return result

    def has_nine_clean_role_interpretation(self, start: int, end: int) -> bool:
        """Return whether inclusive window ``start..end`` has a clean role chain."""
        if end - start + 1 < 9:
            return True
        walk_direction = str(self.rows[start].get("direction") or "").lower()
        reverse_direction = (
            "down" if walk_direction == "up" else "up" if walk_direction == "down" else ""
        )
        candidates: list[dict[str, Any]] = []
        for core_start in range(start + 1, end - 2):
            bounds = self.core_by_start.get(core_start)
            if bounds is None:
                continue
            if str(self.rows[core_start].get("direction") or "").lower() != reverse_direction:
                continue
            candidates.append(
                {
                    "start": int(core_start),
                    "zd": float(bounds[0]),
                    "zg": float(bounds[1]),
                }
            )
        if not candidates:
            return not self._span_has_nine(start, end)

        starts = [int(candidate["start"]) for candidate in candidates]
        for candidate_index, candidate in enumerate(candidates):
            core_start = int(candidate["start"])
            zd, zg = float(candidate["zd"]), float(candidate["zg"])
            extension_limit = end - 1  # Preserve the terminal leave.
            bounded_end = bisect.bisect_right(starts, core_start + 11)
            for later_index in range(candidate_index + 1, bounded_end):
                later = candidates[later_index]
                later_start = int(later["start"])
                if later_start <= core_start + 2:
                    continue
                first_row = self.rows[later_start]
                externally_separate = bool(
                    float(first_row["low"]) > zg
                    or float(first_row["high"]) < zd
                )
                if not externally_separate:
                    continue
                # Match the complete V9 role parser: establish maximal paired
                # membership before assigning any remaining rows to the
                # connector.  Never cross into the successor core itself.
                extension_limit = later_start - 1
                break

            extension_end = core_start + 2
            pair_start = core_start + 3
            while pair_start + 1 < end and pair_start + 1 <= extension_limit:
                if not all(
                    float(self.rows[offset]["low"]) <= zg
                    and float(self.rows[offset]["high"]) >= zd
                    for offset in (pair_start, pair_start + 1)
                ):
                    break
                extension_end = pair_start + 1
                if extension_end >= core_start + 8:
                    break
                pair_start += 2
            candidate["member_end"] = int(extension_end)
            candidate["nine_member"] = bool(extension_end >= core_start + 8)

        # Reproduce V2's sequential transitive fixed-zone overlap clusters in
        # linear time.  Each cluster is a connected interval union.
        cluster_ranges: list[tuple[int, int]] = []
        cluster_min_zd = 0.0
        cluster_max_zg = 0.0
        cluster_start = 0
        cluster_id = -1
        for candidate_index, candidate in enumerate(candidates):
            zd, zg = float(candidate["zd"]), float(candidate["zg"])
            if candidate_index == 0 or not self._intervals_overlap(
                cluster_min_zd,
                cluster_max_zg,
                zd,
                zg,
            ):
                if candidate_index:
                    cluster_ranges.append((cluster_start, candidate_index - 1))
                cluster_id += 1
                cluster_start = candidate_index
                cluster_min_zd, cluster_max_zg = zd, zg
            else:
                cluster_min_zd = min(cluster_min_zd, zd)
                cluster_max_zg = max(cluster_max_zg, zg)
            candidate["cluster_id"] = int(cluster_id)
        cluster_ranges.append((cluster_start, len(candidates) - 1))

        feasible = [False] * len(candidates)
        for candidate_index in range(len(candidates) - 1, -1, -1):
            candidate = candidates[candidate_index]
            if bool(candidate["nine_member"]):
                continue
            member_end = int(candidate["member_end"])
            successor_start = self._first_strictly_separate_global(
                reverse_direction,
                member_end + 1,
                float(candidate["zd"]),
                float(candidate["zg"]),
            )
            if successor_start is None or successor_start > end - 3:
                feasible[candidate_index] = not self._span_has_nine(member_end + 1, end)
                continue
            successor_index = bisect.bisect_left(starts, successor_start)
            if successor_index >= len(starts) or starts[successor_index] != successor_start:
                raise RuntimeError("global successor core missing from local candidate window")
            for option_index in range(successor_index, len(candidates)):
                option = candidates[option_index]
                if not self._strictly_separate(
                    float(candidate["zd"]),
                    float(candidate["zg"]),
                    float(option["zd"]),
                    float(option["zg"]),
                ):
                    continue
                connector_start = member_end + 1
                connector_end = int(option["start"]) - 1
                if (
                    self._span_has_complete_center(
                        connector_start,
                        connector_end,
                    )
                    or self._span_has_nine(
                        connector_start,
                        connector_end,
                    )
                ):
                    break
                if not bool(option["nine_member"]) and feasible[option_index]:
                    feasible[candidate_index] = True
                    break

        for candidate_index in range(len(candidates)):
            candidate = candidates[candidate_index]
            # The earliest local core needs its entering row and one leave
            # inside the prefix.  A core shift may donate a pair, but cannot
            # rename a complete entry/core/leave structure as a pure prefix.
            if self._span_has_complete_center(
                start,
                int(candidate["start"]) - 1,
            ):
                break
            if not bool(candidate["nine_member"]) and feasible[candidate_index]:
                return True
        return False



class V9UnabsorbableDdggIndex:
    """Canonical witness hints revalidated against all admissible role chains.

    A DD/GG conflict whose two disjoint member sets contain more than seven
    atoms cannot be absorbed by any legal selected center (at most seven).
    The left center has at least nine maximal members, so its canonical
    protection has a nine-member hard violation and cannot be absorbed.
    Each witness includes the complete maximal members and a terminal leave.
    Once that prefix is present, extending the window cannot shrink the pair
    or insert an earlier canonical successor. Canonical pairs are only hints:
    witness() requires an additional all-role infeasibility certificate before
    using them as a rejection proof. Never a candidate-length limit.
    """

    def __init__(self, geometry: V9NineRoleFeasibilityIndex) -> None:
        self.geometry = geometry
        self._role_proof_cache: dict[tuple[int, int], bool] = {}
        rows = geometry.rows
        n = len(rows)
        self.witnesses_by_start: list[dict[str, Any] | None] = [None] * n
        self.proof_count = 0
        # Direct callers can bypass normalize_source.  Fall back to the full
        # parser unless the alternating-direction premise of the proof holds.
        directions = [str(row.get("direction") or "").lower() for row in rows]
        if any(direction not in {"up", "down"} for direction in directions):
            return
        if any(left == right for left, right in zip(directions, directions[1:])):
            return
        facts: dict[int, dict[str, Any]] = {}
        for core_start, (zd, zg) in geometry.core_by_start.items():
            if core_start + 3 >= n:
                continue
            member_end = core_start + 2
            pair_start = core_start + 3
            while pair_start + 1 < n - 1:
                if not all(
                    float(rows[offset]["low"]) <= zg
                    and float(rows[offset]["high"]) >= zd
                    for offset in (pair_start, pair_start + 1)
                ):
                    break
                member_end = pair_start + 1
                pair_start += 2
            successor = geometry._first_strictly_separate_global(
                directions[core_start], member_end + 1, zd, zg,
            )
            if successor is not None and successor + 3 >= n:
                successor = None
            member_rows = rows[core_start : member_end + 1]
            facts[core_start] = {
                "start": core_start, "end": member_end,
                "count": member_end - core_start + 1,
                "dd": min(float(row["low"]) for row in member_rows),
                "gg": max(float(row["high"]) for row in member_rows),
                "successor": successor,
            }
        proofs: dict[int, dict[str, Any]] = {}
        for core_start, left in facts.items():
            successor = left["successor"]
            while successor is not None:
                right = facts[successor]
                if (
                    left["count"] >= 9
                    and left["count"] + right["count"] > 7
                    and max(left["dd"], right["dd"]) <= min(left["gg"], right["gg"])
                ):
                    proofs[core_start] = {
                        "left_member_offsets": [core_start, int(left["end"])],
                        "right_member_offsets": [int(successor), int(right["end"])],
                        "member_union_count": int(left["count"] + right["count"]),
                        "required_end_offset": int(right["end"]) + 1,
                        "left_dd_gg": [left["dd"], left["gg"]],
                        "right_dd_gg": [right["dd"], right["gg"]],
                    }
                    break
                successor = right["successor"]
        self.raw_proof_count = len(proofs)
        self.proof_count = 0
        best: dict[str, dict[str, Any] | None] = {"up": None, "down": None}
        for start in range(n - 1, -1, -1):
            reverse = "down" if directions[start] == "up" else "up"
            # The core's entering row must also be inside the candidate.
            self.witnesses_by_start[start] = best[reverse]
            proof = proofs.get(start)
            if proof is not None:
                previous = best[directions[start]]
                if previous is None or proof["required_end_offset"] <= previous["required_end_offset"]:
                    best[directions[start]] = proof

    def witness(self, start: int, end: int) -> dict[str, Any] | None:
        proof = self.witnesses_by_start[start]
        if proof is None or end < proof["required_end_offset"]:
            return None
        # Canonical DDGG alone is no longer an all-role proof. Revalidate its
        # closed prefix against every admissible first/successor role. A clean
        # alternative means this shortcut MUST defer to the full parser.
        required_end = int(proof["required_end_offset"])
        key = (int(start), required_end)
        if key not in self._role_proof_cache:
            self._role_proof_cache[key] = not self.geometry.has_nine_clean_role_interpretation(
                int(start), required_end,
            )
            self.proof_count += int(self._role_proof_cache[key])
        if not self._role_proof_cache[key]:
            return None
        return {**proof, "proof_revalidated_against_all_admissible_roles": True,
                "additional_proof": "no_nine_clean_role_in_closed_confirmed_prefix"}


def stable_terminal_unabsorbable_ddgg_witness(
    rows: Sequence[Mapping[str, Any]],
    *,
    start_offset: int = 0,
    end_offset: int | None = None,
    witness_index: V9UnabsorbableDdggIndex | None = None,
) -> dict[str, Any] | None:
    """Return a DD/GG proof supported by the confirmed terminal prefix only."""
    if not rows:
        return None
    start = int(start_offset)
    requested_end = len(rows) - 1 if end_offset is None else int(end_offset)
    if start < 0 or requested_end >= len(rows) or start > requested_end:
        return None
    confirmed_end = start - 1
    for offset in range(start, requested_end + 1):
        if rows[offset].get("is_sure") is False:
            break
        confirmed_end = offset
    if confirmed_end < start:
        return None
    index = witness_index
    if index is None:
        stable_rows = rows[: confirmed_end + 1]
        index = V9UnabsorbableDdggIndex(V9NineRoleFeasibilityIndex(stable_rows))
    proof = index.witness(start, confirmed_end)
    if proof is None:
        return None
    result = dict(proof)
    left_start, left_end = result["left_member_offsets"]
    right_start, right_end = result["right_member_offsets"]
    required_end = int(result["required_end_offset"])
    result.update({
        "query_start_offset": start,
        "confirmed_end_offset": confirmed_end,
        "query_start_seg_idx": int(rows[start]["idx"]),
        "confirmed_end_seg_idx": int(rows[confirmed_end]["idx"]),
        "left_member_seg_indices": [
            int(rows[int(left_start)]["idx"]), int(rows[int(left_end)]["idx"]),
        ],
        "right_member_seg_indices": [
            int(rows[int(right_start)]["idx"]), int(rows[int(right_end)]["idx"]),
        ],
        "required_end_seg_idx": int(rows[required_end]["idx"]),
        "source_atoms_all_confirmed_through_required_end": True,
    })
    return result


def _possible_reverse_origin_break(
    rows: Sequence[Mapping[str, Any]], start: int, end: int,
    *, include_break_at_end: bool = False,
) -> bool:
    """Necessary price precheck only; it never asserts A/B structural legality."""
    if end - start + 1 < (6 if include_break_at_end else 7):
        return False
    origin = float(rows[start]["p1"])
    up = str(rows[start]["direction"]) == "up"
    for b in range(start + 5, end + int(include_break_at_end), 2):
        terminal = float(rows[b]["p2"])
        if (terminal < origin - EPSILON if up else terminal > origin + EPSILON):
            return True
    return False


def _reverse_origin_witness_from_graph(
    rows: Sequence[Mapping[str, Any]],
    legal_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    start: int, end: int, *, include_break_at_end: bool = False,
) -> dict[str, Any] | None:
    """Find source-confirmed A=[s,a], B=[a+1,b] breaking s, with b<end.

    This takes a graph of already legal SHORTER candidates. Neither DP selection
    nor an end-confirmation of B is required. It does not declare A/B the final
    partition. Earliest break, then longest A is deterministic evidence ordering.
    """
    if not _possible_reverse_origin_break(rows, start, end,
                                         include_break_at_end=include_break_at_end):
        return None
    origin = float(rows[start]["p1"])
    direction = str(rows[start]["direction"])
    opposite = "down" if direction == "up" else "up"
    proofs: list[tuple[int, int, Mapping[str, Any], Mapping[str, Any]]] = []
    for a_candidate in legal_candidates.get(start, ()):
        a = int(a_candidate["end_offset"])
        if (a - start + 1 < 3 or a > end - (3 if include_break_at_end else 4)
                or str(a_candidate["direction"]) != direction):
            continue
        for b_candidate in legal_candidates.get(a + 1, ()):
            b = int(b_candidate["end_offset"])
            if (b - a < 3 or b > end or (b == end and not include_break_at_end)
                    or str(b_candidate["direction"]) != opposite):
                continue
            terminal = float(rows[b]["p2"])
            breaks = (terminal < origin - EPSILON if direction == "up"
                      else terminal > origin + EPSILON)
            if not breaks:
                continue
            evidence_rows = rows[start:b + 1]
            # Missing is_sure has the existing project default (confirmed).
            # An explicit False anywhere in A or B invalidates this witness.
            if any(r.get("is_sure") is False for r in evidence_rows):
                continue
            if any(int(r["idx"]) != int(evidence_rows[0]["idx"]) + i
                   for i, r in enumerate(evidence_rows)):
                continue
            if any(abs(float(l["p2"]) - float(r["p1"])) > EPSILON
                   for l, r in zip(evidence_rows, evidence_rows[1:])):
                continue
            proofs.append((b, -a, a_candidate, b_candidate))
    if not proofs:
        return None
    b, neg_a, a_candidate, b_candidate = min(proofs, key=lambda v: (v[0], v[1]))
    a = -neg_a
    return {
        "rule": REVERSE_ORIGIN_POLICY,
        "direction": direction,
        "origin_price": origin,
        "prefix_range": [int(rows[start]["idx"]), int(rows[a]["idx"])],
        "prefix_segment_count": a - start + 1,
        "prefix_end_price": float(rows[a]["p2"]),
        "reverse_range": [int(rows[a+1]["idx"]), int(rows[b]["idx"])],
        "reverse_segment_count": b - a,
        "reverse_end_price": float(rows[b]["p2"]),
        "break_after_seg_idx": int(rows[b]["idx"]),
        "strict_break": True,
        "source_atoms_all_confirmed": True,
        "prefix_endpoint_status": a_candidate.get("partition_endpoint_status"),
        "reverse_endpoint_status": b_candidate.get("partition_endpoint_status"),
        "evidence_basis": "same_policy_legal_shorter_candidates_not_DP_selected_units",
    }


def _filter_reverse_origin_candidates(
    rows: Sequence[Mapping[str, Any]],
    base_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
) -> tuple[dict[int, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Well-founded legality: shorter A/B are resolved before a containing C.

    The new rule also applies to its own witnesses. A/B rejected by this rule
    cannot veto another candidate. No recursive calls, future bars, or length cap.
    The supplied base graph must be complete within the examined input domain.
    """
    accepted: dict[int, list[dict[str, Any]]] = {}
    rejected: list[dict[str, Any]] = []
    ordered = sorted((c for options in base_candidates.values() for c in options),
                     key=lambda c: (int(c["end_offset"])-int(c["start_offset"]),
                                    int(c["start_offset"]), int(c["end_offset"])))
    for candidate in ordered:
        start, end = int(candidate["start_offset"]), int(candidate["end_offset"])
        witness = _reverse_origin_witness_from_graph(rows, accepted, start, end)
        if witness is not None:
            rejected.append({"range": [int(rows[start]["idx"]), int(rows[end]["idx"])],
                             **witness})
        else:
            accepted.setdefault(start, []).append(dict(candidate))
    for options in accepted.values():
        options.sort(key=lambda c: int(c["end_offset"]))
    return accepted, rejected


def recompute_reverse_origin_witness(
    candidate_rows: Sequence[Mapping[str, Any]], *,
    third_bsp_context: L0ThirdBspContext | None = None,
    endpoint_policy: str = "legacy_compatible",
    include_break_at_end: bool = False,
) -> dict[str, Any] | None:
    """Rebuild shorter-candidate evidence from prices, never stored pass flags.

    The parent keeps the original FULL-source BSP context. The local enumeration
    does not run the physical-left initialization or alter the observation window.
    Used by final commit and independent audit, including fabricated output tests.
    """
    if endpoint_policy != "legacy_compatible" or not candidate_rows:
        return None
    end = len(candidate_rows) - 1
    if not _possible_reverse_origin_break(candidate_rows, 0, end,
                                         include_break_at_end=include_break_at_end):
        return None
    raw, _ = build_candidates(candidate_rows, endpoint_policy=endpoint_policy,
                              third_bsp_context=third_bsp_context,
                              apply_third_bsp_gate=True,
                              _apply_reverse_origin_gate=False)
    legal, _ = _filter_reverse_origin_candidates(candidate_rows, raw)
    return _reverse_origin_witness_from_graph(candidate_rows, legal, 0, end,
                                              include_break_at_end=include_break_at_end)


def _prefix3_origin_extension_facts(
    rows: Sequence[Mapping[str, Any]],
    start: int,
    end: int,
    *,
    base3_old_rules_ok: bool,
) -> dict[str, Any]:
    """Recompute the V22 endpoint channel from this candidate's p1/p2.

    The caller supplies the old-rule three-segment result. Production obtains
    it from the already enumerated candidate, while audit rebuilds it against
    the full BSP context. New comparisons add no price tolerance.
    """
    chunk = rows[start:end + 1]
    if len(chunk) < 5 or len(chunk) % 2 == 0:
        return {
            "applied": False,
            "base3_old_rules_ok": bool(base3_old_rules_ok),
            "passed": False,
        }
    if not base3_old_rules_ok:
        return {
            "applied": True,
            "base3_old_rules_ok": False,
            "passed": False,
        }
    up = str(chunk[0]["direction"]) == "up"
    lows = [min(float(row["p1"]), float(row["p2"])) for row in chunk]
    highs = [max(float(row["p1"]), float(row["p2"])) for row in chunk]
    prefix_low = min(lows[:3])
    prefix_high = max(highs[:3])
    candidate_low = min(lows)
    candidate_high = max(highs)
    start_price = float(chunk[0]["p1"])
    end_price = float(chunk[-1]["p2"])
    origin_extreme_in_prefix3 = (
        prefix_low < start_price if up else prefix_high > start_price
    )
    no_later_origin_break = (
        all(value >= prefix_low for value in lows[3:])
        if up
        else all(value <= prefix_high for value in highs[3:])
    )
    prefix_contains_candidate_origin = (
        prefix_low == candidate_low if up else prefix_high == candidate_high
    )
    terminal_is_candidate_extreme = (
        end_price == candidate_high if up else end_price == candidate_low
    )
    passed = bool(
        base3_old_rules_ok
        and origin_extreme_in_prefix3
        and no_later_origin_break
        and prefix_contains_candidate_origin
        and terminal_is_candidate_extreme
    )
    return {
        "applied": True,
        "base3_old_rules_ok": bool(base3_old_rules_ok),
        "origin_extreme_in_prefix3": bool(origin_extreme_in_prefix3),
        "no_later_origin_break": bool(no_later_origin_break),
        "prefix_contains_candidate_origin": bool(prefix_contains_candidate_origin),
        "terminal_is_candidate_extreme": bool(terminal_is_candidate_extreme),
        "prefix3_range": [int(chunk[0]["idx"]), int(chunk[2]["idx"])],
        "prefix3_low": float(prefix_low),
        "prefix3_high": float(prefix_high),
        "candidate_low": float(candidate_low),
        "candidate_high": float(candidate_high),
        "passed": passed,
    }


def build_candidates(
    rows: Sequence[Mapping[str, Any]],
    *,
    endpoint_policy: str = "legacy_compatible",
    use_nine_shortcut: bool = True,
    third_bsp_context: L0ThirdBspContext | None = None,
    apply_third_bsp_gate: bool = True,
    _start_offsets: Sequence[int] | None = None,
    _end_limits: Mapping[int, int] | None = None,
    _apply_reverse_origin_gate: bool = True,
    _segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    _v28_proof_cache: _V28EndpointProofCache | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Enumerate candidates; audits may bound the starts and ends they inspect.

    The production graph uses every start.  A start's admission checks depend
    on its own candidate rows and the unchanged full-source BSP context.
    An audit end limit is inclusive and retains every shorter dependency at
    that start. It does not truncate the full-source structural/BSP context.
    """
    from .l0_movement_classifier import (
        _detect_complete_walk_internal_centers_v2,
        _legal_simple_walk_candidate,
        _l0_v2_hard_structure_violations,
    )
    rule_profile = resolve_endpoint_rule_profile(endpoint_policy)
    if _end_limits is not None and _start_offsets is None:
        raise ValueError("audit end limits require explicit start offsets")
    n = len(rows)
    indices = [int(r["idx"]) for r in rows]
    by_idx = (
        _segment_by_idx
        if _segment_by_idx is not None
        else {int(r["idx"]): r for r in rows}
    )
    bsp_context = third_bsp_context or L0ThirdBspContext(
        rows,
        protect_origin_prefix=rule_profile.protect_origin_prefix,
    )
    # The historical one-witness index is unsound under V4 role reallocation.
    # The replacement proves that *all* selected-role interpretations fail the
    # nine-member rule.  The False mode intentionally bypasses it so bounded
    # equivalence tests compare against the complete V2 parser.
    nine_role_feasibility = (
        V9NineRoleFeasibilityIndex(rows) if use_nine_shortcut else None
    )
    ddgg_rejection = (
        V9UnabsorbableDdggIndex(nine_role_feasibility)
        if nine_role_feasibility is not None else None
    )
    candidates: dict[int, list[dict[str, Any]]] = {}
    reject: Counter[str] = Counter()
    considered = 0
    guard_witnesses: list[dict[str, Any]] = []
    ddgg_witnesses: list[dict[str, Any]] = []
    starts_to_visit = range(n) if _start_offsets is None else _start_offsets
    for start in starts_to_visit:
        first = rows[start]
        up = first["direction"] == "up"
        low, high = float(first["low"]), float(first["high"])
        # Endpoint geometry is separate from the structural/source envelopes.
        first_low = min(float(first["p1"]), float(first["p2"]))
        first_high = max(float(first["p1"]), float(first["p2"]))
        endpoint_low, endpoint_high = first_low, first_high
        # A spanning first seg can exempt the global terminal extreme, but
        # cannot justify ending at a later weaker swing. Compare p2 of the
        # third, fifth, ... same-direction segs; exclude the first seg's
        # inherited extreme, not a fixed recent-bar window or future data.
        relative_low, relative_high = float("inf"), float("-inf")
        post3_low, post3_high = float("inf"), float("-inf")
        prefix3_low: float | None = None
        prefix3_high: float | None = None
        base3_old_rules_ok = False
        end_stop = n if _end_limits is None else min(n, _end_limits.get(start, n - 1) + 1)
        for end in range(start, end_stop):
            last = rows[end]
            low, high = min(low, float(last["low"])), max(high, float(last["high"]))
            length = end - start + 1
            last_low = min(float(last["p1"]), float(last["p2"]))
            last_high = max(float(last["p1"]), float(last["p2"]))
            endpoint_low = min(endpoint_low, last_low)
            endpoint_high = max(endpoint_high, last_high)
            if length == 3:
                prefix3_low = endpoint_low
                prefix3_high = endpoint_high
            bad_start = low < float(first["p1"]) - EPSILON if up else high > float(first["p1"]) + EPSILON
            # Strict mode can stop once the start ceases to be the directional
            # extreme: extending the same candidate can never restore it.
            # The default profile preserves soft three-segment candidates.
            # Longer default candidates have their own full-range endpoint
            # gate below. Explicit strict mode keeps its original semantics.
            if bad_start and rule_profile.require_strict_endpoints:
                break
            if length < 3 or length % 2 == 0:
                continue
            relative_low = min(relative_low, float(last["p2"]))
            relative_high = max(relative_high, float(last["p2"]))
            if length >= 5:
                post3_low = min(post3_low, float(last["p2"]))
                post3_high = max(post3_high, float(last["p2"]))
            favorable = float(last["p2"]) - float(first["p1"])
            favorable = favorable if up else -favorable
            if favorable <= EPSILON:
                continue
            strict_end = abs(float(last["p2"]) - (high if up else low)) <= EPSILON
            strict_start = not bad_start
            first_spans_full_range = False
            last_spans_full_range = False
            if rule_profile.use_legacy_endpoint_rules and length >= 5:
                strict_start = abs(float(first["p1"]) - (endpoint_low if up else endpoint_high)) <= EPSILON
                strict_end = abs(float(last["p2"]) - (endpoint_high if up else endpoint_low)) <= EPSILON
                first_spans_full_range = (
                    abs(first_low - endpoint_low) <= EPSILON
                    and abs(first_high - endpoint_high) <= EPSILON
                )
                last_spans_full_range = (
                    abs(last_low - endpoint_low) <= EPSILON
                    and abs(last_high - endpoint_high) <= EPSILON
                )
            strict = strict_start and strict_end
            if rule_profile.require_strict_endpoints and not strict:
                continue
            ordinary_endpoint_ok = bool(
                strict or first_spans_full_range or last_spans_full_range
            )
            # O(1) admission check from extrema already maintained by this
            # loop. Only materialize detailed evidence for the rare passing
            # channel; do not rescan every long candidate.
            prefix3_extension_possible = bool(
                rule_profile.use_legacy_endpoint_rules
                and length >= 5
                and not ordinary_endpoint_ok
                and base3_old_rules_ok
                and prefix3_low is not None
                and prefix3_high is not None
                and (prefix3_low < float(first["p1"]) if up
                     else prefix3_high > float(first["p1"]))
                and (prefix3_low == endpoint_low if up
                     else prefix3_high == endpoint_high)
                and (float(last["p2"]) == endpoint_high if up
                     else float(last["p2"]) == endpoint_low)
            )
            prefix3_facts = (
                _prefix3_origin_extension_facts(
                    rows,
                    start,
                    end,
                    base3_old_rules_ok=base3_old_rules_ok,
                )
                if prefix3_extension_possible
                else {
                    "applied": bool(length >= 5),
                    "base3_old_rules_ok": bool(base3_old_rules_ok),
                    "passed": False,
                }
            )
            prefix3_extension_ok = bool(
                prefix3_extension_possible and prefix3_facts["passed"]
            )
            if (
                rule_profile.use_legacy_endpoint_rules
                and length >= 5
                and not (ordinary_endpoint_ok or prefix3_extension_ok)
            ):
                reject["long_walk_endpoint_extreme_violation"] += 1
                continue
            relative_extreme = relative_high if up else relative_low
            relative_end_ok = abs(float(last["p2"]) - relative_extreme) <= EPSILON
            post3_extreme = (
                post3_high if up else post3_low
            )
            post3_geometry_possible = bool(
                rule_profile.use_legacy_endpoint_rules
                and length >= 5
                and first_spans_full_range
                and abs(float(last["p2"]) - post3_extreme) <= EPSILON
            )
            if (
                rule_profile.use_legacy_endpoint_rules
                and length >= 5
                and not relative_end_ok
                and not post3_geometry_possible
            ):
                reject["long_walk_relative_terminal_extreme_violation"] += 1
                continue
            considered += 1
            ddgg_proof = ddgg_rejection.witness(start, end) if ddgg_rejection is not None else None
            if ddgg_proof is not None:
                reject["center_dd_gg_overlap_unabsorbable_pair_proof"] += 1
                if len(ddgg_witnesses) < 32:
                    ddgg_witnesses.append({"range": [indices[start], indices[end]], **ddgg_proof})
                continue
            if (
                nine_role_feasibility is not None
                and not nine_role_feasibility.has_nine_clean_role_interpretation(
                    start,
                    end,
                )
            ):
                reject["selected_role_structure_feasibility_proof"] += 1
                if len(guard_witnesses) < 32:
                    guard_witnesses.append(
                        {
                            "range": [indices[start], indices[end]],
                            "proof": "no_clean_selected_role_interpretation",
                        }
                    )
                continue
            candidate = _legal_simple_walk_candidate({"center_id": -1}, indices, by_idx, start, length)
            if candidate is None:
                reject["no_legal_simple_walk"] += 1
                continue
            candidate_rows = rows[start : end + 1]
            post3_exception_facts: dict[str, Any] = {
                "applied": False,
                "passed": False,
            }
            try:
                if (
                    rule_profile.allow_post3_endpoint_exception
                    and length >= 5
                    and not relative_end_ok
                ):
                    post3_exception_facts = (
                        _post3_single_center_endpoint_exception_facts(
                            rows,
                            candidate,
                            third_bsp_context=bsp_context,
                            apply_third_bsp_gate=apply_third_bsp_gate,
                            segment_by_idx=by_idx,
                            proof_cache=_v28_proof_cache,
                        )
                    )
                    if not post3_exception_facts.get("passed"):
                        reject["long_walk_relative_terminal_extreme_violation"] += 1
                        reject["post3_single_center_endpoint_exception_rejected"] += 1
                        continue
                    role_payload = dict(
                        post3_exception_facts.pop("_selected_role_payload")
                    )
                else:
                    role_payload = bsp_context.select_role_interpretation(
                        candidate_rows, apply_bsp_gate=apply_third_bsp_gate,
                        preserve_non_extreme_front_members=(
                            rule_profile.preserve_non_extreme_front_members
                        ),
                    )
            except (KeyError, TypeError, ValueError, IndexError):
                reject["structure_unjudgeable"] += 1
                continue
            failures = _l0_v2_hard_structure_violations(
                candidate,
                segment_by_idx=by_idx,
                policy="ver9",
                role_payload=role_payload,
            )
            if failures is None or failures:
                reject.update(failures or ["structure_unjudgeable"])
                continue
            third_bsp_events = bsp_context.events_for_role_payload(
                candidate_rows=candidate_rows,
                role_payload=role_payload,
            )
            third_bsp_boundary_violations = sorted({
                THIRD_BSP_BOUNDARY_OVERRUN
                for event in third_bsp_events
                if bool(event.get("requires_split"))
                and int(candidate["segment_indices"][-1])
                >= int(event["leave_global_idx"])
            })
            third_bsp_return_events = bsp_context.return_events_for_role_payload(
                candidate_rows=candidate_rows,
                role_payload=role_payload,
            )
            third_bsp_return_violations = (
                [THIRD_BSP_RETURN_TO_CENTER]
                if third_bsp_return_events
                else []
            )
            if apply_third_bsp_gate and (
                third_bsp_boundary_violations or third_bsp_return_violations
            ):
                reject.update(third_bsp_boundary_violations)
                reject.update(third_bsp_return_violations)
                continue
            candidate = dict(candidate)
            candidate.pop("pivot_windows", None)  # Counts remain; no duplicate per-edge payload.
            candidate["favorable_move"] = favorable
            candidate["partition_profile"] = RULE_VERSION
            candidate["third_bsp_events"] = third_bsp_events
            candidate["third_bsp_boundary_violations"] = third_bsp_boundary_violations
            candidate["third_bsp_return_events"] = third_bsp_return_events
            candidate["third_bsp_return_violations"] = third_bsp_return_violations
            candidate["partition_endpoint_status"] = (
                "strict_both_endpoints"
                if strict
                else "allowed_post3_single_center_endpoint_exception"
                if post3_exception_facts.get("passed")
                else "allowed_first_segment_full_range_exception"
                if length >= 5 and first_spans_full_range
                else "allowed_last_segment_full_range_exception"
                if length >= 5 and last_spans_full_range
                else "allowed_prefix3_origin_extension"
                if length >= 5 and prefix3_extension_ok
                else "three_segment_both_endpoints_soft"
                if not strict_start and not strict_end
                else "three_segment_start_extreme_soft"
                if not strict_start
                else "three_segment_terminal_extreme_soft"
            )
            candidate["endpoint_admission_channel"] = (
                "strict_both_endpoints"
                if strict
                else "post3_single_center_endpoint_extension"
                if post3_exception_facts.get("passed")
                else "first_segment_full_range"
                if length >= 5 and first_spans_full_range
                else "last_segment_full_range"
                if length >= 5 and last_spans_full_range
                else "prefix3_origin_extension"
                if length >= 5 and prefix3_extension_ok
                else "three_segment_old_rules"
            )
            candidate["prefix3_origin_extension_used"] = bool(
                length >= 5 and prefix3_extension_ok
            )
            candidate["prefix3_origin_extension_evidence"] = dict(prefix3_facts)
            candidate["post3_single_center_endpoint_exception_used"] = bool(
                post3_exception_facts.get("passed")
            )
            candidate["post3_single_center_endpoint_exception_evidence"] = dict(
                post3_exception_facts
            )
            if rule_profile.use_legacy_endpoint_rules and length >= 5:
                candidate.update({
                    "strict_start_endpoint_is_extreme": strict_start,
                    "strict_end_endpoint_is_extreme": strict_end,
                    "start_is_expected_strict_extreme": strict_start,
                    "end_is_expected_strict_extreme": strict_end,
                    "strict_endpoint_extreme_score": int(strict_start) + int(strict_end),
                    "strict_endpoint_extreme_level": "both_strict" if strict else "one_strict",
                    "first_segment_spans_full_range": first_spans_full_range,
                    "last_segment_spans_full_range": last_spans_full_range,
                    "relative_terminal_is_extreme": relative_end_ok,
                    "relative_terminal_extreme_price": relative_extreme,
                    "relative_terminal_comparison_start_seg_idx": int(rows[start + 2]["idx"]),
                    "relative_terminal_comparison_count": (length - 1) // 2,
                    "relative_terminal_basis": "post_first_same_direction_p2",
                })
            candidates.setdefault(start, []).append(candidate)
            if length == 3:
                base3_old_rules_ok = True
    origin_rejections: list[dict[str, Any]] = []
    origin_gate = rule_profile.allow_reverse_origin_gate and _apply_reverse_origin_gate
    if origin_gate:
        if _start_offsets is None and apply_third_bsp_gate:
            candidates, origin_rejections = _filter_reverse_origin_candidates(rows, candidates)
        else:
            # Audits / source-cut diagnostics may enumerate selected starts only.
            # Complete the shorter-candidate dependency graph inside each needed
            # interval, retaining the full-source BSP context and original idx.
            kept: dict[int, list[dict[str, Any]]] = {}
            for start, options in candidates.items():
                possible = [c for c in options if _possible_reverse_origin_break(
                    rows, start, int(c["end_offset"]))]
                legal_local: dict[int, list[dict[str, Any]]] = {}
                local_rows = []
                if possible:
                    max_end = max(int(c["end_offset"]) for c in possible)
                    local_rows = rows[start:max_end + 1]
                    raw_local, _ = build_candidates(
                        local_rows, endpoint_policy=endpoint_policy,
                        third_bsp_context=bsp_context, apply_third_bsp_gate=True,
                        use_nine_shortcut=use_nine_shortcut,
                        _apply_reverse_origin_gate=False,
                    )
                    legal_local, _ = _filter_reverse_origin_candidates(local_rows, raw_local)
                for c in options:
                    end = int(c["end_offset"])
                    witness = (_reverse_origin_witness_from_graph(
                        local_rows, legal_local, 0, end-start)
                        if _possible_reverse_origin_break(rows, start, end) else None)
                    if witness is not None:
                        origin_rejections.append({"range": [indices[start], indices[end]], **witness})
                    else:
                        kept.setdefault(start, []).append(c)
            candidates = kept
        reject[REVERSE_ORIGIN_FAILURE] += len(origin_rejections)
        if not reject[REVERSE_ORIGIN_FAILURE]:
            del reject[REVERSE_ORIGIN_FAILURE]
    return candidates, {
        "reverse_origin_policy": REVERSE_ORIGIN_POLICY if origin_gate else "not_applied",
        "reverse_origin_gate_applied": origin_gate,
        "reverse_origin_rejected_candidate_count": len(origin_rejections),
        "sample_reverse_origin_witnesses": origin_rejections[:64],
        "endpoint_candidate_count": considered,
        "legal_candidate_count": sum(len(v) for v in candidates.values()),
        "candidate_rejection_counts": dict(reject),
        "sample_upgrade_witnesses": guard_witnesses,
        "sample_unabsorbable_ddgg_witnesses": ddgg_witnesses,
        "unabsorbable_ddgg_shortcut_enabled": ddgg_rejection is not None,
        "unabsorbable_ddgg_proof_count": ddgg_rejection.proof_count if ddgg_rejection is not None else 0,
        "canonical_ddgg_hint_count": ddgg_rejection.raw_proof_count if ddgg_rejection is not None else 0,
        "max_legal_walk_segments": max((int(c["segment_count"]) for v in candidates.values() for c in v), default=0),
        "no_candidate_length_cap": True,
        "nine_shortcut_requested": bool(use_nine_shortcut),
        "nine_shortcut_enabled": bool(nine_role_feasibility is not None),
        "nine_shortcut_disabled_reason": (
            "explicit_complete_v2_equivalence_mode"
            if nine_role_feasibility is None
            else ""
        ),
        "nine_shortcut_is_rejection_only": True,
        "nine_shortcut_semantics": "exact_selected_role_nine_feasibility",
        "third_bsp_gate_applied": bool(apply_third_bsp_gate),
        "third_bsp_gate_semantics": (
            "reject_candidate_overrunning_own_selected_role_reverse_event_or_"
            "containing_confirmed_return_to_own_selected_role_center"
        ),
        "third_bsp_context": "full_confirmed_source_selected_v2_role_centers",
    }


def _nonwalk(rows: Sequence[Mapping[str, Any]], kind: str, reason: str) -> dict[str, Any]:
    values = [int(r["idx"]) for r in rows]
    return {
        "final_unit_id": -1, "label": f"V9.{kind}.{values[0]}-{values[-1]}",
        "unit_type": kind, "source_layer": kind if kind == "historical_prefix_residual" else "ver9_" + kind,
        "start_seg_idx": values[0], "end_seg_idx": values[-1],
        "segment_indices": values, "segment_count": len(values),
        "direction": "up" if float(rows[-1]["p2"]) > float(rows[0]["p1"]) else "down",
        "start_price": float(rows[0]["p1"]), "end_price": float(rows[-1]["p2"]),
        "source_stage1_trend_ids": [], "frozen": False, "is_sure": False,
        "recursive_projection_blocked": True, "unresolved_reason": reason,
        "partition_profile": RULE_VERSION,
        "historical_prefix_excluded": kind == "historical_prefix_residual",
        "boundary_pending_side": "suffix" if kind == "boundary_pending" else "",
        "boundary_pending_reason": reason if kind == "boundary_pending" else "",
    }


def _selected_third_bsp_protections(
    path: PartitionPath,
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    domain: Sequence[Mapping[str, Any]],
    discovery_iteration: int,
) -> list[dict[str, Any]]:
    """Record auditable legal pre-leave cuts for final selected role explanations."""
    protections: list[dict[str, Any]] = []
    for start, end, is_walk in path.edges:
        if not is_walk:
            continue
        candidate = next(
            (
                value
                for value in candidates.get(start, ())
                if int(value["end_offset"]) + 1 == int(end)
            ),
            None,
        )
        if candidate is None:
            continue
        source_indices = [int(value) for value in candidate.get("segment_indices") or []]
        for event in candidate.get("third_bsp_events") or []:
            if not bool(event.get("requires_split")):
                continue
            leave_idx = int(event["leave_global_idx"])
            legal_prefixes = [
                value
                for value in candidates.get(start, ())
                if int(value["end_offset"]) + 1 <= len(domain)
                and int(domain[int(value["end_offset"])]["idx"]) < leave_idx
            ]
            allowed_offsets = sorted(
                {int(value["end_offset"]) + 1 for value in legal_prefixes}
            )
            allowed_global = [
                int(domain[offset - 1]["idx"])
                for offset in allowed_offsets
            ]
            protections.append(
                {
                    "source_candidate_global_indices": source_indices,
                    "source_candidate_start_global_idx": int(source_indices[0]),
                    "source_candidate_end_global_idx": int(source_indices[-1]),
                    "source_walk_direction": str(candidate.get("direction") or ""),
                    "source_center_core_global_indices": [
                        int(value)
                        for value in event.get("center_core_global_indices") or []
                    ],
                    "source_center_member_global_indices": [
                        int(value)
                        for value in event.get("center_member_global_indices") or []
                    ],
                    "source_center_zd": float(event["center_zd"]),
                    "source_center_zg": float(event["center_zg"]),
                    "allowed_cut_after_global_indices": allowed_global,
                    "allowed_end_offsets": allowed_offsets,
                    "selected_cut_after_global_idx": None,
                    "event": dict(event),
                    "discovery_iteration": int(discovery_iteration),
                    "source": "final_selected_candidate_v2_role_chain_evidence_only",
                }
            )
    return protections


def legal_third_bsp_cut_after_indices(
    rows: Sequence[Mapping[str, Any]],
    *,
    source_start_global_idx: int,
    leave_global_idx: int,
    endpoint_policy: str,
    third_bsp_context: L0ThirdBspContext,
    classification_domain_start_global_idx: int | None = None,
    retained_complete_global_edges: frozenset[tuple[int, int]] = frozenset(),
) -> list[int]:
    """Recompute the selection graph's legal endpoints before a BSP leave."""
    evidence_domain = [
        row
        for row in rows
        if int(source_start_global_idx) <= int(row["idx"]) <= int(leave_global_idx)
    ]
    if (
        len(evidence_domain) < 2
        or int(evidence_domain[0]["idx"]) != int(source_start_global_idx)
        or int(evidence_domain[-1]["idx"]) != int(leave_global_idx)
    ):
        return []
    baseline, _diagnostics = build_candidates(
        evidence_domain,
        endpoint_policy=endpoint_policy,
        use_nine_shortcut=False,
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
        _start_offsets=(0,),
    )
    if classification_domain_start_global_idx == source_start_global_idx:
        baseline[0] = [
            candidate
            for candidate in baseline.get(0, ())
            if _left_start_extreme_facts(
                evidence_domain, 0, int(candidate["end_offset"])
            )["start_is_directional_extreme"]
        ]
    baseline_options = [
        candidate
        for candidate in baseline.get(0, ())
        if int(candidate["segment_indices"][-1]) < int(leave_global_idx)
        and all(
            row.get("is_sure") is not False
            for row in evidence_domain[: int(candidate["end_offset"]) + 1]
        )
        and int(candidate["end_offset"]) + 1 < len(evidence_domain)
        and evidence_domain[int(candidate["end_offset"]) + 1].get("is_sure")
        is not False
        and (
            endpoint_policy != "legacy_compatible"
            or str(evidence_domain[int(candidate["end_offset"]) + 1]["direction"])
            != str(candidate["direction"])
        )
    ]
    eligible = {
        int(candidate["segment_indices"][-1]) for candidate in baseline_options
    }
    if endpoint_policy == "legacy_compatible":
        structural, _structural_diagnostics = build_candidates(
            evidence_domain,
            endpoint_policy=endpoint_policy,
            use_nine_shortcut=False,
            third_bsp_context=third_bsp_context,
            apply_third_bsp_gate=True,
            _apply_reverse_origin_gate=False,
        )
        if classification_domain_start_global_idx == source_start_global_idx:
            structural[0] = [
                candidate
                for candidate in structural.get(0, ())
                if _left_start_extreme_facts(
                    evidence_domain, 0, int(candidate["end_offset"])
                )["start_is_directional_extreme"]
            ]
        positions = {int(row["idx"]): position for position, row in enumerate(evidence_domain)}
        local_retained_edges = frozenset(
            (positions[int(start_idx)], positions[int(end_idx)] + 1)
            for start_idx, end_idx in retained_complete_global_edges
            if int(start_idx) in positions and int(end_idx) in positions
        )
        v27_qualified, _reverse_rejections = (
            _v27_extreme_reverse_filtered_graph(
                evidence_domain,
                structural,
                retained_complete_edges=local_retained_edges,
                third_bsp_context=third_bsp_context,
            )
        )
        eligible.update(
            int(candidate["segment_indices"][-1])
            for candidate in v27_qualified.get(0, ())
            if int(candidate["segment_indices"][-1]) < int(leave_global_idx)
        )
    return sorted(eligible)


def _left_start_extreme_facts(
    rows: Sequence[Mapping[str, Any]], start: int, end: int,
) -> dict[str, Any]:
    """Recompute head geometry from THIS level's p1/p2; never inherited ranges."""
    chunk = rows[start:end + 1]
    if not chunk:
        raise ValueError("left-anchor witness must contain source atoms")
    low = min(min(float(row["p1"]), float(row["p2"])) for row in chunk)
    high = max(max(float(row["p1"]), float(row["p2"])) for row in chunk)
    up = str(chunk[0]["direction"]) == "up"
    expected = low if up else high
    return {
        "start_is_directional_extreme": abs(float(chunk[0]["p1"]) - expected) <= EPSILON,
        "start_seg_idx": int(chunk[0]["idx"]),
        "evidence_end_seg_idx": int(chunk[-1]["idx"]),
        "direction": "up" if up else "down",
        "start_price": float(chunk[0]["p1"]),
        "expected_start_price": expected,
        "block_low": low, "block_high": high,
        "price_basis": "same_level_p1_p2",
    }


def _select_left_extreme_anchor(
    rows: Sequence[Mapping[str, Any]],
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
) -> tuple[int, list[dict[str, Any]], dict[str, Any]]:
    """Find the earliest structurally evidenced head, not the best solvable suffix.

    Only the first classification boundary has this extra start requirement.
    Full candidate legality was established by build_candidates. We recompute
    its start geometry here. Stop at the earliest qualifying source position,
    regardless of what DP will do to its suffix. Never cross an unconfirmed
    interior source gap. With no evidenced anchor, retain the entire domain:
    existing tail/hard-failure logic decides its state; no all-prefix escape.
    """
    confirmed_end = next(
        (i for i, row in enumerate(rows) if row.get("is_sure") is False), len(rows)
    )
    rejected_starts: list[dict[str, Any]] = []
    for start in sorted(candidates):
        if start >= confirmed_end:
            break
        options = sorted(
            (candidate for candidate in candidates[start]
             if int(candidate["end_offset"]) < confirmed_end),
            key=lambda candidate: int(candidate["end_offset"]),
        )
        eligible: list[dict[str, Any]] = []
        evidence: dict[str, Any] | None = None
        for candidate in options:
            end = int(candidate["end_offset"])
            if int(candidate["start_offset"]) != start or not start <= end < len(rows):
                raise ValueError("left-anchor candidate offsets do not match source")
            facts = _left_start_extreme_facts(rows, start, end)
            if facts["start_is_directional_extreme"]:
                eligible.append(dict(candidate))
                if evidence is None:
                    evidence = facts
        if eligible:
            return start, eligible, {
                "policy": LEFT_BOUNDARY_POLICY,
                "status": "shifted_to_extreme" if start else "physical_start_is_extreme",
                "anchor_start_seg_idx": int(rows[start]["idx"]),
                "anchor_price": float(rows[start]["p1"]),
                "anchor_offset_within_confirmed_domain": start,
                "shortest_legal_witness": evidence,
                "eligible_first_candidate_count": len(eligible),
                "non_extreme_first_candidates_removed": len(options) - len(eligible),
                "earlier_candidate_starts_rejected": rejected_starts,
                "scan_stopped_before_unconfirmed_idx": (
                    int(rows[confirmed_end]["idx"]) if confirmed_end < len(rows) else None
                ),
                "selection_uses_suffix_solvability": False,
                "retry_later_anchor_on_partition_failure": False,
            }
        if options:
            rejected_starts.append({
                "start_seg_idx": int(rows[start]["idx"]),
                "legal_candidate_count": len(options),
                "shortest_witness": _left_start_extreme_facts(
                    rows, start, int(options[0]["end_offset"])
                ),
                "reason": "all_legal_candidates_have_non_extreme_start",
            })
    return 0, [], {
        "policy": LEFT_BOUNDARY_POLICY,
        "status": "no_source_confirmed_extreme_anchor_yet",
        "anchor_start_seg_idx": None, "anchor_price": None,
        "anchor_offset_within_confirmed_domain": 0,
        "shortest_legal_witness": None,
        "eligible_first_candidate_count": 0,
        "earlier_candidate_starts_rejected": rejected_starts,
        "scan_stopped_before_unconfirmed_idx": (
            int(rows[confirmed_end]["idx"]) if confirmed_end < len(rows) else None
        ),
        "selection_uses_suffix_solvability": False,
        "retry_later_anchor_on_partition_failure": False,
    }


def _confirmed_head_options(
    rows: Sequence[Mapping[str, Any]],
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    start: int,
    *,
    unconfirmed_physical_tail: bool,
    require_reverse_successor: bool = False,
) -> list[dict[str, Any]]:
    """Apply the same source-confirmation boundary used by completed walks."""
    options: list[dict[str, Any]] = []
    for raw in candidates.get(start, ()):
        candidate = dict(raw)
        end = int(candidate["end_offset"])
        if any(row.get("is_sure") is False for row in rows[start:end + 1]):
            continue
        if end + 1 < len(rows) and rows[end + 1].get("is_sure") is False:
            continue
        if end + 1 == len(rows) and unconfirmed_physical_tail:
            continue
        if require_reverse_successor and (
            end + 1 >= len(rows)
            or str(rows[end + 1]["direction"]) == str(candidate["direction"])
        ):
            continue
        options.append(candidate)
    return sorted(options, key=lambda candidate: int(candidate["end_offset"]))


def _rightmost_origin_boundary(
    rows: Sequence[Mapping[str, Any]],
    witness: Mapping[str, Any],
) -> tuple[int, dict[str, Any]]:
    start = int(witness["start_offset"])
    end = int(witness["end_offset"])
    chunk = rows[start:end + 1]
    facts = _left_start_extreme_facts(rows, start, end)
    expected = float(facts["expected_start_price"])
    direction = str(chunk[0]["direction"])
    positions = [
        start + offset
        for offset, row in enumerate(chunk)
        if str(row["direction"]) == direction
        and abs(float(row["p1"]) - expected) <= EPSILON
    ]
    if not positions:
        raise RuntimeError("head-only witness has no same-direction origin boundary")
    position = max(positions)
    return position, {
        "witness_range": [int(chunk[0]["idx"]), int(chunk[-1]["idx"])],
        "witness_segment_count": int(len(chunk)),
        "witness_direction": direction,
        "witness_endpoint_admission_channel": str(
            witness.get("endpoint_admission_channel") or ""
        ),
        "witness_prefix3_origin_extension_used": bool(
            witness.get("prefix3_origin_extension_used")
        ),
        "failed_gate": "head_anchor_directional_extreme_only",
        "old_anchor_seg_idx": int(chunk[0]["idx"]),
        "old_anchor_price": float(chunk[0]["p1"]),
        "directional_origin_extreme_price": expected,
        "matching_same_direction_boundary_seg_indices": [
            int(rows[value]["idx"]) for value in positions
        ],
        "selected_new_anchor_seg_idx": int(rows[position]["idx"]),
        "selected_new_anchor_price": float(rows[position]["p1"]),
        "selection": "shortest_head_only_witness_then_rightmost_equal_origin_boundary",
    }


def _resolve_dynamic_head_anchor(
    rows: Sequence[Mapping[str, Any]],
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    diagnostics: Mapping[str, Any],
    *,
    endpoint_policy: str,
    third_bsp_context: L0ThirdBspContext,
    unconfirmed_physical_tail: bool,
) -> tuple[int, dict[int, list[dict[str, Any]]], dict[str, Any], dict[str, Any]]:
    """Resolve the first historical anchor and rebuild after every V22 move."""
    current_rows = rows
    current_candidates = {
        int(start): [dict(candidate) for candidate in options]
        for start, options in candidates.items()
    }
    current_diagnostics = dict(diagnostics)
    # Preserve the established historical initialization. V22 starts from the
    # anchor selected by that rule; it does not reinterpret an earlier soft
    # three-segment candidate as a new historical anchor.
    initial_start, initial_heads, legacy = _select_left_extreme_anchor(
        rows, candidates
    )
    if not initial_heads:
        legacy.update({
            "policy": LEFT_BOUNDARY_POLICY,
            "head_anchor_original": None,
            "head_anchor_relocated": None,
            "head_anchor_relocation_witness": [],
            "historical_prefix_range": None,
            "relocation_count": 0,
        })
        retained = {
            int(start): [dict(candidate) for candidate in options]
            for start, options in current_candidates.items()
        }
        retained[0] = []
        return 0, retained, current_diagnostics, legacy

    total_offset = initial_start
    if initial_start:
        current_rows = rows[initial_start:]
        current_candidates, current_diagnostics = build_candidates(
            current_rows,
            endpoint_policy=endpoint_policy,
            third_bsp_context=third_bsp_context,
            apply_third_bsp_gate=True,
        )
    original_anchor = {
        "seg_idx": int(current_rows[0]["idx"]),
        "price": float(current_rows[0]["p1"]),
        "source_offset": int(total_offset),
    }
    relocations: list[dict[str, Any]] = []
    head_candidates: list[dict[str, Any]] = [
        dict(candidate) for candidate in initial_heads
    ] if not initial_start else []
    status = "physical_start_is_extreme" if not initial_start else "shifted_to_first_legal_source_start"

    while current_rows:
        options = _confirmed_head_options(
            current_rows,
            current_candidates,
            0,
            unconfirmed_physical_tail=unconfirmed_physical_tail,
            require_reverse_successor=endpoint_policy == "legacy_compatible",
        )
        if not options:
            head_candidates = []
            status = "relocated_anchor_has_no_complete_candidate" if relocations else "no_source_confirmed_candidate_at_anchor"
            break
        witness = next(
            (
                candidate
                for candidate in options
                if not _left_start_extreme_facts(
                    current_rows, 0, int(candidate["end_offset"])
                )["start_is_directional_extreme"]
            ),
            None,
        )
        if witness is None:
            head_candidates = options
            status = "relocated_to_extreme" if relocations else status
            break
        new_start, witness_evidence = _rightmost_origin_boundary(
            current_rows, witness
        )
        if new_start <= 0:
            head_candidates = []
            status = "head_relocation_did_not_advance"
            break
        witness_evidence["relocation_iteration"] = len(relocations) + 1
        relocations.append(witness_evidence)
        total_offset += new_start
        current_rows = current_rows[new_start:]
        current_candidates, current_diagnostics = build_candidates(
            current_rows,
            endpoint_policy=endpoint_policy,
            third_bsp_context=third_bsp_context,
            apply_third_bsp_gate=True,
        )

    relocated_anchor = (
        {
            "seg_idx": int(current_rows[0]["idx"]),
            "price": float(current_rows[0]["p1"]),
            "source_offset": int(total_offset),
        }
        if relocations and current_rows
        else None
    )
    historical_range = (
        [int(rows[0]["idx"]), int(rows[total_offset - 1]["idx"])]
        if total_offset
        else None
    )
    evidence = {
        "policy": LEFT_BOUNDARY_POLICY,
        "status": status,
        "anchor_start_seg_idx": int(current_rows[0]["idx"]) if current_rows else None,
        "anchor_price": float(current_rows[0]["p1"]) if current_rows else None,
        "anchor_offset_within_confirmed_domain": int(total_offset),
        "head_anchor_original": original_anchor,
        "head_anchor_relocated": relocated_anchor,
        "head_anchor_relocation_witness": relocations,
        "historical_prefix_range": historical_range,
        "relocation_count": int(len(relocations)),
        "eligible_first_candidate_count": int(len(head_candidates)),
        "scan_stopped_before_unconfirmed_idx": next(
            (int(row["idx"]) for row in current_rows if row.get("is_sure") is False),
            None,
        ),
        "selection_uses_suffix_solvability": False,
        "retry_later_anchor_on_partition_failure": False,
    }
    return total_offset, current_candidates, current_diagnostics, evidence


def _validated_deferred_selection_offsets(
    prefix: Sequence[tuple[int, int]],
    *,
    domain: Sequence[Mapping[str, Any]],
    completed_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    completion_confirmations: Mapping[tuple[int, int], Mapping[str, Any]],
) -> tuple[tuple[int, int], ...]:
    """Map a global completed-edge prefix to offsets without creating evidence."""
    if not domain:
        raise RuntimeError(
            "deferred_completion_selection_rejected: empty classification domain"
        )
    index_to_offset = {
        int(row["idx"]): position for position, row in enumerate(domain)
    }
    if int(prefix[0][0]) != int(domain[0]["idx"]):
        raise RuntimeError(
            "deferred_completion_selection_rejected: prefix does not start at "
            f"cold domain head {int(domain[0]['idx'])}"
        )
    offsets: list[tuple[int, int]] = []
    expected_start = 0
    prior_direction = ""
    for position, (global_start, global_end) in enumerate(prefix):
        if global_start not in index_to_offset or global_end not in index_to_offset:
            raise RuntimeError(
                "deferred_completion_selection_rejected: prefix edge "
                f"{global_start}-{global_end} is outside the current domain"
            )
        start = index_to_offset[global_start]
        end = index_to_offset[global_end] + 1
        if start != expected_start or end <= start:
            expected_idx: int | str = (
                int(domain[expected_start]["idx"])
                if expected_start < len(domain)
                else "<after-domain-end>"
            )
            raise RuntimeError(
                "deferred_completion_selection_rejected: prefix is not contiguous; "
                f"edge {position} starts at {global_start}, expected {expected_idx}"
            )
        matching = [
            candidate
            for candidate in completed_candidates.get(start, ())
            if int(candidate["end_offset"]) + 1 == end
        ]
        directions = {str(candidate.get("direction") or "") for candidate in matching}
        if not matching or directions - {"up", "down"} or len(directions) != 1:
            raise RuntimeError(
                "deferred_completion_selection_rejected: requested edge is not one "
                f"unambiguous real completed edge {global_start}-{global_end}"
            )
        direction = next(iter(directions))
        if prior_direction == direction:
            raise RuntimeError(
                "deferred_completion_selection_rejected: completed edge directions "
                f"do not alternate at {global_start}-{global_end}"
            )
        if (start, end) not in completion_confirmations:
            raise RuntimeError(
                "deferred_completion_selection_rejected: requested edge lacks current "
                f"completion confirmation {global_start}-{global_end}"
            )
        offsets.append((start, end))
        expected_start = end
        prior_direction = direction
    return tuple(offsets)


def classify_l0_whole_priority(
    source: Sequence[Mapping[str, Any]], *, symbol: str = "", base_level: str = "L0",
    endpoint_policy: str | None = None,
    fixed_classification_head: bool = False,
) -> dict[str, Any]:
    """Build V9 root L0 output without running any staged V8 partition code."""
    from .l0_movement_classifier import (
        _block_to_final_unit, _validate_l0_same_level_final_units,
        _detect_complete_walk_internal_centers_v2, _l0_v2_hard_structure_violations,
        confirm_l1_segments_from_l0_same_level_walks,
    )
    started = perf_counter()
    policy = endpoint_policy or selected_endpoint_policy()
    requested_selection_prefix = active_completion_selection_prefix(base_level)
    rule_profile = resolve_endpoint_rule_profile(policy)
    enable_pending_reverse_v39 = (
        rule_profile.allow_terminal_pending_reverse_confirmation
    )
    rows = same_level_geometry_rows(
        normalize_source(source), base_level=base_level, endpoint_policy=policy,
    )
    from .v26_tail_scope import resolve_tail_scope, retained_source_edge_matches
    tail_scope = resolve_tail_scope(rows, base_level)
    tail_scope_resolved = bool(
        tail_scope is not None and tail_scope.get("status") == "resolved"
    )
    if policy not in {"legacy_compatible", "strict"}:
        raise ValueError("invalid endpoint policy")
    if policy != "legacy_compatible":
        # V26 source-closure semantics are scoped to the default profile.
        # Explicit strict remains byte-for-byte on its historical head/solver.
        tail_scope = None
        tail_scope_resolved = False
    by_idx = {int(r["idx"]): r for r in rows}
    # Mutable atoms at physical edges are fixed source facts, not solver options.
    left = 0
    if tail_scope_resolved:
        scoped_head = int(tail_scope.get("classification_domain_start_seg_idx") or 0)
        scoped_positions = [
            position for position, row in enumerate(rows)
            if int(row["idx"]) == scoped_head
        ]
        if len(scoped_positions) != 1:
            tail_scope_resolved = False
            tail_scope = dict(tail_scope or {})
            tail_scope.update(status="scope_unresolved")
            tail_scope.setdefault("errors", []).append(
                "classification_domain_start_not_present_after_normalization"
            )
        else:
            left = scoped_positions[0]
    while left < len(rows) and rows[left].get("is_sure") is False:
        left += 1
    right = len(rows)
    while right > left and rows[right - 1].get("is_sure") is False:
        right -= 1
    units: list[dict[str, Any]] = []
    if left == len(rows) and rows:
        all_unconfirmed_origin_extreme = (
            not rule_profile.require_extreme_forming_origin
            or _candidate_start_is_directional_p1_p2_extreme(
                rows,
                {
                    "start_offset": 0,
                    "end_offset": len(rows) - 1,
                    "direction": str(rows[0].get("direction") or ""),
                },
            )
        )
        if all_unconfirmed_origin_extreme:
            units.append(
                _nonwalk(
                    rows, "boundary_pending", "all_input_atoms_unconfirmed"
                )
            )
        else:
            blocked = _nonwalk(
                rows,
                "residual",
                "confirmed_tail_hard_failure_not_pending",
            )
            blocked.update(
                forming_kind="blocked_suffix",
                completion_state="blocked",
                label="V9.blocked_suffix",
                hard_structure_violations=[
                    FORMING_ORIGIN_FAILURE,
                    "no_legal_rightmost_forming_partition",
                ],
            )
            units.append(blocked)
        left = right = len(rows)
    elif left:
        units.append(_nonwalk(rows[:left], "historical_prefix_residual", "unconfirmed_physical_prefix"))
    domain = rows[left:right]
    third_bsp_context = L0ThirdBspContext(
        rows,
        protect_origin_prefix=rule_profile.protect_origin_prefix,
    )
    v28_endpoint_proof_cache = _new_v28_endpoint_proof_cache(
        rows,
        third_bsp_context=third_bsp_context,
        segment_by_idx=by_idx,
    )
    candidates, diagnostics = build_candidates(
        domain,
        endpoint_policy=policy,
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
        _segment_by_idx=by_idx,
        _v28_proof_cache=v28_endpoint_proof_cache,
    )
    # Resolve the historical head before DP. Every relocation is supported by
    # the shortest complete candidate which has already passed endpoint,
    # relative-terminal, role, BSP and reverse-origin gates; then rebuild all
    # candidates and roles from the new anchor.
    if tail_scope_resolved or fixed_classification_head:
        first_start = 0
        left_anchor = {
            "policy": (
                "pending_only_frozen_frontier_head"
                if fixed_classification_head and not tail_scope_resolved
                else "v26_frozen_v24_classification_head"
            ),
            "head_anchor_original": int(domain[0]["idx"]) if domain else None,
            "head_anchor_relocated": False,
            "head_anchor_relocation_witness": None,
            "fixed_classification_head": bool(fixed_classification_head),
            "historical_prefix_range": (
                [int(rows[0]["idx"]), int(rows[left - 1]["idx"])]
                if left else []
            ),
        }
    else:
        first_start, candidates, diagnostics, left_anchor = _resolve_dynamic_head_anchor(
            domain,
            candidates,
            diagnostics,
            endpoint_policy=policy,
            third_bsp_context=third_bsp_context,
            unconfirmed_physical_tail=right < len(rows),
        )
    if first_start:
        left += first_start
        prefix = _nonwalk(rows[:left], "historical_prefix_residual",
                          "clipped_history_before_dynamic_directional_extreme_anchor")
        prefix["left_anchor_evidence"] = dict(left_anchor)
        for field in (
            "head_anchor_original",
            "head_anchor_relocated",
            "head_anchor_relocation_witness",
            "historical_prefix_range",
        ):
            prefix[field] = left_anchor.get(field)
        units = [prefix]
        domain = rows[left:right]
    if (
        left
        and units
        and str(units[0].get("unit_type") or "") == "historical_prefix_residual"
    ):
        # The persisted prefix can combine a physical unconfirmed prefix with
        # the V22 relocation prefix. Report the actual excluded source range,
        # not the helper's already-clipped domain coordinates.
        left_anchor["historical_prefix_range"] = [
            int(rows[0]["idx"]), int(rows[left - 1]["idx"])
        ]
        units[0]["left_anchor_evidence"] = dict(left_anchor)
        for field in (
            "head_anchor_original",
            "head_anchor_relocated",
            "head_anchor_relocation_witness",
            "historical_prefix_range",
        ):
            units[0][field] = left_anchor.get(field)
    if (
        tail_scope is not None
        and str(tail_scope.get("status") or "") == "new_level"
        and policy == "legacy_compatible"
        and domain
    ):
        # A level that did not exist in the frozen baseline has no historical
        # cut to preserve.  Resolve its dynamic legal head first, then bind the
        # whole current domain as the V26 source-closure window.
        new_level_head = int(domain[0]["idx"])
        tail_scope.update(
            status="resolved",
            window_start_seg_idx=new_level_head,
            classification_domain_start_seg_idx=new_level_head,
        )
        tail_scope.setdefault("scope_evidence", {}).update(
            new_level=True,
            new_level_head_seg_idx=new_level_head,
            source_closure=True,
        )
        scope_evidence = tail_scope.get("scope_evidence") or {}
        cold_full_initialization = bool(
            scope_evidence.get("cold_full_initialization")
        )
        rule_change_rebaseline = bool(
            scope_evidence.get("rule_change_rebaseline")
        )
        if cold_full_initialization or rule_change_rebaseline:
            # This is the unpartitioned current domain, not a prior formal cut.
            # It provides a physical scope boundary for independent audit.
            tail_scope["baseline_window_edges"] = [{
                "start_seg_idx": new_level_head,
                "end_seg_idx": int(rows[-1]["idx"]),
                "unit_type": "boundary_pending",
                "direction": "",
                "basis": (
                    "cold_current_input_unpartitioned_domain"
                    if cold_full_initialization
                    else "rule_change_current_input_unpartitioned_domain"
                ),
            }]
            tail_scope["scope_evidence"].update(
                original_tail_completed_walk_count=0,
                original_tail_pending_count=1,
            )
        tail_scope_resolved = True
    frozen_frontier_head = bool(
        fixed_classification_head
        and policy == "legacy_compatible"
        and left_anchor.get("policy") == "pending_only_frozen_frontier_head"
    )
    # The directional-start gate belongs to the historical head. A frozen
    # pending frontier is an ordinary later start whose position cannot move.
    # Keep all candidate endpoint, role and reverse-origin hard gates there.
    if not frozen_frontier_head:
        candidates[0] = [
            dict(candidate)
            for candidate in candidates.get(0, ())
            if _left_start_extreme_facts(
                domain, 0, int(candidate["end_offset"])
            )["start_is_directional_extreme"]
        ]
    # V24 remains the comparison path.  V27 independently rebuilds structural
    # candidates with the old reverse filter disabled, then applies its ordered
    # endpoint -> reverse-origin -> formed-reverse confirmation policy.
    structure_candidates, _v27_raw_structure_diagnostics = build_candidates(
        domain,
        endpoint_policy=policy,
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
        _apply_reverse_origin_gate=False,
        _segment_by_idx=by_idx,
        _v28_proof_cache=v28_endpoint_proof_cache,
    )
    if not frozen_frontier_head:
        structure_candidates[0] = [
            dict(candidate)
            for candidate in structure_candidates.get(0, ())
            if _left_start_extreme_facts(
                domain, 0, int(candidate["end_offset"])
            )["start_is_directional_extreme"]
        ]
    diagnostics["left_boundary_anchor"] = left_anchor
    terminal_open_index = V9OpenRolePrefixIndex(
        domain,
        preserve_non_extreme_front_members=(
            rule_profile.preserve_non_extreme_front_members
        ),
    )
    terminal_nine_index = V9NineRoleFeasibilityIndex(domain) if domain else None
    terminal_ddgg_index = (
        V9UnabsorbableDdggIndex(terminal_nine_index)
        if terminal_nine_index is not None else None
    )
    # Completed walks require confirmed source atoms and, when present,
    # a confirmed successor. An interior source gap remains an explicit
    # failure; it cannot create an unconfirmed walk to the left of the tail.
    unconfirmed_prefix = [0]
    for row in domain:
        unconfirmed_prefix.append(unconfirmed_prefix[-1] + int(row.get("is_sure") is False))
    candidates = {
        start: [candidate for candidate in options
                if unconfirmed_prefix[int(candidate["end_offset"]) + 1] == unconfirmed_prefix[start]
                and (int(candidate["end_offset"]) + 1 == len(domain)
                     or domain[int(candidate["end_offset"]) + 1].get("is_sure") is not False)]
        for start, options in candidates.items()
    }
    if policy == "legacy_compatible":
        # Confirmed source atoms do not imply a completed parent movement.
        # Input exhaustion cannot stand in for a reverse boundary witness.
        candidates = {
            start: [candidate for candidate in options
                    if int(candidate["end_offset"]) + 1 < len(domain)
                    and str(domain[int(candidate["end_offset"]) + 1]["direction"])
                    != str(candidate["direction"])]
            for start, options in candidates.items()
        }
    # A false successor cannot confirm the preceding walk. Keep its still
    # unconfirmed part in the SAME terminal unit, not a second pending walk.
    if right < len(rows):
        candidates = {
            start: [candidate for candidate in options
                    if int(candidate["end_offset"]) + 1 < len(domain)]
            for start, options in candidates.items()
        }
    v29_q0_candidates, _v29_q0_reverse_rejections = (
        _v27_extreme_reverse_filtered_graph(
            domain,
            structure_candidates,
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
            proof_cache=v28_endpoint_proof_cache,
        )
    )
    (
        v27_qualified_structure_candidates,
        v27_reverse_rejections,
        v30_qualification_witnesses,
    ) = _v30_three_seg_strict_successor_qualified_graph(
        domain,
        structure_candidates,
        v29_q0_candidates,
        third_bsp_context=third_bsp_context,
        segment_by_idx=by_idx,
        proof_cache=v28_endpoint_proof_cache,
    )
    v30_strict_seed_graph = _v30_q0_survivor_graph(
        v29_q0_candidates, v27_qualified_structure_candidates
    )
    v47_member_overlap_boundaries: dict[
        tuple[int, int], dict[str, Any]
    ] = {}
    v27_completed_candidates, v27_completion_confirmations = (
        _v27_completed_candidate_graph(
            domain,
            v27_qualified_structure_candidates,
            allow_strict_successor_confirmation=(
                rule_profile.allow_strict_successor_confirmation
            ),
            strict_confirmation_graph=v30_strict_seed_graph,
            strict_successor_qualification_witnesses=(
                v30_qualification_witnesses
            ),
            allow_legal_reverse_origin_break_confirmation=(
                rule_profile.allow_legal_reverse_origin_break_confirmation
            ),
            allow_reverse_third_bsp_completion=(
                rule_profile.allow_reverse_third_bsp_completion
            ),
            allow_same_direction_third_bsp_return_completion=(
                rule_profile.allow_same_direction_third_bsp_return_completion
            ),
            allow_origin_prefix_member_overlap_completion=(
                rule_profile.allow_origin_prefix_member_overlap_completion
            ),
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
            proof_cache=v28_endpoint_proof_cache,
            member_overlap_boundary_sink=v47_member_overlap_boundaries,
        )
    )

    def terminal_allowed(start: int) -> bool:
        known = domain[start:]
        physical_tail = rows[left + start :]
        if any(row.get("is_sure") is False for row in known):
            return False  # An unconfirmed interior source is not physical tail growth.
        if (
            rule_profile.require_extreme_forming_origin
            and physical_tail
            and not _candidate_start_is_directional_p1_p2_extreme(
                physical_tail,
                {
                    "start_offset": 0,
                    "end_offset": len(physical_tail) - 1,
                    "direction": str(physical_tail[0].get("direction") or ""),
                },
            )
        ):
            return False
        if (policy == "legacy_compatible" and _reverse_origin_witness_from_graph(
                domain, candidates, start, len(domain)-1,
                include_break_at_end=True) is not None):
            return False  # A known complete reverse break is not an unfinished A.
        if terminal_open_index.witness(start, len(domain) - 1) is not None:
            return False  # All admissible open role frontiers are already blocked.
        if (
            terminal_ddgg_index is not None
            and stable_terminal_unabsorbable_ddgg_witness(
                domain,
                start_offset=start,
                end_offset=len(domain) - 1,
                witness_index=terminal_ddgg_index,
            )
            is not None
        ):
            return False
        # Only explicit strict mode makes a displaced start irreversible.
        # Under the default V20 rule, a future terminal atom can still become
        # the directional end extreme and complete this forming walk.
        if policy == "strict" and len(known) >= 4:
            up = str(known[0]["direction"]) == "up"
            extreme = (min(float(row["low"]) for row in known) if up
                       else max(float(row["high"]) for row in known))
            if abs(float(known[0]["p1"]) - extreme) > EPSILON:
                return False
        if len(known) >= 5 and len(known) % 2:
            # Same selected-role nine/hidden-span predicate as the full
            # parser, a necessary-only precheck, not a new pending rule.
            if terminal_nine_index is not None and not terminal_nine_index.has_nine_clean_role_interpretation(start, len(domain) - 1):
                return False
            roles = _detect_complete_walk_internal_centers_v2(
                known,
                policy="ver9",
                preserve_non_extreme_front_members=(
                    rule_profile.preserve_non_extreme_front_members
                ),
            )
            if roles.get("valid") and _l0_v2_hard_structure_violations(
                {"segment_indices": [int(row["idx"]) for row in known]},
                segment_by_idx=by_idx, policy="ver9", role_payload=roles,
            ):
                return False
        return True

    v26_terminal_cache: dict[int, bool] = {}

    def v26_physical_terminal_allowed(start: int) -> bool:
        """Run V27-qualified physical-suffix hard gates before selection."""
        if start in v26_terminal_cache:
            return v26_terminal_cache[start]
        known = domain[start:]
        physical_tail = rows[left + start :]
        allowed = bool(known) and not any(
            row.get("is_sure") is False for row in known
        )
        if (
            allowed
            and rule_profile.require_extreme_forming_origin
            and physical_tail
            and not _candidate_start_is_directional_p1_p2_extreme(
                physical_tail,
                {
                    "start_offset": 0,
                    "end_offset": len(physical_tail) - 1,
                    "direction": str(physical_tail[0].get("direction") or ""),
                },
            )
        ):
            allowed = False
        if allowed and _reverse_origin_witness_from_graph(
            domain,
            v27_qualified_structure_candidates,
            start,
            len(domain) - 1,
            include_break_at_end=True,
        ) is not None:
            allowed = False
        if allowed and terminal_open_index.witness(
            start, len(domain) - 1
        ) is not None:
            allowed = False
        if (
            allowed
            and terminal_ddgg_index is not None
            and stable_terminal_unabsorbable_ddgg_witness(
                domain,
                start_offset=start,
                end_offset=len(domain) - 1,
                witness_index=terminal_ddgg_index,
            ) is not None
        ):
            allowed = False
        if allowed and len(known) >= 5 and len(known) % 2:
            if (
                terminal_nine_index is not None
                and not terminal_nine_index.has_nine_clean_role_interpretation(
                    start, len(domain) - 1
                )
            ):
                allowed = False
            else:
                known_roles = _detect_complete_walk_internal_centers_v2(
                    known,
                    policy="ver9",
                    preserve_non_extreme_front_members=(
                        rule_profile.preserve_non_extreme_front_members
                    ),
                )
                if (
                    known_roles.get("valid")
                    and _l0_v2_hard_structure_violations(
                        {
                            "segment_indices": [
                                int(row["idx"]) for row in known
                            ]
                        },
                        segment_by_idx=by_idx,
                        policy="ver9",
                        role_payload=known_roles,
                    )
                ):
                    allowed = False
        if allowed and physical_tail:
            if recompute_v27_reverse_origin_witness(
                physical_tail,
                third_bsp_context=third_bsp_context,
                endpoint_policy=policy,
                include_break_at_end=True,
            ) is not None:
                allowed = False
            if allowed and V9OpenRolePrefixIndex(
                physical_tail,
                preserve_non_extreme_front_members=(
                    rule_profile.preserve_non_extreme_front_members
                ),
            ).witness() is not None:
                allowed = False
            if (
                allowed
                and stable_terminal_unabsorbable_ddgg_witness(physical_tail)
                is not None
            ):
                allowed = False
            if (
                allowed
                and all(row.get("is_sure") is not False for row in physical_tail)
                and len(physical_tail) >= 5
                and len(physical_tail) % 2
            ):
                roles = _detect_complete_walk_internal_centers_v2(
                    physical_tail,
                    policy="ver9",
                    preserve_non_extreme_front_members=(
                        rule_profile.preserve_non_extreme_front_members
                    ),
                )
                if roles.get("valid") and _l0_v2_hard_structure_violations(
                    {"segment_indices": [int(row["idx"]) for row in physical_tail]},
                    segment_by_idx=by_idx,
                    policy="ver9",
                    role_payload=roles,
                ):
                    allowed = False
            if (
                allowed
                and rule_profile.prefer_long_forming_tail
                and not _forming_tail_third_bsp_facts(
                physical_tail,
                third_bsp_context=third_bsp_context,
                preserve_non_extreme_front_members=True,
                )["passed"]
            ):
                allowed = False
        v26_terminal_cache[start] = bool(allowed)
        return bool(allowed)

    if enable_pending_reverse_v39 and right == len(rows):
        v27_completed_candidates, v27_completion_confirmations = (
            _v27_completed_candidate_graph(
                domain,
                v27_qualified_structure_candidates,
                allow_strict_successor_confirmation=(
                    rule_profile.allow_strict_successor_confirmation
                ),
                strict_confirmation_graph=v30_strict_seed_graph,
                strict_successor_qualification_witnesses=(
                    v30_qualification_witnesses
                ),
                allow_legal_reverse_origin_break_confirmation=(
                    rule_profile.allow_legal_reverse_origin_break_confirmation
                ),
                allow_reverse_third_bsp_completion=(
                    rule_profile.allow_reverse_third_bsp_completion
                ),
                allow_same_direction_third_bsp_return_completion=(
                    rule_profile.allow_same_direction_third_bsp_return_completion
                ),
                allow_origin_prefix_member_overlap_completion=(
                    rule_profile.allow_origin_prefix_member_overlap_completion
                ),
                allow_terminal_pending_reverse_confirmation=(
                    rule_profile.allow_terminal_pending_reverse_confirmation
                ),
                raw_structure_graph=structure_candidates,
                terminal_physical_end_offset=len(domain) - 1,
                terminal_pending_allowed=v26_physical_terminal_allowed,
                third_bsp_context=third_bsp_context,
                segment_by_idx=by_idx,
                proof_cache=v28_endpoint_proof_cache,
                member_overlap_boundary_sink=v47_member_overlap_boundaries,
            )
        )

    formed_live_cache: dict[tuple[int, int], bool] = {}

    def v26_formed_live_allowed(
        start: int, candidate: Mapping[str, Any]
    ) -> bool:
        """A legal whole shape at the physical right, lacking only confirmation."""
        key = (int(start), int(candidate.get("end_offset", -1)))
        if key in formed_live_cache:
            return formed_live_cache[key]
        end = int(candidate.get("end_offset", -1))
        allowed = bool(
            end + 1 == len(domain)
            and right == len(rows)
            and all(row.get("is_sure") is not False for row in domain[start:])
            and v26_physical_terminal_allowed(start)
        )
        formed_live_cache[key] = allowed
        return allowed

    v24_path = minimum_completed_prefix_path(
        len(domain), candidates, terminal_allowed=terminal_allowed
    )
    terminal_solution_found = v24_path is not None
    path = v24_path
    if path is None:
        # Keep an explicit failed suffix if no legal forming interpretation
        # exists. Never hide historical hard conflicts in a giant pending.
        path = _furthest_completed_prefix_path(len(domain), candidates)
    baseline_path = path
    v26_window_start: int | None = None
    v26_window_enforced = False
    selected_terminal_kind = ""
    selected_retained_complete_edges: set[tuple[int, int]] = set()
    selected_retained_evidence: dict[tuple[int, int], dict[str, Any]] = {}

    def selection_candidate_graph() -> dict[int, list[dict[str, Any]]]:
        merged: dict[int, list[dict[str, Any]]] = {
            int(start): [dict(candidate) for candidate in options]
            for start, options in candidates.items()
        }
        for start, options in v27_qualified_structure_candidates.items():
            known = {
                int(candidate["end_offset"])
                for candidate in merged.get(int(start), ())
            }
            for candidate in options:
                if int(candidate["end_offset"]) not in known:
                    merged.setdefault(int(start), []).append(dict(candidate))
        return merged

    def candidate_for_edge(start: int, end: int) -> Mapping[str, Any]:
        for graph in (v27_qualified_structure_candidates, candidates):
            for candidate in graph.get(start, ()):
                if int(candidate["end_offset"]) + 1 == end:
                    return candidate
        raise KeyError(f"missing candidate for edge {start}:{end}")

    def edge_evidence(edge: tuple[int, int, bool]) -> dict[str, Any]:
        start, end, is_walk = edge
        direction = ""
        if is_walk:
            direction = str(candidate_for_edge(start, end)["direction"])
        return {
            "start_offset": int(start),
            "end_offset_exclusive": int(end),
            "start_seg_idx": int(domain[start]["idx"]) if start < len(domain) else None,
            "end_seg_idx": (
                int(domain[end - 1]["idx"])
                if is_walk and end > start
                else int(rows[-1]["idx"])
                if not is_walk and rows
                else None
            ),
            "unit_type": "walk" if is_walk else "boundary_pending",
            "direction": direction,
            "includes_unconfirmed_physical_tail": bool(
                not is_walk and right < len(rows)
            ),
        }

    tail_window_optimization: dict[str, Any] = {
        "rule": "tail_source_closure_structural_completion",
        "status": "unchanged",
        "reason": "not_applicable",
        "window_unit_limit": 3,
        "window_count_basis": "last_three_completed_walks_plus_following_pending",
        "completion_policy": (
            "earliest_legal_completion_evidence_including_third_bsp_and_confirmed_return"
            if policy == "legacy_compatible"
            else "opposite_same_level_formed_structure_or_strict_successor_confirmed_reverse_with_three_seg_strict_successor_qualification"
        ),
        "window_includes_boundary_pending": False,
        "window_expanded_left": False,
        "physical_suffix_hard_gate_checked_before_selection": True,
        "baseline_path_source": "same_candidate_graph_v24_solver",
        "baseline_solution_found": bool(terminal_solution_found),
        "baseline_unit_count": int(len(path.edges)),
        "classification_domain_start_seg_idx": (
            int(domain[0]["idx"]) if domain else None
        ),
        "classification_domain_end_seg_idx": (
            int(domain[-1]["idx"]) if domain else None
        ),
        "window_start_offset": None,
        "window_start_seg_idx": None,
        "window_end_seg_idx": int(rows[-1]["idx"]) if rows else None,
        "prefix_edge_count": 0,
        "prefix_unchanged": True,
        "baseline_window_edges": [],
        "selected_window_edges": [],
        "baseline_path_edges": [],
        "selected_path_edges": [],
        "candidate_count_before_terminal_extreme_gate": 0,
        "candidate_count_after_terminal_extreme_gate": 0,
        "rejected_nonterminal_extreme_candidate_count": 0,
        "v27_reverse_origin_rejected_candidate_count": len(
            v27_reverse_rejections
        ),
        "scope_status": (
            str(tail_scope.get("status")) if tail_scope is not None else "not_injected"
        ),
        "scope_evidence": dict((tail_scope or {}).get("scope_evidence") or {}),
        "scope_errors": list((tail_scope or {}).get("errors") or []),
    }
    scoped_baseline_path_evidence: list[dict[str, Any]] | None = None
    selection_prefix_offsets: tuple[tuple[int, int], ...] = ()
    selection_prefix_consumed = False
    if requested_selection_prefix is not None:
        scope_evidence = dict((tail_scope or {}).get("scope_evidence") or {})
        if policy != "legacy_compatible":
            raise RuntimeError(
                "deferred_completion_selection_rejected: strict endpoint policy"
            )
        if fixed_classification_head:
            raise RuntimeError(
                "deferred_completion_selection_rejected: fixed classification head"
            )
        if (
            not tail_scope_resolved
            or tail_scope is None
            or str(tail_scope.get("status") or "") != "resolved"
            or not unpartitioned_full_history_scope(scope_evidence)
        ):
            raise RuntimeError(
                "deferred_completion_selection_rejected: selection requires an "
                "verified unfrozen full-history scope"
            )
        if (
            tail_scope.get("fixed_prefix_edges")
            or tail_scope.get("fixed_historical_prefix_units")
            or tail_scope.get("errors")
            or tail_scope.get("retained_source_edges")
        ):
            raise RuntimeError(
                "deferred_completion_selection_rejected: frozen or retained scope"
            )
    v26_levels = {"L0", "L1", "L2", "L3"}
    if tail_scope is not None and not tail_scope_resolved:
        tail_window_optimization.update(
            status="scope_unresolved",
            reason="verified_source_closure_scope_unresolved",
        )
    elif tail_scope_resolved and policy == "legacy_compatible" and domain:
        index_to_offset = {
            int(row["idx"]): position for position, row in enumerate(domain)
        }
        v26_window_seg_idx = int(tail_scope.get("window_start_seg_idx") or 0)
        scope_errors: list[str] = []
        if v26_window_seg_idx not in index_to_offset:
            scope_errors.append("window_start_not_in_classification_domain")
            v26_window_start = None
        else:
            v26_window_start = index_to_offset[v26_window_seg_idx]
        fixed_prefix: list[tuple[int, int, bool]] = []
        retained_complete_edges: set[tuple[int, int]] = set()
        accepted_retained_source_edges: list[dict[str, Any]] = []
        retained_source_rejected_count = 0
        prior_direction = ""
        expected_start = 0
        for raw_edge in tail_scope.get("fixed_prefix_edges") or []:
            start_idx = int(raw_edge["start_seg_idx"])
            end_idx = int(raw_edge["end_seg_idx"])
            if start_idx not in index_to_offset or end_idx not in index_to_offset:
                scope_errors.append("fixed_prefix_edge_not_in_current_domain")
                continue
            start = index_to_offset[start_idx]
            end = index_to_offset[end_idx] + 1
            if start != expected_start:
                scope_errors.append("fixed_prefix_not_contiguous_from_classification_head")
            matching = [
                candidate
                for candidate in candidates.get(start, ())
                if int(candidate["end_offset"]) + 1 == end
                and str(candidate["direction"]) == str(raw_edge.get("direction") or "")
            ]
            if len(matching) != 1:
                scope_errors.append("fixed_prefix_edge_not_legal_in_current_candidate_graph")
            direction = str(raw_edge.get("direction") or "")
            if prior_direction and direction == prior_direction:
                scope_errors.append("fixed_prefix_directions_do_not_alternate")
            fixed_prefix.append((start, end, True))
            expected_start = end
            prior_direction = direction
        if v26_window_start is not None and expected_start != v26_window_start:
            scope_errors.append("fixed_prefix_does_not_end_at_source_closure_boundary")
        for retained in tail_scope.get("retained_source_edges") or []:
            if not retained_source_edge_matches(rows, retained, base_level):
                retained_source_rejected_count += 1
                continue
            start_idx = int(retained["start_seg_idx"])
            end_idx = int(retained["end_seg_idx"])
            if start_idx not in index_to_offset or end_idx not in index_to_offset:
                retained_source_rejected_count += 1
                continue
            start = index_to_offset[start_idx]
            end = index_to_offset[end_idx] + 1
            matching = [
                candidate
                for candidate in candidates.get(start, ())
                if int(candidate["end_offset"]) + 1 == end
                and str(candidate["direction"]) == str(retained["direction"])
            ]
            if len(matching) != 1:
                retained_source_rejected_count += 1
                continue
            retained_complete_edges.add((start, end))
            accepted_retained_source_edges.append(dict(retained))
            selected_retained_evidence[(start, end)] = dict(retained)
        v29_q0_candidates, _v29_q0_reverse_rejections = (
            _v27_extreme_reverse_filtered_graph(
                domain,
                structure_candidates,
                third_bsp_context=third_bsp_context,
                segment_by_idx=by_idx,
                proof_cache=v28_endpoint_proof_cache,
            )
        )
        (
            v29_natural_qualified_candidates,
            _v30_natural_reverse_rejections,
            _v30_natural_qualification_witnesses,
        ) = _v30_three_seg_strict_successor_qualified_graph(
            domain,
            structure_candidates,
            v29_q0_candidates,
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
            proof_cache=v28_endpoint_proof_cache,
        )
        v29_natural_qualified_edges = frozenset(
            (int(start), int(candidate["end_offset"]) + 1)
            for start, options in v29_natural_qualified_candidates.items()
            for candidate in options
        )
        (
            v27_qualified_structure_candidates,
            v27_reverse_rejections,
            v30_qualification_witnesses,
        ) = _v30_three_seg_strict_successor_qualified_graph(
            domain,
            structure_candidates,
            v29_q0_candidates,
            retained_complete_edges=frozenset(retained_complete_edges),
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
            proof_cache=v28_endpoint_proof_cache,
        )
        v30_strict_seed_graph = _v30_q0_survivor_graph(
            v29_q0_candidates, v27_qualified_structure_candidates
        )
        v27_completed_candidates, v27_completion_confirmations = (
            _v27_completed_candidate_graph(
                domain,
                v27_qualified_structure_candidates,
                retained_complete_edges=frozenset(retained_complete_edges),
                allow_strict_successor_confirmation=(
                    rule_profile.allow_strict_successor_confirmation
                ),
                delayed_reverse_eligible_edges=v29_natural_qualified_edges,
                strict_confirmation_graph=v30_strict_seed_graph,
                strict_successor_qualification_witnesses=(
                    v30_qualification_witnesses
                ),
                allow_legal_reverse_origin_break_confirmation=(
                    rule_profile.allow_legal_reverse_origin_break_confirmation
                ),
                allow_reverse_third_bsp_completion=(
                    rule_profile.allow_reverse_third_bsp_completion
                ),
                allow_same_direction_third_bsp_return_completion=(
                    rule_profile.allow_same_direction_third_bsp_return_completion
                ),
                allow_origin_prefix_member_overlap_completion=(
                    rule_profile.allow_origin_prefix_member_overlap_completion
                ),
                allow_terminal_pending_reverse_confirmation=(
                    enable_pending_reverse_v39 and right == len(rows)
                ),
                raw_structure_graph=structure_candidates,
                terminal_physical_end_offset=(
                    len(domain) - 1 if right == len(rows) else None
                ),
                terminal_pending_allowed=v26_physical_terminal_allowed,
                third_bsp_context=third_bsp_context,
                segment_by_idx=by_idx,
                proof_cache=v28_endpoint_proof_cache,
                member_overlap_boundary_sink=v47_member_overlap_boundaries,
            )
        )
        v26_terminal_cache.clear()
        formed_live_cache.clear()
        if scope_errors:
            tail_window_optimization.update(
                status="scope_unresolved",
                reason="fixed_prefix_validation_failed",
                scope_errors=(
                    list(tail_window_optimization["scope_errors"]) + scope_errors
                ),
            )
        else:
            if requested_selection_prefix is not None:
                if int(v26_window_start) != 0:
                    raise RuntimeError(
                        "deferred_completion_selection_rejected: cold solver window "
                        "does not start at the classification domain head"
                    )
                selection_prefix_offsets = _validated_deferred_selection_offsets(
                    requested_selection_prefix,
                    domain=domain,
                    completed_candidates=v27_completed_candidates,
                    completion_confirmations=v27_completion_confirmations,
                )
            fallback_window_edges: list[tuple[int, int, bool]] = []
            fallback_valid = True
            fallback_expected = int(v26_window_start)
            fallback_terminal_kind = ""
            for raw_edge in tail_scope.get("baseline_window_edges") or []:
                start_idx = int(raw_edge["start_seg_idx"])
                end_idx = int(raw_edge["end_seg_idx"])
                if start_idx not in index_to_offset or end_idx not in index_to_offset:
                    fallback_valid = False
                    break
                start = index_to_offset[start_idx]
                end = index_to_offset[end_idx] + 1
                is_walk = str(raw_edge.get("unit_type") or "") == "walk"
                if start != fallback_expected:
                    fallback_valid = False
                    break
                if is_walk:
                    if not any(
                        int(candidate["end_offset"]) + 1 == end
                        and str(candidate["direction"])
                        == str(raw_edge.get("direction") or "")
                        for candidate in candidates.get(start, ())
                    ):
                        fallback_valid = False
                        break
                else:
                    if (
                        str(raw_edge.get("unit_type") or "") != "boundary_pending"
                        or end != len(domain)
                        or not v26_physical_terminal_allowed(start)
                    ):
                        fallback_valid = False
                        break
                    fallback_terminal_kind = "raw_pending"
                fallback_window_edges.append((start, end, is_walk))
                fallback_expected = end
            fallback_valid = bool(
                fallback_valid
                and fallback_window_edges
                and fallback_expected == len(domain)
            )
            optimized_window, window_counts = _v26_structural_completion_path(
                len(domain),
                v27_completed_candidates,
                structure_candidates=v27_qualified_structure_candidates,
                domain=domain,
                window_start=int(v26_window_start),
                prior_direction=prior_direction,
                formed_live_allowed=v26_formed_live_allowed,
                raw_pending_allowed=v26_physical_terminal_allowed,
                retained_complete_edges=frozenset(retained_complete_edges),
                member_overlap_completed_edges=frozenset(
                    v47_member_overlap_boundaries
                ),
                third_bsp_context=third_bsp_context,
                segment_by_idx=by_idx,
                proof_cache=v28_endpoint_proof_cache,
                candidates_already_endpoint_qualified=True,
                structure_domain_reaches_physical_tail=right == len(rows),
                prefer_long_forming_tail=rule_profile.prefer_long_forming_tail,
                selection_prefix=selection_prefix_offsets,
            )
            if requested_selection_prefix is not None and optimized_window is None:
                raise RuntimeError(
                    "deferred_completion_selection_rejected: requested completed "
                    "prefix has no legal suffix under the original tail gates"
                )
            selection_prefix_consumed = requested_selection_prefix is not None
            selected_terminal_kind = str(
                window_counts.get("selected_terminal_kind") or ""
            )
            tail_window_optimization.update(window_counts)
            baseline_window_diagnostic = [
                dict(edge) for edge in tail_scope.get("baseline_window_edges") or []
            ]
            prefix_evidence = [edge_evidence(edge) for edge in fixed_prefix]
            scoped_baseline_path_evidence = prefix_evidence + baseline_window_diagnostic
            tail_window_optimization.update(
                baseline_path_source=(
                    "cold_current_input_unpartitioned_domain"
                    if (tail_scope.get("scope_evidence") or {}).get("cold_full_initialization")
                    else "rule_change_current_input_unpartitioned_domain"
                    if (tail_scope.get("scope_evidence") or {}).get("rule_change_rebaseline")
                    else "frozen_v24_manifest_verified_source_closure"
                ),
                baseline_unit_count=len(scoped_baseline_path_evidence),
                window_includes_boundary_pending=any(
                    str(edge.get("unit_type") or "") == "boundary_pending"
                    for edge in baseline_window_diagnostic
                ),
                window_start_offset=int(v26_window_start),
                window_start_seg_idx=int(v26_window_seg_idx),
                prefix_edge_count=len(fixed_prefix),
                window_left_predecessor_direction=prior_direction,
                baseline_window_edges=baseline_window_diagnostic,
                source_closure_expanded_lower_window=bool(
                    (tail_scope.get("scope_evidence") or {}).get(
                        "expanded_for_higher_target_sources"
                    )
                ),
                retained_source_edges=[
                    dict(edge) for edge in accepted_retained_source_edges
                ],
                retained_source_edge_count=len(retained_complete_edges),
                retained_source_edge_rejected_count=retained_source_rejected_count,
            )
            if optimized_window is None:
                blocked_edge = (int(v26_window_start), len(domain), False)
                blocked_path_edges = tuple(fixed_prefix) + (blocked_edge,)
                path = PartitionPath(
                    blocked_path_edges,
                    len(domain) - int(v26_window_start),
                    len(fixed_prefix),
                    _path_endpoint_penalty(
                        fixed_prefix, selection_candidate_graph()
                    ),
                )
                selected_terminal_kind = "blocked_suffix"
                tail_window_optimization.update(
                    status="scope_unresolved",
                    reason="no_hard_clean_structural_completion_path_in_source_closure",
                    selected_window_edges=[edge_evidence(blocked_edge)],
                    unresolved_kept_frozen_v24_partition=False,
                )
            else:
                combined_edges = tuple(fixed_prefix) + optimized_window.edges
                path = PartitionPath(
                    combined_edges,
                    optimized_window.unresolved_segment_count,
                    sum(1 for _start, _end, is_walk in combined_edges if is_walk),
                    _path_endpoint_penalty(
                        combined_edges, selection_candidate_graph()
                    ),
                )
                v26_window_enforced = True
                selected_retained_complete_edges = {
                    (start, end)
                    for start, end, is_walk in optimized_window.edges
                    if is_walk and (start, end) in retained_complete_edges
                }
                tail_window_optimization.update(
                    status="applied",
                    reason="source_closure_repartitioned_by_structural_completion",
                    selected_window_edges=[
                        edge_evidence(edge) for edge in optimized_window.edges
                    ],
                )
    elif policy != "legacy_compatible":
        tail_window_optimization["reason"] = "strict_policy_preserved"
    elif str(base_level).upper() not in v26_levels:
        tail_window_optimization["reason"] = "outside_formal_execution_levels_l0_to_l3"
    elif not domain:
        tail_window_optimization["reason"] = (
            "all_input_atoms_unconfirmed"
            if rows and left == len(rows)
            else "empty_classification_domain"
        )
    elif not terminal_solution_found:
        prefix_edges, baseline_window_edges = (
            _split_last_three_completed_plus_pending(path.edges)
        )
        v26_window_start = int(baseline_window_edges[0][0])
        selected_terminal_kind = (
            "raw_pending"
            if any(not is_walk for _start, _end, is_walk in baseline_window_edges)
            else ""
        )
        prior_direction = ""
        if prefix_edges:
            prefix_start, prefix_end, prefix_is_walk = prefix_edges[-1]
            if not prefix_is_walk:
                raise RuntimeError("V26 fixed prefix cannot end with a nonwalk edge")
            prefix_candidate = next(
                candidate for candidate in candidates.get(prefix_start, ())
                if int(candidate["end_offset"]) + 1 == prefix_end
            )
            prior_direction = str(prefix_candidate["direction"])
        tail_window_optimization.update(
            status="window_unresolved",
            reason="v24_baseline_has_no_legal_forming_partition",
            window_includes_boundary_pending=any(
                not is_walk for _start, _end, is_walk in baseline_window_edges
            ),
            window_start_offset=int(v26_window_start),
            window_start_seg_idx=int(domain[v26_window_start]["idx"]),
            prefix_edge_count=int(len(prefix_edges)),
            window_left_predecessor_direction=prior_direction,
            baseline_window_edges=[
                edge_evidence(edge) for edge in baseline_window_edges
            ],
            selected_window_edges=[
                edge_evidence(edge) for edge in baseline_window_edges
            ],
        )
    elif path.edges:
        prefix_edges, baseline_window_edges = (
            _split_last_three_completed_plus_pending(path.edges)
        )
        v26_window_start = int(baseline_window_edges[0][0])
        prior_direction = ""
        if prefix_edges:
            prefix_start, prefix_end, prefix_is_walk = prefix_edges[-1]
            if not prefix_is_walk:
                raise RuntimeError("V26 fixed prefix cannot end with a nonwalk edge")
            prefix_candidate = next(
                candidate for candidate in candidates.get(prefix_start, ())
                if int(candidate["end_offset"]) + 1 == prefix_end
            )
            prior_direction = str(prefix_candidate["direction"])
        optimized_window, window_counts = _v26_structural_completion_path(
            len(domain),
            v27_completed_candidates,
            structure_candidates=v27_qualified_structure_candidates,
            domain=domain,
            window_start=v26_window_start,
            prior_direction=prior_direction,
            formed_live_allowed=v26_formed_live_allowed,
            raw_pending_allowed=v26_physical_terminal_allowed,
            member_overlap_completed_edges=frozenset(
                v47_member_overlap_boundaries
            ),
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
            proof_cache=v28_endpoint_proof_cache,
            candidates_already_endpoint_qualified=True,
            structure_domain_reaches_physical_tail=right == len(rows),
            prefer_long_forming_tail=rule_profile.prefer_long_forming_tail,
        )
        selected_terminal_kind = str(
            window_counts.get("selected_terminal_kind") or ""
        )
        tail_window_optimization.update(window_counts)
        tail_window_optimization.update({
            "window_includes_boundary_pending": any(
                not is_walk for _start, _end, is_walk in baseline_window_edges
            ),
            "window_start_offset": int(v26_window_start),
            "window_start_seg_idx": int(domain[v26_window_start]["idx"]),
            "prefix_edge_count": int(len(prefix_edges)),
            "window_left_predecessor_direction": prior_direction,
            "baseline_window_edges": [
                edge_evidence(edge) for edge in baseline_window_edges
            ],
        })
        if optimized_window is None:
            blocked_edge = (int(v26_window_start), len(domain), False)
            blocked_path_edges = tuple(prefix_edges) + (blocked_edge,)
            path = PartitionPath(
                blocked_path_edges,
                len(domain) - int(v26_window_start),
                len(prefix_edges),
                _path_endpoint_penalty(
                    prefix_edges, selection_candidate_graph()
                ),
            )
            selected_terminal_kind = "blocked_suffix"
            tail_window_optimization.update(
                status="window_unresolved",
                reason="no_hard_clean_extreme_completion_path_inside_fixed_window",
                selected_window_edges=[edge_evidence(blocked_edge)],
            )
        else:
            combined_edges = prefix_edges + optimized_window.edges
            v26_window_enforced = True
            path = PartitionPath(
                combined_edges,
                optimized_window.unresolved_segment_count,
                sum(1 for _start, _end, is_walk in combined_edges if is_walk),
                _path_endpoint_penalty(
                    combined_edges, selection_candidate_graph()
                ),
            )
            changed = tuple(optimized_window.edges) != baseline_window_edges
            tail_window_optimization.update(
                status="applied" if changed else "unchanged",
                reason=(
                    "window_repartitioned_with_terminal_extreme_completion"
                    if changed
                    else "v24_window_already_satisfies_terminal_extreme_completion"
                ),
                selected_window_edges=[
                    edge_evidence(edge) for edge in optimized_window.edges
                ],
            )
    else:
        tail_window_optimization["reason"] = "empty_v24_path"
    if requested_selection_prefix is not None:
        if not selection_prefix_consumed:
            raise RuntimeError(
                "deferred_completion_selection_rejected: selection was not consumed "
                "by the cold structural solver"
            )
        tail_window_optimization.update(
            deferred_completion_selection_applied=True,
            deferred_completion_selection_prefix=[
                [int(start), int(end)]
                for start, end in requested_selection_prefix
            ],
        )
    tail_window_optimization["baseline_path_edges"] = (
        scoped_baseline_path_evidence
        if scoped_baseline_path_evidence is not None
        else [edge_evidence(edge) for edge in baseline_path.edges]
    )
    tail_window_optimization["selected_path_edges"] = [
        edge_evidence(edge) for edge in path.edges
    ]
    tail_window_optimization["selected_terminal_kind"] = selected_terminal_kind
    for position, (start, end, is_walk) in enumerate(path.edges):
        witness = v27_completion_confirmations.get((start, end)) if is_walk else None
        if (
            witness is not None
            and witness.get("confirmation_channel") in {
                "terminal_pending_reverse_no_extreme",
                "terminal_reverse_third_bsp_pending",
                "terminal_short_reverse_origin_break",
            }
        ):
            next_edge = (
                path.edges[position + 1]
                if position + 1 < len(path.edges) else None
            )
            if next_edge != (end, len(domain), False):
                raise RuntimeError(
                    "terminal pending reverse completion lost its exact pending suffix"
                )
    if completion_frontier_capture_active(base_level):
        compact_completed_edges: list[dict[str, Any]] = []
        emitted_edges: set[tuple[int, int, str]] = set()
        for graph_start in sorted(v27_completed_candidates):
            for candidate in sorted(
                v27_completed_candidates[graph_start],
                key=lambda value: int(value["end_offset"]),
            ):
                graph_end = int(candidate["end_offset"]) + 1
                direction = str(candidate.get("direction") or "")
                edge_identity = (int(graph_start), graph_end, direction)
                if edge_identity in emitted_edges:
                    continue
                emitted_edges.add(edge_identity)
                witness = v27_completion_confirmations.get(
                    (int(graph_start), graph_end)
                )
                confirming_idx = None
                if witness is not None:
                    raw_confirming_idx = (
                        witness.get("confirmation_effective_seg_idx")
                        or (witness.get("reverse_structure_range") or [None])[-1]
                    )
                    if raw_confirming_idx is not None:
                        confirming_idx = int(raw_confirming_idx)
                compact_completed_edges.append({
                    "start_seg_idx": int(domain[graph_start]["idx"]),
                    "end_seg_idx": int(domain[graph_end - 1]["idx"]),
                    "direction": direction,
                    "start_price": float(domain[graph_start]["p1"]),
                    "end_price": float(domain[graph_end - 1]["p2"]),
                    "completion_channel": (
                        str(witness.get("confirmation_channel") or "")
                        if witness is not None else ""
                    ),
                    "completion_confirming_seg_idx": confirming_idx,
                })
        compact_selected_path: list[dict[str, Any]] = []
        for selected_start, selected_end, selected_is_walk in path.edges:
            selected_direction = (
                str(candidate_for_edge(selected_start, selected_end)["direction"])
                if selected_is_walk else ""
            )
            compact_selected_path.append({
                "start_seg_idx": int(domain[selected_start]["idx"]),
                "end_seg_idx": int(domain[selected_end - 1]["idx"]),
                "is_walk": bool(selected_is_walk),
                "direction": selected_direction,
            })
        emit_completion_frontier(base_level, {
            "base_level": str(base_level).upper(),
            "domain_start_seg_idx": (
                int(domain[0]["idx"]) if domain else None
            ),
            "domain_end_seg_idx": (
                int(domain[-1]["idx"]) if domain else None
            ),
            "completed_edges": compact_completed_edges,
            "selected_path": compact_selected_path,
        })
    tail_start = right
    for start, _end, is_walk in path.edges:
        if not is_walk:
            tail_start = left + start
            break
    boundary_protections = _selected_third_bsp_protections(
        path,
        selection_candidate_graph() if policy == "legacy_compatible" else candidates,
        domain=domain,
        discovery_iteration=0,
    )
    selected_walk_end_offsets = {
        int(end) for _start, end, is_walk in path.edges if is_walk
    }
    for protection in boundary_protections:
        selected_offsets = sorted(
            selected_walk_end_offsets.intersection(
                int(value) for value in protection["allowed_end_offsets"]
            )
        )
        protection["selected_cut_after_global_idx"] = (
            int(domain[selected_offsets[0] - 1]["idx"])
            if selected_offsets else None
        )
        protection["requirement_satisfied"] = bool(selected_offsets)
    asof = int(rows[-1]["idx"]) if rows else None
    for start, end, walk in path.edges:
        chunk = domain[start:end]
        if not walk:
            continue  # One physical suffix is appended after all complete walks.
        candidate = candidate_for_edge(start, end)
        retained_historical_cut = (
            (start, end) in selected_retained_complete_edges
        )
        strict_tail_endpoint = _candidate_terminal_is_directional_p1_p2_extreme(
            domain, candidate
        )
        post3_tail_facts = (
            _post3_single_center_endpoint_exception_facts(
                domain,
                candidate,
                third_bsp_context=third_bsp_context,
                segment_by_idx=by_idx,
                proof_cache=v28_endpoint_proof_cache,
            )
            if policy == "legacy_compatible" and not strict_tail_endpoint
            else {"applied": False, "passed": False}
        )
        tail_endpoint_qualified = bool(
            strict_tail_endpoint or post3_tail_facts.get("passed")
        )
        qualified_by_strict_successor = bool(
            candidate.get("qualified_by_strict_successor")
        )
        if (
            v26_window_enforced
            and v26_window_start is not None
            and start >= v26_window_start
            and not tail_endpoint_qualified
            and not qualified_by_strict_successor
            and not retained_historical_cut
        ):
            raise RuntimeError(
                f"V28 selected endpoint-ineligible completed tail candidate "
                f"{chunk[0]['idx']}-{chunk[-1]['idx']}"
            )
        unit = _block_to_final_unit(unit_id=len(units), label=f"V9.{chunk[0]['idx']}-{chunk[-1]['idx']}",
                                   source_layer="ver9_whole_priority", source_stage1_trend_ids=[],
                                   block=candidate, segment_by_idx=by_idx, frozen=False)
        comparison = chunk[2::2] if policy == "legacy_compatible" and len(chunk) >= 5 else []
        prices = [float(row["p2"]) for row in comparison]
        relative_extreme = (
            max(prices) if chunk[0]["direction"] == "up" else min(prices)
        ) if prices else None
        relative_ok = bool(
            relative_extreme is None
            or abs(float(chunk[-1]["p2"]) - relative_extreme) <= EPSILON
        )
        global_exception_facts = (
            _post3_single_center_endpoint_exception_facts(
                domain,
                candidate,
                third_bsp_context=third_bsp_context,
                segment_by_idx=by_idx,
                proof_cache=v28_endpoint_proof_cache,
            )
            if policy == "legacy_compatible" and len(chunk) >= 5 and not relative_ok
            else {"applied": False, "passed": False}
        )
        if global_exception_facts.get("passed"):
            role_payload = dict(global_exception_facts["_selected_role_payload"])
        elif policy == "legacy_compatible" and len(chunk) >= 5 and not relative_ok:
            raise RuntimeError(
                f"V28 selected non-relative terminal without endpoint exception {unit['label']}"
            )
        elif not strict_tail_endpoint and post3_tail_facts.get("passed"):
            role_payload = dict(post3_tail_facts["_selected_role_payload"])
        else:
            role_payload = third_bsp_context.select_role_interpretation(
                chunk,
                preserve_non_extreme_front_members=(
                    policy == "legacy_compatible"
                ),
            )
        # Final commit uses the SAME validator; do not trust the DP's cached verdict.
        violations = _l0_v2_hard_structure_violations(
            unit,
            segment_by_idx=by_idx,
            policy="ver9",
            role_payload=role_payload,
        )
        if violations != []:
            raise RuntimeError(f"V9 selected illegal candidate {unit['label']}: {violations}")
        third_bsp_events = third_bsp_context.events_for_role_payload(
            candidate_rows=chunk,
            role_payload=role_payload,
        )
        third_bsp_boundary_violations = sorted({
            THIRD_BSP_BOUNDARY_OVERRUN
            for event in third_bsp_events
            if bool(event.get("requires_split"))
            and int(chunk[-1]["idx"]) >= int(event["leave_global_idx"])
        })
        third_bsp_return_events = third_bsp_context.return_events_for_role_payload(
            candidate_rows=chunk,
            role_payload=role_payload,
        )
        third_bsp_return_violations = (
            [THIRD_BSP_RETURN_TO_CENTER]
            if third_bsp_return_events
            else []
        )
        if third_bsp_boundary_violations or third_bsp_return_violations:
            raise RuntimeError(
                f"V9 selected third-BSP violation {unit['label']}: "
                f"{third_bsp_boundary_violations + third_bsp_return_violations}"
            )
        if policy == "legacy_compatible" and len(chunk) >= 5:
            unit["relative_terminal_witness"] = {
                "basis": "post_first_same_direction_p2",
                "excluded_first_seg_idx": int(chunk[0]["idx"]),
                "comparison_seg_indices": [int(row["idx"]) for row in comparison],
                "comparison_prices": prices,
                "directional_extreme_price": relative_extreme,
                "extreme_seg_indices": [int(row["idx"]) for row in comparison
                                        if abs(float(row["p2"]) - relative_extreme) <= EPSILON],
                "end_is_relative_extreme": relative_ok,
            }
            unit["post3_single_center_endpoint_exception_used"] = bool(
                global_exception_facts.get("passed")
            )
            unit["post3_single_center_endpoint_exception_evidence"] = {
                key: value
                for key, value in global_exception_facts.items()
                if key != "_selected_role_payload"
            }
        in_v27_window = bool(
            v26_window_enforced
            and v26_window_start is not None
            and start >= v26_window_start
        )
        origin_witness = (
            recompute_v27_reverse_origin_witness(
                chunk,
                third_bsp_context=third_bsp_context,
                endpoint_policy=policy,
            )
            if in_v27_window and not retained_historical_cut
            else recompute_reverse_origin_witness(
                chunk,
                third_bsp_context=third_bsp_context,
                endpoint_policy=policy,
            )
        )
        if origin_witness is not None:
            raise RuntimeError(f"V9 selected reverse-origin-crossing candidate {unit['label']}: {origin_witness}")
        unit["reverse_origin_audit"] = {
            "rule": REVERSE_ORIGIN_POLICY,
            "applied": policy == "legacy_compatible" and len(chunk) >= 7,
            "passed": True,
            "witness": None,
        }
        confirmation_witness = v27_completion_confirmations.get((start, end))
        if in_v27_window and not retained_historical_cut and confirmation_witness is None:
            raise RuntimeError(
                f"V27 selected walk without formed reverse structure confirmation "
                f"{chunk[0]['idx']}-{chunk[-1]['idx']}"
            )
        unit.update({
            "is_sure": all(r.get("is_sure", True) for r in chunk),
            "endpoint_admission_channel": str(
                candidate.get("endpoint_admission_channel") or ""
            ),
            "prefix3_origin_extension_used": bool(
                candidate.get("prefix3_origin_extension_used")
            ),
            "prefix3_origin_extension_evidence": dict(
                candidate.get("prefix3_origin_extension_evidence") or {}
            ),
            "post3_single_center_endpoint_exception_used": bool(
                global_exception_facts.get("passed")
            ),
            "post3_single_center_endpoint_exception_evidence": {
                key: value
                for key, value in global_exception_facts.items()
                if key != "_selected_role_payload"
            },
            "tail_endpoint_qualification": {
                "strict_directional_p1_p2_extreme": strict_tail_endpoint,
                "post3_single_center_exception": {
                    key: value
                    for key, value in post3_tail_facts.items()
                    if key != "_selected_role_payload"
                },
                "qualified": tail_endpoint_qualified,
            },
            "l0_whole_priority_role_facts": role_payload,
            "third_bsp_events": third_bsp_events,
            "third_bsp_boundary_violations": third_bsp_boundary_violations,
            "third_bsp_return_events": third_bsp_return_events,
            "third_bsp_return_violations": third_bsp_return_violations,
            "hard_structure_violations": [], "decision_asof_seg_idx": asof,
            "selection_rule": (
                (
                    "hard_clean_whole_physical_tail_formed_live_"
                    "before_internal_completed_cut_then_"
                    if policy == "legacy_compatible"
                    else ""
                )
                + "v39_hard_clean_completed_cut_directional_p2_extreme_"
                "then_v38_rightmost_completed_boundary_"
                "then_minimum_structural_units_within_same_boundary_"
                "then_minimum_completed_origin_nonextreme_count_then_"
                "lexicographically_longer_earlier_units_then_endpoint_quality_"
                "then_raw_pending_count"
                if v26_window_enforced
                and v26_window_start is not None
                and start >= v26_window_start
                else "v24_preserved_prefix_furthest_right_then_minimum_walks_then_left_to_right_longer_walks"
            ),
            "tail3_window_completion_gate_applied": bool(
                v26_window_enforced
                and v26_window_start is not None
                and start >= v26_window_start
            ),
            "terminal_is_directional_p1_p2_extreme": bool(
                strict_tail_endpoint
            ),
            "terminal_endpoint_qualified": tail_endpoint_qualified,
            "qualified_by_strict_successor": qualified_by_strict_successor,
            "three_seg_strict_successor_qualification_witness": (
                (
                    dict(confirmation_witness)
                    if (
                        confirmation_witness is not None
                        and confirmation_witness.get(
                            "qualified_by_strict_successor"
                        ) is True
                    )
                    else dict(
                        candidate.get(
                            "three_seg_strict_successor_qualification_witness"
                        )
                        or {}
                    )
                )
                if qualified_by_strict_successor else None
            ),
            "completion_state": "complete",
            "completion_evidence": (
                "retained_historical_cut_verified"
                if retained_historical_cut
                else str(confirmation_witness["confirmation_channel"])
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel") in {
                    "confirmed_reverse_atom_origin_break",
                    "same_direction_third_bsp_member_contact",
                }
                else "origin_prefix_third_bsp_member_overlap_completion"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "origin_prefix_third_bsp_member_overlap_completion"
                else "same_direction_third_bsp_return_completion"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "same_direction_third_bsp_return_completion"
                else "reverse_third_bsp_completion"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "reverse_third_bsp_completion"
                else "terminal_reverse_third_bsp_pending"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "terminal_reverse_third_bsp_pending"
                else "terminal_pending_reverse_no_extreme"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "terminal_pending_reverse_no_extreme"
                else "terminal_short_reverse_origin_break"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "terminal_short_reverse_origin_break"
                else "confirmed_legal_reverse_origin_break"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "confirmed_legal_reverse_origin_break"
                else "three_segment_strict_successor_completion"
                if confirmation_witness is not None
                and qualified_by_strict_successor
                else "opposite_same_level_acyclic_successor_completion_chain"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "completed_successor_chain"
                else "opposite_same_level_strict_successor_confirmed_reverse"
                if confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel")
                == "delayed_strict_successor_confirmation"
                else "opposite_same_level_formed_structure"
                if confirmation_witness is not None
                else "confirmed_reverse_successor"
                if end < len(domain)
                else "legal_complete_snapshot_boundary"
            ),
            "completion_confirmation_witness": (
                dict(confirmation_witness)
                if confirmation_witness is not None else None
            ),
            "completion_confirming_seg_idx": (
                int(
                    confirmation_witness.get("confirmation_effective_seg_idx")
                    or confirmation_witness["reverse_structure_range"][-1]
                )
                if confirmation_witness is not None
                else int(domain[end]["idx"]) if end < len(domain) else None
            ),
            "boundary_lifecycle": "snapshot_revisable",
            "retained_historical_cut": retained_historical_cut,
            "retained_historical_cut_evidence": (
                dict(selected_retained_evidence[(start, end)])
                if retained_historical_cut else None
            ),
        })
        units.append(unit)
    if tail_start < len(rows):
        tail_rows = rows[tail_start:]
        terminal = _nonwalk(tail_rows, "boundary_pending", "rightmost_walk_still_forming")
        terminal["completion_state"] = "forming"
        terminal["forming_kind"] = selected_terminal_kind or "raw_pending"
        terminal["source_atoms_all_confirmed"] = all(row.get("is_sure") is not False for row in tail_rows)
        terminal["full_source_range_retained"] = True
        local_tail_start = tail_start - left
        if selected_terminal_kind == "formed_live":
            formed_candidates = [
                candidate
                for candidate in v27_qualified_structure_candidates.get(
                    local_tail_start, ()
                )
                if int(candidate.get("end_offset", -1)) + 1 == len(domain)
                and _candidate_terminal_is_v28_qualified(
                    domain,
                    candidate,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                )
                and v26_formed_live_allowed(local_tail_start, candidate)
            ]
            if not formed_candidates:
                raise RuntimeError("V26 selected formed-live tail without legal shape evidence")
            formed = formed_candidates[0]
            formed_strict_extreme = _candidate_terminal_is_directional_p1_p2_extreme(
                domain, formed
            )
            formed_exception_facts = (
                _post3_single_center_endpoint_exception_facts(
                    domain,
                    formed,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                )
                if not formed_strict_extreme
                else {"applied": False, "passed": False}
            )
            terminal.update({
                "direction": str(formed["direction"]),
                "formed_live_structure_evidence": {
                    "range": [
                        int(tail_rows[0]["idx"]),
                        int(tail_rows[-1]["idx"]),
                    ],
                    "candidate_segment_count": int(formed["segment_count"]),
                    "endpoint_admission_channel": str(
                        formed.get("endpoint_admission_channel") or ""
                    ),
                    "terminal_is_directional_p1_p2_extreme": formed_strict_extreme,
                    "post3_single_center_endpoint_exception": {
                        key: value
                        for key, value in formed_exception_facts.items()
                        if key != "_selected_role_payload"
                    },
                    "terminal_endpoint_qualified": bool(
                        formed_strict_extreme
                        or formed_exception_facts.get("passed")
                    ),
                    "hard_structure_gate": "pass",
                    "completion_successor": None,
                    "formal_completion": False,
                },
                "completion_evidence": "legal_whole_shape_missing_confirmed_reverse_successor",
                "terminal_is_directional_p1_p2_extreme": formed_strict_extreme,
                "terminal_endpoint_qualified": bool(
                    formed_strict_extreme
                    or formed_exception_facts.get("passed")
                ),
                "recursive_projection_blocked": True,
                "is_sure": False,
            })
        # Keep complete centers visible even while their parent is forming.
        # Observation facts are not a formal complete-walk role assignment.
        from .l0_movement_classifier import rescan_l0_centers_within_preliminary_trends
        observed = rescan_l0_centers_within_preliminary_trends(
            tail_rows, [{"normalized_trend_id": 0, "trend_id": 0,
                         "direction": str(tail_rows[0]["direction"]),
                         "start_seg_idx": int(tail_rows[0]["idx"]),
                         "end_seg_idx": int(tail_rows[-1]["idx"])}],
            paired_extension_members=True,
        )
        terminal["forming_center_observations"] = list(observed.get("centers") or [])
        terminal["forming_center_scope"] = "full_physical_suffix_observation_not_formal_roles"
        # Do not relabel an already irreversible hard failure as normal growth.
        tail_issues: list[str] = (
            []
            if terminal_solution_found or v26_window_enforced
            else ["no_legal_rightmost_forming_partition"]
        )
        if selected_terminal_kind == "blocked_suffix":
            tail_issues.append(
                "no_hard_clean_structural_completion_path_in_source_closure"
            )
        if (
            rule_profile.require_extreme_forming_origin
            and not _candidate_start_is_directional_p1_p2_extreme(
                tail_rows,
                {
                    "start_offset": 0,
                    "end_offset": len(tail_rows) - 1,
                    "direction": str(tail_rows[0].get("direction") or ""),
                },
            )
        ):
            tail_issues.append(FORMING_ORIGIN_FAILURE)
        forming_tail_third_bsp = (
            _forming_tail_third_bsp_facts(
                tail_rows,
                third_bsp_context=third_bsp_context,
                preserve_non_extreme_front_members=True,
            )
            if policy == "legacy_compatible"
            else {
                "applied": False,
                "passed": True,
                "checked_frontier_ranges": [],
                "violations": [],
                "violation_evidence": [],
            }
        )
        terminal["forming_tail_third_bsp_audit"] = forming_tail_third_bsp
        tail_issues.extend(
            str(value) for value in forming_tail_third_bsp["violations"]
        )
        origin_tail_witness = recompute_v27_reverse_origin_witness(
            tail_rows, third_bsp_context=third_bsp_context, endpoint_policy=policy,
            include_break_at_end=True,
        )
        if origin_tail_witness is not None:
            terminal["reverse_origin_witness"] = origin_tail_witness
            tail_issues.append(REVERSE_ORIGIN_FAILURE)
        frontier_witness = (
            terminal_open_index.witness(local_tail_start, len(domain) - 1)
            if 0 <= local_tail_start < len(domain) else None
        )
        if frontier_witness is not None:
            terminal["forming_role_frontier_witness"] = frontier_witness
            tail_issues.append(ROLE_FRONTIER_FAILURE)
        ddgg_witness = (
            stable_terminal_unabsorbable_ddgg_witness(
                domain,
                start_offset=local_tail_start,
                end_offset=len(domain) - 1,
                witness_index=terminal_ddgg_index,
            )
            if terminal_ddgg_index is not None
            and 0 <= local_tail_start < len(domain)
            else None
        )
        if ddgg_witness is not None:
            terminal["forming_unabsorbable_ddgg_witness"] = ddgg_witness
            tail_issues.append("center_dd_gg_overlap_unabsorbable_pair_proof")
        if terminal["source_atoms_all_confirmed"] and len(tail_rows) >= 5:
            up = str(tail_rows[0]["direction"]) == "up"
            extreme = (min(float(row["low"]) for row in tail_rows) if up
                       else max(float(row["high"]) for row in tail_rows))
            if (
                policy == "strict"
                and abs(float(tail_rows[0]["p1"]) - extreme) > EPSILON
            ):
                tail_issues.append("forming_tail_start_cannot_become_required_extreme")
            if len(tail_rows) % 2:
                roles = _detect_complete_walk_internal_centers_v2(
                    tail_rows,
                    policy="ver9",
                    preserve_non_extreme_front_members=(
                        policy == "legacy_compatible"
                    ),
                )
                terminal["forming_complete_role_diagnostic"] = roles
                if roles.get("valid"):
                    tail_issues.extend(_l0_v2_hard_structure_violations(
                        {"segment_indices": terminal["segment_indices"]},
                        segment_by_idx=by_idx, policy="ver9", role_payload=roles,
                    ) or [])
        if tail_issues:
            terminal.pop("boundary_pending_side", None)
            terminal.pop("boundary_pending_reason", None)
            terminal.update(unit_type="residual", completion_state="blocked", label="V9.blocked_suffix",
                            unresolved_reason="confirmed_tail_hard_failure_not_pending",
                            hard_structure_violations=sorted(set(tail_issues)))
        units.append(terminal)
    unfinished_count = sum(int(unit["segment_count"]) for unit in units if unit["unit_type"] == "boundary_pending")
    unresolved_count = sum(int(unit["segment_count"]) for unit in units if unit["unit_type"] == "residual")
    for unit_id, unit in enumerate(units):
        unit["final_unit_id"] = unit_id
    validation = _validate_l0_same_level_final_units(units, segment_by_idx=by_idx)
    if not validation["is_valid_full_cover"]:
        raise RuntimeError("V9 did not cover source atoms exactly once")
    validation["all_selected_walks_hard_clean"] = True
    validation["objective_unresolved_segment_count"] = unresolved_count
    validation["rightmost_forming_segment_count"] = unfinished_count
    validation["pending_only_at_physical_right"] = all(unit["unit_type"] != "boundary_pending" or position == len(units) - 1 for position, unit in enumerate(units))
    validation["full_legal_walk_cover_of_classification_domain"] = unresolved_count == 0 and unfinished_count == 0
    confirmation = confirm_l1_segments_from_l0_same_level_walks({"segments": rows, "final_units": units})
    walks = [r for r in units if r["unit_type"] == "walk"]
    diagnostics.update({
        "classified_domain": [int(domain[0]["idx"]), int(domain[-1]["idx"])] if domain else [],
        "classification_domain_segment_count": len(domain),
        "objective": {"unresolved_segments": unresolved_count, "forming_segments": unfinished_count,
                      "walk_count": path.walk_count,
                      "three_seg_walk_count": sum(int(w["segment_count"]) == 3 for w in walks),
                      "walk_length_sequence": [int(w["segment_count"]) for w in walks],
                      "three_seg_count_is_objective": False,
                      "endpoint_penalty": path.endpoint_penalty},
        "solver": (
            "single_authoritative_chain_two_pass_exact_dp_hard_clean_whole_formed_live_then_v39_completed_cut_directional_p2_extreme"
            if policy == "legacy_compatible"
            else "single_authoritative_chain_two_pass_exact_dp_v39_completed_cut_directional_p2_extreme_first"
        ),
        "tie_break": (
            "hard_clean_then_whole_physical_tail_formed_live_then_completed_cut_directional_p2_extreme_then_v38_rightmost_completed_boundary_then_minimum_structural_units_within_same_boundary_then_completed_origin_quality_then_lexicographically_longer_earlier_units_then_endpoint_quality_then_raw_pending_count"
            if policy == "legacy_compatible"
            else "hard_clean_then_completed_cut_directional_p2_extreme_then_v38_rightmost_completed_boundary_then_minimum_structural_units_within_same_boundary_then_completed_origin_quality_then_lexicographically_longer_earlier_units_then_endpoint_quality_then_raw_pending_count"
        ),
        "manual_labels_used": False, "old_cut_constraints_used": False,
        "decision_asof_seg_idx": asof, "elapsed_ms": round((perf_counter() - started) * 1000, 3),
        "historical_boundaries_may_change_on_append": True,
        "third_bsp": {
            "selected_candidate_gate_objective": {
                "unresolved_segments": unresolved_count, "forming_segments": unfinished_count,
                "walk_count": path.walk_count,
                "three_seg_walk_count": sum(int(w["segment_count"]) == 3 for w in walks),
                "walk_length_sequence": [int(w["segment_count"]) for w in walks],
                "three_seg_count_is_objective": False,
                "endpoint_penalty": path.endpoint_penalty,
            },
            "candidate_gate_rejection_count": int(
                diagnostics.get("candidate_rejection_counts", {}).get(
                    THIRD_BSP_BOUNDARY_OVERRUN, 0
                )
                + diagnostics.get("candidate_rejection_counts", {}).get(
                    THIRD_BSP_RETURN_TO_CENTER, 0
                )
            ),
            "candidate_gate_rejection_count_semantics": (
                "per_reason_sum_not_unique_candidate_count"
            ),
            "return_gate_rejection_count": int(
                diagnostics.get("candidate_rejection_counts", {}).get(
                    THIRD_BSP_RETURN_TO_CENTER, 0
                )
            ),
            "required_cut_groups": 0,
            "fixed_point_iterations": 0,
            "selected_cut_after_global_indices": sorted(
                int(value["selected_cut_after_global_idx"])
                for value in boundary_protections
                if value.get("selected_cut_after_global_idx") is not None
            ),
            "protection_count": int(len(boundary_protections)),
            "protection_role": "final_selected_unit_evidence_only",
            "all_requirements_satisfied": bool(
                all(value.get("requirement_satisfied") for value in boundary_protections)
            ),
            "deliverable": unresolved_count == 0,
            "failure_reason": (
                ""
                if unresolved_count == 0
                else "confirmed_tail_hard_failure_not_pending"
            ),
            "discovery_scope": "selected_partition_v2_roles_only",
        },
        "tail_window_optimization": tail_window_optimization,
    })
    return {
        "schema_version": "l0_same_level_walks_v1", "rule_version": RULE_VERSION,
        "symbol": str(symbol), "base_level": str(base_level), "segment_count": len(rows),
        "experimental_pending_reverse_no_extreme_enabled": bool(
            enable_pending_reverse_v39
        ),
        "rules": {
            "analysis_chain": "single_authoritative_chain_v1",
            "engine": RULE_VERSION, "endpoint_policy": policy,
            "reverse_origin_policy": REVERSE_ORIGIN_POLICY if policy == "legacy_compatible" else "not_applied",
            "price_basis": (
                "root_atom_envelope"
                if str(base_level).upper() in {"L0", "1M"}
                else (
                    "same_level_full_source_envelope"
                    if selected_l0_ruleset() == "ver9" and policy == "legacy_compatible"
                    else "same_level_p1_p2"
                )
            ),
            "hard_center_count": "selected_center_members_or_contained_noncenter_center_gte9_must_split_upgrade",
            "hard_entry": "entry_must_not_contain_enter_reverse_three_member_core_and_leave",
            "hard_connector": "inter_center_connector_must_not_contain_enter_reverse_three_member_core_and_leave",
            "hard_center_price": "member_DD_GG_overlap_or_touch_requires_split",
            "roles": "v2_complete_jointly_legal_role_alternatives_center_free_spans_selected_ddgg_nine_and_bsp",
            "objective_order": (
                [
                    "preserve_injected_prefix_before_tail_source_closure",
                    "hard_structure_and_exact_once",
                ]
                + (
                    [
                        "hard_clean_whole_physical_tail_formed_live_before_internal_completed_cut",
                        "completed_cut_before_raw_pending",
                    ]
                    if policy == "legacy_compatible"
                    else ["completed_cut_before_formed_or_raw_pending"]
                )
                + [
                    "same_state_same_direction_completed_cut_p2_extreme",
                    "rightmost_legal_completed_boundary",
                    "minimum_structural_unit_count_within_same_boundary",
                    "minimum_completed_walk_origin_nonextreme_count",
                    "lexicographically_maximum_earlier_unit_lengths",
                    "endpoint_quality",
                    "minimum_raw_pending_count",
                    "deterministic_tie",
                ]
            ),
            "terminal_policy": "one_rightmost_forming_walk_only",
            "tail_window_policy": "last_three_completed_walks_plus_following_pending_with_lower_source_closure_and_fixed_external_prefix",
            "completion_policy": (("earliest_legal_completion_evidence_including_third_bsp_and_confirmed_return"
                                   "+terminal_pending_reverse_no_extreme"
                                   "+terminal_short_reverse_origin_break")
                                  if policy == "legacy_compatible" and enable_pending_reverse_v39
                                  else "earliest_legal_completion_evidence_including_third_bsp_and_confirmed_return"
                                  if policy == "legacy_compatible" else "strict_legacy_snapshot_completion"),
            "left_walks": "complete_confirmed_only",
            "left_boundary_policy": (
                "pending_only_frozen_frontier_head"
                if frozen_frontier_head
                else LEFT_BOUNDARY_POLICY
            ),
            "candidate_lengths": "all_odd_lengths_ge3_without_upper_bound",
            "endpoint_admission": (
                "strict_both_endpoints_all_lengths"
                if policy == "strict"
                else "three_segment_old_rules;walks_ge5_keep_existing_endpoint_channels_or_prefix3_origin_extension;terminal_must_be_post_first_same_direction_p2_extreme"
            ),
            "incremental": "full_snapshot_recompute_no_append_stability_claim",
            "third_bsp": (
                "one_confirmed_reverse_l0_segment_strictly_outside_fixed_center;"
                "touch_fails_confirmation;candidate_overrunning_own_selected_role_reverse_event_is_rejected;"
                "after_confirmation_a_later_confirmed_reverse_segment_touching_or_entering_"
                "the_fixed_center_rejects_only_candidates_containing_that_return;"
                "same_direction_event_without_return_keeps_walk"
            ),
        },
        "segments": rows, "final_units": units, "final_walks": walks,
        "final_residuals": [r for r in units if r["unit_type"] == "residual"],
        "final_boundary_pending_units": [r for r in units if r["unit_type"] == "boundary_pending"],
        "frozen_boundaries": [], "validation": validation, "whole_priority_diagnostics": diagnostics,
        "final_assembly_policy": {"producer": RULE_VERSION, "legacy_repair_disabled": True},
        "final_assembly_repairs": [], "preliminary_trends": [], "stage1_trends": [],
        "third_bsp_boundary_protections": boundary_protections,
        "red_parent_splits": [], "mixed_recomposition": {}, "third_bsp_recomposition": {},
        "center_stage": {"center_count": sum(len((r.get("l0_whole_priority_role_facts") or {}).get("centers") or []) for r in walks)},
        "parent_internal": {}, "upgrade_a_split": {}, "stage1": {}, "stage3_ggdd": {},
        "stage4_mixed": {}, "stage5_third_bsp": {}, "l1_confirmation": confirmation,
        "confirmed_l1_segments": confirmation["confirmed_l1_segments"],
        "candidate_l1_segments": confirmation["candidate_l1_segments"],
        "confirmed_l1_count": confirmation["confirmed_l1_count"],
        "candidate_l1_count": confirmation["candidate_l1_count"],
    }


def audit_without_legacy_repair(payload: Mapping[str, Any]) -> dict[str, Any]:
    """V9 has committed an optimal partition; V8 frozen-cut repair must not recut it."""
    from .final_walk_audit import audit_final_same_level_walks
    audit_payload = dict(payload)
    if not str(audit_payload.get("base_level") or "L0").upper().startswith("L"):
        audit_payload["base_level"] = "L0"  # Root timeframe aliases such as 1M.
    audit = audit_final_same_level_walks(audit_payload)
    summary = {key: audit[key] for key in ("pass_count", "fail_count", "pending_count", "issue_counts")}
    return {
        "schema_version": "final_same_level_walk_fallback_repair_v1",
        "rules": {"engine": RULE_VERSION, "mode": "audit_only_no_legacy_recut"},
        "before_audit": summary, "after_audit": dict(summary), "audit": audit,
        "repairs": [], "reference_partition": {},
        "final_units": [dict(r) for r in payload.get("final_units") or []],
        "segments": [dict(r) for r in payload.get("segments") or []],
    }
