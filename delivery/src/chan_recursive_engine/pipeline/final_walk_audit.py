"""Read-only post-assembly audit for accepted same-level L0 walks."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Mapping, Sequence

from .l0_extreme_seg_guard import (
    INITIAL_EXTREME_OVERLAP_FAILURE, INITIAL_EXTREME_OVERLAP_POLICY,
    initial_extreme_segment_witnesses,
)
from .l0_role_prefix import V9OpenRolePrefixIndex, ROLE_FRONTIER_FAILURE
from .l0_movement_classifier import (
    classify_l0_internal_center_shapes,
    _detect_complete_walk_internal_centers_v2,
    _detect_fixed_overlap_centers_in_rows,
    _walk_structure_violations,
    rescan_l0_centers_within_preliminary_trends,
)
from .l0_third_bsp import L0ThirdBspContext, THIRD_BSP_RETURN_TO_CENTER
from .l1_third_bsp import (
    L1ThirdBspContext,
    L1_THIRD_BSP_REQUIRED_CUT,
    L1_THIRD_BSP_RETURN_TO_CENTER,
)
from .l1_role_reinterpretation import select_l1_complete_walk_roles
from .l0_rule_policy import resolve_endpoint_rule_profile

THIRD_BSP_REQUIRED_CUT_UNSATISFIED = "third_bsp_required_cut_unsatisfied"
FORMING_ORIGIN_FAILURE = "forming_walk_origin_not_directional_p1_p2_extreme"


_AUDIT_REPLAY_CACHE: ContextVar[dict[str, Any] | None] = ContextVar(
    "independent_audit_replay_cache", default=None
)


@contextmanager
def use_independent_audit_replay_cache(*, binding: str):
    """Reuse only independently computed graphs within one immutable build."""
    token = _AUDIT_REPLAY_CACHE.set({"binding": binding, "graphs": {}})
    try:
        yield
    finally:
        _AUDIT_REPLAY_CACHE.reset(token)


def _high(row: Mapping[str, Any]) -> float:
    return float(row.get("high", max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))))


def _low(row: Mapping[str, Any]) -> float:
    return float(row.get("low", min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))))


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("dir") or row.get("direction") or "").lower()
    if value in {"up", "down"}:
        return value
    return "up" if float(row.get("p2", 0.0)) >= float(row.get("p1", 0.0)) else "down"


def _normalize_audit_center_boundaries(
    centers: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Make shared center-boundary leaves unambiguous for the audit.

    The rescan records the first post-center segment as ``leave_seg_idx``.
    When the next center starts on that same segment, the segment is a member
    of the next center, not a display-only leave.  Keep the next-center
    membership authoritative and clear only the conflicting leave metadata so
    the audit, projector, and review page share one disjoint center fact.
    """
    member_union = {
        int(value)
        for center in centers
        for value in center.get("segment_indices") or []
    }
    normalized: list[dict[str, Any]] = []
    for center in centers:
        row = dict(center)
        leave_idx = row.get("leave_seg_idx")
        if leave_idx is not None and int(leave_idx) in member_union:
            row["leave_seg_idx"] = None
            row["leave_reclassified_as_next_center_member"] = True
        leave_values = row.get("leave_segment_indices")
        if isinstance(leave_values, (list, tuple, set)):
            retained = [
                int(value)
                for value in leave_values
                if int(value) not in member_union
            ]
            if len(retained) != len(list(leave_values)):
                row["leave_segment_indices"] = retained
                row["leave_reclassified_as_next_center_member"] = True
        normalized.append(row)
    return normalized


_FORMAL_STRUCTURE_ISSUES = frozenset(
    {
        "walk_segment_indices_not_contiguous",
        "walk_segment_count_lt_3",
        "walk_segment_count_even",
        "center_segment_count_gte_9",
        "entry_contains_complete_center",
        "inter_center_connector_contains_complete_center",
        "terminal_leave_contains_complete_center",
        "connector_only_walk_contains_complete_center",
        "center_dd_gg_overlap",
        INITIAL_EXTREME_OVERLAP_FAILURE,
        "selected_role_witness_mismatch",
        "confirmed_reverse_walk_breaks_origin",
        FORMING_ORIGIN_FAILURE,
        ROLE_FRONTIER_FAILURE,
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "illegal_segment_count",
        THIRD_BSP_REQUIRED_CUT_UNSATISFIED,
        THIRD_BSP_RETURN_TO_CENTER,
        L1_THIRD_BSP_REQUIRED_CUT,
        L1_THIRD_BSP_RETURN_TO_CENTER,
        "third_bsp_boundary_protection_unverifiable",
    }
)

_ROLE_REPHASE_SOURCE_LAYER = "fallback_conservative_role_rephase"
_ROLE_REPHASE_CENTER_FACTS_FIELD = "l0_role_rephase_center_facts"


def formal_structure_issue_types(unit_audit: Mapping[str, Any]) -> list[str]:
    """Return only the user-defined hard structural failures.

    Endpoint and direction diagnostics remain visible in the audit, but they
    are deliberately not formal L0→L1 blockers.  Keeping this predicate next
    to the audit output prevents the projector and review generator from
    inventing different formal eligibility rules.
    """
    values = [
        *(unit_audit.get("issue_types") or []),
        *(unit_audit.get("structure_violations") or []),
    ]
    return list(
        dict.fromkeys(
            str(value) for value in values if str(value) in _FORMAL_STRUCTURE_ISSUES
        )
    )


def _explicit_role_rephase_centers(
    unit: Mapping[str, Any],
    *,
    indices: list[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]] | None:
    """Validate and normalize the narrow explicit-center audit channel."""
    if str(unit.get("source_layer") or "") != _ROLE_REPHASE_SOURCE_LAYER:
        return None
    raw_centers = unit.get(_ROLE_REPHASE_CENTER_FACTS_FIELD)
    if not isinstance(raw_centers, list):
        return None
    if not raw_centers:
        return []
    domain = set(int(value) for value in indices)
    normalized: list[dict[str, Any]] = []
    for position, raw in enumerate(raw_centers):
        if not isinstance(raw, Mapping):
            return None
        center = dict(raw)
        member_values = center.get("member_global_indices") or center.get("segment_indices")
        if not isinstance(member_values, (list, tuple, set)):
            return None
        try:
            members = [int(value) for value in member_values]
        except (TypeError, ValueError):
            return None
        if not members or any(value not in domain or value not in segment_by_idx for value in members):
            return None
        if len(set(members)) != len(members):
            return None
        extensions = center.get("extension_global_indices") or []
        if not isinstance(extensions, (list, tuple, set)):
            return None
        try:
            extension_values = [int(value) for value in extensions]
        except (TypeError, ValueError):
            return None
        if any(value not in domain or value not in segment_by_idx for value in extension_values):
            return None
        center["center_id"] = int(center.get("center_id", position))
        center["segment_indices"] = list(members)
        center["member_global_indices"] = list(members)
        center["extension_global_indices"] = list(extension_values)
        center["segment_count"] = int(len(members))
        center["member_count"] = int(len(members))
        center.setdefault("start_seg_idx", int(members[0]))
        center.setdefault("end_seg_idx", int(members[-1]))
        center.setdefault("start_pos", int(members[0]))
        center.setdefault("end_pos", int(members[-1]))
        normalized.append(center)
    return normalized


def _role_witness_signature(role: Mapping[str, Any]) -> tuple[Any, ...]:
    """Only the chosen roles and geometry, never alternative diagnostics."""
    return (
        tuple((tuple(c.get("core_relative_offsets") or []),
               tuple(c.get("extension_relative_offsets") or []),
               tuple(c.get("member_relative_offsets") or []),
               float(c["zd"]), float(c["zg"]), float(c["dd"]), float(c["gg"]))
              for c in role.get("centers") or []),
        tuple((int(r["relative_offset"]), str(r["role"]), r.get("center_id"))
              for r in role.get("segment_roles") or []),
        tuple(role.get("connector_relative_offsets") or []),
        tuple(role.get("terminal_leave_relative_offsets") or []),
    )


def _v2_complete_walk_centers(
    unit: Mapping[str, Any],
    *,
    indices: list[int],
    rows: list[dict[str, Any]],
    policy: str = "legacy",
    third_bsp_context: L0ThirdBspContext | None = None,
    require_single_center: bool = False,
    preserve_non_extreme_front_members: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    """Map the production v2 role parse into explicit audit center facts.

    ``None`` means the parser could not establish a complete walk.  A valid
    parser result with ``centers=[]`` is intentionally returned as an empty
    list so downstream validation does not rescan connector prices as a
    center.  The conversion uses only the local unit rows and never mutates
    them.
    """
    try:
        role_payload = (
            third_bsp_context.select_role_interpretation(
                rows,
                require_single_center=require_single_center,
                preserve_non_extreme_front_members=(
                    preserve_non_extreme_front_members
                ),
            )
            if policy == "ver9" and third_bsp_context is not None
            else _detect_complete_walk_internal_centers_v2(
                rows,
                policy=policy,
                preserve_non_extreme_front_members=(
                    preserve_non_extreme_front_members
                ),
            )
        )
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    if not bool(role_payload.get("valid")):
        return None
    ordered = sorted((dict(row) for row in rows), key=lambda row: int(row["idx"]))
    ordered_indices = [int(row["idx"]) for row in ordered]
    if ordered_indices != [int(value) for value in indices]:
        return None

    def map_offsets(raw: Any) -> list[int] | None:
        if not isinstance(raw, (list, tuple)):
            return []
        mapped: list[int] = []
        for value in raw:
            try:
                offset = int(value)
            except (TypeError, ValueError):
                return None
            if offset < 0 or offset >= len(ordered_indices):
                return None
            mapped.append(offset)
        return list(dict.fromkeys(mapped))

    connector_offsets = map_offsets(role_payload.get("connector_relative_offsets"))
    leave_offsets = map_offsets(role_payload.get("leave_relative_offsets"))
    terminal_leave_offsets = map_offsets(role_payload.get("terminal_leave_relative_offsets"))
    if connector_offsets is None or leave_offsets is None or terminal_leave_offsets is None:
        return None
    leave_offsets = list(dict.fromkeys([*leave_offsets, *terminal_leave_offsets]))

    centers: list[dict[str, Any]] = []
    for center_position, raw_center in enumerate(role_payload.get("centers") or []):
        if not isinstance(raw_center, Mapping):
            return None
        member_offsets = map_offsets(raw_center.get("member_relative_offsets"))
        core_offsets = map_offsets(raw_center.get("core_relative_offsets"))
        extension_offsets = map_offsets(raw_center.get("extension_relative_offsets"))
        if member_offsets is None or core_offsets is None or extension_offsets is None:
            return None
        if not member_offsets or any(
            offset not in member_offsets for offset in (*core_offsets, *extension_offsets)
        ):
            return None
        member_indices = [ordered_indices[offset] for offset in member_offsets]
        core_indices = [ordered_indices[offset] for offset in core_offsets]
        extension_indices = [ordered_indices[offset] for offset in extension_offsets]
        member_rows = [ordered[offset] for offset in member_offsets]
        try:
            zd = float(raw_center["zd"])
            zg = float(raw_center["zg"])
        except (KeyError, TypeError, ValueError):
            return None
        centers.append(
            {
                "center_id": int(center_position),
                "parent_trend_id": int(unit.get("final_unit_id", -1)),
                "start_pos": int(member_offsets[0]),
                "end_pos": int(member_offsets[-1]),
                "start_seg_idx": int(member_indices[0]),
                "end_seg_idx": int(member_indices[-1]),
                "segment_indices": list(member_indices),
                "core_segment_indices": list(core_indices),
                "member_global_indices": list(member_indices),
                "core_member_global_indices": list(core_indices),
                "extension_global_indices": list(extension_indices),
                "connector_global_indices": [ordered_indices[offset] for offset in connector_offsets],
                "leave_global_indices": [ordered_indices[offset] for offset in leave_offsets],
                "segment_count": int(len(member_indices)),
                "member_count": int(len(member_indices)),
                "zd": zd,
                "zg": zg,
                "dd": float(min(_low(row) for row in member_rows)),
                "gg": float(max(_high(row) for row in member_rows)),
                "center_fact_source": "complete_walk_role_parser_v2",
            }
        )
    return centers, role_payload


def _endpoint_audit(
    unit: Mapping[str, Any],
    rows: list[dict[str, Any]],
    *,
    use_visual_segment_endpoints: bool = False,
    require_relative_terminal_extreme: bool = False,
    prefix3_old_rules_ok: bool = False,
    post3_single_center_exception_facts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from .l0_whole_priority import _prefix3_origin_extension_facts
    direction = str(unit.get("direction") or "")
    row_low = (lambda row: min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))) if use_visual_segment_endpoints else _low
    row_high = (lambda row: max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))) if use_visual_segment_endpoints else _high
    block_low = min(row_low(row) for row in rows)
    block_high = max(row_high(row) for row in rows)
    lowest_indices = [int(row["idx"]) for row in rows if abs(row_low(row) - block_low) <= 1e-10]
    highest_indices = [int(row["idx"]) for row in rows if abs(row_high(row) - block_high) <= 1e-10]
    start_price = float(rows[0].get("p1", 0.0))
    end_price = float(rows[-1].get("p2", 0.0))
    if direction == "up":
        start_ok = abs(start_price - block_low) <= 1e-10
        end_ok = abs(end_price - block_high) <= 1e-10
        suggested_start = min(lowest_indices)
        suggested_end = max(highest_indices)
    else:
        start_ok = abs(start_price - block_high) <= 1e-10
        end_ok = abs(end_price - block_low) <= 1e-10
        suggested_start = min(highest_indices)
        suggested_end = max(lowest_indices)

    first_spans_full_range = bool(
        abs(row_low(rows[0]) - block_low) <= 1e-10
        and abs(row_high(rows[0]) - block_high) <= 1e-10
    )
    last_spans_full_range = bool(
        abs(row_low(rows[-1]) - block_low) <= 1e-10
        and abs(row_high(rows[-1]) - block_high) <= 1e-10
    )
    # Independent recomputation from input geometry, never cached candidate
    # flags. Only same-direction p2 extrema after the spanning first seg are
    # compared; its endpoint is also the second seg's p1 and must not leak in.
    comparison_rows = rows[2::2] if len(rows) >= 5 else []
    comparison_prices = [float(row["p2"]) for row in comparison_rows]
    relative_extreme = ((max(comparison_prices) if direction == "up" else min(comparison_prices))
                        if comparison_prices else None)
    relative_ok = relative_extreme is None or abs(end_price - relative_extreme) <= 1e-10
    relative_required = require_relative_terminal_extreme and len(rows) >= 5
    post3_facts = dict(post3_single_center_exception_facts or {})
    post3_exception_ok = bool(post3_facts.get("passed"))
    relative_witness = {
        "required": relative_required,
        "basis": "post_first_same_direction_p2",
        "excluded_first_seg_idx": int(rows[0]["idx"]),
        "comparison_seg_indices": [int(row["idx"]) for row in comparison_rows],
        "comparison_prices": comparison_prices,
        "directional_extreme_price": relative_extreme,
        "extreme_seg_indices": [int(row["idx"]) for row in comparison_rows
                                if abs(float(row["p2"]) - relative_extreme) <= 1e-10],
        "end_is_relative_extreme": relative_ok,
    }
    allowed_first_exception = bool(
        (not relative_required or relative_ok or post3_exception_ok)
        and len(rows) >= 5
        and first_spans_full_range
        and start_ok
        and not end_ok
    )
    allowed_last_exception = bool(
        len(rows) >= 5
        and last_spans_full_range
        and end_ok
        and not start_ok
    )
    allowed_exception = bool(allowed_first_exception or allowed_last_exception)
    prefix3_facts = _prefix3_origin_extension_facts(
        rows, 0, len(rows) - 1, base3_old_rules_ok=prefix3_old_rules_ok,
    )
    if len(rows) < 5:
        status = "short_walk_not_required"
    elif start_ok and end_ok:
        status = "strict_both_endpoints"
    elif post3_exception_ok and not relative_ok:
        status = "allowed_post3_single_center_endpoint_exception"
    elif allowed_first_exception:
        status = "allowed_first_segment_full_range_exception"
    elif allowed_last_exception:
        status = "allowed_last_segment_full_range_exception"
    elif prefix3_facts["passed"]:
        status = "allowed_prefix3_origin_extension"
    else:
        status = "endpoint_extreme_violation"
    # Preserve the original admission failure as primary diagnostic. The new
    # gate only narrows candidates which previously passed that endpoint gate.
    if (relative_required and not relative_ok and not post3_exception_ok
            and (start_ok and end_ok or first_spans_full_range
                 or last_spans_full_range or prefix3_facts["passed"])):
        status = "relative_terminal_extreme_violation"
    endpoint_channel = (
        "strict_both_endpoints"
        if start_ok and end_ok
        else "post3_single_center_endpoint_extension"
        if post3_exception_ok and not relative_ok
        else "first_segment_full_range"
        if allowed_first_exception
        else "last_segment_full_range"
        if allowed_last_exception
        else "prefix3_origin_extension"
        if prefix3_facts["passed"]
        else "three_segment_old_rules"
        if len(rows) < 5
        else "rejected"
    )
    return {
        "status": status,
        "endpoint_admission_channel": endpoint_channel,
        "prefix3_origin_extension_used": bool(
            endpoint_channel == "prefix3_origin_extension"
        ),
        "prefix3_origin_extension_audit": prefix3_facts,
        "relative_terminal_audit": relative_witness,
        "post3_single_center_endpoint_exception_audit": post3_facts,
        "first_segment_spans_full_range": first_spans_full_range,
        "last_segment_spans_full_range": last_spans_full_range,
        "start_is_strict_extreme": bool(start_ok),
        "end_is_strict_extreme": bool(end_ok),
        "allowed_exception": bool(allowed_exception),
        "allowed_first_segment_full_range_exception": bool(allowed_first_exception),
        "allowed_last_segment_full_range_exception": bool(allowed_last_exception),
        "block_low": float(block_low),
        "block_high": float(block_high),
        "lowest_segment_indices": lowest_indices,
        "highest_segment_indices": highest_indices,
        "suggested_start_extreme_seg_idx": int(suggested_start),
        "suggested_end_extreme_seg_idx": int(suggested_end),
        "start_shift_segments": int(suggested_start - int(unit["start_seg_idx"])),
        "end_shift_segments": int(suggested_end - int(unit["end_seg_idx"])),
        "extreme_basis": "visual_p1_p2_endpoints" if use_visual_segment_endpoints else "segment_high_low_range",
    }



