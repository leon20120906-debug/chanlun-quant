"""V66 universal completeness witnesses: nine-member upgrade & unabsorbable continuation.

Chanlun completeness axiom ("走势终完美"):
1. Same-center nine-member upgrade (user rule #1 option 1): when a fixed formal
   center accumulates 9 confirmed members without an earlier 3B/3S termination,
   the current same-level movement completes at its real directional p2 extreme
   prior to the 9-member upgrade rather than deadlocking between forming-rejection
   and missing-crossing-completion.
2. Unabsorbable continuation successor completion: when a V28-strict candidate A
   is followed by an opposite-direction structure B (>=3 confirmed segments) and
   a natural-Q0 strict root C (directly or via rooted chain), and A is
   mathematically forbidden from continuing unsplit through the tail/root range
   (due to 9-member upgrade, DD/GG overlap, complete center in entry/connector,
   mandatory 3B/3S split/return, or physical-tail origin break), A completes at
   its real directional p2 extreme. Absorbable continuations remain unsplit.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from .fixed_core_member_continuity import fixed_core_pair_facts
from .v70_core_geometry_gate import possible_ninth_member, source_screen_enabled
from .l0_movement_classifier import (
    _l0_v2_hard_structure_violations,
)
from .l0_role_prefix import V9OpenRolePrefixIndex
from .l0_third_bsp import L0ThirdBspContext
from .source_segment_contract import checked_source_rows


NINE_UPGRADE_POLICY = "formal_center_fixed_core_nine_member_upgrade_v1"
NINE_UPGRADE_CHANNEL = "formal_center_nine_member_upgrade_completion"

UNABSORBABLE_SUCCESSOR_POLICY = (
    "unabsorbable_continuation_rooted_successor_completion_v1"
)
UNABSORBABLE_SUCCESSOR_CHANNEL = (
    "unabsorbable_continuation_successor_completion"
)

_EPSILON = 1e-10


def formal_center_nine_member_upgrade_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    strict_candidate_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    tail_hard_gates: Callable[[Sequence[Mapping[str, Any]]], bool],
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    strict_edges: frozenset[tuple[int, int]] | None = None,
    confirmation_upper_bound: int | None = None,
) -> dict[str, Any] | None:
    """Complete a strict walk before a confirmed 9-member same-center upgrade."""
    _ = segment_by_idx
    if third_bsp_context is None or not callable(tail_hard_gates):
        return None
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    if (
        not 0 <= start <= end < len(domain) - 1
        or end - start + 1 < 3
        or (end - start + 1) % 2 != 1
        or (
            candidate.get("qualified_by_strict_successor") is not True
            and (
                (strict_edges is not None and edge not in strict_edges)
                or not any(
                    int(native["end_offset"]) == end
                    and native.get("qualified_by_strict_successor") is not True
                    for native in strict_candidate_graph.get(start, ())
                )
            )
        )
    ):
        return None

    witness_prefix = domain[start : end + 2]
    if any(row.get("is_sure") is not True for row in witness_prefix):
        return None
    try:
        source_prefix = checked_source_rows(witness_prefix)
    except ValueError as exc:
        if not str(exc).startswith("observation_source_"):
            raise
        return None

    left, returning = source_prefix[:-1], source_prefix[-1]
    direction = str(left[0]["direction"])
    opposite = "down" if direction == "up" else "up" if direction == "down" else ""
    return_idx = int(returning["idx"])
    if (
        not opposite
        or candidate.get("direction") != direction
        or left[-1]["direction"] != direction
        or returning["direction"] != opposite
        or any(
            a["direction"] == b["direction"]
            for a, b in zip(source_prefix, source_prefix[1:])
        )
        or (
            confirmation_upper_bound is not None
            and return_idx >= int(confirmation_upper_bound)
        )
    ):
        return None

    endpoints = [float(row[key]) for row in left for key in ("p1", "p2")]
    origin, terminal = float(left[0]["p1"]), float(left[-1]["p2"])
    expected_origin = min(endpoints) if direction == "up" else max(endpoints)
    expected_terminal = max(endpoints) if direction == "up" else min(endpoints)
    walk_end_p2s = [float(row["p2"]) for row in left[2::2]]
    expected_walk_terminal = (
        (max(walk_end_p2s) if direction == "up" else min(walk_end_p2s))
        if walk_end_p2s
        else expected_terminal
    )
    if abs(origin - expected_origin) > _EPSILON or (
        abs(terminal - expected_terminal) > _EPSILON
        and abs(terminal - expected_walk_terminal) > _EPSILON
    ):
        return None

    if len(left) >= 5 and source_screen_enabled(third_bsp_context) and not possible_ninth_member(
        domain, left, start, end, direction, confirmation_upper_bound, "nine",
    ):
        return None

    # Candidate core options:
    # 1) If len(left) >= 5 and left has a selected formal last center, continue its fixed core.
    # 2) If len(left) == 3 (entry + first two core atoms: start, start+1, start+2) and
    #    (start+1, start+2, start+3) form a valid opposite-direction 3-seg core that reaches
    #    9 confirmed members, allow completing the 3-seg prefix at end before upgrade.
    core_candidates: list[tuple[list[int], list[int], float, float]] = []
    if len(left) >= 5:
        from .formal_center_crossing_completion import (
            _selected_bounded_roles,
        )

        roles = _selected_bounded_roles(
            domain, start, end + 2, left, third_bsp_context,
        )
        selection = roles.get("candidate_selection") or {}
        if (
            roles.get("valid") is True
            and not roles.get("protected_structure_violations")
            and selection.get("selected_interpretation_hard_clean") is not False
            and roles.get("centers")
            and _l0_v2_hard_structure_violations(
                {"segment_indices": [int(row["idx"]) for row in left]},
                segment_by_idx={int(row["idx"]): row for row in left},
                policy="ver9",
                role_payload=roles,
            )
            == []
        ):
            center = roles["centers"][-1]
            core = [int(v) for v in center.get("core_relative_offsets") or []]
            members = [
                int(v) for v in center.get("member_relative_offsets") or []
            ]
            if (
                len(core) == 3
                and core == list(range(core[0], core[0] + 3))
                and 0 < core[0] <= core[-1] < len(left) - 1
                and len(members) in {3, 5, 7}
                and members == list(range(core[0], members[-1] + 1))
                and members[-1] < len(left) - 1
                and left[core[0]]["direction"] == opposite
            ):
                zd = max(float(left[o]["low"]) for o in core)
                zg = min(float(left[o]["high"]) for o in core)
                if zd <= zg:
                    core_candidates.append(
                        (
                            [start + o for o in core],
                            [start + o for o in members],
                            zd,
                            zg,
                        )
                    )

    if len(left) == 3 and start + 3 < len(domain):
        core_offsets = [start + 1, start + 2, start + 3]
        core_rows = [domain[o] for o in core_offsets]
        if (
            all(r.get("is_sure") is True for r in core_rows)
            and str(core_rows[0]["direction"]) == opposite
        ):
            zd = max(float(r["low"]) for r in core_rows)
            zg = min(float(r["high"]) for r in core_rows)
            if zd <= zg:
                core_candidates.append((core_offsets, list(core_offsets), zd, zg))

    for core_abs, init_members_abs, zd, zg in core_candidates:
        member_dd = min(float(domain[o]["low"]) for o in init_members_abs)
        member_gg = max(float(domain[o]["high"]) for o in init_members_abs)
        extended_members = [int(domain[o]["idx"]) for o in init_members_abs]
        extension_pairs: list[dict[str, Any]] = []
        scan = init_members_abs[-1] + 1
        confirmation_position: int | None = None
        while scan + 1 < len(domain):
            pair = domain[scan : scan + 2]
            if any(row.get("is_sure") is not True for row in pair):
                break
            facts = fixed_core_pair_facts(
                pair[0],
                pair[1],
                zd=zd,
                zg=zg,
                member_dd=member_dd,
                member_gg=member_gg,
                walk_direction=direction,
                allow_failed_breakout_return=True,
            )
            if not facts["accepted"]:
                break
            pair_indices = [int(row["idx"]) for row in pair]
            extension_pairs.append(
                {
                    "segment_indices": pair_indices,
                    "pair_kind": str(facts["pair_kind"]),
                    "pre_pair_member_dd": float(facts["pre_pair_member_dd"]),
                    "pre_pair_member_gg": float(facts["pre_pair_member_gg"]),
                    "post_pair_member_dd": float(facts["post_pair_member_dd"]),
                    "post_pair_member_gg": float(facts["post_pair_member_gg"]),
                }
            )
            member_dd = float(facts["post_pair_member_dd"])
            member_gg = float(facts["post_pair_member_gg"])
            extended_members.extend(pair_indices)
            if len(extended_members) >= 9:
                confirmation_position = scan + 1
                break
            scan += 2

        if confirmation_position is None or confirmation_position < end + 1:
            continue
        confirmation_idx = int(domain[confirmation_position]["idx"])
        if (
            confirmation_upper_bound is not None
            and confirmation_idx >= int(confirmation_upper_bound)
        ):
            continue
        try:
            confirmation_source = checked_source_rows(
                domain[start : confirmation_position + 1]
            )
        except ValueError as exc:
            if not str(exc).startswith("observation_source_"):
                raise
            continue
        if any(row.get("is_sure") is not True for row in confirmation_source):
            continue
        if any(
            a["direction"] == b["direction"]
            for a, b in zip(confirmation_source, confirmation_source[1:])
        ):
            continue
        reverse_tail = confirmation_source[len(left) :]
        reverse_prices = [
            float(row[key]) for row in reverse_tail for key in ("p1", "p2")
        ]
        if (
            (direction == "up" and max(reverse_prices) > terminal + _EPSILON)
            or (
                direction == "down"
                and min(reverse_prices) < terminal - _EPSILON
            )
            or not tail_hard_gates(reverse_tail)
        ):
            continue
        return {
            "policy": NINE_UPGRADE_POLICY,
            "confirmation_channel": NINE_UPGRADE_CHANNEL,
            "completed_candidate_range": [
                int(left[0]["idx"]),
                int(left[-1]["idx"]),
            ],
            "completed_candidate_start_is_directional_extreme": True,
            "completed_candidate_terminal_is_directional_extreme": bool(
                abs(terminal - expected_terminal) <= _EPSILON
            ),
            "cut_extreme_global_idx": int(left[-1]["idx"]),
            "cut_extreme_price": terminal,
            "cut_extreme_basis": "directional_segment_end_vertex_p2_before_nine_member_upgrade",
            "reverse_structure_range": [return_idx, confirmation_idx],
            "reverse_structure_segment_count": len(reverse_tail),
            "reverse_structure_direction": opposite,
            "reverse_structure_requires_own_completion": False,
            "reverse_structure_hard_gates_passed": True,
            "source_atoms_all_confirmed": True,
            "terminal_only_non_recursive": False,
            "eligible_for_rooted_completion": False,
            "qualified_by_strict_successor": bool(
                candidate.get("qualified_by_strict_successor")
            ),
            "fixed_core_nine_member_transition": {
                "center_core_global_indices": [
                    int(domain[o]["idx"]) for o in core_abs
                ],
                "center_member_global_indices": extended_members,
                "extension_pairs": extension_pairs,
                "transition_member_count": len(extended_members),
                "zd": zd,
                "zg": zg,
                "confirmation_effective_seg_idx": confirmation_idx,
            },
            "return_global_idx": return_idx,
            "confirmation_effective_seg_idx": confirmation_idx,
            "evidence_confirmation_asof_seg_idx": confirmation_idx,
            "boundary_decision_asof_seg_idx": confirmation_idx,
        }
    return None


def _continuation_breaks_origin(
    domain_span: Sequence[Mapping[str, Any]],
    physical_span: Sequence[Mapping[str, Any]],
) -> bool:
    """The existing V66 origin gate, using this level's p1/p2 only.

    Keep the original comparisons, tolerance, and physical-span fallback so
    boolean tail feasibility and detailed completion evidence cannot drift.
    """
    if not domain_span:
        return False
    direction = str(domain_span[0].get("direction") or "")
    if direction not in ("up", "down"):
        return False
    origin = float(domain_span[0]["p1"])
    phys_check = physical_span if physical_span else domain_span
    if direction == "up":
        bound = origin - _EPSILON
        for r in phys_check:
            if float(r["p1"]) < bound or float(r["p2"]) < bound:
                return True
        return False
    bound = origin + _EPSILON
    for r in phys_check:
        if float(r["p1"]) > bound or float(r["p2"]) > bound:
            return True
    return False


def _unsplit_continuation_blocked_reasons(
    domain_span: Sequence[Mapping[str, Any]],
    physical_span: Sequence[Mapping[str, Any]],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    stable_ddgg_fn: Callable[..., Any],
    forming_bsp_fn: Callable[..., Mapping[str, Any]],
    open_role_index: V9OpenRolePrefixIndex | None = None,
    domain_start_offset: int = 0,
    domain_end_offset: int | None = None,
    stop_after_first_block: bool = False,
    stable_ddgg_rows: Sequence[Mapping[str, Any]] | None = None,
    stable_ddgg_start_offset: int = 0,
    stable_ddgg_end_offset: int | None = None,
    stable_ddgg_index_factory: Callable[[], Any] | None = None,
) -> list[str]:
    """Return hard structural reasons forbidding this continuation as one walk.

    Boolean feasibility callers may stop at the first blocking gate. Detailed
    completion witnesses retain the default exhaustive reason collection.
    """
    reasons: list[str] = []
    if not domain_span:
        return reasons
    phys_check = physical_span if physical_span else domain_span
    if _continuation_breaks_origin(domain_span, phys_check):
        reasons.append("continuation_breaks_origin")
        if stop_after_first_block:
            return reasons
    if open_role_index is not None:
        open_wit = open_role_index.witness(
            domain_start_offset,
            (domain_start_offset + len(domain_span) - 1)
            if domain_end_offset is None
            else domain_end_offset,
        )
    else:
        open_wit = V9OpenRolePrefixIndex(
            domain_span, preserve_non_extreme_front_members=True
        ).witness()
    if open_wit is not None:
        reasons.extend(
            str(item) for item in open_wit.get("blocking_conditions") or ["forming_no_legal_role_frontier"]
        )
        if stop_after_first_block:
            return sorted(set(reasons))
    if stable_ddgg_rows is None:
        ddgg_witness = stable_ddgg_fn(
            domain_span, allow_failed_breakout_return=True
        )
    else:
        if stable_ddgg_index_factory is not None:
            stable_ddgg_index = stable_ddgg_index_factory()
            if stable_ddgg_index is None:
                ddgg_witness = stable_ddgg_fn(
                    stable_ddgg_rows,
                    start_offset=stable_ddgg_start_offset,
                    end_offset=stable_ddgg_end_offset,
                    allow_failed_breakout_return=True,
                )
            else:
                ddgg_witness = stable_ddgg_index.witness(
                    stable_ddgg_start_offset,
                    len(stable_ddgg_rows) - 1
                    if stable_ddgg_end_offset is None else stable_ddgg_end_offset,
                )
        else:
            ddgg_witness = stable_ddgg_fn(
                stable_ddgg_rows,
                start_offset=stable_ddgg_start_offset,
                end_offset=stable_ddgg_end_offset,
                allow_failed_breakout_return=True,
            )
    if ddgg_witness is not None:
        reasons.append("unabsorbable_ddgg_overlap")
        if stop_after_first_block:
            return sorted(set(reasons))
    if third_bsp_context is not None and phys_check:
        # This caller consumes only passed/violations. Preserve the exact
        # public signature and all observable calls for non-native predicates.
        projection = {}
        if type(phys_check) in (tuple, list) and len(phys_check) >= 193:
            from .l0_whole_priority import _can_project_forming_blockers
            if _can_project_forming_blockers(forming_bsp_fn, third_bsp_context):
                projection["_only_blockers"] = True
        bsp_facts = forming_bsp_fn(
            phys_check,
            third_bsp_context=third_bsp_context,
            preserve_non_extreme_front_members=True,
            **projection,
        )
        if not bsp_facts.get("passed", True):
            reasons.extend(
                str(v) for v in bsp_facts.get("violations") or ["forming_tail_third_bsp_violation"]
            )
    return sorted(set(reasons))


def reverse_prefix_predecessor_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    confirmed_reverse: Mapping[str, Any],
    *,
    center_break: Mapping[str, Any],
    stable_ddgg_fn: Callable[..., Any],
    forming_bsp_fn: Callable[..., Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Prove a center break and a separate reversal at the confirmation frontier."""
    from .fixed_core_member_continuity import bridge_source_fields_were_explicit

    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    direction = str(candidate["direction"])
    reverse_direction = "down" if direction == "up" else "up"
    reverse_range = confirmed_reverse["completed_candidate_range"]
    reverse_break = confirmed_reverse["reverse_structure_range"]
    frontier = int(confirmed_reverse["confirmation_effective_seg_idx"])
    span = domain[start : end + 5]
    if (
        str(domain[end + 1]["direction"]) != reverse_direction
        or int(domain[end + 1]["idx"]) != reverse_range[0]
        or int(span[-1]["idx"]) != frontier
        or center_break["confirmation_effective_seg_idx"] != reverse_range[0]
        or candidate.get("qualified_by_strict_successor") is True
        or any(
            row.get("is_sure") is not True or not bridge_source_fields_were_explicit(row)
            for row in span
        )
    ):
        return None

    bounded = L0ThirdBspContext(span, protect_origin_prefix=True)
    reasons = _unsplit_continuation_blocked_reasons(
        span, span,
        third_bsp_context=bounded,
        stable_ddgg_fn=stable_ddgg_fn,
        forming_bsp_fn=forming_bsp_fn,
        open_role_index=V9OpenRolePrefixIndex(
            span,
            preserve_non_extreme_front_members=True,
            require_disjoint_partial_core=True,
        ),
    )
    if not {"center_dd_gg_overlap", "partial_center_known_dd_gg_overlap", "unabsorbable_ddgg_overlap"}.intersection(reasons):
        return None

    return {
        "policy": UNABSORBABLE_SUCCESSOR_POLICY,
        "confirmation_channel": UNABSORBABLE_SUCCESSOR_CHANNEL,
        "successor_proof_kind": "confirmed_reverse_prefix_turn",
        "qualified_by_strict_successor": False,
        "completed_candidate_range": [int(domain[start]["idx"]), int(domain[end]["idx"])],
        "reverse_structure_range": list(reverse_range),
        "reverse_structure_segment_count": 3,
        "reverse_structure_direction": reverse_direction,
        "reverse_structure_terminal_is_directional_extreme": False,
        "source_atoms_all_confirmed": True,
        "reverse_structure_requires_own_completion": True,
        "reverse_structure_completion_channel": confirmed_reverse["confirmation_channel"],
        "reverse_physical_tail_range": list(reverse_break),
        "third_bsp_event": dict(center_break["third_bsp_event"]),
        "unabsorbable_continuation_reasons": reasons,
        "confirmation_effective_seg_idx": frontier,
        "boundary_decision_asof_seg_idx": frontier,
        "evidence_confirmation_asof_seg_idx": frontier,
    }


