"""Independent causal 3B/3S observation.

Use the fixed center and its adjacent departure from a causal role proof.
An independent forming proof can supply these roles before L1 completes.
Check the entire visible return against the boundary and bind its current
directional endpoint separately for local timing.
"""

import math

from .predictive_window_evidence import (
    _bar_close_text,
    _canonical_digest,
    _current_fractal,
    _time,
)
from ..first_class import _contiguous_legs
from .l0_internal import (
    _SourceError,
    _direction,
    _rebase_stroke,
    _roots,
    _same_geometry,
    _same_price,
)
from .third_class_forming_context import (
    FIXED_CENTER_DEPARTURE_MODE,
    FORMING_MEMBERS_MODE,
    _supported_declared_range,
    build_closed_bar_binding,
    extract_independent_third_context,
)

def _blocked(reason, evidence_category, **facts):
    evaluation = {
        "stage": "third_class",
        "status": "BLOCKED",
        "reasons": [reason],
        "evidence_category": evidence_category,
    }
    evaluation.update(facts)
    return {"evaluation": evaluation}


def _geometry_contiguous(left, right):
    try:
        return (
            _time(left["t2"]) == _time(right["t1"])
            and _same_price(left["p2"], right["p1"])
        )
    except (KeyError, TypeError, ValueError):
        return False


def _terminal_with_rebased_fractals(terminal_source, offset):
    """Translate terminal-local fractal bar coordinates to the closed prefix."""
    result = dict(terminal_source)
    fractals = []
    for raw in terminal_source.get("fractals") or []:
        item = dict(raw)
        for role in ("left", "middle", "right"):
            if not isinstance(raw.get(role), dict):
                continue
            member = dict(raw[role])
            for key in ("raw_begin_bar_idx", "raw_end_bar_idx"):
                if member.get(key) is not None:
                    try:
                        member[key] = int(member[key]) + offset
                    except (TypeError, ValueError):
                        pass
            item[role] = member
        if item.get("formed_at_bar_idx") is not None:
            try:
                item["formed_at_bar_idx"] = int(item["formed_at_bar_idx"]) + offset
            except (TypeError, ValueError):
                pass
        fractals.append(item)
    result["fractals"] = fractals
    return result


def _current_return_source_endpoint(source, return_direction):
    """Return the endpoint at the active edge of the alternating source tail."""
    if not source:
        return None
    if _direction(source[-1]) == return_direction:
        return source[-1]
    if len(source) >= 2 and _direction(source[-2]) == return_direction:
        return source[-2]
    return None


def _bind_return_timing_endpoint(
    *,
    terminal_source,
    closed_bars,
    bar_positions,
    return_direction,
    return_origin_time,
    endpoint_time,
    endpoint_price,
    market_cutoff,
    base_level,
):
    """Bind timing to the active source endpoint, without older-pen fallback.

    The full visible return range is checked separately against the fixed
    center boundary.  An unconfirmed virtual pen can locate the current
    observation endpoint, but cannot grant a timing fractal.
    """
    candidates = []
    for raw in terminal_source.get("strokes") or []:
        try:
            eligible = (
                _direction(raw) == return_direction
                and _time(raw["t1"]) >= _time(return_origin_time)
                and _time(raw["t2"]) == _time(endpoint_time)
                and _same_price(raw["p2"], endpoint_price)
            )
        except (KeyError, TypeError, ValueError):
            eligible = False
        if not eligible:
            continue
        candidates.append(raw)
    if not candidates:
        return None, {
            "valid": False,
            "reason": "forming_return_current_endpoint_missing",
        }, None
    if len(candidates) != 1:
        return None, {
            "valid": False,
            "reason": "forming_return_current_endpoint_not_unique",
        }, None
    raw = candidates[0]
    try:
        offset = bar_positions[_time(raw["t1"])] - int(raw["begin_bar_idx"])
        if offset < 0:
            raise _SourceError("native_terminal_bar_index_offset_invalid")
        native = _rebase_stroke(raw, offset=offset, rows=closed_bars)
    except (KeyError, TypeError, ValueError, _SourceError):
        return None, {
            "valid": False,
            "reason": "forming_return_current_endpoint_binding_invalid",
        }, None
    physical = closed_bars[
        int(native["begin_bar_idx"]) : int(native["end_bar_idx"]) + 1
    ]
    if _supported_declared_range(native, physical, required=False) is None:
        return None, {
            "valid": False,
            "reason": "forming_return_current_endpoint_range_invalid",
        }, None
    state = (native.get("is_sure"), native.get("is_virtual"))
    if state == (False, True):
        return native, {
            "valid": False,
            "reason": "forming_return_current_endpoint_unconfirmed",
        }, offset
    if state != (True, False):
        return native, {
            "valid": False,
            "reason": "forming_return_current_endpoint_state_invalid",
        }, offset
    fractal = _current_fractal(
        native=native,
        terminal_source=_terminal_with_rebased_fractals(terminal_source, offset),
        closed_klines=closed_bars,
        market_cutoff=market_cutoff,
        base_level=base_level,
    )
    return native, fractal, offset


def _same_level_row_fact(row):
    if not isinstance(row, dict):
        return None
    try:
        roots = _roots(row)
        return {
            "idx": int(row["idx"]),
            "direction": _direction(row),
            "t1": str(row["t1"]),
            "t2": str(row["t2"]),
            "p1": float(row["p1"]),
            "p2": float(row["p2"]),
            "is_sure": row.get("is_sure"),
            "root_range": [roots[0], roots[-1]] if roots else None,
            "root_count": len(roots),
            "root_digest": _canonical_digest("thirdroots", roots) if roots else None,
        }
    except (KeyError, TypeError, ValueError):
        return None


