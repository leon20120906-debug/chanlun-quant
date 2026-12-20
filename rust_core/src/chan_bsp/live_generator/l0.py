"""Current L0 setup and its own pen divergence, using the MT5 decision rules."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .common import (
    extract_tail_klines_and_macd, parse_dt, segment_direction, segment_high, segment_low,
)
from .expectations import (
    _closed_return_extreme, _evaluate_first_or_pzbc, _evaluate_second_bsp_bounded_lookback,
    _evaluate_third_bsp, _fuse_second_and_third, _same_price, remember_live_first_anchor,
)
from .nesting import (
    _evaluate_step2_l1_structure, _evaluate_step5_fractal_and_macd_trigger,
    _strict_inner_step,
)

Row = Mapping[str, Any]


def _check(code: str, label_cn: str, state: str, detail_cn: str) -> dict[str, str]:
    return {"code": code, "label_cn": label_cn, "state": state, "detail_cn": detail_cn}


def _diagnostic(
    reason_code: str, reason_cn: str, next_cn: str, *,
    candidate_code: str | None = None, checks: Sequence[Row] = (),
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Small, stable explanation for the current snapshot decision."""
    return {
        "schema_version": "a_share_current_l0_diagnostic_v1",
        "reason_code": reason_code,
        "reason_cn": reason_cn,
        "next_cn": next_cn,
        "candidate_code": candidate_code,
        "checks": [dict(row) for row in checks],
        "evidence": dict(evidence or {}),
    }


def _inner_evidence(step: Row) -> dict[str, Any]:
    evidence = step.get("evidence") or {}
    pairs = (
        ("price_extended", "price_extended"),
        ("reference_area", "prev_area"),
        ("current_area", "curr_area"),
        ("area_shrink", "area_shrink"),
        ("divergence_confirmed", "divergence_confirmed"),
        ("strict_macd_divergence", "strict_macd_divergence"),
        ("divergence_kind", "divergence_kind"),
    )
    result = {out: evidence[source] for out, source in pairs if source in evidence}
    for key in ("reference_extreme", "current_extreme", "dif_divergence", "dea_divergence",
                "previous_leg_dif_extreme", "current_leg_dif_extreme",
                "previous_leg_dea_extreme", "current_leg_dea_extreme"):
        if key in evidence:
            result[key] = evidence[key]
    return result


def _pen_checks(step: Row) -> list[dict[str, str]]:
    ev = _inner_evidence(step)
    checks = []
    for code, title, key, previous, current in (
        ("pen_price", "内部笔创新极值", "price_extended", "reference_extreme", "current_extreme"),
        ("pen_area", "同向柱面积缩小", "area_shrink", "reference_area", "current_area"),
    ):
        if key in ev and previous in ev and current in ev:
            checks.append(_check(code, title, "PASS" if ev[key] else "WAIT",
                                 f"{ev[previous]:.5g} → {ev[current]:.5g}"))
    if "dif_divergence" in ev and "dea_divergence" in ev:
        detail = "，".join(
            f"{line.upper()} {ev['previous_leg_'+line+'_extreme']:.5g} → {ev['current_leg_'+line+'_extreme']:.5g}"
            for line in ("dif", "dea"))
        checks.append(_check("pen_lines", "DIF 或 DEA 辅助",
                             "PASS" if ev["dif_divergence"] or ev["dea_divergence"] else "WAIT", detail))
    return checks


def _outer_evidence(step: Row) -> dict[str, Any]:
    evidence = step.get("evidence") or {}
    macd = evidence.get("outer_l1_macd") or {}
    out = {}
    for key in ("ref_area", "curr_area", "area_shrink"):
        if key in macd:
            out[f"outer_{key}"] = macd[key]
    if "strict_macd_divergence" in evidence:
        out["outer_strict_macd_divergence"] = evidence["strict_macd_divergence"]
    return out


def _terminal_strokes(tail: Row, strokes: Sequence[Row]) -> bool:
    """An orphaned pen or the preceding segment cannot prove the turn."""
    if len(strokes) < 3 or strokes[0]["t1"] != tail["t1"] or strokes[-1]["t2"] != tail["t2"]:
        return False
    if not _same_price(strokes[0]["p1"], tail["p1"]) or not _same_price(strokes[-1]["p2"], tail["p2"]):
        return False
    if any(row.get("is_sure") is not True for row in strokes[:-1]):
        return False
    return segment_direction(strokes[-1]) == segment_direction(tail) and all(
        a["t2"] == b["t1"] and _same_price(a["p2"], b["p1"]) and segment_direction(a) != segment_direction(b)
        for a, b in zip(strokes, strokes[1:])
    )