def unabsorbable_continuation_successor_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    qualified_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    rooted_completion_map: Mapping[tuple[int, int], Mapping[str, Any]],
    legacy_strict_confirmation_map: Mapping[tuple[int, int], Mapping[str, Any]],
    delayed_reverse_eligible_edges: frozenset[tuple[int, int]],
    natural_root_ranges: Mapping[tuple[int, int], str],
    strict_edges: frozenset[tuple[int, int]],
    third_bsp_context: L0ThirdBspContext | None,
    stable_ddgg_fn: Callable[..., Any],
    forming_bsp_fn: Callable[..., Mapping[str, Any]],
    terminal_is_extreme: Callable[[Mapping[str, Any]], bool],
    existing_confirmations: Mapping[tuple[int, int], Mapping[str, Any]] | None = None,
    confirmation_upper_bound: int | None = None,
    _shared_open_index: V9OpenRolePrefixIndex | None = None,
    _shared_ddgg_index_factory: Callable[[], Any] | None = None,
    _shared_physical_rows: Sequence[Mapping[str, Any]] | None = None,
    _shared_physical_positions: Mapping[int, int] | None = None,
    _shared_domain_positions: Mapping[int, int] | None = None,
    _shared_physical_suffixes: dict[int, Sequence[Mapping[str, Any]]] | None = None,
    _full_tail_blocked_cache: dict[int, bool] | None = None,
    _span_reasons_cache: dict[tuple[int, int], list[str]] | None = None,
    _external_span_reasons_cache: dict[tuple[int, int, int], list[str]] | None = None,
    _full_tail_reasons_cache: dict[int, list[str]] | None = None,
    _external_full_tail_reasons_cache: dict[tuple[int, int, int, int, int, int], list[str]] | None = None,
) -> dict[str, Any] | None:
    """Complete a strict walk via rooted successor ONLY when single-walk continuation is illegal."""
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    is_v30_qualified = candidate.get("qualified_by_strict_successor") is True
    if (
        (edge not in strict_edges and not is_v30_qualified)
        or (not terminal_is_extreme(candidate) and not is_v30_qualified)
        or any(r.get("is_sure") is False for r in domain[start : end + 1])
    ):
        return None

    direction = str(candidate.get("direction") or "")
    opposite = "down" if direction == "up" else "up" if direction == "down" else ""
    if not opposite:
        return None

    phys_rows = (
        _shared_physical_rows
        if _shared_physical_rows is not None
        else list(third_bsp_context.rows) if third_bsp_context is not None else list(domain)
    )
    phys_pos_by_idx = (
        _shared_physical_positions
        if _shared_physical_positions is not None
        else {int(r["idx"]): i for i, r in enumerate(phys_rows)}
    )
    full_phys_from_start: Sequence[Mapping[str, Any]] | None = None

    def physical_suffix() -> Sequence[Mapping[str, Any]]:
        nonlocal full_phys_from_start
        if full_phys_from_start is not None:
            return full_phys_from_start
        cached = (
            _shared_physical_suffixes.get(start)
            if _shared_physical_suffixes is not None else None
        )
        if cached is None:
            start_idx = int(domain[start]["idx"])
            phys_start = phys_pos_by_idx.get(start_idx)
            cached = (
                phys_rows[phys_start:]
                if phys_start is not None else domain[start:]
            )
            if _shared_physical_suffixes is not None:
                _shared_physical_suffixes[start] = cached
        full_phys_from_start = cached
        return cached

    # Preserve the original eager source validation for callers outside the
    # guarded shared-data lane.  Only that lane may safely skip materializing
    # an already checked suffix on a cache hit.
    if _shared_physical_suffixes is None:
        physical_suffix()

    # Fast gate: if the entire remaining domain/physical tail from `start` is
    # still a valid single continuing movement, NEVER split via successor chain!
    tail_blocked = (
        _full_tail_blocked_cache.get(start)
        if _full_tail_blocked_cache is not None else None
    )
    if tail_blocked is None:
        full_phys_from_start = physical_suffix()
        tail_blocked = bool(_unsplit_continuation_blocked_reasons(
            domain[start:],
            full_phys_from_start,
            third_bsp_context=third_bsp_context,
            stable_ddgg_fn=stable_ddgg_fn,
            forming_bsp_fn=forming_bsp_fn,
            open_role_index=_shared_open_index,
            domain_start_offset=start,
            domain_end_offset=len(domain) - 1,
            stop_after_first_block=True,
            stable_ddgg_rows=(domain if _shared_ddgg_index_factory is not None else None),
            stable_ddgg_start_offset=start,
            stable_ddgg_end_offset=len(domain) - 1,
            stable_ddgg_index_factory=_shared_ddgg_index_factory,
        ))
        if _full_tail_blocked_cache is not None:
            _full_tail_blocked_cache[start] = tail_blocked
    if not tail_blocked:
        return None

    idx_to_dom_pos = (
        _shared_domain_positions
        if _shared_domain_positions is not None
        else {int(r["idx"]): i for i, r in enumerate(domain)}
    )
    reverse_start = end + 1
    options: list[
        tuple[int, int, int, int, Mapping[str, Any], Mapping[str, Any], str, Any, list[int], str]
    ] = []
    for reverse in qualified_graph.get(reverse_start, ()):
        reverse_end = int(reverse["end_offset"])
        rev_edge = (reverse_start, reverse_end + 1)
        if (
            reverse_end - reverse_start + 1 < 3
            or reverse.get("direction") != opposite
            or any(r.get("is_sure") is False for r in domain[reverse_start : reverse_end + 1])
        ):
            continue
        reverse_range = [
            int(domain[reverse_start]["idx"]),
            int(domain[reverse_end]["idx"]),
        ]
        child_options: list[tuple[int, str, Mapping[str, Any], list[int], str]] = []
        if rev_edge in delayed_reverse_eligible_edges and legacy_strict_confirmation_map.get(rev_edge) is not None:
            c = legacy_strict_confirmation_map[rev_edge]
            rr = [int(v) for v in (c.get("confirmation_root_range") or [])]
            if (
                len(rr) == 2
                and c.get("confirmation_root_natural_q0") is True
                and c.get("confirmation_root_terminal_is_directional_extreme") is True
                and rr[0] > reverse_range[-1]
                and int(c.get("confirmation_effective_seg_idx") or -1) == rr[-1]
                and tuple(rr) in natural_root_ranges
            ):
                child_options.append((0, "direct_strict_successor", c, rr, natural_root_ranges[tuple(rr)]))
        if rooted_completion_map.get(rev_edge) is not None:
            c = rooted_completion_map[rev_edge]
            rr = [int(v) for v in (c.get("confirmation_root_range") or [])]
            if (
                len(rr) == 2
                and c.get("confirmation_root_natural_q0") is True
                and c.get("confirmation_root_terminal_is_directional_extreme") is True
                and rr[0] > reverse_range[-1]
                and int(c.get("confirmation_effective_seg_idx") or -1) == rr[-1]
                and tuple(rr) in natural_root_ranges
            ):
                child_options.append((1, "rooted_successor_chain", c, rr, natural_root_ranges[tuple(rr)]))
        if (
            existing_confirmations is not None
            and existing_confirmations.get(rev_edge) is not None
            and existing_confirmations[rev_edge].get("successor_proof_kind") != "confirmed_reverse_prefix_turn"
            and (
                terminal_is_extreme(reverse)
                or reverse.get("qualified_by_strict_successor") is True
            )
        ):
            c = existing_confirmations[rev_edge]
            child_options.append((2, "confirmed_reverse_completion_chain", c, list(reverse_range), opposite))
        if (
            rev_edge == (reverse_start, len(domain))
            and rev_edge in strict_edges
            and reverse_end - reverse_start + 1 >= 5
            and terminal_is_extreme(reverse)
        ):
            child_options.append(
                (
                    2,
                    "terminal_natural_q0_strict_structure",
                    {"confirmation_channel": "terminal_natural_q0_strict_structure"},
                    list(reverse_range),
                    opposite,
                )
            )
        for priority, kind, child, root_range, root_dir in child_options:
            confirm_idx = int(root_range[-1])
            if confirmation_upper_bound is not None and confirm_idx >= int(confirmation_upper_bound):
                continue
            root_end_pos = idx_to_dom_pos.get(confirm_idx)
            if root_end_pos is None:
                continue
            reason_data: int | list[str]
            if _span_reasons_cache is None:
                reason_data = _unsplit_continuation_blocked_reasons(
                    domain[start : root_end_pos + 1],
                    domain[start : root_end_pos + 1],
                    third_bsp_context=third_bsp_context,
                    stable_ddgg_fn=stable_ddgg_fn,
                    forming_bsp_fn=forming_bsp_fn,
                )
            else:
                reason_data = root_end_pos
            options.append(
                (
                    confirm_idx,
                    priority,
                    reverse_end,
                    int(reverse.get("segment_count") or 0),
                    reverse,
                    child,
                    kind,
                    reason_data,
                    root_range,
                    root_dir,
                )
            )
    if not options and reverse_start < len(domain):
        origin = float(domain[start]["p1"])
        for rev_pos in range(reverse_start, len(domain)):
            if domain[rev_pos].get("is_sure") is False:
                break
            r_p1 = float(domain[rev_pos]["p1"])
            r_p2 = float(domain[rev_pos]["p2"])
            broke = (
                min(r_p1, r_p2) < origin - _EPSILON
                if direction == "up"
                else max(r_p1, r_p2) > origin + _EPSILON
            )
            if not broke:
                continue
            confirm_idx = int(domain[rev_pos]["idx"])
            if (
                confirmation_upper_bound is not None
                and confirm_idx >= int(confirmation_upper_bound)
            ):
                break
            rr = [int(domain[reverse_start]["idx"]), confirm_idx]
            options.append(
                (
                    confirm_idx,
                    3,
                    rev_pos,
                    rev_pos - reverse_start + 1,
                    {
                        "start_offset": reverse_start,
                        "end_offset": rev_pos,
                        "direction": opposite,
                    },
                    {"confirmation_channel": "confirmed_reverse_origin_break_rescue"},
                    "confirmed_reverse_origin_break_rescue",
                    ["continuation_breaks_origin"],
                    rr,
                    opposite,
                )
            )
            break
    if not options:
        return None
    confirm_idx, _, reverse_end, _, reverse, child, kind, reason_data, root_range, root_dir = min(
        options, key=lambda item: item[:4]
    )
    if isinstance(reason_data, list):
        reasons = reason_data
    else:
        root_end_pos = int(reason_data)
        span_key = (start, int(root_end_pos))
        ext_key = (
            (
                int(third_bsp_context.rows[0]["idx"]),
                int(domain[start]["idx"]),
                int(domain[root_end_pos]["idx"]),
            )
            if (
                _external_span_reasons_cache is not None
                and third_bsp_context is not None
                and third_bsp_context._bsp_reads is None
                and third_bsp_context.rows
                and root_end_pos + 2 < len(domain)
                and domain[root_end_pos + 1].get("is_sure") is True
            )
            else None
        )
        reasons = (
            _span_reasons_cache.get(span_key)
            if _span_reasons_cache is not None else None
        )
        if reasons is None and ext_key is not None and _external_span_reasons_cache is not None:
            cached_ext = _external_span_reasons_cache.get(ext_key)
            if cached_ext is not None:
                reasons = list(cached_ext)
                if _span_reasons_cache is not None:
                    _span_reasons_cache[span_key] = reasons
        if reasons is None:
            reasons = _unsplit_continuation_blocked_reasons(
                domain[start : root_end_pos + 1],
                domain[start : root_end_pos + 1],
                third_bsp_context=third_bsp_context,
                stable_ddgg_fn=stable_ddgg_fn,
                forming_bsp_fn=forming_bsp_fn,
                open_role_index=_shared_open_index,
                domain_start_offset=start,
                domain_end_offset=root_end_pos,
            )
            if _span_reasons_cache is not None:
                _span_reasons_cache[span_key] = reasons
            if ext_key is not None and _external_span_reasons_cache is not None:
                _external_span_reasons_cache[ext_key] = list(reasons)
    # Full-tail reasons are a fallback for the selected certificate only.
    # They do not participate in option selection. Keep every span's complete
    # checks above, and collect this complete fallback only if it is used.
    if not reasons:
        ft_cached = (
            _full_tail_reasons_cache.get(start)
            if _full_tail_reasons_cache is not None
            else None
        )
        full_phys_from_start = (
            physical_suffix() if ft_cached is None else None
        )
        ft_ext_key = (
            (
                int(third_bsp_context.rows[0]["idx"]),
                int(domain[start]["idx"]),
                int(domain[-1]["idx"]),
                int(full_phys_from_start[-1]["idx"]),
                len(domain) - start,
                len(full_phys_from_start),
            )
            if (
                _external_full_tail_reasons_cache is not None
                and third_bsp_context is not None
                and third_bsp_context._bsp_reads is None
                and third_bsp_context.rows
                and full_phys_from_start is not None
                and full_phys_from_start
            )
            else None
        )
        if ft_cached is not None:
            reasons = list(ft_cached)
        elif (
            ft_ext_key is not None
            and _external_full_tail_reasons_cache is not None
            and ft_ext_key in _external_full_tail_reasons_cache
        ):
            reasons = list(_external_full_tail_reasons_cache[ft_ext_key])
            if _full_tail_reasons_cache is not None:
                _full_tail_reasons_cache[start] = list(reasons)
        else:
            assert full_phys_from_start is not None
            reasons = _unsplit_continuation_blocked_reasons(
                domain[start:],
                full_phys_from_start,
                third_bsp_context=third_bsp_context,
                stable_ddgg_fn=stable_ddgg_fn,
                forming_bsp_fn=forming_bsp_fn,
                open_role_index=_shared_open_index,
                domain_start_offset=start,
                domain_end_offset=len(domain) - 1,
                stable_ddgg_rows=(domain if _shared_ddgg_index_factory is not None else None),
                stable_ddgg_start_offset=start,
                stable_ddgg_end_offset=len(domain) - 1,
                stable_ddgg_index_factory=_shared_ddgg_index_factory,
            )
            if _full_tail_reasons_cache is not None:
                _full_tail_reasons_cache[start] = list(reasons)
            if ft_ext_key is not None and _external_full_tail_reasons_cache is not None:
                _external_full_tail_reasons_cache[ft_ext_key] = list(reasons)
    reverse_range = [
        int(domain[reverse_start]["idx"]),
        int(domain[reverse_end]["idx"]),
    ]
    frontier_idx = int(domain[-1]["idx"])
    return {
        "policy": UNABSORBABLE_SUCCESSOR_POLICY,
        "confirmation_channel": UNABSORBABLE_SUCCESSOR_CHANNEL,
        "successor_proof_kind": kind,
        "qualified_by_strict_successor": bool(
            candidate.get("qualified_by_strict_successor")
        ),
        "completed_candidate_range": [
            int(domain[start]["idx"]),
            int(domain[end]["idx"]),
        ],
        "reverse_structure_range": reverse_range,
        "reverse_structure_segment_count": reverse_end - reverse_start + 1,
        "reverse_structure_direction": opposite,
        "reverse_structure_terminal_is_directional_extreme": bool(
            terminal_is_extreme(reverse)
        ),
        "source_atoms_all_confirmed": True,
        "reverse_structure_requires_own_completion": True,
        "reverse_structure_completion_channel": str(
            child.get("confirmation_channel") or ""
        ),
        "confirmation_root_range": root_range,
        "confirmation_root_direction": root_dir,
        "confirmation_root_natural_q0": bool(tuple(root_range) in natural_root_ranges),
        "confirmation_root_terminal_is_directional_extreme": True,
        "unabsorbable_continuation_reasons": reasons,
        "confirmation_effective_seg_idx": confirm_idx,
        "boundary_decision_asof_seg_idx": max(confirm_idx, frontier_idx),
        "evidence_confirmation_asof_seg_idx": max(confirm_idx, frontier_idx),
    }


