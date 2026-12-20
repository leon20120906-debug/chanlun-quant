"""Source-derived fixed-core crossing and nine-member transition completion.

These are completion witnesses for an existing natural strict candidate. They
does not create candidates, choose a favorable center, or qualify the short
reverse source as a walk. A return merely touching/entering the core is not
enough for the V64 crossing channel.  V65 separately admits a confirmed
failed-breakout pair that returns to the same fixed core and reaches nine
members; it never describes that return as a whole-core crossing.  A
three-source reference without formal enter/core/leave roles cannot use either
channel.
"""
from __future__ import annotations

from collections import OrderedDict
import marshal
from typing import Any, Callable, Mapping, Sequence

from .v70_core_geometry_gate import possible_ninth_member, source_screen_enabled
from .l0_movement_classifier import (
    _l0_v2_hard_structure_violations,
    _segment_overlaps_interval,
)
from .l0_third_bsp import L0ThirdBspContext
from .source_segment_contract import checked_source_rows
from .fixed_core_member_continuity import (
    FAILED_BREAKOUT_RETURN_PAIR,
    bridge_source_fields_were_explicit,
    fixed_core_pair_facts,
)


POLICY = "formal_last_center_crossing_fixed_core_nine_member_transition"
CHANNEL = "formal_center_opposite_core_crossing_completion"
BRIDGE_POLICY = "formal_last_center_failed_breakout_return_nine_member_transition"
BRIDGE_CHANNEL = "formal_center_member_overlap_bridge_completion"
_EPSILON = 1e-10
_BOUNDED_ROLE_MAX_ENTRIES = 512
_BOUNDED_ROLE_MAX_BYTES = 4 * 1024 * 1024
_NATIVE_ROLE_CONTEXT = L0ThirdBspContext
_NATIVE_ROLE_SELECTION = L0ThirdBspContext.select_role_interpretation


class _BoundedRoleMemo:
    """Private, content-bound proofs owned by one original BSP context."""

    def __init__(self) -> None:
        self.entries: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()
        self.bytes = 0

    def store(self, key: tuple[Any, ...], encoded: bytes) -> None:
        size = len(key[-1]) + len(encoded)
        if size > _BOUNDED_ROLE_MAX_BYTES:
            return
        previous = self.entries.pop(key, None)
        if previous is not None:
            self.bytes -= len(key[-1]) + len(previous)
        while self.entries and (
            len(self.entries) >= _BOUNDED_ROLE_MAX_ENTRIES
            or self.bytes + size > _BOUNDED_ROLE_MAX_BYTES
        ):
            old_key, old_value = self.entries.popitem(last=False)
            self.bytes -= len(old_key[-1]) + len(old_value)
        self.entries[key] = encoded
        self.bytes += size


def _bounded_role_context_source(
    domain: Sequence[Mapping[str, Any]],
    candidate_start: int,
    first_return_exclusive: int,
    third_bsp_context: L0ThirdBspContext,
) -> tuple[Sequence[Mapping[str, Any]], bool]:
    """Keep absolute prefix positions only while dependency reads are captured."""
    reads = getattr(third_bsp_context, "_bsp_reads", None)
    collector_active = (
        reads is not None and getattr(reads, "collector", None) is not None
    )
    source_start = 0 if collector_active else candidate_start
    return (
        domain[source_start:first_return_exclusive],
        reads is None or collector_active,
    )


def _compute_bounded_roles(role_source, left, third_bsp_context, track_role_reads):
    bounded_context = L0ThirdBspContext(
        role_source,
        protect_origin_prefix=third_bsp_context.protect_origin_prefix,
        _track_role_bsp_reads=track_role_reads,
    )
    return bounded_context.select_role_interpretation(
        left, apply_bsp_gate=True, preserve_non_extreme_front_members=True,
    )


