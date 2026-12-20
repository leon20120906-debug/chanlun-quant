"""Dimension 3: Strict 3-Layer Interval Nesting Ladder (一步步区间套到买卖点).

Drills top-down from higher-level context down to the exact right-edge K-line
fractal and MACD evidence in 5 explicit, human-readable stages:
  Step 1: L2/L3 Higher-Level Context (大级别顺逆势背景)
  Step 2: L1 Primary Structure & Outer MACD (主级别走势与外层力度)
  Step 3: L0 Sub-Level Full Trend Type & Divergence (L0 完整走势类型 + 中枢离开背驰)
  Step 4: Terminal L0 Internal Stroke Center & Pen Divergence (末段 L0 内部笔中枢与笔背驰)
  Step 5: K-line Fractal with MACD context (底/顶分型与柱值参考)

Compare the target's own lower-level legs and bind the endpoint fractal.
The histogram's last tick and oscillator lines are diagnostics.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from chan_bsp.macd import (
    completed_leg_directional_macd_area_proxy,
    evaluate_center_zero_axis_pullback,
    strict_segment_macd_divergence,
)

from .common import (
    as_float,
    as_int,
    compute_interval_macd_metrics,
    evidence_cutoff,
    parse_dt,
    segment_direction,
    segment_high,
    segment_low,
)
from .structure_analyzer import analyze_sublevel_structure
from .trend_state import _extract_l0_inside_active_l1, _inside_leg, _leg_clock
from .expectations import _closed_return_extreme, _first_center_identity, _same_price


_FIRST_TYPES = frozenset({"1B", "1S"})
_L1_PZBC = frozenset({"PZBC_B", "PZBC_S"})
_L0_PZBC = frozenset({"L0_PZBC_B", "L0_PZBC_S"})
_REVERSAL_TYPES = _FIRST_TYPES | _L1_PZBC
_PULLBACK_TYPES = frozenset({"2B", "2S", "3B", "3S", "2B+3B", "2S+3S"})


def _step(
    step_no: int,
    level_label: str,
    status: str,
    title_cn: str,
    detail_cn: str,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "step": step_no,
        "level": level_label,
        "status": status,  # PASS | WARN | WAIT | FAIL | UNAVAILABLE
        "title_cn": title_cn,
        "detail_cn": detail_cn,
        "evidence": dict(evidence or {}),
    }


def _evaluate_step1_higher_level(
    trend_state: Mapping[str, Any],
    expectation: Mapping[str, Any],
) -> dict[str, Any]:
    l2 = trend_state["l2"]
    l3 = trend_state["l3"]
    side = expectation.get("side", "neutral")

    if not l2.get("available"):
        return _step(1, "L2/L3 大级别", "UNAVAILABLE", "大级别数据不足", "尚未获取到有效 L2 结构数据。")

    scope = trend_state["l1"].get("scope_boundary") or {}
    if scope:
        start, stop = scope.get("start"), scope.get("as_of")
        return _step(1, "生成中 L2 · L1 走势范围",
                     "PASS" if scope.get("verified") else "WAIT",
                     scope["reason"],
                     f"分析边界：{start or '未核实'} → {stop or '未核实'}；前一 L2 仅作背景。",
                     dict(scope))
    trend_dir = l2.get("trend_direction", "")
    curr_dir = l2.get("current_direction", "")
    l3_note = f"（L3：{l3['regime_cn']}）" if l3.get("available") else ""

    if side == "neutral":
        return _step(
            1,
            "L2/L3 大级别",
            "WAIT",
            f"L2 {l2['regime_cn']}",
            f"当前大级别走{l2['phase_cn']}{l3_note}，等待主级别给出明确方向。",
            {"l2_regime": l2["regime"], "l2_phase": l2["phase"]},
        )

    expected_dir = "up" if side == "buy" else "down"
    if trend_dir == expected_dir or (not trend_dir and curr_dir == expected_dir):
        return _step(
            1,
            "L2/L3 大级别",
            "PASS",
            f"顺大势（L2 {l2['regime_cn']} / {l2['phase_cn']}）",
            f"交易方向与大级别一致{l3_note}，仓位权重偏高。",
            {"relation": "aligned", "l2_regime": l2["regime"], "l2_phase": l2["phase"]},
        )
    if trend_dir in {"up", "down"} and trend_dir != expected_dir:
        return _step(
            1,
            "L2/L3 大级别",
            "WARN",
            f"逆大势博弈（L2 {l2['regime_cn']} / {l2['phase_cn']}）",
            f"大级别主趋势与本次预期相反{l3_note}，可作为转折或反弹/回调博弈，但须轻仓快出。",
            {"relation": "opposed", "l2_regime": l2["regime"], "l2_phase": l2["phase"]},
        )
    return _step(
        1,
        "L2/L3 大级别",
        "WARN",
        f"大级别震荡中性（L2 {l2['regime_cn']} / {l2['phase_cn']}）",
        f"大级别未形成单边压制{l3_note}，按本级别结构正常执行。",
        {"relation": "neutral", "l2_regime": l2["regime"], "l2_phase": l2["phase"]},
    )


def _evaluate_step2_l1_structure(
    expectation: Mapping[str, Any],
    *,
    macd_rows: Sequence[Mapping[str, Any]],
    level: str = "L1",
) -> dict[str, Any]:
    stage = expectation["stage"]
    bsp_type = expectation["bsp_type"]
    side = expectation["side"]
    target_leg = expectation.get("_target_leg")
    ref_leg = expectation.get("_reference_leg")
    ref_center = expectation.get("_reference_center")

    if stage == "INVALIDATED":
        return _step(2, "L1 主级别", "FAIL", f"{bsp_type} 结构已失效", expectation["headline_cn"])
    if stage == "WAIT_STRUCTURE":
        return _step(2, "L1 主级别", "WAIT", f"等待 {bsp_type} 结构到位", expectation["watch_condition_cn"])

    if (expectation.get("anchor_evidence") or {}).get("current_return"):
        return _step(2, "当下回试", "WAIT", "主级别尚在生成", "独立核对下级回试，不提前划定上级走势。")

    # The exported ladder can also be called directly with a detached expectation.
    if level == "L1" and bsp_type in {"2B", "2S", "2B+3B", "2S+3S"}:
        anchor = expectation.get("anchor_evidence") or {}
        proof = (anchor.get("second") or anchor).get("first_return") or {}
        if (not target_leg or target_leg.get("is_sure") is not False
                or proof.get("source") != "v70_selected_l0_partition"
                or proof.get("level") != "L1" or proof.get("ordinal") != 1
                or parse_dt(proof.get("departure_end")) != _leg_clock(target_leg, "t1")
                or parse_dt(proof.get("endpoint_time")) != _leg_clock(target_leg, "t2")
                or not _same_price(proof.get("departure_price"), target_leg.get("p1"))
                or not _same_price(proof.get("endpoint_price"), target_leg.get("p2"))):
            return _step(2, "L1 主级别", "WAIT", "首次回试未核实", "等待同级首段反向走势与当前回试对应。")

    if bsp_type in {"2B+3B", "2S+3S"}:
        anchor = expectation.get("anchor_evidence") or {}
        second, third = anchor.get("second") or {}, anchor.get("third") or {}
        buy = side == "buy"
        edge = as_float(third.get("zg" if buy else "zd"))
        extreme = as_float(third.get("return_extreme"))
        peak = as_float((ref_leg or {}).get("p2"))
        if (not ref_leg or not ref_center or not target_leg or None in (edge, peak, extreme)
                or third.get("authority") != "verified_first_origin_center"
                or second.get("origin_center") != _first_center_identity(third)
                or second.get("origin_center") != _first_center_identity(ref_center)
                or third.get("leave_seg_idx") != second.get("departure_seg_idx")
                or third.get("leave_seg_idx") != ref_leg.get("idx")
                or ref_leg.get("is_sure") is not True
                or not _same_price(peak, target_leg.get("p1"))
                or _leg_clock(ref_leg, "t2") != _leg_clock(target_leg, "t1")
                or (min(peak, extreme) <= edge if buy else max(peak, extreme) >= edge)):
            return _step(2, "原中枢", "WAIT", "二三合一依据不足", "需首段直接突破原末中枢且首次回试不触边。")

    evidence: dict[str, Any] = {"bsp_type": bsp_type, "invalidation_price": expectation.get("invalidation_price")}
    if bsp_type not in _REVERSAL_TYPES:
        return _step(2, "L1 主级别", "PASS", f"{bsp_type} 已进入观察区", expectation["headline_cn"], evidence)

    first = bsp_type in _FIRST_TYPES
    direction = "down" if side == "buy" else "up"
    name = "趋势背驰" if first else "盘整背驰"

    def waiting(reason: str) -> dict[str, Any]:
        return _step(2, "L1 主级别", "WAIT", f"L1 {name}未确认", reason, evidence)

    if (
        not ref_leg or not target_leg or not ref_center or ref_leg.get("is_sure") is not True
        or segment_direction(ref_leg) != direction or segment_direction(target_leg) != direction
    ):
        return waiting("缺少与当前离开段同向、已确认的 L1 进入段。")
    extreme = segment_low if side == "buy" else segment_high
    previous, current = extreme(ref_leg), extreme(target_leg)
    if previous is None or current is None or not (current < previous if side == "buy" else current > previous):
        return waiting("L1 离开段尚未突破同向进入段极值。")

    # Only the last center separates these two adjacent legs. Its own time
    # range excludes both legs, even when compact input omits center times.
    left = _leg_clock(ref_leg, "t2")
    right = _leg_clock(target_leg, "t1")
    if (
        left is None or right is None or left >= right
        or (ref_center.get("start_dt") or parse_dt(ref_center.get("start_time")) or left) != left
        or (ref_center.get("end_dt") or parse_dt(ref_center.get("end_time")) or right) != right
    ):
        return waiting("L1 中枢与进入、离开段的起止时间不连贯。")
    ref_m = compute_interval_macd_metrics(
        macd_rows, t1_dt=_leg_clock(ref_leg, "t1"), t2_dt=left, require_full_span=True,
    )
    tgt_m = compute_interval_macd_metrics(
        macd_rows, t1_dt=right, t2_dt=_leg_clock(target_leg, "t2"), require_full_span=True,
    )
    if not ref_m.get("available") or not tgt_m.get("available"):
        return waiting("L1 进入段或离开段的 MACD 数据不完整。")
    proxy = completed_leg_directional_macd_area_proxy(ref_m, tgt_m, direction=direction)
    area_key = "negative_area" if side == "buy" else "positive_area"
    shrink = proxy.get("macd_area_shrink") is True
    evidence["outer_l1_macd"] = {
        "ref_area": ref_m[area_key], "curr_area": tgt_m[area_key], "area_shrink": shrink,
    }
    area = f"同向柱面积 {ref_m[area_key]:.2f} → {tgt_m[area_key]:.2f}"
    if first:
        center_m = compute_interval_macd_metrics(macd_rows, t1_dt=left, t2_dt=right, require_full_span=True)
        zero = evaluate_center_zero_axis_pullback(ref_m, [center_m], direction=direction)
        evidence["center_zero_axis_pullback"] = zero
    if not shrink:
        return waiting(f"L1 {area}，未满足严格缩小条件。")
    if level == "L0":
        strength = strict_segment_macd_divergence(ref_m, tgt_m, direction=direction)
        evidence["strict_macd_divergence"] = strength.get("strict_macd_divergence") is True
    note = "，仅作盘背提示" if not first else (
        "，后中枢内黄白线已回抽零轴附近" if zero and zero.get("passed") else "，零轴回抽未见明显佐证")
    return _step(2, "L1 主级别", "PASS", f"L1 {name}成立", f"{area}{note}。", evidence)


def _evaluate_step3_l0_nesting(
    trend_state: Mapping[str, Any],
    expectation: Mapping[str, Any],
    *,
    macd_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if expectation["stage"] in {"INVALIDATED", "WAIT_STRUCTURE"} or expectation["side"] == "neutral":
        return _step(3, "L0 次级别走势", "WAIT", "等待主级别就位后再钻取 L0", "当前主级别尚未进入目标观察区。")

    side = expectation["side"]
    exp_dir = "down" if side == "buy" else "up"
    target_gate = trend_state["l0"]
    if target_gate.get("target_evidence_eligible") is False:
        evidence = {
            key: target_gate.get(key)
            for key in (
                "target_endpoint_bound",
                "source_contiguous_to_target",
                "intermediate_sources_confirmed",
                "post_target_source_contiguous",
                "post_target_extreme_broken",
                "target_evidence_eligible",
            )
        }
        return _step(
            3, "L0 次级别走势", "WAIT", "L0 目标端点证据不完整",
            "当前 L1 极值尚未取得连续、同价同刻且未被后续新极值破坏的 L0 来源。",
            evidence,
        )
    return _strict_inner_step(
        trend_state["l0"].get("l0_segments_inside_current_l1") or [],
        direction=exp_dir, macd_rows=macd_rows, unit_label="L0",
    )


def _first_departure_check(candidate, units, inner, bars):
    """Lesson 37. Only inspect the children already bound to c, up to its extreme."""
    buy = candidate["bsp_type"] == "1B"
    center = candidate.get("_reference_center") or {}
    edge = as_float(center.get("zd" if buy else "zg"))
    ev = inner["evidence"]
    proof = {"edge": edge, "inner_centers": ev.get("l0_center_count", 0),
             "required_return": "3S" if buy else "3B", "passed": False}
    if proof["inner_centers"] < 2:
        return proof, "离开段内部还没有两个下级中枢。"
    if edge is None:
        return proof, "缺少原后中枢的边界。"
    direction = "down" if buy else "up"
    for i, (leg, ret) in enumerate(zip(units, units[1:])):
        if segment_direction(leg) != direction:
            continue
        end = as_float(leg.get("p2"))
        if end is None:
            break
        if (end >= edge if buy else end <= edge):
            continue
        # Never skip a touch and promote a later, more favorable retest.
        until = _leg_clock(ret, "t2")
        if until is None:
            break
        extreme = _closed_return_extreme(bars, ret, "high" if buy else "low",
                                         segment_high(ret) if buy else segment_low(ret), until=until)
        proof.update(leave_pos=i, return_pos=i+1, return_extreme=extreme)
        if (leg.get("is_sure") is not True or ret.get("is_sure") is not True
                or segment_direction(ret) != ("up" if buy else "down")
                or _leg_clock(leg, "t2") is None or _leg_clock(leg, "t2") != _leg_clock(ret, "t1")
                or not _same_price(end, ret.get("p1")) or extreme is None):
            break
        if (extreme >= edge if buy else extreme <= edge):
            return proof, "首次回试触及或返回原后中枢。"
        proof["passed"] = True
        return proof, "离开段内有两个以上下级中枢，首次回试未触及原后中枢。"
    return proof, "缺少已确认且紧邻的离开和首次回试。"


def _post_target_kline_extreme_broken(
    rows: Sequence[Mapping[str, Any]],
    *,
    target: Mapping[str, Any] | None,
    side: str,
) -> bool:
    if not isinstance(target, Mapping) or side not in {"buy", "sell"}:
        return False
    target_time = _leg_clock(target, "t2")
    target_price = as_float(target.get("p2"))
    if target_time is None or target_price is None:
        return False
    field = "low" if side == "buy" else "high"
    for row in rows:
        opened = row.get("_dt") or parse_dt(row.get("time") or row.get("datetime"))
        value = as_float(row.get(field))
        if opened is None or opened <= target_time or value is None:
            continue
        if (side == "buy" and value < target_price) or (side == "sell" and value > target_price):
            return True
    return False


def _strict_inner_step(
    units: Sequence[Mapping[str, Any]], *, direction: str,
    macd_rows: Sequence[Mapping[str, Any]], unit_label: str,
) -> dict[str, Any]:
    """One strict price and MACD test for the immediate children of the active leg."""
    exp_dir = direction
    side = "buy" if direction == "down" else "sell"
    l0_inside = list(units)
    l0_struct = analyze_sublevel_structure(l0_inside, target_direction=exp_dir, unit_label=unit_label)
    regime = l0_struct["regime"]
    role = l0_struct["terminal_role"]
    base_ev: dict[str, Any] = {
        "l0_count": l0_struct["unit_count"],
        "l0_regime": regime,
        "l0_regime_cn": l0_struct["regime_cn"],
        "l0_center_count": l0_struct["center_count"],
        "l0_centers": l0_struct["centers"],
        "terminal_role": role,
        "short_path_eligible": False,
        "inside_center_chop": role == "INSIDE_CENTER_OSCILLATION",
    }

    if not l0_inside:
        return _step(3, "L0 次级别走势", "WAIT", "当前 L1 内部尚无 L0 线段", "等待次级别 L0 走出结构。", base_ev)

    if regime == "SINGLE_UNIT":
        return _step(
            3,
            "L0 次级别走势",
            "WAIT",
            f"仅 {l0_struct['unit_count']} 根 L0，缺少两段可比较的同向走势",
            "等待当前 L1 内形成可比较的 L0 走势。笔背驰只作预警。",
            base_ev,
        )

    if role == "INSIDE_CENTER_OSCILLATION":
        return _step(
            3,
            "L0 次级别走势",
            "WAIT",
            f"{l0_struct['regime_cn']}：仍在 L0 中枢内震荡",
            f"{l0_struct['terminal_role_cn']}，尚未出现次级别离开段背驰，继续等待。",
            base_ev,
        )

    prev_l0 = l0_struct.get("reference_unit")
    curr_l0 = l0_struct.get("leaving_unit")
    if (
        prev_l0 is None or curr_l0 is None
        or prev_l0.get("is_sure") is not True
        or segment_direction(prev_l0) != exp_dir or segment_direction(curr_l0) != exp_dir
    ):
        return _step(
            3,
            "L0 次级别走势",
            "WAIT",
            f"{l0_struct['regime_cn']}（尚缺前后可比 L0 离开段）",
            "继续等待次级别走出明确的进入段与离开段对比。",
            base_ev,
        )

    prev_m = compute_interval_macd_metrics(
        macd_rows,
        t1_dt=prev_l0.get("t1_dt") or parse_dt(prev_l0.get("t1")),
        t2_dt=prev_l0.get("t2_dt") or parse_dt(prev_l0.get("t2")),
        require_full_span=True,
    )
    curr_m = compute_interval_macd_metrics(
        macd_rows,
        t1_dt=curr_l0.get("t1_dt") or parse_dt(curr_l0.get("t1")),
        t2_dt=curr_l0.get("t2_dt") or parse_dt(curr_l0.get("t2")),
        require_full_span=True,
    )
    if not prev_m.get("available") or not curr_m.get("available"):
        return _step(
            3,
            "L0 次级别走势",
            "UNAVAILABLE",
            f"{l0_struct['regime_cn']}，但缺少匹配 K 线 MACD",
            "无法对比次级别 L0 力度，请传入覆盖该时间段的闭合 K 线。",
            base_ev,
        )

    area_key = "negative_area" if exp_dir == "down" else "positive_area"
    prev_area = float(prev_m[area_key])
    curr_area = float(curr_m[area_key])
    prev_ext = segment_low(prev_l0) if side == "buy" else segment_high(prev_l0)
    curr_ext = segment_low(curr_l0) if side == "buy" else segment_high(curr_l0)
    if prev_ext is None or curr_ext is None:
        return _step(3, "L0 次级别走势", "UNAVAILABLE", "缺少 L0 价格极值", "无法确认是否创新高或新低。", base_ev)
    # Breaking a center alone cannot substitute for extending the reference leg.
    price_extended = (
        (curr_ext < prev_ext if side == "buy" else curr_ext > prev_ext)
        and (not l0_struct["center_count"] or l0_struct["broke_center_extreme"])
    )
    strict_div = strict_segment_macd_divergence(prev_m, curr_m, direction=exp_dir)
    area_proxy = completed_leg_directional_macd_area_proxy(prev_m, curr_m, direction=exp_dir)

    hist_tail = curr_m.get("hist_tail") or []
    rolled_over = False
    if len(hist_tail) >= 2:
        rolled_over = (
            abs(hist_tail[-1]) < abs(hist_tail[-2])
            if (exp_dir == "down" and hist_tail[-2] < 0) or (exp_dir == "up" and hist_tail[-2] > 0)
            else False
        )
    two_x_warning = bool(
        price_extended
        and not curr_l0.get("is_sure", False)
        and rolled_over
        and prev_area > 0.0
        and (2.0 * curr_area < prev_area)
    )

    ev = {
        **base_ev,
        "prev_l0_idx": prev_l0.get("idx"),
        "curr_l0_idx": curr_l0.get("idx"),
        "curr_l0_is_sure": bool(curr_l0.get("is_sure", False)),
        "price_extended": price_extended,
        "reference_extreme": prev_ext,
        "current_extreme": curr_ext,
        **{key: strict_div[key] for key in (
            "dif_divergence", "dea_divergence", "previous_leg_dif_extreme", "current_leg_dif_extreme",
            "previous_leg_dea_extreme", "current_leg_dea_extreme",
        ) if key in strict_div},
        "prev_area": prev_area,
        "curr_area": curr_area,
        "strict_macd_divergence": bool(strict_div.get("strict_macd_divergence")),
        "area_shrink": bool(area_proxy.get("macd_area_shrink")),
        "lesson24_2x_early_warning": two_x_warning,
        "higher_low_or_lower_high": not price_extended,
    }

    ev["divergence_confirmed"] = bool(price_extended and ev["area_shrink"])
    if ev["divergence_confirmed"]:
        ev["divergence_kind"] = {
            "SINGLE_CENTER_CONSOLIDATION": "consolidation",
            "TWO_CENTER_TREND": "trend",
        }.get(regime, "same_direction_legs")
        return _step(
            3,
            "L0 次级别走势",
            "PASS",
            f"{l0_struct['regime_cn']}，同向柱面积 {prev_area:.2f} → {curr_area:.2f}",
            f"{l0_struct['terminal_role_cn']}，可比段同向柱面积缩小。"
            + ("DIF 或 DEA 同步减弱。" if ev["strict_macd_divergence"] else "黄白线没有同步减弱。"),
            ev,
        )
    if not price_extended:
        return _step(
            3,
            "L0 次级别走势",
            "WARN",
            f"{l0_struct['regime_cn']}：末段未创新极值（{prev_ext:g} vs {curr_ext:g}）",
            "L0 末段须越过可比前段及已有中枢的同向极值。单凭笔转折和分型不能触发。",
            ev,
        )
    return _step(
        3,
        "L0 次级别走势",
        "WAIT",
        f"{l0_struct['regime_cn']}：离开段动能未背驰（{prev_area:.2f} → {curr_area:.2f}）",
        "次级别仍在释放主方向动能，耐心等待衰减。",
        ev,
    )


def _match_strokes_in_span(
    terminal_source: Mapping[str, Any] | None,
    *,
    start_dt: datetime | None,
    end_dt: datetime | None,
) -> tuple[list[dict[str, Any]], bool]:
    """Extract strokes belonging to [start_dt, end_dt] and detect truncation."""
    if not isinstance(terminal_source, Mapping):
        return [], False
    raw_strokes = terminal_source.get("strokes")
    if not isinstance(raw_strokes, list) or not raw_strokes:
        return [], False

    parsed: list[dict[str, Any]] = []
    earliest_stroke_dt: datetime | None = None
    for row in raw_strokes:
        if not isinstance(row, Mapping):
            continue
        t1_dt = parse_dt(row.get("t1"))
        t2_dt = parse_dt(row.get("t2"))
        if t1_dt is not None and (earliest_stroke_dt is None or t1_dt < earliest_stroke_dt):
            earliest_stroke_dt = t1_dt
        item = dict(row)
        item["t1_dt"] = t1_dt
        item["t2_dt"] = t2_dt
        parsed.append(item)

    truncated = bool(
        start_dt is not None
        and earliest_stroke_dt is not None
        and earliest_stroke_dt > start_dt
    )
    if start_dt is None:
        return parsed[-11:], truncated

    matched = [
        s for s in parsed
        if s["t1_dt"] is not None
        and s["t1_dt"] >= start_dt
        and (end_dt is None or s["t2_dt"] is None or s["t2_dt"] <= end_dt)
    ]
    if not matched:
        matched = [s for s in parsed if s["t2_dt"] is not None and s["t2_dt"] >= start_dt]
    return matched, truncated


def _evaluate_step4_stroke_nesting(
    trend_state: Mapping[str, Any],
    expectation: Mapping[str, Any],
    *,
    terminal_source: Mapping[str, Any] | None,
    macd_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if expectation["stage"] in {"INVALIDATED", "WAIT_STRUCTURE"} or expectation["side"] == "neutral":
        return _step(4, "末段 L0 内部笔结构", "WAIT", "等待上级结构到位后再拆笔中枢", "当前无需钻取底层笔。")

    if not isinstance(terminal_source, Mapping) or not terminal_source.get("strokes"):
        return _step(
            4,
            "末段 L0 内部笔结构",
            "UNAVAILABLE",
            "未提供底层笔数据",
            "需要 Rust 原生笔数据才能拆解末段 L0 内部笔中枢与笔背驰。",
        )

    side = expectation["side"]
    exp_dir = "down" if side == "buy" else "up"
    terminal_l0 = trend_state["l0"].get("terminal_l0")
    l0_t1 = (terminal_l0.get("t1_dt") or parse_dt(terminal_l0.get("t1"))) if terminal_l0 else None

    strokes, truncated = _match_strokes_in_span(terminal_source, start_dt=l0_t1, end_dt=None)
    trunc_note = "（注意：输入笔窗口偏窄，更早笔被截断）" if truncated else ""
    if not strokes:
        return _step(
            4,
            "末段 L0 内部笔结构",
            "WAIT",
            "末段 L0 内未匹配到独立笔",
            f"等待底层走出完整笔结构{trunc_note}。",
            {"truncated": truncated},
        )

    # Full stroke-center analysis inside the terminal L0 segment!
    pen_struct = analyze_sublevel_structure(strokes, target_direction=exp_dir, unit_label="笔")
    pen_regime = pen_struct["regime"]
    pen_role = pen_struct["terminal_role"]
    last_stroke_turned = bool(pen_struct["last_unit_reversed"])

    pen_div_passed = False
    pen_area_shrink = False
    prev_area = None
    curr_area = None
    pen_extended = bool(pen_struct["broke_center_extreme"])

    ref_stroke = pen_struct.get("reference_unit")
    leave_stroke = pen_struct.get("leaving_unit")
    if ref_stroke is not None and leave_stroke is not None and pen_role != "INSIDE_CENTER_OSCILLATION":
        p_ext = segment_low(ref_stroke) if side == "buy" else segment_high(ref_stroke)
        c_ext = segment_low(leave_stroke) if side == "buy" else segment_high(leave_stroke)
        pen_extended = bool(
            pen_extended
            or (
                p_ext is not None
                and c_ext is not None
                and (c_ext < p_ext if side == "buy" else c_ext > p_ext)
            )
        )
        pm = compute_interval_macd_metrics(macd_rows, t1_dt=ref_stroke["t1_dt"], t2_dt=ref_stroke["t2_dt"])
        cm = compute_interval_macd_metrics(macd_rows, t1_dt=leave_stroke["t1_dt"], t2_dt=leave_stroke["t2_dt"])
        if pm.get("available") and cm.get("available"):
            area_key = "negative_area" if exp_dir == "down" else "positive_area"
            prev_area, curr_area = float(pm[area_key]), float(cm[area_key])
            pen_area_shrink = curr_area < prev_area
            sd = strict_segment_macd_divergence(pm, cm, direction=exp_dir)
            pen_div_passed = bool(pen_extended and (sd.get("strict_macd_divergence") or pen_area_shrink))

    ev = {
        "stroke_count_in_terminal_l0": pen_struct["unit_count"],
        "pen_regime": pen_regime,
        "pen_regime_cn": pen_struct["regime_cn"],
        "pen_center_count": pen_struct["center_count"],
        "pen_centers": pen_struct["centers"],
        "pen_terminal_role": pen_role,
        "last_stroke_turned": last_stroke_turned,
        "pen_extended": pen_extended,
        "pen_area_shrink": pen_area_shrink,
        "prev_pen_area": prev_area,
        "curr_pen_area": curr_area,
        "truncated": truncated,
    }

    if pen_role == "INSIDE_CENTER_OSCILLATION":
        return _step(
            4,
            "末段 L0 内部笔结构",
            "WAIT",
            f"{pen_struct['regime_cn']}：仍在笔中枢内震荡",
            f"{pen_struct['terminal_role_cn']}，等待离开笔走出背驰{trunc_note}。",
            ev,
        )
    if pen_div_passed and last_stroke_turned:
        return _step(
            4,
            "末段 L0 内部笔结构",
            "PASS",
            f"{pen_struct['regime_cn']} + 离开笔背驰且已出反向转折笔（{prev_area:.2f} → {curr_area:.2f}）",
            f"末段 L0 内共 {pen_struct['unit_count']} 笔，笔中枢离开段动能显著衰竭且最新一笔已反转{trunc_note}。",
            ev,
        )
    if pen_div_passed:
        return _step(
            4,
            "末段 L0 内部笔结构",
            "PASS",
            f"{pen_struct['regime_cn']} + 离开笔背驰（{prev_area:.2f} → {curr_area:.2f}）",
            f"末段 L0 内共 {pen_struct['unit_count']} 笔，离开笔创新极值但力度萎缩，紧盯第 5 层分型确认{trunc_note}。",
            ev,
        )
    if last_stroke_turned:
        return _step(
            4,
            "末段 L0 内部笔结构",
            "WARN",
            f"{pen_struct['regime_cn']}：已出反向转折笔（暂未见笔背驰）",
            f"末段 L0 内共 {pen_struct['unit_count']} 笔，最新一笔已反抽但缺少离开笔背驰，不单独作为反转类抄底依据{trunc_note}。",
            ev,
        )
    return _step(
        4,
        "末段 L0 内部笔结构",
        "WAIT",
        f"{pen_struct['regime_cn']}（共 {pen_struct['unit_count']} 笔，暂未背驰）",
        f"{pen_struct['terminal_role_cn']}，继续等待底层笔衰竭{trunc_note}。",
        ev,
    )


def _evaluate_step5_fractal_and_macd_trigger(
    expectation: Mapping[str, Any],
    *,
    terminal_source: Mapping[str, Any] | None,
    tail_klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    max_fractal_age_bars: int | None = None,
    endpoint_contract: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if expectation["stage"] in {"INVALIDATED", "WAIT_STRUCTURE"} or expectation["side"] == "neutral":
        return _step(5, "K线分型与MACD", "WAIT", "未到最终触发步", "等待上级结构与次级别到位。")

    side = expectation["side"]
    want_fractal = "bottom" if side == "buy" else "top"
    latest_close = as_float(tail_klines[-1].get("close")) if tail_klines else None
    latest_bar_idx = as_int(tail_klines[-1].get("_global_bar_idx"), len(tail_klines) - 1) if tail_klines else -1

    macd_rolling = False
    last_hist = None
    prev_hist = None
    if len(macd_rows) >= 2:
        last_hist = as_float(macd_rows[-1].get("macd"))
        prev_hist = as_float(macd_rows[-2].get("macd"))
        if last_hist is not None and prev_hist is not None:
            macd_rolling = (last_hist > prev_hist) if side == "buy" else (last_hist < prev_hist)

    fractals = (terminal_source or {}).get("fractals") if isinstance(terminal_source, Mapping) else None
    matched_fractal = None
    fractal_age_bars = None
    extreme_held = False
    endpoint_matched = False
    required_price = as_float((endpoint_contract or {}).get("price"))
    required_time = parse_dt((endpoint_contract or {}).get("time"))
    contract_valid = (endpoint_contract or {}).get("valid") is True
    cutoff = evidence_cutoff(terminal_source or {}, parse_dt(tail_klines[-1].get("time"))) if tail_klines else None
    if isinstance(fractals, list) and fractals and tail_klines:
        for frac in reversed(fractals):
            if not isinstance(frac, Mapping):
                continue
            if str(frac.get("type") or "").lower() != want_fractal:
                continue
            if frac.get("confirmed") is not True:
                continue
            mid = frac.get("middle") if isinstance(frac.get("middle"), Mapping) else {}
            frac_price = as_float(mid.get("low") if side == "buy" else mid.get("high"))
            formed_time = parse_dt(frac.get("formed_at_time"))
            middle_start = parse_dt(mid.get("time_begin"))
            middle_end = parse_dt(mid.get("time_end"))
            if frac_price is None or formed_time is None or cutoff is None or formed_time > cutoff:
                continue
            if endpoint_contract is not None and not (
                contract_valid and required_price is not None and required_time is not None
                and _same_price(frac_price, required_price)
                and middle_start is not None and middle_end is not None
                and middle_start <= required_time <= middle_end <= formed_time
            ):
                continue
            age = None
            if formed_time is not None:
                for back_i in range(len(tail_klines) - 1, -1, -1):
                    k_dt = tail_klines[back_i].get("_dt") or parse_dt(tail_klines[back_i].get("time"))
                    if k_dt is not None and k_dt <= formed_time:
                        age = (len(tail_klines) - 1) - back_i
                        break
            if age is None or (max_fractal_age_bars is not None and age > max_fractal_age_bars):
                continue
            held = True
            if frac_price is not None and age >= 0:
                recent_bars = tail_klines[max(0, len(tail_klines) - 1 - age) :]
                for bar in recent_bars:
                    c = as_float(bar.get("close"))
                    if c is None:
                        continue
                    if (side == "buy" and c < frac_price) or (side == "sell" and c > frac_price):
                        held = False
                        break
            candidate = {
                "type": want_fractal,
                "price": frac_price,
                "formed_at_time": str(frac.get("formed_at_time") or ""),
                "age_bars": age,
                "extreme_held": held,
            }
            matched_fractal, fractal_age_bars, extreme_held = candidate, age, held
            endpoint_matched = endpoint_contract is not None
            break

    ev = {
        "want_fractal": want_fractal,
        "matched_fractal": matched_fractal,
        "macd_rolling": macd_rolling,
        "last_hist": last_hist,
        "prev_hist": prev_hist,
        "latest_close": latest_close,
        "latest_bar_idx": latest_bar_idx,
        "endpoint_contract": dict(endpoint_contract or {}),
        "endpoint_matched": endpoint_matched,
    }
    frac_cn = "底分型" if side == "buy" else "顶分型"

    if matched_fractal is not None and extreme_held:
        return _step(
            5,
            "K线分型与MACD",
            "PASS",
            f"端点{frac_cn}已收盘确认，极值 {matched_fractal['price']:g} 守住",
            f"{frac_cn}确认于 {matched_fractal['formed_at_time']}。"
            + ("MACD 柱同步转向。" if macd_rolling else "MACD 柱尚未同步转向。"),
            ev,
        )
    if macd_rolling:
        return _step(
            5,
            "K线分型与MACD",
            "WAIT",
            f"MACD 柱子已开始收敛，等待确认{frac_cn}",
            f"动能已有缓和，但最右端尚未收出有效{frac_cn}（或前分型已被跌破/突破）。",
            ev,
        )
    return _step(
        5,
        "K线分型与MACD",
        "WAIT",
        f"尚未出现有效{frac_cn}",
        f"继续等待 K 线止跌/滞涨信号，不提前抢跑。",
        ev,
    )


def build_interval_nesting_ladder(
    trend_state: Mapping[str, Any],
    expectation: Mapping[str, Any],
    *,
    tail_klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    terminal_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate each setup using its own L0 evidence and terminal fractal."""
    scope = trend_state["l1"].get("scope_boundary")
    target = expectation.get("_target_leg")
    window = {}
    terminal = trend_state["l0"].get("terminal_l0")
    if scope and expectation["stage"] == "WATCH_ZONE" and isinstance(target, Mapping):
        cutoff = scope.get("as_of")
        start = _leg_clock(target, "t1")
        forming = target.get("is_sure") is not True
        end = cutoff if forming else _leg_clock(target, "t2")
        if not _inside_leg(target, scope.get("start"), cutoff):
            start = end = None
        local = _extract_l0_inside_active_l1(
            trend_state.get("_l0_source") or {},
            active_l1_tail=target if forming and start is not None else None,
            last_confirmed_l1=target if not forming and start is not None else None,
            cutoff=cutoff,
        )
        kline_extreme_broken = _post_target_kline_extreme_broken(
            tail_klines, target=target, side=str(expectation.get("side") or ""),
        )
        if kline_extreme_broken:
            local = {
                **local,
                "post_target_extreme_broken": True,
                "target_evidence_eligible": False,
            }
        terminal = local["terminal_l0"]
        observed_terminal = local.get("observed_terminal_l0")
        l0_start = _leg_clock(terminal or observed_terminal, "t1") if (terminal or observed_terminal) else None
        # Pen strength belongs to the L0 unit that reaches the L1 target
        # extreme. Later counter-moves may confirm or invalidate that endpoint,
        # but they cannot enlarge the strength interval.
        l0_end = _leg_clock(terminal, "t2") if terminal else None
        trend_state = dict(trend_state, l0={
            **trend_state["l0"],
            "terminal_l0": terminal,
            "l0_segments_inside_current_l1": local["l0_segments"],
            "target_endpoint_bound": local["target_endpoint_bound"],
            "source_contiguous_to_target": local["source_contiguous_to_target"],
            "intermediate_sources_confirmed": local["intermediate_sources_confirmed"],
            "post_target_source_contiguous": local["post_target_source_contiguous"],
            "post_target_extreme_broken": local["post_target_extreme_broken"],
            "target_evidence_eligible": local["target_evidence_eligible"],
        })
        # The right bar may confirm a merged fractal after the target time.
        raw = terminal_source if isinstance(terminal_source, Mapping) else {}
        as_of_close = evidence_cutoff(raw, cutoff)
        strokes = [
            r for r in raw.get("strokes") or []
            if terminal is not None and isinstance(r, Mapping) and _inside_leg(r, l0_start, l0_end)
        ]
        fractals = []
        for f in raw.get("fractals") or []:
            if not isinstance(f, Mapping):
                continue
            mid = f.get("middle") or {}
            left = f.get("left") or {}
            t0 = parse_dt(left.get("time_begin")) if isinstance(left, Mapping) else None
            a = parse_dt(mid.get("time_begin")) if isinstance(mid, Mapping) else None
            b = parse_dt(mid.get("time_end")) if isinstance(mid, Mapping) else None
            confirmed = parse_dt(f.get("formed_at_time"))
            if terminal is not None and all(x is not None for x in (l0_start, l0_end, t0, a, b, confirmed, as_of_close)) and (
                l0_start <= t0 <= a <= l0_end <= b <= confirmed <= as_of_close
            ):
                fractals.append(f)
        terminal_source = dict(raw, strokes=strokes, fractals=fractals)
        window = {
            "target_start": start, "target_end": end,
            "terminal_l0_start": l0_start, "terminal_l0_end": l0_end,
            "target_endpoint_bound": local["target_endpoint_bound"],
            "source_contiguous_to_target": local["source_contiguous_to_target"],
            "intermediate_sources_confirmed": local["intermediate_sources_confirmed"],
            "post_target_source_contiguous": local["post_target_source_contiguous"],
            "post_target_extreme_broken": local["post_target_extreme_broken"],
            "target_evidence_eligible": local["target_evidence_eligible"],
            "same_l0_stroke_count": len(strokes), "same_l0_fractal_count": len(fractals),
        }
    side = str(expectation.get("side") or "")
    target_price = as_float((target or {}).get("p2")) if isinstance(target, Mapping) else None
    terminal_price = as_float((terminal or {}).get("p2")) if isinstance(terminal, Mapping) else None
    target_extreme = (
        segment_low(target) if side == "buy" else segment_high(target)
    ) if isinstance(target, Mapping) and side in {"buy", "sell"} else None
    terminal_extreme = (
        segment_low(terminal) if side == "buy" else segment_high(terminal)
    ) if isinstance(terminal, Mapping) and side in {"buy", "sell"} else None
    target_time = _leg_clock(target, "t2") if isinstance(target, Mapping) else None
    terminal_time = _leg_clock(terminal, "t2") if isinstance(terminal, Mapping) else None
    endpoint_contract = {
        "valid": bool(
            target_price is not None and terminal_price is not None
            and target_extreme is not None and terminal_extreme is not None
            and target_time is not None and terminal_time is not None
            and _same_price(target_price, target_extreme)
            and _same_price(terminal_price, terminal_extreme)
            and _same_price(target_price, terminal_price)
            and target_time == terminal_time
        ),
        "price": target_price,
        "time": target_time.isoformat(sep=" ") if target_time is not None else None,
    }

    s1 = _evaluate_step1_higher_level(trend_state, expectation)
    s2 = _evaluate_step2_l1_structure(expectation, macd_rows=macd_rows)
    s3 = _evaluate_step3_l0_nesting(trend_state, expectation, macd_rows=macd_rows)
    if expectation["bsp_type"] in _FIRST_TYPES and s2["status"] == "PASS":
        proof, reason = _first_departure_check(
            expectation, trend_state["l0"].get("l0_segments_inside_current_l1") or [], s3, tail_klines)
        s2["evidence"]["first_departure"] = proof
        if not proof["passed"]:
            s2.update(status="WAIT", title_cn="一类点离开结构未确认", detail_cn=reason)
    s4 = _evaluate_step4_stroke_nesting(
        trend_state, expectation, terminal_source=terminal_source, macd_rows=macd_rows
    )
    s5 = _evaluate_step5_fractal_and_macd_trigger(
        expectation, terminal_source=terminal_source, tail_klines=tail_klines, macd_rows=macd_rows,
        endpoint_contract=endpoint_contract,
    )
    if window:
        s3["evidence"].update(window)
    steps = [s1, s2, s3, s4, s5]

    bsp_type = str(expectation.get("bsp_type") or "")
    is_reversal = bsp_type in _REVERSAL_TYPES
    is_pullback = bsp_type in _PULLBACK_TYPES

    base_stage = expectation["stage"]
    final_stage = base_stage
    gate_mode = "wait"

    warning_cn = "③ 预警，L0 背驰尚未成立"
    restricted = trend_state.get("fixed_origin_observation_levels") or []
    if base_stage == "WATCH_ZONE" and restricted:
        gate_mode = "fixed_origin_observation_only"
        steps[0] = _step(1, "当前走势范围", "WAIT", "固定起点反向突破，仅观察",
                         "当前来源只可用于观察，等待独立结构确认。", {"levels": restricted})
    elif base_stage == "WATCH_ZONE" and (is_reversal or is_pullback or bsp_type in _L0_PZBC):
        gate_mode = "current_l0_divergence"
        l0 = s3["evidence"]
        lower_divergence = (
            s3["status"] == "PASS"
            and l0.get("price_extended") is True
            and l0.get("divergence_confirmed") is True
        )
        if lower_divergence:
            warning_cn = "③ L0 背驰成立，等待端点分型确认"
        if (expectation.get("anchor_evidence") or {}).get("current_return"):
            gate_mode = "current_return_observation"
            if lower_divergence and s5["status"] == "PASS" and s5["evidence"].get("endpoint_matched") is True:
                final_stage = "DIVERGENCE_WARNING"
                warning_cn = "下级回试已出现背驰和同端点分型，主级别仍在生成，可撤销。"
        elif bsp_type in _L0_PZBC:
            # Do not promote pen-only, estimated, or out-of-core turns to an L0 alert.
            frac = s5["evidence"].get("matched_fractal") or {}
            if (
                lower_divergence and l0.get("divergence_kind") == "consolidation"
                and s5["status"] == "PASS" and _same_price(frac.get("price"), (target or {}).get("p2"))
            ):
                final_stage = "DIVERGENCE_WARNING"
                warning_cn = "③ L1 中枢内 L0 盘整背驰，仅作局部提醒"
        elif s2["status"] != "PASS":
            if bsp_type in _FIRST_TYPES and lower_divergence:
                final_stage = "DIVERGENCE_WARNING"
                warning_cn = f"③ 仅 L0 背驰，{s2['detail_cn']}"
        elif bsp_type in _L1_PZBC:
            if lower_divergence:
                final_stage = "DIVERGENCE_WARNING"
                warning_cn = "③ L1 盘整背驰，仅作预警" if s5["status"] == "PASS" else "③ L1 盘背预警，等待分型确认"
        elif lower_divergence and s5["status"] == "PASS" and s5["evidence"].get("endpoint_matched") is True:
            final_stage = "TRIGGERED"
        elif lower_divergence or l0.get("lesson24_2x_early_warning"):
            final_stage = "DIVERGENCE_WARNING"
        elif (
            l0.get("target_evidence_eligible") is not False
            and not l0.get("inside_center_chop")
            and not expectation.get("_limited_break")
        ):
            # Pen evidence and non-extending pullbacks can only signal preparation.
            pen_turned = s4["evidence"].get("last_stroke_turned")
            if (
                s4["status"] == "PASS"
                or (is_reversal and s3["status"] == "WARN" and s5["status"] in {"PASS", "WARN"})
                or (is_pullback and pen_turned and (
                    (l0.get("higher_low_or_lower_high") and s5["status"] in {"PASS", "WARN"})
                    or (l0.get("l0_regime") == "SINGLE_UNIT" and s5["status"] == "PASS")
                ))
            ):
                final_stage = "DIVERGENCE_WARNING"

    stage_cn_map = {
        "WAIT_STRUCTURE": "① 等待结构到位",
        "WATCH_ZONE": "② 进入观察区",
        "DIVERGENCE_WARNING": warning_cn,
        "TRIGGERED": "④ 底层精准触发",
        "INVALIDATED": "⑤ 结构已失效",
    }

    passed_count = sum(1 for item in steps if item["status"] == "PASS")
    return {
        "final_stage": final_stage,
        "final_stage_cn": stage_cn_map.get(final_stage, final_stage),
        "nesting_gate_mode": gate_mode,
        "passed_steps": passed_count,
        "total_steps": len(steps),
        "steps": steps,
    }
