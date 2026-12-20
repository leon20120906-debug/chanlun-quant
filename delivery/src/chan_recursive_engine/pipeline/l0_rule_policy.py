"""Resolved V48 policy and pure ordering helpers.

The executable rule remains the existing five-stage pipeline:

``source -> candidate hard gates -> completion proof -> legal path -> projection``.

This module only centralizes the profile and ordering decisions shared by those
stages.  Candidate parsing, role interpretation, BSP checks, completion proof
builders and source audits remain independent executable gates in their
existing modules.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Mapping, Sequence


V43_RULE_STAGES = (
    "candidate",
    "hard_gate",
    "completion_proof",
    "legal_path",
    "output",
)

# Stable documentation IDs for the still-active V43 rulebook.  They organize
# the executable gates; this table does not replace or simulate those gates.
V43_RULE_IDS_BY_STAGE = {
    "candidate": (
        "SRC", "RANGE", "PROFILE", "EP-SHAPE", "EP-3", "EP-NAME",
        "EP-LONG", "EP-PREFIX3", "EP-REL", "EP-POST3", "EP-END",
        "EP-START", "HEAD-FIRST", "HEAD-MOVE",
    ),
    "hard_gate": (
        "ROLE", "CENTER", "UPGRADE", "FRONT", "FIRST-SEG", "BSP",
        "BSP-GATE", "ORIGIN-GATE",
    ),
    "completion_proof": (
        "ROOT", "SOFT3", "REV", "EVIDENCE", "SUCCESSOR", "ORIGIN-PROOF",
        "TAIL-PROOF", "BSP-PROOF",
    ),
    "legal_path": (
        "PATH", "LIVE-FIRST", "EXTREME", "TIE", "TWO-PASS", "COMPAT",
        "TAIL", "TAIL-BIND", "SCOPE", "FAILED", "CONF-SCOPE",
    ),
    "output": (
        "CHAIN", "PROJECT", "GEOMETRY", "COVER", "AUDIT", "NO-REPAIR",
        "COORD", "PUBLISH",
    ),
}


@dataclass(frozen=True)
class ResolvedEndpointRuleProfile:
    endpoint_policy: str
    use_legacy_endpoint_rules: bool
    require_strict_endpoints: bool
    protect_origin_prefix: bool
    preserve_non_extreme_front_members: bool
    allow_post3_endpoint_exception: bool
    allow_reverse_origin_gate: bool
    allow_strict_successor_confirmation: bool
    allow_legal_reverse_origin_break_confirmation: bool
    allow_reverse_third_bsp_completion: bool
    allow_same_direction_third_bsp_return_completion: bool
    allow_origin_prefix_member_overlap_completion: bool
    allow_terminal_pending_reverse_confirmation: bool
    prefer_long_forming_tail: bool
    require_extreme_forming_origin: bool


def resolve_endpoint_rule_profile(
    endpoint_policy: str,
) -> ResolvedEndpointRuleProfile:
    """Resolve an explicit endpoint policy without consulting environment state."""
    if endpoint_policy not in {"legacy_compatible", "strict"}:
        raise ValueError("invalid endpoint policy")
    legacy = endpoint_policy == "legacy_compatible"
    return ResolvedEndpointRuleProfile(
        endpoint_policy=endpoint_policy,
        use_legacy_endpoint_rules=legacy,
        require_strict_endpoints=not legacy,
        protect_origin_prefix=legacy,
        preserve_non_extreme_front_members=legacy,
        allow_post3_endpoint_exception=legacy,
        allow_reverse_origin_gate=legacy,
        allow_strict_successor_confirmation=legacy,
        allow_legal_reverse_origin_break_confirmation=legacy,
        allow_reverse_third_bsp_completion=legacy,
        allow_same_direction_third_bsp_return_completion=legacy,
        allow_origin_prefix_member_overlap_completion=False,
        allow_terminal_pending_reverse_confirmation=legacy,
        prefer_long_forming_tail=legacy,
        require_extreme_forming_origin=legacy,
    )


class CompletionPriority(IntEnum):
    PRIMARY = 0
    DELAYED_STRICT_SUCCESSOR = 1
    ROOTED_SUCCESSOR = 2
    REVERSE_ORIGIN_BREAK = 3
    TERMINAL_PENDING_REVERSE = 4
    DIRECT_REVERSE_THIRD_BSP = 5
    TERMINAL_REVERSE_THIRD_BSP = 6
    # Keep every older channel's relative order.  At the same confirmation
    # frontier this new non-root witness loses to all pre-V45 evidence.
    SAME_DIRECTION_THIRD_BSP_RETURN = 7
    # V47 is another ordinary non-root witness.  Preserve every older
    # channel's tie order at the same confirmation frontier.
    ORIGIN_PREFIX_MEMBER_OVERLAP = 8
    # V48 is a terminal-only fallback.  At the same confirmation frontier it
    # loses to every older channel while earliest confirmation remains first.
    TERMINAL_SHORT_REVERSE_ORIGIN_BREAK = 9
    CONFIRMED_REVERSE_ATOM_ORIGIN_BREAK = 10
    SAME_DIRECTION_THIRD_BSP_MEMBER_CONTACT = 11
    FORMAL_CENTER_OPPOSITE_CORE_CROSSING = 12
    FORMAL_CENTER_MEMBER_OVERLAP_BRIDGE = 13
    FORMAL_CENTER_NINE_MEMBER_UPGRADE = 14
    UNABSORBABLE_CONTINUATION_SUCCESSOR = 15
    # A boundary-spanning reference is selected by its real evidence frontier.
    # At a tie it yields to every existing independent completion channel.
    CROSS_BOUNDARY_REFERENCE_THIRD_BSP = 16
    # A reached legal entry's own fixed tail reference is a non-root hard cut.
    # It keeps the older evidence order when another channel confirms equally.
    ENTRY_TAIL_REFERENCE_THIRD_BSP = 17


class RootedCompletionPriority(IntEnum):
    IMMEDIATE = 0
    SUCCESSOR_CHAIN = 1


CompletionOption = tuple[IntEnum, Mapping[str, Any]]


def completion_available_frontier(witness: Mapping[str, Any]) -> int:
    """Return the maximum evidence frontier declared by this witness."""
    values = [
        int(witness[key])
        for key in (
            "confirmation_effective_seg_idx",
            "boundary_decision_asof_seg_idx",
            "evidence_confirmation_asof_seg_idx",
        )
        if witness.get(key) is not None
    ]
    if not values:
        raise ValueError("completion witness has no source-bound frontier")
    return max(values)


def completion_option_key(
    option: CompletionOption,
    *,
    earliest_confirmation: bool,
    source_bound_frontier: bool = False,
) -> tuple[int, int]:
    priority, witness = option
    return (
        (
            (
                completion_available_frontier(witness)
                if source_bound_frontier
                else int(witness["confirmation_effective_seg_idx"])
            )
            if earliest_confirmation
            else int(priority)
        ),
        int(priority) if earliest_confirmation else 0,
    )


def select_completion_witness(
    options: Sequence[CompletionOption],
    *,
    earliest_confirmation: bool,
    source_bound_frontier: bool = False,
) -> Mapping[str, Any] | None:
    if not options:
        return None
    return min(
        options,
        key=lambda option: completion_option_key(
            option,
            earliest_confirmation=earliest_confirmation,
            source_bound_frontier=source_bound_frontier,
        ),
    )[1]


def completion_confirmation_upper_bound(
    options: Sequence[CompletionOption],
    *,
    before_priority: IntEnum | None = None,
    source_bound_frontier: bool = False,
) -> int | None:
    values = [
        (
            completion_available_frontier(witness)
            if source_bound_frontier
            else int(witness["confirmation_effective_seg_idx"])
        )
        for priority, witness in options
        if before_priority is None or int(priority) < int(before_priority)
    ]
    return min(values) if values else None


@dataclass(frozen=True)
class LegalPathPreference:
    entries: tuple[tuple[Any, ...], ...]
    dominated_early_cut_count: int = 0
    extreme_first_comparison_state_count: int = 0
    extreme_first_rejected_completed_count: int = 0
    extreme_first_cross_direction_fallback_count: int = 0
    whole_formed_live_priority_state_count: int = 0


def prefer_legal_path_entries(
    viable: Sequence[tuple[Any, ...]],
    *,
    terminal_p2_by_end: Mapping[int, float],
    extreme_first_completed_cut: bool,
    origin_priority: bool,
    prefer_long_forming_tail: bool,
    structure_domain_reaches_physical_tail: bool,
    v35_terminal_start_priority: bool,
    epsilon: float,
) -> LegalPathPreference:
    """Apply the existing V43 preference after all hard gates and suffix checks."""
    completed = [entry for entry in viable if entry[4] == "complete"]
    formed_live = [entry for entry in viable if entry[4] == "formed_live"]
    whole_priority = bool(
        extreme_first_completed_cut
        and origin_priority
        and prefer_long_forming_tail
        and structure_domain_reaches_physical_tail
        and formed_live
        and len({entry[3] for entry in formed_live}) == 1
    )
    if whole_priority:
        return LegalPathPreference(
            entries=tuple(formed_live),
            whole_formed_live_priority_state_count=1,
        )

    if extreme_first_completed_cut and completed:
        directions = {entry[3] for entry in completed}
        if len(directions) == 1:
            direction = next(iter(directions))
            terminals = [terminal_p2_by_end[int(entry[1])] for entry in completed]
            selected = max(terminals) if direction == "up" else min(terminals)
            retained = tuple(
                entry
                for entry in completed
                if abs(terminal_p2_by_end[int(entry[1])] - selected) <= epsilon
            )
            rejected = len(completed) - len(retained)
            return LegalPathPreference(
                entries=retained,
                dominated_early_cut_count=rejected,
                extreme_first_comparison_state_count=1,
                extreme_first_rejected_completed_count=rejected,
            )
        return LegalPathPreference(
            entries=tuple(completed),
            extreme_first_cross_direction_fallback_count=1,
        )

    retained: list[tuple[Any, ...]] = []
    dominated_count = 0
    for entry in viable:
        _candidate, end, _is_walk, direction, _kind, score, _forced = entry
        terminal = terminal_p2_by_end[int(end)]
        dominated = any(
            other_direction == direction
            and other_end > end
            and (
                terminal_p2_by_end[int(other_end)] > terminal + epsilon
                if direction == "up"
                else terminal_p2_by_end[int(other_end)] < terminal - epsilon
            )
            and (
                other_score <= score
                if origin_priority
                else other_score[0] <= score[0]
                if v35_terminal_start_priority
                else True
            )
            for (
                _other_candidate,
                other_end,
                _other_is_walk,
                other_direction,
                _other_kind,
                other_score,
                _other_forced,
            ) in viable
        )
        if dominated:
            dominated_count += 1
        else:
            retained.append(entry)
    return LegalPathPreference(
        entries=tuple(retained),
        dominated_early_cut_count=dominated_count,
    )


__all__ = [
    "CompletionPriority",
    "LegalPathPreference",
    "ResolvedEndpointRuleProfile",
    "RootedCompletionPriority",
    "V43_RULE_STAGES",
    "V43_RULE_IDS_BY_STAGE",
    "completion_confirmation_upper_bound",
    "completion_available_frontier",
    "completion_option_key",
    "prefer_legal_path_entries",
    "resolve_endpoint_rule_profile",
    "select_completion_witness",
]
