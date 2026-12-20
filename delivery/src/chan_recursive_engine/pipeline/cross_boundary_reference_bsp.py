"""Causal completion evidence from a fixed reference straddling a cut.

The reference may contain three, five, or seven confirmed members under the
existing fixed-core pair rules. It is observation evidence only: it never
becomes a formal center, never owns members, and never creates a nine-member
upgrade. The ninth member is left to the pre-existing V66 upgrade channel.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .fixed_core_member_continuity import (
    bridge_source_fields_were_explicit,
    fixed_core_pair_facts,
    row_direction,
    row_high,
    row_low,
)


def _roots(row: Mapping[str, Any]) -> list[int]:
    values = row.get("source_root_l0_segment_indices") or [row["idx"]]
    return [int(value) for value in values]


def _source_row_is_confirmed(row: Mapping[str, Any]) -> bool:
    if row.get("is_sure") is not True or not bridge_source_fields_were_explicit(row):
        return False
    try:
        int(row["idx"])
        float(row["p1"])
        float(row["p2"])
        row_low(row)
        row_high(row)
        str(row["t1"])
        str(row["t2"])
    except (KeyError, TypeError, ValueError):
        return False
    return True


def _right_side_preserves_terminal_extreme(
    rows: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    terminal_price: float,
) -> bool:
    prices = [float(row[key]) for row in rows for key in ("p1", "p2")]
    return (
        all(value >= terminal_price for value in prices)
        if direction == "down"
        else all(value <= terminal_price for value in prices)
    )


def _cross_boundary_reference_state(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Build the current 3/5/7-member observation and its possible leave."""
    try:
        start = int(candidate["start_offset"])
        end = int(candidate["end_offset"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        candidate.get("qualified_by_strict_successor") is True
        or start < 0
        or end < start
        or end + 3 >= len(domain)
    ):
        return None
    direction = str(candidate.get("direction") or "").lower()
    if direction not in {"up", "down"}:
        return None
    opposite = "up" if direction == "down" else "down"
    candidate_rows = list(domain[start : end + 1])
    initial = list(domain[end : end + 3])
    if any(
        not _source_row_is_confirmed(row)
        for row in candidate_rows + initial[1:]
    ):
        return None
    try:
        same_direction_endpoints = [
            float(row["p2"])
            for row in candidate_rows
            if row_direction(row) == direction
        ]
        terminal_price = float(domain[end]["p2"])
        initial_indices = [int(row["idx"]) for row in initial]
        initial_directions = [row_direction(row) for row in initial]
    except (KeyError, TypeError, ValueError):
        return None
    terminal_is_extreme = bool(
        same_direction_endpoints
        and (
            terminal_price >= max(same_direction_endpoints)
            if direction == "up"
            else terminal_price <= min(same_direction_endpoints)
        )
    )
    if (
        not terminal_is_extreme
        or initial_directions != [direction, opposite, direction]
        or initial_indices
        != list(range(initial_indices[0], initial_indices[0] + 3))
    ):
        return None
    zd = max(row_low(row) for row in initial)
    zg = min(row_high(row) for row in initial)
    if zd > zg:
        return None

    member_rows = list(initial)
    member_dd = min(row_low(row) for row in member_rows)
    member_gg = max(row_high(row) for row in member_rows)
    extension_pairs: list[dict[str, Any]] = []
    scan = end + 3
    while len(member_rows) < 9 and scan + 1 < len(domain):
        pair = list(domain[scan : scan + 2])
        if any(not _source_row_is_confirmed(row) for row in pair):
            break
        try:
            if [row_direction(row) for row in pair] != [opposite, direction]:
                break
            pair_indices = [int(row["idx"]) for row in pair]
            if pair_indices != list(range(pair_indices[0], pair_indices[0] + 2)):
                break
            facts = fixed_core_pair_facts(
                pair[0],
                pair[1],
                zd=zd,
                zg=zg,
                member_dd=member_dd,
                member_gg=member_gg,
                walk_direction=opposite,
                allow_failed_breakout_return=True,
            )
        except (KeyError, TypeError, ValueError):
            return None
        if not facts["accepted"]:
            break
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
        member_rows.extend(pair)
        scan += 2
        if len(member_rows) >= 9:
            return None
    if len(member_rows) not in {3, 5, 7} or scan >= len(domain):
        return None
    leave = domain[scan]
    if not _source_row_is_confirmed(leave):
        return None
    try:
        member_indices = [int(row["idx"]) for row in member_rows]
        leave_idx = int(leave["idx"])
        if (
            member_indices
            != list(
                range(member_indices[0], member_indices[0] + len(member_indices))
            )
            or leave_idx != member_indices[-1] + 1
            or row_direction(leave) != opposite
        ):
            return None
        leave_passed = (
            float(leave["p2"]) > zg and row_high(leave) > zg
            if direction == "down"
            else float(leave["p2"]) < zd and row_low(leave) < zd
        )
    except (KeyError, TypeError, ValueError):
        return None
    if (
        not leave_passed
        or not _right_side_preserves_terminal_extreme(
            list(domain[end + 1 : scan + 1]),
            direction=direction,
            terminal_price=terminal_price,
        )
    ):
        return None
    return {
        "start": start,
        "end": end,
        "direction": direction,
        "opposite": opposite,
        "terminal_price": terminal_price,
        "zd": float(zd),
        "zg": float(zg),
        "member_rows": member_rows,
        "member_indices": member_indices,
        "member_count": len(member_rows),
        "member_dd": float(member_dd),
        "member_gg": float(member_gg),
        "extension_pairs": extension_pairs,
        "leave": leave,
        "leave_idx": leave_idx,
        "retrace_offset": scan + 1,
        "absorbed_direct_reverse_range": [member_indices[1], leave_idx],
    }


def _entry_tail_reference_state(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Build a fixed three-source reference from the legal candidate's tail.

    This is deliberately narrower than ``_cross_boundary_reference_state``.
    The candidate already owns all three reference sources; the reference is
    only a source-replayable observation of where the first opposite leave and
    strict retrace make that already-legal endpoint irreversible.
    """
    try:
        start = int(candidate["start_offset"])
        end = int(candidate["end_offset"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        candidate.get("qualified_by_strict_successor") is True
        or start < 0
        or end - start + 1 < 5
        or end + 2 >= len(domain)
    ):
        return None
    direction = str(candidate.get("direction") or "").lower()
    if direction not in {"up", "down"}:
        return None
    opposite = "up" if direction == "down" else "down"
    candidate_rows = list(domain[start : end + 1])
    member_rows = list(domain[end - 2 : end + 1])
    leave = domain[end + 1]
    retrace = domain[end + 2]
    read_rows = candidate_rows + [leave, retrace]
    if any(not _source_row_is_confirmed(row) for row in read_rows):
        return None
    try:
        indices = [int(row["idx"]) for row in member_rows + [leave, retrace]]
        if (
            indices != list(range(indices[0], indices[0] + 5))
            or [row_direction(row) for row in member_rows]
            != [direction, opposite, direction]
            or row_direction(leave) != opposite
            or row_direction(retrace) != direction
        ):
            return None
        terminal_price = float(domain[end]["p2"])
        start_price = float(domain[start]["p1"])
        candidate_prices = [
            float(row[key])
            for row in candidate_rows
            for key in ("p1", "p2")
        ]
        start_is_extreme = bool(
            candidate_prices
            and (
                start_price <= min(candidate_prices)
                if direction == "up"
                else start_price >= max(candidate_prices)
            )
        )
        same_direction_endpoints = [
            float(row["p2"])
            for row in candidate_rows
            if row_direction(row) == direction
        ]
        terminal_is_extreme = bool(
            same_direction_endpoints
            and (
                terminal_price >= max(same_direction_endpoints)
                if direction == "up"
                else terminal_price <= min(same_direction_endpoints)
            )
        )
        zd = max(row_low(row) for row in member_rows)
        zg = min(row_high(row) for row in member_rows)
        if zd > zg:
            return None
        leave_passed = (
            float(leave["p2"]) > zg and row_high(leave) > zg
            if direction == "down"
            else float(leave["p2"]) < zd and row_low(leave) < zd
        )
        strict_value = row_low(retrace) if direction == "down" else row_high(retrace)
        strict_boundary = zg if direction == "down" else zd
        retrace_passed = (
            strict_value > strict_boundary
            if direction == "down"
            else strict_value < strict_boundary
        )
    except (KeyError, TypeError, ValueError):
        return None
    if (
        not start_is_extreme
        or not terminal_is_extreme
        or not leave_passed
        or not retrace_passed
        or not _right_side_preserves_terminal_extreme(
            [leave, retrace],
            direction=direction,
            terminal_price=terminal_price,
        )
    ):
        return None
    return {
        "start": start,
        "end": end,
        "direction": direction,
        "start_price": start_price,
        "terminal_price": terminal_price,
        "member_rows": member_rows,
        "member_indices": indices[:3],
        "zd": float(zd),
        "zg": float(zg),
        "member_dd": min(row_low(row) for row in member_rows),
        "member_gg": max(row_high(row) for row in member_rows),
        "leave": leave,
        "leave_idx": indices[3],
        "retrace": retrace,
        "retrace_idx": indices[4],
        "strict_value": float(strict_value),
        "strict_boundary": float(strict_boundary),
    }


def entry_tail_reference_bsp_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Confirm a legal no-center entry at its first tail-reference 3B/3S."""
    state = _entry_tail_reference_state(domain, candidate)
    if state is None:
        return None
    member_rows = list(state["member_rows"])
    leave = state["leave"]
    retrace = state["retrace"]
    confirmation_idx = int(state["retrace_idx"])
    direction = str(state["direction"])
    return {
        "policy": "entry_tail_reference_first_strict_third_bsp_hard_boundary",
        "confirmation_channel": "entry_tail_reference_third_bsp",
        "hard_cut_kind": "reached_legal_entry_tail_reference",
        "reference_alignment": "candidate_tail",
        "completed_candidate_range": [
            int(domain[int(state["start"])]["idx"]),
            int(domain[int(state["end"])]["idx"]),
        ],
        "completed_candidate_terminal_is_directional_extreme": True,
        "completed_candidate_start_is_directional_extreme": True,
        "right_side_did_not_break_candidate_terminal_extreme": True,
        "source_atoms_all_confirmed": True,
        "terminal_only_non_recursive": False,
        "eligible_for_rooted_completion": False,
        "reference_is_formal_center": False,
        "reference_must_not_enter_center_membership": True,
        "reference_source_indices": list(state["member_indices"]),
        "reference_root_l0_segment_indices": [
            value for row in member_rows for value in _roots(row)
        ],
        "reference_left_owned_indices": list(state["member_indices"]),
        "reference_right_owned_indices": [],
        "reference_member_count": 3,
        "reference_extension_pairs": [],
        "reference_zd": float(state["zd"]),
        "reference_zg": float(state["zg"]),
        "reference_member_dd": float(state["member_dd"]),
        "reference_member_gg": float(state["member_gg"]),
        "leave_seg_idx": int(state["leave_idx"]),
        "leave_root_l0_segment_indices": _roots(leave),
        "confirm_seg_idx": confirmation_idx,
        "confirm_root_l0_segment_indices": _roots(retrace),
        "confirm_source_t2": str(retrace["t2"]),
        "third_bsp_type": "third_buy" if direction == "down" else "third_sell",
        "strict_boundary_test": (
            "retrace_low_strictly_above_zg"
            if direction == "down"
            else "retrace_high_strictly_below_zd"
        ),
        "strict_observed_value": float(state["strict_value"]),
        "strict_boundary_value": float(state["strict_boundary"]),
        "strict_margin": abs(
            float(state["strict_value"]) - float(state["strict_boundary"])
        ),
        "absorbed_direct_reverse_range": [
            int(state["leave_idx"]),
            int(state["leave_idx"]),
        ],
        "confirmation_effective_seg_idx": confirmation_idx,
        "boundary_decision_asof_seg_idx": confirmation_idx,
        "evidence_confirmation_asof_seg_idx": confirmation_idx,
    }


def cross_boundary_reference_leave_reservation(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Reserve the overlapping reverse while a 3/5/7 reference role is open."""
    state = _cross_boundary_reference_state(domain, candidate)
    if state is None:
        return None
    reservation = {
        "reference_source_indices": list(state["member_indices"]),
        "reference_member_count": int(state["member_count"]),
        "reference_extension_pairs": list(state["extension_pairs"]),
        "reference_zd": float(state["zd"]),
        "reference_zg": float(state["zg"]),
        "leave_seg_idx": int(state["leave_idx"]),
        "absorbed_direct_reverse_range": list(
            state["absorbed_direct_reverse_range"]
        ),
        "reference_is_formal_center": False,
    }
    release = cross_boundary_reference_failed_retrace_release(
        domain,
        candidate,
        state=state,
    )
    return None if release is not None else reservation


def cross_boundary_reference_failed_retrace_release(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    state: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Release, but do not confirm, after the first confirmed failed test."""
    state = state or _cross_boundary_reference_state(domain, candidate)
    if state is None:
        return None
    retrace_offset = int(state["retrace_offset"])
    if retrace_offset >= len(domain):
        return None
    retrace = domain[retrace_offset]
    if not _source_row_is_confirmed(retrace):
        return None
    try:
        if row_direction(retrace) != state["direction"]:
            return None
        strict_passed = (
            row_low(retrace) > float(state["zg"])
            if state["direction"] == "down"
            else row_high(retrace) < float(state["zd"])
        )
        if strict_passed:
            return None
        retrace_idx = int(retrace["idx"])
    except (KeyError, TypeError, ValueError):
        return None
    return {
        "policy": "cross_boundary_reference_failed_retrace_releases_reservation",
        "failed_test": (
            "retrace_low_not_strictly_above_zg"
            if state["direction"] == "down"
            else "retrace_high_not_strictly_below_zd"
        ),
        "failed_retrace_seg_idx": retrace_idx,
        "reference_member_count": int(state["member_count"]),
        "absorbed_direct_reverse_range": list(
            state["absorbed_direct_reverse_range"]
        ),
        "reference_is_formal_center": False,
        "touch_or_return_is_not_completion_signal": True,
        "boundary_decision_asof_seg_idx": retrace_idx,
        "evidence_confirmation_asof_seg_idx": retrace_idx,
    }


def cross_boundary_reference_bsp_completion_witness(
    domain: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    confirmation_upper_bound: int | None = None,
) -> dict[str, Any] | None:
    """Confirm at the first strict retrace after a 3/5/7-member reference."""
    state = _cross_boundary_reference_state(domain, candidate)
    if state is None:
        return None
    retrace_offset = int(state["retrace_offset"])
    if retrace_offset >= len(domain):
        return None
    retrace = domain[retrace_offset]
    if not _source_row_is_confirmed(retrace):
        return None
    try:
        if row_direction(retrace) != state["direction"]:
            return None
        strict_value = (
            row_low(retrace)
            if state["direction"] == "down"
            else row_high(retrace)
        )
        strict_boundary = (
            float(state["zg"])
            if state["direction"] == "down"
            else float(state["zd"])
        )
        retrace_passed = (
            strict_value > strict_boundary
            if state["direction"] == "down"
            else strict_value < strict_boundary
        )
        confirmation_idx = int(retrace["idx"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        not retrace_passed
        or not _right_side_preserves_terminal_extreme(
            list(domain[int(state["end"]) + 1 : retrace_offset + 1]),
            direction=str(state["direction"]),
            terminal_price=float(state["terminal_price"]),
        )
        or (
            confirmation_upper_bound is not None
            and confirmation_idx >= int(confirmation_upper_bound)
        )
    ):
        return None
    member_rows = list(state["member_rows"])
    leave = state["leave"]
    return {
        "policy": "cross_boundary_reference_first_strict_third_bsp",
        "confirmation_channel": "cross_boundary_reference_third_bsp",
        "completed_candidate_range": [
            int(domain[int(state["start"])]["idx"]),
            int(state["member_indices"][0]),
        ],
        "completed_candidate_terminal_is_directional_extreme": True,
        "right_side_did_not_break_candidate_terminal_extreme": True,
        "source_atoms_all_confirmed": True,
        "terminal_only_non_recursive": False,
        "eligible_for_rooted_completion": False,
        "reference_is_formal_center": False,
        "reference_must_not_enter_center_membership": True,
        "reference_source_indices": list(state["member_indices"]),
        "reference_root_l0_segment_indices": [
            value for row in member_rows for value in _roots(row)
        ],
        "reference_left_owned_indices": [int(state["member_indices"][0])],
        "reference_right_owned_indices": [
            int(value) for value in state["member_indices"][1:]
        ],
        "reference_member_count": int(state["member_count"]),
        "reference_extension_pairs": list(state["extension_pairs"]),
        "reference_zd": float(state["zd"]),
        "reference_zg": float(state["zg"]),
        "reference_member_dd": float(state["member_dd"]),
        "reference_member_gg": float(state["member_gg"]),
        "leave_seg_idx": int(state["leave_idx"]),
        "leave_root_l0_segment_indices": _roots(leave),
        "confirm_seg_idx": confirmation_idx,
        "confirm_root_l0_segment_indices": _roots(retrace),
        "confirm_source_t2": str(retrace["t2"]),
        "third_bsp_type": (
            "third_buy" if state["direction"] == "down" else "third_sell"
        ),
        "strict_boundary_test": (
            "retrace_low_strictly_above_zg"
            if state["direction"] == "down"
            else "retrace_high_strictly_below_zd"
        ),
        "strict_observed_value": float(strict_value),
        "strict_boundary_value": float(strict_boundary),
        "strict_margin": abs(float(strict_value) - float(strict_boundary)),
        "absorbed_direct_reverse_range": list(
            state["absorbed_direct_reverse_range"]
        ),
        "confirmation_effective_seg_idx": confirmation_idx,
        "boundary_decision_asof_seg_idx": confirmation_idx,
        "evidence_confirmation_asof_seg_idx": confirmation_idx,
    }