def _same_level_chain_audit(centers, by, known):
    """Select a unique current center/departure without inventing an L1 row."""
    try:
        known_indices = [int(row["idx"]) for row in known]
    except (KeyError, TypeError, ValueError):
        known_indices = []
    known_last = known_indices[-1] if known_indices else None
    source_order_valid = bool(
        known_indices
        and known_indices == list(range(known_indices[0], known_indices[-1] + 1))
        and len(known_indices) == len(set(known_indices))
    )
    facts = []
    current = []
    for center in centers:
        try:
            members = [int(value) for value in center["segment_indices"]]
            core = [int(value) for value in center["core_segment_indices"]]
            end = int(center["end_seg_idx"])
            leave_idx = end + 1
            return_idx = end + 2
        except (KeyError, TypeError, ValueError):
            facts.append({"state": "invalid_same_level_center_source"})
            continue
        member_rows = [by.get(value) for value in members]
        leave = by.get(leave_idx)
        first_return = by.get(return_idx)
        member_source_valid = bool(
            source_order_valid
            and len(core) == 3
            and members
            and members == list(range(members[0], members[-1] + 1))
            and end == members[-1]
            and all(row is not None and row.get("is_sure") is True for row in member_rows)
            and all(
                _contiguous_legs(left, right)
                for left, right in zip(member_rows, member_rows[1:])
            )
        )
        leave_role_valid = center.get("leave_seg_idx") == leave_idx
        leave_source_valid = bool(
            leave is not None
            and leave.get("is_sure") is True
            and member_rows
            and member_rows[-1] is not None
            and _contiguous_legs(member_rows[-1], leave)
        )
        return_completed = bool(
            first_return is not None
            and first_return.get("is_sure") is True
            and known_last is not None
            and known_last >= return_idx
        )
        is_current = bool(
            member_source_valid
            and leave_role_valid
            and leave_source_valid
            and known_last == leave_idx
            and not return_completed
        )
        missing = []
        if not member_source_valid:
            missing.append("legal_confirmed_same_level_center")
        if not leave_role_valid:
            missing.append("declared_first_departure_role")
        if not leave_source_valid:
            missing.append("confirmed_contiguous_same_level_departure")
        if return_completed:
            missing.append("first_return_still_forming")
        elif known_last != leave_idx:
            missing.append("departure_is_current_same_level_tail")
        state = (
            "current_confirmed_departure"
            if is_current
            else "completed_first_return"
            if return_completed
            else "same_level_prerequisite_missing"
        )
        fact = {
            "center_member_indices": members,
            "center_core_indices": core,
            "center_boundary": [center.get("zd"), center.get("zg")],
            "center_source_rows": [
                value for value in (_same_level_row_fact(row) for row in member_rows) if value
            ],
            "declared_leave_seg_idx": center.get("leave_seg_idx"),
            "expected_departure_seg_idx": leave_idx,
            "departure_source": _same_level_row_fact(leave),
            "expected_first_return_seg_idx": return_idx,
            "completed_first_return_source": _same_level_row_fact(first_return),
            "known_last_seg_idx": known_last,
            "state": state,
            "missing_requirements": missing,
        }
        facts.append(fact)
        if is_current:
            current.append((center, fact))
    audit = {
        "mode": "confirmed_same_level_sources_only",
        "known_same_level_indices": known_indices,
        "known_source_order_valid": source_order_valid,
        "candidate_chains": facts,
        "forming_center_promotion_allowed": False,
    }
    if len(current) == 1:
        return current[0][0], audit, None
    if len(current) > 1:
        return None, audit, _blocked(
            "third_same_level_chain_ambiguous",
            "hard_rule_violation",
            same_level_chain_audit=audit,
        )
    latest = max(
        (fact for fact in facts if fact.get("center_member_indices")),
        key=lambda fact: fact["center_member_indices"][-1],
        default=None,
    )
    if latest and latest["state"] == "completed_first_return":
        reason = "first_return_already_completed"
        category = "legal_but_completed_not_current_prediction"
    else:
        reason = "confirmed_departure_not_current_tail"
        category = "causal_evidence_missing"
    result = _blocked(reason, category, same_level_chain_audit=audit)
    if latest:
        result["evaluation"].update(
            center_end_seg_idx=latest["center_member_indices"][-1],
            departure_seg_idx=latest["expected_departure_seg_idx"],
            first_return_seg_idx=latest["expected_first_return_seg_idx"],
            known_last_seg_idx=latest["known_last_seg_idx"],
        )
    return None, audit, result


