"""Dimension 2: Current BSP Expectations (现在的买卖点预期).

Uses ONLY bounded right-edge local lookback (last 1–2 completed L1 structures
plus the active forming tail). Zero full-history BSP scanning and zero prefix
replays. Always produces a clear primary scenario + secondary scenarios with
hard invalidation levels, even when no signal has triggered yet.
"""
from __future__ import annotations

from bisect import bisect_right
from math import isclose
from typing import Any, Mapping, Sequence

from chan_bsp.outer_intervals import interval_span
from .second_structure import first_return_proof

from .common import (
    as_float,
    as_int,
    centers_relation,
    parse_dt,
    segment_direction,
    segment_high,
    segment_low,
)


def _find_seg_by_idx(segments: Sequence[Mapping[str, Any]], idx: int) -> Mapping[str, Any] | None:
    for seg in segments:
        if as_int(seg.get("idx"), -1) == idx:
            return seg
    return None


def _make_expectation(
    *,
    bsp_type: str,
    side: str,
    stage: str,
    formal_trend_bsp: bool,
    headline_cn: str,
    watch_condition_cn: str,
    invalidation_price: float | None,
    invalidation_rule_cn: str,
    watch_zone: list[float] | None = None,
    target_leg: Mapping[str, Any] | None = None,
    reference_leg: Mapping[str, Any] | None = None,
    reference_center: Mapping[str, Any] | None = None,
    anchor_evidence: Mapping[str, Any] | None = None,
    limited_break: bool = False,
    priority_hint: int = 50,
) -> dict[str, Any]:
    return {
        "bsp_type": bsp_type,
        "side": side,
        "stage": stage,
        "formal_trend_bsp": formal_trend_bsp,
        "headline_cn": headline_cn,
        "watch_condition_cn": watch_condition_cn,
        "invalidation_price": round(invalidation_price, 8) if invalidation_price is not None else None,
        "invalidation_rule_cn": invalidation_rule_cn,
        "watch_zone": [round(v, 8) for v in watch_zone] if watch_zone else None,
        "requires_strict_internal_l0_divergence": side in {"buy", "sell"},
        "_limited_break": limited_break,
        "anchor_evidence": dict(anchor_evidence or {}),
        "_target_leg": dict(target_leg) if target_leg is not None else None,
        "_reference_leg": dict(reference_leg) if reference_leg is not None else None,
        "_reference_center": dict(reference_center) if reference_center is not None else None,
        "_priority_hint": priority_hint,
    }