def _selected_bounded_roles(
    domain: Sequence[Mapping[str, Any]],
    candidate_start: int,
    first_return_exclusive: int,
    left: Sequence[Mapping[str, Any]],
    third_bsp_context: L0ThirdBspContext,
) -> dict[str, Any]:
    """Reuse the exact role proof requested by the V64/V65/V66 channels.

    Those channels separately examine the same candidate and the same first
    return. Their later member tests remain independent. The source context
    owns this small memo, so an independent audit never consumes a producer's
    result. Full typed source content (including nested values) is rebound on
    every lookup, and callers always receive a fresh result. Active read
    capture and checkpointed searches retain every original evaluation.
    """
    role_source, track_role_reads = _bounded_role_context_source(
        domain, candidate_start, first_return_exclusive, third_bsp_context,
    )
    from .search_runtime import current_search_runtime

    reads = getattr(third_bsp_context, "_bsp_reads", None)
    cache_allowed = (
        type(third_bsp_context) is _NATIVE_ROLE_CONTEXT
        and L0ThirdBspContext is _NATIVE_ROLE_CONTEXT
        and L0ThirdBspContext.select_role_interpretation is _NATIVE_ROLE_SELECTION
        and (reads is None or getattr(reads, "collector", None) is None)
        and current_search_runtime() is None
    )
    key = None
    memo = None
    if cache_allowed:
        from .classifier_candidate_graph_cache import _plain_cache_identity
        from .l1_window_dependencies import active_l1_edit_roots, active_l1_role_bank
        from .l0_movement_classifier import _detect_complete_walk_internal_centers_v2
        from .l0_whole_priority import rule_configuration

        content = (
            role_source, left, bool(third_bsp_context.protect_origin_prefix),
            track_role_reads, tuple(active_l1_edit_roots()), rule_configuration(),
        )
        if _plain_cache_identity(content):
            try:
                encoded_source = marshal.dumps(content, 2)
            except (TypeError, ValueError, OverflowError, RecursionError):
                pass
            else:
                key = (
                    active_l1_role_bank(), L0ThirdBspContext.__init__,
                    _detect_complete_walk_internal_centers_v2,
                    getattr(_detect_complete_walk_internal_centers_v2, "__code__", None),
                    _compute_bounded_roles, _compute_bounded_roles.__code__, encoded_source,
                )
                memo = getattr(third_bsp_context, "_formal_center_bounded_role_memo", None)
                if type(memo) is not _BoundedRoleMemo:
                    memo = _BoundedRoleMemo()
                    third_bsp_context._formal_center_bounded_role_memo = memo
                cached = memo.entries.get(key)
                if cached is not None:
                    memo.entries.move_to_end(key)
                    return marshal.loads(cached)

    result = _compute_bounded_roles(
        role_source, left, third_bsp_context, track_role_reads,
    )
    if key is not None and memo is not None and _plain_cache_identity(result):
        try:
            encoded = marshal.dumps(result, 4)
        except (TypeError, ValueError, OverflowError, RecursionError):
            pass
        else:
            memo.store(key, encoded)
    return result