def _endpoint_fractals(fractals: Sequence[Row], tail: Row, rows: Sequence[Row]) -> list[Row]:
    start, endpoint = parse_dt(tail["t1"]), parse_dt(tail["t2"])
    now = parse_dt(rows[-1].get("time")) if rows else None
    allowed = {
        parse_dt(row.get("time")) for row in rows[-2:]
        if parse_dt(row.get("time")) is not None
    }
    found = []
    for row in fractals:
        middle = row.get("middle") or {}
        left = parse_dt((row.get("left") or {}).get("time_begin"))
        a, b = parse_dt(middle.get("time_begin")), parse_dt(middle.get("time_end"))
        known = parse_dt(row.get("formed_at_time"))
        if (all((left, a, b, known, start, endpoint, now))
                and known in allowed and start <= left <= a <= endpoint <= b < known <= now):
            found.append(row)
    return found


def _first_pen_retest(candidate: Row, strokes: Sequence[Row], rows: Sequence[Row]):
    """A-share approximation of c containing B's first third-class retest."""
    buy = candidate["bsp_type"] == "1B"
    center = candidate.get("_reference_center") or {}
    edge = center.get("zd" if buy else "zg")
    proof = {"edge": edge, "required_return": "3S" if buy else "3B", "passed": False}
    if not isinstance(edge, (int, float)):
        return proof, "缺少原后中枢边界。"
    main = "down" if buy else "up"
    for i, (leave, retest) in enumerate(zip(strokes, strokes[1:])):
        if segment_direction(leave) != main:
            continue
        end = leave.get("p2")
        if not isinstance(end, (int, float)) or (end >= edge if buy else end <= edge):
            continue
        until = parse_dt(retest.get("t2"))
        if until is None:
            break
        extreme = _closed_return_extreme(
            rows, retest, "high" if buy else "low",
            segment_high(retest) if buy else segment_low(retest), until=until,
        )
        proof.update(leave_pos=i, return_pos=i+1, return_extreme=extreme)
        if (
            leave.get("is_sure") is not True or retest.get("is_sure") is not True
            or segment_direction(retest) != ("up" if buy else "down")
            or parse_dt(leave.get("t2")) != parse_dt(retest.get("t1"))
            or not _same_price(end, retest.get("p1")) or extreme is None
        ):
            break
        if extreme >= edge if buy else extreme <= edge:
            return proof, "首次回试触及或返回原后中枢。"
        proof["passed"] = True
        return proof, "首次回试未触及原后中枢。"
    return proof, "末段内部尚未形成原中枢外的首次回试。"


