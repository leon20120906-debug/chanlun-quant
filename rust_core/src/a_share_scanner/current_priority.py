"""Read-only ranking of current A-share structures after the formal decision."""
from __future__ import annotations

from collections.abc import Mapping

from chan_bsp.live_generator.common import (
    centers_relation, compute_interval_macd_metrics, extract_tail_klines_and_macd,
    parse_dt, segment_direction, segment_high, segment_low,
)
from chan_bsp.live_generator.expectations import _same_price, _trend_connector
from chan_bsp.live_generator.l0 import _terminal_strokes
from chan_bsp.live_generator.nesting import _strict_inner_step
from chan_bsp.macd import evaluate_center_zero_axis_pullback, strict_segment_macd_divergence


TIER_NAMES = {1: "一级观察", 2: "二级观察", 3: "结构复核"}


def watch_tier(row):
    if row.get("status") != "NO_CURRENT_SIGNAL" or row.get("recommendation"):
        return None
    diagnostic = row.get("diagnostic") or {}
    if (not isinstance(diagnostic, Mapping)
            or diagnostic.get("candidate_code") not in (None, "", "1B")
            or diagnostic.get("reason_code") in {"STRUCTURE_INVALIDATED", "TRIGGERED", "FAILED",
                                                "EARLIER_BAR", "HOLDING_CHANGED"}):
        return None
    watch = row.get("first_buy_watch")
    tier = watch.get("tier") if isinstance(watch, Mapping) else None
    return tier if type(tier) is int and tier in TIER_NAMES else None


def _review(recent, tail, center, evidence):
    """A post-center low is a review flag only. Never merge the legs to make a signal."""
    if evidence["tail_low"] >= evidence["dd"]:
        return None
    end = center["end_seg_idx"]
    legs = [s for s in recent if s["idx"] > end] + [tail]
    if (len(legs) < 3 or len(legs) % 2 != 1 or center["end_time"] != legs[0]["t1"]
            or any(s["idx"] != end + 1 + i or segment_direction(s) != ("up" if i % 2 else "down")
                   or s.get("is_sure") is not (i < len(legs)-1)
                   or not s["t1"] < s["t2"] for i, s in enumerate(legs))
            or any(a["t2"] != b["t1"] or not _same_price(a["p2"], b["p1"])
                   for a, b in zip(legs, legs[1:]))):
        return None
    prior = min(segment_low(s) for s in legs[:-1])
    rebound = segment_high(legs[1])
    floor = center["zd"]
    evidence.update(prior_low=prior, rebound_high=rebound, center_floor=floor,
                    after_center=len(legs), returned_to_center=rebound >= floor)
    reason = (f"末段低点 {evidence['tail_low']:g} 低于中枢成员最低价 {evidence['dd']:g}，"
              f"已是中枢后的第 {len(legs)} 段。")
    if evidence["tail_low"] >= prior:
        reason += f"没有跌破离开后先前的低点 {prior:g}。"
    reason += (f"首次反弹到 {rebound:g}，已触及或进入原中枢。"
               if rebound >= floor else f"首次反弹到 {rebound:g}，未回到原中枢。")
    return dict(tier=3, reason_cn=reason, evidence=evidence,
                next_cn="等待完成同级别结构划分，再核对离开范围和力度。多段不拼接确认一买。")


def first_buy_watch(*, result, direction, recent, tail, centers, strokes, rows):
    """Only receive the selected centers and verified members of the active walk.

    A provisional strength reading can order the watch list before a new low.
    It never enters the formal decision, anchor store, or Telegram payload.
    """
    if (result.get("status") != "NO_CURRENT_SIGNAL" or result.get("recommendation")
            or result.get("diagnostic", {}).get("candidate_code") not in (None, "1B")
            or direction != "down" or segment_direction(tail) != "down"
            or len(centers) < 2 or centers_relation(*centers[-2:]) != "down"):
        return None
    prev, last = centers[-2:]
    low, dd = segment_low(tail), last.get("dd")
    if low is None or dd is None or prev["end_seg_idx"] >= last["start_seg_idx"] - 1:
        return None
    ev = dict(dd=dd, tail_low=low)
    if tail["idx"] != last["end_seg_idx"] + 1:
        return _review(recent, tail, last, ev)
    if result["diagnostic"].get("candidate_code") != "1B":
        return None
    entry = _trend_connector(recent, prev["end_seg_idx"], last, "down")
    if (not entry or entry.get("is_sure") is not True or segment_direction(entry) != "down"
            or entry["t2"] != last["start_time"] or last["end_time"] != tail["t1"]):
        return None
    _, macd, _ = extract_tail_klines_and_macd(rows, earliest_needed_dt=parse_dt(entry["t1"]))

    def metrics(start, end):
        return compute_interval_macd_metrics(macd, t1_dt=parse_dt(start), t2_dt=parse_dt(end),
                                             require_full_span=True)

    before = metrics(entry["t1"], entry["t2"])
    after = metrics(tail["t1"], tail["t2"])
    center = metrics(entry["t2"], tail["t1"])
    power = strict_segment_macd_divergence(before, after, direction="down")
    zero = evaluate_center_zero_axis_pullback(before, [center], direction="down")
    if not power.get("available") or not zero.get("available"):
        return None
    ev.update(reference_area=power["previous_leg_macd_area"], current_area=power["current_leg_macd_area"],
              outer_weaker=power["strict_macd_divergence"], zero_axis=zero["passed"])
    ev["pen_passed"] = False
    if _terminal_strokes(tail, strokes):
        pen = _strict_inner_step(strokes, direction="down", macd_rows=macd, unit_label="笔")
        details = pen["evidence"]
        ev.update(pen_reference_area=details.get("prev_area"), pen_current_area=details.get("curr_area"))
        ev["pen_passed"] = (pen["status"] == "PASS" and details.get("price_extended") is True
                            and details.get("strict_macd_divergence") is True)
    tier = 1 if ev["outer_weaker"] and ev["zero_axis"] and ev["pen_passed"] else 2
    reason = "末段走势力度" + ("已减弱" if ev["outer_weaker"] else "尚未严格减弱")
    reason += "，内部笔" + ("已出现严格背驰。" if ev["pen_passed"] else "尚未通过严格背驰检查。")
    if not ev["zero_axis"]:
        reason += "中枢内黄白线回抽零轴的证据不足。"
    if low >= dd:
        reason += f"当前低点 {low:g} 尚未严格低于 {dd:g}。"
    return dict(tier=tier, reason_cn=reason, evidence=ev,
                next_cn="若出现新低，须重新核验走势与笔背驰、同价底分型和 MACD 回升。"
                        if low >= dd else result["diagnostic"]["next_cn"])