def _visible_lower_tail_audit(lower_rows, known, last):
    """Report real lower rows after L1 without promoting them into an L1 chain."""
    try:
        last_time = _time(last["time"])
        upper_roots = _roots(known[-1])
        root_after = upper_roots[-1] + 1
    except (KeyError, TypeError, ValueError, IndexError):
        return {
            "status": "unavailable",
            "reason": "same_level_tail_root_unavailable",
            "same_level_projection_inferred": False,
        }
    selected = []
    expected = root_after
    reasons = []
    for row in lower_rows or []:
        roots = _roots(row)
        if not roots or roots[-1] < root_after:
            continue
        if roots[0] != expected or roots != list(range(roots[0], roots[-1] + 1)):
            reasons.append("lower_tail_roots_not_contiguous_exact_once")
            break
        try:
            if _time(row["t2"]) > last_time:
                reasons.append("lower_tail_source_after_cutoff")
                break
        except (KeyError, TypeError, ValueError):
            reasons.append("lower_tail_time_invalid")
            break
        previous = selected[-1] if selected else known[-1]
        if not _contiguous_legs(previous, row):
            reasons.append("lower_tail_geometry_disconnected")
            break
        selected.append(row)
        expected = roots[-1] + 1
    facts = [
        value for value in (_same_level_row_fact(row) for row in selected) if value
    ]
    return {
        "status": "verified" if selected and not reasons else "unavailable",
        "reason": reasons[0] if reasons else "",
        "expected_first_root": root_after,
        "visible_lower_source_count": len(facts),
        "visible_lower_source_indices": [value["idx"] for value in facts],
        "visible_lower_root_range": (
            [facts[0]["root_range"][0], facts[-1]["root_range"][-1]]
            if facts and facts[0]["root_range"] and facts[-1]["root_range"]
            else None
        ),
        "visible_lower_confirmed": [value["is_sure"] for value in facts],
        "first_visible_lower_source": facts[0] if facts else None,
        "last_visible_lower_source": facts[-1] if facts else None,
        "visible_lower_source_digest": (
            _canonical_digest("thirdloweraudit", facts) if facts else None
        ),
        "same_level_projection_inferred": False,
    }


def _lower_projection_audit(lower_report, known, lower_rows, formal_projections):
    """Read the actual recursive projection and bind report-local indices to physical roots."""
    if not isinstance(lower_report, dict) or not known or not _roots(known[-1]):
        return {
            "status": "unavailable",
            "reason": "lower_projection_inputs_unavailable",
            "same_level_projection_inferred": False,
        }
    anchor_roots = _roots(known[-1])
    last_root = anchor_roots[-1]
    physical = {}
    for row in lower_rows or ():
        roots = tuple(_roots(row))
        if roots:
            # A repeated set of roots cannot select a unique physical record.
            physical[roots] = None if roots in physical else row

    local_rows = {}
    for row in lower_report.get("segments") or ():
        idx = int(row["idx"])
        match = physical.get(tuple(_roots(row)))
        bound = bool(match and _same_geometry(row, match)
                     and row.get("is_sure") is match.get("is_sure"))
        local_rows[idx] = row if idx not in local_rows and bound else None

    def source_chain(indices):
        members = [local_rows.get(int(i)) for i in indices]
        if not members or any(row is None for row in members):
            return [], [], False
        roots = [root for row in members for root in _roots(row)]
        exact = bool(
            roots and roots == list(range(roots[0], roots[-1] + 1))
            and all(_contiguous_legs(a, b) for a, b in zip(members, members[1:]))
        )
        return members, roots, exact

    projected = []
    unbound = []
    for row in formal_projections or ():
        roots = _roots(row)
        if roots and roots[-1] < anchor_roots[0]:
            continue
        members, bound_roots, exact = source_chain(row.get("source_level_local_indices") or ())
        if not (exact and roots == bound_roots and row.get("is_sure") is True
                and row.get("confirmation_status") == "confirmed"
                and all(m.get("is_sure") is True for m in members)):
            unbound.append(row.get("idx"))
            continue
        projected.append(row)

    anchors = [row for row in projected if _roots(row) == anchor_roots
               and _same_geometry(row, known[-1])]
    after = [_same_level_row_fact(row) for row in projected if _roots(row)[-1] > last_root]
    units = []
    unmapped = []
    for unit in lower_report.get("final_units") or ():
        indices = unit.get("segment_indices") or ()
        members, roots, exact = source_chain(indices)
        if not exact:
            unmapped.append(unit.get("final_unit_id"))
            continue
        if roots[-1] <= last_root:
            continue
        violations = list(unit.get("hard_structure_violations") or ())
        complete = (unit.get("unit_type") == "walk" and unit.get("completion_state") == "complete"
                    and unit.get("is_sure") is True and not violations
                    and all(row.get("is_sure") is True for row in members))
        units.append({
            "final_unit_id": unit.get("final_unit_id"),
            "unit_type": unit.get("unit_type"),
            "completion_state": unit.get("completion_state"),
            "is_sure": unit.get("is_sure"),
            "segment_range": [indices[0], indices[-1]],
            "source_root_range": [roots[0], roots[-1]],
            "source_count": len(members),
            "source_roots_exact": exact,
            "source_geometry_valid": True,
            "source_confirmation": [m.get("is_sure") for m in members],
            "hard_structure_violations": violations,
            "complete_lower_parent_only": complete,
        })

    reason = ""
    if formal_projections is None:
        reason = "formal_next_segments_unavailable"
    elif len(anchors) != 1 or unbound:
        reason = "formal_projection_source_binding_incomplete"
    elif after:
        reason = "upper_scope_does_not_end_at_formal_projection_tail"
    return {
        "status": "unavailable" if reason else "verified",
        "reason": reason,
        "projection_source": "analysis_report.L0.formal_next_segments",
        "last_confirmed_same_level_root": last_root,
        "confirmed_l1_anchor_matches": len(anchors),
        "authority_confirmed_same_level_sources_after_tail": after,
        "authority_confirmed_same_level_source_count_after_tail": len(after),
        "unbound_projection_indices": unbound,
        "unmapped_lower_final_unit_ids": unmapped,
        "lower_parent_units_after_same_level_tail": units,
        "authoritative_same_level_sources_added": 0,
        "same_level_chain_gap": reason or "no_authority_confirmed_same_level_source_after_tail",
        "same_level_projection_inferred": False,
    }