def formal_center_crossing_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    strict_candidate_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    *,
    third_bsp_context: L0ThirdBspContext | None,
    tail_hard_gates: Callable[[Sequence[Mapping[str, Any]]], bool],
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    strict_edges: frozenset[tuple[int, int]] | None = None,
    confirmation_upper_bound: int | None = None,
    _require_failed_breakout_bridge: bool = False,
) -> dict[str, Any] | None:
    """Prove a strict core crossing and its first confirmed ninth member.

    ``confirmation_upper_bound`` is an exclusive global source index, as in
    the existing V45 return witness. The callback reuses the caller's reverse
    tail hard gates. Every price, role and index below is rebuilt from the
    source; the optional source map is API-compatible, never an override for
    the actual domain. Unknown parser/callback failures propagate.
    """
    if third_bsp_context is None or not callable(tail_hard_gates):
        return None
    start = int(candidate["start_offset"])
    end = int(candidate["end_offset"])
    edge = (start, end + 1)
    if (
        not 0 <= start <= end < len(domain) - 1
        or end - start + 1 < 5
        or (end - start + 1) % 2 != 1
        or candidate.get("qualified_by_strict_successor") is True
        or (strict_edges is not None and edge not in strict_edges)
        or not any(
            int(native["end_offset"]) == end
            and native.get("qualified_by_strict_successor") is not True
            for native in strict_candidate_graph.get(start, ())
        )
    ):
        return None

    witness_source = domain[start : end + 2]
    if any(row.get("is_sure") is not True for row in witness_source):
        return None
    try:
        source = checked_source_rows(witness_source)
    except ValueError as exc:
        if not str(exc).startswith("observation_source_"):
            raise
        return None
    left, returning = source[:-1], source[-1]
    direction = str(left[0]["direction"])
    opposite = "down" if direction == "up" else "up" if direction == "down" else ""
    return_idx = int(returning["idx"])
    if (
        not opposite
        or candidate.get("direction") != direction
        or left[-1]["direction"] != direction
        or returning["direction"] != opposite
        or any(a["direction"] == b["direction"] for a, b in zip(source, source[1:]))
        or (confirmation_upper_bound is not None and return_idx >= int(confirmation_upper_bound))
    ):
        return None

    endpoints = [float(row[key]) for row in left for key in ("p1", "p2")]
    origin, terminal = float(left[0]["p1"]), float(left[-1]["p2"])
    expected_origin = min(endpoints) if direction == "up" else max(endpoints)
    expected_terminal = max(endpoints) if direction == "up" else min(endpoints)
    if abs(origin - expected_origin) > _EPSILON or abs(terminal - expected_terminal) > _EPSILON:
        return None

    if source_screen_enabled(third_bsp_context) and not possible_ninth_member(
        domain, left, start, end, direction, confirmation_upper_bound,
        "bridge" if _require_failed_breakout_bridge else "cross",
    ):
        return None

    # Preserve the native earliest jointly legal role interpretation. The
    # role context stops at the first returning atom (not the later ninth
    # member). Subsequent pair confirmation is checked separately below;
    # future/unconfirmed rows cannot choose a different original center.
    roles = _selected_bounded_roles(
        domain, start, end + 2, left, third_bsp_context,
    )
    selection = roles.get("candidate_selection") or {}
    if (
        roles.get("valid") is not True
        or roles.get("protected_structure_violations")
        or selection.get("selected_interpretation_hard_clean") is False
        or not roles.get("centers")
        or _l0_v2_hard_structure_violations(
            {"segment_indices": [int(row["idx"]) for row in left]},
            segment_by_idx={int(row["idx"]): row for row in left},
            policy="ver9", role_payload=roles,
        ) != []
    ):
        return None
    # The last native formal center is fixed before testing any crossing.
    center = roles["centers"][-1]
    core = [int(value) for value in center.get("core_relative_offsets") or []]
    members = [int(value) for value in center.get("member_relative_offsets") or []]
    role_by_offset = {
        int(row["relative_offset"]): str(row["role"])
        for row in roles.get("segment_roles") or []
    }
    if (
        len(core) != 3 or core != list(range(core[0], core[0] + 3))
        or not 0 < core[0] <= core[-1] < len(left) - 1
        or len(members) not in {3, 5, 7}
        or members != list(range(core[0], members[-1] + 1))
        or members[-1] >= len(left) - 1
        or not set(core).issubset(members)
        or left[core[0]]["direction"] != opposite
        or role_by_offset.get(core[0] - 1) != "connector"
        or any(role_by_offset.get(value) != "center_member" for value in core)
        or any(role_by_offset.get(value) != "center_extension" for value in members[3:])
    ):
        return None
    leave = list(range(members[-1] + 1, len(left)))
    if (
        list(roles.get("terminal_leave_relative_offsets") or []) != leave
        or any(role_by_offset.get(value) != "leave" for value in leave)
    ):
        return None
    connector: list[int] = []
    cursor = core[0] - 1
    while cursor >= 0 and role_by_offset.get(cursor) == "connector":
        connector.append(cursor)
        cursor -= 1
    connector.reverse()

    zd = max(float(left[offset]["low"]) for offset in core)
    zg = min(float(left[offset]["high"]) for offset in core)
    if (
        zd > zg
        or abs(float(center["zd"]) - zd) > _EPSILON
        or abs(float(center["zg"]) - zg) > _EPSILON
    ):
        return None
    return_price = float(returning["p2"])
    crossed = (
        terminal > zg and return_price < zd
        if direction == "up"
        else terminal < zd and return_price > zg
    )
    if not crossed and not _require_failed_breakout_bridge:
        return None

    # This is an explicit continuity rule for the already selected formal
    # core. A later native reinterpretation may be legal; moving that core
    # must not erase a source-proven nine-member transition. We do not claim
    # that every alternative role interpretation has failed.
    extended_members = [int(left[offset]["idx"]) for offset in members]
    extension_pairs: list[list[int]] = []
    extension_pair_facts: list[dict[str, Any]] = []
    scan = start + members[-1] + 1
    if _require_failed_breakout_bridge and scan != end:
        return None
    member_dd = min(float(left[offset]["low"]) for offset in members)
    member_gg = max(float(left[offset]["high"]) for offset in members)
    first_bridge_pair: dict[str, Any] | None = None
    confirmation_position: int | None = None
    while scan + 1 < len(domain):
        pair = domain[scan : scan + 2]
        if any(row.get("is_sure") is not True for row in pair):
            break
        facts = fixed_core_pair_facts(
            pair[0], pair[1],
            zd=zd, zg=zg,
            member_dd=member_dd, member_gg=member_gg,
            walk_direction=direction,
            allow_failed_breakout_return=_require_failed_breakout_bridge,
        )
        if not facts["accepted"]:
            break
        if (
            _require_failed_breakout_bridge
            and not extension_pairs
            and facts["pair_kind"] != FAILED_BREAKOUT_RETURN_PAIR
        ):
            return None
        pair_indices = [int(row["idx"]) for row in pair]
        extension_pairs.append(pair_indices)
        extension_pair_facts.append({
            "segment_indices": pair_indices,
            "pair_kind": str(facts["pair_kind"]),
            "pre_pair_member_dd": float(facts["pre_pair_member_dd"]),
            "pre_pair_member_gg": float(facts["pre_pair_member_gg"]),
            "post_pair_member_dd": float(facts["post_pair_member_dd"]),
            "post_pair_member_gg": float(facts["post_pair_member_gg"]),
            "source_atoms_explicitly_confirmed": bool(
                facts["source_atoms_explicitly_confirmed"]
            ),
        })
        if facts["pair_kind"] == FAILED_BREAKOUT_RETURN_PAIR and first_bridge_pair is None:
            first_bridge_pair = dict(extension_pair_facts[-1])
        member_dd = float(facts["post_pair_member_dd"])
        member_gg = float(facts["post_pair_member_gg"])
        extended_members.extend(pair_indices)
        if len(extended_members) >= 9:
            confirmation_position = scan + 1
            break
        scan += 2
    if confirmation_position is None or confirmation_position < end + 1:
        return None
    if _require_failed_breakout_bridge and first_bridge_pair is None:
        return None
    confirmation_idx = int(domain[confirmation_position]["idx"])
    if confirmation_upper_bound is not None and confirmation_idx >= int(confirmation_upper_bound):
        return None
    try:
        confirmation_source = checked_source_rows(domain[start : confirmation_position + 1])
    except ValueError as exc:
        if not str(exc).startswith("observation_source_"):
            raise
        return None
    if any(row.get("is_sure") is not True for row in confirmation_source):
        return None
    if _require_failed_breakout_bridge and not all(
        bridge_source_fields_were_explicit(row) for row in confirmation_source
    ):
        return None
    reverse_tail = confirmation_source[len(left):]
    if any(a["direction"] == b["direction"] for a, b in zip(confirmation_source, confirmation_source[1:])):
        return None
    reverse_prices = [float(row[key]) for row in reverse_tail for key in ("p1", "p2")]
    if (
        (direction == "up" and max(reverse_prices) > terminal)
        or (direction == "down" and min(reverse_prices) < terminal)
        or not tail_hard_gates(reverse_tail)
    ):
        return None

    fixed_core_transition = {
        "policy": (
            "selected_formal_core_continuity_through_confirmed_failed_breakout_return_pairs"
            if _require_failed_breakout_bridge
            else "selected_formal_core_continuity_through_confirmed_touching_pairs"
        ),
        "center_core_global_indices": [int(left[offset]["idx"]) for offset in core],
        "before": {
            "center_member_global_indices": [int(left[offset]["idx"]) for offset in members],
            "member_dd": min(float(left[offset]["low"]) for offset in members),
            "member_gg": max(float(left[offset]["high"]) for offset in members),
        },
        "center_member_global_indices": extended_members,
        "extension_pairs": extension_pair_facts,
        "original_member_count": len(members),
        "transition_member_count": len(extended_members),
        "zd": zd, "zg": zg,
        "confirmation_effective_seg_idx": confirmation_idx,
        "source_atoms_all_confirmed": True,
        "native_reinterpretation_may_exist": True,
        "core_relocation_may_not_erase_observed_upgrade": True,
        "does_not_assert_all_native_roles_fail": True,
    }
    result = {
        "policy": BRIDGE_POLICY if _require_failed_breakout_bridge else POLICY,
        "confirmation_channel": BRIDGE_CHANNEL if _require_failed_breakout_bridge else CHANNEL,
        "completed_candidate_range": [int(left[0]["idx"]), int(left[-1]["idx"])],
        "completed_candidate_start_is_directional_extreme": True,
        "completed_candidate_terminal_is_directional_extreme": True,
        "cut_extreme_global_idx": int(left[-1]["idx"]),
        "cut_extreme_price": terminal,
        "cut_extreme_basis": "directional_segment_end_vertex_p2_before_return",
        "reverse_structure_range": [return_idx, confirmation_idx],
        "reverse_structure_segment_count": len(reverse_tail),
        "reverse_structure_direction": opposite,
        "reverse_structure_requires_own_completion": False,
        "reverse_structure_hard_gates_passed": True,
        "source_atoms_all_confirmed": True,
        "terminal_only_non_recursive": False,
        "eligible_for_rooted_completion": False,
        "qualified_by_strict_successor": False,
        "fixed_core_nine_member_transition": fixed_core_transition,
        "same_role_witness": roles,
        "return_global_idx": return_idx,
        "confirmation_effective_seg_idx": confirmation_idx,
        "evidence_confirmation_asof_seg_idx": confirmation_idx,
        "boundary_decision_asof_seg_idx": confirmation_idx,
    }
    if _require_failed_breakout_bridge:
        bridge_left_idx, bridge_return_idx = [
            int(value) for value in first_bridge_pair["segment_indices"]
        ]
        bridge_returning = next(
            row for row in confirmation_source if int(row["idx"]) == bridge_return_idx
        )
        result["formal_center_member_overlap_bridge"] = {
            "center_id": int(center["center_id"]),
            "center_core_global_indices": [int(left[offset]["idx"]) for offset in core],
            "center_member_global_indices": [int(left[offset]["idx"]) for offset in members],
            "connector_global_indices": [int(left[offset]["idx"]) for offset in connector],
            "leave_global_indices": [int(left[offset]["idx"]) for offset in leave],
            "zd": zd, "zg": zg,
            "failed_breakout_global_idx": bridge_left_idx,
            "return_global_idx": bridge_return_idx,
            "return_low": float(bridge_returning["low"]),
            "return_high": float(bridge_returning["high"]),
            "return_touches_fixed_core": True,
            "strict_whole_core_crossing": bool(crossed),
            "first_pair_pre_member_dd": float(first_bridge_pair["pre_pair_member_dd"]),
            "first_pair_pre_member_gg": float(first_bridge_pair["pre_pair_member_gg"]),
        }
        result["return_global_idx"] = bridge_return_idx
    else:
        result["formal_center_crossing"] = {
            "center_id": int(center["center_id"]),
            "center_core_global_indices": [int(left[offset]["idx"]) for offset in core],
            "center_member_global_indices": [int(left[offset]["idx"]) for offset in members],
            "connector_global_indices": [int(left[offset]["idx"]) for offset in connector],
            "leave_global_indices": [int(left[offset]["idx"]) for offset in leave],
            "zd": zd, "zg": zg,
            "return_p1": float(returning["p1"]), "return_p2": return_price,
            "return_global_idx": return_idx,
            "comparison": "return_p2_below_zd" if direction == "up" else "return_p2_above_zg",
            "contact_or_partial_core_return_is_completion": False,
        }
    return result


def formal_center_member_overlap_bridge_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    strict_candidate_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    **kwargs: Any,
) -> dict[str, Any] | None:
    """Prove V65 failed-breakout membership without claiming a core crossing."""
    return formal_center_crossing_completion_witness(
        domain,
        strict_candidate_graph,
        candidate,
        _require_failed_breakout_bridge=True,
        **kwargs,
    )