def _next_leg(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    first = as_int(left.get("idx"), -1)
    return first >= 0 and as_int(right.get("idx"), -1) == first + 1


def _leg_start(leg: Mapping[str, Any]) -> str | None:
    start = parse_dt(leg.get("t1"))
    return start.isoformat(sep=" ") if start is not None else None


def _same_price(a: object, b: object) -> bool:
    left, right = as_float(a), as_float(b)
    return left is not None and right is not None and isclose(left, right, rel_tol=0.0, abs_tol=1e-8)


def _has_first_anchor(
    state: Mapping[str, Any], leg: Mapping[str, Any], code: str, latest: object, *, level: str = "l1",
) -> bool:
    starts = _leg_start(leg)
    cutoff = parse_dt(latest)
    end = parse_dt(leg.get("t2"))
    if not starts or cutoff is None or end is None:
        return False
    observed = state.get(code)
    if not isinstance(observed, Mapping) or observed.get("source") != f"live_{level}_first_trigger":
        return False
    observed_at = parse_dt(observed.get("observed_at"))
    return bool(
        observed_at is not None and end <= observed_at <= cutoff
        and ("leg_end" not in observed or parse_dt(observed["leg_end"]) == end)
        and starts == observed.get("leg_start")
        and segment_direction(leg) == observed.get("direction")
        and _same_price(leg.get("p1"), observed.get("start_price"))
        and _same_price(leg.get("p2"), observed.get("price"))
        and _same_price(leg.get("p2"), segment_low(leg) if code == "1B" else segment_high(leg))
    )


def remember_live_first_anchor(
    prior: Mapping[str, Any], *, candidate: Mapping[str, Any], nesting: Mapping[str, Any],
    latest: object, level: str = "l1",
) -> dict[str, Any]:
    """Remember an actual current first trigger, never reconstruct one from a pivot."""
    state = dict(prior)
    code = candidate.get("bsp_type")
    leg = candidate.get("_target_leg")
    valid = code in ("1B", "1S") and candidate.get("formal_trend_bsp") is True
    if not valid or nesting.get("final_stage") != "TRIGGERED" or not isinstance(leg, Mapping):
        return state
    steps = nesting.get("steps") or []
    last = steps[-1] if steps else {}
    frac = (last.get("evidence") or {}).get("matched_fractal") or {}
    start = _leg_start(leg)
    formed_at = parse_dt(frac.get("formed_at_time"))
    cutoff = parse_dt(latest)
    end = parse_dt(leg.get("t2"))
    extreme = segment_low(leg) if code == "1B" else segment_high(leg)
    if not (
        start and formed_at is not None and cutoff is not None and end is not None
        and parse_dt(start) <= formed_at <= cutoff and end <= cutoff
        and (leg.get("is_sure") is not True or end <= formed_at)
        and segment_direction(leg) == ("down" if code == "1B" else "up")
        and last.get("status") == "PASS"
        and frac.get("type") == ("bottom" if code == "1B" else "top")
        and _same_price(frac.get("price"), leg.get("p2")) and _same_price(extreme, leg.get("p2"))
    ):
        return state
    previous = state.get(code) or {}
    previous_time = parse_dt(previous.get("observed_at"))
    if previous_time is not None and previous_time >= cutoff:
        return state
    state[code] = {
        "source": f"live_{level}_first_trigger", "leg_start": start, "leg_end": end.isoformat(sep=" "),
        "direction": segment_direction(leg), "start_price": as_float(leg.get("p1")),
        "price": as_float(leg.get("p2")), "observed_at": cutoff.isoformat(sep=" "),
        "fractal_time": formed_at.isoformat(sep=" "),
    }
    center = candidate.get("_reference_center")
    if center:
        state[code]["origin_center"] = _first_center_identity(center)
    return state


def _first_center_identity(center: Mapping[str, Any]) -> dict[str, Any]:
    # Names and preview labels can change when the parent settles.
    return {k: center.get(k) for k in ("start_seg_idx", "end_seg_idx", "zd", "zg", "dd", "gg")}


def _formal_reference_center(center: Mapping[str, Any], approved: object) -> bool:
    if center.get("is_sure") is not True or center.get("watch_only") or center.get("is_connector"):
        return False
    for key in ("role", "center_role", "source_role", "scope_rule", "coordinate_lane", "lifecycle_state"):
        value = str(center.get(key) or "").lower()
        if any(token in value for token in ("connector", "connection", "连接", "watch", "live_tail_open")):
            return False
    if as_int(center.get("segment_count"), 0) < 3:
        return False
    if approved is None:
        # Compact/offline reports may supply only the canonical analytical lane.
        # An explicitly watch-labelled lane was rejected above.
        return True
    return any(_center_key(center) == _center_key(row) for row in approved if isinstance(row, Mapping))


def _center_key(center: Mapping[str, Any]) -> tuple:
    return tuple(as_int(center.get(k), -1) for k in ("start_seg_idx", "end_seg_idx")) + tuple(
        as_float(center.get(k)) for k in ("zd", "zg")
    )


def _current_divergence_center(
    center: Mapping[str, Any], trend_state: Mapping[str, Any], approved: object,
) -> bool:
    """Validate L1 members without granting an open L2 completion or third-class rights."""
    if _formal_reference_center(center, approved):
        return True
    l1 = trend_state["l1"]
    scope = l1.get("scope_boundary") or {}
    if (
        not scope.get("verified") or center.get("is_connector")
        or center.get("center_fact_source") not in {"complete_walk_role_parser_v2", "forming_walk_open_role_observation_v2"}
        or center.get("scope_rule") != "rescan_from_scratch_inside_one_official_boundary_pending_parent"
        or center.get("lifecycle_state") != "LIVE_TAIL_OPEN" or center.get("coordinate_lane") != "watch"
        or center.get("parent_pending") is not True or center.get("parent_is_sure") is not False
        or center.get("parent_level") != "L2" or center.get("source_level") != "L1"
        or center.get("parent_segment_idx") != scope.get("l2_index")
        or center.get("parent_direction") != l1.get("scope_direction")
    ):
        return False
    previews = trend_state.get("_mt5_l1_previews")
    if previews is not None and not any(
        _center_key(row) == _center_key(center) and row.get("parent_segment_idx") == scope["l2_index"]
        and row.get("parent_scope_fingerprint") == center.get("parent_scope_fingerprint")
        for row in previews if isinstance(row, Mapping)
    ):
        return False
    return _confirmed_members_match(center, l1["recent_confirmed_segments"])


def _current_third_reference_center(
    center: Mapping[str, Any],
    trend_state: Mapping[str, Any],
    approved: object,
) -> bool:
    """Authorize one selected, confirmed leave inside the current pending L2.

    This grants only a right-edge third-class candidate.  The center remains a
    watch center and does not become a completed parent or a recursive input.
    """
    if (
        center.get("center_fact_source") != "complete_walk_role_parser_v2"
        or not _current_divergence_center(center, trend_state, approved)
        or not center.get("parent_scope_fingerprint")
        or center.get("parent_pending_unit_id") is None
        or center.get("watch_only") is not True
        or center.get("is_sure") is not False
        or center.get("has_in_parent_leave") is not True
        or center.get("leave_is_sure") is not True
        or center.get("eligible_for_leave_based_bsp") is not False
        or center.get("is_live_tail") is not True
        or center.get("parent_is_global_last") is not True
        or center.get("parent_reaches_child_tail") is not True
        or center.get("terminal_child_is_sure") is not True
        or center.get("parent_pending_side") not in {"suffix", "both"}
    ):
        return False
    l1 = trend_state["l1"]
    scope = l1.get("scope_boundary") or {}
    scope_ids = list(scope.get("l1_member_indices") or [])
    owner = list(center.get("parent_source_level_local_indices") or [])
    roots = list(center.get("parent_source_root_l0_segment_indices") or [])
    start, end, _zd, _zg = _center_key(center)
    leave_ids = list(center.get("leave_global_indices") or [])
    connector_ids = list(center.get("connector_global_indices") or [])
    leave_idx = end + 1
    if (
        start < 0
        or leave_ids != [leave_idx]
        or center.get("leave_seg_idx") != leave_idx
        or not owner
        or len(owner) != leave_idx - owner[0] + 1
        or any(b != a + 1 for a, b in zip(owner, owner[1:]))
        or owner[-1] != leave_idx
        or scope_ids[: len(owner)] != owner
        or start - 1 not in connector_ids
        or not set(connector_ids).issubset(owner)
        or leave_idx in connector_ids
        or set(connector_ids).intersection(center.get("segment_indices") or [])
        or not roots
        or any(b != a + 1 for a, b in zip(roots, roots[1:]))
    ):
        return False
    previews = [
        row
        for row in trend_state.get("_mt5_l1_previews") or ()
        if isinstance(row, Mapping) and _center_key(row) == _center_key(center)
    ]
    # The public MT5 preview deliberately omits internal role arrays.  Match
    # only its durable parent/lifecycle identity here; the full watch-center
    # row above remains the authority for members, connector and leave roles.
    authority_fields = (
        "is_sure", "watch_only", "segment_count", "dd", "gg",
        "scope_rule",
        "lifecycle_state",
        "coordinate_lane",
        "parent_pending",
        "parent_is_sure",
        "parent_level",
        "source_level",
        "parent_segment_idx",
        "parent_direction",
        "parent_scope_fingerprint",
        "has_in_parent_leave",
        "leave_is_sure",
        "eligible_for_leave_based_bsp",
        "is_live_tail",
        "parent_is_global_last",
        "parent_reaches_child_tail",
        "terminal_child_is_sure",
        "parent_pending_side",
        "parent_pending_unit_id",
        "parent_source_level_local_indices",
        "parent_source_root_l0_segment_indices",
    )
    if len(previews) != 1 or any(
        previews[0].get(key) != center.get(key) for key in authority_fields
    ):
        return False
    recent = list(l1.get("recent_confirmed_segments") or [])
    if ([r.get("idx") for r in recent] != owner
            or any(r.get("is_sure") is not True for r in recent)
            or [i for r in recent for i in r.get("source_root_l0_segment_indices", ())] != roots
            or any(parse_dt(a.get("t2")) is None or parse_dt(a["t2"]) != parse_dt(b.get("t1"))
                   or not _same_price(a.get("p2"), b.get("p1"))
                   or segment_direction(a) == segment_direction(b)
                   for a, b in zip(recent, recent[1:]))):
        return False
    leave = recent[-1]
    if segment_direction(leave) != center.get("parent_direction"):
        return False
    leave_end = as_float(leave.get("p2"))
    leave_extreme = (
        segment_high(leave)
        if segment_direction(leave) == "up"
        else segment_low(leave)
    )
    return (
        leave_end is not None
        and leave_extreme is not None
        and _same_price(leave_end, leave_extreme)
    )


def _confirmed_members_match(center: Mapping[str, Any], recent: Sequence[Mapping[str, Any]]) -> bool:
    """Verify the selected members against the actual legs, including the whole member range."""
    start, end, zd, zg = _center_key(center)
    ids = list(center.get("segment_indices") or [])
    owner = center.get("parent_source_level_local_indices") or []
    if (
        len(ids) < 3 or len(ids) != center.get("segment_count") or ids != list(range(start, end + 1))
        or center.get("core_segment_indices") != ids[:3] or not set(ids).issubset(owner)
        or set(ids).intersection(center.get("connector_global_indices") or [])
    ):
        return False
    rows = [row for row in recent if row.get("idx") in ids]
    if [row["idx"] for row in rows] != ids or any(row.get("is_sure") is not True for row in rows):
        return False
    lows, highs = [segment_low(row) for row in rows], [segment_high(row) for row in rows]
    return (
        None not in lows and None not in highs and zd is not None and zg is not None and zd < zg
        and _same_price(max(lows[:3]), zd) and _same_price(min(highs[:3]), zg)
        and _same_price(min(lows), center.get("dd")) and _same_price(max(highs), center.get("gg"))
    )


def _trend_connector(
    segments: Sequence[Mapping[str, Any]], previous_end: int, center: Mapping[str, Any], direction: str,
) -> Mapping[str, Any] | None:
    """Use the entire selected connector. A partial tail must never stand in for it."""
    start = as_int(center.get("start_seg_idx"), -1)
    rows = [s for s in segments if previous_end < as_int(s.get("idx")) < start]
    ids = [row["idx"] for row in rows]
    if not rows or len(rows) % 2 == 0 or ids != list(range(previous_end + 1, start)):
        return None
    if len(rows) == 1:
        return rows[0]
    if (
        not set(ids).issubset(center.get("connector_global_indices") or [])
        or segment_direction(rows[0]) != direction or segment_direction(rows[-1]) != direction
        or any(not _next_leg(a, b) or segment_direction(a) == segment_direction(b)
               or parse_dt(a.get("t2")) != parse_dt(b.get("t1")) or not _same_price(a.get("p2"), b.get("p1"))
               for a, b in zip(rows, rows[1:]))
    ):
        return None
    try:
        return interval_span(rows, direction=direction)
    except (TypeError, ValueError):
        return None


def _closed_return_extreme(
    klines: Sequence[Mapping[str, Any]], leg: Mapping[str, Any], key: str, fallback: float | None,
    *, until=None,
) -> float | None:
    # Skip the shared last bar of the departure. The L1 leg's own range
    # remains authoritative for geometry at the junction.
    start = parse_dt(leg.get("t1"))
    if not klines or start is None:
        return fallback
    def opened(row):
        return parse_dt(row.get("time") or row.get("datetime"))
    try:
        index = bisect_right(klines, start, key=opened)
        stop = bisect_right(klines, until, key=opened) if until is not None else len(klines)
    except TypeError:
        return fallback
    extreme = fallback
    for row in klines[index:stop]:
        number = as_float(row.get(key))
        if number is not None:
            extreme = number if extreme is None else (min(extreme, number) if key == "low" else max(extreme, number))
    return extreme


def _evaluate_third_bsp(
    trend_state: Mapping[str, Any], *, approved_centers: object = None,
    closed_klines: Sequence[Mapping[str, Any]] = (),
    level: str = "l1",
) -> list[dict[str, Any]]:
    l1 = trend_state[level]
    ref_center = l1.get("reference_center")
    formal_center = isinstance(ref_center, Mapping) and _formal_reference_center(
        ref_center, approved_centers
    )
    current_selected_center = bool(
        level == "l1" and not formal_center
        and isinstance(ref_center, Mapping)
        and _current_third_reference_center(
            ref_center, trend_state, approved_centers
        )
    )
    if not formal_center and not current_selected_center:
        return []
    zd = as_float(ref_center.get("zd"))
    zg = as_float(ref_center.get("zg"))
    end_idx = as_int(ref_center.get("end_seg_idx"), -1)
    if zd is None or zg is None or zd > zg or end_idx < 0:
        return []

    prior_3 = l1.get("prior_third_bsp_on_reference_center") or {}
    recent_l1 = list(l1.get("recent_confirmed_segments") or [])
    active_tail = l1.get("active_tail")
    latest_price = as_float(trend_state.get("latest_price"))
    center_name = str(ref_center.get("name") or "当前中枢")

    leave_confirmed = _find_seg_by_idx(recent_l1, end_idx + 1)
    return_confirmed = _find_seg_by_idx(recent_l1, end_idx + 2)
    last_confirmed_idx = as_int(recent_l1[-1].get("idx"), -1) if recent_l1 else -1

    results: list[dict[str, Any]] = []

    def anchor_evidence(**extra: Any) -> dict[str, Any]:
        evidence = {
            "center_name": center_name,
            "zd": zd,
            "zg": zg,
            **extra,
        }
        if current_selected_center:
            evidence["authority"] = (
                "current_pending_l2_selected_confirmed_leave"
            )
        return evidence

    # Case 1: Leave leg confirmed (end_idx + 1), return leg is the current active tail!
    if (
        leave_confirmed is not None and return_confirmed is None and isinstance(active_tail, Mapping)
        and last_confirmed_idx == end_idx + 1 and _next_leg(leave_confirmed, active_tail)
        and (level == "l0" or (
            parse_dt(leave_confirmed.get("t2")) is not None
            and parse_dt(leave_confirmed["t2"]) == parse_dt(active_tail.get("t1"))
            and _same_price(leave_confirmed.get("p2"), active_tail.get("p1"))
            and segment_direction(leave_confirmed) != segment_direction(active_tail)
        ))
    ):
        leave_dir = segment_direction(leave_confirmed)
        tail_dir = segment_direction(active_tail)
        leave_high = segment_high(leave_confirmed)
        leave_low = segment_low(leave_confirmed)
        tail_low = _closed_return_extreme(closed_klines, active_tail, "low", segment_low(active_tail))
        tail_high = _closed_return_extreme(closed_klines, active_tail, "high", segment_high(active_tail))

        leave_end = as_float(leave_confirmed.get("p2"))
        if leave_dir == "up" and tail_dir == "down" and leave_end is not None and leave_end > zg and leave_high is not None and tail_low is not None:
            if prior_3.get("prior_type") != "3B":
                if tail_low <= zg:
                    results.append(
                        _make_expectation(
                            bsp_type="3B",
                            side="buy",
                            stage="INVALIDATED",
                            formal_trend_bsp=True,
                            headline_cn=f"三买 3B 已失效（回踩最低 {tail_low:g} 触碰/跌破中枢上沿 ZG {zg:g}）",
                            watch_condition_cn="回踩已重新回到中枢内部，三买作废，转为中枢震荡延伸观察。",
                            invalidation_price=zg,
                            invalidation_rule_cn=f"严格不触碰中枢：回踩最低点 ≤ {zg:g} 即失效",
                            target_leg=active_tail,
                            reference_leg=leave_confirmed,
                            reference_center=ref_center,
                            anchor_evidence=anchor_evidence(leave_seg_idx=end_idx + 1),
                            priority_hint=15,
                        )
                    )
                else:
                    results.append(
                        _make_expectation(
                            bsp_type="3B",
                            side="buy",
                            stage="WATCH_ZONE",
                            formal_trend_bsp=True,
                            headline_cn=f"正在盯【三买 3B】（首波回踩悬在 ZG {zg:g} 上方，最低 {tail_low:g}）",
                            watch_condition_cn=f"回踩最低价须高于 {zg:g}，等待 L0 背驰与端点底分型。",
                            invalidation_price=zg,
                            invalidation_rule_cn=f"最低价 ≤ 中枢上沿 ZG ({zg:g}) 立即作废（碰边即失效）",
                            watch_zone=[zg, leave_high],
                            target_leg=active_tail,
                            reference_leg=leave_confirmed,
                            reference_center=ref_center,
                            anchor_evidence=anchor_evidence(leave_seg_idx=end_idx + 1),
                            priority_hint=88,
                        )
                    )

        if leave_dir == "down" and tail_dir == "up" and leave_end is not None and leave_end < zd and leave_low is not None and tail_high is not None:
            if prior_3.get("prior_type") != "3S":
                if tail_high >= zd:
                    results.append(
                        _make_expectation(
                            bsp_type="3S",
                            side="sell",
                            stage="INVALIDATED",
                            formal_trend_bsp=True,
                            headline_cn=f"三卖 3S 已失效（反弹最高 {tail_high:g} 触碰/突破中枢下沿 ZD {zd:g}）",
                            watch_condition_cn="反弹已重新回到中枢内部，三卖作废，转为中枢震荡延伸观察。",
                            invalidation_price=zd,
                            invalidation_rule_cn=f"严格不触碰中枢：反弹最高点 ≥ {zd:g} 即失效",
                            target_leg=active_tail,
                            reference_leg=leave_confirmed,
                            reference_center=ref_center,
                            anchor_evidence=anchor_evidence(leave_seg_idx=end_idx + 1),
                            priority_hint=15,
                        )
                    )
                else:
                    results.append(
                        _make_expectation(
                            bsp_type="3S",
                            side="sell",
                            stage="WATCH_ZONE",
                            formal_trend_bsp=True,
                            headline_cn=f"正在盯【三卖 3S】（首波反弹压在 ZD {zd:g} 下方，最高 {tail_high:g}）",
                            watch_condition_cn=f"反弹最高价须低于 {zd:g}，等待 L0 背驰与端点顶分型。",
                            invalidation_price=zd,
                            invalidation_rule_cn=f"最高价 ≥ 中枢下沿 ZD ({zd:g}) 立即作废（碰边即失效）",
                            watch_zone=[leave_low, zd],
                            target_leg=active_tail,
                            reference_leg=leave_confirmed,
                            reference_center=ref_center,
                            anchor_evidence=anchor_evidence(leave_seg_idx=end_idx + 1),
                            priority_hint=88,
                        )
                    )
        return results

    if level == "l0":
        return []  # The stock screen requests actual pullbacks only.

    # Case 2: Currently in the leaving leg right after center (either active_tail IS end_idx+1,
    # or price already broke above ZG / below ZD before any pullback starts).
    in_leave_up = (
        prior_3.get("prior_type") != "3B"
        and latest_price is not None
        and latest_price > zg
        and (
            (active_tail is not None and segment_direction(active_tail) == "up"
             and last_confirmed_idx == end_idx and as_int(active_tail.get("idx"), -1) == end_idx + 1)
            or (leave_confirmed is not None and return_confirmed is None and last_confirmed_idx == end_idx + 1
                and segment_direction(leave_confirmed) == "up" and active_tail is None
                and as_float(leave_confirmed.get("p2")) is not None
                and as_float(leave_confirmed.get("p2")) > zg)
        )
    )
    if in_leave_up:
        leave_ref = active_tail if active_tail is not None else leave_confirmed
        results.append(
            _make_expectation(
                bsp_type="3B",
                side="buy",
                stage="WAIT_STRUCTURE",
                formal_trend_bsp=True,
                headline_cn=f"顺势剧本：等【三买 3B】（当前正向上离开 {center_name}，等待首次回踩）",
                watch_condition_cn=f"现价 {latest_price:g} 已突破上沿 {zg:g}，等待向上离开确认后首次回踩，最低价须高于 {zg:g} 才进入三买观察区。",
                invalidation_price=zg,
                invalidation_rule_cn=f"后续回踩最低点 ≤ 中枢上沿 ZG ({zg:g}) 则三买落空",
                watch_zone=[zg, latest_price],
                target_leg=leave_ref,
                reference_center=ref_center,
                anchor_evidence=anchor_evidence(status="in_departure_leg"),
                priority_hint=62,
            )
        )

    in_leave_down = (
        prior_3.get("prior_type") != "3S"
        and latest_price is not None
        and latest_price < zd
        and (
            (active_tail is not None and segment_direction(active_tail) == "down"
             and last_confirmed_idx == end_idx and as_int(active_tail.get("idx"), -1) == end_idx + 1)
            or (leave_confirmed is not None and return_confirmed is None and last_confirmed_idx == end_idx + 1
                and segment_direction(leave_confirmed) == "down" and active_tail is None
                and as_float(leave_confirmed.get("p2")) is not None
                and as_float(leave_confirmed.get("p2")) < zd)
        )
    )
    if in_leave_down:
        leave_ref = active_tail if active_tail is not None else leave_confirmed
        results.append(
            _make_expectation(
                bsp_type="3S",
                side="sell",
                stage="WAIT_STRUCTURE",
                formal_trend_bsp=True,
                headline_cn=f"顺势剧本：等【三卖 3S】（当前正向下离开 {center_name}，等待首次反弹）",
                watch_condition_cn=f"现价 {latest_price:g} 已跌破 ZD ({zd:g})，尚未开始反弹；等本段向下离开走完后的第一波反弹不触碰 {zd:g} 即进入 3S 观察区。",
                invalidation_price=zd,
                invalidation_rule_cn=f"后续反弹最高点 ≥ 中枢下沿 ZD ({zd:g}) 则三卖落空",
                watch_zone=[latest_price, zd],
                target_leg=leave_ref,
                reference_center=ref_center,
                anchor_evidence=anchor_evidence(status="in_departure_leg"),
                priority_hint=62,
            )
        )

    return results


def _evaluate_first_or_pzbc(
    trend_state: Mapping[str, Any], *, approved_centers: object = None,
    level: str = "l1",
) -> list[dict[str, Any]]:
    l1 = trend_state[level]
    active_centers = list(l1.get("active_centers") or [])
    recent_l1 = list(l1.get("recent_confirmed_segments") or [])
    active_tail = l1.get("active_tail")
    current_leg = active_tail if active_tail is not None else (recent_l1[-1] if recent_l1 else None)
    if not active_centers or current_leg is None:
        return []

    curr_dir = segment_direction(current_leg)
    curr_low = segment_low(current_leg)
    curr_high = segment_high(current_leg)
    last_center = active_centers[-1]
    dd = as_float(last_center.get("dd"))
    gg = as_float(last_center.get("gg"))
    zd = as_float(last_center.get("zd"))
    zg = as_float(last_center.get("zg"))
    start_idx = as_int(last_center.get("start_seg_idx"), -1)
    end_idx = as_int(last_center.get("end_seg_idx"), -1)
    center_name = str(last_center.get("name") or "当前中枢")

    # A later pullback must not reuse the departure from this center.
    curr_idx = as_int(current_leg.get("idx"), -1)
    if end_idx < 0 or curr_idx != end_idx + 1:
        return []
    entry_leg = _find_seg_by_idx(recent_l1, start_idx - 1) if start_idx > 0 else None

    def approved(center):
        if level == "l0":
            # The stock adapter supplies only the current walk's selected L0 roles.
            return any(c is center for c in approved_centers or ()) and _confirmed_members_match(center, recent_l1)
        return _current_divergence_center(center, trend_state, approved_centers)

    # 1) Formal 2+ non-overlapping center trend -> 1B / 1S
    if len(active_centers) >= 2:
        prev_center = active_centers[-2]
        rel = centers_relation(prev_center, last_center)
        prev_end = as_int(prev_center.get("end_seg_idx"), -1)
        if (
            prev_end < 0 or prev_end >= start_idx - 1
            or not approved(prev_center)
            or not approved(last_center)
        ):
            return []
        entry_leg = _trend_connector(recent_l1, prev_end, last_center, curr_dir)

        if rel == "down" and curr_dir == "down" and dd is not None and curr_low is not None:
            broke_extreme = curr_low < dd
            stage = "WATCH_ZONE" if broke_extreme else "WAIT_STRUCTURE"
            headline = (
                f"正在盯【趋势一买 1B】（双中枢下跌离开段已破前低 {dd:g}，现低 {curr_low:g}）"
                if broke_extreme
                else f"趋势剧本：等【一买 1B】（双中枢下跌中，等待跌破前低 {dd:g} 后看背驰）"
            )
            return [
                _make_expectation(
                    bsp_type="1B",
                    side="buy",
                    stage=stage,
                    formal_trend_bsp=True,
                    headline_cn=headline,
                    watch_condition_cn="L1 创新低，绿柱面积缩小，核对离开段内部结构、L0 背驰与端点底分型。",
                    invalidation_price=None,
                    invalidation_rule_cn="若放量加速下跌且 MACD 绿柱面积超过连接段（无背驰），则继续空仓观望，禁止盲目抄底",
                    watch_zone=[curr_low, dd] if broke_extreme else [dd, zd or dd],
                    target_leg=current_leg,
                    reference_leg=entry_leg,
                    reference_center=last_center,
                    anchor_evidence={
                        "center_count": len(active_centers),
                        "prev_center": prev_center.get("name"),
                        "last_center": center_name,
                        "dd": dd,
                    },
                    priority_hint=92 if broke_extreme else 58,
                )
            ]

        if rel == "up" and curr_dir == "up" and gg is not None and curr_high is not None:
            broke_extreme = curr_high > gg
            stage = "WATCH_ZONE" if broke_extreme else "WAIT_STRUCTURE"
            headline = (
                f"正在盯【趋势一卖 1S】（双中枢上涨离开段已破前高 {gg:g}，现高 {curr_high:g}）"
                if broke_extreme
                else f"趋势剧本：等【一卖 1S】（双中枢上涨中，等待突破前高 {gg:g} 后看背驰）"
            )
            return [
                _make_expectation(
                    bsp_type="1S",
                    side="sell",
                    stage=stage,
                    formal_trend_bsp=True,
                    headline_cn=headline,
                    watch_condition_cn="L1 创新高，红柱面积缩小，核对离开段内部结构、L0 背驰与端点顶分型。",
                    invalidation_price=None,
                    invalidation_rule_cn="若放量加速拉升且 MACD 红柱面积超过连接段（无背驰），则趋势延续不猜顶",
                    watch_zone=[gg, curr_high] if broke_extreme else [zg or gg, gg],
                    target_leg=current_leg,
                    reference_leg=entry_leg,
                    reference_center=last_center,
                    anchor_evidence={
                        "center_count": len(active_centers),
                        "prev_center": prev_center.get("name"),
                        "last_center": center_name,
                        "gg": gg,
                    },
                    priority_hint=92 if broke_extreme else 58,
                )
            ]
        return []

    # 2) Single center a + A + b -> Consolidation Divergence (PZBC_B / PZBC_S)
    # Strictly kept separate from formal 2-center trend 1B/1S per V66 rule!
    if curr_dir == "up" and gg is not None and curr_high is not None and curr_high > gg:
        return [
            _make_expectation(
                bsp_type="PZBC_S",
                side="sell",
                stage="WATCH_ZONE",
                formal_trend_bsp=False,
                headline_cn=f"观察 L1 盘背卖点（离开段 {curr_high:g} 已突破单中枢高点 {gg:g}）",
                watch_condition_cn="单中枢盘整背驰只作预警。比较向上离开和进入的力度，跟踪 L0 背驰与顶分型。",
                invalidation_price=None,
                invalidation_rule_cn="若强势放量拉升不背驰且后续回踩不破 ZG，则转为强势三买走势",
                watch_zone=[gg, curr_high],
                target_leg=current_leg,
                reference_leg=entry_leg,
                reference_center=last_center,
                anchor_evidence={"center_name": center_name, "gg": gg, "zg": zg, "entry_seg_idx": start_idx - 1},
                priority_hint=72,
            )
        ]

    if curr_dir == "down" and dd is not None and curr_low is not None and curr_low < dd:
        return [
            _make_expectation(
                bsp_type="PZBC_B",
                side="buy",
                stage="WATCH_ZONE",
                formal_trend_bsp=False,
                headline_cn=f"观察 L1 盘背买点（离开段 {curr_low:g} 已跌破单中枢低点 {dd:g}）",
                watch_condition_cn="单中枢盘整背驰只作预警。比较向下离开和进入的力度，跟踪 L0 背驰与底分型。",
                invalidation_price=None,
                invalidation_rule_cn="若加速下跌且绿柱面积扩大（无背驰），则继续等待勿提前接飞刀",
                watch_zone=[curr_low, dd],
                target_leg=current_leg,
                reference_leg=entry_leg,
                reference_center=last_center,
                anchor_evidence={"center_name": center_name, "dd": dd, "zd": zd, "entry_seg_idx": start_idx - 1},
                priority_hint=72,
            )
        ]

    return []


def _inside_center_l0_watch(
    trend_state: Mapping[str, Any], *, approved_centers: object,
) -> list[dict[str, Any]]:
    """A local turn inside the active L1 core can only produce an L0 warning."""
    l1 = trend_state["l1"]
    center = l1.get("reference_center")
    tail = l1.get("active_tail")
    inner = (trend_state.get("l0") or {}).get("l0_structure") or {}
    if (
        not (l1.get("scope_boundary") or {}).get("verified")
        or l1.get("price_position") != "INSIDE_CENTER"
        or not isinstance(center, Mapping) or not _current_divergence_center(center, trend_state, approved_centers)
        or not isinstance(tail, Mapping) or inner.get("regime") != "SINGLE_CENTER_CONSOLIDATION"
        or not inner.get("broke_center_extreme")
    ):
        return []
    direction = segment_direction(tail)
    buy = direction == "down"
    start, end, zd, zg = _center_key(center)
    extreme = segment_low(tail) if buy else segment_high(tail)
    if (
        direction not in {"up", "down"} or None in (zd, zg, extreme)
        or not zd < extreme < zg or not _same_price(extreme, tail.get("p2"))
        or not _same_price(extreme, (inner.get("leaving_unit") or {}).get("p2"))
    ):
        return []
    return [_make_expectation(
        bsp_type="L0_PZBC_B" if buy else "L0_PZBC_S", side="buy" if buy else "sell",
        stage="WATCH_ZONE", formal_trend_bsp=False,
        headline_cn=f"L1 中枢内观察 L0 盘背{'买' if buy else '卖'}点，仅作提醒",
        watch_condition_cn="同一段内 L0 盘整背驰成立，等待端点分型确认。",
        invalidation_price=None, invalidation_rule_cn="离开当前 L1 中枢或背驰失效后撤销提醒。",
        watch_zone=[zd, zg], target_leg=tail, reference_center=center,
        anchor_evidence={"center_start": start, "center_end": end, "leg_start": _leg_start(tail),
                         "l0_entry": (inner.get("reference_unit") or {}).get("idx")},
        priority_hint=65,
    )]


def _evaluate_second_bsp_bounded_lookback(
    trend_state: Mapping[str, Any], *, first_anchors: Mapping[str, Any],
    level: str = "l1", closed_klines: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Bounded right-edge local lookback for 2B/2S (inspects only last 2–4 L1 legs).

    Require an actual online 1B/1S anchor and exact consecutive legs. Cold
    start without that evidence does not infer a first from a local pivot.
    """
    l1 = trend_state[level]
    recent_l1 = list(l1.get("recent_confirmed_segments") or [])
    if level == "l1" and trend_state.get("_second_predecessor"):
        recent_l1.insert(0, trend_state["_second_predecessor"])
    active_tail = l1.get("active_tail")
    latest = trend_state.get("latest_time")
    if not recent_l1 or not first_anchors:
        return []

    # Case A: active_tail IS the first pullback leg after (anchor -> departure)
    ref_center = l1.get("reference_center")
    c_start = as_int(ref_center.get("start_seg_idx"), -1) if ref_center is not None else -1
    c_end = as_int(ref_center.get("end_seg_idx"), -1) if ref_center is not None else -1

    if active_tail is not None:
        departure = recent_l1[-1]
        anchor = recent_l1[-2] if len(recent_l1) >= 2 else {}
        a_idx = as_int(anchor.get("idx"), -1)
        d_idx = as_int(departure.get("idx"), -1)
        # If both anchor and departure are internal members of the active center,
        # active_tail is the center's leaving leg (PZBC / 1B / 1S / 3B departure),
        # NOT a 2B/2S pullback off an internal center swing.
        both_inside_active_center = (
            c_start >= 0
            and c_end >= c_start
            and c_start <= a_idx <= c_end
            and c_start <= d_idx <= c_end
        )
        a_dir = segment_direction(anchor)
        d_dir = segment_direction(departure)
        t_dir = segment_direction(active_tail)

        first_return = (
            _next_leg(anchor, departure) and _next_leg(departure, active_tail)
            and anchor.get("is_sure") is True and departure.get("is_sure") is True
            and active_tail.get("is_sure") is False
            and all(parse_dt(a.get("t2")) is not None
                    and parse_dt(a["t2"]) == parse_dt(b.get("t1"))
                    and _same_price(a.get("p2"), b.get("p1"))
                    for a, b in ((anchor, departure), (departure, active_tail)))
        )
        if first_return and not both_inside_active_center and a_dir == "down" and d_dir == "up" and t_dir == "down" and _has_first_anchor(first_anchors, anchor, "1B", latest, level=level):
            anchor_low = segment_low(anchor)
            dep_high = segment_high(departure)
            pull_low = _closed_return_extreme(closed_klines, active_tail, "low", segment_low(active_tail))
            # Confirm anchor is a meaningful local low across the last 3–4 L1 segments
            window_lows = [segment_low(s) for s in recent_l1[-4:] if segment_low(s) is not None]
            is_local_bottom = anchor_low is not None and window_lows and anchor_low <= min(window_lows) + 1e-9
            if is_local_bottom and anchor_low is not None and dep_high is not None and pull_low is not None and dep_high > anchor_low:
                span = dep_high - anchor_low
                if pull_low > anchor_low:
                    return [
                        _make_expectation(
                            bsp_type="2B",
                            side="buy",
                            stage="WATCH_ZONE",
                            formal_trend_bsp=True,
                            headline_cn=f"正在盯【二买 2B】（首波回踩未破前低锚点 {anchor_low:g}，现低 {pull_low:g}）",
                            watch_condition_cn=f"首波回踩守住一买低点 {anchor_low:g}，等待 L0 背驰与端点底分型。",
                            invalidation_price=anchor_low,
                            invalidation_rule_cn=f"回踩最低价触及或跌破 {anchor_low:g}，正式二买失效",
                            watch_zone=[anchor_low, dep_high],
                            target_leg=active_tail,
                            reference_leg=anchor,
                            anchor_evidence={
                                "lookback_mode": "confirmed_live_first_and_first_return",
                                "anchor_seg_idx": anchor.get("idx"),
                                "anchor_low": anchor_low,
                                "departure_seg_idx": departure.get("idx"),
                            },
                            priority_hint=84,
                        )
                    ]
                # The 15% band only labels a double bottom. It never lowers the formal stop.
                overshoot = anchor_low - pull_low
                if overshoot <= 0.15 * span:
                    return [
                        _make_expectation(
                            bsp_type="2B",
                            side="buy",
                            stage="WAIT_STRUCTURE",
                            formal_trend_bsp=False,
                            headline_cn=f"双底观察，回踩 {pull_low:g} 已触及或跌破前低 {anchor_low:g}",
                            watch_condition_cn="仅观察双底，本次回踩不再确认二买。",
                            invalidation_price=anchor_low,
                            invalidation_rule_cn="触及前低即失去正式二买资格",
                            watch_zone=[round(anchor_low - 0.15 * span, 8), anchor_low],
                            target_leg=active_tail,
                            reference_leg=anchor,
                            anchor_evidence={
                                "lookback_mode": "bounded_right_edge_lesson21_double_bottom",
                                "anchor_seg_idx": anchor.get("idx"),
                                "anchor_low": anchor_low,
                                "departure_seg_idx": departure.get("idx"),
                            },
                            limited_break=True,
                            priority_hint=45,
                        )
                    ]
                return [
                    _make_expectation(
                        bsp_type="2B",
                        side="buy",
                        stage="INVALIDATED",
                        formal_trend_bsp=True,
                        headline_cn=f"二买 2B 已失效（回踩 {pull_low:g} 明显跌破前低锚点 {anchor_low:g}）",
                        watch_condition_cn="已破坏底部结构，停止等二买，转为向下趋势/新低背驰观察。",
                        invalidation_price=anchor_low,
                        invalidation_rule_cn=f"已跌破 {anchor_low:g}",
                        target_leg=active_tail,
                        reference_leg=anchor,
                        anchor_evidence={"anchor_seg_idx": anchor.get("idx"), "anchor_low": anchor_low,
                                         "departure_seg_idx": departure.get("idx")},
                        priority_hint=10,
                    )
                ]

        if first_return and not both_inside_active_center and a_dir == "up" and d_dir == "down" and t_dir == "up" and _has_first_anchor(first_anchors, anchor, "1S", latest, level=level):
            anchor_high = segment_high(anchor)
            dep_low = segment_low(departure)
            pull_high = _closed_return_extreme(closed_klines, active_tail, "high", segment_high(active_tail))
            window_highs = [segment_high(s) for s in recent_l1[-4:] if segment_high(s) is not None]
            is_local_top = anchor_high is not None and window_highs and anchor_high >= max(window_highs) - 1e-9
            if is_local_top and anchor_high is not None and dep_low is not None and pull_high is not None and anchor_high > dep_low:
                span = anchor_high - dep_low
                if pull_high < anchor_high:
                    return [
                        _make_expectation(
                            bsp_type="2S",
                            side="sell",
                            stage="WATCH_ZONE",
                            formal_trend_bsp=True,
                            headline_cn=f"正在盯【二卖 2S】（首波反弹未破前高锚点 {anchor_high:g}，现高 {pull_high:g}）",
                            watch_condition_cn=f"首波反弹低于一卖高点 {anchor_high:g}，等待 L0 背驰与端点顶分型。",
                            invalidation_price=anchor_high,
                            invalidation_rule_cn=f"反弹最高价触及或突破 {anchor_high:g}，正式二卖失效",
                            watch_zone=[dep_low, anchor_high],
                            target_leg=active_tail,
                            reference_leg=anchor,
                            anchor_evidence={
                                "lookback_mode": "confirmed_live_first_and_first_return",
                                "anchor_seg_idx": anchor.get("idx"),
                                "anchor_high": anchor_high,
                                "departure_seg_idx": departure.get("idx"),
                            },
                            priority_hint=84,
                        )
                    ]
                overshoot = pull_high - anchor_high
                if overshoot <= 0.15 * span:
                    return [
                        _make_expectation(
                            bsp_type="2S",
                            side="sell",
                            stage="WAIT_STRUCTURE",
                            formal_trend_bsp=False,
                            headline_cn=f"双顶观察，反弹 {pull_high:g} 已触及或突破前高 {anchor_high:g}",
                            watch_condition_cn="仅观察双顶，本次反弹不再确认二卖。",
                            invalidation_price=anchor_high,
                            invalidation_rule_cn="触及前高即失去正式二卖资格",
                            watch_zone=[anchor_high, round(anchor_high + 0.15 * span, 8)],
                            target_leg=active_tail,
                            reference_leg=anchor,
                            anchor_evidence={
                                "lookback_mode": "bounded_right_edge_lesson21_double_top",
                                "anchor_seg_idx": anchor.get("idx"),
                                "anchor_high": anchor_high,
                                "departure_seg_idx": departure.get("idx"),
                            },
                            limited_break=True,
                            priority_hint=45,
                        )
                    ]
                return [
                    _make_expectation(
                        bsp_type="2S",
                        side="sell",
                        stage="INVALIDATED",
                        formal_trend_bsp=True,
                        headline_cn=f"二卖 2S 已失效（反弹 {pull_high:g} 明显突破前高锚点 {anchor_high:g}）",
                        watch_condition_cn="已破坏顶部结构，停止等二卖，转为向上突破观察。",
                        invalidation_price=anchor_high,
                        invalidation_rule_cn=f"已突破 {anchor_high:g}",
                        target_leg=active_tail,
                        reference_leg=anchor,
                        anchor_evidence={"anchor_seg_idx": anchor.get("idx"), "anchor_high": anchor_high,
                                         "departure_seg_idx": departure.get("idx")},
                        priority_hint=10,
                    )
                ]

        if level == "l0":
            return []  # No opposite-side wait scenario in a directional scan.

        # Case B: active_tail IS the 1st departure leg right off a local bottom/top pivot!
        last_conf = recent_l1[-1]
        lc_dir = segment_direction(last_conf)
        if lc_dir == "down" and t_dir == "up" and _next_leg(last_conf, active_tail) and _has_first_anchor(first_anchors, last_conf, "1B", latest, level=level):
            anchor_low = segment_low(last_conf)
            window_lows = [segment_low(s) for s in recent_l1[-4:] if segment_low(s) is not None]
            if anchor_low is not None and window_lows and anchor_low <= min(window_lows) + 1e-9:
                return [
                    _make_expectation(
                        bsp_type="2B",
                        side="buy",
                        stage="WAIT_STRUCTURE",
                        formal_trend_bsp=True,
                        headline_cn=f"备选剧本：等【二买 2B】（正从已确认一买 {anchor_low:g} 首段反抽中）",
                        watch_condition_cn=f"等待首段上涨结束后的首次回踩，关注一买低点 {anchor_low:g}。二买仍须满足 L0 背驰及底层确认。",
                        invalidation_price=anchor_low,
                        invalidation_rule_cn=f"回踩触及或跌破 {anchor_low:g} 则二买落空",
                        target_leg=active_tail,
                        reference_leg=last_conf,
                        anchor_evidence={"anchor_seg_idx": last_conf.get("idx"), "anchor_low": anchor_low, "status": "in_first_rebound"},
                        priority_hint=52,
                    )
                ]
        if lc_dir == "up" and t_dir == "down" and _next_leg(last_conf, active_tail) and _has_first_anchor(first_anchors, last_conf, "1S", latest, level=level):
            anchor_high = segment_high(last_conf)
            window_highs = [segment_high(s) for s in recent_l1[-4:] if segment_high(s) is not None]
            if anchor_high is not None and window_highs and anchor_high >= max(window_highs) - 1e-9:
                return [
                    _make_expectation(
                        bsp_type="2S",
                        side="sell",
                        stage="WAIT_STRUCTURE",
                        formal_trend_bsp=True,
                        headline_cn=f"备选剧本：等【二卖 2S】（正从已确认一卖 {anchor_high:g} 首段回落中）",
                        watch_condition_cn=f"等待首段下跌结束后的首次反弹，关注一卖高点 {anchor_high:g}。二卖仍须满足 L0 背驰及底层确认。",
                        invalidation_price=anchor_high,
                        invalidation_rule_cn=f"反弹触及或突破 {anchor_high:g} 则二卖落空",
                        target_leg=active_tail,
                        reference_leg=last_conf,
                        anchor_evidence={"anchor_seg_idx": last_conf.get("idx"), "anchor_high": anchor_high, "status": "in_first_decline"},
                        priority_hint=52,
                    )
                ]

    return []


def _fuse_second_and_third(candidates, *, first_anchors, recent, closed_klines, level="l1"):
    """Lesson 21: test the first's own B, never substitute the current reference center."""
    out = []
    for item in candidates:
        out.append(item)
        code = item["bsp_type"]
        if (code not in ("2B", "2S") or item["stage"] != "WATCH_ZONE"
                or item.get("_limited_break") or not recent):
            continue
        evidence = item["anchor_evidence"]
        anchor = first_anchors.get("1" + code[-1]) or {}
        center = anchor.get("origin_center") or {}
        first, departure, target = item["_reference_leg"], recent[-1], item["_target_leg"]
        if not center or not first or not target:
            continue
        start, end, zd, zg = _center_key(center)
        if (start < 0 or end < start + 2 or zd is None or zg is None or zd >= zg
                or end + 1 != first.get("idx") or not _next_leg(first, departure)
                or not _next_leg(departure, target) or departure.get("is_sure") is not True
                or departure.get("idx") != evidence.get("departure_seg_idx")
                or evidence.get("anchor_seg_idx") != first.get("idx")
                or target.get("is_sure") is not False):
            continue
        if level == "l1":
            # The projector and original parent were both revalidated this poll.
            proof = evidence.get("first_return") or {}
            if (not anchor.get("proof_sha256") or proof.get("ordinal") != 1
                    or proof.get("departure_unit") != departure.get("source_final_unit_id")
                    or parse_dt(proof.get("departure_end")) != parse_dt(departure.get("t2"))
                    or not _same_price(proof.get("departure_price"), departure.get("p2"))):
                continue
        else:
            # Rebuild the saved stock center from the actual confirmed members.
            if end - start + 1 > len(recent):
                continue
            ids = list(range(start, end+1))
            if not _confirmed_members_match(dict(
                center, segment_count=len(ids), segment_indices=ids,
                core_segment_indices=ids[:3], parent_source_level_local_indices=ids,
            ), recent):
                continue
        buy = code == "2B"
        edge = zg if buy else zd
        origin, peak = as_float(first.get("p2")), as_float(departure.get("p2"))
        extreme = _closed_return_extreme(closed_klines, target, "low" if buy else "high",
                                         segment_low(target) if buy else segment_high(target))
        if None in (origin, peak, extreme):
            continue
        crossed = origin < zd < zg < peak if buy else origin > zg > zd > peak
        if not crossed or (extreme <= edge if buy else extreme >= edge):
            continue
        third = dict(center, leave_seg_idx=departure["idx"], return_extreme=extreme,
                     authority="verified_first_origin_center")
        label = "二三买合一" if buy else "二三卖合一"
        out[-1] = _make_expectation(
            bsp_type=code+"+3"+code[-1], side=item["side"], stage="WATCH_ZONE",
            formal_trend_bsp=True, headline_cn=f"{label}，首段突破原末中枢，首次回试守住 {edge:g}",
            watch_condition_cn=f"回试不得触及原末中枢边界 {edge:g}，等待下级背驰和端点确认。",
            invalidation_price=edge, invalidation_rule_cn=f"触及 {edge:g} 取消合一，单项独立判断",
            watch_zone=sorted((edge, peak)), target_leg=target, reference_leg=departure,
            reference_center=center, priority_hint=96,
            anchor_evidence={"merged_from": [code, "3"+code[-1]],
                             "second": dict(evidence, origin_center=dict(center)), "third": third},
        )
    return out


def _fallback_wait_expectation(trend_state: Mapping[str, Any]) -> dict[str, Any]:
    l1 = trend_state["l1"]
    boundary = l1.get("scope_boundary") or {}
    if boundary and (not boundary["verified"] or l1.get("scope_kind") in {
        "FORMING_L2_NO_L1_CENTER_YET", "FORMING_L2_L1_PARTITION_PENDING",
    }):
        return _make_expectation(
            bsp_type="WAIT", side="neutral", stage="WAIT_STRUCTURE", formal_trend_bsp=False,
            headline_cn=boundary["reason"], watch_condition_cn="等待当前 L2 的同段 L1 结构",
            invalidation_price=None, invalidation_rule_cn="不沿用旧 L2 的结构",
        )
    ref_center = l1.get("reference_center")
    rem9 = l1.get("remaining_segments_to_nine_upgrade")
    if ref_center is not None and l1.get("price_position") == "INSIDE_CENTER":
        zd, zg = as_float(ref_center.get("zd")), as_float(ref_center.get("zg"))
        rem_txt = f"（当前 {l1.get('reference_center_member_count')} 段，距 9 段升级还差 {rem9} 段）" if rem9 is not None else ""
        return _make_expectation(
            bsp_type="WAIT",
            side="neutral",
            stage="WAIT_STRUCTURE",
            formal_trend_bsp=False,
            headline_cn=f"中枢内震荡观望：暂无标准买卖点{rem_txt}",
            watch_condition_cn=f"价格处于 [{zd:g}, {zg:g}] 中枢内部，耐心等待明确向上突破 {zg:g}（等三买）或向下跌破 {zd:g}（等三卖/背驰）。",
            invalidation_price=None,
            invalidation_rule_cn="中枢内部来回拉锯期间不强行交易，避免频繁止损",
            watch_zone=[zd, zg] if zd is not None and zg is not None else None,
            reference_center=ref_center,
            priority_hint=30,
        )
    return _make_expectation(
        bsp_type="WAIT",
        side="neutral",
        stage="WAIT_STRUCTURE",
        formal_trend_bsp=False,
        headline_cn="走势初段/结构演化中：耐心等待中枢或明确回踩形成",
        watch_condition_cn="当前主级别 L1 尚未走出标准背驰段或离枢回踩结构，继续跟踪次级别 L0 演化。",
        invalidation_price=None,
        invalidation_rule_cn="结构未成型前保持观望",
        priority_hint=20,
    )


def build_current_bsp_expectations(
    trend_state: Mapping[str, Any], *, first_anchors: Mapping[str, Any] | None = None,
    approved_centers: object = None, closed_klines: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build Dimension 2 (现在的买卖点预期): ranked primary + secondary scripts."""
    raw_candidates: list[dict[str, Any]] = []
    raw_candidates.extend(_evaluate_first_or_pzbc(trend_state, approved_centers=approved_centers))
    raw_candidates.extend(_inside_center_l0_watch(trend_state, approved_centers=approved_centers))
    raw_candidates.extend(_evaluate_third_bsp(trend_state, approved_centers=approved_centers, closed_klines=closed_klines))
    seconds = _evaluate_second_bsp_bounded_lookback(
        trend_state, first_anchors=first_anchors or {}, closed_klines=closed_klines)
    for item in seconds:
        if item["stage"] == "WATCH_ZONE":
            departure = trend_state["l1"]["recent_confirmed_segments"][-1]
            proof = first_return_proof(
                trend_state.get("_return_projection"), item["_reference_leg"],
                departure, item["_target_leg"], trend_state)
            if proof:
                origin = {k: proof[k] for k in ("departure_end", "departure_price", "first_root")}
                first = "1" + item["bsp_type"][-1]
                track = (trend_state.get("_second_tracking") or {}).get(first) or {}
                if (track.get("return_origin") and track["return_origin"] != origin
                        and track.get("first_observed_at") == first_anchors[first]["observed_at"]):
                    item.update(stage="INVALIDATED", watch_zone=None, _priority_hint=10,
                                headline_cn="原首次回试起点已改变，结束本轮二类点跟踪。",
                                watch_condition_cn="等待下一次真实一类点。")
                else:
                    item["anchor_evidence"]["first_return"] = proof
            else:
                # Never bind a second or a combined point to a hand-labelled
                # L1 tail. Keep only the held first, without a proposed price.
                item.update(
                    stage="WAIT_STRUCTURE", formal_trend_bsp=False, watch_zone=None,
                    _priority_hint=40, _target_leg=None, _reference_leg=None,
                    headline_cn="等待正式划分核实首段反向走势和首次回试",
                    watch_condition_cn="不按局部低点或高点补算二类点。",
                )
                item["anchor_evidence"]["return_unverified"] = True
        raw_candidates.append(item)
    candidates = _fuse_second_and_third(
        raw_candidates, first_anchors=first_anchors or {},
        recent=trend_state["l1"].get("recent_confirmed_segments") or [], closed_klines=closed_klines,
    )

    if not candidates:
        candidates = [_fallback_wait_expectation(trend_state)]
    elif all(c["stage"] == "INVALIDATED" for c in candidates):
        candidates.append(_fallback_wait_expectation(trend_state))

    candidates.sort(key=lambda item: int(item.get("_priority_hint", 0)), reverse=True)
    primary = candidates[0]
    secondary = candidates[1:4]
    return {
        "primary": primary,
        "secondary": secondary,
        "all_candidates": candidates,
    }