def build_third_watch(
    *,
    centers,
    by,
    known,
    leg,
    fractal,
    symbol,
    base_level,
    market_cutoff,
    closed_bar_seq,
    source_revision,
    last,
    histogram,
    period_seconds,
    independent_context=None,
):
    if not centers:
        return _blocked(
            "no_legal_observation_center",
            "causal_evidence_missing",
        )
    center = centers[-1]
    end = int(center["end_seg_idx"])
    leave = by.get(end + 1)
    context_proof = (
        dict(independent_context)
        if isinstance(independent_context, dict)
        and independent_context.get("mode") in {FORMING_MEMBERS_MODE, FIXED_CENTER_DEPARTURE_MODE}
        and (independent_context.get("rights") or {}).get("observation_only") is True
        and (independent_context.get("rights") or {}).get("formal_eligible") is False
        and (independent_context.get("rights") or {}).get("projection_eligible") is False
        else None
    )
    known_last = (
        int(context_proof["departure_idx"])
        if context_proof is not None
        else int(known[-1]["idx"]) if known else None
    )
    completed_return = by.get(end + 2)
    if (
        completed_return
        and completed_return.get("is_sure") is True
        and known_last is not None
        and known_last >= end + 2
    ):
        return _blocked(
            "first_return_already_completed",
            "legal_but_completed_not_current_prediction",
            center_end_seg_idx=end,
            departure_seg_idx=end + 1,
            first_return_seg_idx=end + 2,
        )
    # Only first departure followed immediately by first forming reverse leg.
    if (
        not leave
        or leg.get("is_sure") is not False
        or known_last != end + 1
        or int(leg["idx"]) != end + 2
        or (
            leave.get("is_sure") is not True
            and not (
                context_proof is not None
                and leave.get("observation_role_completed") is False
                and leave.get("source_role")
                == "independent_shadow_forming_departure"
                and leave.get("formal_eligible") is False
                and leave.get("projection_eligible") is False
            )
        )
        or int(center.get("leave_seg_idx") or -1) != end + 1
    ):
        return _blocked(
            "first_departure_or_adjacent_return_missing",
            "causal_evidence_missing",
            center_end_seg_idx=end,
            expected_departure_seg_idx=end + 1,
            expected_first_return_seg_idx=end + 2,
            known_last_seg_idx=known_last,
        )
    return_contiguous = (
        _geometry_contiguous
        if leg.get("source_role") == "adjacent_native_pen_suffix"
        else _contiguous_legs
    )
    if not _contiguous_legs(by[end], leave) or not return_contiguous(leave, leg):
        return _blocked(
            "third_source_disconnected",
            "hard_rule_violation",
        )
    ld, rd = _direction(leave), _direction(leg)
    zd, zg = float(center["zd"]), float(center["zg"])
    if ld == "down" and rd == "up" and float(leave["p2"]) < zd:
        side, code, boundary, valid = "sell", "3S", zd, float(leg["high"]) < zd
        origin_valid = float(leg["low"]) >= float(leave["p2"])
    elif ld == "up" and rd == "down" and float(leave["p2"]) > zg:
        side, code, boundary, valid = "buy", "3B", zg, float(leg["low"]) > zg
        origin_valid = float(leg["high"]) <= float(leave["p2"])
    else:
        return _blocked(
            "third_departure_or_direction_invalid",
            "hard_rule_violation",
            departure_direction=ld,
            return_direction=rd,
        )
    identity = {
        "symbol": symbol.upper(),
        "base_level": base_level,
        "code": code,
        "core": [[by[i][k] for k in ("t1", "t2", "p1", "p2")] for i in center["core_segment_indices"]],
        "zd": zd,
        "zg": zg,
        "departure": [leave[k] for k in ("t1", "t2", "p1", "p2")],
        "return_origin": [leg["t1"], leg["p1"]],
    }
    oid = _canonical_digest("thirdwatch", identity)
    qualified = valid and origin_valid
    reasons = []
    if not origin_valid:
        reasons.append("return_broke_departure_origin")
    if not valid:
        reasons.append("return_touched_or_crossed_fixed_boundary")
    evidence_category = (
        "legal_forming_unfinished" if qualified else "hard_rule_violation"
    )
    obs = {
        "opportunity_id": oid,
        "bsp_code": code,
        "side": side,
        "structure_level": "L1",
        "operation_level": "L1",
        "source_revision": source_revision,
        "closed_bar_seq": int(closed_bar_seq),
        "closed_bar_close_time": market_cutoff,
        "closed_bar_open_time": last["time"],
        "period_seconds": period_seconds,
        "histogram": histogram,
        "close": float(last["close"]),
        "current_extreme_time": leg["t2"],
        "current_extreme_price": leg["p2"],
        "fractal_valid": fractal.get("valid") is True,
        "fractal": fractal,
        "boundary": boundary,
        "return_low": leg["low"],
        "return_high": leg["high"],
        "structure_ok": origin_valid,
        "price_position_ok": valid,
        "return_structure_completed": False,
        "return_source_completion_state": "forming",
        "evidence_category": evidence_category,
        "first_leave_first_return_only": True,
        "identity": identity,
        "execution_allowed": False,
    }
    if context_proof is not None:
        obs["independent_forming_context"] = context_proof
        obs["formal_eligible"] = False
        obs["projection_eligible"] = False
    result = {
        "evaluation": {
            "stage": "third_class",
            "status": "ADMITTED" if qualified else "BLOCKED",
            "opportunity_id": oid,
            "reasons": reasons,
            "evidence_category": evidence_category,
            "boundary": boundary,
            "return_low": leg["low"],
            "return_high": leg["high"],
            "strict_boundary": True,
            "return_structure_completed": False,
            "departure_origin": float(leave["p2"]),
            "origin_preserved": origin_valid,
        },
        "observation": obs,
    }
    if context_proof is not None:
        result["evaluation"]["independent_forming_context"] = context_proof
    return result