def apply_dead_end_unabsorbable_successor_rescue(
    domain: Sequence[Mapping[str, Any]],
    qualified_structure_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    completed: dict[int, list[dict[str, Any]]],
    confirmations: dict[tuple[int, int], dict[str, Any]],
    *,
    rooted_completion_map: Mapping[tuple[int, int], Mapping[str, Any]],
    legacy_strict_confirmation_map: Mapping[tuple[int, int], Mapping[str, Any]],
    delayed_reverse_eligible_edges: frozenset[tuple[int, int]],
    natural_root_ranges: Mapping[tuple[int, int], str],
    strict_edges: frozenset[tuple[int, int]],
    third_bsp_context: L0ThirdBspContext | None,
    stable_ddgg_fn: Callable[..., Any],
    forming_bsp_fn: Callable[..., Mapping[str, Any]],
    terminal_is_extreme: Callable[[Mapping[str, Any]], bool],
    terminal_pending_allowed: Callable[[int], bool] | None = None,
    _external_span_reasons_cache: dict[tuple[int, int, int], list[str]] | None = None,
    _external_full_tail_reasons_cache: dict[tuple[int, int, int, int, int, int], list[str]] | None = None,
) -> None:
    """Rescue dead-end start offsets where single-walk continuation is illegal and no path reaches tail."""
    if not domain or third_bsp_context is None:
        return
    size = len(domain)
    phys_rows = list(third_bsp_context.rows)
    phys_pos_by_idx = {int(r["idx"]): i for i, r in enumerate(phys_rows)}
    shared_open_index: V9OpenRolePrefixIndex | None = None
    shared_ddgg_index: Any = None
    shared_domain_positions: dict[int, int] | None = None
    shared_physical_suffixes: dict[int, Sequence[Mapping[str, Any]]] = {}

    # Truncated prefixes retain fresh construction. Full-domain queries can
    # stop at an independently closed canonical pair. Other cases use the
    # complete index, including a possible continuation of its last pair.
    from .l0_whole_priority import (
        V9NineRoleFeasibilityIndex,
        _TerminalConflictQueries,
        _local_terminal_supported,
        V9UnabsorbableDdggIndex,
        _forming_tail_third_bsp_facts,
        stable_terminal_unabsorbable_ddgg_witness,
    )

    from math import isfinite

    shared_ddgg_supported: bool | None = None

    def shared_optimization_supported() -> bool:
        """Use result-sharing only on the exact native, non-capturing lane."""
        nonlocal shared_ddgg_supported
        if shared_ddgg_supported is not None:
            return shared_ddgg_supported
        read_index = getattr(third_bsp_context, "_bsp_reads", None)
        collector_active = bool(
            read_index is not None
            and getattr(read_index, "collector", None) is not None
        )
        directions: list[str] = []
        native_rows = not collector_active
        seen_indices: set[int] = set()
        if native_rows:
            for row in domain:
                if type(row) is not dict or type(row.get("idx")) is not int:
                    native_rows = False
                    break
                idx = row["idx"]
                if idx in seen_indices or row.get("is_sure") is not True:
                    native_rows = False
                    break
                seen_indices.add(idx)
                direction = row.get("direction")
                if type(direction) is not str or direction not in {"up", "down"}:
                    native_rows = False
                    break
                directions.append(direction)
                if any(
                    type(row.get(field)) not in (int, float)
                    or not isfinite(float(row[field]))
                    for field in ("p1", "p2", "low", "high")
                ):
                    native_rows = False
                    break
        shared_ddgg_supported = bool(
            native_rows
            and stable_ddgg_fn is stable_terminal_unabsorbable_ddgg_witness
            and forming_bsp_fn is _forming_tail_third_bsp_facts
            and all(left != right for left, right in zip(directions, directions[1:]))
        )
        return shared_ddgg_supported

    def open_index() -> V9OpenRolePrefixIndex:
        nonlocal shared_open_index
        if shared_open_index is None:
            shared_open_index = V9OpenRolePrefixIndex(
                domain, preserve_non_extreme_front_members=True
            )
        return shared_open_index

    def ddgg_index() -> Any:
        nonlocal shared_ddgg_index
        if shared_ddgg_index is None:
            if _local_terminal_supported(domain, third_bsp_context):
                shared_ddgg_index = _TerminalConflictQueries(domain)
            else:
                shared_ddgg_index = V9UnabsorbableDdggIndex(
                    V9NineRoleFeasibilityIndex(
                        domain, allow_failed_breakout_return=True,
                    )
                )
        return shared_ddgg_index

    tail_legal_cache: dict[int, bool] = {}
    tail_fully_evaluated: set[int] = set()
    full_tail_blocked_cache: dict[int, bool] = {}
    span_reasons_cache: dict[tuple[int, int], list[str]] = {}
    full_tail_reasons_cache: dict[int, list[str]] = {}
    physical_domain_identical: bool | None = None
    last_unsure_pos = -1
    for _u_pos in range(size - 1, -1, -1):
        if domain[_u_pos].get("is_sure") is False:
            last_unsure_pos = _u_pos
            break

    def can_form_tail(pos: int) -> bool:
        if pos in tail_legal_cache:
            return tail_legal_cache[pos]
        if not (0 <= pos < size):
            tail_legal_cache[pos] = False
            return False
        if terminal_pending_allowed is not None:
            ok_pending = bool(terminal_pending_allowed(pos))
            tail_legal_cache[pos] = ok_pending
            return ok_pending
        if pos <= last_unsure_pos:
            tail_legal_cache[pos] = False
            return False
        known = domain[pos:]
        p_pos = phys_pos_by_idx.get(int(domain[pos]["idx"]))
        phys = (
            known
            if (pos > 0 or len(known) >= 3)
            else (phys_rows[p_pos:] if p_pos is not None else known)
        )
        # This caller only needs a boolean. Once the origin is broken, no
        # role, DD/GG or BSP calculation can make this exact tail admissible.
        # Detailed completion witnesses still collect all reasons below.
        if _continuation_breaks_origin(known, phys):
            tail_legal_cache[pos] = False
            tail_fully_evaluated.add(pos)
            return False
        reasons = _unsplit_continuation_blocked_reasons(
            known,
            phys,
            third_bsp_context=third_bsp_context,
            stable_ddgg_fn=stable_ddgg_fn,
            forming_bsp_fn=forming_bsp_fn,
            open_role_index=open_index(),
            domain_start_offset=pos,
            domain_end_offset=size - 1,
            stop_after_first_block=True,
            stable_ddgg_rows=(domain if shared_optimization_supported() else None),
            stable_ddgg_start_offset=pos,
            stable_ddgg_end_offset=size - 1,
            stable_ddgg_index_factory=(
                ddgg_index if shared_optimization_supported() else None
            ),
        )
        tail_legal_cache[pos] = len(reasons) == 0
        tail_fully_evaluated.add(pos)
        return tail_legal_cache[pos]

    # Fast forward DFS from (0, ""): check if head `0` can ALREADY reach a legal
    # forming/completed tail without evaluating `can_form_tail` across dead positions!
    visited_fwd: set[tuple[int, str]] = set()
    stack_fwd: list[tuple[int, str]] = [(0, "")]
    while stack_fwd:
        pos, prior = stack_fwd.pop()
        if (pos, prior) in visited_fwd:
            continue
        visited_fwd.add((pos, prior))
        cands = completed.get(pos, ())
        pushed_child = False
        # Push smaller `nxt` first so `.pop()` explores largest `nxt` (closest to tail) first!
        for cand in cands:
            d = str(cand.get("direction") or "")
            if d == prior:
                continue
            nxt = int(cand["end_offset"]) + 1
            if nxt == size and (pos, size) in confirmations:
                return
            if nxt < size and (nxt, d) not in visited_fwd:
                stack_fwd.append((nxt, d))
                pushed_child = True
        # Check direct tail formation at leaf/frontier states first, or if children return
        if not pushed_child and (
            prior == "" or str(domain[pos].get("direction") or "") != prior
        ):
            if can_form_tail(pos):
                return
    # Also check any non-leaf visited states in descending `pos` order
    for pos, prior in sorted(visited_fwd, key=lambda s: -s[0]):
        if (
            prior == "" or str(domain[pos].get("direction") or "") != prior
        ) and can_form_tail(pos):
            return

    # Only if `(0, "")` truly dead-ended (<2% of calls), compute full backward DP:
    # Check completed outgoing edges first so `can_form_tail(pos)` is only
    # evaluated at positions that actually lack a finishing completed edge.
    can_finish: dict[tuple[int, str], bool] = {}
    for pos in range(size - 1, -1, -1):
        pos_dir = str(domain[pos].get("direction") or "")
        finishing_dirs: set[str] = set()
        for cand in completed.get(pos, ()):
            d = str(cand.get("direction") or "")
            nxt = int(cand["end_offset"]) + 1
            if (nxt < size and can_finish.get((nxt, d), False)) or (
                nxt == size and (pos, size) in confirmations
            ):
                finishing_dirs.add(d)
        base_form: bool | None = None
        for prior in ("", "up", "down"):
            ok = any(d != prior for d in finishing_dirs)
            if not ok and (prior == "" or pos_dir != prior):
                if base_form is None:
                    base_form = can_form_tail(pos)
                ok = base_form
            if ok:
                can_finish[(pos, prior)] = True

    if can_finish.get((0, ""), False):
        return

    def propagate_completed_suffix(start: int) -> None:
        for cand in completed.get(start, ()):
            direction = str(cand.get("direction") or "")
            end = int(cand["end_offset"]) + 1
            if (end < size and can_finish.get((end, direction), False)) or (
                end == size and (start, end) in confirmations
            ):
                for prior in ("", "up", "down"):
                    if prior != direction:
                        can_finish[(start, prior)] = True

    # Otherwise, scan right-to-left: only at dead-end `start` offsets that still cannot
    # finish, admit unabsorbable_continuation_successor_completion edges that unlock a path!
    for start in range(size - 1, -1, -1):
        # A rescue farther right may also make an existing completed edge viable.
        # A start is visited once. Retain at most one suffix, never a
        # triangular array of all historical physical rows.
        shared_physical_suffixes.clear()
        propagate_completed_suffix(start)
        prior_needed = ("", "up", "down")
        if all(
            can_finish.get((start, p), False)
            for p in prior_needed
            if p == "" or str(domain[start].get("direction") or "") != p
        ):
            continue
        added_any = False
        for candidate in qualified_structure_graph.get(start, ()):
            end = int(candidate["end_offset"]) + 1
            edge = (start, end)
            if edge in confirmations or end >= size:
                continue
            d = str(candidate.get("direction") or "")
            if not can_finish.get((end, d), False):
                continue
            share_results = shared_optimization_supported()
            if share_results and start in tail_fully_evaluated:
                if physical_domain_identical is None:
                    physical_domain_base = phys_pos_by_idx.get(
                        int(domain[0]["idx"])
                    )
                    physical_domain_identical = bool(
                        physical_domain_base is not None
                        and physical_domain_base + size == len(phys_rows)
                        and all(
                            domain[position]
                            is phys_rows[physical_domain_base + position]
                            for position in range(size)
                        )
                    )
                if physical_domain_identical:
                    full_tail_blocked_cache[start] = not tail_legal_cache[start]
            if share_results and shared_domain_positions is None:
                shared_domain_positions = {
                    int(row["idx"]): position
                    for position, row in enumerate(domain)
                }
            witness = unabsorbable_continuation_successor_completion_witness(
                domain,
                qualified_structure_graph,
                candidate,
                rooted_completion_map=rooted_completion_map,
                legacy_strict_confirmation_map=legacy_strict_confirmation_map,
                delayed_reverse_eligible_edges=delayed_reverse_eligible_edges,
                natural_root_ranges=natural_root_ranges,
                strict_edges=strict_edges,
                third_bsp_context=third_bsp_context,
                stable_ddgg_fn=stable_ddgg_fn,
                forming_bsp_fn=forming_bsp_fn,
                terminal_is_extreme=terminal_is_extreme,
                existing_confirmations=confirmations,
                _shared_open_index=(
                    open_index() if share_results else None
                ),
                _shared_ddgg_index_factory=(
                    ddgg_index if share_results else None
                ),
                _shared_physical_rows=phys_rows,
                _shared_physical_positions=phys_pos_by_idx,
                _shared_domain_positions=(
                    shared_domain_positions if share_results else None
                ),
                _shared_physical_suffixes=(
                    shared_physical_suffixes if share_results else None
                ),
                _full_tail_blocked_cache=(
                    full_tail_blocked_cache if share_results else None
                ),
                _span_reasons_cache=(
                    span_reasons_cache if share_results else None
                ),
                _external_span_reasons_cache=(
                    _external_span_reasons_cache if share_results else None
                ),
                _full_tail_reasons_cache=(
                    full_tail_reasons_cache if share_results else None
                ),
                _external_full_tail_reasons_cache=(
                    _external_full_tail_reasons_cache if share_results else None
                ),
            )
            if witness is None:
                continue
            completed.setdefault(start, []).append(dict(candidate))
            confirmations[edge] = dict(witness)
            added_any = True
        if added_any:
            completed[start].sort(key=lambda c: int(c["end_offset"]))
            propagate_completed_suffix(start)