def _build_v27_completion_audit_replay(
    segments: Sequence[Mapping[str, Any]],
    *,
    replay_start_seg_idx: int,
    replay_end_seg_idx: int | None = None,
    domain_start_seg_idx: int,
    endpoint_policy: str,
    third_bsp_context: L0ThirdBspContext,
    retained_source_edges: Sequence[Mapping[str, Any]],
    base_level: str,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    proof_cache: Any = None,
    enforce_directional_head: bool = True,
    enable_terminal_pending_reverse_confirmation: bool = False,
) -> dict[str, Any]:
    arguments = dict(
        replay_start_seg_idx=replay_start_seg_idx,
        replay_end_seg_idx=replay_end_seg_idx,
        domain_start_seg_idx=domain_start_seg_idx,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        retained_source_edges=retained_source_edges,
        base_level=base_level,
        segment_by_idx=segment_by_idx,
        proof_cache=proof_cache,
        enforce_directional_head=enforce_directional_head,
        enable_terminal_pending_reverse_confirmation=(
            enable_terminal_pending_reverse_confirmation
        ),
    )
    cache = _AUDIT_REPLAY_CACHE.get()
    key = None
    if cache is not None and type(third_bsp_context) is L0ThirdBspContext:
        identity = {
            name: value for name, value in arguments.items()
            if name not in {"third_bsp_context", "proof_cache"}
        }
        identity.update(
            binding=cache["binding"],
            segments=segments,
            third_bsp_rows=third_bsp_context.rows,
        )
        try:
            key = hashlib.sha256(json.dumps(
                identity, sort_keys=True, ensure_ascii=False, allow_nan=False
            ).encode("utf-8")).hexdigest()
        except (TypeError, ValueError):
            # An unusual diagnostic input keeps the uncached audit path.
            pass
        if key is not None and key in cache["graphs"]:
            return cache["graphs"][key]
    replay = _compute_v27_completion_audit_replay(segments, **arguments)
    if cache is not None and key is not None:
        graphs = cache["graphs"]
        # Bound memory; no graph survives the current authoritative build.
        if len(graphs) >= 4:
            del graphs[next(iter(graphs))]
        graphs[key] = replay
    return replay


def _compute_v27_completion_audit_replay(
    segments: Sequence[Mapping[str, Any]],
    *,
    replay_start_seg_idx: int,
    replay_end_seg_idx: int | None = None,
    domain_start_seg_idx: int,
    endpoint_policy: str,
    third_bsp_context: L0ThirdBspContext,
    retained_source_edges: Sequence[Mapping[str, Any]],
    base_level: str,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    proof_cache: Any = None,
    enforce_directional_head: bool = True,
    enable_terminal_pending_reverse_confirmation: bool = False,
) -> dict[str, Any]:
    """Build one independent completion graph shared by all later tail units."""
    from .l0_whole_priority import (
        _left_start_extreme_facts,
        _forming_tail_third_bsp_facts,
        _v27_completed_candidate_graph,
        _v27_extreme_reverse_filtered_graph,
        _v30_q0_survivor_graph,
        _v30_three_seg_strict_successor_qualified_graph,
        build_candidates,
        recompute_v27_reverse_origin_witness,
        stable_terminal_unabsorbable_ddgg_witness,
        V9NineRoleFeasibilityIndex,
    )
    from .l0_movement_classifier import (
        _detect_complete_walk_internal_centers_v2,
        _l0_v2_hard_structure_violations,
    )
    from .v26_tail_scope import retained_source_edge_matches

    rule_profile = resolve_endpoint_rule_profile(endpoint_policy)
    source_positions = {
        int(row["idx"]): position for position, row in enumerate(segments)
    }
    replay_source_offset = source_positions[int(replay_start_seg_idx)]
    replay_end_offset = (
        source_positions[int(replay_end_seg_idx)] + 1
        if replay_end_seg_idx is not None
        else len(segments)
    )
    if replay_end_offset <= replay_source_offset:
        raise ValueError("completion replay end must follow replay start")
    replay_rows = list(segments[replay_source_offset:replay_end_offset])
    replay_positions = {
        int(row["idx"]): position for position, row in enumerate(replay_rows)
    }
    selection_baseline_graph, _baseline_diagnostics = build_candidates(
        replay_rows,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
        _segment_by_idx=segment_by_idx,
        _v28_proof_cache=proof_cache,
    )
    raw_graph, _raw_diagnostics = build_candidates(
        replay_rows,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
        _apply_reverse_origin_gate=False,
        _segment_by_idx=segment_by_idx,
        _v28_proof_cache=proof_cache,
    )
    if enforce_directional_head and int(replay_start_seg_idx) == int(domain_start_seg_idx):
        selection_baseline_graph[0] = [
            candidate
            for candidate in selection_baseline_graph.get(0, ())
            if _left_start_extreme_facts(
                replay_rows, 0, int(candidate["end_offset"])
            )["start_is_directional_extreme"]
        ]
        raw_graph[0] = [
            candidate
            for candidate in raw_graph.get(0, ())
            if _left_start_extreme_facts(
                replay_rows, 0, int(candidate["end_offset"])
            )["start_is_directional_extreme"]
        ]

    unconfirmed_prefix = [0]
    for row in replay_rows:
        unconfirmed_prefix.append(
            unconfirmed_prefix[-1] + int(row.get("is_sure") is False)
        )
    selection_baseline_graph = {
        int(start): [
            candidate
            for candidate in options
            if unconfirmed_prefix[int(candidate["end_offset"]) + 1]
            == unconfirmed_prefix[int(start)]
            and (
                int(candidate["end_offset"]) + 1 == len(replay_rows)
                or replay_rows[int(candidate["end_offset"]) + 1].get("is_sure")
                is not False
            )
        ]
        for start, options in selection_baseline_graph.items()
    }
    if rule_profile.use_legacy_endpoint_rules:
        selection_baseline_graph = {
            int(start): [
                candidate
                for candidate in options
                if int(candidate["end_offset"]) + 1 < len(replay_rows)
                and str(replay_rows[int(candidate["end_offset"]) + 1]["direction"])
                != str(candidate["direction"])
            ]
            for start, options in selection_baseline_graph.items()
        }

    retained_local_edges: set[tuple[int, int]] = set()
    for retained in retained_source_edges:
        if not retained_source_edge_matches(segments, retained, base_level):
            continue
        retained_start = replay_positions.get(
            int(retained.get("start_seg_idx") or -1)
        )
        retained_end = replay_positions.get(
            int(retained.get("end_seg_idx") or -1)
        )
        if retained_start is None or retained_end is None:
            continue
        retained_end_exclusive = retained_end + 1
        if any(
            int(candidate["end_offset"]) + 1 == retained_end_exclusive
            and str(candidate["direction"])
            == str(retained.get("direction") or "")
            for candidate in selection_baseline_graph.get(retained_start, ())
        ):
            retained_local_edges.add((retained_start, retained_end_exclusive))

    q0_graph, _q0_reverse_rejections = (
        _v27_extreme_reverse_filtered_graph(
            replay_rows,
            raw_graph,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
        )
    )
    (
        natural_qualified_graph,
        _natural_reverse_rejections,
        _natural_qualification_witnesses,
    ) = _v30_three_seg_strict_successor_qualified_graph(
        replay_rows,
        raw_graph,
        q0_graph,
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
        proof_cache=proof_cache,
    )
    natural_qualified_edges = frozenset(
        (int(start), int(candidate["end_offset"]) + 1)
        for start, options in natural_qualified_graph.items()
        for candidate in options
    )
    qualified_graph, reverse_rejections, qualification_witnesses = (
        _v30_three_seg_strict_successor_qualified_graph(
            replay_rows,
            raw_graph,
            q0_graph,
            retained_complete_edges=frozenset(retained_local_edges),
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
        )
    )
    strict_seed_graph = _v30_q0_survivor_graph(q0_graph, qualified_graph)
    terminal_pending_cache: dict[int, bool] = {}

    def terminal_pending_allowed(start: int) -> bool:
        if start in terminal_pending_cache:
            return terminal_pending_cache[start]
        physical_tail = replay_rows[start:]
        if not physical_tail or any(
            row.get("is_sure") is False for row in physical_tail
        ):
            terminal_pending_cache[start] = False
            return terminal_pending_cache[start]
        if recompute_v27_reverse_origin_witness(
            physical_tail,
            third_bsp_context=third_bsp_context,
            endpoint_policy=endpoint_policy,
            include_break_at_end=True,
        ) is not None:
            terminal_pending_cache[start] = False
            return terminal_pending_cache[start]
        if V9OpenRolePrefixIndex(
            physical_tail,
            preserve_non_extreme_front_members=True,
        ).witness() is not None:
            terminal_pending_cache[start] = False
            return terminal_pending_cache[start]
        if stable_terminal_unabsorbable_ddgg_witness(physical_tail) is not None:
            terminal_pending_cache[start] = False
            return terminal_pending_cache[start]
        if len(physical_tail) >= 5 and len(physical_tail) % 2:
            if not V9NineRoleFeasibilityIndex(
                physical_tail
            ).has_nine_clean_role_interpretation(0, len(physical_tail) - 1):
                terminal_pending_cache[start] = False
                return terminal_pending_cache[start]
            roles = _detect_complete_walk_internal_centers_v2(
                physical_tail,
                policy="ver9",
                preserve_non_extreme_front_members=True,
            )
            if roles.get("valid") and _l0_v2_hard_structure_violations(
                {"segment_indices": [int(row["idx"]) for row in physical_tail]},
                segment_by_idx=segment_by_idx,
                policy="ver9",
                role_payload=roles,
            ):
                terminal_pending_cache[start] = False
                return terminal_pending_cache[start]
        terminal_pending_cache[start] = bool(
            _forming_tail_third_bsp_facts(
                physical_tail,
                third_bsp_context=third_bsp_context,
                preserve_non_extreme_front_members=True,
            )["passed"]
        )
        return terminal_pending_cache[start]

    member_overlap_boundaries: dict[tuple[int, int], dict[str, Any]] = {}
    completed_graph, confirmations = (
        _v27_completed_candidate_graph(
        replay_rows,
        qualified_graph,
        retained_complete_edges=frozenset(retained_local_edges),
        allow_strict_successor_confirmation=(
            rule_profile.allow_strict_successor_confirmation
        ),
        delayed_reverse_eligible_edges=natural_qualified_edges,
        strict_confirmation_graph=strict_seed_graph,
        strict_successor_qualification_witnesses=qualification_witnesses,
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
        allow_terminal_pending_reverse_confirmation=bool(
            rule_profile.allow_terminal_pending_reverse_confirmation
            and enable_terminal_pending_reverse_confirmation
            and replay_end_offset == len(segments)
        ),
        raw_structure_graph=raw_graph,
        terminal_physical_end_offset=len(replay_rows) - 1,
        terminal_pending_allowed=terminal_pending_allowed,
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
            member_overlap_boundary_sink=member_overlap_boundaries,
        )
    )
    selection_graph: dict[int, list[dict[str, Any]]] = {
        int(start): [dict(candidate) for candidate in options]
        for start, options in selection_baseline_graph.items()
    }
    for start, options in qualified_graph.items():
        known_end_offsets = {
            int(candidate["end_offset"])
            for candidate in selection_graph.get(int(start), ())
        }
        for candidate in options:
            if int(candidate["end_offset"]) not in known_end_offsets:
                selection_graph.setdefault(int(start), []).append(dict(candidate))
    return {
        "positions": replay_positions,
        "selection_graph": selection_graph,
        "selection_reverse_rejections": reverse_rejections,
        "strict_successor_qualification_witnesses": qualification_witnesses,
        "completed_graph": completed_graph,
        "confirmations": confirmations,
        "member_overlap_boundaries": member_overlap_boundaries,
    }