def evaluate_l0_setup(
    *, recent: Sequence[Row], tail: Row, centers: Sequence[Row], third_center: Row | None,
    strokes: Sequence[Row], fractals: Sequence[Row], rows: Sequence[Row], first_anchors: Row,
) -> dict[str, Any]:
    """Evaluate one direction only. A single center can never create a first anchor."""
    result = {
        "recommendation": None, "anchors": dict(first_anchors), "status": "NO_CURRENT_SIGNAL",
        "diagnostic": _diagnostic(
            "NO_CURRENT_SETUP", "当前 L0 尚未形成可确认的买卖点结构。",
            "等待当前 L0 走势形成可比较的进入段、离开段或离枢回踩。",
        ),
    }
    direction = segment_direction(tail)
    if not rows or direction not in ("up", "down"):
        result["diagnostic"] = _diagnostic(
            "L0_DIRECTION_UNAVAILABLE", "当前 L0 方向或闭合 K 线不足。",
            "等待当前 5 分钟 K 线闭合并形成明确方向。",
        )
        return result
    side = "buy" if direction == "down" else "sell"
    first = "1B" if side == "buy" else "1S"
    stamp = str(rows[-1]["time"])
    scope = {"recent_confirmed_segments": recent, "active_tail": tail, "active_centers": centers,
             "reference_center": centers[-1] if centers else None}
    state = {"l0": scope, "latest_price": float(rows[-1]["close"]), "latest_time": stamp}
    candidates = _evaluate_first_or_pzbc(state, approved_centers=centers, level="l0")
    if first in first_anchors:
        candidates.extend(_evaluate_second_bsp_bounded_lookback(
            state, first_anchors={first: first_anchors[first]}, level="l0", closed_klines=rows))
    if third_center and third_center.get("end_seg_idx") == tail["idx"] - 2:
        # Only the immediate pullback of a confirmed departure can be a third point.
        third = dict(state, l0=dict(scope, reference_center=third_center))
        candidates.extend(_evaluate_third_bsp(
            third, approved_centers=[third_center], closed_klines=rows, level="l0"))
    candidates = _fuse_second_and_third(candidates, first_anchors=first_anchors,
                                        recent=recent, closed_klines=rows, level="l0")
    scoped = [c for c in candidates if c["side"] == side and c.get("_target_leg") == tail]
    active = [c for c in candidates
              if c["stage"] == "WATCH_ZONE" and c["side"] == side and c["_target_leg"] == tail]
    if not active:
        if scoped:
            candidate = max(scoped, key=lambda c: c["_priority_hint"])
            code = candidate["bsp_type"]
            stage = candidate["stage"]
            limited = candidate.get("_limited_break") is True
            reason = "DOUBLE_BOTTOM_TOP_WATCH" if limited else (
                "STRUCTURE_INVALIDATED" if stage == "INVALIDATED" else "STRUCTURE_WAIT"
            )
            reason_cn = str(candidate.get("headline_cn") or "当前结构尚未到位。").replace("L1", "L0")
            next_cn = str(candidate.get("watch_condition_cn") or "等待结构重新满足严格条件。")
            if code in ("1B", "1S"):
                next_cn = "等待突破同向极值，再核对 L0 趋势背驰、末段笔背驰和端点分型。"
            result["diagnostic"] = _diagnostic(
                reason, reason_cn, next_cn,
                candidate_code=code,
                checks=[_check(
                    "current_shape", "当前 L0 形态",
                    "FAIL" if stage == "INVALIDATED" else "WAIT", reason_cn,
                )],
                evidence={
                    key: candidate[key] for key in ("invalidation_price", "watch_zone")
                    if candidate.get(key) is not None
                },
            )
        return result
    candidate = max(active, key=lambda c: c["_priority_hint"])
    code = candidate["bsp_type"]
    checks = [_check("current_shape", "当前 L0 形态", "PASS", str(candidate["headline_cn"]).replace("L1", "L0"))]
    ref = candidate.get("_reference_leg") or tail
    bars, macd, _ = extract_tail_klines_and_macd(rows, earliest_needed_dt=parse_dt(ref["t1"]))
    outer = _evaluate_step2_l1_structure(candidate, macd_rows=macd, level="L0")
    detail = str(outer["detail_cn"]).replace("L1", "L0")
    if outer["status"] != "PASS":
        checks.append(_check("outer_divergence", "L0 走势背驰", "WAIT", detail))
        result["diagnostic"] = _diagnostic(
            "OUTER_DIVERGENCE_WAIT", "当前形态已出现，L0 走势背驰尚未严格成立。",
            detail, candidate_code=code, checks=checks,
            evidence=_outer_evidence(outer),
        )
        return result
    if code in ("1B", "1S", "PZBC_B", "PZBC_S"):
        checks.append(_check("outer_divergence", "L0 走势背驰", "PASS", detail))
    if not candidate.get("formal_trend_bsp"):
        result.update(
            status="CONSOLIDATION_WATCH",
            diagnostic=_diagnostic(
                "CONSOLIDATION_WATCH", "单中枢盘整背驰成立，仅观察，不作为正式买卖点。",
                "等待新的严格趋势买卖点，或继续观察盘背后的反向结构。",
                candidate_code=code, checks=checks, evidence=_outer_evidence(outer),
            ),
        )
        return result
    if not _terminal_strokes(tail, strokes):
        checks.append(_check(
            "terminal_strokes", "末段内部笔", "WAIT",
            "末段内部笔不足、未连贯或端点尚未和 L0 末段对齐。",
        ))
        result["diagnostic"] = _diagnostic(
            "INTERNAL_STROKES_WAIT", "L0 形态已出现，末段内部笔结构还不能用于确认。",
            "等待至少三笔连贯完成，并让首尾价格、时间与当前 L0 末段对齐。",
            candidate_code=code, checks=checks,
            evidence={"stroke_count": len(strokes)},
        )
        return result
    checks.append(_check("terminal_strokes", "末段内部笔", "PASS", f"末段内部共 {len(strokes)} 笔且首尾对齐。"))
    inner = _strict_inner_step(strokes, direction=direction, macd_rows=macd, unit_label="笔")
    checks.extend(_pen_checks(inner))
    if inner["status"] != "PASS":
        ev = _inner_evidence(inner)
        reason = "内部笔尚未形成严格背驰。"
        if ev.get("price_extended") is False:
            reason = "内部笔尚未突破同向可比极值。"
        elif ev.get("area_shrink") is False:
            reason = "内部笔的同向 MACD 柱面积没有缩小。"
        elif ev.get("area_shrink") and ev.get("divergence_confirmed") is False:
            reason = "柱面积已缩小，但价格尚未突破可比极值。"
        checks.append(_check("internal_divergence", "内部笔背驰", "WAIT", reason))
        result["diagnostic"] = _diagnostic(
            "INTERNAL_DIVERGENCE_WAIT", reason,
            "须创新极值且对应可比段同向柱面积缩小，再核对端点分型。DIF、DEA 仅作辅助。",
            candidate_code=code, checks=checks, evidence=ev,
        )
        return result
    checks.append(_check("internal_divergence", "内部笔背驰", "PASS", str(inner["detail_cn"])))
    if code == first:
        proof, reason = _first_pen_retest(candidate, strokes, bars)
        checks.append(_check(
            "first_center_retest", "原中枢外首次回试",
            "PASS" if proof["passed"] else "WAIT", reason,
        ))
        if not proof["passed"]:
            result["diagnostic"] = _diagnostic(
                "FIRST_CENTER_RETEST_WAIT", reason,
                "等待末段笔级离开与首次回试严格保持在原中枢外。",
                candidate_code=code, checks=checks, evidence=proof,
            )
            return result
    trigger = _evaluate_step5_fractal_and_macd_trigger(
        candidate, terminal_source={"fractals": _endpoint_fractals(fractals, tail, rows)},
        tail_klines=bars, macd_rows=macd,
        endpoint_contract={"valid": True, "price": tail["p2"], "time": tail["t2"]},
    )
    frac = trigger["evidence"].get("matched_fractal") or {}
    if trigger["status"] != "PASS" or not _same_price(frac.get("price"), tail["p2"]):
        detail = str(trigger["detail_cn"])
        if trigger["status"] == "PASS":
            detail = "分型已确认，但分型极值没有落在当前 L0 末段端点。"
        checks.append(_check("endpoint_trigger", "端点分型与 MACD 拐头", "WAIT", detail))
        result["diagnostic"] = _diagnostic(
            "ENDPOINT_TRIGGER_WAIT", "走势与内部背驰已通过，端点确认仍未完成。",
            "等待当前末段端点收出同价底分型或顶分型，并由 MACD 柱值向有利方向拐头。",
            candidate_code=code, checks=checks,
            evidence={
                "tail_endpoint": tail.get("p2"), "matched_fractal_price": frac.get("price"),
                "macd_rolling": (trigger.get("evidence") or {}).get("macd_rolling"),
            },
        )
        return result
    checks.append(_check("endpoint_trigger", "端点分型与 MACD 拐头", "PASS", str(trigger["detail_cn"])))
    if code == first:
        result["anchors"] = remember_live_first_anchor(
            first_anchors, candidate=candidate, nesting={"final_stage": "TRIGGERED", "steps": [trigger]},
            latest=stamp, level="l0")
        observed = result["anchors"].get(first) or {}
        if (observed.get("observed_at") != stamp or observed.get("leg_end") != tail["t2"]
                or not _same_price(observed.get("price"), tail["p2"])):
            result["diagnostic"] = _diagnostic(
                "FIRST_ANCHOR_REJECTED", "一买卖已经到达触发步，但锚点证据未能完整保存。",
                "等待分型时间、价格和当前 L0 末段端点完全一致后再确认。",
                candidate_code=code, checks=checks,
                evidence={"tail_endpoint": tail.get("p2"), "matched_fractal_price": frac.get("price")},
            )
            return result
        # Preserve the selected structure and the MACD warm-up as well as the terminal leg.
        result["anchors"][first] = dict(observed, proof_start=min(bars[0]["time"], recent[0]["t1"]))
    evidence = inner["evidence"]
    result.update(status="TRIGGERED", recommendation={
        "side": side, "bsp_code": code, "target_level": "L0", "price": tail["p2"],
        "current_price": rows[-1]["close"], "anchor_time": tail["t2"],
        "confirmation_time": stamp, "fractal_time": frac["formed_at_time"],
        "internal_divergence": {
            "confirmed": evidence["divergence_confirmed"],
            "strict": evidence["strict_macd_divergence"],
            "price_extended": evidence["price_extended"], "reference_area": evidence["prev_area"],
            "current_area": evidence["curr_area"], "kind": evidence["divergence_kind"]},
        "invalidation_price": candidate.get("invalidation_price"),
    }, diagnostic=_diagnostic(
        "TRIGGERED", f"{code} 已通过 L0 形态、下级可比力度和端点分型确认。",
        "保持当前失效价监控，结构失效后立即撤下。",
        candidate_code=code, checks=checks, evidence=_inner_evidence(inner),
    ))
    return result
