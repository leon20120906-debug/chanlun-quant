"""Dimension 1: Current Multi-Level Trend Type Analysis (现在的走势类型).

Produces a unified, always-on right-edge coordinate system across:
- Background higher levels (L3 / L2): trend vs consolidation + active phase
- Primary trading level (L1): active scope (only inside a forming L2),
  center count, trend vs single-center consolidation vs 9-segment upgrade
  proximity, latest price position vs [ZD, ZG], bounded local check for whether
  the reference center already completed a strict 3B/3S, and active L1 tail
- Sub-level (L0): L0 composition inside the current active L1 tail
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .common import (
    as_float,
    as_int,
    centers_relation,
    extract_level_data,
    fixed_origin_observation,
    parse_dt,
    segment_direction,
    segment_high,
    segment_low,
)
from .structure_analyzer import analyze_sublevel_structure


def _latest_same_parent_group(centers: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not centers:
        return []
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for pos, center in enumerate(centers):
        p_idx = as_int(center.get("parent_segment_idx"), -1)
        key = ("parent", p_idx) if p_idx >= 0 else ("solo", pos)
        groups.setdefault(key, []).append(dict(center))
    ordered = [
        sorted(group, key=lambda c: (as_int(c.get("start_seg_idx"), -1), as_int(c.get("center_idx"), -1)))
        for group in groups.values()
    ]
    return max(
        ordered,
        key=lambda g: (as_int(g[-1].get("end_seg_idx"), -1), len(g)),
        default=[],
    )


def _classify_center_group_regime(group: Sequence[Mapping[str, Any]]) -> tuple[str, str, str]:
    """Return (regime_code, direction, plain_cn_label)."""
    if not group:
        return "NO_CENTER", "", "暂无中枢（单边推进或走势初段）"
    if len(group) >= 2:
        rel = centers_relation(group[-2], group[-1])
        if rel == "up":
            return "UP_TREND", "up", f"上涨趋势（{len(group)} 个无重叠中枢）"
        if rel == "down":
            return "DOWN_TREND", "down", f"下跌趋势（{len(group)} 个无重叠中枢）"
        return "CENTER_EXPANSION", "", "中枢扩展/重叠震荡"
    c = group[0]
    seg_cnt = as_int(c.get("segment_count"), 3)
    if seg_cnt >= 7:
        return "CONSOLIDATION_NEAR_UPGRADE", c.get("parent_direction") or "", f"单中枢盘整（已 {seg_cnt} 段，临近 9 段升级）"
    return "CONSOLIDATION", c.get("parent_direction") or "", f"单中枢盘整（当前 {seg_cnt} 段）"


def _analyze_higher_level(
    level_data: Mapping[str, Any],
    *,
    level_name: str,
    latest_price: float | None,
) -> dict[str, Any]:
    segs = list(level_data.get("segments") or [])
    previews = list(level_data.get("preview_segments") or [])
    centers = list(level_data.get("centers") or [])
    preview_centers = list(level_data.get("preview_centers") or [])

    active_tail = previews[0] if previews else None
    last_confirmed = segs[-1] if segs else None
    current_dir = (
        segment_direction(active_tail)
        if active_tail is not None
        else (segment_direction(last_confirmed) if last_confirmed is not None else "")
    )

    # Prefer active preview centers if a forming higher-level walk already has one;
    # otherwise use the latest same-parent confirmed center group.
    active_centers = preview_centers if preview_centers else _latest_same_parent_group(centers)
    regime, trend_dir, regime_cn = _classify_center_group_regime(active_centers)
    ref_center = active_centers[-1] if active_centers else None

    if regime == "UP_TREND":
        phase = "ADVANCE" if current_dir == "up" else "PULLBACK" if current_dir == "down" else "UNKNOWN"
        phase_cn = "顺势上涨段" if phase == "ADVANCE" else "趋势回调段" if phase == "PULLBACK" else "方向待定"
    elif regime == "DOWN_TREND":
        phase = "DECLINE" if current_dir == "down" else "REBOUND" if current_dir == "up" else "UNKNOWN"
        phase_cn = "顺势下跌段" if phase == "DECLINE" else "趋势反弹段" if phase == "REBOUND" else "方向待定"
    elif regime in {"CONSOLIDATION", "CONSOLIDATION_NEAR_UPGRADE", "CENTER_EXPANSION"}:
        phase = "OSCILLATION_UP" if current_dir == "up" else "OSCILLATION_DOWN" if current_dir == "down" else "UNKNOWN"
        phase_cn = "中枢向上段" if phase == "OSCILLATION_UP" else "中枢向下段" if phase == "OSCILLATION_DOWN" else "方向待定"
    else:
        phase = "ADVANCE" if current_dir == "up" else "DECLINE" if current_dir == "down" else "UNKNOWN"
        phase_cn = "向上推进段" if current_dir == "up" else "向下推进段" if current_dir == "down" else "暂无数据"

    pos_to_center = "UNKNOWN"
    if ref_center is not None and latest_price is not None:
        zd, zg = as_float(ref_center.get("zd")), as_float(ref_center.get("zg"))
        if zd is not None and zg is not None:
            pos_to_center = (
                "ABOVE_CENTER" if latest_price > zg
                else "BELOW_CENTER" if latest_price < zd
                else "INSIDE_CENTER"
            )

    return {
        "level": level_name,
        "available": bool(segs or previews or centers),
        "regime": regime,
        "regime_cn": regime_cn,
        "trend_direction": trend_dir,
        "current_direction": current_dir,
        "phase": phase,
        "phase_cn": phase_cn,
        "is_forming_tail": active_tail is not None,
        "position_to_last_center": pos_to_center,
        "confirmed_center_count": len(active_centers),
        "reference_center": (
            {
                "name": ref_center.get("name"),
                "zd": ref_center.get("zd"),
                "zg": ref_center.get("zg"),
                "dd": ref_center.get("dd"),
                "gg": ref_center.get("gg"),
                "segment_count": ref_center.get("segment_count"),
                "watch_only": ref_center.get("watch_only"),
            }
            if ref_center is not None
            else None
        ),
        "active_segment": (
            {
                "name": active_tail.get("name"),
                "direction": current_dir,
                "t1": active_tail.get("t1"),
                "t2": active_tail.get("t2"),
                "p1": active_tail.get("p1"),
                "p2": active_tail.get("p2"),
                "is_sure": False,
            }
            if active_tail is not None
            else (
                {
                    "name": last_confirmed.get("name"),
                    "direction": current_dir,
                    "t1": last_confirmed.get("t1"),
                    "t2": last_confirmed.get("t2"),
                    "p1": last_confirmed.get("p1"),
                    "p2": last_confirmed.get("p2"),
                    "is_sure": True,
                }
                if last_confirmed is not None
                else None
            )
        ),
    }


def _check_local_center_prior_third_bsp(
    center: Mapping[str, Any] | None,
    l1_segments: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """O(1) bounded right-edge check: did THIS reference center already have a strict 3B/3S?

    Replaces scanning full historical 3B/3S lists while preventing duplicate
    3B/3S alerts on a second/third pullback after the first 3B/3S already formed.
    """
    if center is None:
        return {"has_prior_third_bsp": False, "prior_type": "", "leave_seg": None, "return_seg": None}
    end_idx = as_int(center.get("end_seg_idx"), -1)
    zd = as_float(center.get("zd"))
    zg = as_float(center.get("zg"))
    if end_idx < 0 or zd is None or zg is None:
        return {"has_prior_third_bsp": False, "prior_type": "", "leave_seg": None, "return_seg": None}

    by_idx = {as_int(seg.get("idx"), -1): seg for seg in l1_segments}
    leave_seg = by_idx.get(end_idx + 1)
    return_seg = by_idx.get(end_idx + 2)
    if leave_seg is None or return_seg is None:
        return {
            "has_prior_third_bsp": False,
            "prior_type": "",
            "leave_seg": leave_seg,
            "return_seg": return_seg,
        }

    leave_dir = segment_direction(leave_seg)
    ret_dir = segment_direction(return_seg)
    ret_low = segment_low(return_seg)
    ret_high = segment_high(return_seg)
    leave_high = segment_high(leave_seg)
    leave_low = segment_low(leave_seg)

    # Strict V66 non-touch rule: 3B requires ret_low > zg; 3S requires ret_high < zd
    if (
        leave_dir == "up"
        and ret_dir == "down"
        and leave_high is not None
        and leave_high > zg
        and ret_low is not None
        and ret_low > zg
    ):
        return {
            "has_prior_third_bsp": True,
            "prior_type": "3B",
            "leave_seg": leave_seg,
            "return_seg": return_seg,
        }
    if (
        leave_dir == "down"
        and ret_dir == "up"
        and leave_low is not None
        and leave_low < zd
        and ret_high is not None
        and ret_high < zd
    ):
        return {
            "has_prior_third_bsp": True,
            "prior_type": "3S",
            "leave_seg": leave_seg,
            "return_seg": return_seg,
        }
    return {
        "has_prior_third_bsp": False,
        "prior_type": "",
        "leave_seg": leave_seg,
        "return_seg": return_seg,
    }


def _leg_clock(row: Mapping[str, Any], k: str):
    return row.get(k + "_dt") or parse_dt(row.get(k))


def _inside_leg(row: Mapping[str, Any], start, end) -> bool:
    t1, t2 = _leg_clock(row, "t1"), _leg_clock(row, "t2")
    return bool(start is not None and end is not None and
                t1 is not None and t2 is not None and start <= t1 < t2 <= end)


def _same_price(left: object, right: object) -> bool:
    a, b = as_float(left), as_float(right)
    return a is not None and b is not None and abs(a - b) <= 1e-8


def _continuous_l0_pair(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return bool(
        _leg_clock(left, "t2") == _leg_clock(right, "t1")
        and _same_price(left.get("p2"), right.get("p1"))
        and segment_direction(left) in {"up", "down"}
        and segment_direction(right) in {"up", "down"}
        and segment_direction(left) != segment_direction(right)
    )


def _select_active_l1_scope(
    l1_data: Mapping[str, Any],
    l2_data: Mapping[str, Any],
    *,
    latest_time: str,
) -> dict[str, Any]:
    """Previous L2 is context only. Current evidence is [forming start, as-of]."""
    confirmed_l2 = list(l2_data.get("segments") or [])
    pending_l2 = next(iter(l2_data.get("preview_segments") or []), None)
    previous = confirmed_l2[-1] if confirmed_l2 else None
    start = _leg_clock(pending_l2, "t1") if pending_l2 else None
    extremum = _leg_clock(pending_l2, "t2") if pending_l2 else None
    cutoff = parse_dt(latest_time)
    p_end = as_float(previous.get("p2")) if previous else None
    p_start = as_float(pending_l2.get("p1")) if pending_l2 else None
    anchored = bool(
        pending_l2 and previous and start and extremum and cutoff
        and start < extremum <= cutoff
        and _leg_clock(previous, "t2") == start
        and p_end is not None and p_start is not None and abs(p_end - p_start) <= 1e-9
        and {segment_direction(previous), segment_direction(pending_l2)} == {"up", "down"}
    )
    l1_segs = list(l1_data.get("segments") or [])
    previews = list(l1_data.get("preview_segments") or [])
    start_idx = as_int(pending_l2.get("source_start_segment_idx"), -1) if pending_l2 else -1

    def member(leg):
        return anchored and _inside_leg(leg, start, cutoff) and (
            start_idx < 0 or as_int(leg.get("idx"), -1) >= start_idx
        )
    # Do not promote an older same-parent preview if the actual right edge is outside.
    active_tail = previews[0] if previews and member(previews[0]) else None
    scoped = [leg for leg in l1_segs if member(leg)]
    ids = {as_int(x.get("idx"), -1) for x in scoped}
    if active_tail:
        ids.add(as_int(active_tail.get("idx"), -1))
    all_centers = [*(l1_data.get("centers") or []), *(l1_data.get("preview_centers") or [])]
    groups = {}
    for center in all_centers:
        a, b = (as_int(center.get(k), -1) for k in ("start_seg_idx", "end_seg_idx"))
        if a < 0 or b < a or b - a + 1 > len(ids) or not all(j in ids for j in range(a, b + 1)):
            continue
        t1 = center.get("start_dt") or parse_dt(center.get("start_time"))
        t2 = center.get("end_dt") or parse_dt(center.get("end_time"))
        if (t1 is not None and not start <= t1 <= cutoff) or (t2 is not None and not start <= t2 <= cutoff):
            continue
        old = groups.get(a)
        rank = lambda c: (as_int(c.get("end_seg_idx"), -1), bool(c.get("is_sure") and not c.get("watch_only")))
        if old is None or rank(center) > rank(old):
            groups[a] = center
    active_group = sorted(groups.values(), key=lambda c: (as_int(c.get("end_seg_idx"), -1), as_int(c.get("start_seg_idx"), -1)))
    if not pending_l2:
        scope_kind = "NO_FORMING_L2"
        reason = "没有可分析的生成中 L2；已确认 L2 仅作背景"
    elif not anchored:
        scope_kind = "UNVERIFIED_FORMING_L2_START"
        reason = "生成中 L2 起点未能与前一已确认 L2 转折对上"
    elif active_group:
        scope_kind = "FORMING_L2_WITH_LIVE_L1_CENTER" if active_group[-1].get("watch_only") else "FORMING_L2_WITH_CONFIRMED_L1_CENTER"
        reason = "仅使用生成中 L2 起点至当前收盘的同段结构"
    else:
        scope_kind = "FORMING_L2_NO_L1_CENTER_YET"
        reason = "生成中 L2 内尚无可核实归属的 L1 中枢，不沿用上一段中枢"
    return {
        "scope_kind": scope_kind,
        "scope_direction": segment_direction(pending_l2) if anchored else "",
        "scope_boundary": {
            "verified": anchored, "reason": reason, "start": start, "as_of": cutoff,
            "extremum_time": extremum, "l2_index": pending_l2.get("idx") if pending_l2 else None,
            "l1_member_indices": sorted(ids), "excluded_center_count": len(all_centers) - len(active_group),
        },
        "active_centers": active_group,
        "reference_center": active_group[-1] if active_group else None,
        "active_l1_tail": active_tail,
        "recent_l1_segments": scoped,
    }


def _extract_l0_inside_active_l1(
    l0_data: Mapping[str, Any],
    *,
    active_l1_tail: Mapping[str, Any] | None,
    last_confirmed_l1: Mapping[str, Any] | None,
    cutoff=None,
) -> dict[str, Any]:
    l0_segs = list(l0_data.get("segments") or [])
    l0_previews = list(l0_data.get("preview_segments") or [])
    # Preserve the producer's lane order so gaps or duplicates stay visible.
    all_l0_tail = [*l0_segs, *l0_previews]
    target_l1 = active_l1_tail if active_l1_tail is not None else last_confirmed_l1
    if target_l1 is None:
        return {
            "target_l1_is_forming": False,
            "l0_segments": [],
            "l0_count": 0,
            "has_internal_l0_center": False,
            "internal_l0_center": None,
            "terminal_l0": None,
            "observed_terminal_l0": None,
            "post_target_l0_segments": [],
            "target_endpoint_bound": False,
            "source_contiguous_to_target": False,
            "intermediate_sources_confirmed": False,
            "post_target_source_contiguous": False,
            "post_target_extreme_broken": False,
            "target_evidence_eligible": False,
        }

    t1_dt = _leg_clock(target_l1, "t1")
    target_t2 = _leg_clock(target_l1, "t2")
    t2_dt = cutoff if active_l1_tail is not None else target_t2
    in_scope = [
        seg for seg in all_l0_tail if _inside_leg(seg, t1_dt, t2_dt)
        and (active_l1_tail is not None or seg.get("is_sure") is True)
    ]
    target_direction = segment_direction(target_l1)
    target_price = as_float(target_l1.get("p2"))
    endpoint_positions = [
        pos for pos, seg in enumerate(in_scope)
        if _leg_clock(seg, "t2") == target_t2
        and _same_price(seg.get("p2"), target_price)
        and segment_direction(seg) == target_direction
        and _same_price(
            seg.get("p2"),
            segment_low(seg) if target_direction == "down" else segment_high(seg),
        )
    ]
    target_pos = endpoint_positions[-1] if endpoint_positions else None
    candidate = in_scope[: target_pos + 1] if target_pos is not None else []
    starts_at_target = bool(
        candidate
        and _leg_clock(candidate[0], "t1") == t1_dt
        and _same_price(candidate[0].get("p1"), target_l1.get("p1"))
    )
    source_contiguous = bool(
        starts_at_target
        and all(_continuous_l0_pair(left, right) for left, right in zip(candidate, candidate[1:]))
    )
    inside = candidate if source_contiguous else []
    post_target = (
        in_scope[target_pos + 1 :]
        if source_contiguous and target_pos is not None
        else []
    )
    observed_terminal = in_scope[-1] if in_scope else None
    intermediate_confirmed = bool(
        inside and all(seg.get("is_sure") is True for seg in inside[:-1])
    )
    post_contiguous = bool(
        inside
        and (
            not post_target
            or (
                _continuous_l0_pair(inside[-1], post_target[0])
                and all(
                    _continuous_l0_pair(left, right)
                    for left, right in zip(post_target, post_target[1:])
                )
            )
        )
    )
    post_extremes = [
        segment_low(seg) if target_direction == "down" else segment_high(seg)
        for seg in post_target
    ]
    post_extreme_broken = bool(
        target_price is not None
        and any(
            value is not None
            and (value < target_price if target_direction == "down" else value > target_price)
            for value in post_extremes
        )
    )
    target_eligible = bool(
        inside and intermediate_confirmed and post_contiguous and not post_extreme_broken
        and all((segment_low(row) >= target_price if target_direction == "down"
                 else segment_high(row) <= target_price) for row in inside)
    )

    # Lightweight internal L0 3-segment overlap center check inside this L1 leg
    internal_center = None
    if len(inside) >= 4:
        # Look for the latest valid 3-segment core (indices i..i+2 with an entry leg before it)
        for i in range(len(inside) - 3, 0, -1):
            triple = inside[i : i + 3]
            lows = [segment_low(s) for s in triple]
            highs = [segment_high(s) for s in triple]
            if any(v is None for v in lows) or any(v is None for v in highs):
                continue
            zd = max(lows)  # type: ignore[type-var]
            zg = min(highs)  # type: ignore[type-var]
            if zd < zg:
                internal_center = {
                    "start_seg_idx": triple[0]["idx"],
                    "end_seg_idx": triple[-1]["idx"],
                    "zd": round(zd, 8),
                    "zg": round(zg, 8),
                    "dd": round(min(lows), 8),  # type: ignore[type-var]
                    "gg": round(max(highs), 8),  # type: ignore[type-var]
                }
                break

    return {
        "target_l1_is_forming": active_l1_tail is not None,
        "l0_segments": inside,
        "l0_count": len(inside),
        "has_internal_l0_center": internal_center is not None,
        "internal_l0_center": internal_center,
        "terminal_l0": inside[-1] if inside else None,
        "observed_terminal_l0": observed_terminal,
        "post_target_l0_segments": post_target,
        "target_endpoint_bound": bool(inside),
        "source_contiguous_to_target": source_contiguous,
        "intermediate_sources_confirmed": intermediate_confirmed,
        "post_target_source_contiguous": post_contiguous,
        "post_target_extreme_broken": post_extreme_broken,
        "target_evidence_eligible": target_eligible,
    }


def analyze_current_trend_state(
    bundle: Mapping[str, Any],
    *,
    latest_price: float | None = None,
    latest_time: str = "",
) -> dict[str, Any]:
    """Build Dimension 1 (现在的走势类型) strictly from right-edge slices."""
    l0_data = extract_level_data(bundle, "L0", max_tail_segments=None, max_tail_centers=8)
    l1_data = extract_level_data(bundle, "L1", max_tail_segments=None, max_tail_centers=None)
    l2_data = extract_level_data(bundle, "L2", max_tail_segments=16, max_tail_centers=8)
    l3_data = extract_level_data(bundle, "L3", max_tail_segments=12, max_tail_centers=6)

    # Resolve latest price if caller did not pass it explicitly
    if latest_price is None:
        for pool in (
            l0_data["preview_segments"],
            l0_data["segments"],
            l1_data["preview_segments"],
            l1_data["segments"],
        ):
            if pool and pool[-1].get("p2") is not None:
                latest_price = as_float(pool[-1].get("p2"))
                if not latest_time:
                    latest_time = str(pool[-1].get("t2") or "")
                break

    l3_ctx = _analyze_higher_level(l3_data, level_name="L3", latest_price=latest_price)
    l2_ctx = _analyze_higher_level(l2_data, level_name="L2", latest_price=latest_price)

    # A common box can survive multiple incompatible L2 cuts. Keep it out
    # of all decision inputs, including original-first anchor revalidation.
    previews = l1_data["preview_centers"]
    display_only = [c for c in previews if c.get("watch_reason") == "r4f_common_watch_only"]
    if display_only:
        l1_data["preview_centers"] = [
            c for c in previews if c.get("watch_reason") != "r4f_common_watch_only"
        ]
    scope = _select_active_l1_scope(l1_data, l2_data, latest_time=latest_time)
    observation = ((bundle.get("levels") or {}).get("L1") or {}).get("r4f_center_observation") or {}
    boundary = scope["scope_boundary"]
    confirmed_ids = [r["idx"] for r in scope["recent_l1_segments"] if r.get("is_sure") is True]
    note = {}
    if (observation and boundary["verified"] and not scope["active_centers"] and confirmed_ids
            and observation.get("parent_idx") == boundary["l2_index"]
            and observation.get("start") == confirmed_ids[0] and observation.get("end") == confirmed_ids[-1]):
        boxes = [
            {k: c[k] for k in ("start_seg_idx", "end_seg_idx", "zd", "zg")}
            for c in display_only if c.get("parent_segment_idx") == boundary["l2_index"]
            and c.get("is_sure") is False and c.get("watch_only") is True
            and c.get("eligible_for_leave_based_bsp") is False
            and c.get("parent_source_level_local_indices") == confirmed_ids
        ]
        note = {**observation, "boxes": boxes}
        scope["scope_kind"] = "FORMING_L2_L1_PARTITION_PENDING"
        boundary["reason"] = (
            f"L2 划分待确认，{len(boxes)} 个共同 L1 中枢仅供观察，不作为买卖点依据"
            if boxes else "L2 划分待确认，候选 L1 中枢归属尚未确定"
        )
    active_centers = scope["active_centers"]
    ref_center = scope["reference_center"]
    active_tail = scope["active_l1_tail"]
    recent_l1 = scope["recent_l1_segments"]
    last_confirmed_l1 = recent_l1[-1] if recent_l1 else None

    l1_regime, l1_trend_dir, l1_regime_cn = _classify_center_group_regime(active_centers)
    if note:
        l1_regime_cn = "中枢归属待确认"
    current_l1_dir = (
        segment_direction(active_tail)
        if active_tail is not None
        else (segment_direction(last_confirmed_l1) if last_confirmed_l1 is not None else "")
    )

    # Price position vs reference L1 center [ZD, ZG]
    price_pos = "NO_CENTER"
    price_pos_cn = "暂无参考中枢"
    if note:
        price_pos_cn = boundary["reason"]
    if ref_center is not None and latest_price is not None:
        zd, zg = as_float(ref_center.get("zd")), as_float(ref_center.get("zg"))
        if zd is not None and zg is not None:
            if latest_price > zg:
                price_pos = "ABOVE_CENTER"
                price_pos_cn = f"在中枢上沿 ZG ({zg:g}) 上方"
            elif latest_price < zd:
                price_pos = "BELOW_CENTER"
                price_pos_cn = f"在中枢下沿 ZD ({zd:g}) 下方"
            else:
                price_pos = "INSIDE_CENTER"
                price_pos_cn = f"在中枢区间 [{zd:g}, {zg:g}] 内部震荡"

    prior_3bsp = _check_local_center_prior_third_bsp(ref_center, recent_l1)

    # 9-segment upgrade proximity
    ref_seg_cnt = as_int(ref_center.get("segment_count"), 0) if ref_center is not None else 0
    remaining_to_9 = max(0, 9 - ref_seg_cnt) if ref_center is not None else None

    # Lesson-49 style unified position code
    if ref_center is None:
        lesson49_state = "NO_REFERENCE_CENTER"
    elif price_pos == "INSIDE_CENTER":
        lesson49_state = "INSIDE_CENTER_EXTENSION"
    elif price_pos == "ABOVE_CENTER":
        lesson49_state = (
            "ABOVE_CENTER_AFTER_THIRD_BUY"
            if prior_3bsp["prior_type"] == "3B"
            else "ABOVE_CENTER_WITHOUT_THIRD_BUY"
        )
    elif price_pos == "BELOW_CENTER":
        lesson49_state = (
            "BELOW_CENTER_AFTER_THIRD_SELL"
            if prior_3bsp["prior_type"] == "3S"
            else "BELOW_CENTER_WITHOUT_THIRD_SELL"
        )
    else:
        lesson49_state = "UNKNOWN"

    l0_inside = _extract_l0_inside_active_l1(
        l0_data,
        active_l1_tail=active_tail,
        last_confirmed_l1=last_confirmed_l1,
        cutoff=parse_dt(latest_time),
    )
    l0_structure = analyze_sublevel_structure(
        l0_inside["l0_segments"],
        target_direction=current_l1_dir,
        unit_label="L0",
    )

    dir_cn = {"up": "向上", "down": "向下"}.get(current_l1_dir, "方向未明")
    summary_cn = (
        f"大级别 L2：{l2_ctx['regime_cn']}（当前走{l2_ctx['phase_cn']}）；"
        f"主级别 L1：{l1_regime_cn}，当前为{dir_cn}{'生成中' if active_tail else '已完成'}段，{price_pos_cn}；"
        f"次级别 L0：{l0_structure['regime_cn']}（{l0_structure['terminal_role_cn']}）。"
    )

    return {
        "latest_price": latest_price,
        "latest_time": latest_time,
        "fixed_origin_observation_levels": [
            level for level in ("L0", "L1")
            if fixed_origin_observation((bundle.get("levels") or {}).get(level) or {})
        ],
        "summary_cn": summary_cn,
        "l3": l3_ctx,
        "l2": l2_ctx,
        "l1": {
            **({"center_observation": note} if note else {}),
            "scope_kind": scope["scope_kind"],
            "scope_boundary": scope["scope_boundary"],
            "scope_direction": scope["scope_direction"],
            "regime": l1_regime,
            "regime_cn": l1_regime_cn,
            "trend_direction": l1_trend_dir,
            "current_direction": current_l1_dir,
            "active_center_count": len(active_centers),
            "active_centers": active_centers,
            "reference_center": ref_center,
            "reference_center_member_count": ref_seg_cnt,
            "remaining_segments_to_nine_upgrade": remaining_to_9,
            "price_position": price_pos,
            "price_position_cn": price_pos_cn,
            "lesson49_state": lesson49_state,
            "prior_third_bsp_on_reference_center": {
                "has_prior_third_bsp": prior_3bsp["has_prior_third_bsp"],
                "prior_type": prior_3bsp["prior_type"],
            },
            "active_tail": active_tail,
            "recent_confirmed_segments": recent_l1,
        },
        "_l0_source": l0_data,
        "_l1_source": l1_data,
        "_last_complete_l2": l2_data["segments"][-1] if l2_data["segments"] else None,
        "l0": {
            "target_l1_is_forming": l0_inside["target_l1_is_forming"],
            "l0_count_inside_current_l1": l0_inside["l0_count"],
            "has_internal_l0_center": bool(l0_structure["center_count"] > 0 or l0_inside["has_internal_l0_center"]),
            "internal_l0_center": (
                l0_structure["centers"][-1]
                if l0_structure["centers"]
                else l0_inside["internal_l0_center"]
            ),
            "l0_structure": l0_structure,
            "l0_segments_inside_current_l1": l0_inside["l0_segments"],
            "terminal_l0": l0_inside["terminal_l0"],
            "observed_terminal_l0": l0_inside["observed_terminal_l0"],
            "post_target_l0_segments": l0_inside["post_target_l0_segments"],
            "target_endpoint_bound": l0_inside["target_endpoint_bound"],
            "source_contiguous_to_target": l0_inside["source_contiguous_to_target"],
            "intermediate_sources_confirmed": l0_inside["intermediate_sources_confirmed"],
            "post_target_source_contiguous": l0_inside["post_target_source_contiguous"],
            "post_target_extreme_broken": l0_inside["post_target_extreme_broken"],
            "target_evidence_eligible": l0_inside["target_evidence_eligible"],
            "recent_l0_segments": l0_data["segments"][-24:],
            "preview_l0_segments": l0_data["preview_segments"],
        },
    }