def _lookup_v27_completion_audit_replay(
    replay: Mapping[str, Any],
    start_seg_idx: int,
    end_seg_idx: int,
) -> tuple[bool, dict[str, Any] | None]:
    positions = replay["positions"]
    start = positions.get(int(start_seg_idx))
    end_offset = positions.get(int(end_seg_idx))
    if start is None or end_offset is None or end_offset < start:
        return False, None
    end = int(end_offset) + 1
    candidate_present = any(
        int(candidate["end_offset"]) + 1 == end
        for candidate in replay["completed_graph"].get(start, ())
    )
    witness = replay["confirmations"].get((start, end))
    return bool(candidate_present), (
        dict(witness) if witness is not None else None
    )


def _lookup_v30_bsp_cut_after_indices(
    replay: Mapping[str, Any],
    source_start_seg_idx: int,
    leave_seg_idx: int,
) -> list[int]:
    """Read legal pre-leave cuts from one full-domain selection replay."""
    positions = replay["positions"]
    start = positions.get(int(source_start_seg_idx))
    if start is None:
        return []
    seg_idx_by_position = {
        int(position): int(seg_idx) for seg_idx, position in positions.items()
    }
    return sorted(
        {
            seg_idx_by_position[int(candidate["end_offset"])]
            for candidate in replay["selection_graph"].get(int(start), ())
            if int(candidate["end_offset"]) in seg_idx_by_position
            and seg_idx_by_position[int(candidate["end_offset"])]
            < int(leave_seg_idx)
        }
    )


def _v29_completion_declaration_matches_replay(
    unit: Mapping[str, Any],
    recomputed_witness: Mapping[str, Any] | None,
) -> bool:
    declared_witness = unit.get("completion_confirmation_witness")
    if not isinstance(declared_witness, Mapping) or recomputed_witness is None:
        return False
    confirmation_channel = str(
        recomputed_witness.get("confirmation_channel") or ""
    )
    qualified_by_strict_successor = bool(
        recomputed_witness.get("qualified_by_strict_successor")
    )
    expected_completion_evidence = (
        "three_segment_strict_successor_completion"
        if qualified_by_strict_successor
        else confirmation_channel
        if confirmation_channel in {
            "confirmed_reverse_atom_origin_break",
            "same_direction_third_bsp_member_contact",
        }
        else "origin_prefix_third_bsp_member_overlap_completion"
        if confirmation_channel
        == "origin_prefix_third_bsp_member_overlap_completion"
        else "same_direction_third_bsp_return_completion"
        if confirmation_channel == "same_direction_third_bsp_return_completion"
        else "reverse_third_bsp_completion"
        if confirmation_channel == "reverse_third_bsp_completion"
        else "terminal_reverse_third_bsp_pending"
        if confirmation_channel == "terminal_reverse_third_bsp_pending"
        else "terminal_pending_reverse_no_extreme"
        if confirmation_channel == "terminal_pending_reverse_no_extreme"
        else "terminal_short_reverse_origin_break"
        if confirmation_channel == "terminal_short_reverse_origin_break"
        else "confirmed_legal_reverse_origin_break"
        if confirmation_channel == "confirmed_legal_reverse_origin_break"
        else "opposite_same_level_acyclic_successor_completion_chain"
        if confirmation_channel == "completed_successor_chain"
        else "opposite_same_level_strict_successor_confirmed_reverse"
        if confirmation_channel == "delayed_strict_successor_confirmation"
        else "opposite_same_level_formed_structure"
    )
    expected_confirming_seg_idx = int(
        recomputed_witness.get("confirmation_effective_seg_idx")
        or recomputed_witness.get("reverse_structure_range", [-1])[-1]
    )
    return bool(
        dict(declared_witness) == dict(recomputed_witness)
        and unit.get("completion_evidence") == expected_completion_evidence
        and int(unit.get("completion_confirming_seg_idx") or -1)
        == expected_confirming_seg_idx
        and (
            not qualified_by_strict_successor
            or (
                unit.get("qualified_by_strict_successor") is True
                and isinstance(
                    unit.get(
                        "three_seg_strict_successor_qualification_witness"
                    ),
                    Mapping,
                )
                and dict(
                    unit["three_seg_strict_successor_qualification_witness"]
                )
                == dict(recomputed_witness)
            )
        )
    )

