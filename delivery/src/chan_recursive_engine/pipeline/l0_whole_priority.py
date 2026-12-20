"""V9 L0: legal candidates first, minimum-cardinality full partition second.

This module replaces the *root L0* staged cut/freeze/repair producer.  It reuses
V8's complete-walk V2 role semantics and both hard center checks, not the old
parent cuts or manual labels.  V18 reuses this classifier at every input level.

V27 re-solves the last three completed movements plus their following pending
tail while retaining the V24 path as comparison evidence.  A new completed
walk inside the scope must end at its directional p1/p2 extreme and be followed
by an all-confirmed, hard-clean opposite same-level structure of at least three
segments. One opposite segment alone is not completion evidence; the V64
formal-center crossing channel below additionally requires a complete native
center role and a strict confirmed crossing of its fixed core. The opposite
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
V52 adds one cold/new-level initialization only when the original,
unshortened confirmed domain has no legal three-or-more-segment historical
head at all.  The earliest true p1/p2 directional-extreme suffix covering the
complete physical tail may then remain a one/two-source pending unit; every
earlier source is an explicit historical prefix.  Existing heads, relocation
failures, retained/frozen scopes, rule-change rebaselines and non-suffix source
gaps never enter this channel.  The short unit is not completion evidence, a
strict root, a soft-three source or a recursive projection source.
V53 full-history selection retains up to eight hard-clean suffix paths
per DP state.  It minimizes completed-walk non-extreme origins over the whole
path before applying the existing real-p2, boundary, structure and endpoint
preferences.  Candidate qualification, completion evidence and frozen paths
are unchanged.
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
V64 adds a fixed-formal-center continuity completion proof. After a native
strict candidate leaves its selected last formal center, the immediate
confirmed opposite source must cross the whole fixed core. The same core must
then accumulate nine confirmed members by the existing consecutive-pair rule;
shifting the core to discard earlier members cannot erase this transition.
Crossing alone and legal five/seven-member growth remain forming. The cut is
the real pre-crossing leave extreme, while confirmation is the first ninth
member. Candidate, source and reverse-tail hard gates remain mandatory. This
ordinary non-root channel is shared by all L0-L3 execution levels.
V65 keeps that fixed core and also counts a confirmed failed-breakout pair
when the main-direction row touches the member DD/GG frozen before the pair
and the immediately following opposite row returns to the original core.
The pair cannot expand its own admission envelope.  This continuity is shared
by role parsing, nine-member gates and BSP scanning; a distinct non-root
certificate records the real ninth-member frontier without claiming that the
return crossed the whole core.
"""
from __future__ import annotations

import bisect
import functools
import hashlib
import itertools
import marshal
import math
import os
from collections import Counter, OrderedDict
from copy import deepcopy
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from time import perf_counter
from typing import Any, Callable, Literal, Mapping, Sequence

from .l0_role_prefix import V9OpenRolePrefixIndex, ROLE_FRONTIER_FAILURE
from .l0_third_bsp import (
    L0ThirdBspContext,
    THIRD_BSP_BOUNDARY_OVERRUN,
    THIRD_BSP_RETURN_TO_CENTER,
)
from .formal_walk_confirmation import source_is_sure
from .fixed_core_member_continuity import fixed_core_pair_envelope
from .completion_source_ranges import CompletionSourceRanges
from .internal_rebound_boundary import POLICY as INTERNAL_REBOUND_BOUNDARY_POLICY
from .deferred_completion_selection import (
    active_completion_selection_prefix,
    completion_frontier_capture_active,
    emit_completion_frontier,
    suspend_completion_selection_controls,
    unpartitioned_full_history_scope,
)
from .l0_rule_policy import (
    CompletionPriority,
    RootedCompletionPriority,
    completion_available_frontier,
    completion_confirmation_upper_bound,
    completion_option_key,
    prefer_legal_path_entries,
    resolve_endpoint_rule_profile,
    select_completion_witness,
)
from .classifier_candidate_graph_cache import (
    build_classifier_candidates as _native_build_classifier_candidates,
    build_v54_dynamic_head_candidates,
    cached_prepared_graph_stage,
    classifier_candidate_graph_cache_active,
)
from .l0_prepared_window import active_l0_prepared_window


V68_RULE_VERSION = "ver9_legal_whole_priority_v68_confirmed_reverse_bsp_boundary"
PREVIOUS_RULE_VERSION = "ver9_legal_whole_priority_v69_single_center_directional_endpoint"
LEGACY_AUDIT_RULE_VERSIONS = frozenset({
    PREVIOUS_RULE_VERSION, V68_RULE_VERSION,
    "ver9_legal_whole_priority_v67_independent_short_reverse_completion",
    "ver9_legal_whole_priority_v65_failed_breakout_member_continuity",
})
V70_RULE_VERSION = "ver9_legal_whole_priority_v70_earlier_extreme_boundary"
from .._release import R4F_ENABLED, R4F_RULE
RULE_VERSION = R4F_RULE if R4F_ENABLED else V70_RULE_VERSION
SINGLE_CENTER_DIRECTIONAL_RULE_VERSIONS = frozenset({PREVIOUS_RULE_VERSION, V70_RULE_VERSION, RULE_VERSION})
LEFT_BOUNDARY_POLICY = "historical_left_anchor_dynamic_relocation"
COLD_SHORT_PENDING_POLICY = (
    "cold_new_level_no_legal_history_head_true_origin_short_pending_v1"
)
COLD_SHORT_PENDING_STATUS = (
    "cold_short_pending_initialized_without_legal_history_head"
)
RULESET_ENV = "CHAN_L0_RULESET"
ENDPOINT_ENV = "CHAN_L0_ENDPOINT_POLICY"
PENDING_REVERSE_EXPERIMENT_ENV = "CHAN_EXPERIMENT_PENDING_REVERSE_NO_EXTREME"
EPSILON = 1e-10  # Endpoint arithmetic only; never used to forgive GG/DD overlap.
REVERSE_ORIGIN_FAILURE = "confirmed_reverse_walk_breaks_origin"
REVERSE_ORIGIN_POLICY = "legal_adjacent_prefix_reverse_break_forbids_remerge"
FORMING_ORIGIN_FAILURE = "forming_walk_origin_not_directional_p1_p2_extreme"
FIXED_ORIGIN_WAIT_POLICY = "confirmed_pair_origin_break_full_suffix_observation_v1"
V52_PATH_ALTERNATIVE_LIMIT = 8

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
            "rule_version": RULE_VERSION,
            "confirmed_reverse_bsp_boundary_policy":
                "selected_fixed_center_reverse_event_on_confirmed_source_prefix",
            "nonformal_origin_prefix_member_reference_policy":
                "observation_and_reverse_bsp_protection_only_no_completion_freeze_or_projection",
            "internal_rebound_boundary_policy": INTERNAL_REBOUND_BOUNDARY_POLICY,
            "formal_center_crossing_completion_policy":
                "native_fixed_core_crossing_confirmed_nine_member_transition_v1",
            "failed_breakout_member_continuity_policy":
                "fixed_core_frozen_pre_pair_member_envelope_confirmed_return_v1",
            "successor_qualification_policy": "canonical_direct_or_rooted_qualification_only_v1",
            "successor_completion_policy": "disabled_as_independent_completion_ver9",
            "terminal_structure_only_completion": "disabled_ver9",
            "member_ddgg_contact_completion": "observation_only_ver9",
            "provisional_extreme_observation_policy":
                "latest_legal_directional_extreme_confirmed_reverse_observation_v1",
            "forming_tail_partition_policy":
                "whole_native_pending_until_existing_completion_or_structural_split_v1",
            "fixed_frontier_observation_policy": FIXED_ORIGIN_WAIT_POLICY,
            "cross_boundary_reference_bsp_policy":
                "terminal_extreme_cross_cut_overlap_leave_first_strict_retrace_v1",
            "extreme_reverse_partition_policy":
                "observation_only_no_formal_pending_split_v63",
            "frozen_completion_domain_policy":
                "confirmed_classification_domain_after_audited_historical_prefix_v1",
            "frozen_completion_dependency_policy":
                "explicit_local_witness_identity_plus_current_confirmed_boundary_revalidation_v1",
            "observation_source_contract_policy":
                "external_private_marker_forbidden_internal_delivery_content_binding_v1",
            "problem_driven_local_endpoint_selection_policy":
                "native_typed_hard_repair_then_diagnosed_bounded_local_v1"}


def _native_metadata_snapshot(value: Any) -> bytes | None:
    """Snapshot only builtin native metadata; preserve other deepcopy paths.

    A dependency product owns fixed solver diagnostics.  Capturing their full
    content once avoids traversing the same nested path alternatives for every
    targeted walk.  Version 4 preserves shared mutable containers, and each
    load gives the caller a separate object graph.  Unknown value types never
    enter this path.
    """
    pending = [value]
    visited: set[int] = set()
    while pending:
        item = pending.pop()
        kind = type(item)
        if item is None or kind in (bool, int, str):
            continue
        if kind is float:
            if not math.isfinite(item):
                return None
            continue
        if kind not in (dict, list, tuple):
            return None
        identity = id(item)
        if identity in visited:
            continue
        visited.add(identity)
        if kind is dict:
            pending.extend(item.keys())
            pending.extend(item.values())
        else:
            pending.extend(item)
    try:
        return marshal.dumps(value, 4)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None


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
    source_domain: Sequence[Mapping[str, Any]] = (),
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

    def transition_facts(start: int) -> tuple[tuple[tuple[int, str, int], ...], int | None]:
        options = sorted(candidates.get(start, ()), key=lambda c: -int(c["end_offset"]))
        allowed_stop = not options and (terminal_allowed is None or terminal_allowed(start))
        transitions = []
        for candidate in options:
            end, direction = int(candidate["end_offset"]) + 1, str(candidate["direction"])
            if int(candidate["start_offset"]) != start or not start < end <= size:
                raise ValueError("candidate offsets do not match prefix domain")
            if direction not in {"up", "down"}:
                raise ValueError("candidate direction must be up or down")
            penalty = 2 - min(2, max(0, int(candidate.get("strict_endpoint_extreme_score", 0))))
            transitions.append((end - start, direction, penalty))
        return tuple(transitions), size - start if allowed_stop else None

    scan = None
    if source_domain and len(source_domain) == size:
        from .selection_suffix import open_selection_suffix

        scan = open_selection_suffix(
            source_domain, solver="v24", mode=(), selection_end=0, has_prefix=False,
            inspect=lambda start, _previous: transition_facts(start),
        )
    from .seeded_candidate_rebuild import require_checkpoint

    require_checkpoint("v24_solves_resumed", scan is not None and scan.reuse_from < size)
    compute_end = scan.reuse_from if scan is not None else size

    def cost_at(start: int, direction: str):
        if scan is not None and compute_end <= start < size:
            return scan.prior(start, direction, table=0)
        return costs.get((start, direction))

    for start in range(compute_end - 1, -1, -1):
        transitions, pending_width = facts = transition_facts(start)
        seed = scan.seed if scan is not None else None
        if seed is not None and seed.facts.get(start) == facts and all(
            seed.tables[0].get((start + width, direction)) == cost_at(start + width, direction)
            for width, direction, _ in transitions
        ):
            # At the same start, both the local transitions and every
            # successor score agree. All three predecessor states are equal.
            for prior in directions:
                key = (start, prior)
                if key in seed.tables[0]:
                    costs[key], choices[key] = seed.tables[0][key], seed.tables[1][key]
            scan.bank.counts["v24_unchanged_states_reused"] += len(directions)
            continue
        if scan is not None and scan.capture:
            scan.save(start, facts, ())
        for prior in directions:
            best = (1, pending_width, 0, (), 0) if pending_width is not None else None
            choice = (size, False, "") if pending_width is not None else None
            for width, direction, penalty in transitions:
                if prior == direction:
                    continue
                end = start + width
                tail = cost_at(end, direction)
                if tail is None:
                    continue
                score = (tail[0], tail[1], tail[2] + 1, (-width,) + tail[3], tail[4] + penalty)
                if best is None or score < best:
                    best, choice = score, (end, True, direction)
            if best is not None and choice is not None:
                costs[(start, prior)], choices[(start, prior)] = best, choice
    if scan is not None:
        scan.finish(costs, choices)
    total = cost_at(0, "")
    if total is None:
        return None
    edges: list[tuple[int, int, bool]] = []
    pos, prior = 0, ""
    while pos < size:
        if scan is not None and pos >= compute_end:
            end, walk, direction = scan.prior(pos, prior, table=1)
            end += scan.delta
        else:
            end, walk, direction = choices[(pos, prior)]
        edges.append((pos, end, walk))
        pos, prior = end, direction
    return PartitionPath(tuple(edges), total[1], total[2], total[4])


class _V28EndpointGeometryRangeIndex:
    """One exact-float domain's immutable p1/p2 min/max segment tree."""

    __slots__ = ("length", "tree_size", "minimums", "maximums")

    def __init__(self, endpoint_lows: list[float], endpoint_highs: list[float]):
        self.length = len(endpoint_lows)
        tree_size = 1
        while tree_size < self.length:
            tree_size <<= 1
        self.tree_size = tree_size
        self.minimums = [float("inf")] * (tree_size << 1)
        self.maximums = [float("-inf")] * (tree_size << 1)
        for position, (low, high) in enumerate(
            zip(endpoint_lows, endpoint_highs)
        ):
            leaf = tree_size + position
            self.minimums[leaf] = low
            self.maximums[leaf] = high
        for position in range(tree_size - 1, 0, -1):
            left = position << 1
            self.minimums[position] = min(
                self.minimums[left], self.minimums[left + 1]
            )
            self.maximums[position] = max(
                self.maximums[left], self.maximums[left + 1]
            )

    def range_extrema(self, start: int, end: int) -> tuple[float, float]:
        left = self.tree_size + start
        right = self.tree_size + end + 1
        left_low, left_high = float("inf"), float("-inf")
        right_low, right_high = float("inf"), float("-inf")
        while left < right:
            if left & 1:
                left_low = min(left_low, self.minimums[left])
                left_high = max(left_high, self.maximums[left])
                left += 1
            if right & 1:
                right -= 1
                right_low = min(self.minimums[right], right_low)
                right_high = max(self.maximums[right], right_high)
            left >>= 1
            right >>= 1
        return min(left_low, right_low), max(left_high, right_high)


def _candidate_terminal_is_directional_p1_p2_extreme(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    proof_cache: _V28EndpointProofCache | None = None,
) -> bool:
    """Tail completion gate, deliberately independent of cached endpoint flags."""
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    cached_extrema = _v28_cached_endpoint_geometry_range(
        proof_cache, domain, candidate, start, end
    )
    if cached_extrema is None:
        chunk = domain[start : end + 1]
        if not chunk:
            return False
        endpoints = [
            float(value)
            for row in chunk
            for value in (row.get("p1", 0.0), row.get("p2", 0.0))
        ]
        terminal = float(chunk[-1].get("p2", 0.0))
        direction = str(
            candidate.get("direction") or chunk[0].get("direction") or ""
        )
        expected = max(endpoints) if direction == "up" else min(endpoints)
        return direction in {"up", "down"} and abs(terminal - expected) <= EPSILON
    terminal = float(domain[end].get("p2", 0.0))
    direction = str(
        candidate.get("direction") or domain[start].get("direction") or ""
    )
    expected_low, expected_high = cached_extrema
    expected = expected_high if direction == "up" else expected_low
    return direction in {"up", "down"} and abs(terminal - expected) <= EPSILON


def _candidate_start_is_directional_p1_p2_extreme(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    proof_cache: _V28EndpointProofCache | None = None,
) -> bool:
    """Judge origin quality from this level's immutable p1/p2 geometry."""
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    cached_extrema = _v28_cached_endpoint_geometry_range(
        proof_cache, domain, candidate, start, end
    )
    if cached_extrema is None:
        chunk = domain[start : end + 1]
        if not chunk:
            return False
        endpoints = [
            float(value)
            for row in chunk
            for value in (row.get("p1", 0.0), row.get("p2", 0.0))
        ]
        origin = float(chunk[0].get("p1", 0.0))
        direction = str(
            candidate.get("direction") or chunk[0].get("direction") or ""
        )
        expected = min(endpoints) if direction == "up" else max(endpoints)
        return direction in {"up", "down"} and abs(origin - expected) <= EPSILON
    origin = float(domain[start].get("p1", 0.0))
    direction = str(
        candidate.get("direction") or domain[start].get("direction") or ""
    )
    expected_low, expected_high = cached_extrema
    expected = expected_low if direction == "up" else expected_high
    return direction in {"up", "down"} and abs(origin - expected) <= EPSILON


@dataclass
class _V28EndpointProofCache:
    """One immutable-source classification/audit scope; never persisted."""

    third_bsp_context: L0ThirdBspContext
    segment_by_idx: Mapping[int, Mapping[str, Any]]
    source_signature: tuple[tuple[int, float, float, str, bool], ...]
    proofs: dict[tuple[Any, ...], dict[str, Any]]
    _endpoint_geometry_domain: Sequence[Mapping[str, Any]] | None = field(
        default=None, init=False, compare=False, repr=False
    )
    _endpoint_geometry_domain_length: int = field(
        default=-1, init=False, compare=False, repr=False
    )
    _endpoint_geometry_index: _V28EndpointGeometryRangeIndex | None = field(
        default=None, init=False, compare=False, repr=False
    )
    _endpoint_geometry_bind_count: int = field(
        default=0, init=False, compare=False, repr=False
    )
    _endpoint_geometry_query_count: int = field(
        default=0, init=False, compare=False, repr=False
    )
    _endpoint_geometry_fallback_count: int = field(
        default=0, init=False, compare=False, repr=False
    )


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


def _v28_new_endpoint_geometry_range_index(
    domain: Sequence[Mapping[str, Any]],
) -> _V28EndpointGeometryRangeIndex | None:
    if type(domain) not in (list, tuple) or not 128 <= len(domain) <= 65_536:
        return None
    endpoint_lows: list[float] = []
    endpoint_highs: list[float] = []
    for row in domain:
        if type(row) is not dict or "p1" not in row or "p2" not in row:
            return None
        p1, p2 = row["p1"], row["p2"]
        if (
            type(p1) is not float
            or type(p2) is not float
            or not math.isfinite(p1)
            or not math.isfinite(p2)
        ):
            return None
        endpoint_lows.append(min(p1, p2))
        endpoint_highs.append(max(p1, p2))
    return _V28EndpointGeometryRangeIndex(endpoint_lows, endpoint_highs)


def _v28_cached_endpoint_geometry_range(
    proof_cache: _V28EndpointProofCache | None,
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    start: int,
    end: int,
) -> tuple[float, float] | None:
    domain_length = len(domain) if type(domain) in (list, tuple) else -1
    if (
        type(proof_cache) is not _V28EndpointProofCache
        or type(candidate) is not dict
        or type(candidate.get("start_offset")) is not int
        or type(candidate.get("end_offset")) is not int
        or candidate["start_offset"] != start
        or candidate["end_offset"] != end
        or type(domain) not in (list, tuple)
        or not 0 <= start <= end < domain_length
    ):
        if type(proof_cache) is _V28EndpointProofCache:
            proof_cache._endpoint_geometry_fallback_count += 1
        return None
    index = proof_cache._endpoint_geometry_index
    if (
        proof_cache._endpoint_geometry_domain is not domain
        or proof_cache._endpoint_geometry_domain_length != domain_length
    ):
        proof_cache._endpoint_geometry_domain = domain
        proof_cache._endpoint_geometry_domain_length = domain_length
        proof_cache._endpoint_geometry_index = None
        index = None
        index = _v28_new_endpoint_geometry_range_index(domain)
        proof_cache._endpoint_geometry_index = index
        proof_cache._endpoint_geometry_bind_count += 1
    if index is None:
        proof_cache._endpoint_geometry_fallback_count += 1
        return None
    proof_cache._endpoint_geometry_query_count += 1
    return index.range_extrema(start, end)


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
                # The older local V28 memo stores the proof without its reads.
                read_index = getattr(third_bsp_context, "_bsp_reads", None)
                if read_index is not None:
                    read_index.record(None)
                return _detached_candidate_graph(proof_cache.proofs[cache_key])

    def finish(value: dict[str, Any]) -> dict[str, Any]:
        if proof_cache is not None and cache_key is not None:
            proof_cache.proofs[cache_key] = _detached_candidate_graph(value)
        return _detached_candidate_graph(value)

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


def _single_center_one_sided_directional_endpoint_facts(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None = None,
    apply_third_bsp_gate: bool = True,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    selected_role_payload: Mapping[str, Any] | None = None,
    _source_geometry: tuple[_SingleCenterSourceContractIndex, float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Rebuild the V69 one-sided endpoint admission from source prices.

    A long walk may contain a price excursion beyond one boundary while its
    selected fixed center is still oscillating.  The opposite boundary must
    remain the walk's full-price directional extreme, and the excursion must
    have been reached by a real member moving to that extreme.  A connector
    or leave that merely shares the member's boundary price does not own it.
    This grants structural admission only; completion channels independently
    rebuild their existing source and successor evidence.
    """
    from .fixed_core_member_continuity import bridge_source_fields_were_explicit
    from .l0_movement_classifier import _l0_v2_hard_structure_violations

    start = int(candidate.get("start_offset", 0))
    end = int(candidate.get("end_offset", -1))
    chunk = [dict(row) for row in domain[start : end + 1]]
    direction = str(candidate.get("direction") or (
        chunk[0].get("direction") if chunk else ""
    )).lower()
    facts: dict[str, Any] = {
        "policy": "single_fixed_center_one_sided_directional_endpoint_v69",
        "applied": bool(len(chunk) >= 5 and len(chunk) % 2 == 1),
        "passed": False,
        "candidate_range": (
            [chunk[0].get("idx"), chunk[-1].get("idx")] if chunk else []
        ),
        "direction": direction,
    }
    if (
        len(chunk) < 5
        or len(chunk) % 2 == 0
        or direction not in {"up", "down"}
    ):
        facts["failure"] = "ineligible_candidate_shape"
        return facts

    source_proof = None
    if _source_geometry is not None:
        index = _source_geometry[0]
        if (type(index) is _SingleCenterSourceContractIndex
                and index.rows is domain and 0 <= start <= end < len(domain)):
            source_proof = index.range_flags(start, end)
    if source_proof is None:
        source_fields_are_explicit = all(
            bridge_source_fields_were_explicit(row) for row in chunk
        )
        source_atoms_all_confirmed = all(
            row.get("is_sure") is True for row in chunk
        )
        source_has_complete_times = all(
            type(row.get("t1")) is str
            and bool(row["t1"])
            and type(row.get("t2")) is str
            and bool(row["t2"])
            and row["t1"] <= row["t2"]
            for row in chunk
        )
        source_index_values_are_valid = all(
            not isinstance(row.get("idx"), bool)
            and isinstance(row.get("idx"), (int, float))
            and int(row["idx"]) == row["idx"]
            for row in chunk
        )
        source_index_sequence_is_contiguous = source_index_values_are_valid and all(
            int(right["idx"]) == int(left["idx"]) + 1
            for left, right in zip(chunk, chunk[1:])
        )
        source_has_complete_prices = all(
            all(
                not isinstance(row.get(name), bool)
                and isinstance(row.get(name), (int, float))
                and math.isfinite(float(row[name]))
                for name in ("p1", "p2", "low", "high")
            )
            for row in chunk
        )
        source_prices_are_contiguous = source_has_complete_prices and all(
            abs(float(left["p2"]) - float(right["p1"])) <= EPSILON
            for left, right in zip(chunk, chunk[1:])
        )
    else:
        (source_fields_are_explicit, source_atoms_all_confirmed,
         source_has_complete_times, source_index_values_are_valid,
         source_index_sequence_is_contiguous, source_has_complete_prices,
         source_prices_are_contiguous) = source_proof
    if not (
        source_fields_are_explicit
        and source_atoms_all_confirmed
        and source_has_complete_times
        and source_index_values_are_valid
        and source_index_sequence_is_contiguous
        and source_prices_are_contiguous
        and source_has_complete_prices
    ):
        facts.update({
            "source_fields_are_explicit": source_fields_are_explicit,
            "source_atoms_all_confirmed": source_atoms_all_confirmed,
            "source_has_complete_times": source_has_complete_times,
            "source_index_values_are_valid": source_index_values_are_valid,
            "source_index_sequence_is_contiguous": (
                source_index_sequence_is_contiguous
            ),
            "source_prices_are_contiguous": source_prices_are_contiguous,
            "source_has_complete_prices": source_has_complete_prices,
            "failure": "source_contract_failed",
        })
        return facts

    if source_proof is None:
        endpoint_values = [
            float(value)
            for row in chunk
            for value in (row["p1"], row["p2"])
        ]
        full_low = min(float(row["low"]) for row in chunk)
        full_high = max(float(row["high"]) for row in chunk)
        endpoint_low, endpoint_high = min(endpoint_values), max(endpoint_values)
    else:
        _, full_low, full_high, endpoint_low, endpoint_high = _source_geometry
    start_price = float(chunk[0]["p1"])
    end_price = float(chunk[-1]["p2"])
    strict_start = abs(
        start_price
        - (endpoint_low if direction == "up" else endpoint_high)
    ) <= EPSILON
    strict_end = abs(
        end_price
        - (endpoint_high if direction == "up" else endpoint_low)
    ) <= EPSILON
    full_start = abs(
        start_price - (full_low if direction == "up" else full_high)
    ) <= EPSILON
    full_end = abs(
        end_price - (full_high if direction == "up" else full_low)
    ) <= EPSILON
    qualified_endpoint = (
        "start" if strict_start and not strict_end
        else "end" if strict_end and not strict_start
        else None
    )
    missing_endpoint = (
        "end" if qualified_endpoint == "start"
        else "start" if qualified_endpoint == "end"
        else None
    )
    qualified_full_price_endpoint = (
        full_start if qualified_endpoint == "start"
        else full_end if qualified_endpoint == "end"
        else False
    )
    facts.update({
        "source_fields_are_explicit": source_fields_are_explicit,
        "source_atoms_all_confirmed": source_atoms_all_confirmed,
        "source_has_complete_times": source_has_complete_times,
        "source_index_values_are_valid": source_index_values_are_valid,
        "source_index_sequence_is_contiguous": (
            source_index_sequence_is_contiguous
        ),
        "source_prices_are_contiguous": source_prices_are_contiguous,
        "source_has_complete_prices": source_has_complete_prices,
        "strict_start_endpoint_is_extreme": strict_start,
        "strict_end_endpoint_is_extreme": strict_end,
        "full_price_start_is_directional_extreme": full_start,
        "full_price_end_is_directional_extreme": full_end,
        "qualified_endpoint": qualified_endpoint,
        "missing_endpoint": missing_endpoint,
    })
    if qualified_endpoint is None or not qualified_full_price_endpoint:
        facts["failure"] = "requires_exactly_one_full_price_directional_endpoint"
        return facts

    context = third_bsp_context or L0ThirdBspContext(
        domain, protect_origin_prefix=True,
    )
    try:
        role_payload = (
            dict(selected_role_payload)
            if selected_role_payload is not None
            else context.select_role_interpretation(
                chunk,
                apply_bsp_gate=apply_third_bsp_gate,
                require_single_center=True,
                preserve_non_extreme_front_members=True,
            )
        )
        centers = list(role_payload.get("centers") or [])
        hard_failures = _l0_v2_hard_structure_violations(
            candidate,
            segment_by_idx=(
                segment_by_idx
                if segment_by_idx is not None
                else {int(row["idx"]): row for row in domain}
            ),
            policy="ver9",
            role_payload=role_payload,
        )
        third_bsp_events = context.events_for_role_payload(
            candidate_rows=chunk,
            role_payload=role_payload,
        )
        third_bsp_boundary_violations = sorted({
            THIRD_BSP_BOUNDARY_OVERRUN
            for event in third_bsp_events
            if bool(event.get("requires_split"))
            and int(chunk[-1]["idx"]) >= int(event["leave_global_idx"])
        })
        third_bsp_return_events = context.return_events_for_role_payload(
            candidate_rows=chunk,
            role_payload=role_payload,
        )
        third_bsp_return_violations = (
            [THIRD_BSP_RETURN_TO_CENTER]
            if third_bsp_return_events else []
        )
    except (KeyError, TypeError, ValueError, IndexError):
        facts["failure"] = "structure_unjudgeable"
        return facts

    center = centers[0] if len(centers) == 1 else {}
    member_offsets = sorted(
        {int(value) for value in center.get("member_relative_offsets") or []}
    )
    core_offsets = sorted(
        {int(value) for value in center.get("core_relative_offsets") or []}
    )
    members_are_contiguous = bool(
        member_offsets
        and member_offsets
        == list(range(member_offsets[0], member_offsets[-1] + 1))
    )
    member_count = int(center.get("member_count") or 0)
    protected = list(role_payload.get("protected_structure_violations") or [])
    overrun_is_high = (
        direction == "down" and missing_endpoint == "start"
    ) or (
        direction == "up" and missing_endpoint == "end"
    )
    overrun_extreme = full_high if overrun_is_high else full_low
    owner_direction = "up" if overrun_is_high else "down"
    owner_p2_offsets = [
        offset
        for offset in member_offsets
        if 0 <= offset < len(chunk)
        and str(chunk[offset].get("direction") or "").lower()
        == owner_direction
        and abs(float(chunk[offset]["p2"]) - overrun_extreme) <= EPSILON
        and abs(
            float(chunk[offset]["high" if overrun_is_high else "low"])
            - overrun_extreme
        ) <= EPSILON
    ]
    owner_internal_range_offsets = [
        offset
        for offset in member_offsets
        if 0 <= offset < len(chunk)
        and abs(
            float(chunk[offset]["high" if overrun_is_high else "low"])
            - overrun_extreme
        ) <= EPSILON
        and (
            float(chunk[offset]["high"])
            > max(float(chunk[offset]["p1"]), float(chunk[offset]["p2"]))
            + EPSILON
            if overrun_is_high
            else float(chunk[offset]["low"])
            < min(float(chunk[offset]["p1"]), float(chunk[offset]["p2"]))
            - EPSILON
        )
    ]
    owner_offsets = [
        offset for offset in member_offsets
        if offset in set(owner_p2_offsets + owner_internal_range_offsets)
    ]
    member_indices = [int(chunk[offset]["idx"]) for offset in member_offsets]
    core_indices = [int(chunk[offset]["idx"]) for offset in core_offsets]
    owner_indices = [int(chunk[offset]["idx"]) for offset in owner_offsets]
    single_center_clean = bool(
        role_payload.get("valid")
        and len(centers) == 1
        and 0 < member_count < 9
        and member_count == len(member_offsets)
        and len(core_offsets) == 3
        and members_are_contiguous
        and owner_offsets
        and not protected
        and hard_failures == []
        and (
            not apply_third_bsp_gate
            or not third_bsp_boundary_violations
            and not third_bsp_return_violations
        )
    )
    facts.update({
        "selected_role_valid": bool(role_payload.get("valid")),
        "selected_center_count": len(centers),
        "selected_center_core_indices": core_indices,
        "selected_center_member_indices": member_indices,
        "selected_center_member_count": member_count,
        "members_are_contiguous": members_are_contiguous,
        "overrun_extreme_price": float(overrun_extreme),
        "overrun_extreme_kind": "high" if overrun_is_high else "low",
        "overrun_extreme_member_indices": owner_indices,
        "overrun_extreme_owned_by_member_p2": bool(owner_p2_offsets),
        "overrun_extreme_owned_by_member_internal_range": bool(
            owner_internal_range_offsets
        ),
        "protected_structure_violations": protected,
        "hard_structure_violations": list(hard_failures or []),
        "third_bsp_boundary_violations": third_bsp_boundary_violations,
        "third_bsp_return_violations": third_bsp_return_violations,
        "passed": single_center_clean,
    })
    facts["_selected_role_payload"] = dict(role_payload)
    if not single_center_clean:
        facts["failure"] = (
            "overrun_extreme_not_owned_by_single_center_member"
            if not owner_offsets
            else "single_center_joint_role_not_hard_clean"
        )
    return facts


def _single_center_one_sided_endpoint_policy_enabled(
    requested: bool | None,
) -> bool:
    """Resolve V69 endpoint admission, including receipt-bound prefix replay."""
    if requested is not None:
        return bool(requested)
    from .confirmed_reverse_bsp_boundary import (
        prefix_replay_one_sided_endpoint_setting,
    )

    replay_setting = prefix_replay_one_sided_endpoint_setting()
    if replay_setting is not None:
        return bool(replay_setting)
    return RULE_VERSION in SINGLE_CENTER_DIRECTIONAL_RULE_VERSIONS


def _candidate_terminal_is_v28_qualified(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
    allow_single_center_one_sided_directional_endpoint: bool | None = None,
) -> bool:
    """V28 tail endpoint OR gate; keep the old global-extreme helper strict."""
    if _candidate_terminal_is_directional_p1_p2_extreme(
        domain, candidate, proof_cache=proof_cache
    ):
        return True
    if (
        _single_center_one_sided_endpoint_policy_enabled(
            allow_single_center_one_sided_directional_endpoint
        )
        and candidate.get(
            "single_center_one_sided_directional_endpoint_used"
        ) is True
        and (
            candidate.get(
                "single_center_one_sided_directional_endpoint_evidence"
            ) or {}
        ).get("passed") is True
    ):
        # This only preserves an already source/role/BSP-validated structural
        # candidate in the endpoint-qualified graph.  It grants no completion
        # witness; existing independent successor channels must still do that.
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
    qualification_suffix=None,
    allow_single_center_one_sided_directional_endpoint: bool | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Apply the V27 tail eligibility order to an independently built graph.

    The input graph must have been enumerated with the legacy reverse-origin
    gate disabled.  Endpoint qualification comes first, then the existing
    bottom-up reverse-origin rule.  Exact retained historical cuts are the only
    endpoint exception.
    """
    endpoint_qualified: dict[int, list[dict[str, Any]]] = {}
    for start, options in structural_candidates.items():
        if qualification_suffix is not None and start >= qualification_suffix.cut:
            continue
        for candidate in options:
            edge = (int(start), int(candidate["end_offset"]) + 1)
            if (
                _candidate_terminal_is_v28_qualified(
                    domain,
                    candidate,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=proof_cache,
                    allow_single_center_one_sided_directional_endpoint=(
                        allow_single_center_one_sided_directional_endpoint
                    ),
                )
                or edge in retained_complete_edges
            ):
                endpoint_qualified.setdefault(int(start), []).append(
                    dict(candidate)
                )
    if qualification_suffix is None:
        return _filter_reverse_origin_candidates(domain, endpoint_qualified)
    qualification_suffix.endpoint_admissions = {
        start: tuple(candidate["end_offset"] for candidate in options)
        for start, options in endpoint_qualified.items()
    }
    accepted, rejected = qualification_suffix.natural, qualification_suffix.natural_rejections
    if qualification_suffix.prefix is not None:
        endpoint_qualified, accepted, rejected = qualification_suffix.prefix.natural_subset(
            qualification_suffix, endpoint_qualified,
        )
    return _filter_reverse_origin_candidates(
        domain, endpoint_qualified, accepted_suffix=accepted, rejected_suffix=rejected,
    )


def _v30_three_seg_strict_successor_qualified_graph(
    domain: Sequence[Mapping[str, Any]],
    structural_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    natural_q0_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    retained_complete_edges: frozenset[tuple[int, int]] = frozenset(),
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
    qualification_suffix=None,
    allow_single_center_one_sided_directional_endpoint: bool | None = None,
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
    accepted = dict(qualification_suffix.accepted) if qualification_suffix is not None else {}
    rejected = list(qualification_suffix.rejected) if qualification_suffix is not None else []
    qualification_witnesses = dict(qualification_suffix.qualifications) if qualification_suffix is not None else {}
    rooted_completion_witnesses = dict(qualification_suffix.rooted) if qualification_suffix is not None else {}
    ordered = sorted(
        (
            dict(candidate)
            for start, options in structural_candidates.items()
            if qualification_suffix is None or start < qualification_suffix.cut
            for candidate in options
        ),
        key=lambda candidate: (
            -int(candidate["start_offset"]),
            int(candidate["end_offset"]),
        ),
    )
    previous_start = -1
    restored_start = False
    prefix = qualification_suffix.prefix if qualification_suffix is not None else None
    for candidate in ordered:
        start = int(candidate["start_offset"])
        if prefix is not None:
            if start != previous_start:
                previous_start = start
                saved = prefix.v30_start(
                    qualification_suffix, start, natural_q0_graph, accepted, rooted_completion_witnesses,
                )
                restored_start = saved is not None
                if saved is not None:
                    restored, old_rejected, old_qualification, old_rooted = saved
                    if restored:
                        accepted[start] = restored
                    rejected.extend(old_rejected)
                    qualification_witnesses.update({(start, end): proof for end, proof in old_qualification.items()})
                    rooted_completion_witnesses.update({(start, end): proof for end, proof in old_rooted.items()})
            if restored_start:
                continue
        end = int(candidate["end_offset"])
        edge = (start, end + 1)
        qualification_witness: dict[str, Any] | None = None
        natural_endpoint_qualified = (
            end in qualification_suffix.endpoint_admissions.get(start, ())
            if qualification_suffix is not None and not retained_complete_edges
            else _candidate_terminal_is_v28_qualified(
                domain,
                candidate,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=proof_cache,
                allow_single_center_one_sided_directional_endpoint=(
                    allow_single_center_one_sided_directional_endpoint
                ),
            )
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
                domain, surviving_q0, candidate, proof_cache=proof_cache
            )
            if strict_c is None:
                strict_c = _v32_completed_successor_chain_witness(
                    domain,
                    accepted,
                    candidate,
                    rooted_completion_witnesses,
                    proof_cache=proof_cache,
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
                domain, surviving_q0, admitted, proof_cache=proof_cache
            )
            if rooted_witness is None:
                rooted_witness = _v32_completed_successor_chain_witness(
                    domain,
                    accepted,
                    admitted,
                    rooted_completion_witnesses,
                    proof_cache=proof_cache,
                )
        if rooted_witness is not None:
            rooted_completion_witnesses[edge] = dict(rooted_witness)
    for options in accepted.values():
        options.sort(key=lambda candidate: int(candidate["end_offset"]))
    if qualification_suffix is not None:
        qualification_suffix.rooted = rooted_completion_witnesses
    return accepted, rejected, qualification_witnesses


def _independent_v30_qualification_result(
    result: tuple[
        dict[int, list[dict[str, Any]]],
        list[dict[str, Any]],
        dict[tuple[int, int], dict[str, Any]],
    ],
) -> tuple[
    dict[int, list[dict[str, Any]]],
    list[dict[str, Any]],
    dict[tuple[int, int], dict[str, Any]],
]:
    """Reproduce a second V30 result without rerunning qualification.

    Repeated qualification shallow-copies accepted structural candidates, so
    their nested structural evidence remains shared with the source graph.
    Rejections and qualification witnesses are rebuilt independently.  Within
    one result, an admitted candidate's witness is a distinct top-level dict
    whose nested evidence is shared with the edge-witness table.
    """
    accepted, rejected, qualification_witnesses = result
    copied_witnesses = deepcopy(qualification_witnesses)
    copied_accepted: dict[int, list[dict[str, Any]]] = {}
    for start, options in accepted.items():
        copied_options: list[dict[str, Any]] = []
        for candidate in options:
            copied_candidate = dict(candidate)
            if "three_seg_strict_successor_qualification_witness" in candidate:
                edge = (int(start), int(candidate["end_offset"]) + 1)
                copied_witness = copied_witnesses.get(edge)
                if copied_witness is None:
                    raise RuntimeError(
                        "V30 qualification result lost its edge witness"
                    )
                copied_candidate[
                    "three_seg_strict_successor_qualification_witness"
                ] = dict(copied_witness)
            copied_options.append(copied_candidate)
        copied_accepted[int(start)] = copied_options
    return copied_accepted, deepcopy(rejected), copied_witnesses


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
    *,
    proof_cache: _V28EndpointProofCache | None = None,
    _local_evidence=None,
    reverse_structure_allowed: Callable[[Mapping[str, Any], Mapping[str, Any]], bool] | None = None,
) -> dict[str, Any] | None:
    """Return an independently checkable opposite formed-structure witness."""
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    if (_local_evidence is None and any(row.get("is_sure") is False for row in domain[start : end + 1])):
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
            or not (
                _local_evidence.extreme(reverse, _candidate_terminal_is_directional_p1_p2_extreme, proof_cache)
                if _local_evidence is not None
                else _candidate_terminal_is_directional_p1_p2_extreme(
                    domain, reverse, proof_cache=proof_cache
                )
            )
            or (_local_evidence is None and any(
                row.get("is_sure") is False
                for row in domain[reverse_start : reverse_end + 1]
            ))
        ):
            continue
        if reverse_structure_allowed is not None and not reverse_structure_allowed(
            candidate, {
                "confirmation_channel": "immediate_strict_reverse",
                "reverse_structure_range": [int(domain[reverse_start]["idx"]), int(domain[reverse_end]["idx"])],
            },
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
    *,
    proof_cache: _V28EndpointProofCache | None = None,
    _local_evidence=None,
    reverse_structure_allowed: Callable[[Mapping[str, Any], Mapping[str, Any]], bool] | None = None,
) -> dict[str, Any] | None:
    """Return an immediate proof whose strict terminal root survives Q0."""
    witness = _v27_reverse_structure_confirmation_witness(
        domain,
        surviving_natural_q0_graph,
        candidate,
        proof_cache=proof_cache,
        reverse_structure_allowed=reverse_structure_allowed,
        _local_evidence=_local_evidence,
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
    *,
    proof_cache: _V28EndpointProofCache | None = None,
    reverse_structure_allowed: Callable[[Mapping[str, Any], Mapping[str, Any]], bool] | None = None,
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
        if reverse_structure_allowed is not None and not reverse_structure_allowed(
            candidate, {
                "confirmation_channel": "completed_successor_chain",
                "reverse_structure_range": [int(domain[reverse_start]["idx"]), int(domain[reverse_end]["idx"])],
            },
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
            _candidate_terminal_is_directional_p1_p2_extreme(
                domain, reverse, proof_cache=proof_cache
            )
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
    *,
    proof_cache: _V28EndpointProofCache | None = None,
    reverse_structure_allowed: Callable[[Mapping[str, Any], Mapping[str, Any]], bool] | None = None,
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
        if reverse_structure_allowed is not None and not reverse_structure_allowed(
            candidate, {
                "confirmation_channel": "delayed_strict_successor_confirmation",
                "reverse_structure_range": [int(domain[reverse_start]["idx"]), int(domain[reverse_end]["idx"])],
            },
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
            _candidate_terminal_is_directional_p1_p2_extreme(
                domain, reverse, proof_cache=proof_cache
            )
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
    _local_evidence=None,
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
        or (_local_evidence is None and any(row.get("is_sure") is False for row in domain[start : end + 1]))
        or not (
            _local_evidence.extreme(candidate, _candidate_terminal_is_directional_p1_p2_extreme, proof_cache)
            if _local_evidence is not None
            else _candidate_terminal_is_directional_p1_p2_extreme(
                domain, candidate, proof_cache=proof_cache
            )
        )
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
            or (_local_evidence is None and any(
                row.get("is_sure") is False
                for row in domain[reverse_start : reverse_end + 1]
            ))
            or (
                _local_evidence.extreme(reverse, _candidate_terminal_is_directional_p1_p2_extreme, proof_cache)
                if _local_evidence is not None
                else _candidate_terminal_is_directional_p1_p2_extreme(
                    domain, reverse, proof_cache=proof_cache
                )
            )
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
    _source_ranges: CompletionSourceRanges | None = None,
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
    source_ranges = (
        _source_ranges
        if type(_source_ranges) is CompletionSourceRanges
        and _source_ranges.matches(domain)
        and 0 <= start <= end < len(domain)
        else None
    )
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
        or (
            not source_ranges.all_confirmed(start, end + 1)
            if source_ranges is not None
            else any(row.get("is_sure") is False for row in domain[start : end + 1])
        )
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
    physical_count = physical_end_offset - reverse_start + 1
    if source_ranges is not None:
        # The entire physical suffix still passes the original confirmation
        # and alternation gates.  Query source facts built once for this graph
        # rather than rereading/copying that same long suffix per candidate.
        if (
            not opposite
            or str(domain[reverse_start].get("direction") or "") != opposite
            or not source_ranges.all_confirmed(reverse_start, physical_end_offset + 1)
            or not source_ranges.alternates(reverse_start, physical_end_offset + 1)
        ):
            return None
        evidence_rows = None
        evidence_size = physical_end_offset - start + 1
    else:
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
        evidence_size = len(evidence_rows)
    cut_idx = int(domain[end]["idx"])
    leave_idx = int(domain[reverse_start]["idx"])
    physical_end_idx = int(domain[physical_end_offset]["idx"])
    selected: tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]] | None = None
    # Role evidence is frozen at the earliest complete odd frontier containing
    # the real confirmation.  Later pending atoms may not retroactively supply
    # center membership or a different role interpretation for this event.
    minimum_event_frontier = max(5, end - start + 3)
    frontier_sizes: Sequence[int] = range(
        minimum_event_frontier, evidence_size + 1, 2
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
                    and exact_frontier_size <= evidence_size
                    and (
                        exact_frontier_size - minimum_event_frontier
                    ) % 2 == 0
                    and (
                        confirmation_upper_bound is None
                        or int((domain[start + exact_frontier_size - 1] if source_ranges is not None else evidence_rows[exact_frontier_size - 1])["idx"])
                        < int(confirmation_upper_bound)
                    )
                    else ()
                )
    for frontier_size in frontier_sizes:
        if (
            confirmation_upper_bound is not None
            and int((domain[start + frontier_size - 1] if source_ranges is not None else evidence_rows[frontier_size - 1])["idx"])
            >= int(confirmation_upper_bound)
        ):
            break
        role_rows = (
            domain[start : start + frontier_size]
            if source_ranges is not None
            else evidence_rows[:frontier_size]
        )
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
        "reverse_physical_tail_segment_count": physical_count,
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
        role_rows = domain[start : start + frontier_size]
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
    from .l1_window_dependencies import prove_l1_return_tail

    return prove_l1_return_tail(
        tail_rows,
        protect_origin_prefix=third_bsp_context.protect_origin_prefix,
        segment_by_idx=segment_by_idx,
        compute=lambda: _compute_v45_confirmed_return_tail_hard_gates(
            tail_rows,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
        ),
    )


def _compute_v45_confirmed_return_tail_hard_gates(
    tail_rows: Sequence[Mapping[str, Any]],
    *,
    third_bsp_context: L0ThirdBspContext,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None,
) -> bool:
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
    if stable_terminal_unabsorbable_ddgg_witness(
        tail_rows, allow_failed_breakout_return=True,
    ) is not None:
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
    allow_nonextreme_three_segment_end: bool = False,
) -> tuple[L0ThirdBspContext, dict[str, Any], Mapping[str, Any]] | None:
    """Rebuild native A and its first confirmed reverse atom as of that atom.

    This grants neither natural-Q0 nor soft-three qualification.  Future
    physical source is deliberately absent from the evidence context.
    """
    start, end = int(candidate["start_offset"]), int(candidate["end_offset"])
    if (
        candidate.get("qualified_by_strict_successor") is True
        or end + 1 >= len(domain)
        or not _candidate_start_is_directional_p1_p2_extreme(domain, candidate)
        or any(row.get("is_sure") is not True for row in domain[start:end + 2])
    ):
        return None
    if allow_nonextreme_three_segment_end:
        from .fixed_core_member_continuity import bridge_source_fields_were_explicit

        if (
            end - start + 1 != 3
            or candidate.get("partition_endpoint_status") != "three_segment_terminal_extreme_soft"
            or any(not bridge_source_fields_were_explicit(row) for row in domain[start:end + 2])
        ):
            return None
    elif (
        (start, end + 1) not in strict_edges
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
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
    allow_nonextreme_three_segment_end: bool = False,
) -> dict[str, Any] | None:
    start, end = int(candidate["start_offset"]), int(candidate["end_offset"])
    if end + 1 >= len(domain):
        return None
    reverse = domain[end + 1]
    origin, terminal = float(domain[start]["p1"]), float(reverse["p2"])
    up = candidate["direction"] == "up"
    if not (terminal < origin - EPSILON if up else terminal > origin + EPSILON):
        return None
    facts = _v50_confirmed_reverse_prefix_facts(
        domain, candidate,
        strict_edges=strict_edges,
        allow_nonextreme_three_segment_end=allow_nonextreme_three_segment_end,
    )
    if facts is None:
        return None
    _bounded, role, reverse = facts
    confirm = int(reverse["idx"])
    return {
        "policy": "confirmed_reverse_atom_origin_break",
        "confirmation_channel": "confirmed_reverse_atom_origin_break",
        "completed_candidate_range": [int(domain[start]["idx"]), int(domain[end]["idx"])],
        "completed_candidate_terminal_is_directional_extreme": not allow_nonextreme_three_segment_end,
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


def _add_independently_anchored_short_reverse_completions(
    domain: Sequence[Mapping[str, Any]],
    raw_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    completed: dict[int, list[dict[str, Any]]],
    confirmations: dict[tuple[int, int], dict[str, Any]],
    preferred_boundaries: dict[tuple[int, int], dict[str, Any]],
    strict_edges: frozenset[tuple[int, int]],
) -> None:
    """Admit a three-source cut after a boundary already proved before its reversal."""
    predecessor_edges: dict[int, list[tuple[int, int]]] = {}
    for edge in confirmations:
        predecessor_edges.setdefault(edge[1], []).append(edge)

    for start, options in sorted(raw_structure_graph.items()):
        end = start + 3
        edge = (start, end)
        predecessors = predecessor_edges.get(start, ())
        if not predecessors or edge in confirmations or edge in strict_edges or end >= len(domain):
            continue
        confirming_idx = int(domain[end]["idx"])
        # The cut must have existed before the break. A later candidate to
        # the same boundary cannot supply or revoke that earlier evidence.
        established = [
            prior for prior in predecessors
            if _independent_predecessor_confirmed_before(confirmations[prior], confirming_idx)
        ]
        if not established:
            continue
        for candidate in options:
            if (
                int(candidate["end_offset"]) + 1 != end
                or str(domain[start - 1]["direction"]) == str(candidate["direction"])
                or candidate.get("partition_endpoint_status") != "three_segment_terminal_extreme_soft"
            ):
                continue
            witness = _v50_confirmed_reverse_atom_origin_break_witness(
                domain, candidate, strict_edges=strict_edges,
                allow_nonextreme_three_segment_end=True,
            )
            if witness is None:
                continue
            witness["independent_predecessor_required"] = True
            completed.setdefault(start, []).append(dict(candidate))
            completed[start].sort(key=lambda value: int(value["end_offset"]))
            confirmations[edge] = witness
            predecessor_edges.setdefault(end, []).append(edge)
            # Reuse the path preference for boundaries that have a legal
            # suffix. Neither this preference nor the new witness certifies A.
            for prior in established:
                preferred_boundaries.setdefault(prior, confirmations[prior])
            preferred_boundaries.setdefault(edge, witness)
            break


def _independent_predecessor_confirmed_before(
    witness: Mapping[str, Any], confirming_idx: int,
) -> bool:
    return (
        witness.get("source_atoms_all_confirmed") is True
        and witness.get("confirmation_effective_seg_idx") is not None
        and completion_available_frontier(witness) < confirming_idx
    )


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
    reuse_nonterminal_suffix: bool = False,
    completion_barriers: Sequence[tuple[int, int]] = (),
    v70_frozen_edges: Mapping[
        tuple[int, int], tuple[dict[str, Any], dict[str, Any]] | None
    ] | None = None,
    v70_frozen_v47: Mapping[tuple[int, int], dict[str, Any]] | None = None,
    v70_frozen_aux: Mapping[str, Any] | None = None,
    _pre_barrier_snapshot_sink: dict[str, Any] | None = None,
    _pre_barrier_snapshot: Mapping[str, Any] | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], dict[tuple[int, int], dict[str, Any]]]:
    completed: dict[int, list[dict[str, Any]]] = {}
    confirmations: dict[tuple[int, int], dict[str, Any]] = {}
    cross_boundary_options: dict[
        tuple[int, int], tuple[dict[str, Any], dict[str, Any]]
    ] = {}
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
    unified_completion_policy = bool(
        selected_l0_ruleset() == "ver9"
        and third_bsp_context is not None
        and third_bsp_context.protect_origin_prefix
    )
    successor_completion_enabled = bool(
        allow_strict_successor_confirmation and not unified_completion_policy
    )
    if delayed_reverse_eligible_edges is None:
        delayed_reverse_eligible_edges = frozenset(
            (int(start), int(candidate["end_offset"]) + 1)
            for start, options in qualified_structure_graph.items()
            for candidate in options
        )
    external_span_reasons_cache = (
        v70_frozen_aux.get("shared_span_reasons_cache")
        if v70_frozen_aux is not None
        else None
    )
    external_full_tail_reasons_cache = (
        v70_frozen_aux.get("shared_full_tail_reasons_cache")
        if v70_frozen_aux is not None
        else None
    )

    def _finalize_from_pre_barrier(
        comp_in: dict[int, list[dict[str, Any]]],
        conf_in: dict[tuple[int, int], dict[str, Any]],
        cb_in: Mapping[tuple[int, int], tuple[dict[str, Any], dict[str, Any]]],
        v66_rooted_in: Mapping[tuple[int, int], dict[str, Any]],
        v66_legacy_in: Mapping[tuple[int, int], dict[str, Any]],
        strict_edges_in: frozenset[tuple[int, int]],
        natural_root_ranges_in: Mapping[tuple[int, int], str],
    ) -> tuple[dict[int, list[dict[str, Any]]], dict[tuple[int, int], dict[str, Any]]]:
        comp = comp_in
        conf = conf_in
        if completion_barriers:
            from .confirmed_reverse_bsp_boundary import completed_without_crossing

            comp = completed_without_crossing(
                comp, tuple(completion_barriers)
            )
            available_edges = {
                (int(start), int(candidate["end_offset"]) + 1)
                for start, options in comp.items()
                for candidate in options
            }
            conf = {
                edge: witness
                for edge, witness in conf.items()
                if edge in available_edges
            }

        if unified_completion_policy and not retained_complete_edges:
            from .v66_completeness import apply_dead_end_unabsorbable_successor_rescue

            rescue_structure_graph = qualified_structure_graph
            rescue_terminal_pending_allowed = terminal_pending_allowed
            if completion_barriers:
                rescue_structure_graph = completed_without_crossing(
                    qualified_structure_graph, tuple(completion_barriers)
                )
                if terminal_pending_allowed is not None:
                    barrier_end = int(completion_barriers[-1][1])

                    def rescue_terminal_pending_allowed(start):
                        return (
                            int(start) >= barrier_end
                            and terminal_pending_allowed(start)
                        )

            apply_dead_end_unabsorbable_successor_rescue(
                domain,
                rescue_structure_graph,
                comp,
                conf,
                rooted_completion_map=v66_rooted_in,
                legacy_strict_confirmation_map=v66_legacy_in,
                delayed_reverse_eligible_edges=delayed_reverse_eligible_edges,
                natural_root_ranges=natural_root_ranges_in,
                strict_edges=strict_edges_in,
                third_bsp_context=third_bsp_context,
                stable_ddgg_fn=stable_terminal_unabsorbable_ddgg_witness,
                forming_bsp_fn=_forming_tail_third_bsp_facts,
                terminal_is_extreme=lambda reverse: _candidate_terminal_is_directional_p1_p2_extreme(
                    domain, reverse, proof_cache=proof_cache
                ),
                terminal_pending_allowed=rescue_terminal_pending_allowed,
                _external_span_reasons_cache=external_span_reasons_cache,
                _external_full_tail_reasons_cache=external_full_tail_reasons_cache,
            )
        # The original completion graph, including V66 rescue edges, must reach
        # its fixed point before the supplemental cross-boundary evidence can win
        # display selection.  Otherwise a later reference can erase an older edge
        # that the rescue's backward propagation still needs as a real capability.
        for edge, (candidate, cross_witness) in cb_in.items():
            existing = conf.get(edge)
            if existing is not None and completion_available_frontier(existing) <= completion_available_frontier(cross_witness):
                continue
            start = int(edge[0])
            if existing is None:
                if not any(
                    int(value["end_offset"]) + 1 == int(edge[1])
                    for value in comp.get(start, ())
                ):
                    comp.setdefault(start, []).append(dict(candidate))
                    comp[start].sort(key=lambda value: int(value["end_offset"]))
            conf[edge] = dict(cross_witness)
        if unified_completion_policy and allow_legal_reverse_origin_break_confirmation and raw_structure_graph:
            _add_independently_anchored_short_reverse_completions(
                domain, raw_structure_graph, comp, conf,
                member_overlap_boundaries, strict_edges_in,
            )
        if completion_barriers:
            comp = completed_without_crossing(
                comp, tuple(completion_barriers)
            )
            available_edges = {
                (int(start), int(candidate["end_offset"]) + 1)
                for start, options in comp.items()
                for candidate in options
            }
            conf = {
                edge: witness
                for edge, witness in conf.items()
                if edge in available_edges
            }
        return comp, conf

    if _pre_barrier_snapshot is not None and _pre_barrier_snapshot.get("ready") is True:
        member_overlap_boundaries.update({
            e: dict(w)
            for e, w in _pre_barrier_snapshot["member_overlap_boundaries"].items()
        })
        return _finalize_from_pre_barrier(
            {int(s): [dict(c) for c in opts] for s, opts in _pre_barrier_snapshot["completed"].items()},
            {e: dict(w) for e, w in _pre_barrier_snapshot["confirmations"].items()},
            _pre_barrier_snapshot["cross_boundary_options"],
            _pre_barrier_snapshot["v66_rooted_completion_map"],
            _pre_barrier_snapshot["v66_legacy_strict_confirmation_map"],
            _pre_barrier_snapshot["strict_edges"],
            _pre_barrier_snapshot["natural_root_ranges"],
        )
    scan = None
    # The independent-boundary review reads the entire current confirmed
    # domain. A changed tail can invalidate an earlier negative or rooted
    # decision, so the old prefix-only suffix checkpoint cannot prove reuse.
    if reuse_nonterminal_suffix and not retained_complete_edges and not unified_completion_policy:
        from .l1_completion_suffix import open_l1_completion_scan

        scan = open_l1_completion_scan(
            domain, qualified_structure_graph, strict_graph,
            delayed_reverse_eligible_edges,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            mode=(
                RULE_VERSION,
                allow_strict_successor_confirmation,
                allow_legal_reverse_origin_break_confirmation,
                allow_reverse_third_bsp_completion,
                allow_same_direction_third_bsp_return_completion,
                allow_origin_prefix_member_overlap_completion,
            ),
        )
    from .seeded_candidate_rebuild import require_checkpoint
    from .causal_completion_replay import open_return_replay

    # A closed checkpoint can prove that a real edge has no nonterminal
    # completion. Reusing that negative decision also skips the proof work.
    suffix_reused = scan is not None and any(
        scan.reuses(start) and options for start, options in qualified_structure_graph.items()
    )
    return_replay = None
    if allow_same_direction_third_bsp_return_completion and not retained_complete_edges:
        return_replay = open_return_replay(domain, third_bsp_context, segment_by_idx, mode=RULE_VERSION)
    if suffix_reused or return_replay is None:
        require_checkpoint("completion_graphs_resumed", suffix_reused)
    proof_records = scan.proofs if scan is not None else None
    strict_edges = frozenset(
        (int(strict_start), int(strict_candidate["end_offset"]) + 1)
        for strict_start, options in strict_graph.items()
        for strict_candidate in options
    )
    domain_position_by_idx = {
        int(row["idx"]): position for position, row in enumerate(domain)
    }
    from types import FunctionType
    from .search_runtime import current_search_runtime

    source_ranges = (
        CompletionSourceRanges.build(domain)
        if allow_terminal_pending_reverse_confirmation
        and type(third_bsp_context) is L0ThirdBspContext
        and type(terminal_pending_allowed) is FunctionType
        and terminal_pending_allowed.__module__ == __name__
        and terminal_pending_allowed.__qualname__
        == "_solve_whole_priority_rows.<locals>.v26_physical_terminal_allowed"
        and current_search_runtime() is None
        else None
    )

    def return_witness_for(candidate, bound):
        return _v45_same_direction_third_bsp_return_completion_witness(
            domain, strict_graph, candidate,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            strict_edges=strict_edges,
            domain_position_by_idx=domain_position_by_idx,
            confirmation_upper_bound=bound,
        )
    v47_reference_options_by_end_direction: dict[
        tuple[int, str], list[dict[str, Any]]
    ] = {}
    if v70_frozen_v47 is not None:
        for fv_edge, fv_witness in v70_frozen_v47.items():
            fv_ch = str(fv_witness.get("confirmation_channel") or "")
            if (
                fv_ch == "entry_tail_reference_third_bsp"
                or allow_origin_prefix_member_overlap_completion
            ):
                member_overlap_boundaries[fv_edge] = dict(fv_witness)
    if (
        allow_origin_prefix_member_overlap_completion
        and third_bsp_context is not None
    ):
        if v70_frozen_v47 is None:
            from .l1_window_dependencies import active_l1_role_bank

            l1_dependency_bank = active_l1_role_bank()
            # Each native strict suffix is reconstructed once.  Outer candidates
            # only query this same-end/direction cache, avoiding an O(N^3) nested
            # scan across historical candidates.
            for inner_start, inner_options in strict_graph.items():
                for inner_candidate in inner_options:
                    inner_end = int(inner_candidate["end_offset"])
                    inner_edge = (int(inner_start), inner_end + 1)
                    if scan is not None and scan.reuses(inner_start):
                        reference = proof_records.references.get(inner_edge)
                    else:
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
                    if proof_records is not None:
                        proof_records.references[inner_edge] = reference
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
            if proof_records is not None:
                member_overlap_boundaries.update(proof_records.v47_boundaries)
            for outer_start, outer_options in qualified_structure_graph.items():
                if scan is not None and scan.reuses(outer_start):
                    continue
                for outer_candidate in outer_options:
                    if l1_dependency_bank is not None:
                        bucket_key = (
                            int(outer_candidate["end_offset"]),
                            str(outer_candidate.get("direction") or ""),
                        )
                        if not v47_reference_options_by_end_direction.get(bucket_key):
                            # With no current contained reference, no outer V47
                            # witness is possible, even if its role is hard-clean.
                            l1_dependency_bank.counts["v47_no_reference"] += 1
                            continue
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

    if proof_records is not None:
        proof_records.v47_boundaries.update(member_overlap_boundaries)
    immediate_confirmation_map = proof_records.immediate if proof_records is not None else {}
    rooted_completion_map = proof_records.rooted if proof_records is not None else {}
    legacy_strict_confirmation_map = proof_records.legacy_strict if proof_records is not None else {}
    canonical_successor_map = proof_records.successors if proof_records is not None else {}
    # Preserve real strict-reverse capabilities for V66's right-to-left
    # dependency closure. Supplemental reference evidence is selected only
    # after that native graph has reached its fixed point.
    v66_rooted_completion_map: dict[tuple[int, int], dict[str, Any]] = {}
    v66_legacy_strict_confirmation_map: dict[
        tuple[int, int], dict[str, Any]
    ] = {}
    natural_root_ranges = {
        (int(domain[int(s)]["idx"]), int(domain[int(c["end_offset"])]["idx"])): str(c["direction"])
        for s, options in strict_graph.items() for c in options
    }
    from .internal_rebound_boundary import InternalReboundBoundaryGuard

    rebound_guard = (
        InternalReboundBoundaryGuard(
            domain,
            physical_rows=third_bsp_context.rows,
        )
        if selected_l0_ruleset() == "ver9"
        and third_bsp_context is not None
        and third_bsp_context.protect_origin_prefix
        else None
    )

    local_evidence = None
    if (unified_completion_policy and scan is None and not retained_complete_edges
            and third_bsp_context._bsp_reads is None and _v70_native_source_preparation_available()):
        from .v70_local_evidence import open_evidence
        local_evidence = open_evidence(domain, RULE_VERSION)
        if local_evidence is not None and rebound_guard is not None:
            rebound_guard._prefix_role_proof = local_evidence.open_role

    # A V68 probe can move the left boundary or add many rows. Only
    # consume fixed-horizon negatives after sealing its entire physical slice.
    reference_guard = None
    if (unified_completion_policy and scan is None and not retained_complete_edges
            and type(third_bsp_context) is L0ThirdBspContext
            and third_bsp_context._historical_role_bank is not None
            and current_search_runtime() is None and _v70_native_source_preparation_available()):
        reference_guard = third_bsp_context._historical_role_bank.reference_guard(
            domain, RULE_VERSION, third_bsp_context._historical_role_writer,
        )

    from .completion_frontiers import (
        ALL, BRIDGE, CROSS, NINE, RETURN, TERMINAL, CompletionFrontiers,
    )
    frontiers = None
    if (unified_completion_policy and scan is None and return_replay is None
            and current_search_runtime() is None and _v70_native_source_preparation_available()
            and type(third_bsp_context) is L0ThirdBspContext
            and _native_frontier_methods(third_bsp_context)):
        frontiers = CompletionFrontiers.build(domain, third_bsp_context, local_evidence, EPSILON)

    # For these two pure reference witnesses the final three-source
    # core has an inexpensive necessary condition independent of the
    # candidate start. All positives still use the original verifier.
    reference_mask = None
    if (frontiers is not None and len(domain) >= 48 and scan is None
            and (local_evidence is None or not local_evidence.append or len(domain) > 512)
            and _native_event_replay(third_bsp_context)
            and _reference_queries_intact()):
        reference_mask = frontiers.reference_possibilities()

    # A fixed-origin replay still obtains its own candidates, applies the
    # initial admission gate and proves every head and adjacent reverse.
    # Share only the interior, before terminal eligibility or any choice.
    alternate_inputs = None
    if (frontiers is not None and reference_mask is not None and local_evidence is not None
            and len(domain) >= 192 and unified_completion_policy and rebound_guard is not None
            and allow_reverse_third_bsp_completion is True
            and allow_same_direction_third_bsp_return_completion is True
            and allow_legal_reverse_origin_break_confirmation is True
            and allow_strict_successor_confirmation is True
            and allow_terminal_pending_reverse_confirmation is True
            and not allow_origin_prefix_member_overlap_completion and not successor_completion_enabled
            and not completion_barriers and not retained_complete_edges and not reuse_nonterminal_suffix
            and v70_frozen_edges is None and v70_frozen_v47 is None
            and (v70_frozen_aux is None or type(v70_frozen_aux) is dict
                 and v70_frozen_aux.keys() <= {"shared_span_reasons_cache", "shared_full_tail_reasons_cache"})
            and scan is None and return_replay is None and reference_guard is None
            and _pre_barrier_snapshot_sink is not None):
        alternate_inputs = _visible_evidence.bind(
            domain, third_bsp_context, segment_by_idx, local_evidence,
            strict_graph, qualified_structure_graph, proof_cache, frontiers, reference_mask,
        )
    interior = alternate_inputs.read if alternate_inputs is not None else None
    pending_choices = alternate_inputs.write if alternate_inputs is not None else None

    def independent_structural_witness(candidate, witness):
        if rebound_guard is not None and rebound_guard.observation(candidate, witness) is not None:
            return None
        if (rebound_guard is not None and witness is not None
                and witness.get("confirmation_channel") in {
                    "immediate_strict_reverse", "delayed_strict_successor_confirmation",
                    "completed_successor_chain", "terminal_pending_reverse_no_extreme",
                }):
            # Keep the event index distinct from the source frontier actually
            # consulted when accepting the independent completion boundary.
            frontier = int(domain[-1]["idx"])
            return {
                **dict(witness),
                "boundary_independence_policy": INTERNAL_REBOUND_BOUNDARY_POLICY,
                "boundary_decision_asof_seg_idx": frontier,
                "evidence_confirmation_asof_seg_idx": max(
                    frontier, int(witness.get("evidence_confirmation_asof_seg_idx") or 0),
                ),
            }
        return witness

    def structural_witness_allowed(candidate, witness):
        return independent_structural_witness(candidate, witness) is not None

    structural_admission = structural_witness_allowed if rebound_guard is not None else None

    # V32 deliberately does not trust a supplied witness map.  Production and
    # final audit both rebuild the chain from current candidates and source.
    _ = strict_successor_qualification_witnesses
    for start, options in qualified_structure_graph.items():
        if scan is not None and scan.reuses(start):
            continue
        for candidate in options:
            end = int(candidate["end_offset"]) + 1
            edge = (int(start), end)
            if v70_frozen_edges is not None and edge in v70_frozen_edges:
                continue
            if interior is not None and edge in interior:
                attached = interior[edge][1]
                if attached is not None:
                    immediate_confirmation_map[edge] = attached
                continue
            witness = _v27_reverse_structure_confirmation_witness(
                domain,
                qualified_structure_graph,
                candidate,
                proof_cache=proof_cache, _local_evidence=local_evidence,
                reverse_structure_allowed=structural_admission,
            )
            witness = independent_structural_witness(candidate, witness)
            if witness is not None:
                immediate_confirmation_map[edge] = dict(witness)
    ordered = sorted(
        (
            dict(candidate)
            for start, options in qualified_structure_graph.items()
            if scan is None or not scan.reuses(start)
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
        if v70_frozen_edges is not None and edge in v70_frozen_edges:
            if v70_frozen_aux is not None and "rooted" in v70_frozen_aux:
                r_w = v70_frozen_aux["rooted"].get(edge)
                if r_w is not None:
                    rooted_completion_map[edge] = dict(r_w)
                l_w = v70_frozen_aux["legacy"].get(edge)
                if l_w is not None:
                    legacy_strict_confirmation_map[edge] = dict(l_w)
                vr_w = v70_frozen_aux["v66_rooted"].get(edge)
                if vr_w is not None:
                    v66_rooted_completion_map[edge] = dict(vr_w)
                vl_w = v70_frozen_aux["v66_legacy"].get(edge)
                if vl_w is not None:
                    v66_legacy_strict_confirmation_map[edge] = dict(vl_w)
            else:
                frozen_item = v70_frozen_edges[edge]
                if frozen_item is not None:
                    frozen_w = frozen_item[1]
                    if frozen_w.get("confirmation_channel") == "immediate_strict_reverse":
                        rooted_completion_map[edge] = dict(frozen_w)
                        v66_rooted_completion_map[edge] = dict(frozen_w)
                        v66_legacy_strict_confirmation_map[edge] = dict(frozen_w)
                        legacy_strict_confirmation_map[edge] = dict(frozen_w)
            continue
        if interior is not None and edge in interior:
            _, _, root, legacy, _, _ = interior[edge]
            # With successor_completion_enabled false, the two V66 maps
            # are built from exactly the same native immediate witnesses.
            if root is not None:
                rooted_completion_map[edge] = dict(root)
                v66_rooted_completion_map[edge] = dict(root)
            if legacy is not None:
                legacy_strict_confirmation_map[edge] = dict(legacy)
                v66_legacy_strict_confirmation_map[edge] = dict(legacy)
            continue
        native_immediate_rooted_witness = _v32_rooted_immediate_confirmation_witness(
            domain, strict_graph, candidate, proof_cache=proof_cache, _local_evidence=local_evidence,
            reverse_structure_allowed=structural_admission,
        )
        native_immediate_rooted_witness = independent_structural_witness(
            candidate, native_immediate_rooted_witness
        )
        immediate_rooted_witness = native_immediate_rooted_witness
        if unified_completion_policy and successor_completion_enabled:
            from .successor_completion import build_successor_completion

            chain_rooted_witness = build_successor_completion(
                domain, qualified_structure_graph, candidate,
                rooted_completion_map, legacy_strict_confirmation_map,
                delayed_reverse_eligible_edges, natural_root_ranges,
                allowed=structural_admission,
                terminal_is_extreme=lambda reverse: _candidate_terminal_is_directional_p1_p2_extreme(
                    domain, reverse, proof_cache=proof_cache,
                ),
            )
        elif not unified_completion_policy:
            chain_rooted_witness = (
                _v32_completed_successor_chain_witness(
                    domain, qualified_structure_graph, candidate,
                    rooted_completion_map,
                    proof_cache=proof_cache,
                    reverse_structure_allowed=structural_admission,
                )
                if allow_reverse_third_bsp_completion
                or immediate_rooted_witness is None
                else None
            )
        else:
            chain_rooted_witness = None
        chain_rooted_witness = independent_structural_witness(candidate, chain_rooted_witness)
        if unified_completion_policy and successor_completion_enabled and chain_rooted_witness is not None:
            canonical_successor_map[edge] = dict(chain_rooted_witness)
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
                source_bound_frontier=unified_completion_policy,
            )
        else:
            witness = immediate_rooted_witness or chain_rooted_witness
        if witness is None:
            pass
        else:
            if candidate.get("qualified_by_strict_successor") is True:
                witness = _v32_three_seg_qualification_witness(
                    domain, candidate, witness
                )
            rooted_completion_map[edge] = dict(witness)
        native_v66_witness = native_immediate_rooted_witness
        if native_v66_witness is not None:
            if candidate.get("qualified_by_strict_successor") is True:
                native_v66_witness = _v32_three_seg_qualification_witness(
                    domain, candidate, native_v66_witness
                )
            v66_rooted_completion_map[edge] = dict(native_v66_witness)
        if (
            native_immediate_rooted_witness is not None
            and native_immediate_rooted_witness.get("confirmation_channel")
            == "immediate_strict_reverse"
        ):
            v66_legacy_strict_confirmation_map[edge] = dict(
                native_immediate_rooted_witness
            )
        if (
            immediate_rooted_witness is not None
            and immediate_rooted_witness.get("confirmation_channel")
            == "immediate_strict_reverse"
        ):
            legacy_strict_confirmation_map[edge] = dict(immediate_rooted_witness)
    for start, options in qualified_structure_graph.items():
        for candidate in options:
            end = int(candidate["end_offset"]) + 1
            edge = (int(start), end)
            if edge in retained_complete_edges:
                completed.setdefault(int(start), []).append(dict(candidate))
                continue
            if v70_frozen_edges is not None and edge in v70_frozen_edges:
                frozen_item = v70_frozen_edges[edge]
                if frozen_item is not None:
                    completed.setdefault(int(start), []).append(dict(frozen_item[0]))
                    confirmations[edge] = dict(frozen_item[1])
                if v70_frozen_aux is not None and "cross_boundary" in v70_frozen_aux:
                    cb_item = v70_frozen_aux["cross_boundary"].get(edge)
                    if cb_item is not None:
                        cross_boundary_options[edge] = (dict(cb_item[0]), dict(cb_item[1]))
                continue
            possible = ALL if frontiers is None else frontiers.available(candidate, end - 1)
            references = 3
            if (reference_mask is not None and type(candidate) is dict
                    and type(candidate.get("start_offset")) is int
                    and type(candidate.get("end_offset")) is int
                    and type(candidate.get("direction")) is str
                    and 0 <= candidate["start_offset"] < end <= len(domain)
                    and candidate["direction"] == domain[end - 1]["direction"]):
                references = reference_mask[end - 1]
            if interior is not None and edge in interior:
                batch, _, _, _, cross, entry = interior[edge]
                witness_options = [(CompletionPriority(p), w) for p, w in batch]
                if cross is not None:
                    cross_boundary_options[edge] = (dict(candidate), cross)
                if entry is not None:
                    member_overlap_boundaries[edge] = entry
            elif scan is not None and scan.reuses(start):
                witness_options = list(proof_records.before_terminal.get(edge, ()))
                scan.bank.counts["completion_edges_reused"] += 1
            else:
                rooted_witness = rooted_completion_map.get(edge)
                if (
                    unified_completion_policy
                    and candidate.get("qualified_by_strict_successor") is True
                ):
                    # Qualification may admit the three-segment geometry, but
                    # only a direct natural-Q0 reverse may complete it.
                    primary_witness = rooted_witness
                else:
                    # Preserve the V59 PRIMARY expression outside the V60
                    # ver9/legacy completion policy.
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
                from .cross_boundary_reference_bsp import (
                    cross_boundary_reference_bsp_completion_witness,
                )
                cross_boundary_witness = (
                    None if not (references & 1) else reference_guard(candidate, 1)
                    if reference_guard is not None
                    else local_evidence.reference(candidate, 1)
                    if local_evidence is not None
                    else cross_boundary_reference_bsp_completion_witness(
                        domain,
                        candidate,
                        confirmation_upper_bound=None,
                    )
                    if unified_completion_policy
                    else None
                )
                if cross_boundary_witness is not None:
                    cross_boundary_witness = independent_structural_witness(
                        candidate,
                        cross_boundary_witness,
                    )
                    if cross_boundary_witness is not None:
                        cross_boundary_options[edge] = (
                            dict(candidate),
                            dict(cross_boundary_witness),
                        )
                from .cross_boundary_reference_bsp import (
                    entry_tail_reference_bsp_completion_witness,
                )

                entry_tail_witness = None
                if unified_completion_policy and third_bsp_context is not None:
                    if third_bsp_context._bsp_reads is None:
                        candidate_entry_tail = (
                            None if not (references & 2) else reference_guard(candidate, 2)
                            if reference_guard is not None
                            else local_evidence.reference(candidate, 2)
                            if local_evidence is not None
                            else entry_tail_reference_bsp_completion_witness(
                                domain, candidate
                            )
                        )
                        if candidate_entry_tail is not None:
                            try:
                                entry_role = third_bsp_context.select_role_interpretation(
                                    domain[
                                        int(candidate["start_offset"]) :
                                        int(candidate["end_offset"]) + 1
                                    ],
                                    apply_bsp_gate=True,
                                    preserve_non_extreme_front_members=True,
                                )
                            except (KeyError, TypeError, ValueError, IndexError):
                                entry_role = None
                            if (
                                isinstance(entry_role, Mapping)
                                and entry_role.get("valid") is True
                                and not (entry_role.get("centers") or [])
                            ):
                                entry_tail_witness = candidate_entry_tail
                    else:
                        try:
                            entry_role = third_bsp_context.select_role_interpretation(
                                domain[
                                    int(candidate["start_offset"]) :
                                    int(candidate["end_offset"]) + 1
                                ],
                                apply_bsp_gate=True,
                                preserve_non_extreme_front_members=True,
                            )
                        except (KeyError, TypeError, ValueError, IndexError):
                            entry_role = None
                        if (
                            isinstance(entry_role, Mapping)
                            and entry_role.get("valid") is True
                            and not (entry_role.get("centers") or [])
                        ):
                            entry_tail_witness = (
                                entry_tail_reference_bsp_completion_witness(
                                    domain, candidate
                                )
                            )
                if entry_tail_witness is not None:
                    entry_tail_witness = independent_structural_witness(
                        candidate, entry_tail_witness
                    )
                if entry_tail_witness is not None:
                    witness_options.append((
                        CompletionPriority.ENTRY_TAIL_REFERENCE_THIRD_BSP,
                        dict(entry_tail_witness),
                    ))
                    # Keep this source-derived hard boundary separate from the
                    # chosen display witness. A prior channel may win evidence
                    # ordering, but no same-start path may cross this cut.
                    member_overlap_boundaries[edge] = dict(entry_tail_witness)
                if successor_completion_enabled and unified_completion_policy:
                    successor = canonical_successor_map.get(edge)
                    if successor is not None:
                        priority = (
                            CompletionPriority.DELAYED_STRICT_SUCCESSOR
                            if successor.get("successor_proof_kind") == "direct_strict_successor"
                            else CompletionPriority.ROOTED_SUCCESSOR
                        )
                        witness_options.append((priority, dict(successor)))
                if successor_completion_enabled and not unified_completion_policy:
                    strict_successor_witness = _v29_strict_successor_confirmation_witness(
                        domain,
                        qualified_structure_graph,
                        candidate,
                        legacy_strict_confirmation_map,
                        delayed_reverse_eligible_edges,
                        proof_cache=proof_cache,
                        reverse_structure_allowed=structural_admission,
                    )
                    strict_successor_witness = independent_structural_witness(candidate, strict_successor_witness)
                    if strict_successor_witness is not None:
                        witness_options.append((
                            CompletionPriority.DELAYED_STRICT_SUCCESSOR,
                            dict(strict_successor_witness),
                        ))
                if (
                    successor_completion_enabled
                    and not unified_completion_policy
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
                        proof_cache=proof_cache, _local_evidence=local_evidence,
                    )
                    if origin_break_witness is not None:
                        witness_options.append((
                            CompletionPriority.REVERSE_ORIGIN_BREAK,
                            dict(origin_break_witness),
                        ))
                # V43 iterates only the actual reverse events supplied by
                # this candidate. No events means no possible frontier.
                if allow_reverse_third_bsp_completion and (
                    frontiers is None or type(candidate) is not dict
                    or type(candidate.get("third_bsp_events")) not in (type(None), list, tuple)
                    or candidate.get("third_bsp_events")
                ):
                    current_confirmation_upper_bound = completion_confirmation_upper_bound(
                        witness_options,
                        before_priority=CompletionPriority.DIRECT_REVERSE_THIRD_BSP,
                        source_bound_frontier=unified_completion_policy,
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
                if allow_same_direction_third_bsp_return_completion and possible & RETURN:
                    upper_bound = completion_confirmation_upper_bound(
                        witness_options,
                        source_bound_frontier=unified_completion_policy,
                    )
                    if return_replay is None:
                        return_witness = return_witness_for(candidate, upper_bound)
                    else:
                        return_witness = return_replay.witness(
                            candidate, in_strict_graph=edge in strict_edges, upper_bound=upper_bound,
                            compute=lambda: return_witness_for(candidate, upper_bound),
                        )
                    if return_witness is not None:
                        witness_options.append((
                            CompletionPriority.SAME_DIRECTION_THIRD_BSP_RETURN,
                            dict(return_witness),
                        ))
                if unified_completion_policy and possible & (CROSS | BRIDGE | NINE):
                    from .formal_center_crossing_completion import (
                        formal_center_crossing_completion_witness,
                        formal_center_member_overlap_bridge_completion_witness,
                    )

                    crossing_witness = formal_center_crossing_completion_witness(
                        domain, strict_graph, candidate,
                        third_bsp_context=third_bsp_context,
                        tail_hard_gates=lambda tail: _v45_confirmed_return_tail_hard_gates_pass(
                            tail, third_bsp_context=third_bsp_context,
                            segment_by_idx=segment_by_idx,
                        ),
                        segment_by_idx=segment_by_idx,
                        strict_edges=strict_edges,
                        confirmation_upper_bound=completion_confirmation_upper_bound(
                            witness_options, source_bound_frontier=True,
                        ),
                    ) if possible & CROSS else None
                    if crossing_witness is not None:
                        witness_options.append((
                            CompletionPriority.FORMAL_CENTER_OPPOSITE_CORE_CROSSING,
                            dict(crossing_witness),
                        ))
                    bridge_witness = formal_center_member_overlap_bridge_completion_witness(
                        domain, strict_graph, candidate,
                        third_bsp_context=third_bsp_context,
                        tail_hard_gates=lambda tail: _v45_confirmed_return_tail_hard_gates_pass(
                            tail, third_bsp_context=third_bsp_context,
                            segment_by_idx=segment_by_idx,
                        ),
                        segment_by_idx=segment_by_idx,
                        strict_edges=strict_edges,
                        confirmation_upper_bound=completion_confirmation_upper_bound(
                            witness_options, source_bound_frontier=True,
                        ),
                    ) if possible & BRIDGE else None
                    if bridge_witness is not None:
                        witness_options.append((
                            CompletionPriority.FORMAL_CENTER_MEMBER_OVERLAP_BRIDGE,
                            dict(bridge_witness),
                        ))
                    if not witness_options and possible & NINE:
                        from .v66_completeness import (
                            formal_center_nine_member_upgrade_completion_witness,
                        )

                        nine_upgrade_witness = (
                            formal_center_nine_member_upgrade_completion_witness(
                                domain,
                                strict_graph,
                                candidate,
                                third_bsp_context=third_bsp_context,
                                tail_hard_gates=lambda tail: _v45_confirmed_return_tail_hard_gates_pass(
                                    tail,
                                    third_bsp_context=third_bsp_context,
                                    segment_by_idx=segment_by_idx,
                                ),
                                segment_by_idx=segment_by_idx,
                                strict_edges=strict_edges,
                                confirmation_upper_bound=None,
                            )
                        )
                        if nine_upgrade_witness is not None:
                            witness_options.append((
                                CompletionPriority.FORMAL_CENTER_NINE_MEMBER_UPGRADE,
                                dict(nine_upgrade_witness),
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
                if proof_records is not None and witness_options:
                    proof_records.before_terminal[edge] = tuple(
                        (int(priority), dict(witness)) for priority, witness in witness_options
                    )
            if pending_choices is not None:
                # Neither this provisional sequence nor any map is visible
                # outside this exact invocation. No terminal or path result.
                pending_choices[edge] = (possible, references, tuple(witness_options))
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
                                option,
                                earliest_confirmation=True,
                                source_bound_frontier=unified_completion_policy,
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
                        if not unified_completion_policy and (
                            current_best is None or terminal_pending_key < current_best
                        )
                        else None
                    )
                    terminal_pending_witness = independent_structural_witness(candidate, terminal_pending_witness)
                    if terminal_pending_witness is not None:
                        witness_options.append((
                            CompletionPriority.TERMINAL_PENDING_REVERSE,
                            dict(terminal_pending_witness),
                        ))
                    terminal_confirmation_upper_bound = (
                        completion_confirmation_upper_bound(
                            witness_options,
                            source_bound_frontier=unified_completion_policy,
                        )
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
                        ) if possible & TERMINAL else None
                    )
                else:
                    # Preserve the pre-V43 fallback order and evaluation path.
                    terminal_pending_witness = None if unified_completion_policy else _v38_terminal_pending_reverse_confirmation_witness(
                        domain,
                        strict_graph,
                        raw_structure_graph,
                        candidate,
                        physical_end_offset=terminal_physical_end_offset,
                        terminal_pending_allowed=terminal_pending_allowed,
                        strict_edges=strict_edges,
                    )
                    terminal_pending_witness = independent_structural_witness(candidate, terminal_pending_witness)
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
                        _source_ranges=source_ranges,
                    ) if possible & TERMINAL else None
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
            if allow_same_direction_third_bsp_return_completion and not unified_completion_policy:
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
            # Reused completion proof records remain subject to the current
            # source-derived boundary guard as well.
            witness_options = [
                (priority, witness) for priority, witness in witness_options
                if independent_structural_witness(candidate, witness) is not None
            ]
            if not witness_options:
                continue
            witness = select_completion_witness(
                witness_options,
                earliest_confirmation=bool(
                    allow_reverse_third_bsp_completion
                    or allow_same_direction_third_bsp_return_completion
                    or allow_origin_prefix_member_overlap_completion
                ),
                source_bound_frontier=unified_completion_policy,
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
    if pending_choices is not None:
        alternate_inputs.seal(
            qualified_structure_graph, immediate_confirmation_map, rooted_completion_map,
            legacy_strict_confirmation_map, cross_boundary_options, member_overlap_boundaries,
        )
        pending_choices = None
    if unified_completion_policy and allow_legal_reverse_origin_break_confirmation and raw_structure_graph:
        from .v66_completeness import reverse_prefix_predecessor_completion_witness

        strict_by_end: dict[int, list[Mapping[str, Any]]] = {}
        for options in strict_graph.values():
            for candidate in options:
                end = int(candidate["end_offset"]) + 1
                if int(candidate["segment_count"]) >= 5:
                    strict_by_end.setdefault(end, []).append(candidate)

        # Use the first confirmed reversal as the completion evidence. Later
        # source segments can extend or complete it without undoing that break.
        # The soft endpoint never becomes a strict or natural candidate.
        for start, options in raw_structure_graph.items():
            edge = (start, start + 3)
            if edge in confirmations or edge in strict_edges or edge[1] >= len(domain):
                continue
            for candidate in options:
                if (
                    int(candidate["end_offset"]) + 1 != edge[1]
                    or candidate.get("partition_endpoint_status") != "three_segment_terminal_extreme_soft"
                ):
                    continue
                witness = _v50_confirmed_reverse_atom_origin_break_witness(
                    domain, candidate, strict_edges=strict_edges,
                    allow_nonextreme_three_segment_end=True,
                )
                if witness is None:
                    continue
                predecessors = []
                for prior in strict_by_end.get(start, ()):
                    center_break = _v50_same_direction_third_bsp_member_contact_witness(
                        domain, prior, strict_edges=strict_edges,
                    )
                    if center_break is None:
                        continue
                    predecessor = reverse_prefix_predecessor_completion_witness(
                        domain, prior, witness, center_break=center_break,
                        stable_ddgg_fn=stable_terminal_unabsorbable_ddgg_witness,
                        forming_bsp_fn=_forming_tail_third_bsp_facts,
                    )
                    if predecessor is not None:
                        predecessors.append((prior, predecessor))
                if not predecessors:
                    continue
                completed.setdefault(start, []).append(dict(candidate))
                confirmations[edge] = witness
                for prior, predecessor in predecessors:
                    prior_start = int(prior["start_offset"])
                    prior_edge = (prior_start, start)
                    if prior_edge not in confirmations:
                        completed.setdefault(prior_start, []).append(dict(prior))
                        confirmations[prior_edge] = predecessor

    if _pre_barrier_snapshot_sink is not None and not completion_barriers:
        _pre_barrier_snapshot_sink.clear()
        _pre_barrier_snapshot_sink.update({
            "ready": True,
            "completed": {int(s): [dict(c) for c in opts] for s, opts in completed.items()},
            "confirmations": {e: dict(w) for e, w in confirmations.items()},
            "cross_boundary_options": {e: (dict(c), dict(w)) for e, (c, w) in cross_boundary_options.items()},
            "rooted_completion_map": {e: dict(w) for e, w in rooted_completion_map.items()},
            "legacy_strict_confirmation_map": {e: dict(w) for e, w in legacy_strict_confirmation_map.items()},
            "v66_rooted_completion_map": {e: dict(w) for e, w in v66_rooted_completion_map.items()},
            "v66_legacy_strict_confirmation_map": {e: dict(w) for e, w in v66_legacy_strict_confirmation_map.items()},
            "strict_edges": strict_edges,
            "natural_root_ranges": natural_root_ranges,
            "member_overlap_boundaries": {e: dict(w) for e, w in member_overlap_boundaries.items()},
        })
    completed, confirmations = _finalize_from_pre_barrier(
        completed,
        confirmations,
        cross_boundary_options,
        v66_rooted_completion_map,
        v66_legacy_strict_confirmation_map,
        strict_edges,
        natural_root_ranges,
    )
    if not suffix_reused and return_replay is not None:
        require_checkpoint("completion_graphs_resumed", return_replay.hits > 0)
    if scan is not None:
        scan.finish()
    if local_evidence is not None:
        local_evidence.close()
    return completed, confirmations


def _graph_cache_rows(
    graph: Mapping[int, Sequence[Mapping[str, Any]]] | None,
) -> dict[str, Any]:
    if graph is None:
        return {"type": "none", "entries": []}
    return {
        "type": "mapping",
        "entries": [
            [int(start), [dict(candidate) for candidate in options]]
            for start, options in sorted(graph.items(), key=lambda item: int(item[0]))
        ],
    }


def _edge_witness_cache_rows(
    witnesses: Mapping[tuple[int, int], Mapping[str, Any]] | None,
) -> dict[str, Any]:
    if witnesses is None:
        return {"type": "none", "entries": []}
    return {
        "type": "mapping",
        "entries": [
            [[int(edge[0]), int(edge[1])], dict(witness)]
            for edge, witness in sorted(witnesses.items())
        ],
    }


def _cached_v27_completed_candidate_graph(
    domain: Sequence[Mapping[str, Any]],
    qualified_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    cache_allowed: bool,
    cache_stage: str,
    terminal_context: Mapping[str, Any] | None = None,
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
    terminal_memo: dict[int, bool] | None = None,
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
    member_overlap_boundary_sink: dict[
        tuple[int, int], dict[str, Any]
    ] | None = None,
    completion_barriers: Sequence[tuple[int, int]] = (),
    v70_frozen_edges: Mapping[
        tuple[int, int], tuple[dict[str, Any], dict[str, Any]] | None
    ] | None = None,
    v70_frozen_v47: Mapping[tuple[int, int], dict[str, Any]] | None = None,
    v70_frozen_aux: Mapping[str, Any] | None = None,
    _pre_barrier_snapshot_sink: dict[str, Any] | None = None,
    _pre_barrier_snapshot: Mapping[str, Any] | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], dict[tuple[int, int], dict[str, Any]]]:
    """Reuse one fully source-bound completion graph inside one outcome."""
    from types import FunctionType
    from .confirmed_reverse_bsp_boundary import prefix_replay_graph_cache

    prefix_cache = prefix_replay_graph_cache()
    if prefix_cache is not None and not (
        type(third_bsp_context) is L0ThirdBspContext
        and third_bsp_context._bsp_reads is None
        and (
            terminal_pending_allowed is None
            or (
                type(terminal_pending_allowed) is FunctionType
                and terminal_pending_allowed.__module__ == __name__
                and terminal_pending_allowed.__qualname__
                    == "_solve_whole_priority_rows.<locals>.v26_physical_terminal_allowed"
            )
        )
    ):
        prefix_cache = None
    # This V68 prefix owns a private cache for exactly one classifier
    # invocation. Its scoped pass always runs once. The only later rebuild
    # is the constrained rescue, which either gets the pre-barrier snapshot
    # or has different barriers. No outside call can read this entry.
    # Keep all source checks and build the actual graph once as in a native
    # non-cached replay. Do not serialize the complete inputs twice to
    # populate an unreachable post-call alias.
    prefix_single_use = bool(
        prefix_cache is not None and cache_stage == "tail_scope_with_retained_edges"
        and _pre_barrier_snapshot_sink is not None and not completion_barriers
        and not retained_complete_edges and not cache_allowed
        and _v70_native_source_preparation_available() and _native_graph_pipeline_intact()
        and _native_frontier_methods(third_bsp_context)
        and third_bsp_context._window_role_proofs is None
    )
    safe_cache = bool(
        not prefix_single_use and (prefix_cache is not None or (
            cache_allowed and classifier_candidate_graph_cache_active()
        ))
        and type(third_bsp_context) is L0ThirdBspContext
        and type(proof_cache) is _V28EndpointProofCache
        and isinstance(segment_by_idx, Mapping)
        and proof_cache.third_bsp_context is third_bsp_context
        and proof_cache.segment_by_idx is segment_by_idx
        and (
            not allow_terminal_pending_reverse_confirmation
            or (
                terminal_pending_allowed is not None
                and isinstance(terminal_memo, dict)
                and isinstance(terminal_context, Mapping)
                and bool(terminal_context)
            )
        )
    )
    from .l1_completion_suffix import l1_completion_suffix_active

    use_suffix = bool(
        safe_cache and not retained_complete_edges
        and l1_completion_suffix_active(len(domain))
        and not (
            selected_l0_ruleset() == "ver9"
            and third_bsp_context is not None
            and third_bsp_context.protect_origin_prefix
        )
    )
    if (
        not safe_cache
        or use_suffix
        or v70_frozen_edges is not None
        or v70_frozen_v47 is not None
        or (_pre_barrier_snapshot is not None and _pre_barrier_snapshot.get("ready") is True)
    ):
        return _v27_completed_candidate_graph(
            domain,
            qualified_structure_graph,
            retained_complete_edges=retained_complete_edges,
            allow_strict_successor_confirmation=(
                allow_strict_successor_confirmation
            ),
            delayed_reverse_eligible_edges=delayed_reverse_eligible_edges,
            strict_confirmation_graph=strict_confirmation_graph,
            strict_successor_qualification_witnesses=(
                strict_successor_qualification_witnesses
            ),
            allow_legal_reverse_origin_break_confirmation=(
                allow_legal_reverse_origin_break_confirmation
            ),
            allow_reverse_third_bsp_completion=(
                allow_reverse_third_bsp_completion
            ),
            allow_same_direction_third_bsp_return_completion=(
                allow_same_direction_third_bsp_return_completion
            ),
            allow_origin_prefix_member_overlap_completion=(
                allow_origin_prefix_member_overlap_completion
            ),
            allow_terminal_pending_reverse_confirmation=(
                allow_terminal_pending_reverse_confirmation
            ),
            raw_structure_graph=raw_structure_graph,
            terminal_physical_end_offset=terminal_physical_end_offset,
            terminal_pending_allowed=terminal_pending_allowed,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
            member_overlap_boundary_sink=member_overlap_boundary_sink,
            reuse_nonterminal_suffix=use_suffix,
            completion_barriers=completion_barriers,
            v70_frozen_edges=v70_frozen_edges,
            v70_frozen_v47=v70_frozen_v47,
            v70_frozen_aux=v70_frozen_aux,
            _pre_barrier_snapshot_sink=_pre_barrier_snapshot_sink,
            _pre_barrier_snapshot=_pre_barrier_snapshot,
        )
    identity = {
        "rule_version": RULE_VERSION,
        "internal_rebound_boundary_policy": INTERNAL_REBOUND_BOUNDARY_POLICY,
        "stage": str(cache_stage),
        "domain_rows": [dict(row) for row in domain],
        "qualified_structure_graph": _graph_cache_rows(
            qualified_structure_graph
        ),
        "retained_complete_edges": [
            [int(start), int(end)]
            for start, end in sorted(retained_complete_edges)
        ],
        "completion_barriers": [
            [int(start), int(end)]
            for start, end in completion_barriers
        ],
        "allow_strict_successor_confirmation": bool(
            allow_strict_successor_confirmation
        ),
        "delayed_reverse_eligible_edges": (
            None
            if delayed_reverse_eligible_edges is None
            else [
                [int(start), int(end)]
                for start, end in sorted(delayed_reverse_eligible_edges)
            ]
        ),
        "strict_confirmation_graph": _graph_cache_rows(
            strict_confirmation_graph
        ),
        "strict_successor_qualification_witnesses": _edge_witness_cache_rows(
            strict_successor_qualification_witnesses
        ),
        "flags": {
            "allow_legal_reverse_origin_break_confirmation": bool(
                allow_legal_reverse_origin_break_confirmation
            ),
            "allow_reverse_third_bsp_completion": bool(
                allow_reverse_third_bsp_completion
            ),
            "allow_same_direction_third_bsp_return_completion": bool(
                allow_same_direction_third_bsp_return_completion
            ),
            "allow_origin_prefix_member_overlap_completion": bool(
                allow_origin_prefix_member_overlap_completion
            ),
            "allow_terminal_pending_reverse_confirmation": bool(
                allow_terminal_pending_reverse_confirmation
            ),
        },
        "raw_structure_graph": _graph_cache_rows(raw_structure_graph),
        "terminal_physical_end_offset": terminal_physical_end_offset,
        "terminal_context": (
            {"type": "none", "value": {}}
            if terminal_context is None
            else {"type": "mapping", "value": deepcopy(dict(terminal_context))}
        ),
        "terminal_memo_before": (
            {"type": "none", "entries": []}
            if terminal_memo is None
            else {
                "type": "mapping",
                "entries": [
                    [int(start), bool(value)]
                    for start, value in sorted(terminal_memo.items())
                ],
            }
        ),
        "third_bsp_context": (
            {
                "rows": [dict(row) for row in third_bsp_context.rows],
                "protect_origin_prefix": bool(
                    third_bsp_context.protect_origin_prefix
                ),
            }
            if third_bsp_context is not None
            else None
        ),
        "segment_by_idx": [
            [int(index), dict(row)]
            for index, row in sorted((segment_by_idx or {}).items())
        ],
        "proof_source_signature": (
            proof_cache.source_signature if proof_cache is not None else None
        ),
    }

    def compute() -> dict[str, Any]:
        boundaries: dict[tuple[int, int], dict[str, Any]] = {}
        completed, confirmations = _v27_completed_candidate_graph(
            domain,
            qualified_structure_graph,
            retained_complete_edges=retained_complete_edges,
            allow_strict_successor_confirmation=(
                allow_strict_successor_confirmation
            ),
            delayed_reverse_eligible_edges=delayed_reverse_eligible_edges,
            strict_confirmation_graph=strict_confirmation_graph,
            strict_successor_qualification_witnesses=(
                strict_successor_qualification_witnesses
            ),
            allow_legal_reverse_origin_break_confirmation=(
                allow_legal_reverse_origin_break_confirmation
            ),
            allow_reverse_third_bsp_completion=(
                allow_reverse_third_bsp_completion
            ),
            allow_same_direction_third_bsp_return_completion=(
                allow_same_direction_third_bsp_return_completion
            ),
            allow_origin_prefix_member_overlap_completion=(
                allow_origin_prefix_member_overlap_completion
            ),
            allow_terminal_pending_reverse_confirmation=(
                allow_terminal_pending_reverse_confirmation
            ),
            raw_structure_graph=raw_structure_graph,
            terminal_physical_end_offset=terminal_physical_end_offset,
            terminal_pending_allowed=terminal_pending_allowed,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
            member_overlap_boundary_sink=boundaries,
            completion_barriers=completion_barriers,
            v70_frozen_aux=v70_frozen_aux,
            _pre_barrier_snapshot_sink=_pre_barrier_snapshot_sink,
        )
        return {
            "completed": _detached_candidate_graph(dict(completed)),
            "confirmations": _detached_candidate_graph(dict(confirmations)),
            "member_overlap_boundaries": boundaries,
            "terminal_memo_after": (
                None
                if terminal_memo is None
                else {
                    int(start): bool(value)
                    for start, value in terminal_memo.items()
                }
            ),
        }

    prefix_identity = None
    prefix_key = None
    if prefix_cache is not None:
        from .classifier_candidate_graph_cache import _plain_cache_identity

        prefix_identity = dict(identity)
        # Stage labels do not reach the producer.  Its None delayed-edge
        # default expands to exactly these qualified edges (see the producer).
        prefix_identity.pop("stage")
        prefix_identity["cache_kind"] = "isolated_bsp_prefix_completion_v1"
        # The generic cache serializes graph keys in sorted order.  Native
        # prefix results also preserve their producer's insertion order, so
        # bind the original typed orders rather than coalescing rearrangements.
        prefix_identity["input_mapping_orders"] = {
            "qualified": list(qualified_structure_graph),
            "strict": (
                None if strict_confirmation_graph is None
                else list(strict_confirmation_graph)
            ),
            "raw": (
                None if raw_structure_graph is None
                else list(raw_structure_graph)
            ),
            "strict_witnesses": (
                None if strict_successor_qualification_witnesses is None
                else list(strict_successor_qualification_witnesses)
            ),
            "segment_by_idx": list(segment_by_idx),
        }
        if delayed_reverse_eligible_edges is None:
            prefix_identity["delayed_reverse_eligible_edges"] = [
                [start, end] for start, end in sorted({
                    (int(start), int(candidate["end_offset"]) + 1)
                    for start, options in qualified_structure_graph.items()
                    for candidate in options
                })
            ]
        prefix_identity["terminal_function_identity"] = (
            None if terminal_pending_allowed is None
            else prefix_cache.retain_identity(terminal_pending_allowed)
        )
        if _plain_cache_identity(prefix_identity):
            try:
                prefix_key = hashlib.sha256(marshal.dumps(prefix_identity, 2)).digest()
            except (TypeError, ValueError, OverflowError, RecursionError):
                pass
    if prefix_key is None:
        payload = cached_prepared_graph_stage(
            "v27_completed_candidate_graph",
            identity,
            compute,
            enabled=safe_cache,
        )
    else:
        payload = prefix_cache.get(prefix_key)
        if payload is None:
            payload = compute()
            prefix_cache.put(prefix_key, payload)
            # The trusted terminal predicate memo only gains deterministic
            # results from this very source/closure.  A repeat starting with
            # its exact post-call memo has the same graph and post-call memo.
            # Save that *exact* alias rather than ignoring memo differences.
            if terminal_memo is not None:
                after_identity = dict(prefix_identity)
                after_identity["terminal_memo_before"] = {
                    "type": "mapping",
                    "entries": [
                        [int(start), bool(value)]
                        for start, value in sorted(terminal_memo.items())
                    ],
                }
                try:
                    after_key = hashlib.sha256(marshal.dumps(after_identity, 2)).digest()
                except (TypeError, ValueError, OverflowError, RecursionError):
                    after_key = None
                if after_key is not None and after_key != prefix_key:
                    prefix_cache.put(after_key, payload)
    boundaries = deepcopy(dict(payload["member_overlap_boundaries"]))
    if member_overlap_boundary_sink is not None:
        member_overlap_boundary_sink.clear()
        member_overlap_boundary_sink.update(boundaries)
    if terminal_memo is not None:
        cached_terminal_memo = payload.get("terminal_memo_after")
        if not isinstance(cached_terminal_memo, Mapping):
            raise RuntimeError("prepared completion cache lost terminal memo")
        terminal_memo.clear()
        terminal_memo.update(
            {
                int(start): bool(value)
                for start, value in cached_terminal_memo.items()
            }
        )
    return payload["completed"], payload["confirmations"]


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
    return _v27_reverse_origin_from_local_raw(
        candidate_rows, raw, third_bsp_context=third_bsp_context,
        include_break_at_end=include_break_at_end,
    )


def _v27_reverse_origin_from_local_raw(
    candidate_rows: Sequence[Mapping[str, Any]],
    raw: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    include_break_at_end: bool = False,
) -> dict[str, Any] | None:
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
        len(candidate_rows) - 1,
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


try:
    from ._candidate_binding import ordered_role_rows as _ordered_role_rows
except (ImportError, OSError):
    _ordered_role_rows = None

_ORIGINAL_ORDERED_ROLE_ROWS = _ordered_role_rows


def _forming_tail_third_bsp_facts(
    candidate_rows: Sequence[Mapping[str, Any]],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    preserve_non_extreme_front_members: bool,
    _only_blockers: bool = False,
) -> dict[str, Any]:
    """Audit origin-anchored odd frontiers against the full known tail."""
    # The V66 boolean/reason consumer can receive many nested long tails.
    # Validate the ordered confirmed prefix and the omitted False suffix.
    # Only when the existing structural proof succeeds can we omit the two
    # complete sorts/copies. Unknown cases retain the full parser below.
    ready = None
    if (_only_blockers is True and preserve_non_extreme_front_members is True
            and type(candidate_rows) is list and 193 <= len(candidate_rows) <= 16384
            and _ordered_role_rows is not None and _ordered_role_rows is _ORIGINAL_ORDERED_ROLE_ROWS
            and math.isfinite is _NATIVE_FEASIBILITY_ISFINITE
            and fixed_core_pair_envelope is _NATIVE_FEASIBILITY_PAIR_ENVELOPE
            and _native_event_replay(third_bsp_context)
            and (confirmed := _ordered_role_rows(candidate_rows)) is not None
            and confirmed >= 193):
        # The largest odd confirmed frontier still contains all 193 rows.
        from .forming_role_barrier import _validated_blocked
        ready = _validated_blocked(candidate_rows[:193], fixed_core_pair_envelope)
    ordered = candidate_rows if ready else sorted(
        (dict(row) for row in candidate_rows if row.get("is_sure") is not False),
        key=lambda row: int(row["idx"]),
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

    known_count = confirmed if ready else len(ordered)
    full_end_idx = int(ordered[known_count - 1]["idx"])
    walk_direction = str(ordered[0].get("direction") or "").lower()
    # Only the current maximal complete odd frontier can decide whether the
    # known tail still has a legal joint role interpretation.  An earlier
    # canonical 5/7-atom parse may be superseded by a later clean role chain;
    # it cannot permanently veto that later evidence.
    frontier_size = known_count if known_count % 2 else known_count - 1
    if frontier_size < 5:
        return result
    frontier = ordered if ready else ordered[:frontier_size]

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

    # Only V66's reason-list consumer opts in. A structural proof can
    # eliminate the validator, never the separate origin event check.
    projected = ready if ready is not None else (
        _only_blockers and preserve_non_extreme_front_members is True
        and _no_forming_validator_path(frontier)
    )
    if projected:
        role_payload = {}
    else:
        role_payload = _detect_complete_walk_internal_centers_v2(
            frontier,
            policy="ver9",
            preserve_non_extreme_front_members=preserve_non_extreme_front_members,
            interpretation_validator=validate,
            _open_role_observation=True,
        )
    result["checked_frontier_ranges"].append(
        [int(frontier[0]["idx"]), int(frontier[frontier_size - 1]["idx"])]
    )
    # With no centers the native reader uses exactly the first three
    # members, the initial direction and the last physical index. Its
    # event search and price extrema still read the original full context.
    origin_events = third_bsp_context.events_for_role_payload(
        candidate_rows=(ordered[:3] + [ordered[known_count - 1]] if ready else ordered),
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
        if projected:
            return result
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


_FormedLiveTailMode = Literal["whole_only", "single_return", "structural"]
_FormedLiveAdmission = Callable[[int], tuple[list[Mapping[str, Any]], int, set[int]]]


def _formed_live_shape_ends(
    size: int, mode: _FormedLiveTailMode, anchor: int,
) -> tuple[int, ...]:
    """Return the closed shape ends to consider for a physical forming tail."""
    ends = (size - 1,)
    if mode != "whole_only":
        ends += (size - 2,)
    if mode == "structural" and 0 <= anchor < size - 1:
        ends += (anchor,)
    return ends


def _waiting_tail_anchor_offsets(domain: Sequence[Mapping[str, Any]]) -> list[int]:
    """Find the first real directional extreme for each possible tail start."""
    anchors = [-1] * len(domain)
    low, high = math.inf, -math.inf
    low_offset = high_offset = -1
    for offset in range(len(domain) - 1, -1, -1):
        row = domain[offset]
        p1, p2 = float(row["p1"]), float(row["p2"])
        if min(p1, p2) <= low:
            low = min(p1, p2)
            low_offset = offset if p2 < p1 else -1
        if max(p1, p2) >= high:
            high = max(p1, p2)
            high_offset = offset if p2 > p1 else -1
        anchors[offset] = low_offset if row["direction"] == "down" else high_offset
    return anchors


def _formed_live_waiting_tail_evidence(
    domain: Sequence[Mapping[str, Any]],
    start: int,
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    allow_multiple_waiting: bool = False,
) -> dict[str, Any] | None:
    """Prove that the confirmed tail preserves an already formed shape."""
    end = int(candidate["end_offset"])
    if (
        third_bsp_context is None
        or not start <= end < len(domain) - 1
        or (not allow_multiple_waiting and end + 2 != len(domain))
    ):
        return None
    prefix = domain[start : end + 1]
    tail = domain[end + 1 :]
    if (
        any(row.get("is_sure") is not True for row in domain[start:])
        or any(
            left["direction"] == right["direction"]
            or float(left["p2"]) != float(right["p1"])
            or left.get("t2") != right.get("t1")
            for left, right in zip(domain[end:-1], tail)
        )
        or not _candidate_terminal_is_directional_p1_p2_extreme(domain, candidate)
    ):
        return None
    hold = _extreme_waiting_evidence(domain, start, {start: (candidate,)})
    if (
        hold is None
        or hold["own_source_extreme"]["seg_idx"] != int(prefix[-1]["idx"])
        or hold["own_source_extreme"]["point"] != "p2"
        or min(float(row["low"]) for row in tail) < min(float(row["low"]) for row in prefix)
        or max(float(row["high"]) for row in tail) > max(float(row["high"]) for row in prefix)
    ):
        return None
    role = third_bsp_context.select_role_interpretation(
        prefix, apply_bsp_gate=True, preserve_non_extreme_front_members=True,
    )
    centers = role.get("centers") or []
    if (
        not role.get("valid")
        or role.get("protected_structure_violations")
        or len(centers) < 2
    ):
        return None
    last = centers[-1]
    zd, zg = last["fixed_zd_zg"]
    members = last["member_relative_offsets"]
    if (
        not zd <= float(tail[0]["p2"]) <= zg
        or float(prefix[-1]["low"]) > zg
        or float(prefix[-1]["high"]) < zd
        or members[-1] != len(prefix) - 2
    ):
        return None
    # The open tail gate can admit an incomplete interpretation at the right.
    # A held shape must account for every complete pair touching its fixed core.
    dd, gg, member_count = float(last["dd"]), float(last["gg"]), len(members)
    for first, second in zip(domain[end::2], tail[::2]):
        pair = (first, second)
        if any(float(row["low"]) > zg or float(row["high"]) < zd for row in pair):
            break
        member_count += 2
        dd = min(dd, *(float(row["low"]) for row in pair))
        gg = max(gg, *(float(row["high"]) for row in pair))
        if member_count >= 9 or any(
            dd <= float(center["gg"]) and float(center["dd"]) <= gg
            for center in centers[:-1]
        ):
            return None
    if len(tail) > 1:
        # Read the maximal closed shape with the full BSP context. Its roles
        # must still explain the same centers, with only the last one extended.
        frontier = domain[start:] if (len(domain) - start) % 2 else domain[start:-1]
        current = third_bsp_context.select_role_interpretation(
            frontier, apply_bsp_gate=True, preserve_non_extreme_front_members=True,
        )
        observed_centers = current.get("centers") or []
        if (
            not current.get("valid")
            or current.get("protected_structure_violations")
            or len(observed_centers) != len(centers)
            or observed_centers[:-1] != centers[:-1]
            or observed_centers[-1]["core_relative_offsets"] != last["core_relative_offsets"]
            or observed_centers[-1]["member_relative_offsets"][:len(members)] != members
        ):
            return None
    return hold


def _v26_structural_completion_path_pass(
    size: int,
    completed_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    domain: Sequence[Mapping[str, Any]],
    window_start: int,
    prior_direction: str,
    admit_formed_live: _FormedLiveAdmission,
    raw_pending_allowed: Callable[[int], bool],
    retained_complete_edges: frozenset[tuple[int, int]] = frozenset(),
    member_overlap_completed_edges: frozenset[tuple[int, int]] = frozenset(),
    mandatory_completed_edges: frozenset[tuple[int, int]] = frozenset(),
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
    _reachable_starts: bytearray | None = None,
) -> tuple[PartitionPath | None, dict[str, int]]:
    """Solve a fixed tail as complete walks plus at most one unfinished unit.

    A formed-live edge has a legal shape covering the tail or a verified
    waiting tail after that shape. It carries a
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
    from .selection_suffix import open_selection_suffix, selection_transition_facts

    def sorted_options(start: int) -> list[Mapping[str, Any]]:
        return sorted(completed_candidates.get(start, ()), key=lambda value: -int(value["end_offset"]))

    def inspect_state(start: int, previous: tuple[Any, ...]) -> tuple[Any, ...] | None:
        options = sorted_options(start)
        formed, shape_count, waiting_cuts = admit_formed_live(start)
        facts = selection_transition_facts(
            start, size, options, formed, shape_count, waiting_cuts,
            member_overlap_completed_edges, None,
        )
        if facts is None or facts[:-1] != previous[:-1]:
            return None
        raw_allowed = bool(raw_pending_allowed(start)) if previous[-1] is not None else None
        return (*facts[:-1], raw_allowed)

    selection_scan = None
    if (
        candidates_already_endpoint_qualified and not retained_complete_edges
        and not _terminal_signature_locked and _terminal_signature is None
        and _max_structural_units is None and size == len(domain)
        and not mandatory_completed_edges
    ):
        selection_scan = open_selection_suffix(
            domain,
            solver="v26",
            mode=(
                _origin_priority, _prefer_long_forming_tail, _terminal_pending_required,
                _extreme_first_completed_cut, structure_domain_reaches_physical_tail,
            ),
            selection_end=selection_end,
            has_prefix=bool(selection_by_start),
            inspect=inspect_state,
            origin_rank_geometry=_origin_priority,
        )
    from .seeded_candidate_rebuild import require_checkpoint

    require_checkpoint("v26_solves_resumed", selection_scan is not None and selection_scan.reuse_from < size)
    compute_end = size if selection_scan is None else selection_scan.reuse_from
    capture_states = selection_scan is not None and selection_scan.capture
    if selection_scan is not None:
        (
            considered, accepted, formed_considered, formed_accepted,
            dominated_early_cut_count, extreme_first_comparison_state_count,
            extreme_first_rejected_completed_count, extreme_first_cross_direction_fallback_count,
            whole_formed_live_priority_state_count, member_overlap_completed_override_state_count,
        ) = selection_scan.totals
        delta = selection_scan.delta
        score_shift = -delta if _origin_priority else delta if v35_terminal_start_priority else 0

        def rebind_score(score):
            return (score[0] + score_shift, *score[1:]) if score_shift else score

        def rebind_choice(choice):
            return (choice[0] + delta, *choice[1:]) if delta else choice

        for start in range(compute_end, size):
            for prior in directions:
                key = (start, prior)
                score = selection_scan.prior(start, prior, table=0)
                if score is not None:
                    costs[key] = rebind_score(score)
                    choices[key] = rebind_choice(selection_scan.prior(start, prior, table=1))
                terminal = selection_scan.prior(start, prior, table=2)
                if terminal is not None:
                    terminal_pending_options[key] = (rebind_score(terminal[0]), rebind_choice(terminal[1]))
                forced = selection_scan.prior(start, prior, table=3)
                if forced is not None:
                    forced_terminal_successors[key] = rebind_choice(forced)

    from .v70_incremental_prefix import active_v70_prefix_context
    from .v70_rank_receipts import RankReceipts
    _receipt_scope = active_v70_prefix_context()
    _rank_prefer = prefer_legal_path_entries
    if _receipt_scope is not None and candidates_already_endpoint_qualified and not selection_by_start:
        _rank = getattr(_receipt_scope, "_rank_receipts", None)
        if _rank is None:
            _rank = _receipt_scope._rank_receipts = RankReceipts()
        def _rank_prefer(*a, **kw):
            return _rank.prefer(prefer_legal_path_entries, *a, **kw)

    from .v70_direction_receipts import DirectionReceipts, SHADOW as _state_shadow, rank as _state_rank, restore as _state_restore, rebind as _state_rebind
    _direction_receipts = None
    if (
        _receipt_scope is not None and candidates_already_endpoint_qualified
        and selection_scan is None and not selection_by_start and not retained_complete_edges
        and not mandatory_completed_edges and not _terminal_signature_locked
        and _terminal_signature is None and _max_structural_units is None
        and (_origin_priority or v35_terminal_start_priority)
    ):
        _direction_receipts = getattr(_receipt_scope, "_direction_receipts", None)
        if _direction_receipts is None:
            _direction_receipts = _receipt_scope._direction_receipts = DirectionReceipts()
        _state_mode = (
            int(domain[0]["idx"]), window_start, prior_direction, _origin_priority,
            _prefer_long_forming_tail, _terminal_pending_required,
            _extreme_first_completed_cut, structure_domain_reaches_physical_tail,
        )

    # V70's ordinary solver uses prior direction ONLY as an exclusion
    # predicate. Partition directions by identical transitions *after* all
    # gates run, independently for both path passes and for every frame.
    from .search_runtime import current_search_runtime
    group_directions = (
        _receipt_scope is not None and selection_scan is None and not _state_shadow
        and candidates_already_endpoint_qualified and not selection_by_start
        and not retained_complete_edges and not _terminal_signature_locked
        and _terminal_signature is None and _max_structural_units is None
        and _prefer_long_forming_tail and current_search_runtime() is None
        and _v70_native_source_preparation_available()
    )
    mandatory_by_start = {}
    # The same cut constraints apply to every prior direction. Pre-index
    # native integer edges once even for long forced candidate prefixes.
    index_mandatory = group_directions or (
        type(mandatory_completed_edges) is frozenset
        and all(type(pair) is tuple and len(pair) == 2
                and type(pair[0]) is int and type(pair[1]) is int
                for pair in mandatory_completed_edges)
    )
    if index_mandatory:
        for a, b in mandatory_completed_edges:
            a, b = int(a), int(b)
            mandatory_by_start[a] = min(b, mandatory_by_start.get(a, b))

    raw_observed = None

    def capture_raw_gate(start):
        nonlocal raw_observed
        raw_observed = bool(raw_pending_allowed(start))
        return raw_observed

    check_pending = capture_raw_gate if capture_states else raw_pending_allowed

    def count_totals():
        return (
            considered, accepted, formed_considered, formed_accepted,
            dominated_early_cut_count, extreme_first_comparison_state_count,
            extreme_first_rejected_completed_count, extreme_first_cross_direction_fallback_count,
            whole_formed_live_priority_state_count, member_overlap_completed_override_state_count,
        )

    # A forced prefix leaves every interior non-edge start with no candidate,
    # formed-live or raw-pending transition. Visit only its real edge starts.
    solver_starts = (
        itertools.chain(
            range(compute_end - 1, selection_end - 1, -1),
            reversed(tuple(selection_by_start)),
        )
        if selection_end > window_start
        else range(compute_end - 1, window_start - 1, -1)
    )
    for start in solver_starts:
        if _reachable_starts is not None and not _reachable_starts[start]:
            continue
        if capture_states:
            counts_before = count_totals()
            raw_observed = None
        inside_selection_prefix = start < selection_end
        selected_end = selection_by_start.get(start)
        raw_options = sorted_options(start)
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
        mandatory_end = mandatory_by_start.get(start) if index_mandatory else min(
            (
                int(end)
                for edge_start, end in mandatory_completed_edges
                if int(edge_start) == int(start)
            ),
            default=None,
        )
        accepted += len(options)
        formed_options, shape_count, waiting_cuts = (
            ([], 0, set()) if inside_selection_prefix else admit_formed_live(start)
        )
        formed_considered += shape_count
        formed_accepted += len(formed_options)
        _can_reuse_completed_only = (
            _direction_receipts is not None
            and not formed_options and not inside_selection_prefix and not check_pending(start)
        )
        def _receipt_origin(candidate,end):
            edge_key=(start,end)
            if edge_key not in origin_quality_cache:
                origin_quality_cache[edge_key]=int(not _candidate_start_is_directional_p1_p2_extreme(
                    domain,candidate,proof_cache=proof_cache))
            return origin_quality_cache[edge_key]

        priors = directions
        mirror = None
        if group_directions:
            # Keep the existing continuation proof on the representative
            # when enabled. Its full child fingerprint is still checked.
            # With no available edge the two native raw tests are the
            # same pure predicate. With one sign, only that sign of prior
            # has no admissible edge. The other two states are identical.
            signed = (options or formed_options)
            excluded = signed[0]["direction"] if signed else None
            if (not signed or (excluded in ("up", "down")
                    and all(c["direction"] == excluded for c in options)
                    and all(c["direction"] == excluded for c in formed_options))):
                blocked = (excluded,) if signed else directions
                if not _can_reuse_completed_only and check_pending(start) and mandatory_end is None:
                    raw = ((-start, 1, 0, (start - size,), 0, 1)
                           if _origin_priority else (start, 1, (start - size,), 0, 1))
                    pick = (size, False, "", "raw_pending")
                    for direction in blocked:
                        state = (start, direction)
                        costs[state] = raw
                        choices[state] = pick
                        terminal_pending_options[state] = (raw, pick)
                if not signed:
                    continue
                priors = ("",)
                mirror = (start, "down" if excluded == "up" else "up")
                before_mirror = count_totals()

        for prior in priors:
            _receipt_key = _receipt_value = _receipt_stats = None
            _state = (start, prior)
            if _can_reuse_completed_only:
                _facts = _direction_receipts.fingerprint(
                    options,prior,domain,start,size,_origin_priority,costs,
                    terminal_pending_options,waiting_cuts,member_overlap_completed_edges,
                    _receipt_origin,
                )
                if _facts is not None:
                    _receipt_key=(_state_mode,start,prior,_facts)
                    _receipt_value=_direction_receipts.get(_receipt_key,size)
                    if _receipt_value is not None and not _state_shadow:
                        _cached_rank,_choice,_forced,_delta=_receipt_value
                        if _cached_rank is not None:
                            costs[_state]=_state_restore(_cached_rank,size,_origin_priority)
                            choices[_state]=_choice
                            if _forced is not None:
                                forced_terminal_successors[_state]=_state_rebind(_forced,size)
                        dominated_early_cut_count+=_delta[0]
                        extreme_first_comparison_state_count+=_delta[1]
                        extreme_first_rejected_completed_count+=_delta[2]
                        extreme_first_cross_direction_fallback_count+=_delta[3]
                        whole_formed_live_priority_state_count+=_delta[4]
                        member_overlap_completed_override_state_count+=_delta[5]
                        continue
                    _receipt_stats=count_totals()[4:]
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
                check_pending(start)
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
                                domain, candidate, proof_cache=proof_cache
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
            anchor_completed_viable = any(entry[1] in waiting_cuts for entry in completed_viable)
            if mandatory_end is not None:
                # Once this natural state is reached, the independently
                # confirmed boundary is mandatory.  A missing legal suffix is
                # a real blocked path, not permission to swallow the cut.
                viable = [
                    entry for entry in viable
                    if entry[4] == "complete" and int(entry[1]) == mandatory_end
                ]
                terminal_pending_options.pop((start, prior), None)
            elif member_overlap_completed_viable or anchor_completed_viable:
                # Both overrides require a complete legal suffix in this DP
                # state. An earlier ordinary completion is not the held cut.
                viable = [entry for entry in viable if entry[4] != "formed_live"]
                terminal_pending_options.pop((start, prior), None)
                member_overlap_completed_override_state_count += int(member_overlap_completed_viable)
            preference = _rank_prefer(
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
                mandatory_end is None
                and
                _prefer_long_forming_tail
                and not viable_formed_live
                and not member_overlap_completed_viable
                and not (
                    _extreme_first_completed_cut and bool(completed_viable)
                )
            )
            raw_tail_is_legacy_fallback = (
                mandatory_end is None
                and
                not _prefer_long_forming_tail
                and best is None
                and not options
                # A shape ending before an unconfirmed physical suffix is not
                # a formed-live whole tail. It must not suppress raw pending.
                and (shape_count == 0 or not structure_domain_reaches_physical_tail)
            )
            if (
                (raw_tail_may_compete or raw_tail_is_legacy_fallback)
                and not inside_selection_prefix
                and check_pending(start)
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
            if _receipt_key is not None:
                _delta=tuple(b-a for a,b in zip(_receipt_stats,count_totals()[4:]))
                _direction_receipts.put(
                    _receipt_key,size,(_state_rank(best,size,_origin_priority),choice,
                                       _state_rebind(choice_forced_terminal,-1),_delta),
                    _receipt_value)
        if mirror is not None:
            # Scores and choices are tuples. Copy all four state tables,
            # including absent paths, and preserve native diagnostic counts.
            key = (start, "")
            if key in costs:
                costs[mirror] = costs[key]
                choices[mirror] = choices[key]
            if key in terminal_pending_options:
                terminal_pending_options[mirror] = terminal_pending_options[key]
            if key in forced_terminal_successors:
                forced_terminal_successors[mirror] = forced_terminal_successors[key]
            dominated_early_cut_count += dominated_early_cut_count - before_mirror[4]
            extreme_first_comparison_state_count += extreme_first_comparison_state_count - before_mirror[5]
            extreme_first_rejected_completed_count += extreme_first_rejected_completed_count - before_mirror[6]
            extreme_first_cross_direction_fallback_count += extreme_first_cross_direction_fallback_count - before_mirror[7]
            whole_formed_live_priority_state_count += whole_formed_live_priority_state_count - before_mirror[8]
            member_overlap_completed_override_state_count += member_overlap_completed_override_state_count - before_mirror[9]
        if capture_states:
            selection_scan.save(
                start,
                selection_transition_facts(
                    start, size, options, formed_options, shape_count, waiting_cuts,
                    member_overlap_completed_edges, raw_observed,
                ),
                tuple(after - before for before, after in zip(counts_before, count_totals())),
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
    if selection_scan is not None:
        selection_scan.finish(costs, choices, terminal_pending_options, forced_terminal_successors)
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
    *,
    proof_cache: _V28EndpointProofCache | None = None,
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
            not _candidate_start_is_directional_p1_p2_extreme(
                domain, candidate, proof_cache=proof_cache
            )
        )
    return penalty


V52_NATIVE_TOKEN_CACHE_LIMIT = 65_536


@dataclass(frozen=True, slots=True)
class _V52NativeTokenNode:
    marker: object
    head: tuple[int, int, int, float, int] | None
    tail: _V52NativeTokenNode | None
    uid: int


@dataclass(frozen=True)
class _V52PathAlternative:
    """One bounded, fully legal suffix interpretation for a DP state."""

    edges: tuple[tuple[int, int, bool], ...]
    directions: tuple[str, ...]
    kinds: tuple[str, ...]
    origin_nonextreme_count: int
    endpoint_penalty: int
    raw_pending_count: int
    terminal_start: int
    terminal_kind: str
    _native_token_marker: object | None = field(
        default=None, init=False, compare=False, repr=False
    )
    _native_token_node: _V52NativeTokenNode | None = field(
        default=None, init=False, compare=False, repr=False
    )


class _V52NativeTokenContext:
    __slots__ = (
        "domain",
        "size",
        "marker",
        "empty",
        "next_uid",
        "interner",
        "token_pair_memo",
    )

    def __init__(
        self,
        domain: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    ) -> None:
        self.domain = domain
        self.size = len(domain)
        self.marker = object()
        self.empty = _V52NativeTokenNode(
            marker=self.marker,
            head=None,
            tail=None,
            uid=0,
        )
        self.next_uid = 1
        # A right-to-left full-history solve outlives the first cacheful.
        # Retain recently used exact identities instead of permanently
        # freezing the far-right entries when the bound is reached.
        self.interner: OrderedDict[
            tuple[tuple[int, int, int, float, int], int],
            _V52NativeTokenNode,
        ] = OrderedDict()
        self.token_pair_memo: OrderedDict[tuple[int, int], int] = OrderedDict()

    def make_node(
        self,
        head: tuple[int, int, int, float, int],
        tail: _V52NativeTokenNode,
    ) -> _V52NativeTokenNode:
        key = (head, tail.uid)
        cached = self.interner.get(key)
        if cached is not None:
            self.interner.move_to_end(key)
            return cached
        node = _V52NativeTokenNode(
            marker=self.marker,
            head=head,
            tail=tail,
            uid=self.next_uid,
        )
        self.next_uid += 1
        if V52_NATIVE_TOKEN_CACHE_LIMIT > 0:
            self.interner[key] = node
            if len(self.interner) > V52_NATIVE_TOKEN_CACHE_LIMIT:
                self.interner.popitem(last=False)
        # Eviction never recycles a uid: retained paths and comparison keys
        # may still refer to an older node after it leaves the interner.
        return node


def _v52_new_native_token_context(
    size: int,
    domain: Sequence[Mapping[str, Any]],
) -> _V52NativeTokenContext | None:
    if (
        type(size) is not int
        or type(domain) not in (list, tuple)
        or size != len(domain)
        or size > 65_536
    ):
        return None
    for row in domain:
        if type(row) is not dict or "p2" not in row:
            return None
        p2 = row["p2"]
        if type(p2) is not float or not math.isfinite(p2):
            return None
    return _V52NativeTokenContext(domain)


def _v52_native_path_alternative(
    context: _V52NativeTokenContext | None,
    *,
    head_edge: tuple[int, int, bool] | None,
    head_direction: str,
    head_kind: str,
    suffix: _V52PathAlternative | None,
    origin_nonextreme_count: int,
    endpoint_penalty: int,
    raw_pending_count: int,
    terminal_start: int,
    terminal_kind: str,
) -> _V52PathAlternative:
    if head_edge is None:
        edges: tuple[tuple[int, int, bool], ...] = ()
        directions: tuple[str, ...] = ()
        kinds: tuple[str, ...] = ()
    else:
        suffix_edges = suffix.edges if suffix is not None else ()
        suffix_directions = suffix.directions if suffix is not None else ()
        suffix_kinds = suffix.kinds if suffix is not None else ()
        edges = (head_edge,) + suffix_edges
        directions = (head_direction,) + suffix_directions
        kinds = (head_kind,) + suffix_kinds
    value = _V52PathAlternative(
        edges=edges,
        directions=directions,
        kinds=kinds,
        origin_nonextreme_count=origin_nonextreme_count,
        endpoint_penalty=endpoint_penalty,
        raw_pending_count=raw_pending_count,
        terminal_start=terminal_start,
        terminal_kind=terminal_kind,
    )
    if context is None:
        return value
    if any(
        type(component) is not int
        for component in (
            origin_nonextreme_count,
            endpoint_penalty,
            raw_pending_count,
            terminal_start,
        )
    ):
        return value
    if (
        not 0 <= terminal_start <= context.size
        or type(terminal_kind) is not str
        or terminal_kind not in ("", "formed_live", "raw_pending")
    ):
        return value
    if head_edge is None:
        if suffix is not None or head_direction != "" or head_kind != "":
            return value
        object.__setattr__(value, "_native_token_marker", context.marker)
        object.__setattr__(value, "_native_token_node", context.empty)
        return value
    if (
        type(head_edge) is not tuple
        or len(head_edge) != 3
        or type(head_edge[0]) is not int
        or type(head_edge[1]) is not int
        or type(head_edge[2]) is not bool
        or not 0 <= head_edge[0] < head_edge[1] <= context.size
        or type(head_direction) is not str
        or head_direction not in ("", "up", "down")
        or type(head_kind) is not str
        or head_kind not in ("complete", "formed_live", "raw_pending")
        or head_edge[2] is not (head_kind == "complete")
    ):
        return value
    if head_kind == "complete":
        if (
            type(suffix) is not _V52PathAlternative
            or suffix._native_token_marker is not context.marker
            or type(suffix._native_token_node) is not _V52NativeTokenNode
            or suffix._native_token_node.marker is not context.marker
        ):
            return value
        tail = suffix._native_token_node
    else:
        if suffix is not None:
            return value
        tail = context.empty
    kind_rank = {"complete": 0, "formed_live": 1, "raw_pending": 2}
    direction_rank = {"up": 0, "down": 1, "": 2}
    start, end, _is_walk = head_edge
    p2 = float(context.domain[end - 1]["p2"])
    directional_p2 = -p2 if head_direction == "up" else p2
    head_token = (
        kind_rank.get(head_kind, 3),
        int(start),
        direction_rank.get(head_direction, 3),
        directional_p2,
        -int(end),
    )
    node = context.make_node(head_token, tail)
    object.__setattr__(value, "_native_token_marker", context.marker)
    object.__setattr__(value, "_native_token_node", node)
    return value


def _v52_store_native_token_comparison(
    context: _V52NativeTokenContext,
    key: tuple[int, int],
    result: int,
) -> None:
    if V52_NATIVE_TOKEN_CACHE_LIMIT <= 0:
        return
    context.token_pair_memo[key] = result
    context.token_pair_memo.move_to_end(key)
    if len(context.token_pair_memo) > V52_NATIVE_TOKEN_CACHE_LIMIT:
        context.token_pair_memo.popitem(last=False)


def _v52_compare_native_token_nodes(
    context: _V52NativeTokenContext,
    left: _V52NativeTokenNode,
    right: _V52NativeTokenNode,
) -> int:
    equal_head_ancestors: list[tuple[int, int]] = []
    while True:
        key = (left.uid, right.uid)
        cached = context.token_pair_memo.get(key)
        if cached is not None:
            context.token_pair_memo.move_to_end(key)
            result = cached
            break
        if left.uid == right.uid:
            result = 0
            _v52_store_native_token_comparison(context, key, result)
            break
        left_head = left.head
        right_head = right.head
        if left_head is None:
            result = 0 if right_head is None else -1
            _v52_store_native_token_comparison(context, key, result)
            break
        if right_head is None:
            result = 1
            _v52_store_native_token_comparison(context, key, result)
            break
        if left_head < right_head:
            result = -1
            _v52_store_native_token_comparison(context, key, result)
            break
        if left_head > right_head:
            result = 1
            _v52_store_native_token_comparison(context, key, result)
            break
        equal_head_ancestors.append(key)
        left = left.tail
        right = right.tail
    for ancestor_key in reversed(equal_head_ancestors):
        _v52_store_native_token_comparison(
            context, ancestor_key, result
        )
    return result


def _v52_path_edge_tokens(
    value: _V52PathAlternative,
    *,
    domain: Sequence[Mapping[str, Any]],
) -> tuple[tuple[Any, ...], ...]:
    tokens: list[tuple[Any, ...]] = []
    kind_rank = {"complete": 0, "formed_live": 1, "raw_pending": 2}
    direction_rank = {"up": 0, "down": 1, "": 2}
    for edge, direction, kind in zip(
        value.edges, value.directions, value.kinds
    ):
        start, end, _is_walk = edge
        # Physical start and direction precede price, so different origins
        # or opposite directions never compare price. Within one direction,
        # signed p2 preserves V39's up-high/down-low order; an equal p2
        # resolves at this local boundary.
        p2 = float(domain[end - 1]["p2"])
        directional_p2 = -p2 if direction == "up" else p2
        tokens.append((
            kind_rank.get(kind, 3),
            int(start),
            direction_rank.get(direction, 3),
            directional_p2,
            -int(end),
        ))
    return tuple(tokens)


def _v52_path_preference_key(
    value: _V52PathAlternative,
    *,
    domain: Sequence[Mapping[str, Any]],
) -> tuple[Any, ...]:
    return (
        int(value.origin_nonextreme_count),
        _v52_path_edge_tokens(value, domain=domain),
        -int(value.terminal_start),
        len(value.edges),
        tuple(start - end for start, end, _is_walk in value.edges),
        int(value.endpoint_penalty),
        int(value.raw_pending_count),
        value.edges,
        value.directions,
        value.kinds,
    )


def _v52_compare_path_alternatives(
    left: _V52PathAlternative,
    right: _V52PathAlternative,
    *,
    domain: Sequence[Mapping[str, Any]],
) -> int:
    """Rank via one transitive whole-path key; origin quality stays first."""
    left_key = _v52_path_preference_key(left, domain=domain)
    right_key = _v52_path_preference_key(right, domain=domain)
    return -1 if left_key < right_key else 1 if left_key > right_key else 0


def _v52_rank_path_alternatives(
    values: Sequence[_V52PathAlternative],
    *,
    domain: Sequence[Mapping[str, Any]],
    _native_token_context: _V52NativeTokenContext | None = None,
    max_alternatives: int = V52_PATH_ALTERNATIVE_LIMIT,
) -> tuple[_V52PathAlternative, ...]:
    # Each cached key retains its value object, so an identity cannot be reused
    # while this local rank is active.  Keep the caller's original iteration
    # semantics instead of pre-consuming a custom sequence/iterable.
    preference_keys: dict[
        int, tuple[_V52PathAlternative, tuple[Any, ...]]
    ] = {}

    def preference_key(value: _V52PathAlternative) -> tuple[Any, ...]:
        identity = id(value)
        cached_entry = preference_keys.get(identity)
        if cached_entry is None:
            cached_key = _v52_path_preference_key(value, domain=domain)
            preference_keys[identity] = (value, cached_key)
            return cached_key
        return cached_entry[1]

    def compare(
        left: _V52PathAlternative,
        right: _V52PathAlternative,
    ) -> int:
        if (
            type(_native_token_context) is _V52NativeTokenContext
            and _native_token_context.domain is domain
            and type(left) is _V52PathAlternative
            and type(right) is _V52PathAlternative
            and left._native_token_marker is _native_token_context.marker
            and right._native_token_marker is _native_token_context.marker
            and type(left._native_token_node) is _V52NativeTokenNode
            and type(right._native_token_node) is _V52NativeTokenNode
            and left._native_token_node.marker is _native_token_context.marker
            and right._native_token_node.marker is _native_token_context.marker
        ):
            left_origin = int(left.origin_nonextreme_count)
            right_origin = int(right.origin_nonextreme_count)
            if left_origin < right_origin:
                return -1
            if left_origin > right_origin:
                return 1
            token_comparison = _v52_compare_native_token_nodes(
                _native_token_context,
                left._native_token_node,
                right._native_token_node,
            )
            if token_comparison != 0:
                return token_comparison
            left_remaining = (
                -int(left.terminal_start),
                len(left.edges),
                tuple(
                    start - end
                    for start, end, _is_walk in left.edges
                ),
                int(left.endpoint_penalty),
                int(left.raw_pending_count),
                left.edges,
                left.directions,
                left.kinds,
            )
            right_remaining = (
                -int(right.terminal_start),
                len(right.edges),
                tuple(
                    start - end
                    for start, end, _is_walk in right.edges
                ),
                int(right.endpoint_penalty),
                int(right.raw_pending_count),
                right.edges,
                right.directions,
                right.kinds,
            )
            return (
                -1
                if left_remaining < right_remaining
                else 1
                if left_remaining > right_remaining
                else 0
            )
        left_key = preference_key(left)
        right_key = preference_key(right)
        return -1 if left_key < right_key else 1 if left_key > right_key else 0

    if max_alternatives == 1:
        best: _V52PathAlternative | None = None
        for value in values:
            if best is None or compare(value, best) < 0:
                best = value
        return () if best is None else (best,)

    unique: dict[tuple[tuple[int, int, bool], ...], _V52PathAlternative] = {}
    for value in values:
        incumbent = unique.get(value.edges)
        if incumbent is None or compare(value, incumbent) < 0:
            unique[value.edges] = value
    ordered = sorted(
        unique.values(),
        key=functools.cmp_to_key(compare),
    )
    return tuple(ordered[:max_alternatives])


def _v52_rebind_suffix_path(
    value: _V52PathAlternative,
    delta: int,
    context: _V52NativeTokenContext,
    rebound_nodes: dict[int, _V52NativeTokenNode],
) -> _V52PathAlternative:
    edges = (
        tuple((start + delta, end + delta, completed) for start, end, completed in value.edges)
        if delta else value.edges
    )
    result = replace(value, edges=edges, terminal_start=value.terminal_start + delta)
    old_node = value._native_token_node
    if old_node is None:
        return result
    missing = []
    while old_node.head is not None and id(old_node) not in rebound_nodes:
        missing.append(old_node)
        assert old_node.tail is not None
        old_node = old_node.tail
    current = rebound_nodes.get(id(old_node), context.empty)
    for previous in reversed(missing):
        kind, start, direction, price, neg_end = previous.head
        current = context.make_node(
            (kind, start + delta, direction, price, neg_end - delta), current,
        )
        rebound_nodes[id(previous)] = current
    object.__setattr__(result, "_native_token_marker", context.marker)
    object.__setattr__(result, "_native_token_node", current)
    return result


def _v52_origin_quality_completion_path_pass(
    size: int,
    completed_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    domain: Sequence[Mapping[str, Any]],
    window_start: int,
    prior_direction: str,
    admit_formed_live: _FormedLiveAdmission,
    raw_pending_allowed: Callable[[int], bool],
    retained_complete_edges: frozenset[tuple[int, int]],
    member_overlap_completed_edges: frozenset[tuple[int, int]],
    mandatory_completed_edges: frozenset[tuple[int, int]],
    third_bsp_context: L0ThirdBspContext | None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None,
    proof_cache: _V28EndpointProofCache | None,
    candidates_already_endpoint_qualified: bool,
    structure_domain_reaches_physical_tail: bool,
    prefer_long_forming_tail: bool,
    selection_prefix: Sequence[tuple[int, int]],
    terminal_pending_required: bool,
    max_alternatives: int = V52_PATH_ALTERNATIVE_LIMIT,
) -> tuple[PartitionPath | None, dict[str, Any]]:
    """Keep bounded legal suffixes, then choose by whole-path origin quality."""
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

    native_token_context = _v52_new_native_token_context(size, domain)
    empty = _v52_native_path_alternative(
        native_token_context,
        head_edge=None,
        head_direction="",
        head_kind="",
        suffix=None,
        origin_nonextreme_count=0,
        endpoint_penalty=0,
        raw_pending_count=0,
        terminal_start=size, terminal_kind="",
    )
    paths: dict[tuple[int, str], tuple[_V52PathAlternative, ...]] = (
        {} if terminal_pending_required else {
            (size, direction): (empty,) for direction in ("", "up", "down")
        }
    )
    direct_terminal_paths: dict[
        tuple[int, str], tuple[_V52PathAlternative, ...]
    ] = {}
    considered = accepted = formed_considered = formed_accepted = 0
    generated_alternative_count = retained_alternative_count = 0
    multi_alternative_state_count = max_retained_at_state = 0
    whole_formed_live_priority_state_count = 0
    member_overlap_completed_override_state_count = 0
    from .selection_suffix import open_selection_suffix, selection_transition_facts

    def sorted_options(start: int) -> list[Mapping[str, Any]]:
        return sorted(
            completed_candidates.get(start, ()),
            key=lambda value: -int(value["end_offset"]),
        )

    def transition_facts(start, options, formed, shape_count, waiting_cuts, previous=None):
        facts = selection_transition_facts(
            start, size, options, formed, shape_count, waiting_cuts,
            member_overlap_completed_edges, None,
        )
        if facts is None or (previous is not None and facts[:-1] != previous[:-1]):
            return None
        # At least one prior direction has no direct formed path unless both
        # directions are admitted. Use the current native terminal gate there.
        needs_raw_gate = not {"up", "down"}.issubset(str(value["direction"]) for value in formed)
        return (*facts[:-1], bool(raw_pending_allowed(start)) if needs_raw_gate else False)

    def inspect_state(start: int, previous: tuple[Any, ...]) -> tuple[Any, ...] | None:
        return transition_facts(start, sorted_options(start), *admit_formed_live(start), previous=previous)

    selection_scan = None
    if (
        native_token_context is not None
        and candidates_already_endpoint_qualified
        and not retained_complete_edges
        and not mandatory_completed_edges
        and max_alternatives == V52_PATH_ALTERNATIVE_LIMIT
    ):
        selection_scan = open_selection_suffix(
            domain,
            solver="v52",
            mode=(
                terminal_pending_required, structure_domain_reaches_physical_tail,
                prefer_long_forming_tail,
            ),
            selection_end=selection_end,
            has_prefix=bool(selection_by_start),
            inspect=inspect_state,
            origin_rank_geometry=True,
        )
    from .seeded_candidate_rebuild import require_checkpoint

    require_checkpoint("v52_solves_resumed", selection_scan is not None and selection_scan.reuse_from < size)
    # Native solves can link suffixes inside this call. Checkpointed,
    # budgeted and special domains retain their original representations.
    from .search_runtime import current_search_runtime
    linked = (
        selection_scan is None and native_token_context is not None
        and current_search_runtime() is None and candidates_already_endpoint_qualified
        and not retained_complete_edges and 0 < size <= 12288
        and type(max_alternatives) is int and 1 <= max_alternatives <= V52_PATH_ALTERNATIVE_LIMIT
        and _v70_native_source_preparation_available()
    )
    if linked:
        from .path_suffix import Suffix as make_path, rank as rank_paths
    else:
        make_path, rank_paths = _v52_native_path_alternative, _v52_rank_path_alternatives

    grouped = False
    if linked and max_alternatives > 1 and size >= 192:
        from .ranked_path_groups import RankedPaths, eligible, merge
        grouped = eligible(completed_candidates, size, max_alternatives)

    def head_kind(value):
        return value.kind if linked else value.kinds[0] if value.kinds else ""

    mandatory_by_start = {}
    if linked:
        for left, right in mandatory_completed_edges:
            left, right = int(left), int(right)
            mandatory_by_start[left] = min(right, mandatory_by_start.get(left, right))

    compute_end = size if selection_scan is None else selection_scan.reuse_from
    capture_states = selection_scan is not None and selection_scan.capture
    rebound_nodes: dict[int, _V52NativeTokenNode] = {}
    if selection_scan is not None:
        (
            considered, accepted, formed_considered, formed_accepted,
            generated_alternative_count, retained_alternative_count,
            multi_alternative_state_count, whole_formed_live_priority_state_count,
            member_overlap_completed_override_state_count, max_retained_at_state,
        ) = selection_scan.totals

    def read_paths(table, start, direction):
        key = (start, direction)
        current = table.get(key)
        if current is not None:
            return current
        if selection_scan is None:
            return ()
        saved = selection_scan.prior(
            start, direction, table=int(table is direct_terminal_paths), default=(),
        )
        if not saved:
            return ()
        current = tuple(
            _v52_rebind_suffix_path(value, selection_scan.delta, native_token_context, rebound_nodes)
            for value in saved
        )
        table[key] = current
        return current

    def count_totals():
        return (
            considered, accepted, formed_considered, formed_accepted,
            generated_alternative_count, retained_alternative_count,
            multi_alternative_state_count, whole_formed_live_priority_state_count,
            member_overlap_completed_override_state_count,
        )

    # Preserve every native transition/counter while skipping forced-prefix
    # interior states that cannot produce a path alternative.
    solver_starts = (
        itertools.chain(
            range(compute_end - 1, selection_end - 1, -1),
            reversed(tuple(selection_by_start)),
        )
        if selection_end > window_start
        else range(compute_end - 1, window_start - 1, -1)
    )
    for start in solver_starts:
        if capture_states:
            counts_before = count_totals()
        inside_selection_prefix = start < selection_end
        selected_end = selection_by_start.get(start)
        raw_options = sorted_options(start)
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
                    domain, value,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=proof_cache,
                )
                or (int(value["start_offset"]), int(value["end_offset"]) + 1)
                in retained_complete_edges
            )
        ]
        accepted += len(options)
        mandatory_end = mandatory_by_start.get(start) if linked else min(
            (
                int(end)
                for edge_start, end in mandatory_completed_edges
                if int(edge_start) == int(start)
            ),
            default=None,
        )
        formed_options, shape_count, waiting_cuts = (
            ([], 0, set()) if inside_selection_prefix else admit_formed_live(start)
        )
        formed_considered += shape_count
        formed_accepted += len(formed_options)

        directions = ("", "up", "down")
        copies = ()
        if linked:
            # At the current start, a prior can only exclude equal-sign
            # candidates. Reuse precisely the same set of legal transitions.
            signed = options or formed_options
            if not signed:
                directions = ("",)
                copies = ("up", "down")
            else:
                sign = signed[0]["direction"]
                if (sign in ("up", "down") and all(v["direction"] == sign for v in options)
                        and all(v["direction"] == sign for v in formed_options)):
                    directions = ("", sign)
                    copies = ("down" if sign == "up" else "up",)
        for prior in directions:
            multiplicity = 1 + len(copies) if not prior else 1
            direct_values: list[_V52PathAlternative] = []
            for candidate in formed_options:
                direction = str(candidate["direction"])
                if direction == prior:
                    continue
                penalty = 2 - min(
                    2, max(0, int(candidate.get("strict_endpoint_extreme_score", 0)))
                )
                direct_values.append(make_path(
                    native_token_context,
                    head_edge=(start, size, False),
                    head_direction=direction,
                    head_kind="formed_live",
                    suffix=None,
                    origin_nonextreme_count=0,
                    endpoint_penalty=penalty,
                    raw_pending_count=0,
                    terminal_start=start,
                    terminal_kind="formed_live",
                ))
            if not direct_values and not inside_selection_prefix and raw_pending_allowed(start):
                direct_values.append(make_path(
                    native_token_context,
                    head_edge=(start, size, False),
                    head_direction="",
                    head_kind="raw_pending",
                    suffix=None,
                    origin_nonextreme_count=0,
                    endpoint_penalty=0,
                    raw_pending_count=1,
                    terminal_start=start,
                    terminal_kind="raw_pending",
                ))
            direct_ranked = rank_paths(
                direct_values,
                domain=domain,
                _native_token_context=native_token_context,
                max_alternatives=max_alternatives,
            )
            if direct_ranked:
                direct_terminal_paths[(start, prior)] = direct_ranked

            viable: list[_V52PathAlternative] = list(
                value for value in direct_ranked
                if head_kind(value) == "formed_live"
            )
            groups = [] if grouped else None
            completed_present = False
            member_overlap_present = False
            anchor_completion_present = False
            for candidate in options:
                end = int(candidate["end_offset"]) + 1
                direction = str(candidate["direction"])
                if direction == prior:
                    continue
                if candidate.get("terminal_pending_reverse_completion") is True:
                    suffixes = read_paths(direct_terminal_paths, end, direction)
                else:
                    suffixes = read_paths(paths, end, direction)
                if not suffixes:
                    continue
                completed_present = True
                anchor_completion_present = anchor_completion_present or end in waiting_cuts
                member_overlap_present = member_overlap_present or (
                    (start, end) in member_overlap_completed_edges
                )
                penalty = 2 - min(
                    2, max(0, int(candidate.get("strict_endpoint_extreme_score", 0)))
                )
                origin_defect = int(
                    not _candidate_start_is_directional_p1_p2_extreme(
                        domain, candidate, proof_cache=proof_cache
                    )
                )
                if grouped:
                    # All these suffixes share one head. Preserve the
                    # original order and every alternative without cloning.
                    groups.append((start, end, direction, penalty, origin_defect, suffixes))
                    continue
                for suffix in suffixes:
                    viable.append(make_path(
                        native_token_context,
                        head_edge=(start, end, True),
                        head_direction=direction,
                        head_kind="complete",
                        suffix=suffix,
                        origin_nonextreme_count=(
                            origin_defect + suffix.origin_nonextreme_count
                        ),
                        endpoint_penalty=penalty + suffix.endpoint_penalty,
                        raw_pending_count=suffix.raw_pending_count,
                        terminal_start=suffix.terminal_start,
                        terminal_kind=suffix.terminal_kind,
                    ))

            if mandatory_end is not None:
                if grouped:
                    groups = [head for head in groups if head[1] == mandatory_end]
                viable = [
                    value for value in viable
                    if head_kind(value) == "complete"
                    and (value.edge[1] if linked else int(value.edges[0][1])) == mandatory_end
                ]
                direct_terminal_paths.pop((start, prior), None)
            elif member_overlap_present or anchor_completion_present:
                viable = [
                    value for value in viable
                    if head_kind(value) != "formed_live"
                ]
                direct_terminal_paths.pop((start, prior), None)
                member_overlap_completed_override_state_count += multiplicity * int(member_overlap_present)
            elif (
                prefer_long_forming_tail
                and structure_domain_reaches_physical_tail
                and any(
                    head_kind(value) == "formed_live"
                    for value in viable
                )
            ):
                minimum_origin = min(value.origin_nonextreme_count for value in viable)
                formed_at_same_quality = [
                    value for value in viable
                    if head_kind(value) == "formed_live"
                    and value.origin_nonextreme_count == minimum_origin
                ]
                if formed_at_same_quality:
                    # A formed-live path has zero origin defects. Adding
                    # nonnegative complete-path costs cannot improve it.
                    if grouped:
                        groups = []
                    viable = formed_at_same_quality
                    whole_formed_live_priority_state_count += multiplicity

            # Raw pending remains the old fallback: it cannot defeat any legal
            # completed edge or formed-live interpretation at this state.
            if mandatory_end is None and not completed_present and not any(
                head_kind(value) == "formed_live"
                for value in viable
            ):
                viable.extend(
                    value for value in direct_ranked
                    if head_kind(value) == "raw_pending"
                )

            if groups:
                ranked, generated = merge(groups, viable, domain, max_alternatives)
            else:
                generated = len(viable)
                ranked = rank_paths(
                    viable,
                    domain=domain,
                    _native_token_context=native_token_context,
                    max_alternatives=max_alternatives,
                )
            generated_alternative_count += multiplicity * generated
            if ranked:
                paths[(start, prior)] = ranked
                retained_alternative_count += multiplicity * len(ranked)
                max_retained_at_state = max(max_retained_at_state, len(ranked))
                multi_alternative_state_count += multiplicity * int(len(ranked) > 1)
        if copies:
            key = (start, "")
            for mirror in copies:
                if key in paths:
                    paths[(start, mirror)] = paths[key]
                if key in direct_terminal_paths:
                    direct_terminal_paths[(start, mirror)] = direct_terminal_paths[key]
        if capture_states:
            counts_here = tuple(after - before for before, after in zip(counts_before, count_totals()))
            largest_here = max(len(paths.get((start, prior), ())) for prior in ("", "up", "down"))
            selection_scan.save(
                start, transition_facts(start, options, formed_options, shape_count, waiting_cuts),
                (*counts_here, largest_here),
            )

    root_alternatives = read_paths(paths, window_start, prior_direction)
    if grouped and type(root_alternatives) is RankedPaths:
        root_alternatives = tuple(
            root_alternatives.expand(i, _V52PathAlternative)
            for i in range(len(root_alternatives))
        )
    elif linked:
        root_alternatives = tuple(
            path if type(path) is _V52PathAlternative else path.expand(_V52PathAlternative)
            for path in root_alternatives
        )
    selected = (root_alternatives or (None,))[0]
    if selected is None:
        return None, {
            "candidate_count_before_terminal_extreme_gate": considered,
            "candidate_count_after_terminal_extreme_gate": accepted,
            "rejected_nonterminal_extreme_candidate_count": considered - accepted,
            "formed_live_candidate_count_before_hard_gate": formed_considered,
            "formed_live_candidate_count_after_hard_gate": formed_accepted,
            "selected_terminal_kind": "",
            "v52_path_alternative_limit": V52_PATH_ALTERNATIVE_LIMIT,
            "v52_generated_path_alternative_count": generated_alternative_count,
            "v52_retained_path_alternative_count": retained_alternative_count,
            "v52_multi_alternative_state_count": multi_alternative_state_count,
            "v52_max_retained_alternatives_at_state": max_retained_at_state,
            "v52_selected_origin_nonextreme_count": None,
            "v52_root_path_alternatives": [],
        }
    if selection_scan is not None:
        selection_scan.finish(paths, direct_terminal_paths)
    return PartitionPath(
        selected.edges,
        (size - selected.terminal_start) if selected.terminal_kind else 0,
        sum(1 for _start, _end, is_walk in selected.edges if is_walk),
        selected.endpoint_penalty,
    ), {
        "candidate_count_before_terminal_extreme_gate": considered,
        "candidate_count_after_terminal_extreme_gate": accepted,
        "rejected_nonterminal_extreme_candidate_count": considered - accepted,
        "formed_live_candidate_count_before_hard_gate": formed_considered,
        "formed_live_candidate_count_after_hard_gate": formed_accepted,
        "selected_terminal_kind": selected.terminal_kind,
        "dominated_early_cut_count": 0,
        "extreme_first_comparison_state_count": 0,
        "extreme_first_rejected_completed_count": 0,
        "extreme_first_cross_direction_fallback_count": 0,
        "whole_formed_live_priority_state_count": whole_formed_live_priority_state_count,
        "member_overlap_completed_override_state_count": (
            member_overlap_completed_override_state_count
        ),
        "v52_path_alternative_limit": V52_PATH_ALTERNATIVE_LIMIT,
        "v52_generated_path_alternative_count": generated_alternative_count,
        "v52_retained_path_alternative_count": retained_alternative_count,
        "v52_multi_alternative_state_count": multi_alternative_state_count,
        "v52_max_retained_alternatives_at_state": max_retained_at_state,
        "v52_selected_origin_nonextreme_count": selected.origin_nonextreme_count,
        "v52_selected_complete_path_count": len(
            root_alternatives
        ),
        # These are already-qualified paths retained by the original V52 DP.
        # V53 exposes them only as a bounded selection frontier.  Any consumer
        # must still feed a completed prefix back through the canonical
        # classifier, which revalidates every edge and reconstructs the tail.
        "v52_root_path_alternatives": [
            {
                "rank": int(rank),
                "edges": [
                    [int(start), int(end), bool(is_walk)]
                    for start, end, is_walk in alternative.edges
                ],
                "directions": [str(value) for value in alternative.directions],
                "kinds": [str(value) for value in alternative.kinds],
                "origin_nonextreme_count": int(
                    alternative.origin_nonextreme_count
                ),
                "endpoint_penalty": int(alternative.endpoint_penalty),
                "raw_pending_count": int(alternative.raw_pending_count),
                "terminal_start_offset": int(alternative.terminal_start),
                "terminal_kind": str(alternative.terminal_kind),
            }
            for rank, alternative in enumerate(root_alternatives, start=1)
        ],
        "v52_ranking": (
            "whole_path_origin_nonextreme_count_then_per_edge_kind_origin_"
            "direction_real_p2_local_end_then_terminal_boundary_structure_"
            "long_first_endpoint"
        ),
        "v52_v39_extreme_is_tie_break_only": True,
    }


def _open_replay_starts(size, first, domain, graph):
    """Forward closure over *all* current completed edges, after BSP filtering.

    Raw and formed-live choices end the path. The two possible nonterminal
    reads (a normal suffix and a forced pending successor) both go to end+1.
    Ignore directions, mandatory cuts, and later hard gates here: this can
    only retain extra starts. Keep all prior states and alternatives there.
    Reject if even this superset can reach size via completed edges alone.
    The table belongs to one solve, has at most 512 bytes of payload, and
    never crosses a callback, graph rebuild or history frontier.
    """
    if (type(size) is not int or type(first) is not int
            or not 0 <= first < size <= 512 or len(domain) != size
            or type(graph) is not dict):
        return None
    live = bytearray(size)
    live[first] = 1
    for start in range(first, size):
        row = domain[start]
        if (type(row) is not dict or type(row.get("p2")) is not float
                or not math.isfinite(row["p2"])):
            return None
        edges = graph.get(start, ())
        if type(edges) not in (list, tuple):
            return None
        for edge in edges:
            if (type(edge) is not dict or type(edge.get("start_offset")) is not int
                    or edge["start_offset"] != start or type(edge.get("end_offset")) is not int
                    or type(edge.get("direction")) is not str or edge["direction"] not in ("up", "down")
                    or type(edge.get("strict_endpoint_extreme_score", 0)) is not int):
                return None
            stop = edge["end_offset"] + 1
            if not start < stop <= size:
                return None
            if live[start]:
                if stop == size:
                    return None
                live[stop] = 1
    return live


_REPLAY_RANK_NATIVE = (prefer_legal_path_entries, prefer_legal_path_entries.__code__)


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
    mandatory_completed_edges: frozenset[tuple[int, int]] = frozenset(),
    third_bsp_context: L0ThirdBspContext | None = None,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    proof_cache: _V28EndpointProofCache | None = None,
    candidates_already_endpoint_qualified: bool = False,
    structure_domain_reaches_physical_tail: bool = True,
    prefer_long_forming_tail: bool = False,
    selection_prefix: Sequence[tuple[int, int]] = (),
    path_origin_quality_first: bool = False,
    formed_live_tail_mode: _FormedLiveTailMode = "whole_only",
    confirmed_bsp_level: str | None = None,
    independent_bsp_replay: bool = False,
    bsp_replay_from_history_start: bool = False,
    allow_single_center_one_sided_directional_endpoint: bool | None = None,
    confirmed_bsp_graph_rebuild: Callable[
        [tuple[tuple[int, int], ...]],
        tuple[
            Mapping[int, Sequence[Mapping[str, Any]]],
            Mapping[tuple[int, int], Mapping[str, Any]],
        ],
    ] | None = None,
    completion_confirmation_sink: dict[
        tuple[int, int], dict[str, Any]
    ] | None = None,
    _single_best_only: bool = False,
    _native_local_admissions: bool = False,
    _private_replay_selection: bool = False,
) -> tuple[PartitionPath | None, dict[str, Any]]:
    """Find a feasible tail, preserving a hard-clean whole physical tail first."""
    from .confirmed_reverse_bsp_boundary import confirmed_reverse_bsp_cuts, completed_without_crossing

    protected = confirmed_reverse_bsp_cuts(
        domain, completed_candidates, window_start=window_start,
        level=confirmed_bsp_level, cold_scope=bsp_replay_from_history_start,
        has_physical_suffix=not structure_domain_reaches_physical_tail,
        independent_replay=independent_bsp_replay,
        allow_single_center_one_sided_directional_endpoint=(
            _single_center_one_sided_endpoint_policy_enabled(
                allow_single_center_one_sided_directional_endpoint
            )
        ),
    ) if confirmed_bsp_level is not None else ()
    if protected:
        completed_candidates = completed_without_crossing(completed_candidates, protected)
        mandatory_completed_edges = mandatory_completed_edges.union(protected)

    def admit_raw_pending(start: int) -> bool:
        return (not protected or start >= protected[-1][1]) and raw_pending_allowed(start)

    waiting_anchor_offsets = (
        _waiting_tail_anchor_offsets(domain)
        if formed_live_tail_mode == "structural" and structure_domain_reaches_physical_tail else ()
    )

    # Pass-local memo. The baseline and priority pass have different costs,
    # but the same immutable source, protected cuts, shapes, endpoint proof,
    # terminal gate and candidate graph. No path, cost or witness is reused.
    # Only internal read-only callbacks are eligible. This table stores
    # references for at most 512 starts with <=64 original choices each.
    admissions = {} if _native_local_admissions and size <= 512 else None

    def admit_formed_live(start: int) -> tuple[list[Mapping[str, Any]], int, set[int]]:
        if admissions is not None and start in admissions:
            return admissions[start]
        if protected and start < protected[-1][1]:
            return [], 0, set()
        anchor = waiting_anchor_offsets[start] if waiting_anchor_offsets else -1
        shape_ends = _formed_live_shape_ends(size, formed_live_tail_mode, anchor)
        qualified = [
            candidate for candidate in structure_candidates.get(start, ())
            if int(candidate.get("end_offset", -1)) in shape_ends
            and _candidate_terminal_is_v28_qualified(
                domain, candidate,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=proof_cache,
                allow_single_center_one_sided_directional_endpoint=(
                    allow_single_center_one_sided_directional_endpoint
                ),
            )
        ]
        admitted = [candidate for candidate in qualified if formed_live_allowed(start, candidate)]
        waiting_cuts = {
            int(candidate["end_offset"]) + 1 for candidate in admitted
            if waiting_anchor_offsets and int(candidate["end_offset"]) + 1 < size
        }
        result = admitted, len(qualified), waiting_cuts
        if admissions is not None and len(admitted) <= 64:
            admissions[start] = result
        return result

    common = dict(
        domain=domain,
        window_start=window_start,
        prior_direction=prior_direction,
        admit_formed_live=admit_formed_live,
        raw_pending_allowed=admit_raw_pending,
        retained_complete_edges=retained_complete_edges,
        member_overlap_completed_edges=member_overlap_completed_edges,
        mandatory_completed_edges=mandatory_completed_edges,
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
        proof_cache=proof_cache,
        candidates_already_endpoint_qualified=candidates_already_endpoint_qualified,
        structure_domain_reaches_physical_tail=structure_domain_reaches_physical_tail,
        selection_prefix=selection_prefix,
        _prefer_long_forming_tail=prefer_long_forming_tail,
    )
    # Only the private V70 selection callback consumes the winning path,
    # terminal kind and BSP cut/rescue fields. Public evidence and independent audit
    # continue to request and receive the full two-pass diagnostics.
    if (_private_replay_selection and admissions is not None
            and _single_best_only and not path_origin_quality_first
            and not independent_bsp_replay and not bsp_replay_from_history_start
            and not selection_prefix and not retained_complete_edges
            and candidates_already_endpoint_qualified and structure_domain_reaches_physical_tail
            and prefer_long_forming_tail and formed_live_tail_mode == "structural"
            and prefer_legal_path_entries is _REPLAY_RANK_NATIVE[0]
            and prefer_legal_path_entries.__code__ is _REPLAY_RANK_NATIVE[1]):
        from .l1_window_dependencies import active_l1_role_bank
        from .v70_direction_receipts import SHADOW
        from .v70_incremental_prefix import active_v70_prefix_context

        if not SHADOW and active_l1_role_bank() is None and active_v70_prefix_context() is not None:
            live = _open_replay_starts(size, window_start, domain, completed_candidates)
            if live is not None:
                # Every feasible path has a pending tail. Both rankings
                # keep a choice whenever viable is nonempty (a last end
                # cannot be dominated, and native extrema are finite).
                # Completion/mandatory/anchor overrides and direct forced
                # terminals are decided before ranking. With no viable
                # entry, the raw test is identical. Induction from the
                # right gives the same feasibility in both passes. The
                # original V39 pass still decides every selected edge.
                winner, counts = _v26_structural_completion_path_pass(
                    size, completed_candidates, **common, _origin_priority=True,
                    _terminal_pending_required=True, _extreme_first_completed_cut=True,
                    _reachable_starts=live,
                )
                if (winner is not None and winner.edges
                        and winner.edges[-1][1] == size and not winner.edges[-1][2]):
                    # The downstream V70 adjustment must not cross a
                    # protected cut. These are inputs, not just telemetry.
                    counts["confirmed_reverse_bsp_cut_ranges"] = [
                        [int(domain[a]["idx"]), int(domain[b - 1]["idx"])] for a, b in protected
                    ]
                    counts["confirmed_reverse_bsp_connector_rescue_applied"] = False
                    return winner, counts
                # Preserve normal no-path handling, connector rescue,
                # exceptions, and all rebuilt-graph admissions.
                admissions.clear()

    baseline, diagnostics = _v26_structural_completion_path_pass(
        size, completed_candidates, **common
    )
    connector_rescue_applied = False
    if (
        baseline is None
        and protected
        and confirmed_bsp_graph_rebuild is not None
    ):
        admissions = None  # a rebuilt connector graph starts a distinct phase
        rebuilt, rebuilt_confirmations = confirmed_bsp_graph_rebuild(
            protected
        )
        completed_candidates = completed_without_crossing(
            rebuilt, protected
        )
        common["mandatory_completed_edges"] = (
            mandatory_completed_edges
        )
        baseline, diagnostics = _v26_structural_completion_path_pass(
            size, completed_candidates, **common
        )
        connector_rescue_applied = baseline is not None
        if (
            connector_rescue_applied
            and completion_confirmation_sink is not None
        ):
            completion_confirmation_sink.clear()
            completion_confirmation_sink.update(
                {
                    (int(edge[0]), int(edge[1])): dict(witness)
                    for edge, witness in rebuilt_confirmations.items()
                }
            )
    protected_ranges = [
        [int(domain[start]["idx"]), int(domain[end - 1]["idx"])] for start, end in protected
    ]
    diagnostics["confirmed_reverse_bsp_cut_ranges"] = protected_ranges
    diagnostics["confirmed_reverse_bsp_connector_rescue_applied"] = (
        connector_rescue_applied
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
        baseline.edges,
        completed_candidates,
        domain,
        proof_cache=proof_cache,
    )
    if path_origin_quality_first and _single_best_only:
        optimized, optimized_diagnostics = _v52_origin_quality_completion_path_pass(
            size,
            completed_candidates,
            domain=domain,
            window_start=window_start,
            prior_direction=prior_direction,
            admit_formed_live=admit_formed_live,
            raw_pending_allowed=admit_raw_pending,
            retained_complete_edges=retained_complete_edges,
            member_overlap_completed_edges=member_overlap_completed_edges,
            mandatory_completed_edges=mandatory_completed_edges,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
            candidates_already_endpoint_qualified=candidates_already_endpoint_qualified,
            structure_domain_reaches_physical_tail=structure_domain_reaches_physical_tail,
            prefer_long_forming_tail=prefer_long_forming_tail,
            selection_prefix=selection_prefix,
            terminal_pending_required=baseline_pending_exists,
            max_alternatives=1,
        )
        if optimized is None:
            raise RuntimeError(
                "V52 origin-quality pass lost the feasible terminal path"
            )
        v39_optimized = optimized
        v39_optimized_diagnostics = dict(optimized_diagnostics)
    else:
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
        v39_optimized = optimized
        v39_optimized_diagnostics = dict(optimized_diagnostics)
        if path_origin_quality_first:
            optimized, optimized_diagnostics = _v52_origin_quality_completion_path_pass(
                size,
                completed_candidates,
                domain=domain,
                window_start=window_start,
                prior_direction=prior_direction,
                admit_formed_live=admit_formed_live,
                raw_pending_allowed=admit_raw_pending,
                retained_complete_edges=retained_complete_edges,
                member_overlap_completed_edges=member_overlap_completed_edges,
                mandatory_completed_edges=mandatory_completed_edges,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=proof_cache,
                candidates_already_endpoint_qualified=candidates_already_endpoint_qualified,
                structure_domain_reaches_physical_tail=structure_domain_reaches_physical_tail,
                prefer_long_forming_tail=prefer_long_forming_tail,
                selection_prefix=selection_prefix,
                terminal_pending_required=baseline_pending_exists,
            )
            if optimized is None:
                raise RuntimeError(
                    "V52 origin-quality pass lost the feasible terminal path"
                )
    optimized_origin_penalty = _path_origin_penalty(
        optimized.edges,
        completed_candidates,
        domain,
        proof_cache=proof_cache,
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
        "v39_extreme_first_priority_applied": not path_origin_quality_first,
        "v39_completed_cut_before_pending": not whole_formed_live_priority_enabled,
        "v39_completed_cut_before_raw_pending": True,
        "v39_extreme_before_boundary_and_unit_count": not path_origin_quality_first,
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
        "v52_isolated_path_origin_quality_enabled": bool(
            path_origin_quality_first
        ),
        "v52_original_v39_selected_edges": [
            [int(start), int(end), bool(is_walk)]
            for start, end, is_walk in v39_optimized.edges
        ],
        "v52_original_v39_selected_terminal_kind": str(
            v39_optimized_diagnostics.get("selected_terminal_kind") or ""
        ),
        "v52_selected_differs_from_v39": bool(
            optimized.edges != v39_optimized.edges
        ),
    })
    diagnostics["confirmed_reverse_bsp_cut_ranges"] = protected_ranges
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
        explicit_key = "_v60_observation_explicit_source_fields"
        missing_key = "_v65_failed_breakout_missing_source_fields"
        required_bridge_fields = {
            "idx", "p1", "p2", "low", "high", "t1", "t2", "direction", "is_sure",
        }
        declared_fields = row.get(explicit_key)
        actual_fields = {str(value) for value in raw}
        declared_field_set = (
            {str(value) for value in declared_fields}
            if isinstance(declared_fields, (list, tuple, set))
            else set(actual_fields)
        )
        prior_missing = row.get(missing_key)
        actual_bridge_fields = set(actual_fields)
        declared_bridge_fields = set(declared_field_set)
        if "dir" in actual_fields and str(raw.get("dir") or "").lower() in {"up", "down"}:
            actual_bridge_fields.add("direction")
            if "dir" in declared_field_set:
                declared_bridge_fields.add("direction")
        row[missing_key] = sorted(
            (required_bridge_fields - actual_bridge_fields)
            | (required_bridge_fields - declared_bridge_fields)
            | (
                {str(value) for value in prior_missing}
                if isinstance(prior_missing, (list, tuple, set))
                else set()
            )
        )
        row[explicit_key] = sorted(
            declared_field_set
        )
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


_NATIVE_FEASIBILITY_PAIR_ENVELOPE = fixed_core_pair_envelope
_NATIVE_FEASIBILITY_ISFINITE = math.isfinite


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

    def __init__(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        allow_failed_breakout_return: bool = False,
    ) -> None:
        self.rows = rows
        self.allow_failed_breakout_return = bool(allow_failed_breakout_return)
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
            member_dd = min(float(row["low"]) for row in rows[start:start + 3])
            member_gg = max(float(row["high"]) for row in rows[start:start + 3])
            accepted = True
            walk_direction = "down" if direction == "up" else "up"
            for pair_start in range(start + 3, start + 9, 2):
                pair = fixed_core_pair_envelope(
                    rows[pair_start], rows[pair_start + 1],
                    zd=zd, zg=zg,
                    member_dd=member_dd, member_gg=member_gg,
                    walk_direction=walk_direction,
                    allow_failed_breakout_return=self.allow_failed_breakout_return,
                )
                if pair is None:
                    accepted = False
                    break
                member_dd, member_gg = pair
            if accepted:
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
        self._role_suffix_feasibility: dict[tuple[str, int], tuple[int, bytearray]] = {}
        self._role_suffix_feasibility_bytes = 0
        self._single_center_member_ends: dict[tuple[int, int], int] = {}
        self._reachable_source_safe: bool | None = None
        # The complete parser sorts copies and gives dir precedence over
        # direction.  The shortcut uses caller offsets, so admit only the
        # already-ordered, consistently declared builtin source shape.
        self._single_center_source_safe = bool(
            type(rows) in (list, tuple)
            and all(
                type(row) is dict
                and type(row.get("idx")) is int
                and (offset == 0 or row["idx"] == rows[offset - 1]["idx"] + 1)
                and type(row.get("direction")) is str
                and row["direction"] in {"up", "down"}
                and type(row.get("dir")) in (str, type(None))
                and str(row.get("dir") or row["direction"]).strip().lower()
                    == row["direction"]
                for offset, row in enumerate(rows)
            )
        )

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

    def single_center_role_may_exist(self, start: int, end: int) -> bool:
        """Necessary single-center condition; every surviving window is reparsed.

        The V9 role search must append a strictly separate successor whenever
        one remains after a center's maximal members.  It can therefore return
        one center only when at least one admissible first core has fewer than
        nine members and no such successor.  Inspect *all* first-core options;
        the canonical/earliest core is never a veto on a later explanation.

        This reads only the requested candidate.  The three-pair bound below
        is the existing nine-member rejection threshold, not a walk-length
        limit.  Entry/leave lengths and the candidate's source range remain
        unbounded.  BSP, ownership, V33 and every other hard gate are still
        checked by the original interpreter for a possible single center.
        """
        if not self._single_center_source_safe:
            return True
        if end - start + 1 < 5:
            return False
        walk_direction = str(self.rows[start].get("direction") or "").lower()
        reverse_direction = (
            "down" if walk_direction == "up"
            else "up" if walk_direction == "down" else ""
        )
        starts = self.core_starts_by_direction.get(reverse_direction, ())
        first = bisect.bisect_right(starts, start)
        stop = bisect.bisect_left(starts, end - 2, lo=first)
        for ordinal in range(first, stop):
            core_start = starts[ordinal]
            if self._span_has_complete_center(start, core_start - 1):
                break
            member_end = self._candidate_member_end(starts, ordinal, stop, end, walk_direction)
            zd, zg = self.core_by_start[core_start]
            if member_end >= core_start + 8:
                continue
            successor = self._first_strictly_separate_global(
                reverse_direction, member_end + 1, zd, zg,
            )
            if successor is None or successor > end - 3:
                return True
        return False

    def _candidate_member_end(
        self, starts: Sequence[int], ordinal: int, stop: int, end: int, walk_direction: str
    ) -> int:
        core_start = starts[ordinal]
        # A later external core can cap one of the first three pairs only
        # when its start is <= core_start + 8.  Its own three rows and leave
        # are all visible by +11.  Farther endpoints have identical facts.
        bounded_end = min(end, core_start + 11)
        key = (core_start, bounded_end)
        member_end = self._single_center_member_ends.get(key)
        zd, zg = self.core_by_start[core_start]
        if member_end is None:
            extension_limit = end - 1
            external_first = bisect.bisect_left(starts, core_start + 3,
                                               lo=ordinal + 1)
            external_stop = min(stop, bisect.bisect_right(
                starts, core_start + 8, lo=external_first))
            for later_ordinal in range(external_first, external_stop):
                later_start = starts[later_ordinal]
                first_row = self.rows[later_start]
                if (float(first_row["low"]) > zg
                        or float(first_row["high"]) < zd):
                    extension_limit = later_start - 1
                    break
            member_end = core_start + 2
            core_rows = self.rows[core_start:core_start + 3]
            member_dd = min(float(row["low"]) for row in core_rows)
            member_gg = max(float(row["high"]) for row in core_rows)
            for pair_start in range(core_start + 3, core_start + 9, 2):
                if pair_start + 1 >= end or pair_start + 1 > extension_limit:
                    break
                pair = fixed_core_pair_envelope(
                    self.rows[pair_start], self.rows[pair_start + 1],
                    zd=zd, zg=zg, member_dd=member_dd, member_gg=member_gg,
                    walk_direction=walk_direction,
                    allow_failed_breakout_return=self.allow_failed_breakout_return,
                )
                if pair is None:
                    break
                member_dd, member_gg = pair
                member_end = pair_start + 1
            self._single_center_member_ends[key] = member_end
        return member_end

    @staticmethod
    def _plain_role_row(row: dict) -> bool:
        # Check the keys before any lookups can collide with a custom key.
        if not all(type(k) is str for k in row):
            return False
        if not all(type(row.get(k)) is float and math.isfinite(row[k])
                   for k in ("p1", "p2", "low", "high")):
            return False
        declared = row.get("_v60_observation_explicit_source_fields")
        if declared is not None:
            if type(declared) is not list and type(declared) is not tuple:
                return False
            if not all(type(k) is str for k in declared):
                return False
        missing = row.get("_v65_failed_breakout_missing_source_fields")
        return (type(row.get("is_sure")) is bool
                and (missing is None or type(missing) is bool
                     or type(missing) is list or type(missing) is tuple))

    def _can_trace_role_chain(self) -> bool:
        if (fixed_core_pair_envelope is not _NATIVE_FEASIBILITY_PAIR_ENVELOPE
                or math.isfinite is not _NATIVE_FEASIBILITY_ISFINITE
                or type(self) is not V9NineRoleFeasibilityIndex):
            return False
        if self._reachable_source_safe is None:
            self._reachable_source_safe = self._single_center_source_safe and all(
                self._plain_role_row(row) for row in self.rows
            )
        return self._reachable_source_safe

    def _reachable_clean_role_chain(
        self, start: int, end: int, reverse: str, starts: Sequence[int], first: int, stop: int
    ) -> bool:
        from .search_runtime import current_search_runtime

        # The memo is private to this immutable source index. Keep modified
        # predicates and budgeted searches on the original evaluation path.
        if (
            not self._can_trace_role_chain()
            or current_search_runtime() is not None
            or any(
                name in self.__dict__
                or getattr(type(self), name) is not function
                or getattr(function, "__code__", None) is not code
                for name, function, code in _NATIVE_NINE_REACHABILITY_METHODS
            )
        ):
            return self._reachable_clean_role_chain_uncached(
                start, end, reverse, starts, first, stop,
            )
        from .nine_role_reachability import reachable_clean_role_chain

        return reachable_clean_role_chain(self, start, end, reverse, starts, first, stop)

    def _reachable_clean_role_chain_uncached(
        self, start: int, end: int, reverse: str, starts: Sequence[int], first: int, stop: int
    ) -> bool:
        """Evaluate the same role graph forward, starting only at legal entry cores.

        An edge always advances beyond the current core's members. A reachable
        terminal core succeeds exactly when its remaining leave is nine-clean.
        No selected roles or completion evidence are produced by this predicate.
        """
        pending = []
        seen = set()
        for ordinal in range(first, stop):
            if self._span_has_complete_center(start, starts[ordinal] - 1):
                break
            pending.append(ordinal)
            seen.add(ordinal)
        walk_direction = "down" if reverse == "up" else "up"
        while pending:
            ordinal = pending.pop()
            core_start = starts[ordinal]
            member_end = self._candidate_member_end(starts, ordinal, stop, end, walk_direction)
            if member_end >= core_start + 8:
                continue
            zd, zg = self.core_by_start[core_start]
            connector_start = member_end + 1
            successor = self._first_strictly_separate_global(reverse, connector_start, zd, zg)
            if successor is None or successor > end - 3:
                if not self._span_has_nine(connector_start, end):
                    return True
                continue
            first_option = bisect.bisect_left(starts, successor, ordinal + 1, stop)
            if first_option == stop or starts[first_option] != successor:
                raise RuntimeError("global successor core missing from local candidate window")
            for option in range(first_option, stop):
                option_start = starts[option]
                if (self._span_has_complete_center(connector_start, option_start - 1)
                        or self._span_has_nine(connector_start, option_start - 1)):
                    break
                option_zd, option_zg = self.core_by_start[option_start]
                if not self._strictly_separate(zd, zg, option_zd, option_zg):
                    continue
                if option not in seen:
                    seen.add(option)
                    pending.append(option)
        return False

    def has_nine_clean_role_interpretation(self, start: int, end: int) -> bool:
        """Return whether inclusive window ``start..end`` has a clean role chain."""
        if end - start + 1 < 9:
            return True
        walk_direction = str(self.rows[start].get("direction") or "").lower()
        reverse_direction = (
            "down" if walk_direction == "up" else "up" if walk_direction == "down" else ""
        )
        core_starts = self.core_starts_by_direction.get(reverse_direction, ())
        first = bisect.bisect_right(core_starts, start)
        stop = bisect.bisect_left(core_starts, end - 2, lo=first)
        if first == stop:
            return not self._span_has_nine(start, end)

        # A short suffix is already cheap to tabulate. Larger native windows
        # usually reach only a small subset of their possible core starts.
        if stop - first >= 16 and self._can_trace_role_chain():
            from .search_runtime import current_search_runtime
            if current_search_runtime() is None:
                return self._reachable_clean_role_chain(start, end, reverse_direction, core_starts, first, stop)

        # A core's suffix interpretation depends on the later cores and the
        # terminal leave, never on which prefix entered that core. Cache just
        # those booleans. Entry checks still use the caller's original start.
        key = (reverse_direction, end)
        previous = self._role_suffix_feasibility.get(key)
        if previous is not None and previous[0] <= first:
            cached_first, feasible = previous
        else:
            cached_first = first
            feasible = self._build_role_suffix_feasibility(
                core_starts[first:stop], reverse_direction, end
            )
            previous_size = len(previous[1]) if previous is not None else 0
            cache_bytes = self._role_suffix_feasibility_bytes - previous_size + len(feasible)
            if cache_bytes <= 32 * 1024 * 1024:
                self._role_suffix_feasibility[key] = (first, feasible)
                self._role_suffix_feasibility_bytes = cache_bytes

        for ordinal in range(first, stop):
            if self._span_has_complete_center(start, core_starts[ordinal] - 1):
                break
            if feasible[ordinal - cached_first]:
                return True
        return False

    def _build_role_suffix_feasibility(
        self, starts: Sequence[int], reverse_direction: str, end: int
    ) -> bytearray:
        candidates = [
            {"start": core_start, "zd": self.core_by_start[core_start][0],
             "zg": self.core_by_start[core_start][1]}
            for core_start in starts
        ]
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
            member_dd = min(float(row["low"]) for row in self.rows[core_start:core_start + 3])
            member_gg = max(float(row["high"]) for row in self.rows[core_start:core_start + 3])
            walk_direction = "down" if reverse_direction == "up" else "up"
            while pair_start + 1 < end and pair_start + 1 <= extension_limit:
                pair = fixed_core_pair_envelope(
                    self.rows[pair_start], self.rows[pair_start + 1],
                    zd=zd, zg=zg,
                    member_dd=member_dd, member_gg=member_gg,
                    walk_direction=walk_direction,
                    allow_failed_breakout_return=self.allow_failed_breakout_return,
                )
                if pair is None:
                    break
                member_dd, member_gg = pair
                extension_end = pair_start + 1
                if extension_end >= core_start + 8:
                    break
                pair_start += 2
            candidate["member_end"] = int(extension_end)
            candidate["nine_member"] = bool(extension_end >= core_start + 8)

        feasible = bytearray(len(candidates))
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

        return feasible


_NATIVE_NINE_REACHABILITY_METHODS = tuple(
    (name, function, getattr(function, "__code__", None))
    for name in (
        "_span_has_complete_center", "_span_has_nine", "_candidate_member_end",
        "_first_strictly_separate_global", "_strictly_separate",
    )
    for function in (getattr(V9NineRoleFeasibilityIndex, name),)
)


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
            member_dd = min(float(row["low"]) for row in rows[core_start:core_start + 3])
            member_gg = max(float(row["high"]) for row in rows[core_start:core_start + 3])
            walk_direction = "down" if directions[core_start] == "up" else "up"
            while pair_start + 1 < n - 1:
                pair = fixed_core_pair_envelope(
                    rows[pair_start], rows[pair_start + 1],
                    zd=zd, zg=zg,
                    member_dd=member_dd, member_gg=member_gg,
                    walk_direction=walk_direction,
                    allow_failed_breakout_return=geometry.allow_failed_breakout_return,
                )
                if pair is None:
                    break
                member_dd, member_gg = pair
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
            # No successor can raise the left member count. Keep this fact
            # available as a right member or a link from an eligible left.
            if left["count"] < 9:
                continue
            successor = left["successor"]
            while successor is not None:
                right = facts[successor]
                if (
                    left["count"] + right["count"] > 7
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


# These indexes exist only within one native solve. The candidate builder still
# owns the full-domain counts. The independent verifier creates its own views.
_TERMINAL_METHODS = tuple(
    (cls, name, fn, fn.__code__)
    for cls, names in (
        (V9OpenRolePrefixIndex, ("__init__", "witness", "_get_core_exts")),
        (V9NineRoleFeasibilityIndex, (
            "__init__", "has_nine_clean_role_interpretation",
            "_first_strictly_separate_global", "_build_role_suffix_feasibility",
        )),
        (V9UnabsorbableDdggIndex, ("__init__", "witness")),
    )
    for name in names
    for fn in (getattr(cls, name),)
)


def _local_terminal_supported(rows, context):
    # A non-alternating row anywhere disables the original DD/GG proof, even
    # if the particular suffix alternates. Never test just the query endpoints.
    if (type(rows) not in (list, tuple) or not 128 <= len(rows) <= 12288
            or fixed_core_pair_envelope is not _NATIVE_FEASIBILITY_PAIR_ENVELOPE
            or math.isfinite is not _NATIVE_FEASIBILITY_ISFINITE
            or type(context) is not L0ThirdBspContext
            or getattr(getattr(context, "_bsp_reads", None), "collector", None) is not None):
        return False
    from .search_runtime import current_search_runtime
    if current_search_runtime() is not None:
        return False
    if (V9OpenRolePrefixIndex is not _TERMINAL_METHODS[0][0]
            or V9NineRoleFeasibilityIndex is not _TERMINAL_METHODS[3][0]
            or V9UnabsorbableDdggIndex is not _TERMINAL_METHODS[-1][0]
            or any(getattr(cls, name, None) is not fn or fn.__code__ is not code
                   for cls, name, fn, code in _TERMINAL_METHODS)):
        return False
    prev = None
    for offset, row in enumerate(rows):
        if (type(row) is not dict or not V9NineRoleFeasibilityIndex._plain_role_row(row)
                or type(row.get("idx")) is not int or row.get("is_sure") is not True
                or (offset and row["idx"] != rows[offset-1]["idx"] + 1)
                or type(row.get("direction")) is not str
                or row["direction"] not in ("up", "down") or row["direction"] == prev
                or type(row.get("dir")) not in (str, type(None))
                or (row.get("dir") or row["direction"]).strip().lower() != row["direction"]):
            return False
        prev = row["direction"]
    return True


class _TerminalOpenRoles:
    """One bounded suffix or the original index, discarded with this solve."""

    def __init__(self, rows):
        self.rows = rows
        self.index = None
        self.base = len(rows) - 48

    def witness(self, start, end):
        # V33 compares earlier rows only within the current connector. All
        # reported source coordinates here are original segment identifiers.
        if self.base and (type(start) is not int or type(end) is not int
                          or not self.base <= start <= end < len(self.rows)):
            self.base = 0
            self.index = None
        if self.index is None:
            self.index = V9OpenRolePrefixIndex(
                self.rows[self.base:] if self.base else self.rows,
                preserve_non_extreme_front_members=True,
            )
        if not self.base:
            return self.index.witness(start, end)
        return self.index.witness(start - self.base, end - self.base)


class _TerminalConflictQueries:
    """Evaluate a closed proof locally. A cut through its members is a miss."""

    def __init__(self, rows):
        self.rows = rows
        self.full = None
        self.budget = len(rows) // 2

    @staticmethod
    def _index(rows):
        return V9UnabsorbableDdggIndex(
            V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=True)
        )

    def witness(self, start, end):
        if self.full is not None:
            return self.full.witness(start, end)
        n = len(self.rows)
        if type(start) is int and type(end) is int and 0 <= start <= end < n:
            # Enter, nine left members, three right members and a leave are
            # necessary even before applying the stricter separation test.
            if end - start + 1 < 14:
                return None
            stop = min(n, start + 64)
            if stop - start <= self.budget:
                self.budget -= stop - start
                local = self._index(self.rows[start:stop])
                hint = local.witnesses_by_start[0]
                # The right member ending at R is maximal only if the next
                # pair R+1,R+2 has actually failed, with R+3 still visible
                # for a leave. Without that extra room later rows can change
                # the winner. Every earlier/tied witness satisfies this same
                # test and has all of its successors in the probe as well.
                # A prefix miss alone can never rule out a later witness.
                if stop == n or (hint is not None
                                 and hint["required_end_offset"] + 2 < stop - start):
                    proof = local.witness(0, min(end, stop - 1) - start)
                    if proof is None:
                        return None
                    for k in ("left_member_offsets", "right_member_offsets"):
                        proof[k] = [i + start for i in proof[k]]
                    proof["required_end_offset"] += start
                    return proof
        # Same original domain and ordering as the eager path. Once a query
        # escapes the local proof, all further calls use this one full index.
        self.full = self._index(self.rows)
        return self.full.witness(start, end)


def stable_terminal_unabsorbable_ddgg_witness(
    rows: Sequence[Mapping[str, Any]],
    *,
    start_offset: int = 0,
    end_offset: int | None = None,
    witness_index: V9UnabsorbableDdggIndex | None = None,
    allow_failed_breakout_return: bool = False,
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
        index = V9UnabsorbableDdggIndex(V9NineRoleFeasibilityIndex(
            stable_rows,
            allow_failed_breakout_return=allow_failed_breakout_return,
        ))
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
    *,
    accepted_suffix: Mapping[int, Sequence[Mapping[str, Any]]] | None = None,
    rejected_suffix: Sequence[dict[str, Any]] = (),
) -> tuple[dict[int, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Well-founded legality: shorter A/B are resolved before a containing C.

    The new rule also applies to its own witnesses. A/B rejected by this rule
    cannot veto another candidate. No recursive calls, future bars, or length cap.
    The supplied base graph must be complete within the examined input domain.
    """
    accepted = {start: list(options) for start, options in (accepted_suffix or {}).items()}
    rejected = list(rejected_suffix)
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
    if accepted_suffix or rejected_suffix:
        # Preserve the original length-ordered insertion and witness order.
        accepted = dict(sorted(accepted.items(), key=lambda item: (item[1][0]["end_offset"] - item[0], item[0])))
        rejected.sort(key=lambda item: (item["range"][1] - item["range"][0], *item["range"]))
    return accepted, rejected


try:
    from ._candidate_binding import detached as _copy_native_graph
except (ImportError, OSError):
    _copy_native_graph = None


try:
    from ._candidate_binding import detached_product as _native_product_copy
except (ImportError, OSError):
    _native_product_copy = None


def _detach_prepared_product(payload):
    # Each proposal owns an isolated graph, including cross-view aliases.
    if _native_product_copy is not None:
        value = _native_product_copy(payload)
        if value is not None:
            return value
    return deepcopy(payload)


def _detached_candidate_graph(graph):
    """Preserve graph aliases within a copy, never share mutable branches."""
    if _copy_native_graph is not None and type(graph) is dict:
        owned = _copy_native_graph(graph)
        if owned is not None:
            return owned
    return deepcopy(graph)


def _apply_reverse_origin_gate_to_raw_candidates(
    rows: Sequence[Mapping[str, Any]],
    raw_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    raw_diagnostics: Mapping[str, Any],
    *, _owns_graph: bool = False,
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Materialize the ordinary complete-domain reverse gate from one raw graph.

    The ordinary gated and V27 raw builders historically returned independent
    nested graphs. Copy unless a detached byte snapshot already owns
    the second graph. Always separate diagnostics.
    """
    candidates, origin_rejections = _filter_reverse_origin_candidates(
        rows, raw_candidates if _owns_graph else _detached_candidate_graph(raw_candidates)
    )
    diagnostics = deepcopy(raw_diagnostics)
    rejection_counts = Counter(
        dict(raw_diagnostics.get("candidate_rejection_counts") or {})
    )
    rejection_counts[REVERSE_ORIGIN_FAILURE] += len(origin_rejections)
    if not rejection_counts[REVERSE_ORIGIN_FAILURE]:
        del rejection_counts[REVERSE_ORIGIN_FAILURE]
    diagnostics.update(
        reverse_origin_policy=REVERSE_ORIGIN_POLICY,
        reverse_origin_gate_applied=True,
        reverse_origin_rejected_candidate_count=len(origin_rejections),
        sample_reverse_origin_witnesses=origin_rejections[:64],
        legal_candidate_count=sum(len(options) for options in candidates.values()),
        candidate_rejection_counts=dict(rejection_counts),
        max_legal_walk_segments=max(
            (
                int(candidate["segment_count"])
                for options in candidates.values()
                for candidate in options
            ),
            default=0,
        ),
    )
    return candidates, diagnostics


def build_classifier_candidates(builder, rows, **kwargs):
    """Share raw/gated scans only inside one isolated native BSP prefix.

    The normal producer/audit scopes keep their existing cache contracts.  A
    prefix replay has no inherited optimizer or graph.  Within that one replay,
    however, its initial gated graph and later V27 raw graph scan precisely the
    same source.  Freeze the raw graph and apply the existing reverse gate to a
    detached copy; a relocated head or changed full BSP context has a new key.
    No cold/head/frontier flags or graph-reuse admission rules are widened.
    The V28 proof memo is newly created inside this native replay and contains
    only the original helper's deterministic writes for these bound sources;
    its warming is not another rule input.  No persisted or outer memo enters.
    """
    from .confirmed_reverse_bsp_boundary import (
        prefix_replay_graph_cache, prefix_replay_one_sided_endpoint_setting,
    )

    cache = prefix_replay_graph_cache()
    if cache is None:
        return _native_build_classifier_candidates(builder, rows, **kwargs)
    allowed = {
        "endpoint_policy", "third_bsp_context", "apply_third_bsp_gate",
        "_segment_by_idx", "_v28_proof_cache",
    }
    context = kwargs.get("third_bsp_context")
    proof = kwargs.get("_v28_proof_cache")
    by_idx = kwargs.get("_segment_by_idx")
    reverse_gate = kwargs.get("_apply_reverse_origin_gate", True)
    if not (
        builder is build_candidates
        and set(kwargs) in (allowed, allowed | {"_apply_reverse_origin_gate"})
        and kwargs.get("endpoint_policy") == "legacy_compatible"
        and kwargs.get("apply_third_bsp_gate") is True
        and type(reverse_gate) is bool
        and selected_l0_ruleset() == "ver9"
        and resolve_endpoint_rule_profile("legacy_compatible").allow_reverse_origin_gate
        and type(context) is L0ThirdBspContext
        and type(context.protect_origin_prefix) is bool
        and context._bsp_reads is None
        and type(proof) is _V28EndpointProofCache
        and proof.third_bsp_context is context
        and proof.segment_by_idx is by_idx
        and type(by_idx) is dict
        and type(rows) in (list, tuple)
    ):
        return _native_build_classifier_candidates(builder, rows, **kwargs)
    from .classifier_candidate_graph_cache import _plain_cache_identity

    identity = (
        "isolated_bsp_prefix_raw_graph_v1", RULE_VERSION,
        tuple(rule_configuration().items()),
        prefix_replay_one_sided_endpoint_setting(),
        rows, context.rows, context.protect_origin_prefix,
        by_idx, proof.source_signature,
    )
    if not _plain_cache_identity(identity):
        return _native_build_classifier_candidates(builder, rows, **kwargs)
    try:
        # Marshal v2 ignores reference sharing while retaining scalar/container
        # types and complete row content, including provenance and confirmation.
        key = hashlib.sha256(marshal.dumps(identity, 2)).digest()
    except (TypeError, ValueError, OverflowError, RecursionError):
        return _native_build_classifier_candidates(builder, rows, **kwargs)
    raw = cache.get(key)
    if raw is None:
        raw_kwargs = dict(kwargs, _apply_reverse_origin_gate=False)
        raw = _native_build_classifier_candidates(builder, rows, **raw_kwargs)
        cache.put(key, raw)
    if reverse_gate:
        return _apply_reverse_origin_gate_to_raw_candidates(rows, raw[0], raw[1])
    return raw


def _initial_raw_candidate_reuse_scope_allowed(
    *,
    emit_completion_frontier: bool,
    base_level: str,
    ruleset: str,
    endpoint_policy: str,
    reverse_origin_gate_allowed: bool,
    fixed_classification_head: bool,
    cache_active: bool,
    tail_scope: Mapping[str, Any] | None,
    experimental_window_active: bool = False,
) -> bool:
    normalized_level = str(base_level).upper()
    evidence = dict((tail_scope or {}).get("scope_evidence") or {})
    scope_status = str((tail_scope or {}).get("status") or "")
    cold_new_level = bool(
        scope_status == "new_level"
        and evidence.get("cold_full_initialization") is True
        and evidence.get("rule_change_rebaseline") is not True
    )
    experimental_rebaseline = bool(
        experimental_window_active
        # The initial raw graph is needed to resolve the current legal head.
        # A verified rebaseline enters this point as a new mutable level.
        and scope_status in {"new_level", "resolved"}
        and evidence.get("rule_change_rebaseline") is True
        and evidence.get("cold_full_initialization") is not True
    )
    experimental_l0_rebaseline = bool(
        normalized_level == "L0" and experimental_rebaseline
    )
    return bool(
        emit_completion_frontier
        and (
            normalized_level in {"L0", "L1", "L2", "L3"}
            or experimental_l0_rebaseline
        )
        and ruleset == "ver9"
        and endpoint_policy == "legacy_compatible"
        and reverse_origin_gate_allowed
        and not fixed_classification_head
        and cache_active
        and tail_scope is not None
        and (cold_new_level or experimental_rebaseline)
        and unpartitioned_full_history_scope(evidence)
        and not (tail_scope.get("fixed_prefix_edges") or [])
        and not (tail_scope.get("fixed_historical_prefix_units") or [])
        and not (tail_scope.get("retained_source_edges") or [])
        and not (tail_scope.get("errors") or [])
    )


def _python_shifted_raw_candidates(
    raw_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    offset: int,
) -> dict[int, list[dict[str, Any]]]:
    if offset <= 0:
        return _detached_candidate_graph(dict(raw_candidates))
    from .l1_raw_suffix import _rebind

    shifted: dict[int, list[dict[str, Any]]] = {}
    for start, options in raw_candidates.items():
        s = int(start)
        if s < offset or not options:
            continue
        shifted[s - offset] = [
            _rebind(dict(c), -offset, 0) for c in options
        ]
    return shifted


def _slice_shifted_raw_candidates(
    raw_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    offset: int,
) -> dict[int, list[dict[str, Any]]]:
    from .l1_raw_suffix import moved_raw_graph

    owned = moved_raw_graph(raw_candidates, offset)
    if owned is not None:
        return owned
    return _python_shifted_raw_candidates(raw_candidates, offset)


_STANDARD_SLICE = (_slice_shifted_raw_candidates, _slice_shifted_raw_candidates.__code__)


def _relocated_reverse_candidates(rows, raw, diagnostics, offset):
    # The moved graph owns every mutable object. It can go straight to the
    # original length-ordered reverse gate. Keep the diagnostics independent.
    # If independence cannot be proved, use the old slice AND deep copy.
    from .l1_raw_suffix import moved_raw_graph

    if (_slice_shifted_raw_candidates is _STANDARD_SLICE[0]
            and _slice_shifted_raw_candidates.__code__ is _STANDARD_SLICE[1]):
        owned = moved_raw_graph(raw, offset)
        if owned is not None:
            return _apply_reverse_origin_gate_to_raw_candidates(
                rows, owned, diagnostics, _owns_graph=True,
            )
        shifted = _python_shifted_raw_candidates(raw, offset)
    else:
        shifted = _slice_shifted_raw_candidates(raw, offset)
    return _apply_reverse_origin_gate_to_raw_candidates(rows, shifted, diagnostics)


def _same_initial_raw_candidate_domain(
    domain: Sequence[Mapping[str, Any]],
    initial_domain: Sequence[Mapping[str, Any]] | None,
    initial_indices: tuple[int, ...],
    *,
    completion_graph_cache_allowed: bool,
    raw_candidates_available: bool,
    cold_short_activated: bool,
    relocation_count: int,
    first_start: int,
) -> bool:
    _ = relocation_count
    return bool(
        completion_graph_cache_allowed
        and raw_candidates_available
        and initial_domain is not None
        and 0 <= first_start <= len(initial_indices)
        and tuple(int(row["idx"]) for row in domain) == initial_indices[first_start:]
        and not cold_short_activated
    )


def _private_completion_reuse_payload(value: Any) -> bytes:
    """Freeze one call-local value without retaining its mutable references."""
    return marshal.dumps(marshal.loads(marshal.dumps(value, 4)), 4)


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


_PLAIN_PRIMITIVE_NUMERIC_TYPES = (int, float)


def _plain_row_primitive_vectors(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[list[float], list[float], list[float], list[float], list[float], list[float]] | None:
    """Prepare finite builtin row scalars without changing general Mapping semantics."""
    if type(rows) not in (list, tuple):
        return None
    lows: list[float] = []
    highs: list[float] = []
    p1s: list[float] = []
    p2s: list[float] = []
    endpoint_lows: list[float] = []
    endpoint_highs: list[float] = []
    for row in rows:
        if type(row) is not dict:
            return None
        converted: list[float] = []
        for key in ("low", "high", "p1", "p2"):
            if key not in row:
                return None
            value = row[key]
            if type(value) not in _PLAIN_PRIMITIVE_NUMERIC_TYPES:
                return None
            try:
                scalar = float(value)
            except (OverflowError, TypeError, ValueError):
                return None
            if not math.isfinite(scalar):
                return None
            converted.append(scalar)
        low, high, p1, p2 = converted
        lows.append(low)
        highs.append(high)
        p1s.append(p1)
        p2s.append(p2)
        endpoint_lows.append(min(p1, p2))
        endpoint_highs.append(max(p1, p2))
    return lows, highs, p1s, p2s, endpoint_lows, endpoint_highs


def _plain_candidate_scan_index(rows, indices, by_idx, primitive_vectors):
    """Index only the exact finite builtin rows read by the general helper."""
    if primitive_vectors is None or type(by_idx) is not dict:
        return None
    for row, index in zip(rows, indices):
        if (type(row.get("idx")) is not int
                or by_idx.get(index) is not row
                or type(row.get("dir")) not in (str, type(None))):
            return None
    from .l0_movement_classifier import _SimpleWalkCandidateIndex
    return _SimpleWalkCandidateIndex(rows, indices, by_idx, primitive_vectors)


class _SingleCenterSourceContractIndex:
    """Exact interval predicates for one immutable build_candidates call."""
    __slots__ = ("rows", "prefixes")

    def __init__(self, rows, primitive_vectors):
        from .fixed_core_member_continuity import bridge_source_fields_were_explicit
        self.rows = rows
        self.prefixes = [[0] for _ in range(5)]
        p1s, p2s = primitive_vectors[2:4]
        for position, row in enumerate(rows):
            checks = (
                bridge_source_fields_were_explicit(row),
                row.get("is_sure") is True,
                type(row.get("t1")) is str and bool(row["t1"])
                and type(row.get("t2")) is str and bool(row["t2"])
                and row["t1"] <= row["t2"],
                position == 0 or row["idx"] == rows[position - 1]["idx"] + 1,
                position == 0 or abs(p2s[position - 1] - p1s[position]) <= EPSILON,
            )
            for prefix, passed in zip(self.prefixes, checks):
                prefix.append(prefix[-1] + int(not passed))

    def range_flags(self, start, end):
        explicit, confirmed, times, indices, prices = self.prefixes
        stop = end + 1
        return (
            explicit[stop] == explicit[start],
            confirmed[stop] == confirmed[start],
            times[stop] == times[start],
            True,  # Factory proved exact builtin integer indices.
            indices[stop] == indices[start + 1],
            True,  # The primitive vectors prove all four finite numeric prices.
            prices[stop] == prices[start + 1],
        )


def _plain_one_sided_source_contract_index(rows, primitive_vectors):
    if primitive_vectors is None:
        return None
    for row in rows:
        if (type(row.get("idx")) is not int
                or type(row.get("dir")) not in (str, type(None))):
            return None
        declared = row.get("_v60_observation_explicit_source_fields")
        if declared is not None and (
            type(declared) not in (str, list, tuple, set, frozenset)
            or any(type(value) is not str for value in declared)
        ):
            return None
        missing = row.get("_v65_failed_breakout_missing_source_fields")
        if type(missing) not in (type(None), bool, int, float, str,
                                 list, tuple, set, frozenset, dict):
            return None
    return _SingleCenterSourceContractIndex(rows, primitive_vectors)


def _plain_one_sided_owner_extremes(rows, primitive_vectors):
    """Compute the V69 physical extreme owner of each source atom once."""
    if primitive_vectors is None or any(
        type(row.get(key)) not in (str, type(None))
        for row in rows for key in ("direction", "dir")
    ):
        return None
    lows, highs, p1s, p2s, endpoint_lows, endpoint_highs = primitive_vectors
    owner_highs, owner_lows = [], []
    for offset, row in enumerate(rows):
        direction = str(row.get("direction") or row.get("dir") or "").lower()
        high, low, p2 = highs[offset], lows[offset], p2s[offset]
        owner_highs.append(high if (
            direction == "up" and abs(p2 - high) <= EPSILON
            or high > endpoint_highs[offset] + EPSILON
        ) else float("-inf"))
        owner_lows.append(low if (
            direction == "down" and abs(p2 - low) <= EPSILON
            or low < endpoint_lows[offset] - EPSILON
        ) else float("inf"))
    return owner_highs, owner_lows


def _next_strict_lower_indices(values: list[float]) -> list[int]:
    sentinel = len(values)
    result = [sentinel] * sentinel
    stack: list[int] = []
    for position, value in enumerate(values):
        while stack and value < values[stack[-1]]:
            result[stack.pop()] = position
        stack.append(position)
    return result


def _next_strict_greater_indices(values: list[float]) -> list[int]:
    sentinel = len(values)
    result = [sentinel] * sentinel
    stack: list[int] = []
    for position, value in enumerate(values):
        while stack and value > values[stack[-1]]:
            result[stack.pop()] = position
        stack.append(position)
    return result


def _primitive_next_extreme_indices(
    lows: list[float],
    highs: list[float],
    endpoint_lows: list[float],
    endpoint_highs: list[float],
) -> tuple[list[int], list[int], list[int], list[int]]:
    return (
        _next_strict_lower_indices(lows),
        _next_strict_greater_indices(highs),
        _next_strict_lower_indices(endpoint_lows),
        _next_strict_greater_indices(endpoint_highs),
    )


# Native summaries are optional. A missing binary, custom data, a budgeted
# search or a checkpointing pass always uses the original endpoint iterator.
try:
    from ._candidate_binding import endpoint_index as _endpoint_index, plain as _endpoint_plain
except (ImportError, OSError):
    _endpoint_index = _endpoint_plain = None

from . import nine_role_reachability as _role_graph

_CLOSED_GRAPH_METHODS = _NATIVE_NINE_REACHABILITY_METHODS + tuple(
    (name, fn, fn.__code__)
    for name in ("_can_trace_role_chain", "_plain_role_row",
                 "has_nine_clean_role_interpretation", "_reachable_clean_role_chain")
    for fn in (getattr(V9NineRoleFeasibilityIndex, name),)
)
_CLOSED_GRAPH_FUNCTIONS = tuple(
    (owner, name, fn, fn.__code__)
    for owner, name in (
        (_role_graph, "reachable_clean_role_chain"),
        (_role_graph, "closed_negative_prefix"),
        (V9UnabsorbableDdggIndex, "witness"),
    )
    for fn in (getattr(owner, name),)
)


def _closed_graph_available(geometry, ddgg):
    return (
        type(geometry) is V9NineRoleFeasibilityIndex
        and type(ddgg) is V9UnabsorbableDdggIndex
        and ddgg.geometry is geometry and "witness" not in ddgg.__dict__
        and all(name not in geometry.__dict__ and getattr(type(geometry), name) is fn
                and getattr(fn, "__code__", None) is code
                for name, fn, code in _CLOSED_GRAPH_METHODS)
        and all(getattr(owner, name) is fn and getattr(fn, "__code__", None) is code
                for owner, name, fn, code in _CLOSED_GRAPH_FUNCTIONS)
        and geometry._can_trace_role_chain()
    )


_ENDPOINT_SCAN_BLOCK_SIZE = 32


@dataclass(slots=True)
class _EndpointScanBlock:
    lowest_endpoint: float
    highest_endpoint: float
    highest_owner: float
    lowest_owner: float
    parity_prices: tuple[list[float], list[float]]
    parity_extremes: tuple[tuple[float, float], tuple[float, float]]

    def rejected_count(
        self, parity: int, up: bool, first_p1: float, first_low: float,
        first_high: float, endpoint_low: float, endpoint_high: float,
    ) -> int | None:
        low, high = self.parity_extremes[parity]
        if (high - first_p1 if up else -(low - first_p1)) <= EPSILON:
            return 0
        if (abs(first_p1 - (endpoint_low if up else endpoint_high)) <= EPSILON
                or (abs(first_low - endpoint_low) <= EPSILON
                    and abs(first_high - endpoint_high) <= EPSILON)):
            return None
        # All endpoint extrema stay fixed across this block. If even its
        # outermost endpoint falls short, neither a strict terminal nor a
        # candle spanning the full range can occur.
        if (abs(self.highest_endpoint - endpoint_high) if up
                else abs(self.lowest_endpoint - endpoint_low)) <= EPSILON:
            return None
        prices = self.parity_prices[parity]
        if up:
            return len(prices) - bisect.bisect_right(prices, EPSILON, key=lambda p: p - first_p1)
        return bisect.bisect_left(prices, -EPSILON, key=lambda p: p - first_p1)


def _endpoint_scan_blocks(primitive_vectors, owner_vectors) -> list[_EndpointScanBlock]:
    _, _, _, p2s, lows, highs = primitive_vectors
    owner_highs, owner_lows = owner_vectors
    size = _ENDPOINT_SCAN_BLOCK_SIZE
    blocks = []
    for start in range(0, len(p2s) - size + 1, size):
        end = start + size
        even, odd = p2s[start:end:2], p2s[start + 1:end:2]
        blocks.append(_EndpointScanBlock(
            min(lows[start:end]), max(highs[start:end]),
            max(owner_highs[start:end]), min(owner_lows[start:end]),
            (sorted(even), sorted(odd)), ((min(even), max(even)), (min(odd), max(odd))),
        ))
    return blocks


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
    allow_single_center_one_sided_directional_endpoint: bool | None = None,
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
    current_one_sided_endpoint_enabled = bool(
        endpoint_policy == "legacy_compatible"
        and RULE_VERSION in SINGLE_CENTER_DIRECTIONAL_RULE_VERSIONS
    )
    if allow_single_center_one_sided_directional_endpoint is None:
        from .confirmed_reverse_bsp_boundary import (
            prefix_replay_one_sided_endpoint_setting,
        )

        prefix_replay_setting = prefix_replay_one_sided_endpoint_setting()
        if prefix_replay_setting is not None:
            allow_single_center_one_sided_directional_endpoint = bool(
                prefix_replay_setting
            )
    one_sided_endpoint_enabled = (
        current_one_sided_endpoint_enabled
        if allow_single_center_one_sided_directional_endpoint is None
        else bool(allow_single_center_one_sided_directional_endpoint)
        and endpoint_policy == "legacy_compatible"
    )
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
    from .l1_raw_suffix import RawStart, open_raw_suffix_scan

    raw_scan = (
        open_raw_suffix_scan(
            rows, by_idx, bsp_context, endpoint_policy=endpoint_policy,
            use_nine_shortcut=use_nine_shortcut, apply_third_bsp_gate=apply_third_bsp_gate,
            apply_reverse_origin_gate=_apply_reverse_origin_gate,
            has_explicit_bounds=_start_offsets is not None or _end_limits is not None,
        )
        if (
            allow_single_center_one_sided_directional_endpoint is None
            or one_sided_endpoint_enabled == current_one_sided_endpoint_enabled
        )
        else None
    )

    # The historical one-witness index is unsound under V4 role reallocation.
    # The replacement proves that *all* selected-role interpretations fail the
    # nine-member rule.  The False mode intentionally bypasses it so bounded
    # equivalence tests compare against the complete V2 parser.
    nine_role_feasibility = (
        V9NineRoleFeasibilityIndex(
            rows,
            allow_failed_breakout_return=(
                rule_profile.preserve_non_extreme_front_members
            ),
        ) if use_nine_shortcut else None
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
    all_reject, all_guard_witnesses, all_ddgg_witnesses = reject, guard_witnesses, ddgg_witnesses
    primitive_vectors = _plain_row_primitive_vectors(rows)
    simple_candidate_index = _plain_candidate_scan_index(
        rows, indices, by_idx, primitive_vectors,
    )
    one_sided_owner_vectors = (
        _plain_one_sided_owner_extremes(rows, primitive_vectors)
        if one_sided_endpoint_enabled else None
    )
    one_sided_source_index = (
        _plain_one_sided_source_contract_index(rows, primitive_vectors)
        if one_sided_endpoint_enabled else None
    )
    next_extreme_indices = None
    if primitive_vectors is not None:
        (
            primitive_lows,
            primitive_highs,
            primitive_p1s,
            primitive_p2s,
            primitive_endpoint_lows,
            primitive_endpoint_highs,
        ) = primitive_vectors
        if (
            n <= 65_536
            and (n >= 128 or (raw_scan is not None and raw_scan.prefix_plan is not None))
            and rule_profile.use_legacy_endpoint_rules
            and not rule_profile.require_strict_endpoints
            and _start_offsets is None
            and _end_limits is None
        ):
            next_extreme_indices = _primitive_next_extreme_indices(
                primitive_lows,
                primitive_highs,
                primitive_endpoint_lows,
                primitive_endpoint_highs,
            )
    prefix_plan = (
        raw_scan.prefix_plan if raw_scan is not None and next_extreme_indices is not None else None
    )
    from .seeded_candidate_rebuild import incremental_raw_target, require_checkpoint

    if incremental_raw_target(rows):
        right_proved = raw_scan is not None and any(
            raw_scan.lookup(start, count=False) is not None
            for start in range(raw_scan.reuse_from, n - 2)
        )
        left_proved = not right_proved and prefix_plan is not None and any(
            prefix_plan.resume(start, ddgg_rejection, count=False) is not None
            for start in range(max(0, prefix_plan.unchanged - prefix_plan.stride + 1))
        )
        require_checkpoint("raw_graphs_resumed", right_proved or left_proved)
        if left_proved:
            raw_scan.bank.counts["raw_prefix_only_updates"] += 1
    from .confirmed_reverse_bsp_boundary import prefix_replay_runtime
    from .search_runtime import current_search_runtime

    replay_runtime = prefix_replay_runtime()
    scan_blocks = (
        _endpoint_scan_blocks(primitive_vectors, one_sided_owner_vectors)
        if next_extreme_indices is not None and one_sided_owner_vectors is not None
        and n >= 256 and endpoint_policy == "legacy_compatible" and replay_runtime is None
        and current_search_runtime() is None
        else None
    )
    ranges = None
    if (scan_blocks and raw_scan is None and prefix_plan is None and 256 <= n <= 16384
            and _endpoint_index is not None and _endpoint_plain(rows)
            and all(type(r.get("direction")) is str for r in rows)):
        ranges = _endpoint_index([*primitive_vectors, *one_sided_owner_vectors], EPSILON)
    prove_closed = ranges is not None and _closed_graph_available(nine_role_feasibility, ddgg_rejection)
    starts_to_visit = range(n) if _start_offsets is None else _start_offsets
    for start in starts_to_visit:
        if replay_runtime is not None:
            replay_runtime.check("reverse_bsp_prefix_candidates")
        if raw_scan is not None:
            prior = raw_scan.lookup(start)
            if prior is not None:
                raw_scan.bank.counts["raw_suffix_ends_reused"] += n - start
                if prior.candidates:
                    candidates[start] = prior.candidates
                considered += prior.considered
                all_reject.update(prior.rejected)
                all_guard_witnesses.extend(prior.guard_witnesses[:32 - len(all_guard_witnesses)])
                all_ddgg_witnesses.extend(prior.ddgg_witnesses[:32 - len(all_ddgg_witnesses)])
                if ddgg_rejection is not None:
                    ddgg_rejection.proof_count += prior.ddgg_proof_count
                raw_scan.save(prior)
                continue
            start_considered = considered
            start_ddgg_proofs = ddgg_rejection.proof_count if ddgg_rejection is not None else 0
            reject, guard_witnesses, ddgg_witnesses = Counter(), [], []
        first = rows[start]
        up = first["direction"] == "up"
        if primitive_vectors is None:
            low, high = float(first["low"]), float(first["high"])
            # Endpoint geometry is separate from the structural/source envelopes.
            first_low = min(float(first["p1"]), float(first["p2"]))
            first_high = max(float(first["p1"]), float(first["p2"]))
        else:
            low, high = primitive_lows[start], primitive_highs[start]
            first_p1 = primitive_p1s[start]
            first_low = primitive_endpoint_lows[start]
            first_high = primitive_endpoint_highs[start]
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
        end_start = start
        low_origin = high_origin = endpoint_low_origin = endpoint_high_origin = start
        checkpoint = prefix_plan.resume(start, ddgg_rejection) if prefix_plan is not None else None
        if checkpoint is not None:
            end_start = checkpoint.stop
            low, high, endpoint_low, endpoint_high, relative_low, relative_high, post3_low, post3_high = checkpoint.extrema
            low_origin, high_origin, endpoint_low_origin, endpoint_high_origin = checkpoint.extrema_origins
            prefix3_low, prefix3_high, base3_old_rules_ok = checkpoint.first_three
            restored = RawStart.load(checkpoint.raw_start)
            if restored.candidates:
                candidates[start] = restored.candidates
            considered += restored.considered
            reject.update(restored.rejected)
            guard_witnesses.extend(restored.guard_witnesses)
            ddgg_witnesses.extend(restored.ddgg_witnesses)
            if ddgg_rejection is not None:
                ddgg_rejection.proof_count += restored.ddgg_proof_count
        # Cheap, lossless V69 prefilter state.  Keep the best physical extreme
        # actually created by a non-entry source: either its directional p2 or
        # a wick strictly beyond both endpoints.  Rebuild once on a resumed
        # prefix instead of trusting the first equal-price low/high origin.
        one_sided_owner_high = float("-inf")
        one_sided_owner_low = float("inf")
        if (one_sided_owner_vectors is not None and end_start > start + 1):
            owner_highs, owner_lows = one_sided_owner_vectors
            for owner_offset in range(start + 1, end_start):
                if owner_highs[owner_offset] > one_sided_owner_high:
                    one_sided_owner_high = owner_highs[owner_offset]
                if owner_lows[owner_offset] < one_sided_owner_low:
                    one_sided_owner_low = owner_lows[owner_offset]
        elif one_sided_endpoint_enabled and end_start > start + 1:
            for owner_row in rows[start + 1 : end_start]:
                owner_p1 = float(owner_row["p1"])
                owner_p2 = float(owner_row["p2"])
                owner_high = float(owner_row["high"])
                owner_low = float(owner_row["low"])
                owner_direction = str(
                    owner_row.get("direction") or owner_row.get("dir") or ""
                ).lower()
                if (
                    owner_direction == "up"
                    and abs(owner_p2 - owner_high) <= EPSILON
                    or owner_high > max(owner_p1, owner_p2) + EPSILON
                ):
                    one_sided_owner_high = max(
                        one_sided_owner_high, owner_high
                    )
                if (
                    owner_direction == "down"
                    and abs(owner_p2 - owner_low) <= EPSILON
                    or owner_low < min(owner_p1, owner_p2) - EPSILON
                ):
                    one_sided_owner_low = min(
                        one_sided_owner_low, owner_low
                    )
        if next_extreme_indices is not None:
            next_low = next_extreme_indices[0][low_origin]
            next_high = next_extreme_indices[1][high_origin]
            next_endpoint_low = next_extreme_indices[2][endpoint_low_origin]
            next_endpoint_high = next_extreme_indices[3][endpoint_high_origin]
            next_change = min(
                next_low,
                next_high,
                next_endpoint_low,
                next_endpoint_high,
            )
        if raw_scan is not None:
            raw_scan.bank.counts["raw_ends_evaluated"] += end_stop - end_start
        rolling_prefix = bool(prefix_plan is not None and prefix_plan.rolling)
        capture_prefix = bool(prefix_plan is not None and prefix_plan.capture and not rolling_prefix
                              and start + prefix_plan.stride < end_stop)
        next_checkpoint = start + prefix_plan.stride if capture_prefix else -1
        with (raw_scan.index.capture() if capture_prefix or rolling_prefix else nullcontext()) as prefix_reads:
            if rolling_prefix and checkpoint is not None:
                raw_scan.index.include_matched_proof(checkpoint.reads, raw_scan.first_idx + start)
            size = _ENDPOINT_SCAN_BLOCK_SIZE
            first_block_offset = max(end_start, start + 5)
            next_block = ((first_block_offset + size - 1) // size) * size if scan_blocks else -1
            # The index returns the third point unconditionally, then only
            # possible terminals, in their original order. It accounts for all
            # skipped prices and reports favourable rejects *before* each
            # retained point so the diagnostic order is unchanged.
            # Never cross starts, owned source arrays, audit lanes or calls.
            # No decision from an extended window can flow back to a prefix.
            fixed_ddgg = None
            closed_roles = False
            next_probe = start + 18
            sparse = ranges.scan(start, up) if ranges is not None else None
            if sparse is None:
                end_offsets = iter(range(end_start, end_stop))
            else:
                next_block = next_change = -1
                end_offsets = iter(sparse[0])
            for end in end_offsets:
                if sparse is not None:
                    (end, skipped_rejects, low, high, endpoint_low, endpoint_high,
                     relative_low, relative_high, post3_low, post3_high,
                     one_sided_owner_high, one_sided_owner_low) = end
                    if skipped_rejects:
                        reject["long_walk_endpoint_extreme_violation"] += skipped_rejects
                    if end == end_stop:
                        break
                if end == next_block:
                    next_block += size
                    # Preserve every original checkpoint and extrema transition.
                    if (next_block <= end_stop and next_change >= next_block
                            and not end <= next_checkpoint < next_block):
                        block = scan_blocks[end // size]
                        rejected = block.rejected_count(
                            start & 1, up, first_p1, first_low, first_high, endpoint_low, endpoint_high,
                        )
                        if rejected is not None:
                            if rejected:
                                reject["long_walk_endpoint_extreme_violation"] += rejected
                            block_low, block_high = block.parity_extremes[start & 1]
                            relative_low = min(relative_low, block_low)
                            relative_high = max(relative_high, block_high)
                            post3_low = min(post3_low, block_low)
                            post3_high = max(post3_high, block_high)
                            one_sided_owner_high = max(one_sided_owner_high, block.highest_owner)
                            one_sided_owner_low = min(one_sided_owner_low, block.lowest_owner)
                            # The for loop has already consumed the first offset.
                            next(itertools.islice(end_offsets, size - 2, None), None)
                            continue
                if end == next_checkpoint:
                    checkpoint_saved = prefix_plan.checkpoint(
                        start, end,
                        (low, high, endpoint_low, endpoint_high, relative_low, relative_high, post3_low, post3_high),
                        (low_origin, high_origin, endpoint_low_origin, endpoint_high_origin),
                        (prefix3_low, prefix3_high, base3_old_rules_ok),
                        RawStart(
                            candidates.get(start, []), considered - start_considered,
                            dict(reject), guard_witnesses, ddgg_witnesses,
                            (ddgg_rejection.proof_count - start_ddgg_proofs) if ddgg_rejection is not None else 0,
                        ),
                        prefix_reads,
                        ddgg_rejection,
                    )
                    next_checkpoint = end + prefix_plan.stride if checkpoint_saved else -1
                last = rows[end]
                if primitive_vectors is None:
                    last_full_low = float(last["low"])
                    last_full_high = float(last["high"])
                    if last_full_low < low:
                        low = last_full_low
                        low_origin = end
                    if last_full_high > high:
                        high = last_full_high
                        high_origin = end
                    length = end - start + 1
                    last_low = min(float(last["p1"]), float(last["p2"]))
                    last_high = max(float(last["p1"]), float(last["p2"]))
                elif next_extreme_indices is not None:
                    length = end - start + 1
                    last_low = primitive_endpoint_lows[end]
                    last_high = primitive_endpoint_highs[end]
                    if end == next_change:
                        if end == next_low:
                            low = primitive_lows[end]
                            low_origin = end
                            next_low = next_extreme_indices[0][end]
                        if end == next_high:
                            high = primitive_highs[end]
                            high_origin = end
                            next_high = next_extreme_indices[1][end]
                        if end == next_endpoint_low:
                            endpoint_low = primitive_endpoint_lows[end]
                            endpoint_low_origin = end
                            next_endpoint_low = next_extreme_indices[2][end]
                        if end == next_endpoint_high:
                            endpoint_high = primitive_endpoint_highs[end]
                            endpoint_high_origin = end
                            next_endpoint_high = next_extreme_indices[3][end]
                        next_change = min(
                            next_low,
                            next_high,
                            next_endpoint_low,
                            next_endpoint_high,
                        )
                else:
                    if primitive_lows[end] < low:
                        low = primitive_lows[end]
                        low_origin = end
                    if primitive_highs[end] > high:
                        high = primitive_highs[end]
                        high_origin = end
                    length = end - start + 1
                    last_low = primitive_endpoint_lows[end]
                    last_high = primitive_endpoint_highs[end]
                if next_extreme_indices is None:
                    if last_low < endpoint_low:
                        endpoint_low = last_low
                        endpoint_low_origin = end
                    if last_high > endpoint_high:
                        endpoint_high = last_high
                        endpoint_high_origin = end
                if one_sided_owner_vectors is not None and end > start:
                    if one_sided_owner_vectors[0][end] > one_sided_owner_high:
                        one_sided_owner_high = one_sided_owner_vectors[0][end]
                    if one_sided_owner_vectors[1][end] < one_sided_owner_low:
                        one_sided_owner_low = one_sided_owner_vectors[1][end]
                elif one_sided_endpoint_enabled and end > start:
                    owner_p1 = (
                        float(last["p1"])
                        if primitive_vectors is None else primitive_p1s[end]
                    )
                    owner_p2 = (
                        float(last["p2"])
                        if primitive_vectors is None else primitive_p2s[end]
                    )
                    owner_high = (
                        float(last["high"])
                        if primitive_vectors is None else primitive_highs[end]
                    )
                    owner_low = (
                        float(last["low"])
                        if primitive_vectors is None else primitive_lows[end]
                    )
                    owner_direction = str(
                        last.get("direction") or last.get("dir") or ""
                    ).lower()
                    if (
                        owner_direction == "up"
                        and abs(owner_p2 - owner_high) <= EPSILON
                        or owner_high > max(owner_p1, owner_p2) + EPSILON
                    ):
                        one_sided_owner_high = max(
                            one_sided_owner_high, owner_high
                        )
                    if (
                        owner_direction == "down"
                        and abs(owner_p2 - owner_low) <= EPSILON
                        or owner_low < min(owner_p1, owner_p2) - EPSILON
                    ):
                        one_sided_owner_low = min(
                            one_sided_owner_low, owner_low
                        )
                if length == 3:
                    prefix3_low = endpoint_low
                    prefix3_high = endpoint_high
                if primitive_vectors is None:
                    bad_start = low < float(first["p1"]) - EPSILON if up else high > float(first["p1"]) + EPSILON
                else:
                    bad_start = low < first_p1 - EPSILON if up else high > first_p1 + EPSILON
                # Strict mode can stop once the start ceases to be the directional
                # extreme: extending the same candidate can never restore it.
                # The default profile preserves soft three-segment candidates.
                # Longer default candidates have their own full-range endpoint
                # gate below. Explicit strict mode keeps its original semantics.
                if bad_start and rule_profile.require_strict_endpoints:
                    break
                if length < 3 or length % 2 == 0:
                    continue
                if primitive_vectors is None:
                    relative_low = min(relative_low, float(last["p2"]))
                    relative_high = max(relative_high, float(last["p2"]))
                    if length >= 5:
                        post3_low = min(post3_low, float(last["p2"]))
                        post3_high = max(post3_high, float(last["p2"]))
                else:
                    last_p2 = primitive_p2s[end]
                    relative_low = min(relative_low, last_p2)
                    relative_high = max(relative_high, last_p2)
                    if length >= 5:
                        post3_low = min(post3_low, last_p2)
                        post3_high = max(post3_high, last_p2)
                favorable = (
                    float(last["p2"]) - float(first["p1"])
                    if primitive_vectors is None
                    else last_p2 - first_p1
                )
                favorable = favorable if up else -favorable
                if favorable <= EPSILON:
                    continue
                strict_end = (
                    abs(float(last["p2"]) - (high if up else low)) <= EPSILON
                    if primitive_vectors is None
                    else abs(last_p2 - (high if up else low)) <= EPSILON
                )
                strict_start = not bad_start
                first_spans_full_range = False
                last_spans_full_range = False
                if rule_profile.use_legacy_endpoint_rules and length >= 5:
                    if primitive_vectors is None:
                        strict_start = abs(float(first["p1"]) - (endpoint_low if up else endpoint_high)) <= EPSILON
                        strict_end = abs(float(last["p2"]) - (endpoint_high if up else endpoint_low)) <= EPSILON
                    else:
                        strict_start = abs(first_p1 - (endpoint_low if up else endpoint_high)) <= EPSILON
                        strict_end = abs(last_p2 - (endpoint_high if up else endpoint_low)) <= EPSILON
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
                # A prefix-three exception requires the terminal price to equal
                # the endpoint extreme. A one-sided exception needs at least
                # one strict endpoint. Earlier running extrema are already up to date.
                if (primitive_vectors is not None and rule_profile.use_legacy_endpoint_rules
                        and length >= 5 and not ordinary_endpoint_ok
                        and not strict_start and not strict_end):
                    reject["long_walk_endpoint_extreme_violation"] += 1
                    continue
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
                    and (
                        (prefix3_low < float(first["p1"]) if up
                         else prefix3_high > float(first["p1"]))
                        if primitive_vectors is None
                        else (prefix3_low < first_p1 if up
                              else prefix3_high > first_p1)
                    )
                    and (prefix3_low == endpoint_low if up
                         else prefix3_high == endpoint_high)
                    and (
                        (float(last["p2"]) == endpoint_high if up
                         else float(last["p2"]) == endpoint_low)
                        if primitive_vectors is None
                        else (last_p2 == endpoint_high if up
                              else last_p2 == endpoint_low)
                    )
                )
                prefix3_facts = (
                    _prefix3_origin_extension_facts(
                        rows,
                        start,
                        end,
                        base3_old_rules_ok=base3_old_rules_ok,
                    )
                    if prefix3_extension_possible
                    else None
                )
                prefix3_extension_ok = bool(
                    prefix3_extension_possible
                    and prefix3_facts["passed"]  # type: ignore[index]
                )
                relative_extreme = relative_high if up else relative_low
                relative_end_ok = (
                    abs(float(last["p2"]) - relative_extreme) <= EPSILON
                    if primitive_vectors is None
                    else abs(last_p2 - relative_extreme) <= EPSILON
                )
                one_sided_overrun_is_high = bool(
                    (not strict_start and strict_end and not up)
                    or (strict_start and not strict_end and up)
                )
                one_sided_overrun_price = (
                    high if one_sided_overrun_is_high else low
                )
                one_sided_overrun_owner_possible = bool(
                    abs(
                        (
                            one_sided_owner_high
                            if one_sided_overrun_is_high
                            else one_sided_owner_low
                        )
                        - one_sided_overrun_price
                    ) <= EPSILON
                )
                one_sided_endpoint_geometry_possible = bool(
                    one_sided_endpoint_enabled
                    and rule_profile.use_legacy_endpoint_rules
                    and length >= 5
                    and (
                        not ordinary_endpoint_ok
                        or first_spans_full_range and not relative_end_ok
                    )
                    and not prefix3_extension_ok
                    and strict_start != strict_end
                    and one_sided_overrun_owner_possible
                    and (
                        abs(
                            (
                                first_p1
                                if primitive_vectors is not None
                                else float(first["p1"])
                            )
                            - (low if up else high)
                        ) <= EPSILON
                        if strict_start
                        else abs(
                            (
                                last_p2
                                if primitive_vectors is not None
                                else float(last["p2"])
                            )
                            - (high if up else low)
                        ) <= EPSILON
                    )
                )
                if (
                    rule_profile.use_legacy_endpoint_rules
                    and length >= 5
                    and not (
                        ordinary_endpoint_ok
                        or prefix3_extension_ok
                        or one_sided_endpoint_geometry_possible
                    )
                ):
                    reject["long_walk_endpoint_extreme_violation"] += 1
                    continue
                if prefix3_facts is None:
                    prefix3_facts = {
                        "applied": bool(length >= 5),
                        "base3_old_rules_ok": bool(base3_old_rules_ok),
                        "passed": False,
                    }
                post3_extreme = (
                    post3_high if up else post3_low
                )
                post3_geometry_possible = bool(
                    rule_profile.use_legacy_endpoint_rules
                    and length >= 5
                    and first_spans_full_range
                    and (
                        abs(float(last["p2"]) - post3_extreme) <= EPSILON
                        if primitive_vectors is None
                        else abs(last_p2 - post3_extreme) <= EPSILON
                    )
                )
                if (
                    rule_profile.use_legacy_endpoint_rules
                    and length >= 5
                    and not relative_end_ok
                    and not post3_geometry_possible
                    and not one_sided_endpoint_geometry_possible
                ):
                    reject["long_walk_relative_terminal_extreme_violation"] += 1
                    continue
                considered += 1
                # Witness uses a single required prefix per start. Once
                # revalidated it is invariant as end increases. Preserve
                # DD/GG precedence, counters and the original diagnostics.
                ddgg_proof = fixed_ddgg
                if ddgg_proof is None and ddgg_rejection is not None:
                    ddgg_proof = ddgg_rejection.witness(start, end)
                    if prove_closed and ddgg_proof is not None:
                        fixed_ddgg = ddgg_proof
                if ddgg_proof is not None:
                    reject["center_dd_gg_overlap_unabsorbable_pair_proof"] += 1
                    if len(ddgg_witnesses) < 32:
                        ddgg_witnesses.append({"range": [indices[start], indices[end]], **ddgg_proof})
                    continue
                if (
                    nine_role_feasibility is not None
                    and (closed_roles or not nine_role_feasibility.has_nine_clean_role_interpretation(
                        start, end,
                    ))
                ):
                    if prove_closed and not closed_roles and end >= next_probe:
                        closed_roles = _role_graph.closed_negative_prefix(nine_role_feasibility, start, end)
                        next_probe = end + 16
                    reject["selected_role_structure_feasibility_proof"] += 1
                    if len(guard_witnesses) < 32:
                        guard_witnesses.append(
                            {
                                "range": [indices[start], indices[end]],
                                "proof": "no_clean_selected_role_interpretation",
                            }
                        )
                    continue
                candidate = _legal_simple_walk_candidate(
                    {"center_id": -1}, indices, by_idx, start, length,
                    _prepared_geometry=(simple_candidate_index, low, high)
                    if simple_candidate_index is not None else None,
                )
                if candidate is None:
                    reject["no_legal_simple_walk"] += 1
                    continue
                candidate_rows = rows[start : end + 1]
                post3_exception_facts: dict[str, Any] = {
                    "applied": False,
                    "passed": False,
                }
                one_sided_endpoint_facts: dict[str, Any] = {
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
                        if post3_exception_facts.get("passed"):
                            role_payload = dict(
                                post3_exception_facts.pop(
                                    "_selected_role_payload"
                                )
                            )
                        elif one_sided_endpoint_geometry_possible:
                            one_sided_endpoint_facts = (
                                {"applied": True, "passed": False}
                                if (
                                    nine_role_feasibility is not None
                                    and simple_candidate_index is not None
                                    and one_sided_source_index is not None
                                    and not nine_role_feasibility.single_center_role_may_exist(start, end)
                                )
                                else _single_center_one_sided_directional_endpoint_facts(
                                    rows,
                                    candidate,
                                    third_bsp_context=bsp_context,
                                    apply_third_bsp_gate=apply_third_bsp_gate,
                                    segment_by_idx=by_idx,
                                    _source_geometry=(one_sided_source_index,
                                        low, high, endpoint_low, endpoint_high)
                                    if one_sided_source_index is not None else None,
                                )
                            )
                            if not one_sided_endpoint_facts.get("passed"):
                                reject["long_walk_relative_terminal_extreme_violation"] += 1
                                reject["post3_single_center_endpoint_exception_rejected"] += 1
                                reject["single_center_one_sided_directional_endpoint_rejected"] += 1
                                continue
                            role_payload = dict(
                                one_sided_endpoint_facts.pop(
                                    "_selected_role_payload"
                                )
                            )
                        else:
                            reject["long_walk_relative_terminal_extreme_violation"] += 1
                            reject["post3_single_center_endpoint_exception_rejected"] += 1
                            continue
                    elif (
                        one_sided_endpoint_geometry_possible
                    ):
                        one_sided_endpoint_facts = (
                            {"applied": True, "passed": False}
                            if (
                                nine_role_feasibility is not None
                                and simple_candidate_index is not None
                                and one_sided_source_index is not None
                                and not nine_role_feasibility.single_center_role_may_exist(start, end)
                            )
                            else _single_center_one_sided_directional_endpoint_facts(
                                rows,
                                candidate,
                                third_bsp_context=bsp_context,
                                apply_third_bsp_gate=apply_third_bsp_gate,
                                segment_by_idx=by_idx,
                                _source_geometry=(one_sided_source_index,
                                    low, high, endpoint_low, endpoint_high)
                                if one_sided_source_index is not None else None,
                            )
                        )
                        if not one_sided_endpoint_facts.get("passed"):
                            reject["long_walk_endpoint_extreme_violation"] += 1
                            reject["single_center_one_sided_directional_endpoint_rejected"] += 1
                            continue
                        role_payload = dict(
                            one_sided_endpoint_facts.pop(
                                "_selected_role_payload"
                            )
                        )
                    else:
                        role_payload = bsp_context.select_role_interpretation(
                            candidate_rows, apply_bsp_gate=apply_third_bsp_gate,
                            preserve_non_extreme_front_members=(
                                rule_profile.preserve_non_extreme_front_members
                            ),
                        )
                except (KeyError, TypeError, ValueError, IndexError):
                    if prefix_reads is not None:
                        prefix_reads.record(None)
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
                if R4F_ENABLED:
                    # Endpoint exceptions can require a specific role interpretation.
                    candidate["_r4f_selected_roles"] = role_payload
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
                    else "allowed_single_center_one_sided_directional_endpoint"
                    if one_sided_endpoint_facts.get("passed")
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
                    else "single_center_one_sided_directional_endpoint"
                    if one_sided_endpoint_facts.get("passed")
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
                candidate["single_center_one_sided_directional_endpoint_used"] = bool(
                    one_sided_endpoint_facts.get("passed")
                )
                candidate[
                    "single_center_one_sided_directional_endpoint_evidence"
                ] = dict(one_sided_endpoint_facts)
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
        if raw_scan is not None:
            raw_scan.save(RawStart(
                candidates.get(start, []), considered - start_considered,
                dict(reject), guard_witnesses, ddgg_witnesses,
                (ddgg_rejection.proof_count - start_ddgg_proofs) if ddgg_rejection is not None else 0,
            ))
            if rolling_prefix and end_stop - start >= 3:
                prefix_plan.advance(
                    start, checkpoint, prefix_reads,
                    (low, high, endpoint_low, endpoint_high, relative_low, relative_high, post3_low, post3_high),
                    (low_origin, high_origin, endpoint_low_origin, endpoint_high_origin),
                    (prefix3_low, prefix3_high, base3_old_rules_ok),
                    ddgg_rejection,
                )
            all_reject.update(reject)
            all_guard_witnesses.extend(guard_witnesses[:32 - len(all_guard_witnesses)])
            all_ddgg_witnesses.extend(ddgg_witnesses[:32 - len(all_ddgg_witnesses)])
    if raw_scan is not None:
        raw_scan.finish()
        reject, guard_witnesses, ddgg_witnesses = all_reject, all_guard_witnesses, all_ddgg_witnesses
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
                        allow_single_center_one_sided_directional_endpoint=(
                            one_sided_endpoint_enabled
                        ),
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
        "single_center_one_sided_directional_endpoint_enabled": (
            one_sided_endpoint_enabled
        ),
        "single_center_one_sided_directional_endpoint_policy": (
            "single_fixed_center_one_sided_directional_endpoint_v69"
            if one_sided_endpoint_enabled else "not_applied"
        ),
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


def _fixed_origin_break_wait(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Identify an initial confirmed reversal and bind the entire replayable suffix."""
    if len(rows) < 2 or any(row.get("is_sure") is not True for row in rows[:2]):
        return None
    from .fixed_core_member_continuity import bridge_source_fields_were_explicit
    from .source_segment_contract import SOURCE_REJECTIONS, checked_source_rows

    if any(
        not bridge_source_fields_were_explicit(row)
        or not isinstance(row.get("t1"), str) or not isinstance(row.get("t2"), str)
        or row["t1"] >= row["t2"]
        for row in rows
    ):
        return None
    try:
        source = checked_source_rows(rows)
    except ValueError as exc:
        if str(exc) not in SOURCE_REJECTIONS:
            raise
        return None
    first, reverse = source[:2]
    if any(
        left["direction"] == right["direction"] or (not left["is_sure"] and right["is_sure"])
        for left, right in zip(source, source[1:])
    ):
        return None
    origin, terminal = first["p1"], reverse["p2"]
    if not (terminal < origin - EPSILON if first["direction"] == "up"
            else terminal > origin + EPSILON):
        return None
    return {
        "policy": FIXED_ORIGIN_WAIT_POLICY,
        "segment_indices": [first["idx"], reverse["idx"]],
        "direction": first["direction"], "origin_price": origin,
        "turn_price": first["p2"], "reverse_terminal_price": terminal,
        "source_range": [first["idx"], source[-1]["idx"]],
        "confirmed_frontier_seg_idx": max(r["idx"] for r in source if r["is_sure"]),
        "physical_read_frontier_seg_idx": source[-1]["idx"],
        "sources": [[r[k] for k in ("t1", "t2", "p1", "p2", "low", "high", "is_sure")]
                    for r in source],
        "formal_completion": False, "formal_projection": False,
    }


def _fixed_head_confirmed_prefix_third_bsp_follow_facts(
    physical_rows: Sequence[Mapping[str, Any]],
    confirmed_rows: Sequence[Mapping[str, Any]],
    raw_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *, fixed_classification_head: bool, policy: str,
) -> dict[str, Any] | None:
    """Rebuild the fixed-frontier three-BSP hold/complete fact from source."""
    if not (
        fixed_classification_head
        and policy == "legacy_compatible"
        and selected_l0_ruleset() == "ver9"
        and len(physical_rows) >= 5
        and len(confirmed_rows) >= 5
    ):
        return None
    reference = list(physical_rows[:3])
    leave, retest = physical_rows[3:5]
    follow = physical_rows[5] if len(physical_rows) >= 6 else None
    source_prefix = reference + [leave, retest]
    from .fixed_core_member_continuity import bridge_source_fields_were_explicit
    if (
        any(row.get("is_sure") is not True for row in source_prefix)
        or any(not bridge_source_fields_were_explicit(row) for row in source_prefix)
    ):
        return None
    reference_candidates = [
        candidate for candidate in raw_candidates.get(0, ())
        if int(candidate.get("end_offset", -1)) == 2
        and int(candidate.get("segment_count") or 0) == 3
        and candidate.get("has_three_segment_pivot") is True
    ]
    if not reference_candidates:
        reference_graph, _ = build_candidates(
            reference,
            endpoint_policy=policy,
            third_bsp_context=L0ThirdBspContext(
                physical_rows, protect_origin_prefix=True
            ),
            apply_third_bsp_gate=True,
            _apply_reverse_origin_gate=False,
            _segment_by_idx={int(row["idx"]): row for row in physical_rows},
        )
        reference_candidates = [
            candidate for candidate in reference_graph.get(0, ())
            if int(candidate.get("end_offset", -1)) == 2
            and int(candidate.get("segment_count") or 0) == 3
            and candidate.get("has_three_segment_pivot") is True
        ]
    if len(reference_candidates) != 1:
        return None
    if not _candidate_start_is_directional_p1_p2_extreme(
        reference, reference_candidates[0]
    ):
        return None
    direction = str(reference[0].get("direction") or "")
    opposite = "down" if direction == "up" else "up"
    if [str(row.get("direction") or "") for row in reference] != [
        direction, opposite, direction
    ] or [str(row.get("direction") or "") for row in (leave, retest)] != [
        opposite, direction
    ] or follow is not None and str(follow.get("direction") or "") != opposite:
        return None
    core_low = max(float(row["low"]) for row in reference)
    core_high = min(float(row["high"]) for row in reference)
    if core_low > core_high + EPSILON:
        return None
    if direction == "down":
        prefix_passed = (
            float(leave["p2"]) > core_high + EPSILON
            and float(retest["low"]) > core_high + EPSILON
        )
        follow_outside = follow is not None and float(follow["low"]) > core_high + EPSILON
        bsp_type = "3B"
    else:
        prefix_passed = (
            float(leave["p2"]) < core_low - EPSILON
            and float(retest["high"]) < core_low - EPSILON
        )
        follow_outside = follow is not None and float(follow["high"]) < core_low - EPSILON
        bsp_type = "3S"
    if not prefix_passed:
        return None
    if follow is not None and (
        not follow_outside or not bridge_source_fields_were_explicit(follow)
    ):
        return None
    follow_confirmed = bool(
        follow is not None
        and follow.get("is_sure") is True
        and bridge_source_fields_were_explicit(follow)
        and follow_outside
    )
    return {
        "status": "ready" if follow_confirmed else "wait",
        "candidate": dict(reference_candidates[0]),
        "direction": direction,
        "third_bsp_type": bsp_type,
        "reference_core": [core_low, core_high],
        "reference_source_indices": [int(row["idx"]) for row in reference],
        "leave_seg_idx": int(leave["idx"]),
        "confirm_seg_idx": int(retest["idx"]),
        "confirmation_effective_seg_idx": (
            int(follow["idx"]) if follow_confirmed else None
        ),
        "source_atoms_all_confirmed": bool(follow_confirmed),
    }


def _confirmed_prefix_third_bsp_follow_witness(
    facts: Mapping[str, Any],
    domain: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Serialize a READY fact; callers must independently rebuild the fact."""
    if facts.get("status") != "ready" or len(domain) < 6:
        raise ValueError("confirmed prefix third-BSP follow witness requires READY")
    follow_idx = int(facts["confirmation_effective_seg_idx"])
    return {
        "policy": "confirmed_prefix_third_bsp_follow",
        "confirmation_channel": "confirmed_prefix_third_bsp_follow",
        "completed_candidate_range": [int(domain[0]["idx"]), int(domain[2]["idx"])],
        "completed_candidate_terminal_is_directional_extreme": bool(
            _candidate_terminal_is_directional_p1_p2_extreme(
                domain,
                {"start_offset": 0, "end_offset": 2,
                 "direction": str(facts["direction"])},
            )
        ),
        "reverse_structure_range": [int(facts["leave_seg_idx"]), follow_idx],
        "reverse_structure_segment_count": 3,
        "reverse_structure_direction": (
            "down" if facts["direction"] == "up" else "up"
        ),
        "reverse_structure_requires_own_completion": False,
        "reverse_structure_hard_gates_passed": True,
        "source_atoms_all_confirmed": True,
        "terminal_only_non_recursive": False,
        "eligible_for_rooted_completion": False,
        "qualified_by_strict_successor": False,
        "reference_source_indices": list(facts["reference_source_indices"]),
        "reference_core": list(facts["reference_core"]),
        "leave_seg_idx": int(facts["leave_seg_idx"]),
        "confirm_seg_idx": int(facts["confirm_seg_idx"]),
        "third_bsp_type": str(facts["third_bsp_type"]),
        "confirmation_effective_seg_idx": follow_idx,
        "boundary_decision_asof_seg_idx": follow_idx,
        "evidence_confirmation_asof_seg_idx": follow_idx,
    }


def _inject_confirmed_prefix_third_bsp_follow_qualification(
    graph: Mapping[int, Sequence[Mapping[str, Any]]],
    facts: Mapping[str, Any] | None,
) -> dict[int, list[dict[str, Any]]]:
    copied = {
        int(start): [dict(candidate) for candidate in options]
        for start, options in graph.items()
    }
    if facts is None or facts.get("status") != "ready":
        return copied
    candidate = dict(facts["candidate"])
    candidate["qualified_by_confirmed_prefix_third_bsp_follow"] = True
    candidate["confirmed_prefix_third_bsp_follow_facts"] = {
        key: value for key, value in facts.items() if key != "candidate"
    }
    copied[0] = [
        value for value in copied.get(0, ())
        if int(value.get("end_offset", -1)) != 2
    ] + [candidate]
    return copied


def _inject_confirmed_prefix_third_bsp_follow_completion(
    completed: Mapping[int, Sequence[Mapping[str, Any]]],
    confirmations: Mapping[tuple[int, int], Mapping[str, Any]],
    qualified: Mapping[int, Sequence[Mapping[str, Any]]],
    facts: Mapping[str, Any] | None,
    domain: Sequence[Mapping[str, Any]],
) -> tuple[dict[int, list[dict[str, Any]]], dict[tuple[int, int], dict[str, Any]]]:
    copied_completed = {
        int(start): [dict(candidate) for candidate in options]
        for start, options in completed.items()
    }
    copied_confirmations = {
        (int(edge[0]), int(edge[1])): dict(value)
        for edge, value in confirmations.items()
    }
    if facts is None or facts.get("status") != "ready":
        return copied_completed, copied_confirmations
    candidate = next(
        dict(value) for value in qualified.get(0, ())
        if int(value.get("end_offset", -1)) == 2
        and value.get("qualified_by_confirmed_prefix_third_bsp_follow") is True
    )
    copied_completed[0] = [
        value for value in copied_completed.get(0, ())
        if int(value.get("end_offset", -1)) != 2
    ] + [candidate]
    copied_confirmations[(0, 3)] = (
        _confirmed_prefix_third_bsp_follow_witness(facts, domain)
    )
    return copied_completed, copied_confirmations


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


def _start_has_unsplit_forming_tail(
    rows: Sequence[Mapping[str, Any]],
    start: int,
    confirmed_end: int,
) -> bool:
    if not (0 <= start < len(rows)):
        return False
    if not _left_start_extreme_facts(rows, start, len(rows) - 1)[
        "start_is_directional_extreme"
    ]:
        return False
    confirmed_span = rows[start:confirmed_end]
    if len(confirmed_span) < 5:
        return True
    from .v66_completeness import _unsplit_continuation_blocked_reasons

    ctx = L0ThirdBspContext(rows, protect_origin_prefix=True)
    reasons = _unsplit_continuation_blocked_reasons(
        confirmed_span,
        rows[start:],
        third_bsp_context=ctx,
        stable_ddgg_fn=stable_terminal_unabsorbable_ddgg_witness,
        forming_bsp_fn=_forming_tail_third_bsp_facts,
    )
    return len(reasons) == 0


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
    is_v60_profile = bool(
        selected_l0_ruleset() == "ver9"
        and selected_endpoint_policy() == "legacy_compatible"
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
        def _cand_qualifiable_v60(c: Mapping[str, Any]) -> bool:
            if not _candidate_terminal_is_directional_p1_p2_extreme(rows, c):
                return False
            c_end = int(c["end_offset"])
            if c_end - start + 1 >= 5:
                return True
            succ_start = c_end + 1
            return bool(
                succ_start + 4 < confirmed_end
                and _left_start_extreme_facts(
                    rows, succ_start, succ_start + 4
                )["start_is_directional_extreme"]
            )

        has_terminal_extreme_at_start = (
            any(_cand_qualifiable_v60(c) for c in options)
            if is_v60_profile
            else True
        )
        unsplit_tail_allowed: bool | None = None
        eligible: list[dict[str, Any]] = []
        evidence: dict[str, Any] | None = None
        for candidate in options:
            end = int(candidate["end_offset"])
            if int(candidate["start_offset"]) != start or not start <= end < len(rows):
                raise ValueError("left-anchor candidate offsets do not match source")
            facts = _left_start_extreme_facts(rows, start, end)
            if (
                facts["start_is_directional_extreme"]
                and is_v60_profile
                and (
                    not has_terminal_extreme_at_start
                    or (
                        0 < confirmed_end - (end + 1) < 3
                        and not _left_start_extreme_facts(
                            rows, end + 1, len(rows) - 1
                        )["start_is_directional_extreme"]
                    )
                )
            ):
                if unsplit_tail_allowed is None:
                    unsplit_tail_allowed = _start_has_unsplit_forming_tail(
                        rows, start, confirmed_end
                    )
                if not unsplit_tail_allowed:
                    continue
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


def _cold_short_pending_initialization_facts(
    confirmed_domain: Sequence[Mapping[str, Any]],
    physical_domain: Sequence[Mapping[str, Any]],
    original_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    tail_scope: Mapping[str, Any] | None,
    fixed_classification_head: bool,
    endpoint_policy: str,
) -> dict[str, Any]:
    """Select the only V52 short-pending initialization without retrying heads.

    The no-head fact is recomputed from the original confirmed domain.  Short
    selection and origin validation both use the same complete physical tail,
    so an unconfirmed suffix cannot be ignored and then swallowed by moving the
    start farther right.
    """
    scope = dict(tail_scope or {})
    scope_evidence = dict(scope.get("scope_evidence") or {})
    scope_gate = bool(
        endpoint_policy == "legacy_compatible"
        and selected_l0_ruleset() == "ver9"
        and not fixed_classification_head
        and str(scope.get("status") or "") == "new_level"
        and scope_evidence.get("cold_full_initialization") is True
        and scope_evidence.get("new_level") is True
        and scope_evidence.get("rule_change_rebaseline") is not True
        and not scope.get("fixed_prefix_edges")
        and not scope.get("fixed_historical_prefix_units")
        and not scope.get("retained_source_edges")
        and not scope.get("errors")
        and int(scope_evidence.get("retained_source_edge_count") or 0) == 0
    )
    result: dict[str, Any] = {
        "policy": COLD_SHORT_PENDING_POLICY,
        "activated": False,
        "scope_gate_passed": scope_gate,
        "reason": "scope_not_cold_unfrozen_new_level",
        "original_confirmed_domain_segment_indices": [
            int(row["idx"]) for row in confirmed_domain
        ],
        "complete_physical_domain_segment_indices": [
            int(row["idx"]) for row in physical_domain
        ],
        "selected_start_offset": None,
        "selected_start_seg_idx": None,
        "selected_segment_indices": [],
        "historical_prefix_segment_indices": [],
        "original_head_status": None,
        "original_head_eligible_count": 0,
        "original_head_relocation_count": 0,
        "no_legal_history_head_recomputed": False,
        "complete_physical_tail_used_for_selection": True,
        "retry_later_short_start_after_failure": False,
        "formal_completion": False,
        "strict_root_eligible": False,
        "soft_three_eligible": False,
        "recursive_projection_blocked": True,
    }
    if not scope_gate or not confirmed_domain or not physical_domain:
        return result

    original_start, original_heads, original_anchor = _select_left_extreme_anchor(
        confirmed_domain, original_candidates
    )
    original_no_head = bool(
        original_start == 0
        and not original_heads
        and str(original_anchor.get("status") or "")
        == "no_source_confirmed_extreme_anchor_yet"
        and int(original_anchor.get("eligible_first_candidate_count") or 0) == 0
    )
    result.update(
        original_head_status=str(original_anchor.get("status") or ""),
        original_head_eligible_count=int(
            original_anchor.get("eligible_first_candidate_count") or 0
        ),
        original_head_relocation_count=0,
        no_legal_history_head_recomputed=original_no_head,
    )
    if not original_no_head:
        result["reason"] = "original_confirmed_domain_has_legal_history_head"
        return result

    first_unconfirmed = next(
        (
            position
            for position, row in enumerate(physical_domain)
            if row.get("is_sure") is False
        ),
        len(physical_domain),
    )
    if any(
        row.get("is_sure") is not False
        for row in physical_domain[first_unconfirmed:]
    ):
        result["reason"] = "unconfirmed_source_is_not_a_physical_suffix"
        return result

    selected_start: int | None = None
    selected_facts: dict[str, Any] | None = None
    for start in range(max(0, len(physical_domain) - 2), len(physical_domain)):
        if any(
            row.get("is_sure") is False for row in physical_domain[:start]
        ):
            continue
        facts = _left_start_extreme_facts(
            physical_domain, start, len(physical_domain) - 1
        )
        if facts["start_is_directional_extreme"]:
            selected_start = start
            selected_facts = facts
            break
    if selected_start is None or selected_facts is None:
        result["reason"] = "complete_physical_tail_has_no_legal_short_origin"
        return result

    selected_rows = list(physical_domain[selected_start:])
    if not 1 <= len(selected_rows) <= 2:
        raise RuntimeError("V52 short pending selector produced a non-short suffix")
    result.update(
        activated=True,
        reason="cold_no_history_head_short_pending_selected",
        selected_start_offset=int(selected_start),
        selected_start_seg_idx=int(selected_rows[0]["idx"]),
        selected_segment_indices=[int(row["idx"]) for row in selected_rows],
        historical_prefix_segment_indices=[
            int(row["idx"]) for row in physical_domain[:selected_start]
        ],
        selected_source_geometry=[
            {
                "idx": int(row["idx"]),
                "t1": str(row.get("t1") or ""),
                "p1": float(row["p1"]),
                "t2": str(row.get("t2") or ""),
                "p2": float(row["p2"]),
                "direction": str(row.get("direction") or ""),
                "is_sure": row.get("is_sure") is not False,
            }
            for row in selected_rows
        ],
        directional_origin_facts=selected_facts,
        selected_source_atom_count=len(selected_rows),
        unconfirmed_physical_suffix_segment_indices=[
            int(row["idx"])
            for row in selected_rows
            if row.get("is_sure") is False
        ],
    )
    return result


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
    _raw_candidates: Mapping[int, Sequence[Mapping[str, Any]]] | None = None,
    _raw_diagnostics: Mapping[str, Any] | None = None,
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
        if _raw_candidates is not None and _raw_diagnostics is not None:
            current_candidates, current_diagnostics = (
                _relocated_reverse_candidates(
                    current_rows, _raw_candidates, _raw_diagnostics, total_offset,
                )
            )
        else:
            current_candidates, current_diagnostics = build_v54_dynamic_head_candidates(
                build_candidates,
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
            confirmed_cur_end = next(
                (i for i, r in enumerate(current_rows) if r.get("is_sure") is False),
                len(current_rows),
            )
            if (
                selected_l0_ruleset() == "ver9"
                and endpoint_policy == "legacy_compatible"
                and len(current_rows) > 1
                and not _start_has_unsplit_forming_tail(
                    current_rows, 0, confirmed_cur_end
                )
            ):
                next_start, next_heads, _ = _select_left_extreme_anchor(
                    current_rows, current_candidates
                )
                if next_start > 0 and next_heads:
                    relocations.append({
                        "witness_range": [int(current_rows[0]["idx"]), int(current_rows[next_start]["idx"])],
                        "witness_segment_count": int(next_start + 1),
                        "witness_direction": str(current_rows[0]["direction"]),
                        "witness_endpoint_admission_channel": "dead_anchor_skip",
                        "witness_prefix3_origin_extension_used": False,
                        "failed_gate": "relocated_anchor_no_complete_or_forming_candidate",
                        "old_anchor_seg_idx": int(current_rows[0]["idx"]),
                        "old_anchor_price": float(current_rows[0]["p1"]),
                        "directional_origin_extreme_price": float(current_rows[next_start]["p1"]),
                        "matching_same_direction_boundary_seg_indices": [int(current_rows[next_start]["idx"])],
                        "selected_new_anchor_seg_idx": int(current_rows[next_start]["idx"]),
                        "selected_new_anchor_price": float(current_rows[next_start]["p1"]),
                        "selection": "next_legal_left_extreme_anchor_after_dead_relocation",
                        "relocation_iteration": len(relocations) + 1,
                    })
                    total_offset += next_start
                    current_rows = current_rows[next_start:]
                    if _raw_candidates is not None and _raw_diagnostics is not None:
                        current_candidates, current_diagnostics = (
                            _relocated_reverse_candidates(
                                current_rows, _raw_candidates, _raw_diagnostics, total_offset,
                            )
                        )
                    else:
                        current_candidates, current_diagnostics = build_v54_dynamic_head_candidates(
                            build_candidates,
                            current_rows,
                            endpoint_policy=endpoint_policy,
                            third_bsp_context=third_bsp_context,
                            apply_third_bsp_gate=True,
                        )
                    continue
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
        if _raw_candidates is not None and _raw_diagnostics is not None:
            current_candidates, current_diagnostics = (
                _relocated_reverse_candidates(
                    current_rows, _raw_candidates, _raw_diagnostics, total_offset,
                )
            )
        else:
            current_candidates, current_diagnostics = build_v54_dynamic_head_candidates(
                build_candidates,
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


def _remap_earlier_extreme_additions(
    additions: Sequence[Mapping[str, Any]],
    *,
    replay_domain_indices: Sequence[int],
    domain: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Map one source-identical V70 replay back to the caller's offsets."""
    current_positions = {
        int(row["idx"]): position for position, row in enumerate(domain)
    }
    replay_indices = [int(value) for value in replay_domain_indices]
    remapped: list[dict[str, Any]] = []
    for raw_addition in additions:
        addition = deepcopy(dict(raw_addition))
        witness = dict(addition.get("witness") or {})
        earlier = list(witness.get("earlier_range") or ())
        later = list(witness.get("later_range") or ())
        if len(earlier) != 2 or len(later) != 2:
            raise RuntimeError(
                "earlier-extreme prefix replay omitted global ranges"
            )
        try:
            left_edge = (
                current_positions[int(earlier[0])],
                current_positions[int(earlier[1])] + 1,
            )
            right_edge = (
                current_positions[int(later[0])],
                current_positions[int(later[1])] + 1,
            )
        except KeyError as exc:
            raise RuntimeError(
                "earlier-extreme prefix replay range is outside current domain"
            ) from exc
        addition["left_edge"] = left_edge
        addition["right_edge"] = right_edge
        for candidate_name, edge in (
            ("left_candidate", left_edge),
            ("right_candidate", right_edge),
        ):
            candidate = addition.get(candidate_name)
            if isinstance(candidate, Mapping):
                candidate = dict(candidate)
                candidate["start_offset"] = int(edge[0])
                candidate["end_offset"] = int(edge[1]) - 1
                addition[candidate_name] = candidate
        predecessors = []
        for edge_start, edge_end, is_walk in (
            addition.get("predecessor_edges") or ()
        ):
            if (
                int(edge_start) < 0
                or int(edge_end) <= int(edge_start)
                or int(edge_end) > len(replay_indices)
            ):
                raise RuntimeError(
                    "earlier-extreme prefix predecessor is invalid"
                )
            try:
                predecessors.append((
                    current_positions[replay_indices[int(edge_start)]],
                    current_positions[replay_indices[int(edge_end) - 1]] + 1,
                    bool(is_walk),
                ))
            except KeyError as exc:
                raise RuntimeError(
                    "earlier-extreme predecessor is outside current domain"
                ) from exc
        addition["predecessor_edges"] = tuple(predecessors)
        remapped.append(addition)
    return remapped


_V70_NATIVE_REMAP_IDENTITY = (
    _remap_earlier_extreme_additions,
    _remap_earlier_extreme_additions.__code__,
)


_V70_NORMALIZED_SOURCE_FIELDS = (
    "idx", "p1", "p2", "low", "high", "direction", "dir",
)
_V70_EXPLICIT_SOURCE_FIELDS = "_v60_observation_explicit_source_fields"
_V70_MISSING_SOURCE_FIELDS = "_v65_failed_breakout_missing_source_fields"


def _v70_normalized_source_record(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        tuple(row[key] for key in _V70_NORMALIZED_SOURCE_FIELDS),
        tuple(row[_V70_MISSING_SOURCE_FIELDS]),
        tuple(row[_V70_EXPLICIT_SOURCE_FIELDS]),
    )


class _V70ReplaySourceWindow:
    """One scan's native source preparation, never a classification result."""

    def __init__(self, max_rows: int) -> None:
        self.max_rows = max_rows
        self.clear()

    def clear(self) -> None:
        self.start = -1
        self.through = -1
        self.source_bytes: bytes | None = None
        self.prepared: tuple[tuple[Any, ...], ...] | None = None

    def remember(
        self, source: list[dict[str, Any]], rows: list[dict[str, Any]],
        start: int, through: int,
    ) -> None:
        """Remember only the actual native normalization of a local window."""
        self.clear()
        if (
            start <= 0
            or through - start != len(source)
            or not 1 < len(source) <= self.max_rows
            or len(rows) != len(source)
            or any(
                type(raw) is not dict
                or type(raw.get("idx")) is not int
                or raw["idx"] != row["idx"]
                or any(
                    key not in raw
                    for key in (
                        *_V70_NORMALIZED_SOURCE_FIELDS,
                        _V70_MISSING_SOURCE_FIELDS,
                        _V70_EXPLICIT_SOURCE_FIELDS,
                    )
                )
                for raw, row in zip(source, rows)
            )
        ):
            return
        # Only ordinary builtin data can be snapshotted without running user
        # callbacks. Unknown annotations keep the original classifier path.
        if _native_metadata_snapshot(source) is None:
            return
        if _native_metadata_snapshot(rows) is None:
            return
        try:
            source_bytes = marshal.dumps(source, 2)
            prepared = tuple(_v70_normalized_source_record(row) for row in rows)
        except (TypeError, ValueError, OverflowError, RecursionError):
            return
        self.start, self.through = start, through
        self.source_bytes, self.prepared = source_bytes, prepared

    def append(
        self, source: list[dict[str, Any]], start: int, through: int,
    ) -> list[dict[str, Any]] | None:
        """Reuse an unchanged prefix and natively validate the new seam."""
        if (
            start <= 0
            or start != self.start
            or through != self.through + 1
            or through - start != len(source)
            or not 1 < len(source) <= self.max_rows
            or self.source_bytes is None
            or self.prepared is None
            or type(source[-1]) is not dict
            or type(source[-1].get("idx")) is not int
        ):
            return None
        try:
            # Compare the complete previous local source, including every
            # annotation and provenance field; endpoints are not a binding.
            if marshal.dumps(source[:-1], 2) != self.source_bytes:
                return None
            if _native_metadata_snapshot(source[-1]) is None:
                return None
            seam = same_level_geometry_rows(
                normalize_source(source[-2:]),
                base_level="L0",
                endpoint_policy="legacy_compatible",
            )
            # The normalizer sorts. An out-of-order addition must instead run
            # the full native sort, even if this two-row seam happened to pass.
            if (
                seam[0]["idx"] != source[-2]["idx"]
                or seam[1]["idx"] != source[-1]["idx"]
            ):
                return None
            # Match native shallow row copies: annotations still come from the
            # current source, while the two normalization-created lists are
            # new each time. The scan retains only immutable scalar records.
            rows = []
            for raw, (values, missing, explicit) in zip(
                source[:-1], self.prepared,
            ):
                row = dict(raw)
                row.update(zip(_V70_NORMALIZED_SOURCE_FIELDS, values))
                row[_V70_MISSING_SOURCE_FIELDS] = list(missing)
                row[_V70_EXPLICIT_SOURCE_FIELDS] = list(explicit)
                rows.append(row)
            rows.append(seam[1])
            prepared = self.prepared + (_v70_normalized_source_record(seam[1]),)
            source_bytes = marshal.dumps(source, 2)
        except (TypeError, ValueError, OverflowError, RecursionError):
            # Let the ordinary classifier reproduce its own validation error
            # or sorting result for this physical input.
            return None
        self.through = through
        self.source_bytes, self.prepared = source_bytes, prepared
        return rows


_V70_REPLAY_SOURCE_BINDING: ContextVar[Any] = ContextVar(
    "v70_native_replay_source_binding", default=None,
)


def _v70_native_source_preparation_available() -> bool:
    """Do not substitute preparation for a patched classifier or validator."""
    if (
        classify_l0_whole_priority is not _V68_NATIVE_CLASSIFIER_IDENTITY[0]
        or classify_l0_whole_priority.__code__ is not _V68_NATIVE_CLASSIFIER_IDENTITY[1]
        or _solve_whole_priority_rows is not _V68_NATIVE_SOLVER_IDENTITY[0]
        or _solve_whole_priority_rows.__code__ is not _V68_NATIVE_SOLVER_IDENTITY[1]
        or _v70_native_seeded_rebuild.capture_native_source
        is not _V70_NATIVE_CAPTURE_SOURCE[0]
        or getattr(_v70_native_seeded_rebuild.capture_native_source, "__code__", None)
        is not _V70_NATIVE_CAPTURE_SOURCE[1]
        or getattr(math, "isfinite", None) is not _V70_NATIVE_ISFINITE
        or marshal.dumps is not _V70_NATIVE_MARSHAL_DUMPS
        or marshal.loads is not _V70_NATIVE_MARSHAL_LOADS
        or EPSILON != _V70_NATIVE_SOURCE_EPSILON
        or os.environ.get(RULESET_ENV, "ver9").strip().lower() != "ver9"
    ):
        return False
    return all(
        globals().get(name) is function
        and getattr(function, "__code__", None) is code
        for name, function, code in _V70_NATIVE_SOURCE_FUNCTIONS
    )


def _inject_earlier_extreme_additions_copy_on_write(
    qualified_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    completed_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    completion_confirmations: Mapping[tuple[int, int], Mapping[str, Any]],
    additions: Sequence[Mapping[str, Any]],
) -> tuple[
    dict[int, list[dict[str, Any]]],
    dict[int, list[dict[str, Any]]],
    dict[tuple[int, int], dict[str, Any]],
]:
    """Add only replay-certified V70 edges without mutating cached graphs."""
    qualified = {
        int(start): [dict(candidate) for candidate in options]
        for start, options in qualified_candidates.items()
    }
    completed = {
        int(start): [dict(candidate) for candidate in options]
        for start, options in completed_candidates.items()
    }
    confirmations = {
        (int(edge[0]), int(edge[1])): dict(witness)
        for edge, witness in completion_confirmations.items()
    }
    for addition in additions:
        for edge_name, candidate_name, witness_name in (
            ("left_edge", "left_candidate", "witness"),
            ("right_edge", "right_candidate", "right_witness"),
        ):
            edge_start, edge_end = (
                int(value) for value in addition[edge_name]
            )
            candidate = addition.get(candidate_name)
            witness = addition.get(witness_name)
            if not isinstance(candidate, Mapping) or not isinstance(witness, Mapping):
                raise RuntimeError(
                    "earlier-extreme replay addition is missing candidate evidence"
                )
            for graph in (qualified, completed):
                if not any(
                    int(current["end_offset"]) + 1 == edge_end
                    for current in graph.get(edge_start, ())
                ):
                    graph.setdefault(edge_start, []).append(dict(candidate))
            confirmations[(edge_start, edge_end)] = dict(witness)
    return qualified, completed, confirmations


def _validated_requested_v70_pairs(
    prefix: Sequence[tuple[int, int]],
    additions: Sequence[Mapping[str, Any]],
) -> tuple[tuple[tuple[int, int], tuple[int, int]], ...]:
    """Reject a requested edge that cuts through a replay-certified V70 pair."""
    required: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for addition in additions:
        witness = dict(addition.get("witness") or {})
        if witness.get("confirmation_channel") != (
            "earlier_extreme_completed_pair"
        ):
            raise RuntimeError(
                "deferred_completion_selection_rejected: invalid V70 replay witness"
            )
        earlier = tuple(int(value) for value in witness.get("earlier_range") or ())
        later = tuple(int(value) for value in witness.get("later_range") or ())
        if len(earlier) != 2 or len(later) != 2:
            raise RuntimeError(
                "deferred_completion_selection_rejected: incomplete V70 replay range"
            )
        certified_edges = {earlier, later}
        pair_start, pair_end = earlier[0], later[1]
        for requested in prefix:
            requested_edge = (int(requested[0]), int(requested[1]))
            overlaps = (
                requested_edge[0] <= pair_end
                and pair_start <= requested_edge[1]
            )
            if not overlaps:
                continue
            if requested_edge not in certified_edges:
                raise RuntimeError(
                    "deferred_completion_selection_rejected: requested edge "
                    f"{requested_edge[0]}-{requested_edge[1]} crosses retained "
                    "earlier-extreme pair boundary"
                )
        # A different prefix before the pair can also change the solver's
        # free suffix. The final path must retain both certified edges.
        required.append((
            tuple(int(value) for value in addition["left_edge"]),
            tuple(int(value) for value in addition["right_edge"]),
        ))
    return tuple(required)


def classify_l0_whole_priority(
    source: Sequence[Mapping[str, Any]], *, symbol: str = "", base_level: str = "L0",
    endpoint_policy: str | None = None,
    fixed_classification_head: bool = False,
    _allow_cold_short_pending_initialization: bool = True,
    _emit_completion_frontier: bool = True,
    _honor_completion_selection_prefix: bool = True,
    _v70_selection_only: bool = False,
    _single_best_only: bool = False,
) -> dict[str, Any]:
    """Initialize and classify a complete V9 level."""
    started = perf_counter()
    policy = endpoint_policy or selected_endpoint_policy()
    binding = _V70_REPLAY_SOURCE_BINDING.get()
    source_window = None
    if (
        binding is not None
        and source is binding[1]
        and binding[4][0] is False
        and base_level == "L0"
        and policy == "legacy_compatible"
        and fixed_classification_head is True
        and _allow_cold_short_pending_initialization is True
        and _emit_completion_frontier is False
        and _honor_completion_selection_prefix is True
        and _v70_selection_only is True
        and _single_best_only is False
    ):
        # The binding is installed only around the caller-owned domain slice
        # in run_v70_prefix_replay. Nested classifications cannot consume it.
        binding[4][0] = True
        source_window = binding[0]
    rows = (
        source_window.append(source, binding[2], binding[3])
        if source_window is not None else None
    )
    if rows is None:
        rows = same_level_geometry_rows(
            normalize_source(source), base_level=base_level, endpoint_policy=policy,
        )
        if source_window is not None:
            source_window.remember(source, rows, binding[2], binding[3])
    from .seeded_candidate_rebuild import capture_native_source

    if policy == "legacy_compatible":
        capture_native_source(source, rows)
    return _solve_whole_priority_rows(
        source, rows, symbol=symbol, base_level=base_level, policy=policy, started=started,
        fixed_classification_head=fixed_classification_head,
        _allow_cold_short_pending_initialization=_allow_cold_short_pending_initialization,
        _emit_completion_frontier=_emit_completion_frontier,
        _honor_completion_selection_prefix=_honor_completion_selection_prefix,
        _v70_selection_only=_v70_selection_only,
        _single_best_only=_single_best_only,
    )


_V68_NATIVE_CLASSIFIER_IDENTITY = (classify_l0_whole_priority, classify_l0_whole_priority.__code__)


def prepare_whole_priority_dependency_graph(
    source: Sequence[Mapping[str, Any]], *, symbol: str = "", base_level: str = "L0",
    endpoint_policy: str | None = None,
    fixed_classification_head: bool = False,
    _allow_cold_short_pending_initialization: bool = True,
    _emit_completion_frontier: bool = True,
    _honor_completion_selection_prefix: bool = True,
):
    """Prepare the native solver graph without materializing formal units.

    The caller must hold ``use_upper_dependency_graph_store()`` for the whole
    prepare/query/formal-classify sequence.  The later normal classifier entry
    consumes this exact graph product and performs the unchanged materializer;
    graph preparation itself never claims a formal walk or an audited
    projection.
    """
    from .upper_dependency_graph import active_upper_dependency_graph_store

    if active_upper_dependency_graph_store() is None:
        raise RuntimeError(
            "prepare_whole_priority_dependency_graph requires an active "
            "upper dependency graph request scope"
        )
    started = perf_counter()
    policy = endpoint_policy or selected_endpoint_policy()
    rows = same_level_geometry_rows(
        normalize_source(source), base_level=base_level, endpoint_policy=policy,
    )
    from .seeded_candidate_rebuild import capture_native_source

    if policy == "legacy_compatible":
        capture_native_source(source, rows)
    from . import prepared_level_replay as prepared_replay_module

    from .l1_window_dependencies import use_l1_role_lane

    replay_token = prepared_replay_module._ACTIVE.set(None)
    try:
        # Dependency preparation runs before the formal classifier wrapper.
        # Use its existing source/BSP-bound classifier bank as well; independent
        # audit calls select their separate audit bank at their own entry.
        with use_l1_role_lane(str(base_level), "classifier"):
            return _solve_whole_priority_rows(
                source, rows, symbol=symbol, base_level=base_level, policy=policy,
                started=started, fixed_classification_head=fixed_classification_head,
                _allow_cold_short_pending_initialization=(
                    _allow_cold_short_pending_initialization
                ),
                _emit_completion_frontier=_emit_completion_frontier,
                _honor_completion_selection_prefix=(
                    _honor_completion_selection_prefix
                ),
                _upper_dependency_graph_only=True,
            )
    finally:
        prepared_replay_module._ACTIVE.reset(replay_token)


def resume_l1_whole_priority(
    source: Sequence[Mapping[str, Any]], *, symbol: str, base_level: str,
) -> dict[str, Any] | None:
    """Update a proved L1 source edit through the checkpointed V9 stages."""
    if base_level != "L1":
        return None
    return _resume_projected_whole_priority(source, symbol=symbol, base_level=base_level)


def resume_upper_whole_priority(
    source: Sequence[Mapping[str, Any]], *, symbol: str, base_level: str,
) -> dict[str, Any] | None:
    """Update an L2 or L3 source edit under the same checkpoint contract."""
    if base_level not in {"L2", "L3"}:
        return None
    return _resume_projected_whole_priority(source, symbol=symbol, base_level=base_level)


def _resume_projected_whole_priority(source, *, symbol: str, base_level: str) -> dict[str, Any] | None:
    if selected_l0_ruleset() != "ver9" or selected_endpoint_policy() != "legacy_compatible":
        return None
    from .seeded_candidate_rebuild import ResumeUnavailable, prepare_resumed_source, use_incremental_level

    started = perf_counter()
    prepared = prepare_resumed_source(
        source, lambda changed: same_level_geometry_rows(
            normalize_source(changed), base_level=base_level, endpoint_policy="legacy_compatible",
        ),
    )
    if prepared is None:
        return None
    rows, left, right = prepared
    for seam in dict.fromkeys((left, right)):
        if 0 < seam < len(rows):
            before, after = rows[seam - 1], rows[seam]
            if before["direction"] == after["direction"]:
                raise ValueError("source segment directions must alternate")
            if abs(before["p2"] - after["p1"]) > EPSILON:
                raise ValueError(f"source endpoint discontinuity before seg{after['idx']}")
    try:
        with use_incremental_level(len(rows) - (right - left)):
            return _solve_whole_priority_rows(
                source, rows, symbol=symbol, base_level=base_level,
                policy="legacy_compatible", started=started,
            )
    except ResumeUnavailable:
        return None


def _standalone_qualification_key(graph):
    from .classifier_candidate_graph_cache import _plain_cache_identity
    if not _plain_cache_identity(graph):
        return None
    try:
        payload = marshal.dumps(graph, 2)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None
    return payload if len(payload) <= 4 * 1024 * 1024 else None


def _standalone_graph_binding(domain, rows, context, by_idx, proof, policy):
    """Only for an independent call's own two identical graph requests."""
    from .search_runtime import current_search_runtime
    from .classifier_candidate_graph_cache import _plain_cache_identity
    from .confirmed_reverse_bsp_boundary import prefix_replay_one_sided_endpoint_setting

    if (current_search_runtime() is not None or not _v70_native_source_preparation_available()
            or type(context) is not L0ThirdBspContext or context._bsp_reads is not None
            or type(proof) is not _V28EndpointProofCache or proof.third_bsp_context is not context
            or proof.segment_by_idx is not by_idx or not 0 < len(rows) <= 512
            or not all(type(r) is dict and r.get("is_sure") is True for r in rows)):
        return None
    identity = (
        RULE_VERSION, tuple(rule_configuration().items()), selected_l0_ruleset(), policy,
        prefix_replay_one_sided_endpoint_setting(), domain, rows, context.rows,
        context.protect_origin_prefix, by_idx, proof.source_signature,
    )
    if not _plain_cache_identity(identity):
        return None
    try:
        binding = marshal.dumps(identity, 2)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None
    return binding if len(binding) <= 4 * 1024 * 1024 else None


def _solve_whole_priority_rows(
    source: Sequence[Mapping[str, Any]], rows: list[dict[str, Any]], *,
    symbol: str, base_level: str, policy: str, started: float,
    fixed_classification_head: bool = False,
    _allow_cold_short_pending_initialization: bool = True,
    _emit_completion_frontier: bool = True,
    _honor_completion_selection_prefix: bool = True,
    _upper_dependency_graph_only: bool = False,
    _v70_selection_only: bool = False,
    _single_best_only: bool = False,
) -> dict[str, Any] | Any:
    """Resolve current graph evidence and materialize the selected partition."""
    from .l0_movement_classifier import (
        _block_to_final_unit, _validate_l0_same_level_final_units,
        _detect_complete_walk_internal_centers_v2, _l0_v2_hard_structure_violations,
        confirm_l1_segments_from_l0_same_level_walks,
    )
    requested_selection_prefix = (
        active_completion_selection_prefix(base_level)
        if _honor_completion_selection_prefix
        else None
    )
    from .upper_dependency_graph import (
        UpperDependencyGraphStore,
        active_upper_dependency_graph_store,
        dependency_graph_identity,
    )

    from .earlier_extreme_boundary import is_standalone_suffix

    private_suffix = fixed_classification_head and is_standalone_suffix(source)
    dependency_store = active_upper_dependency_graph_store()
    # During L0 history replay the outer preparation has normally not
    # published anything yet. A read from an empty native store cannot
    # consume a continuation. Do not serialize the entire rebaseline plan
    # per prefix for this guaranteed miss. Writers and populated stores
    # still bind the complete source, scope, rules and requested prefix.
    if ((_v70_selection_only or private_suffix) and not _upper_dependency_graph_only
            and type(dependency_store) is UpperDependencyGraphStore
            and not dependency_store.products):
        dependency_store = None
    dependency_graph_key = None
    if _upper_dependency_graph_only or dependency_store is not None:
        dependency_graph_key = dependency_graph_identity(
            rows,
            symbol=symbol,
            base_level=base_level,
            policy=policy,
            rule_version=RULE_VERSION,
            ruleset=selected_l0_ruleset(),
            rule_configuration=rule_configuration(),
            fixed_classification_head=fixed_classification_head,
            allow_cold_short_pending_initialization=(
                _allow_cold_short_pending_initialization
            ),
            emit_completion_frontier=_emit_completion_frontier,
            honor_completion_selection_prefix=_honor_completion_selection_prefix,
            requested_selection_prefix=requested_selection_prefix,
        )
    from .local_window_rebuild import (
        active_candidate_window, active_l0_window_rebuild, freeze_rebuild_data, reuse_completed_walk,
    )
    from .seeded_candidate_rebuild import require_checkpoint, verify_resume_stages

    window_reuse = active_l0_window_rebuild() if str(base_level).upper() == "L0" else None
    edit_window = active_candidate_window() if window_reuse is not None else None
    if _upper_dependency_graph_only and (window_reuse is not None or edit_window is not None):
        raise RuntimeError(
            "upper dependency graph preparation does not claim local-window "
            "equivalence; prepare the native cold graph instead"
        )
    if _upper_dependency_graph_only and dependency_store is not None:
        existing_product = dependency_store.get(str(dependency_graph_key))
        if existing_product is not None:
            return existing_product
    if not _upper_dependency_graph_only and dependency_store is not None:
        continuation = dependency_store.consume(str(dependency_graph_key))
        if continuation is not None:
            return continuation(started)
    rule_profile = resolve_endpoint_rule_profile(policy)
    enable_pending_reverse_v39 = (
        rule_profile.allow_terminal_pending_reverse_confirmation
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
        relocated_unconfirmed_origin: int | None = None
        if not all_unconfirmed_origin_extreme and not fixed_classification_head:
            for k in range(1, len(rows)):
                if _candidate_start_is_directional_p1_p2_extreme(
                    rows,
                    {
                        "start_offset": k,
                        "end_offset": len(rows) - 1,
                        "direction": str(rows[k].get("direction") or ""),
                    },
                ):
                    relocated_unconfirmed_origin = k
                    break
        if all_unconfirmed_origin_extreme:
            units.append(
                _nonwalk(
                    rows, "boundary_pending", "all_input_atoms_unconfirmed"
                )
            )
        elif relocated_unconfirmed_origin is not None:
            units.append(
                _nonwalk(
                    rows[:relocated_unconfirmed_origin],
                    "historical_prefix_residual",
                    "unconfirmed_physical_prefix",
                )
            )
            units.append(
                _nonwalk(
                    rows[relocated_unconfirmed_origin:],
                    "boundary_pending",
                    "all_input_atoms_unconfirmed",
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
    v60_unified_completion_policy = bool(
        selected_l0_ruleset() == "ver9"
        and policy == "legacy_compatible"
        and third_bsp_context.protect_origin_prefix
    )
    v28_endpoint_proof_cache = _new_v28_endpoint_proof_cache(
        rows,
        third_bsp_context=third_bsp_context,
        segment_by_idx=by_idx,
    )
    from .confirmed_reverse_bsp_boundary import prefix_replay_graph_cache

    single_best_only_effective = bool(
        _v70_selection_only
        or _single_best_only
        or prefix_replay_graph_cache() is not None
    )
    # Only the auditor's two native, unpartitioned L0 requests can join.
    # Both normalize all visible input and resolve the current cold scope.
    # Do not share with a generator, an edit window or a budgeted search.
    audit_stage_key = None
    if (v60_unified_completion_policy and fixed_classification_head is False
            and type(symbol) is str and symbol == "" and type(base_level) is str
            and base_level == "L0" and not left and right == len(rows)
            and 513 <= len(domain) <= 12288 and not _upper_dependency_graph_only
            and requested_selection_prefix is None and window_reuse is None
            and edit_window is None and _honor_completion_selection_prefix is True
            and _allow_cold_short_pending_initialization is True
            and type(_single_best_only) is type(_emit_completion_frontier) is type(_v70_selection_only) is bool
            and ((_single_best_only and _emit_completion_frontier and not _v70_selection_only)
                 or (_v70_selection_only and not _single_best_only and not _emit_completion_frontier))):
        from . import audit_native_stage
        audit_stage_key = audit_native_stage.identity(
            source, rows, third_bsp_context, tail_scope, reading=_v70_selection_only,
        )
        if audit_stage_key is not None and not _v70_selection_only:
            first = audit_native_stage.repeated_first(audit_stage_key, source)
            if first is not None:
                return first
        if _v70_selection_only and audit_stage_key is not None:
            replay_product = audit_native_stage.resume(audit_stage_key, rows, domain)
            if replay_product is not None:
                return replay_product
            audit_stage_key = None

    prefix_raw_candidate_reuse_active = bool(
        prefix_replay_graph_cache() is not None
        and third_bsp_context._bsp_reads is None
    )
    # A native prefix suppresses frontier output but still owns this exact
    # immutable source.  Its private computation scope may retain the raw graph;
    # every existing cold/new-level/head/closure guard remains authoritative.
    initial_raw_candidate_reuse_allowed = (
        _initial_raw_candidate_reuse_scope_allowed(
            emit_completion_frontier=(
                _emit_completion_frontier or prefix_raw_candidate_reuse_active
            ),
            base_level=base_level,
            ruleset=selected_l0_ruleset(),
            endpoint_policy=policy,
            reverse_origin_gate_allowed=(
                rule_profile.allow_reverse_origin_gate is True
            ),
            fixed_classification_head=fixed_classification_head,
            cache_active=(
                classifier_candidate_graph_cache_active()
                or prefix_raw_candidate_reuse_active
            ),
            tail_scope=tail_scope,
            experimental_window_active=(
                active_l0_prepared_window() is not None
            ),
        )
    )
    prepared_window = active_l0_prepared_window()
    prepared_window_bound = False
    if (
        initial_raw_candidate_reuse_allowed
        and prepared_window is not None
        and str(base_level).upper() == "L0"
        and _honor_completion_selection_prefix
        and right < len(rows)
    ):
        # Bind before the first authoritative graph build.  The deferred
        # prefix is intentionally absent: rows, scope, policy and rule flags
        # determine the graph, while the prefix only selects a verified path.
        prepared_window_bound = prepared_window.bind({
            "stage": "l0_native_graph_and_completion_v2",
            "rule_version": RULE_VERSION,
            "ruleset": selected_l0_ruleset(),
            "symbol": str(symbol),
            "base_level": "L0",
            "endpoint_policy": str(policy),
            "physical_rows": rows,
            "domain_rows": domain,
            "classification_offsets": [int(left), int(right)],
            "tail_scope": tail_scope,
            "rule_flags": {
                "allow_reverse_origin_gate": bool(
                    rule_profile.allow_reverse_origin_gate
                ),
                "protect_origin_prefix": bool(
                    third_bsp_context.protect_origin_prefix
                ),
                "emit_completion_frontier": bool(_emit_completion_frontier),
                "honor_completion_selection_prefix": bool(
                    _honor_completion_selection_prefix
                ),
            },
        })
    from .v70_incremental_prefix import (
        active_v70_prefix_context,
        v70_frozen_completions_enabled,
        v70_full_native_reuse_enabled,
    )

    v70_prefix_ctx = (
        active_v70_prefix_context()
        if (_v70_selection_only or v70_full_native_reuse_enabled())
        else None
    )
    if v70_prefix_ctx is not None and (
        v70_prefix_ctx.policy != policy
        or v70_prefix_ctx.protect_origin_prefix != third_bsp_context.protect_origin_prefix
    ):
        v70_prefix_ctx = None
    if v70_prefix_ctx is not None and third_bsp_context._bsp_reads is None:
        third_bsp_context._formal_center_bounded_role_memo = (
            v70_prefix_ctx.shared_bounded_role_memo
        )
    # Only the native L0 solve and its own isolated event probes participate.
    # The table is never passed to another prefix owner or to an audit lane.
    if (v60_unified_completion_policy and str(base_level).upper() == "L0"
            and not _v70_selection_only and not private_suffix
            and third_bsp_context._bsp_reads is None
            and third_bsp_context._window_role_proofs is None):
        if (prefix_replay_graph_cache() is not None and v70_prefix_ctx is not None
                and v70_full_native_reuse_enabled() and not v70_frozen_completions_enabled()):
            bank = getattr(v70_prefix_ctx, "_historical_role_bank", None)
            if (type(bank) is EventRoleProofs and bank.rule == RULE_VERSION
                    and _native_event_replay(third_bsp_context)):
                third_bsp_context._historical_role_bank = bank
        elif (256 <= len(domain) <= 12288 and active_v70_prefix_context() is None
                and prefix_replay_graph_cache() is None and _native_event_replay(third_bsp_context)):
            bank = EventRoleProofs(rows, RULE_VERSION)
            if bank.sealed is not None:
                third_bsp_context._historical_role_bank = bank
                third_bsp_context._historical_role_writer = True
    v70_pre_sliced = (
        v70_prefix_ctx.slice_raw_graph_for_rows(domain)
        if v70_prefix_ctx is not None
        else None
    )
    initial_raw_candidates: dict[int, list[dict[str, Any]]] | None = None
    initial_raw_diagnostics: dict[str, Any] | None = None
    initial_raw_domain: Sequence[Mapping[str, Any]] | None = None
    initial_raw_domain_indices: tuple[int, ...] = ()
    # A standalone replay builds its OWN raw graph. Never use the
    # surrounding frozen graph, a later time, or another solver's decisions.
    standalone_binding = None
    standalone_snapshot = None
    if (private_suffix and v70_pre_sliced is None and v70_prefix_ctx is None
            and not initial_raw_candidate_reuse_allowed and prepared_window is None
            and not _upper_dependency_graph_only and not _v70_selection_only
            and active_v70_prefix_context() is not None and v70_frozen_completions_enabled()
            and str(base_level).upper() == "L0" and v60_unified_completion_policy
            and rule_profile.allow_reverse_origin_gate is True and not left and right == len(rows)):
        standalone_binding = _standalone_graph_binding(
            domain, rows, third_bsp_context, by_idx, v28_endpoint_proof_cache, policy
        )
    final_raw = None
    if (private_suffix and v70_pre_sliced is None and v70_prefix_ctx is None
            and v60_unified_completion_policy and rule_profile.allow_reverse_origin_gate is True
            and base_level == "L0" and fixed_classification_head is True
            and not left and right == len(rows) and not _upper_dependency_graph_only
            and not _v70_selection_only and not _single_best_only and not window_reuse
            and prepared_window is None and requested_selection_prefix is None
            and _emit_completion_frontier is True and _honor_completion_selection_prefix is True):
        final_raw = _final_raw.project(domain, rows, source, third_bsp_context)
    if final_raw is not None:
        # Independent reverse gate, own selected graph and fresh cold evidence.
        # The private replay consumer observes final_walks only.
        candidates, diagnostics = _apply_reverse_origin_gate_to_raw_candidates(
            domain, _final_raw.read(final_raw), {}, _owns_graph=True,
        )
        initial_raw_domain = domain
    elif v70_pre_sliced is not None and v70_prefix_ctx is not None:
        initial_raw_candidates, initial_raw_diagnostics = v70_pre_sliced
        from .earlier_extreme_boundary import (
            standalone_initial_reverse_gate_required,
        )

        if standalone_initial_reverse_gate_required(domain):
            # Raw source reuse does not remove the standalone classifier's
            # initial reverse-origin gate.  Existing V68/frozen scopes retain
            # their own admission path below.
            candidates, diagnostics = _apply_reverse_origin_gate_to_raw_candidates(
                domain, initial_raw_candidates, {}
            )
        elif fixed_classification_head or tail_scope_resolved:
            candidates = initial_raw_candidates
            diagnostics = {}
        else:
            candidates, _origin_rejections = _filter_reverse_origin_candidates(
                domain, initial_raw_candidates
            )
            diagnostics = {}
        initial_raw_domain = domain
        initial_raw_domain_indices = tuple(int(row["idx"]) for row in domain)
    elif initial_raw_candidate_reuse_allowed or standalone_binding is not None:
        prepared_initial_raw = (
            prepared_window.load("initial_raw_candidate_graph")
            if prepared_window_bound else None
        )
        if (
            type(prepared_initial_raw) is tuple
            and len(prepared_initial_raw) == 2
            and isinstance(prepared_initial_raw[0], Mapping)
            and isinstance(prepared_initial_raw[1], Mapping)
        ):
            initial_raw_candidates, initial_raw_diagnostics = prepared_initial_raw
        else:
            resume = None
            if standalone_binding is not None and not prepared_window_bound:
                from .standalone_raw_replay import independent_raw_prefix
                resume = independent_raw_prefix(
                    domain, rows, third_bsp_context, by_idx, v28_endpoint_proof_cache,
                    policy, active_v70_prefix_context(),
                )
            if resume is None:
                initial_raw_candidates, initial_raw_diagnostics = (
                    build_classifier_candidates(
                        build_candidates,
                        domain,
                        endpoint_policy=policy,
                        third_bsp_context=third_bsp_context,
                        apply_third_bsp_gate=True,
                        _apply_reverse_origin_gate=False,
                        _segment_by_idx=by_idx,
                        _v28_proof_cache=v28_endpoint_proof_cache,
                    )
                )
            else:
                initial_raw_candidates, initial_raw_diagnostics = resume
            if prepared_window_bound:
                prepared_window.store(
                    "initial_raw_candidate_graph",
                    (initial_raw_candidates, initial_raw_diagnostics),
                )
        if standalone_binding is not None:
            try:
                payload = marshal.dumps((initial_raw_candidates, initial_raw_diagnostics), 4)
                if len(payload) <= 12 * 1024 * 1024:
                    standalone_snapshot = payload
                del payload
            except (TypeError, ValueError, OverflowError, RecursionError):
                pass
        candidates, diagnostics = _apply_reverse_origin_gate_to_raw_candidates(
            domain, initial_raw_candidates, initial_raw_diagnostics,
            _owns_graph=standalone_snapshot is not None,
        )
        initial_raw_domain = domain
        initial_raw_domain_indices = tuple(int(row["idx"]) for row in domain)
    else:
        candidates, diagnostics = build_classifier_candidates(
            build_candidates,
            domain,
            endpoint_policy=policy,
            third_bsp_context=third_bsp_context,
            apply_third_bsp_gate=True,
            _segment_by_idx=by_idx,
            _v28_proof_cache=v28_endpoint_proof_cache,
        )
    # Only the dynamic cold-head branch reads this independent snapshot.
    if (not tail_scope_resolved and not fixed_classification_head
            and _allow_cold_short_pending_initialization):
        original_head_candidates = {
            int(start): [dict(candidate) for candidate in options]
            for start, options in candidates.items()
        }
    cold_short_pending_initialization: dict[str, Any] = {
        "policy": COLD_SHORT_PENDING_POLICY,
        "activated": False,
        "reason": "not_evaluated",
    }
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
            _raw_candidates=initial_raw_candidates,
            _raw_diagnostics=initial_raw_diagnostics,
        )
        if _allow_cold_short_pending_initialization:
            cold_short_pending_initialization = (
                _cold_short_pending_initialization_facts(
                    domain,
                    rows[left:],
                    original_head_candidates,
                    tail_scope=tail_scope,
                    fixed_classification_head=fixed_classification_head,
                    endpoint_policy=policy,
                )
            )
        else:
            cold_short_pending_initialization = {
                "policy": COLD_SHORT_PENDING_POLICY,
                "activated": False,
                "reason": "disabled_for_independent_pre_v52_path_reconstruction",
            }
        diagnostics["cold_short_pending_initialization"] = dict(
            cold_short_pending_initialization
        )
        if cold_short_pending_initialization.get("activated") is True:
            first_start = int(
                cold_short_pending_initialization["selected_start_offset"]
            )
            left_anchor = {
                "policy": LEFT_BOUNDARY_POLICY,
                "status": COLD_SHORT_PENDING_STATUS,
                "anchor_start_seg_idx": int(
                    cold_short_pending_initialization["selected_start_seg_idx"]
                ),
                "anchor_price": float(rows[left + first_start]["p1"]),
                "anchor_offset_within_confirmed_domain": int(first_start),
                "head_anchor_original": None,
                "head_anchor_relocated": None,
                "head_anchor_relocation_witness": [],
                "historical_prefix_range": (
                    [int(rows[0]["idx"]), int(rows[left + first_start - 1]["idx"])]
                    if left + first_start
                    else None
                ),
                "relocation_count": 0,
                "eligible_first_candidate_count": 0,
                "scan_stopped_before_unconfirmed_idx": next(
                    (
                        int(row["idx"])
                        for row in rows[left + first_start :]
                        if row.get("is_sure") is False
                    ),
                    None,
                ),
                "selection_uses_suffix_solvability": False,
                "retry_later_anchor_on_partition_failure": False,
                "cold_short_pending_initialization": dict(
                    cold_short_pending_initialization
                ),
            }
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
    if cold_short_pending_initialization.get("activated") is True:
        # Unlike the ordinary completed-head classifier, the selected V52
        # unit is the complete physical suffix.  Keep its trailing unconfirmed
        # atoms in the classification domain so selection and hard-gate audit
        # use the exact same one/two-source range.
        right = len(rows)
        domain = rows[left:right]
        candidates, diagnostics = build_classifier_candidates(
            build_candidates,
            domain,
            endpoint_policy=policy,
            third_bsp_context=third_bsp_context,
            apply_third_bsp_gate=True,
            _segment_by_idx=by_idx,
            _v28_proof_cache=v28_endpoint_proof_cache,
        )
        diagnostics["cold_short_pending_initialization"] = dict(
            cold_short_pending_initialization
        )
        if units and str(units[0].get("unit_type") or "") == "historical_prefix_residual":
            units[0]["unresolved_reason"] = (
                "cold_short_pending_historical_prefix_before_true_origin"
            )
            units[0]["cold_short_pending_initialization"] = dict(
                cold_short_pending_initialization
            )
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
    # A provisional partition from this very input is not frozen history.
    # With no caller-supplied scope, review the complete current classifier
    # domain under the new completion rules.  This does not claim cold/full
    # history authority and does not grant endpoint-search or short-head scope.
    if (tail_scope is None and domain and policy == "legacy_compatible"
            and selected_l0_ruleset() == "ver9"
            and str(base_level).upper() in {"L0", "L1", "L2", "L3"}):
        native_input_indices = [int(r["idx"]) for r in rows[left:]]
        tail_scope = {
            "status": "resolved",
            "classification_domain_start_seg_idx": int(domain[0]["idx"]),
            "window_start_seg_idx": int(domain[0]["idx"]),
            "fixed_prefix_edges": [], "fixed_historical_prefix_units": [],
            "retained_source_edges": [], "errors": [],
            "baseline_window_edges": [{
                "start_seg_idx": int(domain[0]["idx"]),
                "end_seg_idx": int(rows[-1]["idx"]),
                "unit_type": "boundary_pending", "direction": "",
                "basis": "current_unfrozen_classifier_input",
            }],
            "scope_evidence": {
                "source_closure": True,
                "current_unfrozen_classifier_input": True,
                "current_source_segment_indices": native_input_indices,
                "original_tail_completed_walk_count": 0,
                "original_tail_pending_count": 1,
                "retained_source_edge_count": 0,
            },
        }
        tail_scope_resolved = True
    from .joint_endpoint_selection import joint_cold_full_selection_allowed

    qualification_scope_evidence = (tail_scope or {}).get("scope_evidence") or {}
    qualification_graph_reuse_allowed = bool(
        policy == "legacy_compatible"
        and not fixed_classification_head
        and tail_scope_resolved
        and tail_scope is not None
        and str(tail_scope.get("status") or "") == "resolved"
        and (
            qualification_scope_evidence.get("rule_change_rebaseline") is True
            or (
                qualification_scope_evidence.get("cold_full_initialization") is True
                and qualification_scope_evidence.get("new_level") is True
            )
        )
        and qualification_scope_evidence.get("source_closure") is True
        and joint_cold_full_selection_allowed(rows, str(base_level).upper())
        and unpartitioned_full_history_scope(qualification_scope_evidence)
        and not (tail_scope.get("fixed_prefix_edges") or [])
        and not (tail_scope.get("fixed_historical_prefix_units") or [])
        and not (tail_scope.get("retained_source_edges") or [])
        and not (tail_scope.get("errors") or [])
    )
    completion_graph_cache_allowed = bool(
        _emit_completion_frontier
        and policy == "legacy_compatible"
        and not fixed_classification_head
        and tail_scope_resolved
        and tail_scope is not None
        and str(tail_scope.get("status") or "") == "resolved"
        and joint_cold_full_selection_allowed(rows, str(base_level).upper())
        and unpartitioned_full_history_scope(
            tail_scope.get("scope_evidence") or {}
        )
        and not (tail_scope.get("fixed_prefix_edges") or [])
        and not (tail_scope.get("fixed_historical_prefix_units") or [])
        and not (tail_scope.get("retained_source_edges") or [])
        and not (tail_scope.get("errors") or [])
    )
    frozen_frontier_head = bool(
        fixed_classification_head
        and policy == "legacy_compatible"
        and left_anchor.get("policy") == "pending_only_frozen_frontier_head"
    )
    # This exception belongs only to the entire mutable input. Never make a
    # shorter suffix admissible when choosing a completed cut or a history head.
    fixed_origin_wait = None
    if frozen_frontier_head and v60_unified_completion_policy and left == 0 and len(domain) >= 2:
        # The short-input audit also replays this same fixed head in a cold
        # context, explicitly disabling cold-head initialization in that pass.
        if qualification_scope_evidence.get("current_unfrozen_classifier_input") is True or (
            len(rows) == 2 and not _allow_cold_short_pending_initialization
            and qualification_scope_evidence.get("cold_full_initialization") is True
        ):
            fixed_origin_wait = _fixed_origin_break_wait(rows)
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
    reuse_initial_raw_candidates = _same_initial_raw_candidate_domain(
        domain,
        initial_raw_domain,
        initial_raw_domain_indices,
        completion_graph_cache_allowed=(
            completion_graph_cache_allowed
            or (
                prefix_raw_candidate_reuse_active
                and initial_raw_candidate_reuse_allowed
            )
        ),
        raw_candidates_available=(
            initial_raw_candidates is not None
            and initial_raw_diagnostics is not None
        ),
        cold_short_activated=(
            cold_short_pending_initialization.get("activated") is True
        ),
        relocation_count=int(left_anchor.get("relocation_count") or 0),
        first_start=first_start,
    )
    v70_post_span = (
        v70_prefix_ctx.match_sub_domain(domain)
        if v70_prefix_ctx is not None
        else None
    )
    if v70_post_span is not None and v70_prefix_ctx is not None:
        from .v70_incremental_prefix import native_raw_slice_readers
        # A private fixed-head selection has no intervening anchor search,
        # head filtering, relocation, or write to the raw candidates. It
        # selects walks only. Share the single visible read-only projection
        # for this call, keeping independent containers for later filtering.
        # A fresh slice is required after every change to the domain.
        if (_v70_selection_only and frozen_frontier_head
                and v70_pre_sliced is not None and domain is initial_raw_domain
                and initial_raw_candidates is candidates and not first_start
                and _V70_REPLAY_SOURCE_BINDING.get() is not None
                and _v70_native_source_preparation_available()
                and native_raw_slice_readers(v70_prefix_ctx)
                and _native_graph_pipeline_intact()
                and type(third_bsp_context) is L0ThirdBspContext
                and third_bsp_context._bsp_reads is None
                and third_bsp_context._window_role_proofs is None):
            structure_candidates = {k: list(opts) for k, opts in candidates.items()}
            _v27_raw_structure_diagnostics = dict(initial_raw_diagnostics)
        else:
            structure_candidates, _v27_raw_structure_diagnostics = (
                v70_prefix_ctx.slice_raw_graph(v70_post_span[0], v70_post_span[1])
            )
    elif (final_raw is not None and domain is initial_raw_domain and not first_start
            and not left_anchor.get("relocation_count")
            and cold_short_pending_initialization.get("activated") is not True
            and _final_raw.project(domain, rows, source, third_bsp_context) is not None):
        structure_candidates, _v27_raw_structure_diagnostics = _final_raw.read(final_raw), {}
    elif (standalone_snapshot is not None and not first_start
            and not left_anchor.get("relocation_count")
            and cold_short_pending_initialization.get("activated") is not True
            and standalone_binding == _standalone_graph_binding(
                domain, rows, third_bsp_context, by_idx, v28_endpoint_proof_cache, policy
            )):
        structure_candidates, _v27_raw_structure_diagnostics = marshal.loads(standalone_snapshot)
    elif reuse_initial_raw_candidates:
        assert initial_raw_candidates is not None
        assert initial_raw_diagnostics is not None
        structure_candidates = _slice_shifted_raw_candidates(
            initial_raw_candidates, first_start
        )
        _v27_raw_structure_diagnostics = deepcopy(initial_raw_diagnostics)
    else:
        structure_candidates, _v27_raw_structure_diagnostics = (
            build_classifier_candidates(
                build_candidates,
                domain,
                endpoint_policy=policy,
                third_bsp_context=third_bsp_context,
                apply_third_bsp_gate=True,
                _apply_reverse_origin_gate=False,
                _segment_by_idx=by_idx,
                _v28_proof_cache=v28_endpoint_proof_cache,
            )
        )
    private_qualification_source = (
        standalone_binding if standalone_snapshot is not None else None
    )
    standalone_snapshot = standalone_binding = None
    v70_head_prefix_rows: tuple[Mapping[str, Any], ...] = ()
    v70_head_prefix_raw: dict[int, list[dict[str, Any]]] | None = None
    if (
        first_start > 0
        and initial_raw_domain is not None
        and initial_raw_candidates is not None
        and len(initial_raw_domain) >= first_start
    ):
        v70_head_prefix_rows = tuple(initial_raw_domain[:first_start])
        v70_head_prefix_raw = {
            int(s): list(initial_raw_candidates[s])
            for s in range(first_start)
            if s in initial_raw_candidates
        }
    elif (
        first_start > 0
        and left >= first_start
        and not _v70_selection_only
        and str(base_level).upper() == "L0"
        and policy == "legacy_compatible"
        and cold_short_pending_initialization.get("activated") is not True
    ):
        pre_reloc_domain = rows[left - first_start : right]
        v70_head_prefix_rows = tuple(pre_reloc_domain[:first_start])
        v70_head_prefix_raw, _ = build_candidates(
            pre_reloc_domain,
            endpoint_policy=policy,
            third_bsp_context=third_bsp_context,
            apply_third_bsp_gate=True,
            _start_offsets=range(first_start),
            _apply_reverse_origin_gate=False,
            _segment_by_idx=by_idx,
            _v28_proof_cache=v28_endpoint_proof_cache,
        )
    v70_unfiltered_domain_zero_raw = list(structure_candidates.get(0, ()))
    initial_raw_candidates = None
    initial_raw_diagnostics = None
    initial_raw_domain = None
    if not frozen_frontier_head:
        structure_candidates[0] = [
            dict(candidate)
            for candidate in structure_candidates.get(0, ())
            if _left_start_extreme_facts(
                domain, 0, int(candidate["end_offset"])
            )["start_is_directional_extreme"]
        ]
    diagnostics["left_boundary_anchor"] = left_anchor
    if (v60_unified_completion_policy and rule_profile.preserve_non_extreme_front_members
            and _local_terminal_supported(domain, third_bsp_context)):
        terminal_open_index = _TerminalOpenRoles(domain)
        terminal_ddgg_index = _TerminalConflictQueries(domain)
        # Separate nine-role queries exist only outside legacy_compatible.
        terminal_nine_index = None
    else:
        terminal_open_index = V9OpenRolePrefixIndex(
            domain,
            preserve_non_extreme_front_members=(
                rule_profile.preserve_non_extreme_front_members
            ),
        )
        terminal_nine_index = V9NineRoleFeasibilityIndex(
            domain,
            allow_failed_breakout_return=(
                rule_profile.preserve_non_extreme_front_members
            ),
        ) if domain else None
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

    # The early source/scope/rule binding already captured or loaded the full
    # raw graph.  Only a still-valid, unshortened cold domain may extend that
    # same binding to qualification/completion snapshots.  The deferred prefix
    # remains absent and is validated by the unchanged solver below.
    prepared_window_bound = bool(
        prepared_window_bound
        and prepared_window is not None
        and str(base_level).upper() == "L0"
        and qualification_graph_reuse_allowed
        and completion_graph_cache_allowed
        and _emit_completion_frontier
        and _honor_completion_selection_prefix
        and cold_short_pending_initialization.get("activated") is not True
        and right < len(rows)
    )

    prepared_current_qualification = None

    def prepare_qualification():
        nonlocal prepared_current_qualification
        if prepared_current_qualification is not None:
            return marshal.loads(prepared_current_qualification)
        if prepared_window_bound:
            prepared = prepared_window.load("qualification")
            if (
                type(prepared) is tuple
                and len(prepared) == 3
                and isinstance(prepared[0], Mapping)
                and type(prepared[1]) is list
                and type(prepared[2]) is tuple
                and len(prepared[2]) == 3
                and isinstance(prepared[2][0], Mapping)
                and type(prepared[2][1]) is list
                and isinstance(prepared[2][2], Mapping)
            ):
                return prepared
        mode = ""
        if (
            window_reuse is not None
            and qualification_graph_reuse_allowed
            and _emit_completion_frontier
            and _honor_completion_selection_prefix
            and completion_frontier_capture_active(base_level)
            and (
                (requested_selection_prefix is None and edit_window is None)
                or (
                    requested_selection_prefix is not None
                    and edit_window is not None
                    and domain
                    and int(domain[0]["idx"]) < edit_window[0]
                    <= edit_window[1] < int(domain[-1]["idx"])
                )
            )
        ):
            # The qualification graph depends on the physical source and raw
            # candidates. The replacement path is consumed by the later solver.
            mode = window_reuse.bind("qualification", (
                RULE_VERSION, policy, rows, left, right, tail_scope,
                third_bsp_context.protect_origin_prefix, list(structure_candidates.items()),
            ))
            if mode == "reuse" and window_reuse.qualification is not None:
                window_reuse.count("qualification", "reused", len(domain))
                return marshal.loads(window_reuse.qualification)
        qualification_suffix = None
        if qualification_graph_reuse_allowed:
            from .seeded_candidate_rebuild import open_qualification_suffix

            qualification_suffix = open_qualification_suffix(
                domain, structure_candidates, context=third_bsp_context, by_idx=by_idx,
            )
        prefix = qualification_suffix.prefix if qualification_suffix is not None else None
        if prefix is None:
            require_checkpoint("qualification_graphs_resumed", (
                qualification_suffix is not None and qualification_suffix.cut < len(domain)
            ))
        q0, reverse_rejections = _v27_extreme_reverse_filtered_graph(
            domain,
            structure_candidates,
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
            proof_cache=v28_endpoint_proof_cache,
            qualification_suffix=qualification_suffix,
        )
        qualified = _v30_three_seg_strict_successor_qualified_graph(
            domain,
            structure_candidates,
            q0,
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
            proof_cache=v28_endpoint_proof_cache,
            qualification_suffix=qualification_suffix,
        )
        if prefix is not None:
            require_checkpoint("qualification_graphs_resumed", bool(prefix.natural_hits and prefix.v30_hits))
            counts = qualification_suffix.current.run.counts
            counts["qualification_prefix_natural_edges_reused"] += prefix.natural_hits
            counts["qualification_prefix_v30_starts_reused"] += prefix.v30_hits
        result = (q0, reverse_rejections, qualified)
        if qualification_suffix is not None:
            qualification_suffix.capture(q0, reverse_rejections, *qualified, qualification_suffix.rooted)
            prepared_current_qualification = freeze_rebuild_data(result)
        if prepared_window_bound:
            prepared_window.store("qualification", result)
        if mode == "capture":
            window_reuse.qualification = freeze_rebuild_data(result)
        if window_reuse is not None and requested_selection_prefix is not None:
            window_reuse.count("qualification", "built", len(domain))
        return result

    # Capture the native raw input before any Q0/V30 operation. Only the
    # independent call's own graph is eligible. Keep detached bytes locally.
    private_qualification_raw = None
    if private_qualification_source is not None:
        private_qualification_raw = _standalone_qualification_key(structure_candidates)
    v70_qual_reusable = bool(
        v70_post_span is not None
        and v70_prefix_ctx is not None
        and not (
            v70_post_span[0] == 0
            and frozen_frontier_head
            and v70_prefix_ctx.head_start_filtered
        )
    )
    if v70_qual_reusable and v70_post_span is not None and v70_prefix_ctx is not None:
        (
            v29_q0_candidates,
            v27_qualified_structure_candidates,
            v30_qualification_witnesses,
        ) = v70_prefix_ctx.slice_qualification(
            v70_post_span[0], v70_post_span[1]
        )
        v27_reverse_rejections = []
    else:
        v29_q0_candidates, _v29_q0_reverse_rejections, native_qualification = (
            prepare_qualification()
        )
        (
            v27_qualified_structure_candidates,
            v27_reverse_rejections,
            v30_qualification_witnesses,
        ) = native_qualification
        del native_qualification
    fixed_head_prefix_bsp = _fixed_head_confirmed_prefix_third_bsp_follow_facts(
        rows,
        domain,
        structure_candidates,
        fixed_classification_head=fixed_classification_head,
        policy=policy,
    )
    if fixed_head_prefix_bsp is not None:
        fixed_origin_wait = None
    diagnostics["fixed_head_confirmed_prefix_third_bsp_follow"] = (
        {
            key: value for key, value in fixed_head_prefix_bsp.items()
            if key != "candidate"
        }
        if fixed_head_prefix_bsp is not None else None
    )
    v27_qualified_structure_candidates = (
        _inject_confirmed_prefix_third_bsp_follow_qualification(
            v27_qualified_structure_candidates, fixed_head_prefix_bsp
        )
    )
    v30_strict_seed_graph = _v30_q0_survivor_graph(
        v29_q0_candidates, v27_qualified_structure_candidates
    )
    prepared_completion = (
        prepared_window.load("completion_without_terminal_pending")
        if prepared_window_bound
        else None
    )
    prepared_completion_valid = bool(
        isinstance(prepared_completion, Mapping)
        and isinstance(prepared_completion.get("completed"), Mapping)
        and isinstance(prepared_completion.get("confirmations"), Mapping)
        and isinstance(
            prepared_completion.get("member_overlap_boundaries"), Mapping
        )
        and type(prepared_completion.get("qualified_edges")) is list
    )
    prepared_completion_edges = (
        frozenset(
            (int(edge[0]), int(edge[1]))
            for edge in prepared_completion["qualified_edges"]
            if type(edge) is list and len(edge) == 2
        )
        if prepared_completion_valid
        else frozenset()
    )
    completion_reuse_binding: tuple[Any, ...] | None = None
    completion_reuse_input_signature: bytes | None = None
    completion_reuse_source_signature: bytes | None = None
    completion_reuse_full_source_signature: bytes | None = None
    completion_reuse_native_edges: frozenset[tuple[int, int]] = frozenset()
    completion_reuse_output: bytes | None = None
    completion_reuse_boundaries: bytes | None = None

    def completion_reuse_signature(
        qualified_graph: Mapping[int, Sequence[Mapping[str, Any]]],
        reverse_rejections: Sequence[Mapping[str, Any]],
        qualification_witnesses: Mapping[
            tuple[int, int], Mapping[str, Any]
        ],
        strict_graph: Mapping[int, Sequence[Mapping[str, Any]]],
        delayed_reverse_eligible_edges: frozenset[tuple[int, int]],
    ) -> bytes:
        return _private_completion_reuse_payload(
            {
                "rule_version": RULE_VERSION,
                "internal_rebound_boundary_policy": INTERNAL_REBOUND_BOUNDARY_POLICY,
                "qualified_structure_graph": dict(qualified_graph),
                "reverse_rejections": list(reverse_rejections),
                "qualification_witnesses": dict(qualification_witnesses),
                "strict_confirmation_graph": dict(strict_graph),
                "raw_structure_graph": dict(structure_candidates),
                # Native None means every qualified edge. Normalize that default
                # to its exact edge set so the later natural-eligibility input can
                # be compared without weakening the completion call contract.
                "delayed_reverse_eligible_edges": sorted(
                    delayed_reverse_eligible_edges
                ),
                "flags": {
                    "allow_strict_successor_confirmation": bool(
                        rule_profile.allow_strict_successor_confirmation
                    ),
                    "allow_legal_reverse_origin_break_confirmation": bool(
                        rule_profile.allow_legal_reverse_origin_break_confirmation
                    ),
                    "allow_reverse_third_bsp_completion": bool(
                        rule_profile.allow_reverse_third_bsp_completion
                    ),
                    "allow_same_direction_third_bsp_return_completion": bool(
                        rule_profile.allow_same_direction_third_bsp_return_completion
                    ),
                    "allow_origin_prefix_member_overlap_completion": bool(
                        rule_profile.allow_origin_prefix_member_overlap_completion
                    ),
                    "allow_terminal_pending_reverse_confirmation": False,
                    "protect_origin_prefix": bool(
                        third_bsp_context.protect_origin_prefix
                    ),
                    "raw_structure_graph_effective": True,
                    "terminal_physical_end_offset": None,
                    "terminal_pending_allowed_effective": False,
                    "retained_complete_edges": [],
                },
            }
        )

    completion_reuse_scope_evidence = dict(
        (tail_scope or {}).get("scope_evidence") or {}
    )
    completion_reuse_level_allowed = bool(
        str(base_level).upper() in {"L0", "L1", "L2", "L3"}
    )
    completion_reuse_base_allowed = bool(
        completion_reuse_level_allowed
        and selected_l0_ruleset() == "ver9"
        and policy == "legacy_compatible"
        and qualification_graph_reuse_allowed
        and completion_graph_cache_allowed
        and classifier_candidate_graph_cache_active()
        and not fixed_classification_head
        and tail_scope_resolved
        and tail_scope is not None
        and str(tail_scope.get("status") or "") == "resolved"
        and completion_reuse_scope_evidence.get("source_closure") is True
        and unpartitioned_full_history_scope(completion_reuse_scope_evidence)
        and not (tail_scope.get("fixed_prefix_edges") or [])
        and not (tail_scope.get("fixed_historical_prefix_units") or [])
        and not (tail_scope.get("retained_source_edges") or [])
        and not (tail_scope.get("errors") or [])
        and cold_short_pending_initialization.get("activated") is not True
        and right < len(rows)
        and type(third_bsp_context) is L0ThirdBspContext
        and type(v28_endpoint_proof_cache) is _V28EndpointProofCache
        and isinstance(by_idx, Mapping)
        and v28_endpoint_proof_cache.third_bsp_context is third_bsp_context
        and v28_endpoint_proof_cache.segment_by_idx is by_idx
    )
    if completion_reuse_base_allowed and not prepared_completion_valid:
        completion_reuse_native_edges = frozenset(
            (int(start), int(candidate["end_offset"]) + 1)
            for start, options in v27_qualified_structure_candidates.items()
            for candidate in options
        )
        try:
            # Freeze all effective V30 completion inputs before the native call;
            # no mutable graph or witness reference is retained as evidence.
            completion_reuse_input_signature = completion_reuse_signature(
                v27_qualified_structure_candidates,
                v27_reverse_rejections,
                v30_qualification_witnesses,
                v30_strict_seed_graph,
                completion_reuse_native_edges,
            )
            completion_reuse_source_signature = _private_completion_reuse_payload(
                v28_endpoint_proof_cache.source_signature
            )
            # Bind every physical/domain/context/by-index source field and their
            # internal aliases. The smaller proof signature intentionally is not
            # treated as a complete low/high/time/source-content proof.
            completion_reuse_full_source_signature = (
                _private_completion_reuse_payload(
                    {
                        "physical_rows": rows,
                        "domain_rows": domain,
                        "context_rows": third_bsp_context.rows,
                        "segment_by_idx": by_idx,
                    }
                )
            )
            completion_reuse_binding = (
                domain,
                third_bsp_context,
                by_idx,
                v28_endpoint_proof_cache,
                rows,
            )
        except (TypeError, ValueError):
            # A value outside marshal's known codec keeps both original calls.
            completion_reuse_binding = None
    # The fixed-start independent check only reads final walks. In a fully
    # confirmed, unfrozen scope starting at the first source the scoped solver
    # replaces the preliminary graph and path unconditionally. Skip those
    # discarded builds, just as in the native replay, without changing the
    # search width, initial reverse gate, suffix, or scoped confirmation pass.
    standalone_scoped = bool(
        private_suffix and not _upper_dependency_graph_only and not _v70_selection_only
        and base_level == "L0" and selected_l0_ruleset() == "ver9"
        and policy == "legacy_compatible" and tail_scope_resolved and tail_scope
        and domain and len(domain) == len(rows) and right == len(rows)
        and all(row.get("is_sure") is True for row in rows)
        and tail_scope.get("window_start_seg_idx") == int(domain[0]["idx"])
        and completion_reuse_scope_evidence.get("source_closure") is True
        and (completion_reuse_scope_evidence.get("current_unfrozen_classifier_input") is True
             or unpartitioned_full_history_scope(completion_reuse_scope_evidence))
        and not tail_scope.get("fixed_prefix_edges") and not tail_scope.get("errors")
        and not tail_scope.get("fixed_historical_prefix_units")
        and not tail_scope.get("retained_source_edges") and not fixed_head_prefix_bsp
        and not prepared_window_bound and not prepared_completion_valid
        and not cold_short_pending_initialization.get("activated")
        and requested_selection_prefix is None and window_reuse is None
        and third_bsp_context._bsp_reads is None
    )
    v70_fast_scoped_skip_v24 = bool(
        (single_best_only_effective or standalone_scoped)
        and tail_scope_resolved
        and policy == "legacy_compatible"
        and domain
    )
    # Unfrozen native scopes below always derive the definitive graph from
    # the verified window. Neither preliminary completion pass supplies the
    # V24 baseline (it uses the raw gated candidates), and that baseline
    # must still be computed. Do not remove prepared data, tracked reads,
    # retained history, or a completion product that the scope would consume.
    from .search_runtime import current_search_runtime
    defer_completion_to_scope = bool(
        not v70_fast_scoped_skip_v24 and v60_unified_completion_policy
        and tail_scope_resolved and domain and tail_scope
        and str(base_level).upper() in {"L0", "L1", "L2", "L3"}
        and not fixed_head_prefix_bsp and not cold_short_pending_initialization.get("activated")
        and not prepared_window_bound and not prepared_completion_valid
        and not completion_reuse_base_allowed and completion_reuse_binding is None
        and requested_selection_prefix is None and window_reuse is None
        and edit_window is None and v70_prefix_ctx is None
        and tail_scope.get("window_start_seg_idx") == domain[0]["idx"]
        and completion_reuse_scope_evidence.get("source_closure") is True
        and (completion_reuse_scope_evidence.get("current_unfrozen_classifier_input") is True
             or unpartitioned_full_history_scope(completion_reuse_scope_evidence))
        and not tail_scope.get("fixed_prefix_edges") and not tail_scope.get("errors")
        and not tail_scope.get("fixed_historical_prefix_units")
        and not tail_scope.get("retained_source_edges")
        and type(third_bsp_context) is L0ThirdBspContext
        and third_bsp_context._bsp_reads is None and third_bsp_context._window_role_proofs is None
        and current_search_runtime() is None and _v70_native_source_preparation_available()
        and _native_frontier_methods(third_bsp_context)
        and _native_graph_pipeline_intact()
        and all(type(row) is dict and type(row.get("idx")) is int
                and row["idx"] == domain[0]["idx"] + pos and row.get("is_sure") is True
                for pos, row in enumerate(domain))
    )
    v70_pre_frozen_edges = None
    v70_pre_frozen_v47 = None
    v70_pre_frozen_aux = None
    if (
        not v70_fast_scoped_skip_v24
        and not prepared_completion_valid
        and not prepared_window_bound
        and completion_reuse_binding is None
        and v70_qual_reusable
        and v70_post_span is not None
        and v70_prefix_ctx is not None
        and v70_frozen_completions_enabled()
    ):
        v70_pre_frozen_edges, v70_pre_frozen_v47, v70_pre_frozen_aux = (
            v70_prefix_ctx.build_frozen_completions_with_aux(
                v70_post_span[0], v70_post_span[1]
            )
        )
    v47_member_overlap_boundaries: dict[
        tuple[int, int], dict[str, Any]
    ] = {}
    if v70_fast_scoped_skip_v24 or defer_completion_to_scope:
        v27_completed_candidates = {}
        v27_completion_confirmations = {}
    elif (
        (single_best_only_effective or v70_pre_frozen_edges is not None)
        and enable_pending_reverse_v39
        and right == len(rows)
        and not fixed_head_prefix_bsp
        and not prepared_window_bound
        and completion_reuse_binding is None
    ):
        v27_completed_candidates = {}
        v27_completion_confirmations = {}
    elif prepared_completion_valid:
        v27_completed_candidates = prepared_completion["completed"]
        v27_completion_confirmations = prepared_completion["confirmations"]
        v47_member_overlap_boundaries.update(
            prepared_completion["member_overlap_boundaries"]
        )
    else:
        v27_completed_candidates, v27_completion_confirmations = (
            _cached_v27_completed_candidate_graph(
                domain,
                v27_qualified_structure_candidates,
                cache_allowed=completion_graph_cache_allowed,
                cache_stage="native_without_terminal_pending",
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
                raw_structure_graph=structure_candidates,
                third_bsp_context=third_bsp_context,
                segment_by_idx=by_idx,
                proof_cache=v28_endpoint_proof_cache,
                member_overlap_boundary_sink=v47_member_overlap_boundaries,
                v70_frozen_edges=v70_pre_frozen_edges,
                v70_frozen_v47=v70_pre_frozen_v47,
                v70_frozen_aux=v70_pre_frozen_aux,
            )
        )
        if prepared_window_bound:
            prepared_window.store(
                "completion_without_terminal_pending",
                {
                    "completed": v27_completed_candidates,
                    "confirmations": v27_completion_confirmations,
                    "member_overlap_boundaries": (
                        v47_member_overlap_boundaries
                    ),
                    "qualified_edges": [
                        [int(start), int(candidate["end_offset"]) + 1]
                        for start, options in sorted(
                            v27_qualified_structure_candidates.items()
                        )
                        for candidate in options
                    ],
                },
            )
    if completion_reuse_binding is not None:
        try:
            completion_reuse_output = _private_completion_reuse_payload(
                (v27_completed_candidates, v27_completion_confirmations)
            )
            completion_reuse_boundaries = _private_completion_reuse_payload(
                v47_member_overlap_boundaries
            )
        except (TypeError, ValueError):
            completion_reuse_binding = None

    v27_completed_candidates, v27_completion_confirmations = (
        _inject_confirmed_prefix_third_bsp_follow_completion(
            v27_completed_candidates,
            v27_completion_confirmations,
            v27_qualified_structure_candidates,
            fixed_head_prefix_bsp,
            domain,
        )
    )

    def entry_tail_mandatory_edges() -> frozenset[tuple[int, int]]:
        completed_edges = {
            (int(start), int(candidate["end_offset"]) + 1)
            for start, options in v27_completed_candidates.items()
            for candidate in options
        }
        return frozenset(
            (int(edge[0]), int(edge[1]))
            for edge, witness in v47_member_overlap_boundaries.items()
            if edge in completed_edges
            and str(witness.get("confirmation_channel") or "")
            == "entry_tail_reference_third_bsp"
            and str(witness.get("hard_cut_kind") or "")
            == "reached_legal_entry_tail_reference"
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
                allow_failed_breakout_return=(
                    rule_profile.preserve_non_extreme_front_members
                ),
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
        if policy != "legacy_compatible" and len(known) >= 5 and len(known) % 2:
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

    def v26_physical_terminal_allowed(start: int, *, observe_break: bool = False) -> bool:
        """Run V27-qualified physical-suffix hard gates before selection."""
        if not observe_break and start in v26_terminal_cache:
            return v26_terminal_cache[start]
        if (
            start == 0
            and fixed_head_prefix_bsp is not None
            and fixed_head_prefix_bsp["status"] == "wait"
        ):
            v26_terminal_cache[start] = True
            return True
        if (
            v70_post_span is not None
            and v70_prefix_ctx is not None
            and cold_short_pending_initialization.get("activated") is not True
            and v70_post_span[1]
            >= v70_prefix_ctx.open_role_dead_at[v70_post_span[0] + start]
        ):
            v26_terminal_cache[start] = False
            return False
        known = domain[start:]
        physical_tail = rows[left + start :]
        if (
            start == 3
            and fixed_head_prefix_bsp is not None
            and fixed_head_prefix_bsp["status"] == "ready"
        ):
            replay = classify_l0_whole_priority(
                physical_tail,
                symbol=symbol,
                base_level=base_level,
                endpoint_policy=policy,
                fixed_classification_head=True,
                _allow_cold_short_pending_initialization=False,
                _emit_completion_frontier=False,
                _honor_completion_selection_prefix=False,
            )
            replay_units = list(replay.get("final_units") or [])
            replay_allowed = bool(
                len(replay_units) == 1
                and str(replay_units[0].get("unit_type") or "")
                == "boundary_pending"
                and [int(value) for value in replay_units[0].get("segment_indices") or []]
                == [int(row["idx"]) for row in physical_tail]
            )
            v26_terminal_cache[start] = replay_allowed
            return replay_allowed
        cold_short_pending_at_selected_head = bool(
            cold_short_pending_initialization.get("activated") is True
            and start == 0
            and 1 <= len(known) <= 2
            and [int(row["idx"]) for row in known]
            == [
                int(value)
                for value in cold_short_pending_initialization.get(
                    "selected_segment_indices"
                )
                or []
            ]
        )
        # This count was already built from the same immutable domain when
        # admitting candidates.  The usual confirmed suffix needs no repeated
        # first-false search and no second scan of every source atom.
        known_all_confirmed = (
            unconfirmed_prefix[-1] == unconfirmed_prefix[start]
            if type(start) is int and 0 <= start <= len(domain)
            else not any(row.get("is_sure") is False for row in known)
        )
        if known_all_confirmed:
            source_confirmation_valid = True
        else:
            first_unconfirmed = next(
                (
                    position
                    for position, row in enumerate(known)
                    if row.get("is_sure") is False
                ),
                len(known),
            )
            source_confirmation_valid = not any(
                row.get("is_sure") is not False
                for row in known[first_unconfirmed:]
            )
        allowed = bool(known) and (
            known_all_confirmed
            or (
                cold_short_pending_at_selected_head
                and source_confirmation_valid
            )
        )
        origin_uses_known_domain = bool(
            known
            and not cold_short_pending_at_selected_head
            and (start > 0 or len(known) >= 3)
        )
        origin_check_rows = known if origin_uses_known_domain else physical_tail
        indexed_origin_domain = (
            origin_uses_known_domain
            and type(start) is int
            and 0 <= start < len(domain)
        )
        if (
            allowed
            and rule_profile.require_extreme_forming_origin
            and origin_check_rows
            and not observe_break
            and not _candidate_start_is_directional_p1_p2_extreme(
                domain if indexed_origin_domain else origin_check_rows,
                {
                    "start_offset": start if indexed_origin_domain else 0,
                    "end_offset": len(domain) - 1 if indexed_origin_domain else len(origin_check_rows) - 1,
                    "direction": str(origin_check_rows[0].get("direction") or ""),
                },
                proof_cache=v28_endpoint_proof_cache if indexed_origin_domain else None,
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
                allow_failed_breakout_return=(
                    rule_profile.preserve_non_extreme_front_members
                ),
            ) is not None
        ):
            allowed = False
        if allowed and policy != "legacy_compatible" and len(known) >= 5 and len(known) % 2:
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
                    _open_role_observation=True,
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
                        _open_role_observation=True,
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
                and known
                and stable_terminal_unabsorbable_ddgg_witness(
                    known,
                    allow_failed_breakout_return=(
                        rule_profile.preserve_non_extreme_front_members
                    ),
                )
                is not None
            ):
                allowed = False
            if (
                allowed
                and policy != "legacy_compatible"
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
                    _open_role_observation=True,
                )
                if roles.get("valid") and _l0_v2_hard_structure_violations(
                    {"segment_indices": [int(row["idx"]) for row in physical_tail]},
                    segment_by_idx=by_idx,
                    policy="ver9",
                    role_payload=roles,
                    _open_role_observation=True,
                ):
                    allowed = False
            if (
                allowed
                and rule_profile.prefer_long_forming_tail
                and not (
                    start == 3
                    and fixed_head_prefix_bsp is not None
                    and fixed_head_prefix_bsp["status"] == "ready"
                )
                and not _forming_tail_third_bsp_facts(
                physical_tail,
                third_bsp_context=third_bsp_context,
                preserve_non_extreme_front_members=True,
                )["passed"]
            ):
                allowed = False
        if not observe_break:
            v26_terminal_cache[start] = bool(allowed)
        return bool(allowed)

    terminal_completion_cache_context = {
        "schema": "v54_terminal_completion_context_v1",
        "symbol": str(symbol),
        "base_level": str(base_level).upper(),
        "policy": str(policy),
        "physical_rows": [dict(row) for row in rows],
        "domain_rows": [dict(row) for row in domain],
        "classification_left_offset": int(left),
        "classification_right_offset": int(right),
        "physical_row_count": len(rows),
        "cold_short_pending_initialization": deepcopy(
            cold_short_pending_initialization
        ),
        "rule_profile_terminal_flags": {
            "require_extreme_forming_origin": bool(
                rule_profile.require_extreme_forming_origin
            ),
            "preserve_non_extreme_front_members": bool(
                rule_profile.preserve_non_extreme_front_members
            ),
            "prefer_long_forming_tail": bool(
                rule_profile.prefer_long_forming_tail
            ),
        },
    }

    if (not v70_fast_scoped_skip_v24 and not defer_completion_to_scope
            and enable_pending_reverse_v39 and right == len(rows)):
        v27_completed_candidates, v27_completion_confirmations = (
            _cached_v27_completed_candidate_graph(
                domain,
                v27_qualified_structure_candidates,
                cache_allowed=completion_graph_cache_allowed,
                cache_stage="native_with_terminal_pending",
                terminal_context=terminal_completion_cache_context,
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
                terminal_memo=v26_terminal_cache,
                third_bsp_context=third_bsp_context,
                segment_by_idx=by_idx,
                proof_cache=v28_endpoint_proof_cache,
                member_overlap_boundary_sink=v47_member_overlap_boundaries,
                v70_frozen_edges=v70_pre_frozen_edges,
                v70_frozen_v47=v70_pre_frozen_v47,
                v70_frozen_aux=v70_pre_frozen_aux,
            )
        )

    formed_live_cache: dict[tuple[int, int], bool] = {}
    waiting_tail_evidence: dict[tuple[int, int], dict[str, Any]] = {}

    def v26_formed_live_allowed(
        start: int, candidate: Mapping[str, Any]
    ) -> bool:
        """A legal live shape, optionally followed by a verified waiting tail."""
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
        if (
            policy == "legacy_compatible"
            and end + 1 < len(domain)
            and right == len(rows)
            and v26_physical_terminal_allowed(start)
        ):
            hold = _formed_live_waiting_tail_evidence(
                domain, start, candidate, third_bsp_context=third_bsp_context,
                allow_multiple_waiting=True,
            )
            if hold is not None:
                waiting_tail_evidence[key] = hold
                allowed = True
        formed_live_cache[key] = allowed
        return allowed

    prepared_baseline = (
        prepared_window.load("baseline_path")
        if prepared_window_bound
        else None
    )
    if v70_fast_scoped_skip_v24:
        terminal_solution_found = False
        path = PartitionPath((), len(domain), 0, 0)
    elif (
        isinstance(prepared_baseline, Mapping)
        and type(prepared_baseline.get("terminal_solution_found")) is bool
        and type(prepared_baseline.get("path")) is tuple
        and len(prepared_baseline["path"]) == 4
    ):
        terminal_solution_found = prepared_baseline[
            "terminal_solution_found"
        ]
        path = PartitionPath(*prepared_baseline["path"])
    else:
        v24_path = minimum_completed_prefix_path(
            len(domain), candidates, terminal_allowed=terminal_allowed,
            source_domain=domain,
        )
        terminal_solution_found = v24_path is not None
        path = v24_path
        if path is None:
            # Keep an explicit failed suffix if no legal forming interpretation
            # exists. Never hide historical hard conflicts in a giant pending.
            path = _furthest_completed_prefix_path(len(domain), candidates)
        if prepared_window_bound:
            prepared_window.store(
                "baseline_path",
                {
                    "terminal_solution_found": terminal_solution_found,
                    "path": (
                        path.edges,
                        path.unresolved_segment_count,
                        path.walk_count,
                        path.endpoint_penalty,
                    ),
                },
            )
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
    requested_v70_required_pairs: tuple[
        tuple[tuple[int, int], tuple[int, int]], ...
    ] = ()
    solve_scoped_window = None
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
    cold_unconfirmed_domain_is_empty = bool(
        tail_scope is not None
        and str(tail_scope.get("status") or "") == "new_level"
        and (tail_scope.get("scope_evidence") or {}).get(
            "cold_full_initialization"
        ) is True
        and policy == "legacy_compatible"
        and not fixed_classification_head
        and not tail_scope.get("fixed_prefix_edges")
        and not tail_scope.get("fixed_historical_prefix_units")
        and not tail_scope.get("retained_source_edges")
        and not tail_scope.get("errors")
        and rows
        and not domain
        and all(row.get("is_sure") is False for row in rows)
        and (
            (
                len(units) == 1
                and units[0].get("unit_type") == "boundary_pending"
                and units[0].get("segment_indices")
                == [int(row["idx"]) for row in rows]
            )
            or (
                len(units) == 2
                and units[0].get("unit_type") == "historical_prefix_residual"
                and units[1].get("unit_type") == "boundary_pending"
                and [
                    *(units[0].get("segment_indices") or []),
                    *(units[1].get("segment_indices") or []),
                ]
                == [int(row["idx"]) for row in rows]
            )
        )
    )
    v70_bsp_memo: dict[Any, Any] | None = None
    pre_v70_ctx: Any = None
    active_v70_forced_additions: list[dict[str, Any]] = []
    pre_solve_v27_qualified = v27_qualified_structure_candidates
    pre_solve_v27_completed = v27_completed_candidates
    pre_solve_v27_confirmations = dict(v27_completion_confirmations)
    if cold_unconfirmed_domain_is_empty:
        # The existing all-unconfirmed branch already checked the physical
        # origin and retained the entire input as pending. There is no
        # confirmed domain to partition, rather than an unresolved partition.
        tail_window_optimization.update(
            status="unchanged",
            reason="no_confirmed_source_domain",
        )
    elif tail_scope is not None and not tail_scope_resolved:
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
        # This private standalone replay has already built Q0 and V30 from
        # its own current raw graph. No physical, retained, or fixed edges
        # have been supplied between the two calls. Preserve solver order.
        standalone_same_qualification = bool(
            standalone_scoped and private_qualification_source is not None
            and private_qualification_raw is not None
            and not scope_errors and not retained_complete_edges
            and v26_window_start == 0 and not fixed_head_prefix_bsp
            and not prepared_window_bound and not prepared_completion_valid
            and not v70_qual_reusable and not v70_prefix_ctx
            and _native_graph_pipeline_intact()
            and _native_frontier_methods(third_bsp_context)
            and all(globals().get(k) is fn and fn.__code__ is code
                    for k, (fn, code) in _V70_NATIVE_GRAPH_IDENTITIES.items())
            and private_qualification_raw == _standalone_qualification_key(structure_candidates)
            and private_qualification_source == _standalone_graph_binding(
                domain, rows, third_bsp_context, by_idx, v28_endpoint_proof_cache, policy
            )
        )
        private_qualification_source = private_qualification_raw = None
        if (
            (v70_qual_reusable or standalone_same_qualification)
            and not retained_complete_edges
        ):
            v29_natural_qualified_candidates = v27_qualified_structure_candidates
            v29_natural_qualified_edges = frozenset(
                (int(start), int(candidate["end_offset"]) + 1)
                for start, options in v29_natural_qualified_candidates.items()
                for candidate in options
            )
        else:
            v29_q0_candidates, _v29_q0_reverse_rejections, natural_qualification_result = (
                prepare_qualification()
            )
            (
                v29_natural_qualified_candidates,
                _v30_natural_reverse_rejections,
                _v30_natural_qualification_witnesses,
            ) = natural_qualification_result
            v29_natural_qualified_edges = frozenset(
                (int(start), int(candidate["end_offset"]) + 1)
                for start, options in v29_natural_qualified_candidates.items()
                for candidate in options
            )
            if (
                qualification_graph_reuse_allowed
                and not retained_complete_edges
                and not scope_errors
            ):
                (
                    v27_qualified_structure_candidates,
                    v27_reverse_rejections,
                    v30_qualification_witnesses,
                ) = _independent_v30_qualification_result(
                    natural_qualification_result
                )
            else:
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
        v27_qualified_structure_candidates = (
            _inject_confirmed_prefix_third_bsp_follow_qualification(
                v27_qualified_structure_candidates, fixed_head_prefix_bsp
            )
        )
        v30_strict_seed_graph = _v30_q0_survivor_graph(
            v29_q0_candidates, v27_qualified_structure_candidates
        )
        completion_result_reused = bool(
            prepared_window_bound
            and prepared_completion_valid
            and completion_graph_cache_allowed
            and qualification_graph_reuse_allowed
            and not retained_complete_edges
            and not scope_errors
            and v26_window_start == 0
            and cold_short_pending_initialization.get("activated") is not True
            and right < len(rows)
            and not v26_terminal_cache
            and prepared_completion_edges == v29_natural_qualified_edges
        )
        if (
            not completion_result_reused
            and completion_reuse_base_allowed
            and completion_reuse_binding is not None
            and completion_reuse_input_signature is not None
            and completion_reuse_source_signature is not None
            and completion_reuse_full_source_signature is not None
            and completion_reuse_output is not None
            and completion_reuse_boundaries is not None
            and completion_graph_cache_allowed
            and classifier_candidate_graph_cache_active()
            and qualification_graph_reuse_allowed
            and not retained_complete_edges
            and not scope_errors
            and v26_window_start == 0
            and cold_short_pending_initialization.get("activated") is not True
            and right < len(rows)
            and not v26_terminal_cache
            and domain is completion_reuse_binding[0]
            and third_bsp_context is completion_reuse_binding[1]
            and by_idx is completion_reuse_binding[2]
            and v28_endpoint_proof_cache is completion_reuse_binding[3]
            and rows is completion_reuse_binding[4]
            and v28_endpoint_proof_cache.third_bsp_context is third_bsp_context
            and v28_endpoint_proof_cache.segment_by_idx is by_idx
            and completion_reuse_native_edges == v29_natural_qualified_edges
        ):
            try:
                current_source_signature = _private_completion_reuse_payload(
                    v28_endpoint_proof_cache.source_signature
                )
                current_full_source_signature = _private_completion_reuse_payload(
                    {
                        "physical_rows": rows,
                        "domain_rows": domain,
                        "context_rows": third_bsp_context.rows,
                        "segment_by_idx": by_idx,
                    }
                )
                current_input_signature = completion_reuse_signature(
                    v27_qualified_structure_candidates,
                    v27_reverse_rejections,
                    v30_qualification_witnesses,
                    v30_strict_seed_graph,
                    v29_natural_qualified_edges,
                )
                if (
                    current_source_signature == completion_reuse_source_signature
                    and current_full_source_signature
                    == completion_reuse_full_source_signature
                    and current_input_signature == completion_reuse_input_signature
                ):
                    restored_output = marshal.loads(completion_reuse_output)
                    restored_boundaries = marshal.loads(
                        completion_reuse_boundaries
                    )
                    if (
                        type(restored_output) is tuple
                        and len(restored_output) == 2
                        and isinstance(restored_output[0], Mapping)
                        and isinstance(restored_output[1], Mapping)
                        and isinstance(restored_boundaries, Mapping)
                    ):
                        (
                            v27_completed_candidates,
                            v27_completion_confirmations,
                        ) = restored_output
                        v47_member_overlap_boundaries.clear()
                        v47_member_overlap_boundaries.update(restored_boundaries)
                        completion_result_reused = True
            except (EOFError, TypeError, ValueError):
                # Unknown marshal input or a non-decodable private snapshot uses
                # the unchanged tail call. Classification exceptions are not caught.
                completion_result_reused = False
        v70_frozen_edges = None
        v70_frozen_v47 = None
        v70_frozen_aux = None
        v27_pre_barrier_snapshot: dict[str, Any] = {}
        local_span_reasons_cache: dict[tuple[int, int, int], list[str]] = {}
        local_full_tail_reasons_cache: dict[
            tuple[int, int, int, int, int, int], list[str]
        ] = {}
        if not completion_result_reused:
            if (
                v70_qual_reusable
                and v70_post_span is not None
                and v70_prefix_ctx is not None
                and not retained_complete_edges
                and v70_frozen_completions_enabled()
            ):
                v70_frozen_edges, v70_frozen_v47, v70_frozen_aux = (
                    v70_prefix_ctx.build_frozen_completions_with_aux(
                        v70_post_span[0], v70_post_span[1]
                    )
                )
            elif (
                v70_prefix_ctx is not None
                and not retained_complete_edges
            ):
                v70_frozen_aux = {
                    "shared_span_reasons_cache": v70_prefix_ctx.shared_span_reasons_cache,
                    "shared_full_tail_reasons_cache": v70_prefix_ctx.shared_full_tail_reasons_cache,
                }
            elif not retained_complete_edges:
                v70_frozen_aux = {
                    "shared_span_reasons_cache": local_span_reasons_cache,
                    "shared_full_tail_reasons_cache": local_full_tail_reasons_cache,
                }
            v27_completed_candidates, v27_completion_confirmations = (
                _cached_v27_completed_candidate_graph(
                    domain,
                    v27_qualified_structure_candidates,
                    cache_allowed=bool(
                        completion_graph_cache_allowed
                        and not retained_complete_edges
                    ),
                    cache_stage="tail_scope_with_retained_edges",
                    terminal_context=terminal_completion_cache_context,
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
                    terminal_memo=v26_terminal_cache,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                    member_overlap_boundary_sink=(
                        v47_member_overlap_boundaries
                    ),
                    v70_frozen_edges=v70_frozen_edges,
                    v70_frozen_v47=v70_frozen_v47,
                    v70_frozen_aux=v70_frozen_aux,
                    _pre_barrier_snapshot_sink=v27_pre_barrier_snapshot,
                )
            )
        v27_completed_candidates, v27_completion_confirmations = (
            _inject_confirmed_prefix_third_bsp_follow_completion(
                v27_completed_candidates,
                v27_completion_confirmations,
                v27_qualified_structure_candidates,
                fixed_head_prefix_bsp,
                domain,
            )
        )
        v26_terminal_cache.clear()
        formed_live_cache.clear()
        waiting_tail_evidence.clear()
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
                with suspend_completion_selection_controls(base_level):
                    replayed_v70 = classify_l0_whole_priority(
                        deepcopy(source),
                        symbol=symbol,
                        base_level=base_level,
                        endpoint_policy=policy,
                        fixed_classification_head=fixed_classification_head,
                        _emit_completion_frontier=False,
                        _v70_selection_only=True,
                    )
                replayed_v70_additions = _remap_earlier_extreme_additions(
                    replayed_v70.get("all_additions") or [],
                    replay_domain_indices=(
                        replayed_v70.get("domain_indices") or []
                    ),
                    domain=domain,
                )
                requested_v70_required_pairs = _validated_requested_v70_pairs(
                    requested_selection_prefix,
                    replayed_v70_additions,
                )
                if replayed_v70_additions:
                    (
                        v27_qualified_structure_candidates,
                        v27_completed_candidates,
                        v27_completion_confirmations,
                    ) = _inject_earlier_extreme_additions_copy_on_write(
                        v27_qualified_structure_candidates,
                        v27_completed_candidates,
                        v27_completion_confirmations,
                        replayed_v70_additions,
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
            from_history_start = bool(
                unpartitioned_full_history_scope(tail_scope.get("scope_evidence") or {})
                and not fixed_prefix
                and not retained_complete_edges
                and not (tail_scope.get("fixed_prefix_edges") or [])
                and not (tail_scope.get("fixed_historical_prefix_units") or [])
                and not (tail_scope.get("retained_source_edges") or [])
                and not (tail_scope.get("errors") or [])
            )

            active_v70_forced_additions.clear()
            pre_solve_v27_qualified = v27_qualified_structure_candidates
            pre_solve_v27_completed = v27_completed_candidates
            pre_solve_v27_confirmations = dict(v27_completion_confirmations)

            def rebuild_confirmed_bsp_graph(barriers):
                nonlocal v27_completed_candidates
                nonlocal v27_completion_confirmations
                rebuilt, rebuilt_confirmations = (
                    _cached_v27_completed_candidate_graph(
                        domain,
                        v27_qualified_structure_candidates,
                        cache_allowed=bool(
                            completion_graph_cache_allowed
                            and not retained_complete_edges
                        ),
                        cache_stage="confirmed_bsp_constrained_rescue",
                        terminal_context=terminal_completion_cache_context,
                        retained_complete_edges=frozenset(
                            retained_complete_edges
                        ),
                        allow_strict_successor_confirmation=(
                            rule_profile.allow_strict_successor_confirmation
                        ),
                        delayed_reverse_eligible_edges=(
                            v29_natural_qualified_edges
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
                            enable_pending_reverse_v39 and right == len(rows)
                        ),
                        raw_structure_graph=structure_candidates,
                        terminal_physical_end_offset=(
                            len(domain) - 1 if right == len(rows) else None
                        ),
                        terminal_pending_allowed=v26_physical_terminal_allowed,
                        terminal_memo=v26_terminal_cache,
                        third_bsp_context=third_bsp_context,
                        segment_by_idx=by_idx,
                        proof_cache=v28_endpoint_proof_cache,
                        member_overlap_boundary_sink=(
                            v47_member_overlap_boundaries
                        ),
                        completion_barriers=barriers,
                        v70_frozen_edges=v70_frozen_edges,
                        v70_frozen_v47=v70_frozen_v47,
                        v70_frozen_aux=v70_frozen_aux,
                        _pre_barrier_snapshot=(
                            v27_pre_barrier_snapshot
                            if v27_pre_barrier_snapshot.get("ready") is True
                            else None
                        ),
                    )
                )
                rebuilt, rebuilt_confirmations = (
                    _inject_confirmed_prefix_third_bsp_follow_completion(
                        rebuilt,
                        rebuilt_confirmations,
                        v27_qualified_structure_candidates,
                        fixed_head_prefix_bsp,
                        domain,
                    )
                )
                from .confirmed_reverse_bsp_boundary import (
                    completed_without_crossing,
                )
                rebuilt = completed_without_crossing(rebuilt, barriers)
                rebuilt_edges = {
                    (int(start), int(candidate["end_offset"]) + 1)
                    for start, options in rebuilt.items()
                    for candidate in options
                }
                rebuilt_confirmations = {
                    edge: witness
                    for edge, witness in rebuilt_confirmations.items()
                    if edge in rebuilt_edges
                }
                if active_v70_forced_additions:
                    barrier_set = {
                        (int(b_start), int(b_end)) for b_start, b_end in barriers
                    }
                    compatible_v70 = [
                        addition
                        for addition in active_v70_forced_additions
                        if not any(
                            int(addition["left_edge"][0]) < b_end
                            and b_start < int(addition["right_edge"][1])
                            and (b_start, b_end)
                            not in {
                                (
                                    int(addition["left_edge"][0]),
                                    int(addition["left_edge"][1]),
                                ),
                                (
                                    int(addition["right_edge"][0]),
                                    int(addition["right_edge"][1]),
                                ),
                            }
                            for b_start, b_end in barrier_set
                        )
                    ]
                    if compatible_v70:
                        (
                            _ignored_q,
                            rebuilt,
                            rebuilt_confirmations,
                        ) = _inject_earlier_extreme_additions_copy_on_write(
                            v27_qualified_structure_candidates,
                            rebuilt,
                            rebuilt_confirmations,
                            compatible_v70,
                        )
                v27_completed_candidates = rebuilt
                v27_completion_confirmations = rebuilt_confirmations
                return rebuilt, rebuilt_confirmations

            def raw_frontier_allowed(start: int) -> bool:
                # The observation can never qualify a live shape or a completion
                # witness, and yields to every existing completed first edge.
                observe = start == 0 and fixed_origin_wait is not None and not v27_completed_candidates.get(0)
                return v26_physical_terminal_allowed(start, observe_break=observe)

            def solve_scoped_window(prefix_offsets):
                return _v26_structural_completion_path(
                    len(domain),
                    v27_completed_candidates,
                    structure_candidates=v27_qualified_structure_candidates,
                    domain=domain,
                    window_start=int(v26_window_start),
                    prior_direction=prior_direction,
                    formed_live_allowed=v26_formed_live_allowed,
                    raw_pending_allowed=(raw_frontier_allowed if fixed_origin_wait is not None
                                         else v26_physical_terminal_allowed),
                    retained_complete_edges=frozenset(retained_complete_edges),
                    member_overlap_completed_edges=frozenset(
                        v47_member_overlap_boundaries
                    ),
                    mandatory_completed_edges=entry_tail_mandatory_edges(),
                    confirmed_bsp_level=base_level if v60_unified_completion_policy else None,
                    bsp_replay_from_history_start=from_history_start,
                    confirmed_bsp_graph_rebuild=(
                        rebuild_confirmed_bsp_graph
                        if v60_unified_completion_policy
                        else None
                    ),
                    completion_confirmation_sink=(
                        v27_completion_confirmations
                    ),
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                    candidates_already_endpoint_qualified=True,
                    structure_domain_reaches_physical_tail=right == len(rows),
                    prefer_long_forming_tail=rule_profile.prefer_long_forming_tail,
                    formed_live_tail_mode="structural",
                    selection_prefix=prefix_offsets,
                    path_origin_quality_first=from_history_start,
                    _single_best_only=single_best_only_effective,
                    _private_replay_selection=bool(_v70_selection_only and v60_unified_completion_policy),
                    _native_local_admissions=bool(
                        _v70_selection_only and v70_prefix_ctx is not None
                        and v70_qual_reusable and len(domain) <= 512
                        and current_search_runtime() is None
                        and type(third_bsp_context) is L0ThirdBspContext
                        and third_bsp_context._bsp_reads is None
                        and third_bsp_context._window_role_proofs is None
                        and _native_graph_pipeline_intact()
                        and _native_frontier_methods(third_bsp_context)
                    ),
                )

            v70_bsp_memo: dict[Any, Any] | None = (
                {}
                if (
                    str(base_level).upper() == "L0"
                    and policy == "legacy_compatible"
                    and selected_l0_ruleset() == "ver9"
                    and not _v70_selection_only
                )
                else None
            )
            if v70_bsp_memo is not None:
                from .confirmed_reverse_bsp_boundary import use_v70_bsp_prefix_memo
                from .v70_incremental_prefix import (
                    V70PrefixContext,
                    active_v70_prefix_context,
                    use_v70_prefix_context,
                )

                if (
                    active_v70_prefix_context() is None
                    and len(domain) >= 40
                    and not retained_complete_edges
                    and not scope_errors
                ):
                    pre_v70_ctx = V70PrefixContext(
                        domain=domain,
                        raw_candidates=structure_candidates,
                        raw_diagnostics=_v27_raw_structure_diagnostics,
                        q0_candidates=v29_q0_candidates,
                        qualified_candidates=v27_qualified_structure_candidates,
                        v30_witnesses=v30_qualification_witnesses,
                        v47_boundaries=v47_member_overlap_boundaries,
                        completed_candidates=v27_completed_candidates,
                        completion_confirmations=v27_completion_confirmations,
                        policy=policy,
                        protect_origin_prefix=bool(
                            third_bsp_context.protect_origin_prefix
                        ),
                        preserve_non_extreme_front_members=bool(
                            rule_profile.preserve_non_extreme_front_members
                        ),
                        head_start_filtered=not frozen_frontier_head,
                        known_bsp_cut_ranges=None,
                        head_prefix_rows=v70_head_prefix_rows,
                        head_prefix_raw_candidates=v70_head_prefix_raw,
                        unfiltered_domain_zero_raw=v70_unfiltered_domain_zero_raw,
                        allow_single_center_one_sided=(
                            _single_center_one_sided_endpoint_policy_enabled(None)
                        ),
                        pre_barrier_snapshot=(
                            v27_pre_barrier_snapshot
                            if v27_pre_barrier_snapshot.get("ready") is True
                            else None
                        ),
                        shared_span_reasons_cache=local_span_reasons_cache,
                        shared_full_tail_reasons_cache=local_full_tail_reasons_cache,
                    )
                if pre_v70_ctx is not None:
                    pre_v70_ctx._historical_role_bank = third_bsp_context._historical_role_bank
                    try:
                        with (
                            use_v70_bsp_prefix_memo(v70_bsp_memo),
                            use_v70_prefix_context(
                                pre_v70_ctx,
                                use_frozen_completions=False,
                                allow_full_native=True,
                            ),
                        ):
                            optimized_window, window_counts = solve_scoped_window(
                                selection_prefix_offsets
                            )
                    finally:
                        if pre_v70_ctx._historical_role_bank is not None:
                            pre_v70_ctx._historical_role_bank.close()
                            pre_v70_ctx._historical_role_bank = None
                        third_bsp_context._historical_role_bank = None
                else:
                    with use_v70_bsp_prefix_memo(v70_bsp_memo):
                        optimized_window, window_counts = solve_scoped_window(
                            selection_prefix_offsets
                        )
            else:
                optimized_window, window_counts = solve_scoped_window(
                    selection_prefix_offsets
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
                    "current_unfrozen_classifier_input"
                    if (tail_scope.get("scope_evidence") or {}).get("current_unfrozen_classifier_input")
                    else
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
    elif not terminal_solution_found and not fixed_classification_head:
        # The V24 shape-only fallback is not a completion proof. A frozen
        # frontier must still reach the existing V26 solver below, which can
        # retain a legal whole pending tail without completing its inner cut.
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

        def rebuild_unscoped_confirmed_bsp_graph(barriers):
            nonlocal v27_completed_candidates
            nonlocal v27_completion_confirmations
            rebuilt, rebuilt_confirmations = (
                _cached_v27_completed_candidate_graph(
                    domain,
                    v27_qualified_structure_candidates,
                    cache_allowed=completion_graph_cache_allowed,
                    cache_stage="unscoped_confirmed_bsp_constrained_rescue",
                    terminal_context=terminal_completion_cache_context,
                    allow_strict_successor_confirmation=(
                        rule_profile.allow_strict_successor_confirmation
                    ),
                    delayed_reverse_eligible_edges=(
                        v29_natural_qualified_edges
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
                        enable_pending_reverse_v39 and right == len(rows)
                    ),
                    raw_structure_graph=structure_candidates,
                    terminal_physical_end_offset=(
                        len(domain) - 1 if right == len(rows) else None
                    ),
                    terminal_pending_allowed=v26_physical_terminal_allowed,
                    terminal_memo=v26_terminal_cache,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                    member_overlap_boundary_sink=(
                        v47_member_overlap_boundaries
                    ),
                    completion_barriers=barriers,
                )
            )
            rebuilt, rebuilt_confirmations = (
                _inject_confirmed_prefix_third_bsp_follow_completion(
                    rebuilt,
                    rebuilt_confirmations,
                    v27_qualified_structure_candidates,
                    fixed_head_prefix_bsp,
                    domain,
                )
            )
            from .confirmed_reverse_bsp_boundary import (
                completed_without_crossing,
            )
            rebuilt = completed_without_crossing(rebuilt, barriers)
            rebuilt_edges = {
                (int(start), int(candidate["end_offset"]) + 1)
                for start, options in rebuilt.items()
                for candidate in options
            }
            rebuilt_confirmations = {
                edge: witness
                for edge, witness in rebuilt_confirmations.items()
                if edge in rebuilt_edges
            }
            v27_completed_candidates = rebuilt
            v27_completion_confirmations = rebuilt_confirmations
            return rebuilt, rebuilt_confirmations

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
            mandatory_completed_edges=entry_tail_mandatory_edges(),
            confirmed_bsp_level=base_level if v60_unified_completion_policy else None,
            confirmed_bsp_graph_rebuild=(
                rebuild_unscoped_confirmed_bsp_graph
                if v60_unified_completion_policy
                else None
            ),
            completion_confirmation_sink=v27_completion_confirmations,
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
            proof_cache=v28_endpoint_proof_cache,
            candidates_already_endpoint_qualified=True,
            structure_domain_reaches_physical_tail=right == len(rows),
            prefer_long_forming_tail=rule_profile.prefer_long_forming_tail,
            formed_live_tail_mode="structural",
            _single_best_only=single_best_only_effective,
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

    # V70 keeps the native path as the baseline, then changes only an adjacent
    # completed opposite-direction pair whose earlier leg gains a true source
    # extreme and whose later leg is independently complete.  The revised
    # edges still flow through materialize_path below, so roles, centers,
    # sources, completion certificates and projection are rebuilt normally.
    earlier_extreme_result = None
    earlier_extreme_all_additions: list[dict[str, Any]] = []
    dropped_incompatible_retained_pairs: list[dict[str, Any]] = []
    v70_prefix_unresolved = False
    from .confirmed_reverse_bsp_boundary import (
        prefix_replay_one_sided_endpoint_setting,
    )
    if (
        str(base_level).upper() == "L0"
        and policy == "legacy_compatible"
        and selected_l0_ruleset() == "ver9"
        and requested_selection_prefix is None
        and prefix_replay_one_sided_endpoint_setting() is None
    ):
        from .earlier_extreme_boundary import (
            earlier_extreme_boundary_enabled,
            rebuild_verified_anchor_additions,
            select_earlier_extreme_boundaries,
            verified_earlier_extreme_anchors,
        )

        verified_anchor_context = verified_earlier_extreme_anchors()
        # The flags controlling frontier export and the initial raw cache
        # do not change the native path here. Both calls use the same frozen
        # source projection, no head relocation, and the same single winner.
        save_audit_inputs = (
            audit_stage_key is not None and not earlier_extreme_boundary_enabled()
            and tail_scope_resolved and v26_window_enforced and solve_scoped_window is not None
            and not first_start and not v26_window_start and not fixed_head_prefix_bsp
            and not prepared_window_bound and prepared_window is None
            and not cold_short_pending_initialization.get("activated")
            and not scope_errors and not fixed_prefix and not retained_complete_edges
            and not selected_retained_complete_edges and v70_qual_reusable
            and v70_post_span == (0,len(domain)) and v70_frozen_edges is not None
            and v70_pre_sliced is not None and v70_prefix_ctx is not None
            and not completion_result_reused and not requested_v70_required_pairs
            and from_history_start and optimized_window is not None
            and tail_window_optimization.get("status") in {"applied","unchanged"}
            and not (tail_scope.get("fixed_prefix_edges") or tail_scope.get("retained_source_edges")
                     or tail_scope.get("fixed_historical_prefix_units") or tail_scope.get("errors"))
        )
        if save_audit_inputs and not verified_anchor_context:
            audit_native_stage.capture(
                audit_stage_key, path, [],
                list(tail_window_optimization.get("confirmed_reverse_bsp_cut_ranges") or []),
                tuple(entry_tail_mandatory_edges()), v29_q0_candidates,
                v27_completed_candidates, v27_completion_confirmations,
            )
        if earlier_extreme_boundary_enabled() or verified_anchor_context:
            pre_v70_edges = tuple(path.edges)
            protected_ranges = list(
                tail_window_optimization.get(
                    "confirmed_reverse_bsp_cut_ranges"
                )
                or []
            )
            for scope_key in (
                "fixed_prefix_edges",
                "retained_source_edges",
            ):
                for raw_edge in (tail_scope or {}).get(scope_key) or []:
                    if isinstance(raw_edge, Mapping):
                        raw_start = raw_edge.get("start_seg_idx")
                        raw_end = raw_edge.get("end_seg_idx")
                    elif isinstance(raw_edge, (list, tuple)) and len(raw_edge) >= 2:
                        raw_start, raw_end = raw_edge[0], raw_edge[1]
                    else:
                        continue
                    if raw_start is not None and raw_end is not None:
                        protected_ranges.append(
                            [int(raw_start), int(raw_end)]
                        )
            final_frame = None
            retained_additions = []
            from .earlier_extreme_history import (
                history_replay_active,
                prior_prefix_additions,
                retained_earlier_extreme_edges,
            )

            retained_additions = [
                deepcopy(item) for item in prior_prefix_additions()
            ]

            if (
                not history_replay_active()
                and not verified_anchor_context
                and solve_scoped_window is not None
            ):
                from .confirmed_reverse_bsp_boundary import use_v70_bsp_prefix_memo
                from .v70_incremental_prefix import (
                    V70PrefixContext,
                    scan_v70_retained_pairs,
                    use_v70_prefix_context,
                )

                domain_pos_by_idx = {
                    int(row["idx"]): pos for pos, row in enumerate(domain)
                }
                row_end_by_idx = {
                    int(row["idx"]): pos + 1 for pos, row in enumerate(rows)
                }
                known_bsp_ranges = (
                    tail_window_optimization.get(
                        "confirmed_reverse_bsp_cut_ranges"
                    )
                    or ()
                )
                if (
                    pre_v70_ctx is not None
                    and not tail_window_optimization.get(
                        "confirmed_reverse_bsp_connector_rescue_applied"
                    )
                ):
                    pre_v70_ctx.known_bsp_cut_ranges = frozenset(
                        (int(item[0]), int(item[1]))
                        for item in known_bsp_ranges
                        if len(item) == 2
                    )
                    v70_ctx = pre_v70_ctx
                else:
                    v70_ctx = V70PrefixContext(
                        domain=domain,
                        raw_candidates=structure_candidates,
                        raw_diagnostics=_v27_raw_structure_diagnostics,
                        q0_candidates=v29_q0_candidates,
                        qualified_candidates=v27_qualified_structure_candidates,
                        v30_witnesses=v30_qualification_witnesses,
                        v47_boundaries=v47_member_overlap_boundaries,
                        completed_candidates=v27_completed_candidates,
                        completion_confirmations=v27_completion_confirmations,
                        policy=policy,
                        protect_origin_prefix=bool(
                            third_bsp_context.protect_origin_prefix
                        ),
                        preserve_non_extreme_front_members=bool(
                            rule_profile.preserve_non_extreme_front_members
                        ),
                        head_start_filtered=not frozen_frontier_head,
                        known_bsp_cut_ranges=known_bsp_ranges,
                        head_prefix_rows=v70_head_prefix_rows,
                        head_prefix_raw_candidates=v70_head_prefix_raw,
                        unfiltered_domain_zero_raw=v70_unfiltered_domain_zero_raw,
                        allow_single_center_one_sided=(
                            _single_center_one_sided_endpoint_policy_enabled(None)
                        ),
                        pre_barrier_snapshot=(
                            v27_pre_barrier_snapshot
                            if v27_pre_barrier_snapshot.get("ready") is True
                            else None
                        ),
                        shared_span_reasons_cache=local_span_reasons_cache,
                        shared_full_tail_reasons_cache=local_full_tail_reasons_cache,
                    )
                active_bsp_memo = (
                    v70_bsp_memo if "v70_bsp_memo" in locals() and v70_bsp_memo is not None else {}
                )
                replay_source_window = _V70ReplaySourceWindow(
                    max_rows=max(2 * v70_ctx.max_edge_len + 24, 80) + 48,
                )

                def run_v70_prefix_replay(
                    win_start, through_exclusive, _prior_locked, use_frozen
                ):
                    from . import prepared_level_replay as prepared_replay_module
                    from .v26_tail_scope import (
                        tail_scope_memo_binding,
                        use_cold_full_initialization,
                    )

                    from .v70_core_geometry_gate import use_historical_replay_source_screen

                    replay_token = prepared_replay_module._ACTIVE.set(None)
                    try:
                        cold_full, _rule_change, _plan = tail_scope_memo_binding()
                        through_pos = int(through_exclusive)
                        start_pos = int(win_start)
                        if start_pos > 0:
                            replay_source = domain[start_pos:through_pos]
                            replay_fixed_head = True
                            replay_cold = False
                        else:
                            through_idx = int(domain[through_pos - 1]["idx"])
                            row_end = row_end_by_idx.get(through_idx)
                            if row_end is not None:
                                replay_source = rows[:row_end]
                            else:
                                replay_source = [
                                    row for row in rows
                                    if int(row["idx"]) <= through_idx
                                ]
                            replay_fixed_head = fixed_classification_head
                            replay_cold = bool(cold_full)
                        ordinary_native = bool(
                            start_pos > 0
                            and use_frozen is True
                            and _v70_native_source_preparation_available()
                        )
                        if not ordinary_native:
                            # A full-prefix, exact, or custom callback breaks
                            # the immediately adjacent ordinary window.
                            replay_source_window.clear()
                        with (
                            use_v70_prefix_context(
                                v70_ctx, use_frozen_completions=bool(use_frozen)
                            ),
                            use_cold_full_initialization(enabled=replay_cold),
                            use_historical_replay_source_screen(),
                            (_visible_evidence.exact_call(v70_ctx)
                             if start_pos == 0 and use_frozen is False and len(replay_source) >= 192
                             else nullcontext()),
                        ):
                            source_token = (
                                _V70_REPLAY_SOURCE_BINDING.set((
                                    replay_source_window, replay_source,
                                    start_pos, through_pos, [False],
                                ))
                                if ordinary_native else None
                            )
                            try:
                                replayed = classify_l0_whole_priority(
                                    replay_source,
                                    symbol=symbol,
                                    base_level="L0",
                                    endpoint_policy=policy,
                                    fixed_classification_head=replay_fixed_head,
                                    _emit_completion_frontier=False,
                                    _v70_selection_only=True,
                                )
                            except BaseException:
                                replay_source_window.clear()
                                raise
                            finally:
                                if source_token is not None:
                                    _V70_REPLAY_SOURCE_BINDING.reset(source_token)
                    finally:
                        prepared_replay_module._ACTIVE.reset(replay_token)
                    replay_indices = [
                        int(value)
                        for value in (replayed.get("domain_indices") or ())
                    ]
                    selected_additions = replayed.get("selected_additions") or []
                    if (
                        ordinary_native
                        and not selected_additions
                        and _remap_earlier_extreme_additions
                        is _V70_NATIVE_REMAP_IDENTITY[0]
                        and _remap_earlier_extreme_additions.__code__
                        is _V70_NATIVE_REMAP_IDENTITY[1]
                    ):
                        remapped_additions = []
                    else:
                        remapped_additions = _remap_earlier_extreme_additions(
                            selected_additions,
                            replay_domain_indices=replay_indices,
                            domain=domain,
                        )
                    mapped_edges = []
                    for edge_s, edge_e, is_walk in (
                        replayed.get("selected_edges") or ()
                    ):
                        s_i, e_i = int(edge_s), int(edge_e)
                        if 0 <= s_i < e_i <= len(replay_indices):
                            s_idx = replay_indices[s_i]
                            e_idx = replay_indices[e_i - 1]
                            if (
                                s_idx in domain_pos_by_idx
                                and e_idx in domain_pos_by_idx
                            ):
                                mapped_edges.append((
                                    domain_pos_by_idx[s_idx],
                                    domain_pos_by_idx[e_idx] + 1,
                                    bool(is_walk),
                                ))
                    return {
                        "selected_additions": remapped_additions,
                        "selected_edges": mapped_edges,
                    }

                history_window_start = int(v26_window_start or 0)
                from .v26_tail_scope import tail_scope_memo_binding

                cold_full, rule_change_rebaseline, _active_scope_plan = (
                    tail_scope_memo_binding()
                )
                head_rows = rows[:max(left + 1, 1)]
                try:
                    physical_head_digest = hashlib.sha256(
                        marshal.dumps([
                            {
                                key: row.get(key)
                                for key in (
                                    "idx", "t1", "t2", "p1", "p2",
                                    "low", "high", "direction", "is_sure",
                                )
                            }
                            for row in head_rows
                        ], 2)
                    ).digest()
                except (TypeError, ValueError, OverflowError, RecursionError):
                    physical_head_digest = None
                fixed_context = tuple(
                    (
                        int(edge.get("start_seg_idx", -1)),
                        int(edge.get("end_seg_idx", -1)),
                    )
                    for scope_key in ("fixed_prefix_edges", "retained_source_edges")
                    for edge in ((tail_scope or {}).get(scope_key) or ())
                    if isinstance(edge, Mapping)
                )
                history_cache_scope = (
                    (
                        RULE_VERSION, str(symbol), str(policy),
                        bool(fixed_classification_head), history_window_start,
                        bool(cold_full), bool(rule_change_rebaseline),
                        int((tail_scope or {}).get(
                            "classification_domain_start_seg_idx",
                            domain[0]["idx"],
                        )),
                        fixed_context,
                        tuple(tuple(int(value) for value in raw)
                              for raw in protected_ranges),
                        physical_head_digest,
                    )
                    if physical_head_digest is not None else None
                )
                # Seal the classifier's own raw inputs before walking history.
                # No results are shared with a verifier, caller or nested scan.
                if (cold_full is True and not rule_change_rebaseline and _active_scope_plan is None
                        and _upper_dependency_graph_only and not fixed_classification_head
                        and base_level == "L0" and v60_unified_completion_policy
                        and rule_profile.preserve_non_extreme_front_members is True
                        and not retained_complete_edges and not selected_retained_complete_edges
                        and not fixed_head_prefix_bsp and not scope_errors and not history_window_start
                        and not _v70_selection_only and not private_suffix
                        and not window_reuse and not prepared_window_bound and not requested_selection_prefix
                        and not cold_short_pending_initialization.get("activated")
                        and not (tail_scope.get("fixed_prefix_edges") or tail_scope.get("retained_source_edges")
                                 or tail_scope.get("fixed_historical_prefix_units") or tail_scope.get("errors"))):
                    final_frame = _final_raw.capture(domain, rows, v70_ctx, third_bsp_context, left, right)
                with use_v70_bsp_prefix_memo(active_bsp_memo):
                    retained_additions = scan_v70_retained_pairs(
                        domain,
                        ctx=v70_ctx,
                        run_prefix_replay=run_v70_prefix_replay,
                        protected_ranges=protected_ranges,
                        window_start=history_window_start,
                        cache_scope=history_cache_scope,
                    )

            verified_anchor_additions = rebuild_verified_anchor_additions(
                physical_rows=rows,
                domain=domain,
                protected_ranges=protected_ranges,
                fixed_classification_head=fixed_classification_head,
            )
            if verified_anchor_additions:
                retained_additions.extend(verified_anchor_additions)

            forced_additions = list(retained_additions)
            dropped_incompatible_retained_pairs: list[dict[str, Any]] = []
            v70_prefix_unresolved = False

            def inject_earlier_extreme_additions(additions):
                nonlocal v27_qualified_structure_candidates
                nonlocal v27_completed_candidates
                nonlocal v27_completion_confirmations
                if not additions:
                    return
                (
                    v27_qualified_structure_candidates,
                    v27_completed_candidates,
                    v27_completion_confirmations,
                ) = _inject_earlier_extreme_additions_copy_on_write(
                    v27_qualified_structure_candidates,
                    v27_completed_candidates,
                    v27_completion_confirmations,
                    additions,
                )

            def _assemble_v70_forced_edges(additions_list):
                assembled = []
                for addition in additions_list:
                    predecessor = [
                        tuple(edge) for edge in addition.get(
                            "predecessor_edges", ()
                        )
                        if len(edge) == 3 and bool(edge[2])
                    ]
                    if not assembled:
                        assembled.extend(predecessor)
                    else:
                        expected = int(assembled[-1][1])
                        for edge in predecessor:
                            if int(edge[0]) < expected:
                                continue
                            if int(edge[0]) != expected:
                                break
                            assembled.append(edge)
                            expected = int(edge[1])
                    left_edge = tuple(addition["left_edge"])
                    right_edge = tuple(addition["right_edge"])
                    expected = (
                        int(assembled[-1][1])
                        if assembled else int(left_edge[0])
                    )
                    if expected != int(left_edge[0]):
                        return None, "retained earlier-extreme prefix is disconnected"
                    assembled.extend((
                        (int(left_edge[0]), int(left_edge[1]), True),
                        (int(right_edge[0]), int(right_edge[1]), True),
                    ))
                return assembled, ""

            if forced_additions:
                orig_v27_qualified = v27_qualified_structure_candidates
                orig_v27_completed = v27_completed_candidates
                orig_v27_confirmations = v27_completion_confirmations

                def _try_apply_forced(additions_list):
                    nonlocal v27_qualified_structure_candidates
                    nonlocal v27_completed_candidates
                    nonlocal v27_completion_confirmations
                    v27_qualified_structure_candidates = orig_v27_qualified
                    v27_completed_candidates = orig_v27_completed
                    v27_completion_confirmations = orig_v27_confirmations
                    active_v70_forced_additions.clear()
                    if not additions_list:
                        return [], None, {}, ""
                    forced_edges, err = _assemble_v70_forced_edges(additions_list)
                    if forced_edges is None:
                        return None, None, {}, err
                    active_v70_forced_additions.extend(additions_list)
                    inject_earlier_extreme_additions(additions_list)
                    if (
                        forced_edges
                        and int(forced_edges[0][0]) == int(v26_window_start or 0)
                    ):
                        retained_window, retained_counts = solve_scoped_window(
                            tuple((int(start), int(end))
                                  for start, end, _walk in forced_edges)
                        )
                        if retained_window is None:
                            return (
                                None,
                                None,
                                {},
                                "retained earlier-extreme prefix has no legal suffix",
                            )
                        return forced_edges, retained_window, retained_counts, ""
                    return forced_edges, None, {}, ""

                forced_edges, retained_window, retained_counts, forced_err = (
                    _try_apply_forced(forced_additions)
                )
                if forced_err:
                    if verified_anchor_context:
                        raise RuntimeError(forced_err)
                    if _v70_selection_only:
                        # Intermediate historical prefix has a temporary
                        # unresolved live tail; do not abort replay.
                        v27_qualified_structure_candidates = orig_v27_qualified
                        v27_completed_candidates = orig_v27_completed
                        v27_completion_confirmations = orig_v27_confirmations
                        v70_prefix_unresolved = True
                    elif tail_window_optimization.get("status") == "scope_unresolved":
                        # Native path without V70 was already unresolved at the
                        # right edge; preserve scope_unresolved for WAIT handling.
                        v27_qualified_structure_candidates = orig_v27_qualified
                        v27_completed_candidates = orig_v27_completed
                        v27_completion_confirmations = orig_v27_confirmations
                        for dropped in forced_additions:
                            dropped_incompatible_retained_pairs.append({
                                "native_pair_range": list(
                                    (dropped.get("witness") or {}).get(
                                        "native_pair_range"
                                    ) or ()
                                ),
                                "reason": "native_scope_unresolved",
                            })
                        retained_additions = []
                        forced_additions = []
                    else:
                        # Drop only the incompatible retained V70 pair(s)
                        # newest-first so compatible earlier V70 pairs stay
                        # locked and the symbol never crashes.
                        kept_additions = list(forced_additions)
                        while kept_additions:
                            dropped = kept_additions.pop()
                            dropped_incompatible_retained_pairs.append({
                                "native_pair_range": list(
                                    (dropped.get("witness") or {}).get(
                                        "native_pair_range"
                                    ) or ()
                                ),
                                "decision_asof_seg_idx": int(
                                    (dropped.get("witness") or {}).get(
                                        "boundary_decision_asof_seg_idx"
                                    ) or 0
                                ),
                                "reason": forced_err,
                            })
                            (
                                forced_edges,
                                retained_window,
                                retained_counts,
                                forced_err,
                            ) = _try_apply_forced(kept_additions)
                            if not forced_err:
                                break
                        retained_additions = kept_additions
                        forced_additions = list(kept_additions)

                if retained_window is not None and not v70_prefix_unresolved:
                    outer_prefix = tuple(
                        edge for edge in path.edges
                        if int(edge[1]) <= int(v26_window_start or 0)
                    )
                    retained_edges = outer_prefix + retained_window.edges
                    path = PartitionPath(
                        retained_edges,
                        retained_window.unresolved_segment_count,
                        sum(1 for _start, _end, is_walk in retained_edges if is_walk),
                        _path_endpoint_penalty(
                            retained_edges, selection_candidate_graph()
                        ),
                    )
                    selected_terminal_kind = str(
                        retained_counts.get("selected_terminal_kind") or ""
                    )
                    tail_window_optimization.update(retained_counts)
            if (save_audit_inputs and verified_anchor_context and not v70_prefix_unresolved
                    and not dropped_incompatible_retained_pairs):
                audit_native_stage.capture(
                    audit_stage_key, path, forced_additions, protected_ranges,
                    tuple(entry_tail_mandatory_edges()), v29_q0_candidates,
                    v27_completed_candidates, v27_completion_confirmations,
                )
            if earlier_extreme_boundary_enabled() and not v70_prefix_unresolved:
                with (_final_raw.final_selection(final_frame, domain, v70_ctx)
                      if final_frame else nullcontext()):
                    earlier_extreme_result = select_earlier_extreme_boundaries(
                        physical_rows=rows,
                        domain=domain,
                        selected_edges=path.edges,
                        qualified_candidates=v29_q0_candidates,
                        completed_candidates=v27_completed_candidates,
                        completion_confirmations=v27_completion_confirmations,
                        protected_ranges=protected_ranges,
                        protected_edges=(
                            tuple(selected_retained_complete_edges)
                            + tuple(entry_tail_mandatory_edges())
                            + tuple(
                                tuple(addition[edge_name])
                                for addition in forced_additions
                                for edge_name in ("left_edge", "right_edge")
                            )
                        ),
                    )
            else:
                earlier_extreme_result = {
                    "edges": tuple(path.edges),
                    "additions": [],
                    "blocked_counts": {},
                    "standalone_replay_count": 0,
                }
            revised_edges = tuple(earlier_extreme_result["edges"])
            if revised_edges != tuple(path.edges):
                inject_earlier_extreme_additions(
                    earlier_extreme_result["additions"]
                )
                path = PartitionPath(
                    revised_edges,
                    path.unresolved_segment_count,
                    sum(1 for _start, _end, is_walk in revised_edges if is_walk),
                    _path_endpoint_penalty(
                        revised_edges, selection_candidate_graph()
                    ),
                )
                tail_window_optimization.update(
                    status="applied",
                    reason="earlier_true_extreme_with_independent_later_completion",
                )
            if tuple(path.edges) != pre_v70_edges:
                tail_window_optimization["selected_window_edges"] = [
                    edge_evidence(edge)
                    for edge in path.edges
                    if int(edge[0]) >= int(v26_window_start or 0)
                ]
            tail_window_optimization["earlier_extreme_boundary"] = {
                "schema": "v70_earlier_extreme_selection_v1",
                "applied": revised_edges != pre_v70_edges,
                "retained_count": len(retained_additions),
                "dropped_incompatible_retained_pairs": list(
                    dropped_incompatible_retained_pairs
                ),
                "verified_anchor_count": len(verified_anchor_additions),
                "verified_anchor_ranges": [
                    list(addition["witness"]["native_pair_range"])
                    for addition in verified_anchor_additions
                ],
                "selected_count": len(
                    earlier_extreme_result["additions"]
                ),
                "standalone_replay_count": earlier_extreme_result[
                    "standalone_replay_count"
                ],
                "blocked_counts": dict(
                    earlier_extreme_result["blocked_counts"]
                ),
                "certificates": [
                    deepcopy(addition["witness"])
                    for addition in (
                        list(retained_additions)
                        + list(earlier_extreme_result["additions"])
                    )
                ],
                "selected_ranges": [
                    {
                        "left_edge": list(addition["left_edge"]),
                        "right_edge": list(addition["right_edge"]),
                        "decision_asof_seg_idx": int(
                            addition["witness"][
                                "boundary_decision_asof_seg_idx"
                            ]
                        ),
                    }
                    for addition in (
                        list(retained_additions)
                        + list(earlier_extreme_result["additions"])
                    )
                ],
            }
            earlier_extreme_all_additions = [
                deepcopy(addition)
                for addition in (
                    list(retained_additions)
                    + list(earlier_extreme_result["additions"])
                )
            ]
    if requested_v70_required_pairs:
        selected_walk_edges = {
            (int(start), int(end))
            for start, end, is_walk in path.edges
            if is_walk
        }
        for left_edge, right_edge in requested_v70_required_pairs:
            if (
                left_edge not in selected_walk_edges
                or right_edge not in selected_walk_edges
            ):
                raise RuntimeError(
                    "deferred_completion_selection_rejected: replay-certified "
                    "earlier-extreme pair was not preserved in final path"
                )
    if _v70_selection_only:
        return {
            "schema": "v70_earlier_extreme_selection_only_v1",
            "selected_additions": deepcopy(
                list(earlier_extreme_result["additions"])
                if earlier_extreme_result is not None else []
            ),
            "all_additions": deepcopy(earlier_extreme_all_additions),
            "selected_edges": [
                [int(start), int(end), bool(is_walk)]
                for start, end, is_walk in path.edges
            ],
            "blocked_counts": dict(
                earlier_extreme_result["blocked_counts"]
                if earlier_extreme_result is not None else {}
            ),
            "domain_indices": [int(row["idx"]) for row in domain],
        }
    from .prepared_level_replay import active_prepared_level_replay, replay_identity

    replay = active_prepared_level_replay()
    replay_level = str(base_level).upper()
    capture_prepared = bool(
        replay is not None
        and replay.can_capture(replay_level)
        and not dropped_incompatible_retained_pairs
        and not v70_prefix_unresolved
        and window_reuse is None
        and _emit_completion_frontier
        and _honor_completion_selection_prefix
        and requested_selection_prefix is None
        and policy == "legacy_compatible"
        and selected_l0_ruleset() == "ver9"
        and solve_scoped_window is not None
        and v26_window_enforced
        and v26_window_start == 0
        and not fixed_classification_head
        and not selected_retained_complete_edges
        and not cold_short_pending_initialization.get("activated")
        and tail_scope is not None
        and tail_scope.get("status") == "resolved"
        and unpartitioned_full_history_scope(tail_scope.get("scope_evidence") or {})
        and not any(tail_scope.get(key) for key in (
            "fixed_prefix_edges",
            "fixed_historical_prefix_units",
            "retained_source_edges",
            "errors",
        ))
    )
    prepared_walks: dict[tuple[int, int], bytes] = {}
    dependency_walk_templates: dict[tuple[int, int], bytes] = {}
    dependency_walk_template_stats = {"built": 0, "reused": 0}
    dependency_product_holder: dict[str, Any] = {}
    head_units = deepcopy(units)
    preparation_diagnostics = deepcopy(diagnostics)
    preparation_diagnostics_snapshot = _native_metadata_snapshot(preparation_diagnostics)

    def copy_preparation_diagnostics():
        return (
            marshal.loads(preparation_diagnostics_snapshot)
            if preparation_diagnostics_snapshot is not None
            else deepcopy(preparation_diagnostics)
        )

    def build_completion_frontier(path, tail_window_optimization):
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
        compact_path_alternatives: list[dict[str, Any]] = []

        def compact_alternative_path(
            raw_edges: Sequence[Sequence[Any]],
            raw_directions: Sequence[Any] = (),
        ) -> list[dict[str, Any]]:
            compact: list[dict[str, Any]] = []
            for position, raw_edge in enumerate(raw_edges):
                if len(raw_edge) != 3:
                    raise RuntimeError("V53 frontier alternative edge is malformed")
                start, end, is_walk = (
                    int(raw_edge[0]), int(raw_edge[1]), bool(raw_edge[2])
                )
                if not 0 <= start < end <= len(domain):
                    raise RuntimeError("V53 frontier alternative left the domain")
                direction = (
                    str(raw_directions[position])
                    if position < len(raw_directions) else ""
                )
                if is_walk and not direction:
                    direction = str(candidate_for_edge(start, end)["direction"])
                compact.append({
                    "start_seg_idx": int(domain[start]["idx"]),
                    "end_seg_idx": int(domain[end - 1]["idx"]),
                    "is_walk": bool(is_walk),
                    "direction": direction,
                })
            return compact

        for raw_alternative in (
            tail_window_optimization.get("v52_root_path_alternatives") or []
        ):
            compact_path_alternatives.append({
                "strategy": "v52_root_top8",
                "rank": int(raw_alternative.get("rank") or 0),
                "path": compact_alternative_path(
                    raw_alternative.get("edges") or [],
                    raw_alternative.get("directions") or [],
                ),
                "origin_nonextreme_count": int(
                    raw_alternative.get("origin_nonextreme_count") or 0
                ),
                "endpoint_penalty": int(
                    raw_alternative.get("endpoint_penalty") or 0
                ),
                "terminal_kind": str(
                    raw_alternative.get("terminal_kind") or ""
                ),
            })
        raw_v39_edges = (
            tail_window_optimization.get("v52_original_v39_selected_edges")
            or []
        )
        if raw_v39_edges:
            compact_path_alternatives.append({
                "strategy": "v39_current_graph",
                "rank": 1,
                "path": compact_alternative_path(raw_v39_edges),
                "origin_nonextreme_count": None,
                "endpoint_penalty": None,
                "terminal_kind": str(
                    tail_window_optimization.get(
                        "v52_original_v39_selected_terminal_kind"
                    ) or ""
                ),
            })
        return {
            "base_level": str(base_level).upper(),
            "domain_start_seg_idx": (
                int(domain[0]["idx"]) if domain else None
            ),
            "domain_end_seg_idx": (
                int(domain[-1]["idx"]) if domain else None
            ),
            "completed_edges": compact_completed_edges,
            "selected_path": compact_selected_path,
            "path_alternatives": compact_path_alternatives,
            "path_alternative_limit": V52_PATH_ALTERNATIVE_LIMIT,
            "path_alternatives_are_current_graph_legal_only": True,
        }

    def materialize_path(
        path: PartitionPath,
        tail_window_optimization: dict[str, Any],
        selected_terminal_kind: str,
        requested_selection_prefix: Sequence[tuple[int, int]] | None,
        selection_prefix_consumed: bool,
        started: float,
        _target_walk_edges: frozenset[tuple[int, int]] | None = None,
        _include_head_units: bool = False,
        _owned_tail_metadata: bool = False,
    ) -> dict[str, Any]:
        targeted_walk_materialization = _target_walk_edges is not None
        units = (
            deepcopy(head_units) if _include_head_units else []
        ) if targeted_walk_materialization else deepcopy(head_units)
        if targeted_walk_materialization and _include_head_units:
            for head_unit_id, head_unit in enumerate(units):
                head_unit["final_unit_id"] = head_unit_id
        diagnostics = (
            {} if targeted_walk_materialization and preparation_diagnostics_snapshot is not None
            else copy_preparation_diagnostics()
        )
        if not _owned_tail_metadata:
            tail_window_optimization = deepcopy(tail_window_optimization)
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
        tail_window_optimization["cold_short_pending_initialization"] = dict(
            cold_short_pending_initialization
        )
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
        if (
            not targeted_walk_materialization
            and _emit_completion_frontier
            and completion_frontier_capture_active(base_level)
        ):
            emit_completion_frontier(base_level, build_completion_frontier(path, tail_window_optimization))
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
        walk_mode = ""
        if (
            window_reuse is not None
            and policy == "legacy_compatible"
            and _emit_completion_frontier
            and _honor_completion_selection_prefix
            and completion_frontier_capture_active(base_level)
            and not fixed_classification_head
            and v26_window_enforced
            and v26_window_start == 0
            and tail_scope_resolved
            and tail_scope is not None
            and unpartitioned_full_history_scope(tail_scope.get("scope_evidence") or {})
            and not selected_retained_complete_edges
            and not cold_short_pending_initialization.get("activated")
            and (
                (requested_selection_prefix is None and edit_window is None)
                or (
                    requested_selection_prefix is not None
                    and edit_window is not None
                    and domain
                    and int(domain[0]["idx"]) < edit_window[0]
                    <= edit_window[1] < int(domain[-1]["idx"])
                )
            )
        ):
            # The original solver has produced the path and current witnesses.
            walk_mode = window_reuse.bind(
                "walk", (
                    RULE_VERSION, policy, rows, left, right, tail_scope,
                    selected_terminal_kind, enable_pending_reverse_v39,
                ),
            )
        from .completed_walk_replay import open_completed_walk_plan

        walk_plan = (
            open_completed_walk_plan(
                domain, by_idx=by_idx, context=third_bsp_context,
                mode=(RULE_VERSION, str(base_level).upper(), policy, enable_pending_reverse_v39),
            )
            if (
                policy == "legacy_compatible"
                and window_reuse is None
                and not fixed_classification_head
                and v26_window_enforced and v26_window_start == 0
                and tail_scope_resolved and tail_scope is not None
                and unpartitioned_full_history_scope(tail_scope.get("scope_evidence") or {})
                and not selected_retained_complete_edges
                and not cold_short_pending_initialization.get("activated")
            )
            else None
        )
        selected_walk_unit_ids: dict[tuple[int, int], int] = {}
        next_walk_unit_id = len(head_units)
        for selected_start, selected_end, selected_walk in path.edges:
            if not selected_walk:
                continue
            selected_walk_unit_ids[(selected_start, selected_end)] = next_walk_unit_id
            next_walk_unit_id += 1
        for start, end, walk in path.edges:
            chunk = domain[start:end]
            if not walk:
                continue  # One physical suffix is appended after all complete walks.
            if _target_walk_edges is not None and (start, end) not in _target_walk_edges:
                continue
            unit_id = selected_walk_unit_ids[(start, end)]
            dependency_saved_walk = (
                dependency_walk_templates.get((start, end))
                if _upper_dependency_graph_only else None
            )
            if dependency_saved_walk is not None:
                unit = marshal.loads(dependency_saved_walk)
                unit["final_unit_id"] = unit_id
                units.append(unit)
                dependency_walk_template_stats["reused"] += 1
                continue
            if capture_prepared:
                saved_walk = prepared_walks.get((start, end))
                if saved_walk is not None:
                    unit = marshal.loads(saved_walk)
                    unit["final_unit_id"] = unit_id
                    units.append(unit)
                    replay.walk_templates_reused += 1
                    continue
            candidate = candidate_for_edge(start, end)
            retained_historical_cut = (
                (start, end) in selected_retained_complete_edges
            )
            confirmation_witness = v27_completion_confirmations.get((start, end))
            reusable_walk = bool(
                walk_mode
                and not retained_historical_cut
                and confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel") not in {
                    "terminal_pending_reverse_no_extreme",
                    "terminal_reverse_third_bsp_pending",
                    "terminal_short_reverse_origin_break",
                }
            )
            if reusable_walk:
                identity = (int(chunk[0]["idx"]), int(chunk[-1]["idx"]), unit_id)
                if walk_mode == "reuse":
                    saved_unit = reuse_completed_walk(
                        window_reuse, identity, candidate, confirmation_witness
                    )
                    if saved_unit is not None:
                        units.append(saved_unit)
                        continue
            if window_reuse is not None and requested_selection_prefix is not None:
                window_reuse.count("walk", "built", len(chunk))
            walk_key = (
                walk_plan.key(start, end, candidate, confirmation_witness)
                if walk_plan is not None and not retained_historical_cut
                else None
            )
            if walk_key is not None:
                reused_unit = walk_plan.load(walk_key, unit_id=unit_id, asof=asof)
                if reused_unit is not None:
                    units.append(reused_unit)
                    continue
            with (walk_plan.index.capture() if walk_key is not None else nullcontext()) as walk_reads:
                strict_tail_endpoint = _candidate_terminal_is_directional_p1_p2_extreme(
                    domain, candidate, proof_cache=v28_endpoint_proof_cache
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
                one_sided_tail_facts = (
                    _single_center_one_sided_directional_endpoint_facts(
                        domain,
                        candidate,
                        third_bsp_context=third_bsp_context,
                        segment_by_idx=by_idx,
                    )
                    if (
                        policy == "legacy_compatible"
                        and candidate.get(
                            "single_center_one_sided_directional_endpoint_used"
                        ) is True
                    )
                    else {"applied": False, "passed": False}
                )
                tail_endpoint_qualified = bool(
                    strict_tail_endpoint
                    or post3_tail_facts.get("passed")
                    or one_sided_tail_facts.get("passed")
                    or candidate.get(
                        "qualified_by_confirmed_prefix_third_bsp_follow"
                    ) is True
                )
                qualified_by_strict_successor = bool(
                    candidate.get("qualified_by_strict_successor")
                )
                reverse_prefix_endpoint_qualified = bool(
                    confirmation_witness is not None
                    and confirmation_witness.get("confirmation_channel") == "confirmed_reverse_atom_origin_break"
                    and confirmation_witness.get("completed_candidate_terminal_is_directional_extreme") is False
                )
                if (
                    v26_window_enforced
                    and v26_window_start is not None
                    and start >= v26_window_start
                    and not tail_endpoint_qualified
                    and not qualified_by_strict_successor
                    and not reverse_prefix_endpoint_qualified
                    and not retained_historical_cut
                ):
                    raise RuntimeError(
                        f"V28 selected endpoint-ineligible completed tail candidate "
                        f"{chunk[0]['idx']}-{chunk[-1]['idx']}"
                    )
                unit = _block_to_final_unit(unit_id=unit_id, label=f"V9.{chunk[0]['idx']}-{chunk[-1]['idx']}",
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
                if one_sided_tail_facts.get("passed"):
                    role_payload = dict(
                        one_sided_tail_facts["_selected_role_payload"]
                    )
                elif global_exception_facts.get("passed"):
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
                    "single_center_one_sided_directional_endpoint_used": bool(
                        one_sided_tail_facts.get("passed")
                    ),
                    "single_center_one_sided_directional_endpoint_evidence": {
                        key: value
                        for key, value in one_sided_tail_facts.items()
                        if key != "_selected_role_payload"
                    },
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
                        "single_center_one_sided_directional_endpoint": {
                            key: value
                            for key, value in one_sided_tail_facts.items()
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
                            dict(
                                candidate.get(
                                    "three_seg_strict_successor_qualification_witness"
                                ) or {}
                            )
                            if v60_unified_completion_policy
                            else dict(confirmation_witness)
                            if (
                                confirmation_witness is not None
                                and confirmation_witness.get(
                                    "qualified_by_strict_successor"
                                ) is True
                            )
                            else dict(
                                candidate.get(
                                    "three_seg_strict_successor_qualification_witness"
                                ) or {}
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
                            "formal_center_opposite_core_crossing_completion",
                            "formal_center_member_overlap_bridge_completion",
                            "formal_center_nine_member_upgrade_completion",
                            "unabsorbable_continuation_successor_completion",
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
                        else "cross_boundary_reference_third_bsp_completion"
                        if confirmation_witness is not None
                        and confirmation_witness.get("confirmation_channel")
                        == "cross_boundary_reference_third_bsp"
                        else "entry_tail_reference_third_bsp_completion"
                        if confirmation_witness is not None
                        and confirmation_witness.get("confirmation_channel")
                        == "entry_tail_reference_third_bsp"
                        else "confirmed_prefix_third_bsp_follow_completion"
                        if confirmation_witness is not None
                        and confirmation_witness.get("confirmation_channel")
                        == "confirmed_prefix_third_bsp_follow"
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
                        else "earlier_extreme_completed_pair"
                        if confirmation_witness is not None
                        and confirmation_witness.get("confirmation_channel")
                        == "earlier_extreme_completed_pair"
                        else "opposite_same_level_formed_structure"
                        if confirmation_witness is not None
                        and v60_unified_completion_policy
                        and confirmation_witness.get("confirmation_channel")
                        == "immediate_strict_reverse"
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
            if walk_key is not None:
                walk_plan.store(walk_key, unit, walk_reads)
            if reusable_walk and walk_mode == "capture":
                frozen_unit = freeze_rebuild_data(unit)
                if frozen_unit is not None:
                    window_reuse.walks[identity] = (
                        deepcopy(candidate), deepcopy(confirmation_witness), frozen_unit,
                    )
            if (
                capture_prepared and confirmation_witness is not None
                and confirmation_witness.get("confirmation_channel") not in {
                    "terminal_pending_reverse_no_extreme",
                    "terminal_reverse_third_bsp_pending",
                    "terminal_short_reverse_origin_break",
                }
            ):
                template = freeze_rebuild_data(unit)
                if template is not None:
                    prepared_walks[(start, end)] = template
                    replay.walk_templates_built += 1
            if _upper_dependency_graph_only:
                dependency_template = freeze_rebuild_data(unit)
                if dependency_template is not None:
                    if (start, end) not in dependency_walk_templates:
                        dependency_walk_template_stats["built"] += 1
                    dependency_walk_templates[(start, end)] = dependency_template
            units.append(unit)
        if tail_start < len(rows):
            tail_rows = rows[tail_start:]
            terminal = _nonwalk(tail_rows, "boundary_pending", "rightmost_walk_still_forming")
            terminal["completion_state"] = "forming"
            terminal["forming_kind"] = selected_terminal_kind or "raw_pending"
            terminal["source_atoms_all_confirmed"] = all(row.get("is_sure") is not False for row in tail_rows)
            terminal["full_source_range_retained"] = True
            if cold_short_pending_initialization.get("activated") is True:
                terminal["cold_short_pending_initialization"] = dict(
                    cold_short_pending_initialization
                )
                terminal["recursive_projection_blocked"] = True
                terminal["is_sure"] = False
            local_tail_start = tail_start - left
            if (fixed_origin_wait is not None and tail_start == 0
                    and selected_terminal_kind == "raw_pending"):
                terminal.update(
                    direction=tail_rows[0]["direction"],
                    boundary_pending_reason="fixed_origin_break_wait",
                    unresolved_reason="fixed_origin_break_wait",
                    fixed_origin_break_wait=fixed_origin_wait,
                )
            if selected_terminal_kind == "formed_live":
                formed_candidates = [
                    candidate
                    for candidate in v27_qualified_structure_candidates.get(
                        local_tail_start, ()
                    )
                    if (
                        int(candidate["end_offset"]) + 1 == len(domain)
                        or (local_tail_start, int(candidate["end_offset"])) in waiting_tail_evidence
                    )
                    and v26_formed_live_allowed(local_tail_start, candidate)
                    and _candidate_terminal_is_v28_qualified(
                        domain,
                        candidate,
                        third_bsp_context=third_bsp_context,
                        segment_by_idx=by_idx,
                        proof_cache=v28_endpoint_proof_cache,
                    )
                ]
                if not formed_candidates:
                    raise RuntimeError("V26 selected formed-live tail without legal shape evidence")
                formed = formed_candidates[0]
                formed_end = int(formed["end_offset"])
                hold = waiting_tail_evidence.get((local_tail_start, formed_end))
                if hold is not None:
                    terminal["endpoint_hold_evidence"] = hold
                formed_strict_extreme = _candidate_terminal_is_directional_p1_p2_extreme(
                    domain, formed, proof_cache=v28_endpoint_proof_cache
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
                formed_one_sided_facts = (
                    _single_center_one_sided_directional_endpoint_facts(
                        domain,
                        formed,
                        third_bsp_context=third_bsp_context,
                        segment_by_idx=by_idx,
                    )
                    if formed.get(
                        "single_center_one_sided_directional_endpoint_used"
                    ) is True
                    else {"applied": False, "passed": False}
                )
                terminal.update({
                    "direction": str(formed["direction"]),
                    "formed_live_structure_evidence": {
                        "range": [
                            int(tail_rows[0]["idx"]),
                            int(domain[formed_end]["idx"]),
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
                        "single_center_one_sided_directional_endpoint": {
                            key: value
                            for key, value in formed_one_sided_facts.items()
                            if key != "_selected_role_payload"
                        },
                        "terminal_endpoint_qualified": bool(
                            formed_strict_extreme
                            or formed_exception_facts.get("passed")
                            or formed_one_sided_facts.get("passed")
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
                allow_failed_breakout_return=(
                    rule_profile.preserve_non_extreme_front_members
                ),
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
            confirmed_tail_rows = [
                r for r in tail_rows if r.get("is_sure") is not False
            ]
            has_prior_walk = any(
                str(u.get("unit_type") or "") == "walk" for u in units
            )
            origin_tail_rows = (
                confirmed_tail_rows
                if (
                    confirmed_tail_rows
                    and cold_short_pending_initialization.get("activated")
                    is not True
                    and (has_prior_walk or len(confirmed_tail_rows) >= 3)
                )
                else tail_rows
            )
            if (
                rule_profile.require_extreme_forming_origin
                and origin_tail_rows
                and "fixed_origin_break_wait" not in terminal
                and not _candidate_start_is_directional_p1_p2_extreme(
                    origin_tail_rows,
                    {
                        "start_offset": 0,
                        "end_offset": len(origin_tail_rows) - 1,
                        "direction": str(origin_tail_rows[0].get("direction") or ""),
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
            fixed_head_waiting_for_follow = bool(
                local_tail_start == 0
                and fixed_head_prefix_bsp is not None
                and fixed_head_prefix_bsp["status"] == "wait"
                and [int(row["idx"]) for row in tail_rows]
                == [int(row["idx"]) for row in rows]
                and set(str(value) for value in forming_tail_third_bsp["violations"])
                <= {THIRD_BSP_BOUNDARY_OVERRUN}
            )
            if fixed_head_waiting_for_follow:
                terminal["confirmed_prefix_third_bsp_follow_wait"] = {
                    key: value for key, value in fixed_head_prefix_bsp.items()
                    if key != "candidate"
                }
                terminal["confirmed_prefix_third_bsp_follow_wait"].update(
                    formal_completion=False,
                    recursive_projection_blocked=True,
                    retained_complete_edge=False,
                )
            else:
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
                    allow_failed_breakout_return=(
                        rule_profile.preserve_non_extreme_front_members
                    ),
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
                    if roles.get("valid") and (
                        policy != "legacy_compatible"
                        or selected_terminal_kind == "formed_live"
                    ):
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
        if targeted_walk_materialization:
            for unit in units:
                if int(unit.get("final_unit_id", -1)) < 0:
                    unit["final_unit_id"] = next_walk_unit_id
            return {
                "schema_version": "targeted_native_completed_walk_units_v1",
                "rule_version": RULE_VERSION,
                "symbol": str(symbol),
                "base_level": str(base_level),
                "rules": {
                    "engine": RULE_VERSION,
                    "endpoint_policy": policy,
                },
                "segments": rows,
                "targeted_units": units,
                "tail_window_optimization": deepcopy(tail_window_optimization),
                "third_bsp_boundary_protections": deepcopy(boundary_protections),
                "actual_read_scope": {
                    "scope_kind": "full_level",
                    "physical_source_count": len(rows),
                    "classification_domain_count": len(domain),
                    "reason": (
                        "the native completion, role, third-BSP and endpoint proof "
                        "caches were prepared from the complete physical level"
                    ),
                },
            }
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
        v52_origin_quality_enabled = bool(
            tail_window_optimization.get("v52_isolated_path_origin_quality_enabled")
        )
        diagnostics.update({
            "classified_domain": [int(domain[0]["idx"]), int(domain[-1]["idx"])] if domain else [],
            "classification_domain_segment_count": len(domain),
            "objective": {"unresolved_segments": unresolved_count, "forming_segments": unfinished_count,
                          "walk_count": path.walk_count,
                          "three_seg_walk_count": sum(int(w["segment_count"]) == 3 for w in walks),
                          "walk_length_sequence": [int(w["segment_count"]) for w in walks],
                          "three_seg_count_is_objective": False,
                          "completed_walk_origin_nonextreme_count": (
                              tail_window_optimization.get(
                                  "v52_selected_origin_nonextreme_count"
                              )
                          ),
                          "endpoint_penalty": path.endpoint_penalty},
            "solver": (
                "bounded_top8_hard_clean_suffix_dp_whole_path_origin_quality_first"
                if v52_origin_quality_enabled
                else "single_authoritative_chain_two_pass_exact_dp_hard_clean_whole_formed_live_then_v39_completed_cut_directional_p2_extreme"
                if policy == "legacy_compatible"
                else "single_authoritative_chain_two_pass_exact_dp_v39_completed_cut_directional_p2_extreme_first"
            ),
            "tie_break": (
                "hard_clean_then_whole_path_completed_origin_quality_then_per_edge_kind_origin_direction_real_p2_and_local_end_then_terminal_boundary_then_minimum_structural_units_then_lexicographically_longer_earlier_units_then_endpoint_quality_then_raw_pending_count"
                if v52_origin_quality_enabled
                else "hard_clean_then_whole_physical_tail_formed_live_then_completed_cut_directional_p2_extreme_then_v38_rightmost_completed_boundary_then_minimum_structural_units_within_same_boundary_then_completed_origin_quality_then_lexicographically_longer_earlier_units_then_endpoint_quality_then_raw_pending_count"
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
                    + (
                        [
                            "minimum_whole_path_completed_walk_origin_nonextreme_count",
                            "same_origin_direction_completed_cut_p2_extreme",
                            "rightmost_legal_completed_boundary",
                            "minimum_structural_unit_count_within_same_boundary",
                            "lexicographically_maximum_earlier_unit_lengths",
                            "endpoint_quality",
                            "minimum_raw_pending_count",
                            "deterministic_tie",
                        ]
                        if v52_origin_quality_enabled
                        else [
                            "same_state_same_direction_completed_cut_p2_extreme",
                            "rightmost_legal_completed_boundary",
                            "minimum_structural_unit_count_within_same_boundary",
                            "minimum_completed_walk_origin_nonextreme_count",
                            "lexicographically_maximum_earlier_unit_lengths",
                            "endpoint_quality",
                            "minimum_raw_pending_count",
                            "deterministic_tie",
                        ]
                    )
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
                "cold_short_pending_initialization": COLD_SHORT_PENDING_POLICY,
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

    def _solve_prepared_prefix(
        prefix: tuple[tuple[int, int], ...],
        base_tail: Mapping[str, Any],
        replay_started: float,
    ) -> dict[str, Any]:
        nonlocal v27_qualified_structure_candidates
        nonlocal v27_completed_candidates
        nonlocal v27_completion_confirmations
        if solve_scoped_window is None:
            raise RuntimeError("prepared dependency graph has no scoped solver")
        saved_q = v27_qualified_structure_candidates
        saved_c = v27_completed_candidates
        saved_w = v27_completion_confirmations
        saved_active_v70 = list(active_v70_forced_additions)
        try:
            active_v70_forced_additions.clear()
            if earlier_extreme_all_additions:
                requested_v70_pairs = _validated_requested_v70_pairs(
                    prefix, earlier_extreme_all_additions,
                )
                (
                    v27_qualified_structure_candidates,
                    v27_completed_candidates,
                    v27_completion_confirmations,
                ) = _inject_earlier_extreme_additions_copy_on_write(
                    pre_solve_v27_qualified,
                    pre_solve_v27_completed,
                    dict(pre_solve_v27_confirmations),
                    earlier_extreme_all_additions,
                )
            else:
                requested_v70_pairs = ()
                v27_qualified_structure_candidates = pre_solve_v27_qualified
                v27_completed_candidates = pre_solve_v27_completed
                v27_completion_confirmations = dict(pre_solve_v27_confirmations)
            offsets = _validated_deferred_selection_offsets(
                prefix,
                domain=domain,
                completed_candidates=v27_completed_candidates,
                completion_confirmations=v27_completion_confirmations,
            )
            v26_terminal_cache.clear()
            formed_live_cache.clear()
            waiting_tail_evidence.clear()
            if v70_bsp_memo is not None:
                from .confirmed_reverse_bsp_boundary import use_v70_bsp_prefix_memo

                with use_v70_bsp_prefix_memo(v70_bsp_memo):
                    solved, solved_counts = solve_scoped_window(offsets)
            else:
                solved, solved_counts = solve_scoped_window(offsets)
            if solved is None:
                raise RuntimeError(
                    "deferred_completion_selection_rejected: requested completed "
                    "prefix has no legal suffix under the original tail gates"
                )
            if requested_v70_pairs:
                selected_walk_edges = {
                    (int(start), int(end))
                    for start, end, is_walk in solved.edges
                    if is_walk
                }
                for left_edge, right_edge in requested_v70_pairs:
                    if (
                        left_edge not in selected_walk_edges
                        or right_edge not in selected_walk_edges
                    ):
                        raise RuntimeError(
                            "deferred_completion_selection_rejected: replay-certified "
                            "earlier-extreme pair was not preserved in final path"
                        )
            selected = PartitionPath(
                solved.edges, solved.unresolved_segment_count, solved.walk_count,
                _path_endpoint_penalty(solved.edges, selection_candidate_graph()),
            )
            selected_tail = deepcopy(dict(base_tail))
            selected_tail.pop("earlier_extreme_boundary", None)
            if earlier_extreme_all_additions:
                selected_tail["status"] = "applied"
                selected_tail["reason"] = (
                    "earlier_true_extreme_with_independent_later_completion"
                )
            selected_tail.update(solved_counts)
            selected_tail["selected_window_edges"] = [
                edge_evidence(edge) for edge in selected.edges
            ]
            payload = materialize_path(
                selected, selected_tail, str(solved_counts.get("selected_terminal_kind") or ""),
                prefix, True, replay_started,
            )
            return _detach_prepared_product(payload)
        finally:
            v27_qualified_structure_candidates = saved_q
            v27_completed_candidates = saved_c
            v27_completion_confirmations = saved_w
            active_v70_forced_additions.clear()
            active_v70_forced_additions.extend(saved_active_v70)

    if capture_prepared:
        native_solver_fields = frozenset(window_counts)
        common_tail_diagnostics = {
            key: value for key, value in tail_window_optimization.items()
            if key not in native_solver_fields
        }

        def materialize_prepared(prefix: tuple[tuple[int, int], ...]) -> dict[str, Any]:
            return _solve_prepared_prefix(prefix, common_tail_diagnostics, perf_counter())

    def materialize_dependency_replay(
        prefix: tuple[tuple[int, int], ...],
    ) -> dict[str, Any]:
        return _solve_prepared_prefix(prefix, tail_window_optimization, perf_counter())

    verify_resume_stages()

    def materialize_selected_dependency_graph(formal_started: float) -> dict[str, Any]:
        current_replay = active_prepared_level_replay()
        dependency_replay_capture = bool(
            _upper_dependency_graph_only
            and current_replay is not None
            and current_replay.can_capture(replay_level)
            and not dropped_incompatible_retained_pairs
            and not v70_prefix_unresolved
            and window_reuse is None
            and _emit_completion_frontier
            and _honor_completion_selection_prefix
            and requested_selection_prefix is None
            and policy == "legacy_compatible"
            and selected_l0_ruleset() == "ver9"
            and solve_scoped_window is not None
            and v26_window_enforced
            and v26_window_start == 0
            and not fixed_classification_head
            and not selected_retained_complete_edges
            and not cold_short_pending_initialization.get("activated")
            and tail_scope is not None
            and tail_scope.get("status") == "resolved"
            and unpartitioned_full_history_scope(
                tail_scope.get("scope_evidence") or {}
            )
            and not any(tail_scope.get(key) for key in (
                "fixed_prefix_edges",
                "fixed_historical_prefix_units",
                "retained_source_edges",
                "errors",
            ))
        )
        payload = materialize_path(
            path, tail_window_optimization, selected_terminal_kind,
            requested_selection_prefix, selection_prefix_consumed, formal_started,
        )
        if capture_prepared:
            replay.capture(
                replay_level,
                replay_identity(
                    source, symbol=symbol, level=replay_level,
                    endpoint_policy=policy,
                ),
                materialize_prepared,
            )
        elif dependency_replay_capture:
            current_replay.capture(
                replay_level,
                replay_identity(
                    source, symbol=symbol, level=replay_level,
                    endpoint_policy=policy,
                ),
                materialize_dependency_replay,
            )
        product = dependency_product_holder.get("product")
        if product is not None:
            product.diagnostics.update({
                "targeted_walk_templates_built": int(
                    dependency_walk_template_stats["built"]
                ),
                "formal_walk_templates_reused": int(
                    dependency_walk_template_stats["reused"]
                ),
            })
        return deepcopy(payload) if capture_prepared else payload

    if _upper_dependency_graph_only:
        if capture_prepared:
            raise RuntimeError(
                "upper dependency graph preparation cannot be nested inside "
                "prepared-level replay capture"
            )
        from .upper_dependency_graph import UpperDependencyGraphProduct

        def confirmation_event(
            witness: Mapping[str, Any] | None,
        ) -> int | None:
            if witness is None:
                return None
            raw = witness.get("confirmation_effective_seg_idx")
            if raw is None:
                reverse_range = witness.get("reverse_structure_range") or []
                raw = reverse_range[-1] if reverse_range else None
            return int(raw) if raw is not None else None

        native_frontier = build_completion_frontier(path, tail_window_optimization)
        source_bound_completion_frontier = bool(
            policy == "legacy_compatible" and selected_l0_ruleset() == "ver9"
        )
        # Alternative enumeration consumes the original compact frontier.
        # Full witnesses stay in the native graph and are resolved on demand;
        # copying each nested proof for every alternative retains gigabytes.
        completed_graph_entries = native_frontier["completed_edges"]

        selected_graph_entries: list[dict[str, Any]] = []
        for graph_start, graph_end, is_walk in path.edges:
            if not is_walk:
                selected_graph_entries.append({
                    "start_seg_idx": int(domain[graph_start]["idx"]),
                    "end_seg_idx": int(domain[graph_end - 1]["idx"]),
                    "is_walk": False,
                    "direction": "",
                    "source_segment_indices": [
                        int(row["idx"]) for row in domain[graph_start:graph_end]
                    ],
                    "completion_confirming_seg_idx": None,
                    "completion_available_seg_idx": None,
                    "completion_confirmation": None,
                })
                continue
            candidate = candidate_for_edge(graph_start, graph_end)
            witness = v27_completion_confirmations.get((graph_start, graph_end))
            selected_graph_entries.append({
                "start_seg_idx": int(domain[graph_start]["idx"]),
                "end_seg_idx": int(domain[graph_end - 1]["idx"]),
                "is_walk": True,
                "direction": str(candidate.get("direction") or ""),
                "source_segment_indices": [
                    int(row["idx"]) for row in domain[graph_start:graph_end]
                ],
                "completion_confirming_seg_idx": confirmation_event(witness),
                "completion_available_seg_idx": (
                    (
                        completion_available_frontier(witness)
                        if source_bound_completion_frontier
                        else confirmation_event(witness)
                    )
                    if witness is not None else None
                ),
                "completion_confirmation": deepcopy(dict(witness))
                if witness is not None else None,
            })

        physical_indices = [int(row["idx"]) for row in rows]
        domain_indices = [int(row["idx"]) for row in domain]
        actual_read_scope = {
            "scope_kind": "full_level",
            "physical_source_range": (
                [physical_indices[0], physical_indices[-1]]
                if physical_indices else None
            ),
            "physical_source_count": len(physical_indices),
            "classification_domain_range": (
                [domain_indices[0], domain_indices[-1]] if domain_indices else None
            ),
            "classification_domain_count": len(domain_indices),
            "reason": (
                "native candidate qualification, completion confirmation, third-BSP "
                "and suffix-DP evidence read the complete physical level; this "
                "product does not claim a smaller local read scope"
            ),
        }

        selected_offset_by_global_range = {
            (
                int(domain[graph_start]["idx"]),
                int(domain[graph_end - 1]["idx"]),
            ): (graph_start, graph_end)
            for graph_start, graph_end, is_walk in path.edges
            if is_walk
        }

        # This native product retains one fixed selected path.  Its original
        # tail diagnostics are never mutated by materialization; all consumers
        # receive an independent graph reconstructed from these private bytes.
        native_tail_snapshot = _native_metadata_snapshot(tail_window_optimization)

        def resolve_targeted_projection(
            start_seg_idx: int, end_seg_idx: int,
        ) -> dict[str, Any]:
            offsets = selected_offset_by_global_range.get(
                (int(start_seg_idx), int(end_seg_idx))
            )
            if offsets is None:
                return {
                    "status": "needs_dependencies",
                    "dependencies": [{
                        "kind": "selected_native_completed_walk",
                        "start_seg_idx": int(start_seg_idx),
                        "end_seg_idx": int(end_seg_idx),
                    }],
                    "reason": "requested_range_is_not_a_selected_native_walk",
                }
            targeted_tail = (
                marshal.loads(native_tail_snapshot)
                if native_tail_snapshot is not None
                else deepcopy(tail_window_optimization)
            )
            targeted = materialize_path(
                path,
                targeted_tail,
                selected_terminal_kind,
                requested_selection_prefix,
                selection_prefix_consumed,
                perf_counter(),
                _target_walk_edges=frozenset({offsets}),
                _owned_tail_metadata=native_tail_snapshot is not None,
            )
            targeted_units = [
                dict(unit) for unit in targeted.get("targeted_units") or []
            ]
            matching_walks = [
                unit for unit in targeted_units
                if str(unit.get("unit_type") or "") == "walk"
                and int(unit.get("start_seg_idx", -1)) == int(start_seg_idx)
                and int(unit.get("end_seg_idx", -1)) == int(end_seg_idx)
            ]
            if len(matching_walks) != 1:
                raise RuntimeError(
                    "targeted native walk materializer did not return exactly "
                    "the requested selected walk"
                )
            walk_unit = matching_walks[0]
            adjacent_terminal = next(
                (
                    unit for unit in targeted_units
                    if str(unit.get("unit_type") or "") in {
                        "boundary_pending", "residual"
                    }
                    and int(unit.get("start_seg_idx", -1))
                    == int(end_seg_idx) + 1
                ),
                None,
            )
            level_text = str(base_level).upper()
            output_level = (
                f"L{int(level_text[1:]) + 1}"
                if level_text.startswith("L") and level_text[1:].isdigit()
                else f"{level_text}_PARENT"
            )
            targeted_diagnostics = copy_preparation_diagnostics()
            # materialize_path already returned a fully detached tail copy.
            # This audit payload owns that result and does not mutate it.
            targeted_diagnostics["tail_window_optimization"] = (
                (targeted.get("tail_window_optimization") or targeted_tail)
                if native_tail_snapshot is not None
                else deepcopy(targeted.get("tail_window_optimization") or targeted_tail)
            )
            audit_payload = {
                "schema_version": "l0_same_level_walks_v1",
                "rule_version": RULE_VERSION,
                "symbol": str(symbol),
                "base_level": str(base_level),
                "experimental_pending_reverse_no_extreme_enabled": bool(
                    enable_pending_reverse_v39
                ),
                "rules": {
                    "engine": RULE_VERSION,
                    "endpoint_policy": policy,
                    "left_boundary_policy": LEFT_BOUNDARY_POLICY,
                },
                "whole_priority_diagnostics": targeted_diagnostics,
                "third_bsp_boundary_protections": [
                    deepcopy(dict(protection))
                    for protection in (
                        targeted.get("third_bsp_boundary_protections") or []
                    )
                    if (
                        protection.get("source_candidate_global_indices")
                        and min(int(value) for value in protection[
                            "source_candidate_global_indices"
                        ]) == int(start_seg_idx)
                        and max(int(value) for value in protection[
                            "source_candidate_global_indices"
                        ]) == int(end_seg_idx)
                    )
                ],
                "targeted_audit_context": {
                    "requested_final_unit_id": int(walk_unit["final_unit_id"]),
                    "requested_range": [
                        int(start_seg_idx), int(end_seg_idx)
                    ],
                    "selected_path": [
                        {
                            "start_seg_idx": int(domain[path_start]["idx"]),
                            "end_seg_idx": int(domain[path_end - 1]["idx"]),
                            "is_walk": bool(path_is_walk),
                        }
                        for path_start, path_end, path_is_walk in path.edges
                    ],
                    "selected_first_walk_start_seg_idx": next(
                        (
                            int(domain[path_start]["idx"])
                            for path_start, _path_end, path_is_walk in path.edges
                            if path_is_walk
                        ),
                        None,
                    ),
                    "requested_predecessor": next(
                        (
                            {
                                "start_seg_idx": int(domain[prior_start]["idx"]),
                                "end_seg_idx": int(domain[prior_end - 1]["idx"]),
                                "is_walk": bool(prior_is_walk),
                            }
                            for position, (
                                prior_start, prior_end, prior_is_walk
                            ) in enumerate(path.edges[:-1])
                            if path.edges[position + 1][:2] == offsets
                        ),
                        None,
                    ),
                },
            }
            from .upper_projection_evidence import targeted_formal_projection

            result = targeted_formal_projection(
                level_payload=audit_payload,
                input_segments=rows,
                walk_unit=walk_unit,
                adjacent_terminal_unit=adjacent_terminal,
                input_level=level_text,
                output_level=output_level,
            )
            result["dependency_units"] = [
                deepcopy(dict(unit)) for unit in targeted_units
            ]
            result["actual_read_scope"] = deepcopy(actual_read_scope)
            product = dependency_product_holder.get("product")
            if product is not None:
                product.diagnostics["targeted_walk_templates_built"] = int(
                    dependency_walk_template_stats["built"]
                )
            return result

        def dependency_entry_from_path(
            selected_path: PartitionPath,
            selected_tail: dict[str, Any],
            selected_kind: str,
            selected_prefix: Sequence[tuple[int, int]] | None,
            prefix_consumed: bool,
        ) -> dict[str, Any]:
            targeted = materialize_path(
                selected_path,
                selected_tail,
                selected_kind,
                selected_prefix,
                prefix_consumed,
                perf_counter(),
                _target_walk_edges=frozenset(
                    (start, end)
                    for start, end, is_walk in selected_path.edges if is_walk
                ),
                _include_head_units=True,
            )
            dependency_units = [
                deepcopy(dict(unit))
                for unit in targeted.get("targeted_units") or []
            ]
            payload_validation = _validate_l0_same_level_final_units(
                dependency_units, segment_by_idx=by_idx,
            )
            confirmation = confirm_l1_segments_from_l0_same_level_walks({
                "segments": rows,
                "final_units": dependency_units,
            })
            dependency_diagnostics = copy_preparation_diagnostics()
            dependency_diagnostics["tail_window_optimization"] = deepcopy(
                targeted.get("tail_window_optimization") or selected_tail
            )
            payload = {
                "schema_version": "l0_same_level_walks_v1",
                "rule_version": RULE_VERSION,
                "symbol": str(symbol),
                "base_level": str(base_level),
                "segment_count": len(rows),
                "experimental_pending_reverse_no_extreme_enabled": bool(
                    enable_pending_reverse_v39
                ),
                "rules": {
                    "engine": RULE_VERSION,
                    "endpoint_policy": policy,
                    "left_boundary_policy": LEFT_BOUNDARY_POLICY,
                },
                "segments": rows,
                "final_units": dependency_units,
                "final_walks": [
                    deepcopy(unit) for unit in dependency_units
                    if unit.get("unit_type") == "walk"
                ],
                "final_residuals": [
                    deepcopy(unit) for unit in dependency_units
                    if unit.get("unit_type") == "residual"
                ],
                "final_boundary_pending_units": [
                    deepcopy(unit) for unit in dependency_units
                    if unit.get("unit_type") == "boundary_pending"
                ],
                "validation": payload_validation,
                "whole_priority_diagnostics": dependency_diagnostics,
                "third_bsp_boundary_protections": deepcopy(
                    targeted.get("third_bsp_boundary_protections") or []
                ),
                "l1_confirmation": confirmation,
                "confirmed_l1_segments": confirmation["confirmed_l1_segments"],
                "candidate_l1_segments": confirmation["candidate_l1_segments"],
                "confirmed_l1_count": confirmation["confirmed_l1_count"],
                "candidate_l1_count": confirmation["candidate_l1_count"],
            }
            from .final_walk_audit import audit_final_same_level_walks
            from .same_level_recursive import (
                _formal_next_segments,
                _normalize_boundary_units_after_fallback,
                _project_confirmed_walks_to_next_level_with_snapshot,
                _refresh_l1_final_unit_views,
                _validate_recursive_level,
            )
            from .final_walk_repair import repair_final_same_level_walks

            fallback = repair_final_same_level_walks(payload)
            payload["pre_fallback_final_units"] = deepcopy(dependency_units)
            payload["final_units"] = _normalize_boundary_units_after_fallback(
                fallback.get("final_units") or [], audit=fallback.get("audit"),
                input_segments=source, input_level=str(base_level).upper(), uniform_rules=True,
            )
            payload["fallback_repair"] = {key: fallback[key] for key in (
                "schema_version", "rules", "before_audit", "after_audit", "reference_partition", "repairs",
            )}
            payload["reference_partition"] = dict(fallback.get("reference_partition") or {})

            independent_audit = audit_final_same_level_walks(payload)
            output_level = (
                f"L{int(str(base_level).upper()[1:]) + 1}"
                if str(base_level).upper().startswith("L")
                and str(base_level).upper()[1:].isdigit()
                else f"{str(base_level).upper()}_PARENT"
            )
            projection_audit: dict[str, Any] = {}
            next_segments, audited_units = (
                _project_confirmed_walks_to_next_level_with_snapshot(
                    level_payload=payload,
                    input_segments=source,
                    input_level=str(base_level).upper(),
                    output_level=output_level,
                    projection_audit_sink=projection_audit,
                )
            )
            payload["final_units"] = audited_units
            _refresh_l1_final_unit_views(payload, input_level=str(base_level).upper())
            formal_next_segments = _formal_next_segments(next_segments)
            contract = _validate_recursive_level(
                level_payload=payload,
                input_segments=source,
                next_segments=formal_next_segments,
            )
            entry = {
                "level": str(base_level).upper(),
                "next_level": output_level,
                "input_segment_count": len(rows),
                "output_segment_count": len(formal_next_segments),
                "payload": payload,
                "validation": contract,
                "next_segments": [dict(row) for row in next_segments],
                "formal_next_segments": [
                    dict(row) for row in formal_next_segments
                ],
                "projection_audit": projection_audit,
                "audited_units": deepcopy(audited_units),
            }
            entry["_completion_frontier"] = build_completion_frontier(selected_path, selected_tail)
            contract_passed = all(bool(contract.get(name)) for name in (
                "confirmed_plus_pending_exactly_covers_input",
                "l1_projection_sequence_valid",
                "projected_count_matches_final_walks",
                "no_internal_residual",
                "pending_only_at_physical_right",
                "no_internal_pending_gap",
                "no_even_confirmed_unit",
                "no_same_direction_adjacent_walk",
                "projected_direction_matches_source_walk",
                "only_edge_nonprojectable_walks",
            ))
            if (
                not payload_validation.get("is_valid_full_cover")
                or int(independent_audit.get("fail_count") or 0) != 0
                or not contract_passed
            ):
                failed_units = list(independent_audit.get("failed_units") or [])
                return {
                    "status": "failed",
                    "reason": "native_dependency_entry_validation_failed",
                    "entry": entry,
                    "failure_unit": deepcopy(failed_units[0])
                    if failed_units else None,
                    "independent_audit": independent_audit,
                    "actual_read_scope": deepcopy(actual_read_scope),
                    "full_unit_count": len(dependency_units),
                }
            return {
                "status": "resolved",
                "entry": entry,
                **entry,
                "independent_audit": independent_audit,
                "actual_read_scope": deepcopy(actual_read_scope),
                "full_unit_count": len(dependency_units),
            }

        def resolve_native_dependency_entry() -> dict[str, Any]:
            return dependency_entry_from_path(
                path,
                deepcopy(tail_window_optimization),
                selected_terminal_kind,
                requested_selection_prefix,
                selection_prefix_consumed,
            )

        def resolve_coverability_evidence() -> dict[str, Any]:
            sparse = materialize_path(
                path,
                deepcopy(tail_window_optimization),
                selected_terminal_kind,
                requested_selection_prefix,
                selection_prefix_consumed,
                perf_counter(),
                _target_walk_edges=frozenset(),
                _include_head_units=True,
            )
            boundary_units = [
                deepcopy(dict(unit))
                for unit in sparse.get("targeted_units") or []
            ]
            cursor = 0
            domain_path_contiguous = True
            for edge_start, edge_end, _is_walk in path.edges:
                if edge_start != cursor or edge_end <= edge_start:
                    domain_path_contiguous = False
                    break
                cursor = edge_end
            domain_path_exact = bool(
                domain_path_contiguous and cursor == len(domain)
            )
            missing_confirmations = [
                {
                    "start_seg_idx": int(domain[start]["idx"]),
                    "end_seg_idx": int(domain[end - 1]["idx"]),
                }
                for start, end, is_walk in path.edges
                if is_walk and (start, end) not in v27_completion_confirmations
            ]
            covered_indices: list[int] = []
            for unit in boundary_units:
                covered_indices.extend(
                    int(value) for value in unit.get("segment_indices") or []
                )
            for edge_start, edge_end, is_walk in path.edges:
                if not is_walk:
                    continue
                covered_indices.extend(
                    int(row["idx"]) for row in domain[edge_start:edge_end]
                )
            physical_indices = [int(row["idx"]) for row in rows]
            physical_path_exact = bool(
                len(covered_indices) == len(set(covered_indices))
                and sorted(covered_indices) == sorted(physical_indices)
            )
            blocked_ranges: list[dict[str, Any]] = []
            hard_errors: list[str] = []
            for unit in boundary_units:
                issues = [
                    str(value)
                    for value in unit.get("hard_structure_violations") or []
                ]
                if str(unit.get("completion_state") or "") == "blocked" or issues:
                    blocked_ranges.append({
                        "start_seg_idx": int(unit.get("start_seg_idx", -1)),
                        "end_seg_idx": int(unit.get("end_seg_idx", -1)),
                        "unit_type": str(unit.get("unit_type") or ""),
                        "issue_types": issues,
                    })
                    hard_errors.extend(issues)
            if not domain_path_exact:
                hard_errors.append("native_dp_domain_path_not_exact")
            if not physical_path_exact:
                hard_errors.append("native_dp_physical_path_not_exact")
            if missing_confirmations:
                hard_errors.append(
                    "selected_completed_edge_missing_native_confirmation"
                )
            if selected_terminal_kind == "blocked_suffix":
                hard_errors.append("native_selected_terminal_is_blocked_suffix")
            hard_errors = sorted(set(hard_errors))
            return {
                "status": "resolved",
                "coverable": not hard_errors,
                "requires_full_failure_closure": bool(hard_errors),
                "requires_failure_closure": bool(hard_errors),
                "domain_path_exact": domain_path_exact,
                "physical_path_exact": physical_path_exact,
                "unresolved_count": int(path.unresolved_segment_count),
                "selected_terminal_kind": str(selected_terminal_kind),
                "selected_path_edges": [
                    edge_evidence(edge) for edge in path.edges
                ],
                "native_head_status": deepcopy(
                    preparation_diagnostics.get("left_boundary_anchor") or {}
                ),
                "cold_short_pending_initialization": deepcopy(
                    cold_short_pending_initialization
                ),
                "head_and_tail_units": boundary_units,
                "tail_window_optimization": deepcopy(sparse.get("tail_window_optimization") or {}),
                "blocked_ranges": blocked_ranges,
                "hard_errors": hard_errors,
                "selected_completed_edge_count": sum(
                    1 for _start, _end, is_walk in path.edges if is_walk
                ),
                "selected_completed_confirmations_complete": not missing_confirmations,
                "missing_selected_completed_confirmations": missing_confirmations,
                "full_unit_count": None,
                "materialized_unit_scope": "real_head_and_physical_tail_only",
                "audit_scope": "coverage_only_not_independent_full_hard_audit",
                "actual_read_scope": deepcopy(actual_read_scope),
            }

        def resolve_targeted_boundary(start_seg_idx: int, end_seg_idx: int):
            from .final_walk_audit import audit_targeted_final_same_level_walk

            cover = resolve_coverability_evidence()
            matching = [unit for unit in cover.get("head_and_tail_units") or []
                        if int(unit.get("start_seg_idx", -1)) == int(start_seg_idx)
                        and int(unit.get("end_seg_idx", -1)) == int(end_seg_idx)]
            selected_frontier = build_completion_frontier(path, tail_window_optimization)
            selected_path = selected_frontier["selected_path"]
            selected_positions = [position for position, edge in enumerate(selected_path)
                                  if int(edge["start_seg_idx"]) == int(start_seg_idx)
                                  and int(edge["end_seg_idx"]) == int(end_seg_idx)
                                  and edge.get("is_walk") is not True]
            if len(matching) != 1 or len(selected_positions) != 1:
                return {"status": "needs_dependencies", "reason": "requested_range_is_not_one_actual_selected_boundary",
                        "dependencies": [{"kind": "selected_native_boundary", "range": [start_seg_idx, end_seg_idx]}]}
            unit = deepcopy(matching[0])
            position = selected_positions[0]
            diagnostics = copy_preparation_diagnostics()
            diagnostics["tail_window_optimization"] = deepcopy(cover["tail_window_optimization"])
            payload = {
                "schema_version": "l0_same_level_walks_v1", "rule_version": RULE_VERSION,
                "symbol": str(symbol), "base_level": str(base_level),
                "experimental_pending_reverse_no_extreme_enabled": bool(enable_pending_reverse_v39),
                "rules": {"engine": RULE_VERSION, "endpoint_policy": policy, "left_boundary_policy": LEFT_BOUNDARY_POLICY},
                "segments": rows, "final_units": [unit], "whole_priority_diagnostics": diagnostics,
                "third_bsp_boundary_protections": [],
                "targeted_audit_context": {
                    "requested_final_unit_id": int(unit["final_unit_id"]),
                    "requested_range": [int(start_seg_idx), int(end_seg_idx)],
                    "selected_path": selected_path,
                    "selected_first_walk_start_seg_idx": next((int(edge["start_seg_idx"]) for edge in selected_path if edge.get("is_walk") is True), None),
                    "requested_predecessor": selected_path[position - 1] if position else None,
                },
            }
            audit = audit_targeted_final_same_level_walk(payload, final_unit_id=int(unit["final_unit_id"]), compact_receipt=True)
            return {
                "status": "resolved" if audit.get("status") == "pass" else "needs_dependencies",
                "reason": "" if audit.get("status") == "pass" else "native_boundary_failed_independent_targeted_audit",
                "unit": unit, "audit": audit,
                "actual_read_scope": deepcopy(actual_read_scope),
                "materialization_scope": "one_actual_native_boundary_unit",
            }

        def resolve_prefix_dependency_entry(
            prefix: Sequence[tuple[int, int]],
        ) -> dict[str, Any]:
            if solve_scoped_window is None:
                return {
                    "status": "needs_dependencies",
                    "dependencies": [{"kind": "native_scoped_window_solver"}],
                    "reason": "prepared_graph_has_no_scoped_window_solver",
                }
            try:
                offsets = _validated_deferred_selection_offsets(
                    prefix,
                    domain=domain,
                    completed_candidates=v27_completed_candidates,
                    completion_confirmations=v27_completion_confirmations,
                )
            except RuntimeError as exc:
                return {
                    "status": "failed",
                    "reason": str(exc),
                    "failure_unit": None,
                }
            v26_terminal_cache.clear()
            formed_live_cache.clear()
            waiting_tail_evidence.clear()
            solved, solved_counts = solve_scoped_window(offsets)
            if solved is None:
                return {
                    "status": "failed",
                    "reason": (
                        "deferred_completion_selection_rejected: requested completed "
                        "prefix has no legal suffix under the original tail gates"
                    ),
                    "failure_unit": None,
                }
            selected = PartitionPath(
                solved.edges,
                solved.unresolved_segment_count,
                solved.walk_count,
                _path_endpoint_penalty(
                    solved.edges, selection_candidate_graph()
                ),
            )
            selected_tail = deepcopy(tail_window_optimization)
            selected_tail.update(solved_counts)
            selected_tail["selected_window_edges"] = [
                edge_evidence(edge) for edge in selected.edges
            ]
            return dependency_entry_from_path(
                selected,
                selected_tail,
                str(solved_counts.get("selected_terminal_kind") or ""),
                prefix,
                True,
            )

        product = UpperDependencyGraphProduct(
            identity=str(dependency_graph_key),
            symbol=str(symbol),
            base_level=str(base_level).upper(),
            actual_read_scope=actual_read_scope,
            selected_edges=tuple(selected_graph_entries),
            completed_edges=tuple(completed_graph_entries),
            native_frontier=native_frontier,
            diagnostics={
                "selected_terminal_kind": str(selected_terminal_kind),
                "selected_path_edge_count": len(path.edges),
                "completed_edge_count": len(completed_graph_entries),
                "qualification_graph_cache_allowed": bool(
                    qualification_graph_reuse_allowed
                ),
                "completion_graph_cache_allowed": bool(
                    completion_graph_cache_allowed
                ),
                "same_input_formal_consumer_reuses_graph": True,
                "source_edit_incremental_graph_reuse_claimed": False,
            },
            _continuation=materialize_selected_dependency_graph,
            _projection_resolver=resolve_targeted_projection,
            _entry_resolver=resolve_native_dependency_entry,
            _prefix_resolver=resolve_prefix_dependency_entry,
            _coverability_resolver=resolve_coverability_evidence,
            _boundary_resolver=resolve_targeted_boundary,
        )
        dependency_product_holder["product"] = product
        if dependency_store is None:
            raise RuntimeError("upper dependency graph store disappeared during preparation")
        dependency_store.publish(product)
        return product

    return materialize_selected_dependency_graph(started)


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


# Native identity for source-bound V68 prefix results; replacement/custom
# solver implementations must execute their own prefix classifications.
_V68_NATIVE_SOLVER_IDENTITY = (
    _solve_whole_priority_rows, _solve_whole_priority_rows.__code__
)


# Standalone prefix scopes may reuse only these exact native graph builders.
_V70_NATIVE_GRAPH_IDENTITIES = {
    "build_candidates": (build_candidates, build_candidates.__code__),
    "_v27_extreme_reverse_filtered_graph": (
        _v27_extreme_reverse_filtered_graph,
        _v27_extreme_reverse_filtered_graph.__code__,
    ),
    "_v30_three_seg_strict_successor_qualified_graph": (
        _v30_three_seg_strict_successor_qualified_graph,
        _v30_three_seg_strict_successor_qualified_graph.__code__,
    ),
}


# Only the local frozen V70 callback may reuse native source preparation.
from . import seeded_candidate_rebuild as _v70_native_seeded_rebuild

_V70_NATIVE_CAPTURE_SOURCE = (
    _v70_native_seeded_rebuild.capture_native_source,
    _v70_native_seeded_rebuild.capture_native_source.__code__,
)
_V70_NATIVE_SOURCE_FUNCTIONS = tuple(
    (name, function, function.__code__)
    for name, function in (
        ("normalize_source", normalize_source),
        ("same_level_geometry_rows", same_level_geometry_rows),
        ("source_is_sure", source_is_sure),
        ("selected_l0_ruleset", selected_l0_ruleset),
        ("_native_metadata_snapshot", _native_metadata_snapshot),
        ("_v70_normalized_source_record", _v70_normalized_source_record),
    )
)
_V70_NATIVE_ISFINITE = math.isfinite
_V70_NATIVE_MARSHAL_DUMPS = marshal.dumps
_V70_NATIVE_MARSHAL_LOADS = marshal.loads
_V70_NATIVE_SOURCE_EPSILON = EPSILON

# A hooked event, role, or witness implementation must observe every original
# call. The source-only filters apply to the exact native semantics above.
from . import formal_center_crossing_completion as _frontier_cross
from . import v66_completeness as _frontier_nine
from . import l0_movement_classifier as _frontier_roles

from . import l0_third_bsp as _frontier_bsp

_FRONTIER_METHODS = tuple(
    (owner, key, getattr(owner, key), getattr(owner, key).__code__)
    for owner, keys in (
        (L0ThirdBspContext, ("select_role_interpretation", "same_direction_return_completion_events",
                            "_first_event", "_first_return_after_event", "_event_payload")),
        (_frontier_roles, ("_detect_complete_walk_internal_centers_v2", "_seg_low", "_seg_high")),
        (_frontier_bsp, ("_low", "_high", "_direction")),
        (L0ThirdBspContext, ("events_for_role_payload", "return_events_for_role_payload")),
        (_frontier_cross, ("formal_center_crossing_completion_witness",
                           "formal_center_member_overlap_bridge_completion_witness",
                           "checked_source_rows", "fixed_core_pair_facts")),
        (_frontier_nine, ("formal_center_nine_member_upgrade_completion_witness",
                          "checked_source_rows", "fixed_core_pair_facts")),
    ) for key in keys
)
_FRONTIER_FUNCTIONS = tuple(
    (fn.__name__, fn, fn.__code__) for fn in (
        _v40_terminal_reverse_third_bsp_confirmation_witness,
        _v43_reverse_third_bsp_confirmation_witness,
        _v45_same_direction_third_bsp_return_completion_witness,
        _candidate_start_is_directional_p1_p2_extreme,
    )
)


def _native_frontier_methods(context):
    return all(
        getattr(owner, name, None) is fn and fn.__code__ is code
        and (owner is not L0ThirdBspContext or name not in context.__dict__)
        for owner, name, fn, code in _FRONTIER_METHODS
    ) and all(globals().get(name) is fn and fn.__code__ is code
              for name, fn, code in _FRONTIER_FUNCTIONS)

from . import fixed_core_member_continuity as _pair_rules

_BLOCKER_METHODS = tuple(
    (owner, key, getattr(owner, key), getattr(owner, key).__code__)
    for owner, keys in (
        (L0ThirdBspContext, ("events_for_role_payload", "return_events_for_role_payload")),
        (_frontier_roles, ("fixed_core_pair_envelope", "fixed_core_pair_facts",
                           "_price_ranges_overlap", "_v33_non_extreme_front_pair_facts",
                           "_seg_low", "_seg_high", "_validate_v2_structure_policy")),
        (_pair_rules, ("row_low", "row_high", "row_direction", "overlaps",
                       "bridge_source_fields_were_explicit")),
        (V9NineRoleFeasibilityIndex, ("__init__", "_can_trace_role_chain", "_plain_role_row")),
    ) for key in keys
)
_BLOCKER_FUNCTIONS = tuple(
    (fn.__name__, fn, fn.__code__) for fn in (
        _forming_tail_third_bsp_facts, fixed_core_pair_envelope,
        _v28_cached_endpoint_geometry_range,
    )
)


def _can_project_forming_blockers(fn, context):
    from .search_runtime import current_search_runtime

    return (
        fn is _forming_tail_third_bsp_facts and type(context) is L0ThirdBspContext
        and context._bsp_reads is None and context._window_role_proofs is None
        and current_search_runtime() is None and _native_frontier_methods(context)
        and all(
            getattr(owner, key, None) is method and method.__code__ is code
            and (owner is not L0ThirdBspContext or key not in context.__dict__)
            for owner, key, method, code in _BLOCKER_METHODS
        )
        and all(globals().get(key) is method and method.__code__ is code
                for key, method, code in _BLOCKER_FUNCTIONS)
    )


def _no_forming_validator_path(frontier):
    from .forming_role_barrier import blocks_all_interpretations

    # Validate the complete parser input before omitting any diagnostics.
    # Noncanonical values must retain normal conversion/exception behavior.
    previous = None
    for row in frontier:
        if (not V9NineRoleFeasibilityIndex._plain_role_row(row)
                or type(row.get("idx")) is not int or row["is_sure"] is not True
                or type(row.get("direction")) is not str or row["direction"] not in ("up", "down")
                or type(row.get("dir")) not in (str, type(None))
                or (row.get("dir") or row["direction"]).strip().lower() != row["direction"]
                or row["low"] > row["high"]
                or previous is not None and (
                    row["idx"] != previous["idx"] + 1 or row["direction"] == previous["direction"]
                )):
            return False
        previous = row
    return blocks_all_interpretations(frontier, V9NineRoleFeasibilityIndex)


def _rejected_terminal_origins(rows, predicate):
    """Private to this immutable audit domain. Only reject provably invalid origins."""
    from .search_runtime import current_search_runtime

    if (type(rows) not in (list, tuple) or not 128 <= len(rows) <= 1_048_576
            or predicate is not _candidate_start_is_directional_p1_p2_extreme
            or EPSILON != _V70_NATIVE_SOURCE_EPSILON or current_search_runtime() is not None
            or not all(globals().get(key) is method and method.__code__ is code
                       for key, method, code in _FRONTIER_FUNCTIONS + _BLOCKER_FUNCTIONS)):
        return None
    reject = bytearray(len(rows))
    low, high = math.inf, -math.inf
    for start in range(len(rows) - 1, -1, -1):
        row = rows[start]
        if (type(row) is not dict or not all(type(k) is str for k in row)
                or row.get("is_sure") is not True or type(row.get("direction")) is not str
                or row["direction"] not in ("up", "down")
                or type(row.get("p1")) is not float or type(row.get("p2")) is not float
                or not math.isfinite(row["p1"]) or not math.isfinite(row["p2"])):
            return None
        first, second = row["p1"], row["p2"]
        low, high = min(first, second, low), max(first, second, high)
        expected = low if row["direction"] == "up" else high
        reject[start] = abs(first - expected) > EPSILON
    return reject


from . import cross_boundary_reference_bsp as _event_reference
from .event_role_proofs import EventRoleProofs

_EVENT_REPLAY_METHODS = tuple(
    (owner, key, getattr(owner, key), getattr(owner, key).__code__)
    for owner, keys in (
        (L0ThirdBspContext, ("_center_scope", "_prefix_role_bsp_issues")),
        (_frontier_roles, ("initial_extreme_segment_witnesses", "fixed_interval_role_relations")),
        (_event_reference, (
            "_roots", "_source_row_is_confirmed", "_right_side_preserves_terminal_extreme",
            "_cross_boundary_reference_state", "_entry_tail_reference_state",
            "entry_tail_reference_bsp_completion_witness", "cross_boundary_reference_bsp_completion_witness",
            "bridge_source_fields_were_explicit", "fixed_core_pair_facts",
            "row_direction", "row_high", "row_low",
        )),
    ) for key in keys
)


def _native_event_replay(context):
    return (
        _v70_native_source_preparation_available()
        and _can_project_forming_blockers(_forming_tail_third_bsp_facts, context)
        and all(
            getattr(owner, key, None) is method and method.__code__ is code
            and (owner is not L0ThirdBspContext or key not in context.__dict__)
            for owner, key, method, code in _EVENT_REPLAY_METHODS
        )
    )



# Modules can replace a function object or its code. Restrict negative
# proofs to the original callables and the uninstrumented source policy.
from . import v70_local_evidence as _local_reference_module
_NATIVE_REFERENCE_QUERIES = tuple(
    (module, name, getattr(module, name), getattr(module, name).__code__)
    for module, names in (
        (_event_reference, ("_source_row_is_confirmed", "_right_side_preserves_terminal_extreme")),
        (_local_reference_module, ("_cross", "_entry")),
        (_local_reference_module.LocalEvidence, ("reference",)),
        (EventRoleProofs, ("reference_guard",)),
    ) for name in names
)


def _reference_queries_intact():
    return all(getattr(owner, name, None) is method and method.__code__ is code
               for owner, name, method, code in _NATIVE_REFERENCE_QUERIES)


_NATIVE_GRAPH_PIPELINE = tuple(
    (fn.__name__, fn, fn.__code__) for fn in (
        _cached_v27_completed_candidate_graph, _v27_completed_candidate_graph,
        _inject_confirmed_prefix_third_bsp_follow_completion,
        _v30_three_seg_strict_successor_qualified_graph, _v30_q0_survivor_graph,
        _v26_structural_completion_path, minimum_completed_prefix_path,
        _v26_structural_completion_path_pass, _v52_origin_quality_completion_path_pass,
        _formed_live_shape_ends, _candidate_terminal_is_v28_qualified,
        _candidate_terminal_is_directional_p1_p2_extreme,
        _post3_single_center_endpoint_exception_facts,
    )
)


def _native_graph_pipeline_intact():
    return all(globals().get(name) is fn and fn.__code__ is code
               for name, fn, code in _NATIVE_GRAPH_PIPELINE)


from . import same_horizon_queries as _visible_evidence
from . import final_raw_replay as _final_raw