def timing_endpoint_intact(closed_bars, endpoint_index, endpoint_price, *, side):
    """Test only candles after the endpoint, up to the supplied closed prefix."""
    if endpoint_index is None or not 0 <= endpoint_index < len(closed_bars):
        return False
    field = "high" if side == "sell" else "low"
    price = float(endpoint_price)
    if not _same_price(closed_bars[endpoint_index][field], price):
        return False
    after = range(endpoint_index + 1, len(closed_bars))
    if side == "sell":
        return all(float(closed_bars[i][field]) <= price for i in after)
    return side == "buy" and all(float(closed_bars[i][field]) >= price for i in after)


def build_third_watch_from_source(
    *,
    centers,
    by,
    known,
    lower_rows,
    closed_bars,
    symbol,
    base_level,
    market_cutoff,
    closed_bar_seq,
    source_revision,
    last,
    histogram,
    period_seconds,
    terminal_source=None,
    fractal=None,
    lower_report=None,
    formal_projections=None,
):
    """Build the first forming L1 return from its entire visible L0 suffix.

    This is extraction only.  It does not classify or complete an L1 segment.
    The source must start immediately after the evidenced departure, remain
    geometrically continuous, preserve every root once, and carry explicit
    confirmation state.  Completion is deliberately not required.
    """
    projection = _lower_projection_audit(lower_report, known, lower_rows, formal_projections)
    if formal_projections is not None and projection["status"] != "verified":
        return _blocked(
            projection["reason"], "causal_evidence_missing",
            lower_projection_audit=projection,
        )
    closed_binding = build_closed_bar_binding(
        closed_bars=closed_bars,
        last=last,
        base_level=base_level,
        market_cutoff=market_cutoff,
    )

    center = None
    chain_audit = {}
    chain_block = None
    if centers:
        center, chain_audit, chain_block = _same_level_chain_audit(
            centers, by, known
        )
    fixed_center_at_tail = (
        chain_block is not None
        and chain_block["evaluation"]["reasons"] == ["confirmed_departure_not_current_tail"]
        and any(
            fact.get("center_member_indices")
            and fact["center_member_indices"][-1] == fact["known_last_seg_idx"]
            and "legal_confirmed_same_level_center" not in fact["missing_requirements"]
            and fact["departure_source"] is None
            and fact["completed_first_return_source"] is None
            for fact in chain_audit["candidate_chains"]
        )
    )
    independent = extract_independent_third_context(
        known=known,
        lower_rows=lower_rows,
        lower_report=lower_report,
        projection=projection,
        symbol=symbol,
        closed_bars=closed_bars,
        closed_binding=closed_binding,
        verified_centers=centers if fixed_center_at_tail else (),
    )
    independent_context = None
    if independent.get("status") == "ADMITTED":
        center = independent["center"]
        by = independent["by"]
        known = independent["known"]
        independent_context = independent["proof"]
        chain_audit = {
            "mode": "independent_forming_context",
            "formal_same_level_block": (
                chain_block["evaluation"] if chain_block is not None else None
            ),
            "proof": independent_context,
        }
    elif chain_block is not None or center is None:
        result = chain_block or _blocked(
            "no_legal_observation_center", "causal_evidence_missing"
        )
        if (independent.get("proof_mode") == FIXED_CENTER_DEPARTURE_MODE
            and independent.get("evidence_category") == "hard_rule_violation"
            and result["evaluation"]["evidence_category"] == "causal_evidence_missing"):
            result["evaluation"].update(
                evidence_category="hard_rule_violation", reasons=[independent["reason"]]
            )
        result["evaluation"]["visible_lower_tail_audit"] = (
            _visible_lower_tail_audit(lower_rows, known, last)
        )
        result["evaluation"]["lower_projection_audit"] = projection
        result["evaluation"]["independent_forming_context"] = independent
        return result
    else:
        formal_end = int(center["end_seg_idx"])
        formal_return = by.get(formal_end + 2)
        if (
            independent.get("center_evidence")
            and formal_return
            and formal_return.get("is_sure") is True
        ):
            result = _blocked(
                independent["reason"],
                independent.get("evidence_category") or "causal_evidence_missing",
            )
            result["evaluation"]["independent_forming_context"] = independent
            result["evaluation"]["lower_projection_audit"] = projection
            return result
        chain_audit = dict(chain_audit)
        chain_audit["independent_forming_context"] = independent
    end = int(center["end_seg_idx"])
    leave = by.get(end + 1)
    leave_roots = _roots(leave)
    if not leave_roots or leave_roots != list(range(leave_roots[0], leave_roots[-1] + 1)):
        return _blocked(
            "departure_roots_not_exact",
            "hard_rule_violation",
        )
    return_direction = "down" if _direction(leave) == "up" else "up"
    if closed_binding.get("status") != "verified":
        return _blocked(
            "forming_return_closed_prefix_binding_invalid",
            "causal_evidence_missing",
            closed_prefix_reason=closed_binding.get("reason"),
        )
    if terminal_source is None or (
        int(terminal_source.get("schema_version", 0)) != 1
        or terminal_source.get("as_of_close_time") is None
        or terminal_source.get("as_of_bar_time") is None
        or _time(terminal_source.get("as_of_close_time")) != _time(market_cutoff)
        or _time(terminal_source.get("as_of_bar_time")) != _time(last["time"])
    ):
        return _blocked(
            "forming_return_terminal_clock_invalid",
            "causal_evidence_missing",
        )
    bar_positions = closed_binding["_bar_positions"]

    def bind_l0_atom(row):
        try:
            begin = bar_positions[_time(row["t1"])]
            finish = bar_positions[_time(row["t2"])]
            direction = _direction(row)
            begin_key, finish_key = (
                ("high", "low") if direction == "down" else ("low", "high")
            )
            if (
                direction not in {"up", "down"}
                or begin >= finish
                or not _same_price(row["p1"], closed_bars[begin][begin_key])
                or not _same_price(row["p2"], closed_bars[finish][finish_key])
            ):
                raise ValueError
            physical = closed_bars[begin : finish + 1]
            if _supported_declared_range(row, physical, required=True) is None:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return None
        return dict(row)
    rows = list(lower_rows or [])
    anchor_positions = [
        position
        for position, row in enumerate(rows)
        if leave_roots[-1] in _roots(row)
    ]
    if len(anchor_positions) != 1:
        return _blocked(
            "departure_lower_anchor_not_unique",
            "causal_evidence_missing",
            departure_last_root=leave_roots[-1],
        )
    anchor_position = anchor_positions[0]
    anchor = rows[anchor_position]
    if bind_l0_atom(anchor) is None or (
        _time(anchor.get("t2")) != _time(leave["t2"])
        or not _same_price(anchor.get("p2"), leave["p2"])
    ):
        return _blocked(
            "departure_lower_anchor_geometry_mismatch",
            "hard_rule_violation",
        )
    try:
        anchor_roots = _roots(anchor)
        anchor_locals = [
            int(value) for value in anchor.get("source_level_local_indices") or []
        ]
        anchor_cursor = int(anchor["idx"])
    except (KeyError, TypeError, ValueError):
        anchor_roots, anchor_locals, anchor_cursor = [], [], None
    if (
        len(anchor_roots) != 1
        or anchor_roots[0] != leave_roots[-1]
        or len(anchor_locals) != 1
        or str(anchor.get("source_level") or "") not in {"L0", "L0_input"}
    ):
        return _blocked(
            "departure_lower_anchor_coordinates_invalid",
            "hard_rule_violation",
        )
    source_coordinate_binding = {
        "anchor": {
            "cursor": anchor_cursor,
            "local": anchor_locals[0],
            "root": anchor_roots[0],
        },
        "cursor_range": None,
        "local_range": None,
        "root_range": None,
        "cursor_to_local_offset": anchor_locals[0] - anchor_cursor,
        "local_to_root_offset": anchor_roots[0] - anchor_locals[0],
    }
    lower_suffix = rows[anchor_position + 1 :]
    source_roots = []
    source_indices = []
    source_confirmed = []
    source_mode = ""
    if lower_suffix:
        source = []
        expected_root = leave_roots[-1] + 1
        for row in lower_suffix:
            roots = _roots(row)
            bound = bind_l0_atom(row)
            if (
                bound is None
                or len(roots) != 1
                or roots[0] != expected_root
                or str(row.get("source_level") or "") not in {"L0", "L0_input"}
            ):
                return _blocked(
                    "forming_return_provenance_invalid",
                    "hard_rule_violation",
                    expected_root=expected_root,
                    observed_roots=roots,
                )
            source.append(bound)
            source_roots.extend(roots)
            source_indices.append(int(row["idx"]))
            source_confirmed.append(row.get("is_sure"))
            expected_root = roots[-1] + 1
        try:
            coordinates = [
                (
                    int(row["idx"]),
                    int(list(row.get("source_level_local_indices") or [])[0]),
                    int(_roots(row)[0]),
                )
                for row in [anchor, *source]
                if len(list(row.get("source_level_local_indices") or [])) == 1
                and len(_roots(row)) == 1
            ]
        except (KeyError, TypeError, ValueError, IndexError):
            coordinates = []
        cursors = [value[0] for value in coordinates]
        locals_ = [value[1] for value in coordinates]
        roots_ = [value[2] for value in coordinates]
        if (
            len(coordinates) != len(source) + 1
            or cursors != list(range(cursors[0], cursors[-1] + 1))
            or locals_ != list(range(locals_[0], locals_[-1] + 1))
            or roots_ != list(range(roots_[0], roots_[-1] + 1))
            or len({local - cursor for cursor, local, _ in coordinates}) != 1
            or len({root - local for _, local, root in coordinates}) != 1
        ):
            return _blocked(
                "forming_return_provenance_invalid",
                "hard_rule_violation",
            )
        source_coordinate_binding.update(
            cursor_range=[cursors[1], cursors[-1]],
            local_range=[locals_[1], locals_[-1]],
            root_range=[roots_[1], roots_[-1]],
            cursor_to_local_offset=locals_[0] - cursors[0],
            local_to_root_offset=roots_[0] - locals_[0],
        )
        source_mode = "full_visible_lower_suffix"
    else:
        strokes = list(terminal_source.get("strokes") or [])
        start_positions = []
        for position, row in enumerate(strokes):
            try:
                starts_here = (
                    _direction(row) == return_direction
                    and _time(row["t1"]) == _time(leave["t2"])
                    and _same_price(row["p1"], leave["p2"])
                )
            except (KeyError, TypeError, ValueError):
                starts_here = False
            if starts_here:
                start_positions.append(position)
        if len(start_positions) != 1:
            return _blocked(
                "forming_return_native_pen_not_unique",
                "causal_evidence_missing",
            )
        raw_source = strokes[start_positions[0] :]
        if not raw_source:
            return _blocked(
                "forming_return_native_pen_missing",
                "causal_evidence_missing",
            )
        try:
            raw_indices = [int(row["idx"]) for row in raw_source]
        except (KeyError, TypeError, ValueError):
            return _blocked(
                "forming_return_native_pen_idx_invalid",
                "hard_rule_violation",
            )
        if (
            raw_indices != list(range(raw_indices[0], raw_indices[-1] + 1))
            or len(raw_indices) != len(set(raw_indices))
        ):
            return _blocked(
                "forming_return_native_pen_idx_not_contiguous",
                "hard_rule_violation",
            )
        try:
            offset = bar_positions[_time(raw_source[0]["t1"])] - int(
                raw_source[0]["begin_bar_idx"]
            )
            if offset < 0:
                raise _SourceError("native_terminal_bar_index_offset_invalid")
        except (KeyError, TypeError, ValueError):
            return _blocked(
                "native_stroke_bar_index_invalid",
                "hard_rule_violation",
            )
        try:
            source = [
                _rebase_stroke(row, offset=offset, rows=closed_bars)
                for row in raw_source
            ]
        except _SourceError as exc:
            return _blocked(
                str(exc) or "forming_return_native_pen_binding_invalid",
                "hard_rule_violation",
            )
        if any(
            _supported_declared_range(
                row,
                closed_bars[int(row["begin_bar_idx"]) : int(row["end_bar_idx"]) + 1],
                required=False,
            )
            is None
            for row in source
        ):
            return _blocked(
                "forming_return_native_pen_range_invalid",
                "hard_rule_violation",
            )
        internal_invalid = any(
            row.get("is_sure") is not True
            or row.get("is_virtual") is not False
            for row in source[:-1]
        )
        tail_state = (
            source[-1].get("is_sure"),
            source[-1].get("is_virtual"),
        )
        if internal_invalid or tail_state not in {(True, False), (False, True)}:
            return _blocked(
                "forming_return_native_pen_unconfirmed_or_virtual",
                "hard_rule_violation",
            )
        source_indices = [int(row["idx"]) for row in source]
        source_confirmed = [row.get("is_sure") for row in source]
        source_mode = "adjacent_native_pen_suffix"
    if any(type(value) is not bool for value in source_confirmed):
        return _blocked(
            "forming_return_confirmation_unknown",
            "causal_evidence_missing",
        )
    seen_unconfirmed = False
    for value in source_confirmed:
        if value is False:
            seen_unconfirmed = True
        elif seen_unconfirmed:
            return _blocked(
                "forming_return_confirmation_reentry",
                "hard_rule_violation",
            )
    if any(_time(row["t2"]) > _time(last["time"]) for row in source):
        return _blocked(
            "forming_return_source_after_cutoff",
            "hard_rule_violation",
        )
    contiguous = (
        _contiguous_legs
        if source_mode == "full_visible_lower_suffix"
        else _geometry_contiguous
    )
    if not contiguous(leave, source[0]) or any(
        not contiguous(left, right)
        for left, right in zip(source, source[1:])
    ):
        return _blocked(
            "forming_return_source_disconnected",
            "hard_rule_violation",
        )
    if any(
        _direction(left) == _direction(right)
        for left, right in zip(source, source[1:])
    ):
        return _blocked(
            "forming_return_source_direction_not_alternating",
            "hard_rule_violation",
        )
    if _direction(source[0]) != return_direction:
        return _blocked(
            "forming_return_initial_direction_invalid",
            "hard_rule_violation",
        )
    return_start = bar_positions.get(_time(leave["t2"]))
    if return_start is None:
        return _blocked(
            "forming_return_bar_origin_missing",
            "causal_evidence_missing",
        )
    visible_bars = closed_bars[return_start :]
    if not visible_bars:
        return _blocked(
            "forming_return_physical_range_empty",
            "causal_evidence_missing",
        )
    try:
        visible_lows = [float(row["low"]) for row in visible_bars]
        visible_highs = [float(row["high"]) for row in visible_bars]
    except (KeyError, TypeError, ValueError):
        return _blocked(
            "forming_return_physical_price_invalid",
            "hard_rule_violation",
        )
    if any(not math.isfinite(value) for value in [*visible_lows, *visible_highs]):
        return _blocked(
            "forming_return_physical_price_invalid",
            "hard_rule_violation",
        )
    low = min(visible_lows)
    high = max(visible_highs)
    declared_ranges = []
    for row in source:
        try:
            begin = bar_positions[_time(row["t1"])]
            finish = bar_positions[_time(row["t2"])]
        except (KeyError, TypeError, ValueError):
            return _blocked(
                "forming_return_source_range_unbound",
                "hard_rule_violation",
            )
        declared = _supported_declared_range(
            row,
            closed_bars[begin : finish + 1],
            required=source_mode == "full_visible_lower_suffix",
        )
        if declared is None:
            return _blocked(
                "forming_return_source_range_invalid",
                "hard_rule_violation",
            )
        declared_ranges.append(declared)
    declared_low = min(value[0] for value in declared_ranges)
    declared_high = max(value[1] for value in declared_ranges)
    low = min(low, declared_low)
    high = max(high, declared_high)
    extreme = (
        min(visible_bars, key=lambda row: float(row["low"]))
        if return_direction == "down"
        else max(visible_bars, key=lambda row: float(row["high"]))
    )
    extreme_price = float(
        extreme["low"] if return_direction == "down" else extreme["high"]
    )
    leg = {
        "idx": end + 2,
        "t1": leave["t2"],
        "t2": extreme["time"],
        "p1": float(leave["p2"]),
        "p2": extreme_price,
        "direction": return_direction,
        "is_sure": False,
        "low": low,
        "high": high,
        "source_root_l0_segment_indices": source_roots,
        "source_level_local_indices": source_indices,
        "source_level": (
            "L0" if source_mode == "full_visible_lower_suffix" else "native_stroke"
        ),
        "source_role": source_mode,
    }
    boundary_extreme = [leg["t2"], leg["p2"]]
    endpoint_source = _current_return_source_endpoint(source, return_direction)
    if endpoint_source is None:
        return _blocked(
            "forming_return_current_endpoint_missing",
            "causal_evidence_missing",
        )
    timing_leg = {
        **leg,
        "t2": endpoint_source["t2"],
        "p2": endpoint_source["p2"],
    }
    timing_offset = None
    timing_source = "supplied_fractal" if fractal is not None else "none"
    if fractal is None:
        native, fractal, timing_offset = _bind_return_timing_endpoint(
            terminal_source=terminal_source,
            closed_bars=closed_bars,
            bar_positions=bar_positions,
            return_direction=return_direction,
            return_origin_time=leave["t2"],
            endpoint_time=timing_leg["t2"],
            endpoint_price=timing_leg["p2"],
            market_cutoff=market_cutoff,
            base_level=base_level,
        )
        if native is not None:
            timing_source = (
                "confirmed_nonvirtual_native_pen"
                if native.get("is_sure") is True
                else "unconfirmed_virtual_native_pen"
            )
    if fractal.get("valid") is True and (
        _time(fractal.get("extreme_time")) != _time(timing_leg["t2"])
        or not _same_price(fractal.get("extreme_price"), timing_leg["p2"])
        or _time(fractal.get("confirmed_at")) > _time(market_cutoff)
    ):
        return _blocked(
            "forming_return_fractal_binding_invalid",
            "hard_rule_violation",
        )
    result = build_third_watch(
        centers=[center],
        by=by,
        known=known,
        leg=timing_leg,
        fractal=fractal,
        symbol=symbol,
        base_level=base_level,
        market_cutoff=market_cutoff,
        closed_bar_seq=closed_bar_seq,
        source_revision=source_revision,
        last=last,
        histogram=histogram,
        period_seconds=period_seconds,
        independent_context=independent_context,
    )
    result["evaluation"]["source_extraction"] = {
        "mode": source_mode,
        "departure_root_indices": leave_roots,
        "return_root_indices": source_roots,
        "return_source_indices": source_indices,
        "return_source_confirmed": source_confirmed,
        "return_source_virtual": [row.get("is_virtual") for row in source],
        "tail_phase": (
            "forming_provisional"
            if source[-1].get("is_sure") is False
            else "forming_unfinished"
        ),
        "timing_source": timing_source,
        "timing_bar_index_offset": timing_offset,
        "timing_endpoint_source_state": [
            endpoint_source.get("is_sure"),
            endpoint_source.get("is_virtual"),
        ],
        "timing_fractal_reason": fractal.get("reason", ""),
        "source_coordinate_binding": source_coordinate_binding,
        "declared_source_range": [declared_low, declared_high],
        "visible_range": [low, high],
        "physical_bar_origin": str(visible_bars[0]["time"]),
        "physical_bar_through": str(visible_bars[-1]["time"]),
        "physical_bar_count": len(visible_bars),
        "current_extreme": [timing_leg["t2"], timing_leg["p2"]],
        "boundary_directional_extreme": boundary_extreme,
        "whole_return_range": [low, high],
        "completion_required": False,
    }
    result["evaluation"]["same_level_chain_audit"] = chain_audit
    result["evaluation"]["lower_projection_audit"] = projection
    if result.get("observation"):
        result["evaluation"]["source_extraction"]["timing_endpoint_intact"] = timing_endpoint_intact(
            closed_bars, bar_positions.get(_time(timing_leg["t2"])), timing_leg["p2"],
            side=result["observation"]["side"],
        )
        result["observation"]["source_extraction"] = result["evaluation"]["source_extraction"]
        result["observation"]["same_level_chain_audit"] = chain_audit
        result["observation"]["lower_projection_audit"] = result["evaluation"][
            "lower_projection_audit"
        ]
    return result