def audit_final_same_level_walks(same_level_payload: Mapping[str, Any]) -> dict[str, Any]:
    """Audit final walks without changing any accepted boundary.

    The final units are treated as independent frozen parent groups.  Complete
    L0 walks are parsed with the production v2 role rule; incomplete/unknown
    parses retain the legacy detector as an explicit fallback.
    """
    segments = [dict(row) for row in same_level_payload.get("segments") or []]
    base_level = str(same_level_payload.get("base_level") or "L0").upper()
    from .l0_whole_priority import (
        FORMING_ORIGIN_FAILURE,
        LEFT_BOUNDARY_POLICY,
        PREVIOUS_RULE_VERSION,
        _candidate_start_is_directional_p1_p2_extreme,
        _candidate_terminal_is_directional_p1_p2_extreme,
        _candidate_terminal_is_v28_qualified,
        _extreme_waiting_evidence,
        _forming_tail_third_bsp_facts,
        _left_start_extreme_facts,
        _new_v28_endpoint_proof_cache,
        _post3_single_center_endpoint_exception_facts,
        _reverse_origin_witness_from_graph,
        _v27_completed_candidate_graph,
        _v27_extreme_reverse_filtered_graph,
        _v27_reverse_structure_confirmation_witness,
        _v30_q0_survivor_graph,
        _v30_three_seg_strict_successor_qualified_graph,
        _v26_structural_completion_path,
        build_candidates,
        is_uniform_whole_priority,
        same_level_geometry_rows,
        selected_l0_ruleset,
        stable_terminal_unabsorbable_ddgg_witness,
        V9NineRoleFeasibilityIndex,
        recompute_reverse_origin_witness,
        recompute_v27_reverse_origin_witness,
        REVERSE_ORIGIN_FAILURE,
        REVERSE_ORIGIN_POLICY,
    )
    from .v26_tail_scope import retained_source_edge_matches
    uniform_rules = bool(
        is_uniform_whole_priority(same_level_payload)
        or same_level_payload.get("rule_version") == PREVIOUS_RULE_VERSION
    )
    root_structure_rules = base_level == "L0" or uniform_rules
    endpoint_policy = str(
        (same_level_payload.get("rules") or {}).get("endpoint_policy")
        or "legacy_compatible"
    )
    rule_profile = resolve_endpoint_rule_profile(endpoint_policy)
    if uniform_rules:
        segments = same_level_geometry_rows(
            segments, base_level=base_level, endpoint_policy=endpoint_policy,
        )
    paired_l1_members = bool(
        not uniform_rules and base_level == "L1" and selected_l0_ruleset() == "ver9"
    )
    v2_policy = "ver9" if uniform_rules else "legacy"
    third_bsp_context = (
        L0ThirdBspContext(
            segments,
            protect_origin_prefix=rule_profile.protect_origin_prefix,
        )
        if uniform_rules
        else None
    )
    l1_third_bsp_context = (
        L1ThirdBspContext(segments) if paired_l1_members else None
    )
    use_visual_segment_endpoints = base_level != "L0"
    segment_by_idx = {int(row["idx"]): row for row in segments if row.get("idx") is not None}
    # Audit owns a fresh proof cache.  It is scoped to this immutable,
    # normalized source list and never trusts classifier candidate flags.
    v28_endpoint_proof_cache = (
        _new_v28_endpoint_proof_cache(
            segments,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
        )
        if third_bsp_context is not None
        else None
    )
    source_positions = {int(row["idx"]): position for position, row in enumerate(segments)}
    min_input_idx = min(segment_by_idx, default=0)
    max_input_idx = max(segment_by_idx, default=0)
    final_units = [dict(row) for row in same_level_payload.get("final_units") or []]
    final_units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    # Declared only by full classifier output, not candidate-only audit fixtures.
    # Independently recalculate the selected head's price evidence below.
    first_walk_start = min(
        (int(unit["start_seg_idx"]) for unit in final_units
         if unit.get("unit_type") == "walk"), default=None,
    )
    enforce_left_anchor = bool(
        uniform_rules and (same_level_payload.get("rules") or {}).get("left_boundary_policy")
        == LEFT_BOUNDARY_POLICY
    )
    prefer_long_forming_tail = bool(
        uniform_rules and rule_profile.prefer_long_forming_tail
    )
    terminal_pending_reverse_experiment = bool(
        same_level_payload.get(
            "experimental_pending_reverse_no_extreme_enabled"
        ) is True
        and uniform_rules
        and rule_profile.allow_terminal_pending_reverse_confirmation
    )
    left_anchor = dict(
        (same_level_payload.get("whole_priority_diagnostics") or {}).get(
            "left_boundary_anchor"
        ) or {}
    )
    enforce_directional_head = not (
        uniform_rules
        and endpoint_policy == "legacy_compatible"
        and (same_level_payload.get("rules") or {}).get("left_boundary_policy")
        == "pending_only_frozen_frontier_head"
        and left_anchor.get("policy") == "pending_only_frozen_frontier_head"
        and left_anchor.get("fixed_classification_head") is True
    )
    tail_window = dict(
        (same_level_payload.get("whole_priority_diagnostics") or {}).get(
            "tail_window_optimization"
        )
        or {}
    )
    retained_source_edges = [
        dict(edge) for edge in tail_window.get("retained_source_edges") or []
    ]
    retained_source_identity_valid = all(
        retained_source_edge_matches(segments, edge, base_level)
        for edge in retained_source_edges
    )
    tail_window_evidence_required = bool(
        uniform_rules and rule_profile.prefer_long_forming_tail
    )
    has_confirmed_input_atom = any(
        row.get("is_sure") is not False for row in segments
    )
    required_tail_window_fields = {
        "status",
        "baseline_path_edges",
        "selected_path_edges",
        "classification_domain_start_seg_idx",
        "classification_domain_end_seg_idx",
        "window_unit_limit",
        "window_count_basis",
        "completion_policy",
        "window_expanded_left",
        "physical_suffix_hard_gate_checked_before_selection",
        "selected_terminal_kind",
    }
    tail_window_schema_complete = bool(
        not tail_window_evidence_required
        or not has_confirmed_input_atom
        or (
            required_tail_window_fields.issubset(tail_window)
            and bool(tail_window.get("baseline_path_edges"))
            and bool(tail_window.get("selected_path_edges"))
        )
    )
    tail_window_evidence_missing = bool(
        tail_window_evidence_required
        and (not tail_window or not tail_window_schema_complete)
    )
    baseline_path_edges = list(tail_window.get("baseline_path_edges") or [])
    baseline_window_edges = list(tail_window.get("baseline_window_edges") or [])
    dependency_window_count = len(baseline_window_edges)
    derived_baseline_window_edges = (
        baseline_path_edges[-dependency_window_count:]
        if dependency_window_count else []
    )
    derived_baseline_prefix_edges = (
        baseline_path_edges[:-dependency_window_count]
        if dependency_window_count else baseline_path_edges
    )
    tail_window_declares_enforced = bool(
        tail_window_evidence_required
        and tail_window.get("status") in {"applied", "unchanged"}
        and baseline_path_edges
    )
    selected_window_edges = list(tail_window.get("selected_window_edges") or [])
    selected_path_edges = list(tail_window.get("selected_path_edges") or [])

    def edge_identity(row: Mapping[str, Any]) -> tuple[int, int, str]:
        return (
            int(row.get("start_seg_idx") or -1),
            int(row.get("end_seg_idx") or -1),
            str(row.get("unit_type") or ""),
        )

    domain_start_seg_idx = int(
        tail_window.get("classification_domain_start_seg_idx") or 0
    )
    retained_candidate_graph_valid = True
    if retained_source_edges and domain_start_seg_idx > 0:
        try:
            audit_domain_rows = [
                row for row in segments
                if domain_start_seg_idx <= int(row["idx"]) <= int(
                    tail_window.get("classification_domain_end_seg_idx") or max_input_idx
                )
            ]
            audit_domain_positions = {
                int(row["idx"]): position
                for position, row in enumerate(audit_domain_rows)
            }
            retained_starts = tuple(sorted({
                audit_domain_positions[int(edge["start_seg_idx"])]
                for edge in retained_source_edges
            }))
            # Recompute every retained edge independently, including all of
            # its shorter dependencies. Longer endings cannot establish the
            # exact edge being audited and need not be enumerated.
            retained_end_limits: dict[int, int] = {}
            for edge in retained_source_edges:
                start = audit_domain_positions[int(edge["start_seg_idx"])]
                end = audit_domain_positions[int(edge["end_seg_idx"])]
                retained_end_limits[start] = max(retained_end_limits.get(start, end), end)
            retained_graph, _retained_diagnostics = build_candidates(
                audit_domain_rows,
                endpoint_policy=endpoint_policy,
                third_bsp_context=third_bsp_context,
                apply_third_bsp_gate=True,
                _start_offsets=retained_starts,
                _end_limits=retained_end_limits,
                _segment_by_idx=segment_by_idx,
                _v28_proof_cache=v28_endpoint_proof_cache,
            )
            for edge in retained_source_edges:
                start = audit_domain_positions[int(edge["start_seg_idx"])]
                end = audit_domain_positions[int(edge["end_seg_idx"])] + 1
                shape_present = any(
                    int(candidate["end_offset"]) + 1 == end
                    and str(candidate["direction"]) == str(edge["direction"])
                    for candidate in retained_graph.get(start, ())
                )
                successor_confirmed = bool(
                    end < len(audit_domain_rows)
                    and audit_domain_rows[end].get("is_sure") is not False
                    and str(audit_domain_rows[end]["direction"])
                    != str(edge["direction"])
                )
                if not shape_present or not successor_confirmed:
                    retained_candidate_graph_valid = False
                    break
        except (KeyError, TypeError, ValueError, IndexError):
            retained_candidate_graph_valid = False
    actual_path_edges = [
        {
            "start_seg_idx": int(unit.get("start_seg_idx") or -1),
            "end_seg_idx": int(unit.get("end_seg_idx") or -1),
            "unit_type": (
                "walk"
                if str(unit.get("unit_type") or "") == "walk"
                else "boundary_pending"
            ),
        }
        for unit in final_units
        if int(unit.get("start_seg_idx") or -1) >= domain_start_seg_idx > 0
    ]
    actual_terminal_kind = ""
    if final_units and str(final_units[-1].get("unit_type") or "") == "boundary_pending":
        actual_terminal_kind = str(
            final_units[-1].get("forming_kind") or "raw_pending"
        )
    elif (
        final_units
        and str(final_units[-1].get("unit_type") or "") == "residual"
        and str(final_units[-1].get("forming_kind") or "") == "blocked_suffix"
    ):
        actual_terminal_kind = "blocked_suffix"
    actual_terminal_signature = None
    if actual_terminal_kind in {"formed_live", "raw_pending"} and final_units:
        actual_terminal_unit = final_units[-1]
        actual_terminal_signature = (
            int(actual_terminal_unit.get("start_seg_idx") or -1),
            int(actual_terminal_unit.get("end_seg_idx") or -1),
            actual_terminal_kind,
            (
                str(actual_terminal_unit.get("direction") or "")
                if actual_terminal_kind == "formed_live"
                else ""
            ),
        )
    derived_window_start_seg_idx = int(
        tail_window.get("window_start_seg_idx") or 0
    )
    actual_prefix_edges = [
        row
        for row in actual_path_edges
        if int(row["end_seg_idx"]) < derived_window_start_seg_idx
    ]
    unresolved_local_recheck: dict[str, Any] = {
        "required": tail_window.get("status") == "window_unresolved",
        "completed": False,
        "solution_exists": None,
        "error": "",
    }
    v47_formed_live_priority_recheck: dict[str, Any] = {
        "required": bool(
            rule_profile.allow_origin_prefix_member_overlap_completion
            and actual_terminal_kind == "formed_live"
            and tail_window.get("status") in {"applied", "unchanged"}
        ),
        "completed": False,
        "selected_terminal_kind": None,
        "selected_terminal_signature": None,
        "priority_preserved": None,
        "error": "",
    }
    if (
        unresolved_local_recheck["required"]
        or v47_formed_live_priority_recheck["required"]
    ) and derived_window_start_seg_idx:
        try:
            domain_start = int(tail_window["classification_domain_start_seg_idx"])
            domain_end = int(tail_window["classification_domain_end_seg_idx"])
            domain_rows = [
                row for row in segments
                if domain_start <= int(row["idx"]) <= domain_end
            ]
            start_by_idx = {
                int(row["idx"]): position
                for position, row in enumerate(domain_rows)
            }
            window_start_offset = start_by_idx[derived_window_start_seg_idx]
            recheck_candidates, _unused_diagnostics = build_candidates(
                domain_rows,
                endpoint_policy=endpoint_policy,
                third_bsp_context=third_bsp_context,
                apply_third_bsp_gate=True,
                _start_offsets=tuple(
                    range(window_start_offset, max(window_start_offset, len(domain_rows) - 2))
                ),
                _apply_reverse_origin_gate=False,
                _segment_by_idx=segment_by_idx,
                _v28_proof_cache=v28_endpoint_proof_cache,
            )
            if enforce_directional_head and window_start_offset == 0:
                recheck_candidates[0] = [
                    candidate
                    for candidate in recheck_candidates.get(0, ())
                    if _left_start_extreme_facts(
                        domain_rows, 0, int(candidate["end_offset"])
                    )["start_is_directional_extreme"]
                ]
            structure_candidates = {
                int(start): [dict(candidate) for candidate in options]
                for start, options in recheck_candidates.items()
            }
            retained_complete_edges: set[tuple[int, int]] = set()
            for retained in retained_source_edges:
                if not retained_source_edge_matches(segments, retained, base_level):
                    continue
                retained_start = start_by_idx.get(int(retained["start_seg_idx"]))
                retained_end_offset = start_by_idx.get(int(retained["end_seg_idx"]))
                if retained_start is None or retained_end_offset is None:
                    continue
                retained_end = retained_end_offset + 1
                if any(
                    int(candidate["end_offset"]) + 1 == retained_end
                    and str(candidate["direction"]) == str(retained["direction"])
                    for candidate in structure_candidates.get(retained_start, ())
                ):
                    retained_complete_edges.add((retained_start, retained_end))
            q0_structure_candidates, _unused_q0_rejections = (
                _v27_extreme_reverse_filtered_graph(
                    domain_rows,
                    structure_candidates,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                )
            )
            (
                natural_structure_candidates,
                _unused_natural_rejections,
                _unused_natural_qualification_witnesses,
            ) = _v30_three_seg_strict_successor_qualified_graph(
                domain_rows,
                structure_candidates,
                q0_structure_candidates,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=v28_endpoint_proof_cache,
            )
            natural_structure_edges = frozenset(
                (int(start), int(candidate["end_offset"]) + 1)
                for start, options in natural_structure_candidates.items()
                for candidate in options
            )
            (
                structure_candidates,
                _recheck_reverse_rejections,
                recheck_qualification_witnesses,
            ) = _v30_three_seg_strict_successor_qualified_graph(
                    domain_rows,
                    structure_candidates,
                    q0_structure_candidates,
                    retained_complete_edges=frozenset(
                        retained_complete_edges
                    ),
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=v28_endpoint_proof_cache,
            )
            recheck_strict_seed_graph = _v30_q0_survivor_graph(
                q0_structure_candidates, structure_candidates
            )
            recheck_member_overlap_boundaries: dict[
                tuple[int, int], dict[str, Any]
            ] = {}
            recheck_candidates, _recheck_confirmations = (
                _v27_completed_candidate_graph(
                    domain_rows,
                    structure_candidates,
                    retained_complete_edges=frozenset(
                        retained_complete_edges
                    ),
                    allow_strict_successor_confirmation=(
                        rule_profile.allow_strict_successor_confirmation
                    ),
                    delayed_reverse_eligible_edges=natural_structure_edges,
                    strict_confirmation_graph=recheck_strict_seed_graph,
                    strict_successor_qualification_witnesses=(
                        recheck_qualification_witnesses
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
                    segment_by_idx=segment_by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                    member_overlap_boundary_sink=(
                        recheck_member_overlap_boundaries
                    ),
                )
            )
            recheck_open_index = V9OpenRolePrefixIndex(
                domain_rows,
                preserve_non_extreme_front_members=(
                    rule_profile.preserve_non_extreme_front_members
                ),
            )
            recheck_nine_index = V9NineRoleFeasibilityIndex(domain_rows)
            domain_source_start = source_positions[domain_start]
            domain_reaches_physical_tail = source_positions[domain_end] == len(segments) - 1
            terminal_cache: dict[int, bool] = {}

            def audit_terminal_allowed(start: int) -> bool:
                if start in terminal_cache:
                    return terminal_cache[start]
                known = domain_rows[start:]
                physical_tail = segments[domain_source_start + start :]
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
                            "direction": str(
                                physical_tail[0].get("direction") or ""
                            ),
                        },
                    )
                ):
                    allowed = False
                if allowed and _reverse_origin_witness_from_graph(
                    domain_rows,
                    structure_candidates,
                    start,
                    len(domain_rows) - 1,
                    include_break_at_end=True,
                ) is not None:
                    allowed = False
                if allowed and recheck_open_index.witness(
                    start, len(domain_rows) - 1
                ) is not None:
                    allowed = False
                if allowed and stable_terminal_unabsorbable_ddgg_witness(
                    known
                ) is not None:
                    allowed = False
                if allowed and len(known) >= 5 and len(known) % 2:
                    from .l0_movement_classifier import (
                        _l0_v2_hard_structure_violations,
                    )
                    if not recheck_nine_index.has_nine_clean_role_interpretation(
                        start, len(domain_rows) - 1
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
                        if known_roles.get("valid") and _l0_v2_hard_structure_violations(
                            {"segment_indices": [int(row["idx"]) for row in known]},
                            segment_by_idx=segment_by_idx,
                            policy="ver9",
                            role_payload=known_roles,
                        ):
                            allowed = False
                if allowed and recompute_v27_reverse_origin_witness(
                    physical_tail,
                    third_bsp_context=third_bsp_context,
                    endpoint_policy=endpoint_policy,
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
                if allowed and stable_terminal_unabsorbable_ddgg_witness(
                    physical_tail
                ) is not None:
                    allowed = False
                if (
                    allowed
                    and all(row.get("is_sure") is not False for row in physical_tail)
                    and len(physical_tail) >= 5
                    and len(physical_tail) % 2
                ):
                    from .l0_movement_classifier import (
                        _l0_v2_hard_structure_violations,
                    )
                    roles = _detect_complete_walk_internal_centers_v2(
                        physical_tail,
                        policy="ver9",
                        preserve_non_extreme_front_members=(
                            rule_profile.preserve_non_extreme_front_members
                        ),
                    )
                    if roles.get("valid") and _l0_v2_hard_structure_violations(
                        {"segment_indices": [int(row["idx"]) for row in physical_tail]},
                        segment_by_idx=segment_by_idx,
                        policy="ver9",
                        role_payload=roles,
                    ):
                        allowed = False
                if (
                    allowed
                    and prefer_long_forming_tail
                    and not _forming_tail_third_bsp_facts(
                        physical_tail,
                        third_bsp_context=third_bsp_context,
                        preserve_non_extreme_front_members=True,
                    )["passed"]
                ):
                    allowed = False
                terminal_cache[start] = bool(allowed)
                return bool(allowed)

            def audit_formed_live_allowed(
                start: int,
                candidate: Mapping[str, Any],
            ) -> bool:
                return bool(
                    int(candidate.get("end_offset", -1)) + 1
                    == len(domain_rows)
                    and domain_reaches_physical_tail
                    and audit_terminal_allowed(start)
                )

            rechecked_path, _recheck_counts = _v26_structural_completion_path(
                len(domain_rows),
                recheck_candidates,
                structure_candidates=structure_candidates,
                domain=domain_rows,
                window_start=window_start_offset,
                prior_direction=str(
                    tail_window.get("window_left_predecessor_direction") or ""
                ),
                formed_live_allowed=audit_formed_live_allowed,
                raw_pending_allowed=audit_terminal_allowed,
                retained_complete_edges=frozenset(retained_complete_edges),
                member_overlap_completed_edges=frozenset(
                    recheck_member_overlap_boundaries
                ),
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=v28_endpoint_proof_cache,
                candidates_already_endpoint_qualified=True,
                structure_domain_reaches_physical_tail=domain_reaches_physical_tail,
                prefer_long_forming_tail=prefer_long_forming_tail,
            )
            unresolved_local_recheck.update(
                completed=True,
                solution_exists=rechecked_path is not None,
                selected_terminal_kind=str(
                    _recheck_counts.get("selected_terminal_kind") or ""
                ),
            )
            recomputed_terminal_kind = str(
                _recheck_counts.get("selected_terminal_kind") or ""
            )
            rechecked_terminal_edges = (
                [edge for edge in rechecked_path.edges if not edge[2]]
                if rechecked_path is not None
                else []
            )
            recomputed_terminal_signature = None
            if rechecked_terminal_edges:
                terminal_start, terminal_end, _is_walk = (
                    rechecked_terminal_edges[-1]
                )
                recomputed_terminal_signature = (
                    int(domain_rows[int(terminal_start)]["idx"]),
                    int(domain_rows[int(terminal_end) - 1]["idx"]),
                    recomputed_terminal_kind,
                    (
                        str(
                            domain_rows[int(terminal_start)].get("direction")
                            or ""
                        )
                        if recomputed_terminal_kind == "formed_live"
                        else ""
                    ),
                )
            v47_formed_live_priority_recheck.update(
                completed=True,
                selected_terminal_kind=recomputed_terminal_kind,
                selected_terminal_signature=recomputed_terminal_signature,
                priority_preserved=bool(
                    rechecked_path is not None
                    and recomputed_terminal_signature
                    == actual_terminal_signature
                ),
            )
        except Exception as exc:
            unresolved_local_recheck["error"] = f"{type(exc).__name__}: {exc}"
            v47_formed_live_priority_recheck["error"] = (
                f"{type(exc).__name__}: {exc}"
            )
    tail_window_contract_checks = {
        "required_schema_complete": tail_window_schema_complete,
        "target_window_completed_walk_count_between_zero_and_three": bool(
            0 <= int(
                (tail_window.get("scope_evidence") or {}).get(
                    "original_tail_completed_walk_count",
                    sum(
                        str(edge.get("unit_type") or "") == "walk"
                        for edge in derived_baseline_window_edges
                    ),
                )
            ) <= 3
        ),
        "target_window_has_at_most_one_following_pending": bool(
            0 <= int(
                (tail_window.get("scope_evidence") or {}).get(
                    "original_tail_pending_count",
                    sum(
                        str(edge.get("unit_type") or "")
                        == "boundary_pending"
                        for edge in derived_baseline_window_edges
                    ),
                )
            ) <= 1
        ),
        "window_limit_is_three": tail_window.get("window_unit_limit") == 3,
        "window_count_basis_is_completed_plus_pending": (
            tail_window.get("window_count_basis")
            == "last_three_completed_walks_plus_following_pending"
        ),
        "completion_policy_is_reverse_formed_structure": (
            tail_window.get("completion_policy")
            == (
                "earliest_legal_completion_evidence_including_third_bsp_and_confirmed_return"
                if endpoint_policy == "legacy_compatible"
                else "opposite_same_level_formed_structure_or_strict_successor_confirmed_reverse_with_three_seg_strict_successor_qualification"
            )
        ),
        "window_did_not_expand_left": tail_window.get("window_expanded_left") is False,
        "prefix_declared_unchanged": tail_window.get("prefix_unchanged") is True,
        "physical_suffix_prechecked": (
            tail_window.get("physical_suffix_hard_gate_checked_before_selection")
            is True
        ),
        "retained_source_edges_independently_verified": (
            retained_source_identity_valid
            and retained_candidate_graph_valid
            and int(tail_window.get("retained_source_edge_count") or 0)
            == len(retained_source_edges)
        ),
        "baseline_prefix_count_consistent": (
            int(tail_window.get("baseline_unit_count") or 0)
            - len(derived_baseline_window_edges)
            == int(tail_window.get("prefix_edge_count") or 0)
        ),
        "stored_window_matches_last_three_baseline_units": (
            [edge_identity(row) for row in baseline_window_edges]
            == [edge_identity(row) for row in derived_baseline_window_edges]
        ),
        "actual_prefix_matches_v24_baseline_edge_for_edge": (
            [edge_identity(row) for row in actual_prefix_edges]
            == [edge_identity(row) for row in derived_baseline_prefix_edges]
        ),
        "window_left_predecessor_direction_preserved": (
            str(tail_window.get("window_left_predecessor_direction") or "")
            == (
                str(derived_baseline_prefix_edges[-1].get("direction") or "")
                if derived_baseline_prefix_edges
                else ""
            )
        ),
        "actual_path_matches_selected_path_evidence": (
            [edge_identity(row) for row in actual_path_edges]
            == [edge_identity(row) for row in selected_path_edges]
        ),
        "selected_terminal_kind_matches_materialized_tail": (
            str(tail_window.get("selected_terminal_kind") or "")
            == actual_terminal_kind
        ),
        "window_unresolved_keeps_v24_path_edge_for_edge": bool(
            tail_window.get("status") not in {"window_unresolved", "scope_unresolved"}
            or (
                tail_window.get("status") == "scope_unresolved"
                and not tail_window_declares_enforced
            )
            or (
                [edge_identity(row) for row in actual_path_edges]
                == [edge_identity(row) for row in baseline_path_edges]
            )
        ),
        "baseline_window_starts_at_declared_boundary": bool(
            derived_baseline_window_edges
            and int(derived_baseline_window_edges[0].get("start_seg_idx") or -1)
            == int(tail_window.get("window_start_seg_idx") or -2)
        ),
        "selected_window_starts_at_declared_boundary": bool(
            selected_window_edges
            and int(selected_window_edges[0].get("start_seg_idx") or -1)
            == int(tail_window.get("window_start_seg_idx") or -2)
        ),
        "window_reaches_physical_tail": bool(
            selected_window_edges
            and int(selected_window_edges[-1].get("end_seg_idx") or -1)
            == max_input_idx
            and actual_path_edges
            and int(actual_path_edges[-1].get("end_seg_idx") or -1)
            == max_input_idx
            and int(tail_window.get("window_end_seg_idx") or -1) == max_input_idx
        ),
        "window_unresolved_independently_rechecked": bool(
            not unresolved_local_recheck["required"]
            or (
                unresolved_local_recheck["completed"]
                and unresolved_local_recheck["solution_exists"] is False
            )
        ),
        "v47_formed_live_priority_independently_rechecked": bool(
            not v47_formed_live_priority_recheck["required"]
            or (
                v47_formed_live_priority_recheck["completed"]
                and v47_formed_live_priority_recheck["priority_preserved"]
                is True
            )
        ),
    }
    tail_window_metadata_valid = bool(
        all(tail_window_contract_checks.values())
    )
    tail_window_gate_active = bool(
        tail_window_declares_enforced and tail_window_metadata_valid
    )
    tail_window_contract_issue = bool(
        tail_window_evidence_missing
        or (
            tail_window_evidence_required
            and has_confirmed_input_atom
            and not tail_window_metadata_valid
        )
        or (tail_window_declares_enforced and not tail_window_metadata_valid)
        or (
            tail_window_evidence_required
            and tail_window
            and tail_window.get("status")
            not in {"applied", "unchanged", "window_unresolved", "scope_unresolved"}
        )
        or (
            tail_window_evidence_required
            and tail_window.get("status") == "window_unresolved"
            and not tail_window_contract_checks[
                "window_unresolved_independently_rechecked"
            ]
        )
    )
    tail_window_start_seg_idx = int(
        derived_window_start_seg_idx
    )
    final_walk_end_indices = {
        int(row["end_seg_idx"])
        for row in final_units
        if str(row.get("unit_type") or "") == "walk"
    }
    recomputed_protection_cuts: set[int] = set()
    protection_audits: list[dict[str, Any]] = []
    v27_completion_replay: dict[str, Any] | None = None
    v27_completion_replay_failed = False
    legal_cut_cache: dict[
        tuple[int, int, str, int, tuple[tuple[int, int], ...]], list[int]
    ] = {}
    verified_retained_global_edges = frozenset(
        (int(edge["start_seg_idx"]), int(edge["end_seg_idx"]))
        for edge in retained_source_edges
        if retained_source_identity_valid and retained_candidate_graph_valid
    )
    for raw_protection in same_level_payload.get("third_bsp_boundary_protections") or []:
        protection = dict(raw_protection) if isinstance(raw_protection, Mapping) else {}
        try:
            source_indices = [
                int(value)
                for value in protection.get("source_candidate_global_indices") or []
            ]
        except (TypeError, ValueError):
            source_indices = []
        source_rows = [
            segment_by_idx[value]
            for value in source_indices
            if value in segment_by_idx
        ]
        recomputed_events: list[dict[str, Any]] = []
        if (
            third_bsp_context is not None
            and source_indices
            and len(source_rows) == len(source_indices)
            and source_indices == list(range(source_indices[0], source_indices[-1] + 1))
        ):
            try:
                source_roles = third_bsp_context.select_role_interpretation(
                    source_rows,
                    preserve_non_extreme_front_members=(
                        rule_profile.preserve_non_extreme_front_members
                    ),
                )
                recomputed_events = third_bsp_context.events_for_role_payload(
                    candidate_rows=source_rows,
                    role_payload=source_roles,
                )
            except (KeyError, TypeError, ValueError, IndexError):
                recomputed_events = []
        expected_event = protection.get("event") or {}
        expected_core = tuple(
            int(value)
            for value in protection.get("source_center_core_global_indices") or []
        )
        expected_type = str(expected_event.get("event_type") or "")
        expected_a = expected_event.get("cut_extreme_global_idx")
        expected_leave = expected_event.get("leave_global_idx")
        expected_confirm = expected_event.get("confirm_global_idx")
        expected_zd = protection.get("source_center_zd")
        expected_zg = protection.get("source_center_zg")
        matching = [
            event
            for event in recomputed_events
            if bool(event.get("requires_split"))
            and tuple(int(value) for value in event.get("center_core_global_indices") or [])
            == expected_core
            and str(event.get("event_type") or "") == expected_type
            and expected_a is not None
            and int(event.get("cut_extreme_global_idx")) == int(expected_a)
            and expected_leave is not None
            and int(event.get("leave_global_idx")) == int(expected_leave)
            and expected_confirm is not None
            and int(event.get("confirm_global_idx")) == int(expected_confirm)
            and expected_zd is not None
            and float(event.get("center_zd")) == float(expected_zd)
            and expected_zg is not None
            and float(event.get("center_zg")) == float(expected_zg)
        ]
        try:
            expected_allowed = sorted(
                {int(value) for value in protection.get("allowed_cut_after_global_indices") or []}
            )
            expected_selected = protection.get("selected_cut_after_global_idx")
            expected_selected = (
                int(expected_selected) if expected_selected is not None else None
            )
        except (TypeError, ValueError):
            expected_allowed = []
            expected_selected = None
        recomputed_allowed: list[int] = []
        if matching and third_bsp_context is not None and expected_leave is not None:
            try:
                if endpoint_policy == "legacy_compatible":
                    if (
                        v27_completion_replay is None
                        and not v27_completion_replay_failed
                    ):
                        domain_end_seg_idx = int(
                            tail_window.get("classification_domain_end_seg_idx")
                            or max_input_idx
                        )
                        v27_completion_replay = _build_v27_completion_audit_replay(
                            segments,
                            replay_start_seg_idx=domain_start_seg_idx,
                            replay_end_seg_idx=domain_end_seg_idx,
                            domain_start_seg_idx=domain_start_seg_idx,
                            endpoint_policy=endpoint_policy,
                            third_bsp_context=third_bsp_context,
                            retained_source_edges=retained_source_edges,
                            base_level=base_level,
                            segment_by_idx=segment_by_idx,
                            proof_cache=v28_endpoint_proof_cache,
                            enforce_directional_head=enforce_directional_head,
                            enable_terminal_pending_reverse_confirmation=(
                                terminal_pending_reverse_experiment
                            ),
                        )
                    if v27_completion_replay is None:
                        raise ValueError("BSP selection replay unavailable")
                    recomputed_allowed = _lookup_v30_bsp_cut_after_indices(
                        v27_completion_replay,
                        int(source_indices[0]),
                        int(expected_leave),
                    )
                else:
                    from .l0_whole_priority import legal_third_bsp_cut_after_indices
                    cache_key = (
                        int(source_indices[0]),
                        int(expected_leave),
                        endpoint_policy,
                        int(domain_start_seg_idx),
                        tuple(sorted(verified_retained_global_edges)),
                    )
                    if cache_key not in legal_cut_cache:
                        legal_cut_cache[cache_key] = legal_third_bsp_cut_after_indices(
                            segments,
                            source_start_global_idx=cache_key[0],
                            leave_global_idx=cache_key[1],
                            endpoint_policy=cache_key[2],
                            third_bsp_context=third_bsp_context,
                            classification_domain_start_global_idx=(
                                cache_key[3] if cache_key[3] > 0 else None
                            ),
                            retained_complete_global_edges=frozenset(cache_key[4]),
                        )
                    recomputed_allowed = list(legal_cut_cache[cache_key])
            except (KeyError, TypeError, ValueError, IndexError):
                if endpoint_policy == "legacy_compatible":
                    v27_completion_replay_failed = True
                recomputed_allowed = []
        evidence_verified = bool(matching) and expected_allowed == recomputed_allowed
        requirement_satisfied = bool(
            evidence_verified
            and expected_selected in recomputed_allowed
            and expected_selected in final_walk_end_indices
        )
        verified = bool(evidence_verified and requirement_satisfied)
        if evidence_verified:
            recomputed_protection_cuts.update(recomputed_allowed)
        protection_audits.append(
            {
                "verified": verified,
                "source_candidate_global_indices": source_indices,
                "expected_center_core_global_indices": list(expected_core),
                "expected_event_type": expected_type,
                "expected_a_global_idx": expected_a,
                "expected_leave_global_idx": expected_leave,
                "expected_confirm_global_idx": expected_confirm,
                "expected_center_zd": expected_zd,
                "expected_center_zg": expected_zg,
                "expected_allowed_cut_after_global_indices": expected_allowed,
                "recomputed_allowed_cut_after_global_indices": recomputed_allowed,
                "expected_selected_cut_after_global_idx": expected_selected,
                "evidence_verified": evidence_verified,
                "requirement_satisfied": requirement_satisfied,
                "recomputed_events": recomputed_events,
            }
        )
    protection_unverifiable = any(
        not bool(row["evidence_verified"]) for row in protection_audits
    )
    protection_unsatisfied = any(
        bool(row["evidence_verified"]) and not bool(row["requirement_satisfied"])
        for row in protection_audits
    )
    if (
        uniform_rules
        and endpoint_policy == "legacy_compatible"
        and rule_profile.allow_origin_prefix_member_overlap_completion
        and v27_completion_replay is None
        and not v27_completion_replay_failed
    ):
        try:
            v27_completion_replay = _build_v27_completion_audit_replay(
                segments,
                replay_start_seg_idx=domain_start_seg_idx,
                replay_end_seg_idx=int(
                    tail_window.get("classification_domain_end_seg_idx")
                    or max_input_idx
                ),
                domain_start_seg_idx=domain_start_seg_idx,
                endpoint_policy=endpoint_policy,
                third_bsp_context=third_bsp_context,
                retained_source_edges=retained_source_edges,
                base_level=base_level,
                segment_by_idx=segment_by_idx,
                proof_cache=v28_endpoint_proof_cache,
                enforce_directional_head=enforce_directional_head,
                enable_terminal_pending_reverse_confirmation=(
                    terminal_pending_reverse_experiment
                ),
            )
        except (KeyError, TypeError, ValueError, IndexError):
            v27_completion_replay_failed = True

    parents = [
        {
            "normalized_trend_id": int(row.get("final_unit_id", position)),
            "trend_id": int(row.get("final_unit_id", position)),
            "direction": str(row.get("direction") or ""),
            "start_seg_idx": int(row["start_seg_idx"]),
            "end_seg_idx": int(row["end_seg_idx"]),
        }
        for position, row in enumerate(final_units)
        if str(row.get("unit_type") or "") == "walk"
    ]
    rescanned = rescan_l0_centers_within_preliminary_trends(
        segments,
        parents,
        core_segment_count=3,
        paired_extension_members=paired_l1_members,
    )
    shapes = classify_l0_internal_center_shapes(rescanned)
    centers_by_parent: dict[int, list[dict[str, Any]]] = {}
    centers_by_parent_raw: dict[int, list[dict[str, Any]]] = {}
    for center in shapes.get("centers") or []:
        centers_by_parent_raw.setdefault(int(center["parent_trend_id"]), []).append(dict(center))
    for parent_id, parent_centers in centers_by_parent_raw.items():
        centers_by_parent[parent_id] = (
            _normalize_audit_center_boundaries(parent_centers)
            if root_structure_rules
            else parent_centers
        )
    b_groups_by_parent: dict[int, list[dict[str, Any]]] = {}
    for group in shapes.get("upgrade_b_groups") or []:
        b_groups_by_parent.setdefault(int(group["parent_trend_id"]), []).append(dict(group))

    audits: list[dict[str, Any]] = []
    for unit in final_units:
        unit_id = int(unit.get("final_unit_id", -1))
        unit_type = str(unit.get("unit_type") or "")
        start_seg_idx = int(unit.get("start_seg_idx", -1))
        end_seg_idx = int(unit.get("end_seg_idx", -1))
        if unit_type == "historical_prefix_residual":
            if (
                bool(unit.get("historical_prefix_excluded"))
                and start_seg_idx == min_input_idx
                and end_seg_idx < max_input_idx
            ):
                audits.append(
                    {
                        "final_unit_id": unit_id,
                        "label": str(unit.get("label") or ""),
                        "source_layer": str(unit.get("source_layer") or ""),
                        "status": "excluded",
                        "issue_types": ["historical_prefix_outside_classification_domain"],
                        "start_seg_idx": start_seg_idx,
                        "end_seg_idx": end_seg_idx,
                        "segment_count": int(unit.get("segment_count") or 0),
                    }
                )
                continue
            audits.append(
                {
                    "final_unit_id": unit_id,
                    "label": str(unit.get("label") or ""),
                    "source_layer": str(unit.get("source_layer") or ""),
                    "status": "fail",
                    "issue_types": ["historical_prefix_residual_outside_physical_prefix"],
                    "start_seg_idx": start_seg_idx,
                    "end_seg_idx": end_seg_idx,
                    "segment_count": int(unit.get("segment_count") or 0),
                }
            )
            continue
        indices = [int(value) for value in unit.get("segment_indices") or [] if int(value) in segment_by_idx]
        rows = [segment_by_idx[value] for value in indices]
        if uniform_rules and unit_type not in {"walk", "historical_prefix_residual"}:
            valid_tail = (unit_type == "boundary_pending" and unit is final_units[-1]
                          and end_seg_idx == max_input_idx)
            physical_right_tail = (
                unit is final_units[-1]
                and end_seg_idx == max_input_idx
                and unit_type in {"boundary_pending", "residual"}
            )
            tail_issues = [] if valid_tail else [
                "unfinished_unit_outside_physical_right" if unit_type == "boundary_pending"
                else "unresolved_atoms_are_not_a_forming_walk"
            ]
            forming_origin_extreme = bool(
                physical_right_tail
                and rows
                and _candidate_start_is_directional_p1_p2_extreme(
                    rows,
                    {
                        "start_offset": 0,
                        "end_offset": len(rows) - 1,
                        "direction": str(rows[0].get("direction") or ""),
                    },
                )
            )
            if (
                physical_right_tail
                and rule_profile.require_extreme_forming_origin
                and not forming_origin_extreme
            ):
                tail_issues.append(FORMING_ORIGIN_FAILURE)
            if tail_window_contract_issue:
                tail_issues.append("tail3_window_diagnostic_contract_invalid")
            tail_issues.extend(str(value) for value in unit.get("hard_structure_violations") or [])
            ddgg_witness = (
                stable_terminal_unabsorbable_ddgg_witness(rows)
                if valid_tail and rows
                else None
            )
            if ddgg_witness is not None:
                tail_issues.append("center_dd_gg_overlap_unabsorbable_pair_proof")
            origin_tail_witness = (recompute_v27_reverse_origin_witness(
                rows, third_bsp_context=third_bsp_context, endpoint_policy=endpoint_policy,
                include_break_at_end=True,
            ) if valid_tail and rows else None)
            if origin_tail_witness is not None:
                tail_issues.append(REVERSE_ORIGIN_FAILURE)
            frontier_witness = (
                V9OpenRolePrefixIndex(
                    rows,
                    preserve_non_extreme_front_members=(
                        endpoint_policy == "legacy_compatible"
                    ),
                ).witness()
                if valid_tail and rows
                else None
            )
            if frontier_witness is not None:
                tail_issues.append(ROLE_FRONTIER_FAILURE)
            forming_tail_third_bsp = (
                _forming_tail_third_bsp_facts(
                    rows,
                    third_bsp_context=third_bsp_context,
                    preserve_non_extreme_front_members=True,
                )
                if valid_tail and rows and prefer_long_forming_tail
                else {
                    "applied": False,
                    "passed": True,
                    "checked_frontier_ranges": [],
                    "violations": [],
                    "violation_evidence": [],
                }
            )
            tail_issues.extend(
                str(value) for value in forming_tail_third_bsp["violations"]
            )
            forming_kind = str(unit.get("forming_kind") or "raw_pending")
            formed_live_recheck: dict[str, Any] = {
                "required": forming_kind == "formed_live",
                "legal_shape_present": None,
                "terminal_is_directional_extreme": None,
                "terminal_endpoint_qualified": None,
                "origin_is_directional_p1_p2_extreme": forming_origin_extreme,
            }
            endpoint_hold_audit: dict[str, Any] = {
                "required": forming_kind == "raw_pending"
                and isinstance(unit.get("endpoint_hold_evidence"), Mapping),
                "independently_passed": False,
                "stored_matches_recomputed": None,
                "recomputed": None,
                "classification_domain_segment_indices": [],
                "physical_unconfirmed_suffix_segment_indices": [],
            }
            if forming_kind not in {"raw_pending", "formed_live"}:
                tail_issues.append("unknown_forming_kind")
            elif forming_kind == "formed_live":
                legal_shape_present = False
                terminal_extreme = False
                terminal_qualified = False
                try:
                    shape_graph, _shape_diagnostics = build_candidates(
                        rows,
                        endpoint_policy=endpoint_policy,
                        third_bsp_context=third_bsp_context,
                        apply_third_bsp_gate=True,
                        _apply_reverse_origin_gate=False,
                        _segment_by_idx=segment_by_idx,
                        _v28_proof_cache=v28_endpoint_proof_cache,
                    )
                    if endpoint_policy == "legacy_compatible":
                        shape_graph, _shape_reverse_rejections = (
                            _v27_extreme_reverse_filtered_graph(
                                rows,
                                shape_graph,
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                            )
                        )
                    whole_shapes = [
                        candidate
                        for candidate in shape_graph.get(0, ())
                        if int(candidate.get("end_offset", -1)) + 1 == len(rows)
                    ]
                    legal_shape_present = bool(whole_shapes)
                    terminal_extreme = any(
                        _candidate_terminal_is_directional_p1_p2_extreme(
                            rows, candidate
                        )
                        for candidate in whole_shapes
                    )
                    terminal_qualified = any(
                        _candidate_terminal_is_v28_qualified(
                            rows,
                            candidate,
                            third_bsp_context=third_bsp_context,
                            segment_by_idx=segment_by_idx,
                            proof_cache=v28_endpoint_proof_cache,
                        )
                        for candidate in whole_shapes
                    )
                except (KeyError, TypeError, ValueError, IndexError):
                    legal_shape_present = False
                    terminal_extreme = False
                    terminal_qualified = False
                formed_live_recheck.update(
                    legal_shape_present=legal_shape_present,
                    terminal_is_directional_extreme=terminal_extreme,
                    terminal_endpoint_qualified=terminal_qualified,
                )
                if not legal_shape_present:
                    tail_issues.append("formed_live_missing_legal_whole_shape")
                if not terminal_qualified:
                    tail_issues.append("formed_live_terminal_endpoint_not_qualified")
                if any(row.get("is_sure") is False for row in rows):
                    tail_issues.append("formed_live_contains_unconfirmed_source_atom")
                if unit.get("is_sure") is not False:
                    tail_issues.append("formed_live_must_remain_unconfirmed")
                if unit.get("recursive_projection_blocked") is not True:
                    tail_issues.append("formed_live_must_not_project")
                evidence = unit.get("formed_live_structure_evidence")
                if not isinstance(evidence, Mapping):
                    tail_issues.append("formed_live_structure_evidence_missing")
                elif (
                    evidence.get("hard_structure_gate") != "pass"
                    or evidence.get("formal_completion") is not False
                    or evidence.get("completion_successor") is not None
                    or evidence.get("terminal_is_directional_p1_p2_extreme")
                    is not terminal_extreme
                    or evidence.get("terminal_endpoint_qualified") is not True
                ):
                    tail_issues.append("formed_live_structure_evidence_mismatch")
            elif valid_tail and rows:
                first_unconfirmed = next(
                    (
                        position
                        for position, row in enumerate(rows)
                        if row.get("is_sure") is False
                    ),
                    len(rows),
                )
                classification_rows = rows[:first_unconfirmed]
                physical_unconfirmed_suffix = rows[first_unconfirmed:]
                endpoint_hold_audit.update(
                    classification_domain_segment_indices=[
                        int(row["idx"]) for row in classification_rows
                    ],
                    physical_unconfirmed_suffix_segment_indices=[
                        int(row["idx"]) for row in physical_unconfirmed_suffix
                    ],
                )
                if any(
                    row.get("is_sure") is not False
                    for row in physical_unconfirmed_suffix
                ):
                    tail_issues.append(
                        "raw_pending_unconfirmed_atoms_not_physical_suffix"
                    )
                try:
                    raw_graph, _raw_diagnostics = build_candidates(
                        classification_rows,
                        endpoint_policy=endpoint_policy,
                        third_bsp_context=third_bsp_context,
                        apply_third_bsp_gate=True,
                        _apply_reverse_origin_gate=False,
                        _segment_by_idx=segment_by_idx,
                        _v28_proof_cache=v28_endpoint_proof_cache,
                    )
                    if endpoint_policy == "legacy_compatible":
                        pending_positions = {
                            int(row["idx"]): position
                            for position, row in enumerate(classification_rows)
                        }
                        retained_pending_edges: set[
                            tuple[int, int]
                        ] = set()
                        for retained in retained_source_edges:
                            if not retained_source_edge_matches(
                                segments, retained, base_level
                            ):
                                continue
                            retained_start = pending_positions.get(
                                int(retained.get("start_seg_idx") or -1)
                            )
                            retained_end = pending_positions.get(
                                int(retained.get("end_seg_idx") or -1)
                            )
                            if retained_start is None or retained_end is None:
                                continue
                            retained_pending_edges.add(
                                (retained_start, retained_end + 1)
                            )
                        q0_qualified_graph, _unused_q0_rejections = (
                            _v27_extreme_reverse_filtered_graph(
                                classification_rows,
                                raw_graph,
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                            )
                        )
                        (
                            natural_qualified_graph,
                            _unused_natural_rejections,
                            _unused_natural_qualification_witnesses,
                        ) = _v30_three_seg_strict_successor_qualified_graph(
                            classification_rows,
                            raw_graph,
                            q0_qualified_graph,
                            third_bsp_context=third_bsp_context,
                            segment_by_idx=segment_by_idx,
                            proof_cache=v28_endpoint_proof_cache,
                        )
                        natural_qualified_edges = frozenset(
                            (int(start), int(candidate["end_offset"]) + 1)
                            for start, options in natural_qualified_graph.items()
                            for candidate in options
                        )
                        (
                            qualified_graph,
                            _reverse_rejections,
                            qualification_witnesses,
                        ) = _v30_three_seg_strict_successor_qualified_graph(
                                classification_rows,
                                raw_graph,
                                q0_qualified_graph,
                                retained_complete_edges=frozenset(
                                    retained_pending_edges
                                ),
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                        )
                        strict_seed_graph = _v30_q0_survivor_graph(
                            q0_qualified_graph, qualified_graph
                        )
                        completed_graph, _confirmation_witnesses = (
                            _v27_completed_candidate_graph(
                                classification_rows,
                                qualified_graph,
                                retained_complete_edges=frozenset(
                                    retained_pending_edges
                                ),
                                allow_strict_successor_confirmation=True,
                                delayed_reverse_eligible_edges=(
                                    natural_qualified_edges
                                ),
                                strict_confirmation_graph=strict_seed_graph,
                                strict_successor_qualification_witnesses=(
                                    qualification_witnesses
                                ),
                                allow_legal_reverse_origin_break_confirmation=True,
                                allow_reverse_third_bsp_completion=True,
                                allow_same_direction_third_bsp_return_completion=True,
                                allow_origin_prefix_member_overlap_completion=True,
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                            )
                        )
                    else:
                        qualified_graph = raw_graph
                        completed_graph = {}
                    recomputed_hold = _extreme_waiting_evidence(
                        classification_rows, 0, qualified_graph
                    )
                    stored_hold = unit.get("endpoint_hold_evidence")
                    hold_verified = bool(
                        isinstance(stored_hold, Mapping)
                        and recomputed_hold is not None
                        and dict(stored_hold) == recomputed_hold
                    )
                    endpoint_hold_audit.update(
                        independently_passed=recomputed_hold is not None,
                        stored_matches_recomputed=(
                            dict(stored_hold) == recomputed_hold
                            if isinstance(stored_hold, Mapping) else None
                        ),
                        recomputed=recomputed_hold,
                    )
                    if isinstance(stored_hold, Mapping) and not hold_verified:
                        tail_issues.append("raw_pending_endpoint_hold_evidence_mismatch")
                    qualified_complete_inside_raw = False
                    whole_formed_live_inside_raw = False
                    for candidate in qualified_graph.get(0, ()):
                        end = int(candidate["end_offset"])
                        if (
                            enforce_directional_head
                            and int(classification_rows[0]["idx"])
                            == domain_start_seg_idx
                            and not _left_start_extreme_facts(
                                classification_rows, 0, end
                            )[
                                "start_is_directional_extreme"
                            ]
                        ):
                            continue
                        terminal_qualified = (
                            _candidate_terminal_is_v28_qualified(
                                classification_rows,
                                candidate,
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                            )
                        )
                        retained_match = any(
                            int(edge.get("start_seg_idx", -1))
                            == int(classification_rows[0]["idx"])
                            and int(edge.get("end_seg_idx", -1))
                            == int(classification_rows[end]["idx"])
                            and str(edge.get("direction") or "")
                            == str(candidate.get("direction") or "")
                            and retained_source_edge_matches(
                                segments, edge, base_level
                            )
                            for edge in retained_source_edges
                        )
                        if end + 1 < len(classification_rows):
                            if endpoint_policy == "legacy_compatible":
                                if any(
                                    int(value["end_offset"]) == end
                                    for value in completed_graph.get(0, ())
                                ):
                                    qualified_complete_inside_raw = True
                            else:
                                successor = classification_rows[end + 1]
                                if (
                                    all(
                                        row.get("is_sure") is not False
                                        for row in classification_rows[: end + 1]
                                    )
                                    and successor.get("is_sure") is not False
                                    and str(successor["direction"])
                                    != str(candidate["direction"])
                                    and (terminal_qualified or retained_match)
                                ):
                                    qualified_complete_inside_raw = True
                        elif (
                            terminal_qualified
                            and not physical_unconfirmed_suffix
                            and all(
                                row.get("is_sure") is not False
                                for row in classification_rows
                            )
                        ):
                            whole_formed_live_inside_raw = True
                    if (
                        qualified_complete_inside_raw
                        and not prefer_long_forming_tail
                    ):
                        tail_issues.append(
                            "raw_pending_swallowed_qualified_complete_walk"
                        )
                    if whole_formed_live_inside_raw:
                        tail_issues.append(
                            "raw_pending_should_be_formed_live_whole_shape"
                        )
                except (KeyError, TypeError, ValueError, IndexError):
                    tail_issues.append("raw_pending_structure_recheck_failed")
            audits.append({
                "final_unit_id": unit_id, "label": str(unit.get("label") or ""),
                "unit_type": unit_type, "status": "fail" if tail_issues else "pending",
                "issue_types": sorted(set(tail_issues)) or ["rightmost_walk_still_forming"],
                "start_seg_idx": start_seg_idx, "end_seg_idx": end_seg_idx,
                "segment_count": int(unit.get("segment_count") or 0),
                "forming_center_observations": unit.get("forming_center_observations") or [],
                "forming_unabsorbable_ddgg_witness": ddgg_witness,
                "forming_role_frontier_witness": frontier_witness,
                "reverse_origin_witness": origin_tail_witness,
                "forming_kind": forming_kind,
                "forming_tail_third_bsp_audit": forming_tail_third_bsp,
                "formed_live_recheck": formed_live_recheck,
                "endpoint_hold_audit": endpoint_hold_audit,
            })
            continue
        if unit_type != "walk" or not rows:
            audits.append(
                {
                    "final_unit_id": unit_id,
                    "label": str(unit.get("label") or ""),
                    "status": "pending",
                    "issue_types": ["non_walk_boundary_or_unresolved"],
                    "start_seg_idx": int(unit.get("start_seg_idx", -1)),
                    "end_seg_idx": int(unit.get("end_seg_idx", -1)),
                    "segment_count": int(unit.get("segment_count") or 0),
                }
            )
            continue

        center_source = "parent_rescan"
        protected_structure_violations: list[str] = []
        initial_extreme_witnesses: list[dict[str, Any]] = []
        third_bsp_events: list[dict[str, Any]] = []
        third_bsp_return_events: list[dict[str, Any]] = []
        l1_role_facts: dict[str, Any] | None = None
        endpoint_candidate = {
            "start_offset": 0,
            "end_offset": len(rows) - 1,
            "direction": str(unit.get("direction") or _direction(rows[0])),
            "segment_indices": [int(row["idx"]) for row in rows],
        }
        endpoint_strict_tail_extreme = (
            _candidate_terminal_is_directional_p1_p2_extreme(
                rows, endpoint_candidate
            )
        )
        post3_exception_facts_with_role = (
            _post3_single_center_endpoint_exception_facts(
                rows,
                endpoint_candidate,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=v28_endpoint_proof_cache,
            )
            if (
                uniform_rules
                and endpoint_policy == "legacy_compatible"
                and len(rows) >= 5
            )
            else {"applied": False, "passed": False}
        )
        require_single_center_role = bool(
            not endpoint_strict_tail_extreme
            and post3_exception_facts_with_role.get("passed")
        )
        post3_exception_facts = {
            key: value
            for key, value in post3_exception_facts_with_role.items()
            if key != "_selected_role_payload"
        }
        if root_structure_rules:
            # Completed L0 walks use the production role parser first.  Its
            # empty center list is authoritative for connector-only walks;
            # only an unavailable/invalid parse falls back to an explicit
            # legacy role fact or the generic detector.
            v2_result = _v2_complete_walk_centers(
                unit,
                indices=indices,
                rows=rows,
                policy=v2_policy,
                third_bsp_context=third_bsp_context,
                require_single_center=require_single_center_role,
                preserve_non_extreme_front_members=(
                    uniform_rules
                    and rule_profile.preserve_non_extreme_front_members
                ),
            )
            center_source = "complete_walk_role_parser_v2"
            if v2_result is not None:
                centers, role_payload = v2_result
                protected_structure_violations = [
                    str(item)
                    for item in role_payload.get("protected_structure_violations") or []
                ]
                # Recompute the additional relationship directly from original
                # prices and freshly selected members, never cached dd/gg flags.
                if uniform_rules:
                    initial_extreme_witnesses = initial_extreme_segment_witnesses(
                        rows, list(role_payload.get("centers") or []),
                    )
                    if (initial_extreme_witnesses and
                            INITIAL_EXTREME_OVERLAP_FAILURE not in protected_structure_violations):
                        protected_structure_violations.append(INITIAL_EXTREME_OVERLAP_FAILURE)
                # Check the shipped witness against a fresh source/context
                # recomputation, not just its cached "passed" flag. Candidate-
                # only audit callers may legitimately omit a stored witness.
                stored_roles = unit.get("l0_whole_priority_role_facts")
                if uniform_rules and stored_roles is not None:
                    try:
                        witness_matches = (
                            isinstance(stored_roles, Mapping)
                            and _role_witness_signature(stored_roles)
                            == _role_witness_signature(role_payload)
                        )
                    except (KeyError, TypeError, ValueError, IndexError):
                        witness_matches = False
                    if not witness_matches:
                        protected_structure_violations.append("selected_role_witness_mismatch")
                if third_bsp_context is not None:
                    third_bsp_events = third_bsp_context.events_for_role_payload(
                        candidate_rows=rows,
                        role_payload=role_payload,
                    )
                    # Recompute from source rows and the selected V2 roles.
                    # Stored candidate proof fields are deliberately ignored.
                    third_bsp_return_events = (
                        third_bsp_context.return_events_for_role_payload(
                            candidate_rows=rows,
                            role_payload=role_payload,
                        )
                    )
            else:
                explicit_centers = _explicit_role_rephase_centers(
                    unit,
                    indices=indices,
                    segment_by_idx=segment_by_idx,
                )
                if explicit_centers is not None:
                    centers = explicit_centers
                    center_source = "explicit_role_rephase_facts"
                else:
                    centers = _detect_fixed_overlap_centers_in_rows(
                        rows,
                        honor_connectors=True,
                    )
                    center_source = "fixed_overlap_fallback"
        else:
            preferred_centers = sorted(
                centers_by_parent.get(unit_id, []),
                key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])),
            )
            if paired_l1_members:
                l1_role_facts = select_l1_complete_walk_roles(
                    rows,
                    preferred_centers=preferred_centers,
                    confirmation_rows=segments,
                    bsp_context=l1_third_bsp_context,
                )
                centers = [dict(row) for row in l1_role_facts["centers"]]
                center_source = str(l1_role_facts["strategy"])
                l1_bsp = dict(l1_role_facts["third_bsp"])
                third_bsp_events = [dict(row) for row in l1_bsp["events"]]
                third_bsp_return_events = [
                    dict(row) for row in l1_bsp["return_events"]
                ]
                protected_structure_violations.extend(
                    str(value)
                    for value in l1_role_facts["protected_structure_violations"]
                )
            else:
                centers = preferred_centers
        # Reuse the exact centers discovered for this parent when applying the
        # hard L0 structure predicate.  A second center scan can choose a
        # different boundary at a connector and allow a formal projection to
        # disagree with this audit (the real unit20 DD/GG overlap exposed that
        # drift).
        structure_violations = (
            _walk_structure_violations(
                indices,
                segment_by_idx,
                source_centers=centers,
            )
            if root_structure_rules
            else []
        )
        for violation in protected_structure_violations:
            if violation not in structure_violations:
                structure_violations.append(violation)
        if third_bsp_context is not None:
            if (
                third_bsp_return_events
                and THIRD_BSP_RETURN_TO_CENTER not in structure_violations
            ):
                structure_violations.append(THIRD_BSP_RETURN_TO_CENTER)
            if (
                any(
                    bool(event.get("requires_split"))
                    and end_seg_idx >= int(event["leave_global_idx"])
                    for event in third_bsp_events
                )
                and THIRD_BSP_REQUIRED_CUT_UNSATISFIED not in structure_violations
            ):
                structure_violations.append(THIRD_BSP_REQUIRED_CUT_UNSATISFIED)
            if (
                protection_unsatisfied
                and THIRD_BSP_REQUIRED_CUT_UNSATISFIED not in structure_violations
            ):
                structure_violations.append(THIRD_BSP_REQUIRED_CUT_UNSATISFIED)
            if (
                protection_unverifiable
                and "third_bsp_boundary_protection_unverifiable"
                not in structure_violations
            ):
                structure_violations.append(
                    "third_bsp_boundary_protection_unverifiable"
                )
        upgrade_a = [row for row in centers if int(row.get("segment_count") or 0) >= 9]
        if root_structure_rules or paired_l1_members:
            # Keep the diagnostic B-group output on the same candidate-local
            # center fact as the hard structure predicate.  Parent-wide shape
            # groups can include a connector/leave range outside this walk.
            local_centers = []
            for local_center_id, center in enumerate(centers):
                local_center = dict(center)
                if paired_l1_members:
                    local_center["parent_trend_id"] = int(unit_id)
                    local_center["center_id"] = int(local_center_id)
                local_center.setdefault(
                    "start_pos",
                    int(local_center.get("start_seg_idx", 0)),
                )
                local_center.setdefault(
                    "end_pos",
                    int(local_center.get("end_seg_idx", 0)),
                )
                local_centers.append(local_center)
            local_shapes = classify_l0_internal_center_shapes(
                {
                    "segments": rows,
                    "centers": local_centers,
                    "parent_trend_centers": [
                        {
                            "parent_trend_id": int(unit_id),
                            "center_ids": [int(center["center_id"]) for center in local_centers],
                        }
                    ],
                }
            )
            upgrade_b = [
                dict(group)
                for group in local_shapes.get("upgrade_b_groups") or []
            ]
        else:
            upgrade_b = b_groups_by_parent.get(unit_id, [])
        prefix3_old_rules_ok = False
        if (
            uniform_rules
            and endpoint_policy == "legacy_compatible"
            and len(rows) >= 5
            and third_bsp_context is not None
        ):
            prefix3_graph, _ = build_candidates(
                rows[:3],
                endpoint_policy="legacy_compatible",
                third_bsp_context=third_bsp_context,
                apply_third_bsp_gate=True,
                _start_offsets=(0,),
                _apply_reverse_origin_gate=False,
                _segment_by_idx=segment_by_idx,
                _v28_proof_cache=v28_endpoint_proof_cache,
            )
            prefix3_old_rules_ok = any(
                int(candidate["end_offset"]) == 2
                for candidate in prefix3_graph.get(0, ())
            )
        endpoint = _endpoint_audit(
            unit,
            rows,
            use_visual_segment_endpoints=(
                use_visual_segment_endpoints
                or (uniform_rules and endpoint_policy == "legacy_compatible" and len(rows) >= 5)
            ),
            require_relative_terminal_extreme=(uniform_rules and endpoint_policy == "legacy_compatible"),
            prefix3_old_rules_ok=prefix3_old_rules_ok,
            post3_single_center_exception_facts=post3_exception_facts,
        )
        matching_retained_edges = [
            edge for edge in retained_source_edges
            if int(edge.get("start_seg_idx", -1)) == start_seg_idx
            and int(edge.get("end_seg_idx", -1)) == end_seg_idx
            and str(edge.get("direction") or "")
            == str(unit.get("direction") or "")
        ]
        retained_historical_cut_valid = bool(
            unit.get("retained_historical_cut") is True
            and len(matching_retained_edges) == 1
            and isinstance(unit.get("retained_historical_cut_evidence"), Mapping)
            and dict(unit["retained_historical_cut_evidence"])
            == dict(matching_retained_edges[0])
            and retained_source_edge_matches(
                segments, matching_retained_edges[0], base_level
            )
            and retained_candidate_graph_valid
        )
        tail_window_terminal_required = bool(
            tail_window_gate_active
            and start_seg_idx >= tail_window_start_seg_idx
            and not retained_historical_cut_valid
        )
        p1_p2_prices = [
            float(value)
            for row in rows
            for value in (row.get("p1", 0.0), row.get("p2", 0.0))
        ]
        tail_window_expected_terminal = (
            max(p1_p2_prices)
            if str(unit.get("direction") or "") == "up"
            else min(p1_p2_prices)
        )
        tail_window_terminal_strict = bool(
            p1_p2_prices
            and abs(
                float(rows[-1].get("p2", 0.0))
                - tail_window_expected_terminal
            )
            <= 1e-10
        )
        tail_window_terminal_ok = bool(
            tail_window_terminal_strict or post3_exception_facts.get("passed")
        )
        endpoint["tail3_window_completion_audit"] = {
            "required": tail_window_terminal_required,
            "price_basis": "same_level_p1_p2",
            "window_start_seg_idx": (
                tail_window_start_seg_idx if tail_window_gate_active else None
            ),
            "terminal_price": float(rows[-1].get("p2", 0.0)),
            "directional_extreme_price": float(tail_window_expected_terminal),
            "terminal_is_directional_extreme": tail_window_terminal_strict,
            "post3_single_center_exception": post3_exception_facts,
            "terminal_endpoint_qualified": tail_window_terminal_ok,
        }
        root_v9_endpoint_profile = uniform_rules
        if root_v9_endpoint_profile:
            start_strict = bool(endpoint["start_is_strict_extreme"])
            end_strict = bool(endpoint["end_is_strict_extreme"])
            if endpoint_policy == "strict":
                endpoint["status"] = (
                    "strict_both_endpoints"
                    if start_strict and end_strict
                    else "endpoint_extreme_violation"
                )
            elif len(rows) >= 5:
                endpoint["status"] = (
                    "allowed_post3_single_center_endpoint_exception"
                    if (
                        endpoint["post3_single_center_endpoint_exception_audit"].get(
                            "passed"
                        )
                        and not endpoint["relative_terminal_audit"][
                            "end_is_relative_extreme"
                        ]
                    )
                    else "relative_terminal_extreme_violation"
                    if (not endpoint["relative_terminal_audit"]["end_is_relative_extreme"]
                        and (start_strict and end_strict
                             or endpoint["first_segment_spans_full_range"]
                             or endpoint["last_segment_spans_full_range"]
                             or endpoint["prefix3_origin_extension_used"]))
                    else "strict_both_endpoints"
                    if start_strict and end_strict
                    else "allowed_first_segment_full_range_exception"
                    if endpoint["allowed_first_segment_full_range_exception"]
                    else "allowed_last_segment_full_range_exception"
                    if endpoint["allowed_last_segment_full_range_exception"]
                    else "allowed_prefix3_origin_extension"
                    if endpoint["prefix3_origin_extension_used"]
                    else "endpoint_extreme_violation"
                )
            elif not start_strict or not end_strict:
                endpoint["status"] = (
                    "both_endpoint_extremes_soft_rank_only"
                    if not start_strict and not end_strict
                    else "start_extreme_soft_rank_only"
                    if not start_strict
                    else "terminal_extreme_soft_rank_only"
                )
        first_last_same = _direction(rows[0]) == _direction(rows[-1])
        geometric_direction = "up" if float(rows[-1].get("p2", 0.0)) >= float(rows[0].get("p1", 0.0)) else "down"
        v27_completion_audit: dict[str, Any] = {
            "required": bool(
                uniform_rules
                and endpoint_policy == "legacy_compatible"
                and not retained_historical_cut_valid
            ),
            "independently_recomputed": False,
            "candidate_present": None,
            "confirmation_witness": None,
        }
        if v27_completion_audit["required"]:
            try:
                if (
                    v27_completion_replay is None
                    and not v27_completion_replay_failed
                ):
                    v27_completion_replay = (
                        _build_v27_completion_audit_replay(
                            segments,
                            replay_start_seg_idx=domain_start_seg_idx,
                            replay_end_seg_idx=int(
                                tail_window.get(
                                    "classification_domain_end_seg_idx"
                                )
                                or max_input_idx
                            ),
                            domain_start_seg_idx=domain_start_seg_idx,
                            endpoint_policy=endpoint_policy,
                            third_bsp_context=third_bsp_context,
                            retained_source_edges=retained_source_edges,
                            base_level=base_level,
                            segment_by_idx=segment_by_idx,
                            proof_cache=v28_endpoint_proof_cache,
                            enforce_directional_head=enforce_directional_head,
                            enable_terminal_pending_reverse_confirmation=(
                                terminal_pending_reverse_experiment
                            ),
                        )
                    )
                if v27_completion_replay is None:
                    raise ValueError("completion replay unavailable")
                replay_positions = v27_completion_replay["positions"]
                if (
                    int(rows[0]["idx"]) != start_seg_idx
                    or int(rows[-1]["idx"]) != end_seg_idx
                    or replay_positions[end_seg_idx]
                    - replay_positions[start_seg_idx] + 1 != len(rows)
                ):
                    raise ValueError("completion audit unit/source span mismatch")
                candidate_present, completion_witness = (
                    _lookup_v27_completion_audit_replay(
                        v27_completion_replay,
                        start_seg_idx,
                        end_seg_idx,
                    )
                )
                v27_completion_audit.update(
                    independently_recomputed=True,
                    candidate_present=candidate_present,
                    confirmation_witness=completion_witness,
                )
            except (KeyError, TypeError, ValueError, IndexError):
                v27_completion_replay_failed = True
                v27_completion_audit.update(
                    independently_recomputed=True,
                    candidate_present=False,
                )
        origin_witness = (
            recompute_v27_reverse_origin_witness(
                rows,
                third_bsp_context=third_bsp_context,
                endpoint_policy=endpoint_policy,
            )
            if v27_completion_audit["required"]
            else recompute_reverse_origin_witness(
                rows,
                third_bsp_context=third_bsp_context,
                endpoint_policy=endpoint_policy,
            )
            if uniform_rules else None
        )
        issue_types: list[str] = []
        if tail_window_contract_issue:
            issue_types.append("tail3_window_diagnostic_contract_invalid")
        if unit.get("retained_historical_cut") is True and not retained_historical_cut_valid:
            issue_types.append("retained_historical_cut_evidence_invalid")
        if INITIAL_EXTREME_OVERLAP_FAILURE in structure_violations:
            issue_types.append(INITIAL_EXTREME_OVERLAP_FAILURE)
        if origin_witness is not None:
            issue_types.append(REVERSE_ORIGIN_FAILURE)
        if "selected_role_witness_mismatch" in structure_violations:
            issue_types.append("selected_role_witness_mismatch")
        if enforce_left_anchor and start_seg_idx == first_walk_start:
            head_endpoint = _endpoint_audit(unit, rows, use_visual_segment_endpoints=True)
            endpoint["left_boundary_start_audit"] = {
                "required": True,
                "price_basis": "same_level_p1_p2",
                "start_is_directional_extreme": head_endpoint["start_is_strict_extreme"],
                "block_low": head_endpoint["block_low"],
                "block_high": head_endpoint["block_high"],
            }
            if not head_endpoint["start_is_strict_extreme"]:
                issue_types.append("left_boundary_start_not_directional_extreme")
        if uniform_rules and unit.get("is_sure") is False:
            issue_types.append("unconfirmed_unit_must_not_be_a_completed_walk")
        if uniform_rules and endpoint_policy == "legacy_compatible":
            if v27_completion_audit["required"]:
                if not v27_completion_audit["candidate_present"]:
                    issue_types.append(
                        "completed_walk_without_formed_reverse_structure"
                    )
                recomputed_witness = v27_completion_audit.get(
                    "confirmation_witness"
                )
                declared_witness = unit.get(
                    "completion_confirmation_witness"
                )
                evidence_matches = _v29_completion_declaration_matches_replay(
                    unit, recomputed_witness
                )
                v27_completion_audit.update(
                    declared_witness=(
                        dict(declared_witness)
                        if isinstance(declared_witness, Mapping) else None
                    ),
                    declared_evidence_matches_recomputation=evidence_matches,
                )
                if not evidence_matches:
                    issue_types.append(
                        "completion_confirmation_evidence_mismatch"
                    )
                if (
                    isinstance(recomputed_witness, Mapping)
                    and recomputed_witness.get("confirmation_channel") in {
                        "terminal_pending_reverse_no_extreme",
                        "terminal_reverse_third_bsp_pending",
                        "terminal_short_reverse_origin_break",
                    }
                ):
                    adjacent_pending = [
                        candidate_unit
                        for candidate_unit in final_units
                        if candidate_unit.get("unit_type") == "boundary_pending"
                        and int(candidate_unit.get("start_seg_idx", -1))
                        == end_seg_idx + 1
                        and int(candidate_unit.get("end_seg_idx", -1))
                        == max_input_idx
                    ]
                    if len(adjacent_pending) != 1:
                        issue_types.append(
                            "terminal_pending_reverse_confirmation_without_exact_pending_suffix"
                        )
            else:
                position = source_positions.get(end_seg_idx, len(segments))
                successor = (
                    segments[position + 1]
                    if position + 1 < len(segments) else None
                )
                successor_reverses = False
                if successor is not None:
                    move = float(successor["p2"]) - float(successor["p1"])
                    successor_reverses = (
                        move < 0 if geometric_direction == "up" else move > 0
                    )
                if (
                    successor is None
                    or successor.get("is_sure") is False
                    or not successor_reverses
                ):
                    issue_types.append(
                        "completed_walk_without_confirmed_reverse_successor"
                    )
            if any(row.get("is_sure") is False for row in rows):
                issue_types.append("completed_walk_contains_unconfirmed_source")
        v30_three_seg_qualified = bool(
            isinstance(
                v27_completion_audit.get("confirmation_witness"), Mapping
            )
            and v27_completion_audit["confirmation_witness"].get(
                "qualified_by_strict_successor"
            )
            is True
            and v27_completion_audit.get("candidate_present") is True
        )
        endpoint["tail3_window_completion_audit"][
            "qualified_by_strict_successor"
        ] = v30_three_seg_qualified
        if root_structure_rules:
            unresolved_a = any(
                int(center.get("segment_count") or 0) >= 9
                for center in upgrade_a
            ) or "center_segment_count_gte_9" in structure_violations
            if unresolved_a:
                issue_types.append("unresolved_upgrade_a_center_gte_9")
            if upgrade_b or "center_dd_gg_overlap" in structure_violations:
                issue_types.append("unresolved_upgrade_b_ggdd_overlap")
            if "entry_contains_complete_center" in structure_violations:
                issue_types.append("entry_contains_complete_center")
            if (
                "inter_center_connector_contains_complete_center"
                in structure_violations
            ):
                issue_types.append(
                    "inter_center_connector_contains_complete_center"
                )
            if THIRD_BSP_REQUIRED_CUT_UNSATISFIED in structure_violations:
                issue_types.append(THIRD_BSP_REQUIRED_CUT_UNSATISFIED)
            if THIRD_BSP_RETURN_TO_CENTER in structure_violations:
                issue_types.append(THIRD_BSP_RETURN_TO_CENTER)
            if "third_bsp_boundary_protection_unverifiable" in structure_violations:
                issue_types.append("third_bsp_boundary_protection_unverifiable")
        else:
            if upgrade_a or "center_segment_count_gte_9" in structure_violations:
                issue_types.append("unresolved_upgrade_a_center_gte_9")
            if upgrade_b or "center_dd_gg_overlap" in structure_violations:
                issue_types.append("unresolved_upgrade_b_ggdd_overlap")
            for role_issue in (
                "entry_contains_complete_center",
                "inter_center_connector_contains_complete_center",
                "terminal_leave_contains_complete_center",
                "connector_only_walk_contains_complete_center",
            ):
                if role_issue in structure_violations:
                    issue_types.append(role_issue)
            if L1_THIRD_BSP_REQUIRED_CUT in structure_violations:
                issue_types.append(L1_THIRD_BSP_REQUIRED_CUT)
            if L1_THIRD_BSP_RETURN_TO_CENTER in structure_violations:
                issue_types.append(L1_THIRD_BSP_RETURN_TO_CENTER)
        if endpoint["status"] == "endpoint_extreme_violation":
            issue_types.append("endpoint_not_at_required_extremes")
        if endpoint["status"] == "relative_terminal_extreme_violation":
            issue_types.append("endpoint_not_at_relative_terminal_extreme")
        if (
            tail_window_terminal_required
            and not tail_window_terminal_ok
            and not v30_three_seg_qualified
        ):
            issue_types.append(
                "tail3_window_completed_walk_terminal_not_directional_extreme"
            )
        if str(unit.get("direction") or "") != geometric_direction:
            issue_types.append("net_direction_mismatch")
        if root_structure_rules:
            allowed_singleton = False
        else:
            allowed_singleton = bool(
                len(rows) == 1
                and (
                    (
                        unit.get("ggdd_single_segment_turn")
                        and str(unit.get("source_layer") or "") == "fallback_structural_a_b_split"
                    )
                    or (
                        unit.get("endpoint_single_segment_turn")
                        and str(unit.get("source_layer") or "") == "fallback_endpoint_singleton_repartition"
                    )
                )
            )
        if (len(rows) < 3 or len(rows) % 2 == 0) and not allowed_singleton:
            issue_types.append("illegal_segment_count")
        if not first_last_same:
            issue_types.append("first_last_segment_direction_mismatch")

        audits.append(
            {
                "final_unit_id": unit_id,
                "label": str(unit.get("label") or ""),
                "source_layer": str(unit.get("source_layer") or ""),
                "status": "fail" if issue_types else "pass",
                "issue_types": issue_types,
                "start_seg_idx": int(unit["start_seg_idx"]),
                "end_seg_idx": int(unit["end_seg_idx"]),
                "segment_count": int(unit.get("segment_count") or len(rows)),
                "direction": str(unit.get("direction") or ""),
                "geometric_direction": geometric_direction,
                "center_count": int(len(centers)),
                "center_source": center_source,
                "structure_violations": [str(item) for item in structure_violations],
                "centers": centers,
                "third_bsp_events": third_bsp_events,
                "third_bsp_return_events": third_bsp_return_events,
                "l1_complete_walk_role_facts": l1_role_facts,
                "upgrade_a_center_ids": [int(row["center_id"]) for row in upgrade_a],
                "upgrade_b_group_ids": [int(row["upgrade_b_group_id"]) for row in upgrade_b],
                "endpoint_audit": endpoint,
                "retained_historical_cut_audit": {
                    "declared": unit.get("retained_historical_cut") is True,
                    "passed": retained_historical_cut_valid,
                    "matching_evidence_count": len(matching_retained_edges),
                },
                "initial_extreme_segment_audit": {
                    "rule": INITIAL_EXTREME_OVERLAP_POLICY,
                    "applied": uniform_rules,
                    "passed": not initial_extreme_witnesses,
                    "witnesses": initial_extreme_witnesses,
                },
                "reverse_origin_audit": {
                    "rule": REVERSE_ORIGIN_POLICY,
                    "applied": uniform_rules and endpoint_policy == "legacy_compatible" and len(rows) >= 7,
                    "passed": origin_witness is None,
                    "witness": origin_witness,
                },
                "v27_completion_confirmation_audit": v27_completion_audit,
                "first_last_segment_direction_same": bool(first_last_same),
                "allowed_ggdd_single_segment_turn": bool(allowed_singleton),
                "allowed_single_segment_turn": bool(allowed_singleton),
            }
        )

    fail_rows = [row for row in audits if row["status"] == "fail"]
    excluded_rows = [row for row in audits if row["status"] == "excluded"]
    issue_counts: dict[str, int] = {}
    for row in audits:
        for issue in row.get("issue_types") or []:
            issue_counts[issue] = issue_counts.get(issue, 0) + 1
    if root_structure_rules and v2_policy == "ver9":
        endpoint_rule = (
            "all_walks_require_strict_directional_start_and_end_extremes"
            if endpoint_policy == "strict"
            else "three_segment_old_rules_outside_tail3_window;walks_ge5_keep_existing_endpoint_channels_or_prefix3_origin_extension;terminal_must_be_post_first_same_direction_p2_extreme;tail3_window_complete_walks_require_terminal_directional_p1_p2_extreme"
        )
    else:
        endpoint_rule = "legacy_level_specific_endpoint_audit"
    return {
        "schema_version": "final_same_level_walk_audit_v1",
        "rules": {
            "read_only": True,
            "center_rescan": "completed_walk_v2_role_parser_then_explicit_or_fixed_overlap_fallback",
            "l1_extension_membership": (
                "complete_consecutive_two_segment_pair_both_touch_fixed_zd_zg"
                if paired_l1_members
                else "legacy_individual_overlap"
            ),
            "l0_role_parser": "reverse_three_segment_core_plus_paired_fixed_zd_zg_extensions_with_explicit_zero_center",
            "upgrade_a": "any_internal_center_segment_count_gte_9_is_unresolved",
            "upgrade_b": "any_internal_centers_have_full_member_dd_gg_overlap_including_boundary_contact",
            "connector": "actual_inter_center_connector_cannot_contain_enter_reverse_three_member_core_and_leave",
            "endpoint": endpoint_rule,
            "tail3_window_completion": {
                "evidence_required": tail_window_evidence_required,
                "evidence_missing": tail_window_evidence_missing,
                "declares_enforced": tail_window_declares_enforced,
                "metadata_valid": tail_window_metadata_valid,
                "contract_checks": tail_window_contract_checks,
                "window_unresolved_local_recheck": unresolved_local_recheck,
                "v47_formed_live_priority_recheck": (
                    v47_formed_live_priority_recheck
                ),
                "window_start_seg_idx": (
                    tail_window_start_seg_idx
                    if tail_window_declares_enforced
                    else None
                ),
            },
            "reverse_origin": REVERSE_ORIGIN_POLICY if uniform_rules and endpoint_policy == "legacy_compatible" else "not_applied",
            "net_direction": "walk_direction_must_equal_p1_to_p2_geometric_direction_at_every_length",
        },
        "final_unit_count": int(len(final_units)),
        "audited_walk_count": int(sum(row["status"] in {"pass", "fail"} for row in audits)),
        "pass_count": int(sum(row["status"] == "pass" for row in audits)),
        "fail_count": int(len(fail_rows)),
        "pending_count": int(sum(row["status"] == "pending" for row in audits)),
        "excluded_count": int(len(excluded_rows)),
        "excluded_ranges": [
            [int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))]
            for row in excluded_rows
        ],
        "issue_counts": issue_counts,
        "unit_audits": audits,
        "failed_units": fail_rows,
        "center_shapes": {
            "center_count": int(shapes.get("center_count") or 0),
            "upgrade_a_center_count": int(shapes.get("upgrade_a_center_count") or 0),
            "upgrade_b_group_count": int(shapes.get("upgrade_b_group_count") or 0),
        },
        "third_bsp_protection_audit": {
            "protection_count": int(len(protection_audits)),
            "verified_count": int(
                sum(bool(row["verified"]) for row in protection_audits)
            ),
            "recomputed_cut_after_global_indices": sorted(recomputed_protection_cuts),
            "protections": protection_audits,
        },
        "segments": segments,
    }


def classify_final_walk_issue_severity(
    unit_audit: Mapping[str, Any],
    *,
    input_segment_count: int,
    base_level: str = "",
) -> str:
    """Classify an audit issue as edge, minor, or severe.

    A single endpoint displaced by only one segment is retained as a visible
    minor deviation instead of forcing another broad repartition.  Reversed
    extrema, both endpoints wrong, structural-center failures, and larger
    middle displacements remain severe. L1 long walks accept only the
    endpoint audit's strict or full-range cases; other endpoint failures
    require repair regardless of displacement or physical-edge position.
    """
    if str(unit_audit.get("status") or "") in {"pass", "excluded"}:
        return "none"
    issues = list(unit_audit.get("issue_types") or [])
    hard_failures = {
        "confirmed_reverse_walk_breaks_origin",
        FORMING_ORIGIN_FAILURE,
        "left_boundary_start_not_directional_extreme",
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "net_direction_mismatch",
        "illegal_segment_count",
        "first_last_segment_direction_mismatch",
        THIRD_BSP_REQUIRED_CUT_UNSATISFIED,
        THIRD_BSP_RETURN_TO_CENTER,
        L1_THIRD_BSP_REQUIRED_CUT,
        L1_THIRD_BSP_RETURN_TO_CENTER,
        "third_bsp_boundary_protection_unverifiable",
    }
    if hard_failures.intersection(issues):
        return "severe"
    if (
        str(base_level).upper() == "L1"
        and int(unit_audit.get("segment_count") or 0) >= 5
        and "endpoint_not_at_required_extremes" in issues
    ):
        return "severe"
    start = int(unit_audit.get("start_seg_idx", -1))
    end = int(unit_audit.get("end_seg_idx", -1))
    if start == 1 or end == int(input_segment_count):
        return "edge_unconfirmed"
    if issues == ["endpoint_not_at_required_extremes"]:
        endpoint = unit_audit.get("endpoint_audit") or {}
        start_ok = bool(endpoint.get("start_is_strict_extreme"))
        end_ok = bool(endpoint.get("end_is_strict_extreme"))
        if start_ok != end_ok:
            shift = int(endpoint.get("end_shift_segments") if start_ok else endpoint.get("start_shift_segments"))
            if abs(shift) <= 1:
                return "minor_endpoint_deviation"
    return "severe"


__all__ = ["audit_final_same_level_walks", "classify_final_walk_issue_severity"]
