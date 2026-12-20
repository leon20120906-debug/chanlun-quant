"""Only follow an observed first while its original first return is still live."""
from __future__ import annotations

from collections.abc import Mapping

from chan_bsp.live_generator.common import (
    compute_interval_macd_metrics, extract_tail_klines_and_macd, parse_dt,
    segment_direction, segment_high, segment_low,
)
from chan_bsp.live_generator.expectations import (
    _closed_return_extreme, _has_first_anchor, _same_price,
)
from chan_bsp.live_generator.nesting import (
    _evaluate_step5_fractal_and_macd_trigger, _strict_inner_step,
)
from chan_bsp.live_generator.structure_analyzer import analyze_sublevel_structure


def _pen_pair(left, right):
    return (
        parse_dt(left.get("t2")) is not None
        and parse_dt(left.get("t2")) == parse_dt(right.get("t1"))
        and _same_price(left.get("p2"), right.get("p1"))
        and segment_direction(left) != segment_direction(right)
    )


def _source_strokes(segment, by_idx):
    ids = segment.get("constituent_stroke_indices") or []
    if (
        not ids or any(type(idx) is not int for idx in ids)
        or any(a+1 != b for a,b in zip(ids,ids[1:]))
    ):
        return []
    rows = [by_idx.get(idx) for idx in ids]
    if (
        any(row is None for row in rows)
        or parse_dt(rows[0].get("t1")) != parse_dt(segment.get("t1"))
        or parse_dt(rows[-1].get("t2")) != parse_dt(segment.get("t2"))
        or not _same_price(rows[0].get("p1"), segment.get("p1"))
        or not _same_price(rows[-1].get("p2"), segment.get("p2"))
        or not all(_pen_pair(a,b) for a,b in zip(rows,rows[1:]))
    ):
        return []
    return rows


def _fractal_point(row):
    middle = row.get("middle") or {}
    kind = str(row.get("type") or "").lower()
    field = "low" if kind == "bottom" else "high"
    return parse_dt(middle.get("time_begin")), middle.get(field)


def _kline_return_evidence(returned, fractals, rows, macd_rows, side):
    """Use the actual 5M swings when the pending return is one native pen."""
    field = "low" if side == "buy" else "high"
    want, opposite = (("bottom", "top") if side == "buy" else ("top", "bottom"))
    start, end = parse_dt(returned.get("t1")), parse_dt(returned.get("t2"))
    if start is None or end is None:
        return None
    points = sorted(
        [
            (stamp, str(row.get("type") or "").lower(), value)
            for row in fractals
            if (stamp := _fractal_point(row)[0]) is not None
            and start < stamp <= end and (value := _fractal_point(row)[1]) is not None
        ],
        key=lambda item: item[0],
    )
    endpoint = segment_low(returned) if side == "buy" else segment_high(returned)
    if not points or points[-1][1] != want or not _same_price(points[-1][2], endpoint):
        return None
    last_time = points[-1][0]
    middle_pos = next(
        (i for i in range(len(points)-2, -1, -1) if points[i][1] == opposite), None)
    if middle_pos is None:
        return None
    first_pos = next(
        (i for i in range(middle_pos-1, -1, -1) if points[i][1] == want), None)
    if first_pos is None:
        return None
    prior_pos = next(
        (i for i in range(first_pos-1, -1, -1) if points[i][1] == opposite), None)
    if prior_pos is None:
        return None
    first_time, _, first_price = points[first_pos]
    prior_time, middle_time = points[prior_pos][0], points[middle_pos][0]
    if not (endpoint < first_price if side == "buy" else endpoint > first_price):
        return None
    previous = compute_interval_macd_metrics(
        macd_rows, t1_dt=prior_time, t2_dt=first_time, require_full_span=True)
    current = compute_interval_macd_metrics(
        macd_rows, t1_dt=middle_time, t2_dt=last_time, require_full_span=True)
    key = "negative_area" if side == "buy" else "positive_area"
    if not previous.get("available") or not current.get("available"):
        return None
    previous_area, current_area = float(previous[key]), float(current[key])
    if not current_area < previous_area:
        return None
    return {
        "divergence_confirmed": True,
        "strict_macd_divergence": False,
        "prev_area": previous_area, "curr_area": current_area,
        "reference_extreme": first_price, "current_extreme": endpoint,
        "first_turn_time": first_time.isoformat(sep=" "),
        "counterturn_time": middle_time.isoformat(sep=" "),
        "endpoint_time": last_time.isoformat(sep=" "),
    }


def detect_current_sublevel_point(
    *, anchors, center, departure, returned, strokes, fractals, rows,
    prebuilt_macd_rows=None,
):
    """Observe a revocable point from two actual native pending L0 spans.

    The independent departure and first return retain their own Rust segment
    and constituent-stroke identities.  Each pen-level approximation must have
    a center and a leave.  The return must weaken against its comparable entry
    and end at the current fractal.  It never supplies a formal recommendation.
    """
    result = {"recommendation": None, "candidate": None, "second_status": None}
    if (
        not rows or departure.get("is_sure") not in (True, False) or returned.get("is_sure") is not False
        or not _pen_pair(departure, returned)
        or segment_direction(departure) == segment_direction(returned)
    ):
        return result
    side = "buy" if segment_direction(returned) == "down" else "sell"
    if segment_direction(departure) != ("up" if side == "buy" else "down"):
        return result
    by_idx = {row.get("idx"): row for row in strokes if isinstance(row, Mapping)}
    if len(by_idx) != len(strokes):
        return result
    departure_strokes = _source_strokes(departure, by_idx)
    return_strokes = _source_strokes(returned, by_idx)
    if not departure_strokes or not return_strokes:
        return result
    if (
        any(row.get("is_sure") is not True for row in departure_strokes)
        or any(row.get("is_sure") is not True for row in return_strokes[:-1])
        or return_strokes[-1].get("is_sure") not in (True, False)
    ):
        return result
    dep_shape = analyze_sublevel_structure(
        departure_strokes, target_direction=segment_direction(departure), unit_label="笔")
    ret_shape = analyze_sublevel_structure(
        return_strokes, target_direction=segment_direction(returned), unit_label="笔")
    if (not dep_shape["centers"]
            or dep_shape["centers"][-1]["leave_pos"] != len(departure_strokes)-1):
        return result

    direction = segment_direction(returned)
    endpoint = segment_low(returned) if side == "buy" else segment_high(returned)
    endpoint_time = parse_dt(returned.get("t2"))
    cutoff = parse_dt(rows[-1].get("time"))
    if endpoint is None or endpoint_time is None or cutoff is None or endpoint_time >= cutoff:
        return result
    tail_rows, macd_rows, _ = extract_tail_klines_and_macd(
        rows, earliest_needed_dt=parse_dt(return_strokes[0]["t1"]),
        prebuilt_macd_rows=prebuilt_macd_rows,
    )
    if (ret_shape["centers"]
            and ret_shape["centers"][-1]["leave_pos"] == len(return_strokes)-1):
        strength = _strict_inner_step(
            return_strokes, direction=direction, macd_rows=macd_rows, unit_label="笔")
        evidence = strength.get("evidence") or {}
        if strength.get("status") != "PASS" or evidence.get("divergence_confirmed") is not True:
            return result
        kline_evidence = None
    elif len(return_strokes) == 1:
        evidence = _kline_return_evidence(returned, fractals, tail_rows, macd_rows, side)
        if evidence is None:
            return result
        kline_evidence = dict(evidence)
    else:
        return result
    actual = _closed_return_extreme(
        rows, returned, "low" if side == "buy" else "high", endpoint)
    if not _same_price(actual, endpoint):
        return result
    trigger = _evaluate_step5_fractal_and_macd_trigger(
        {"stage": "WATCH_ZONE", "side": side},
        terminal_source={"fractals": list(fractals or ())},
        tail_klines=tail_rows, macd_rows=macd_rows,
        endpoint_contract={"valid": True, "price": endpoint, "time": returned["t2"]},
    )
    if trigger.get("status") != "PASS" or not (
        trigger.get("evidence") or {}).get("endpoint_matched"):
        return result
    matched = (trigger.get("evidence") or {}).get("matched_fractal") or {}
    allowed_confirmation_times = {
        parse_dt(row.get("time")) for row in rows[-2:]
        if parse_dt(row.get("time")) is not None
    }
    if parse_dt(matched.get("formed_at_time")) not in allowed_confirmation_times:
        return result

    first_code, second_code = (("1B", "2B") if side == "buy" else ("1S", "2S"))
    first = anchors.get(first_code) or {}
    second = (
        first.get("source") == "live_l0_first_trigger"
        and parse_dt(first.get("leg_end")) == parse_dt(departure.get("t1"))
        and parse_dt(first.get("observed_at")) is not None
        and parse_dt(first["observed_at"]) <= cutoff
        and _same_price(first.get("price"), departure.get("p1"))
        and (endpoint > float(first["price"]) if side == "buy" else endpoint < float(first["price"]))
    )
    if first:
        result["second_status"] = {
            "code": second_code,
            "stage": "SUBLEVEL_CANDIDATE" if second else "INVALIDATED",
            "price": endpoint, "limit": first.get("price"),
        }

    edge = center.get("zg" if side == "buy" else "zd") if isinstance(center, Mapping) else None
    departure_extreme = segment_high(departure) if side == "buy" else segment_low(departure)
    third = bool(
        isinstance(center, Mapping) and type(center.get("end_seg_idx")) is int
        and departure.get("idx") == center["end_seg_idx"] + 1
        and isinstance(edge, (int, float)) and departure_extreme is not None
        and (departure_extreme > edge and endpoint > edge if side == "buy"
             else departure_extreme < edge and endpoint < edge)
    )
    if not second and not third:
        return result
    origin_center = first.get("origin_center") if second else None
    origin_edge = (
        origin_center.get("zg" if side == "buy" else "zd")
        if isinstance(origin_center, Mapping) else None
    )
    combined = bool(
        second and isinstance(origin_center, Mapping)
        and type(origin_center.get("end_seg_idx")) is int
        and departure.get("idx") == origin_center["end_seg_idx"] + 2
        and isinstance(origin_edge, (int, float))
        and (departure_extreme > origin_edge and endpoint > origin_edge if side == "buy"
             else departure_extreme < origin_edge and endpoint < origin_edge)
    )
    code = second_code + "+3" + second_code[-1] if combined else (
        second_code if second else "3" + second_code[-1]
    )
    invalidation = (
        max(float(first["price"]), float(origin_edge)) if combined and side == "buy"
        else min(float(first["price"]), float(origin_edge)) if combined
        else float(first["price"]) if second else float(edge)
    )
    result["candidate"] = {
        "side": side, "bsp_code": code, "target_level": "L0",
        "price": endpoint, "current_price": rows[-1]["close"],
        "anchor_time": returned["t2"], "observed_at": rows[-1]["time"],
        "fractal_time": matched.get("formed_at_time"),
        "trigger_basis": "native_double_pending_return_candidate",
        "revocable": True, "formal_bsp": False,
        "a_share_pen_approximation": True,
        "claims_complete_lower_level_walk": False,
        "source_spans": {
            "departure_segment": departure["idx"],
            "return_segment": returned["idx"],
            "departure_strokes": list(departure["constituent_stroke_indices"]),
            "return_strokes": list(returned["constituent_stroke_indices"]),
            "return_ordinal": 1,
            "origin_center": dict(origin_center) if combined else None,
        },
        "sublevel_return": {
            "departure_center": dep_shape["centers"][-1],
            "return_center": ret_shape["centers"][-1] if ret_shape["centers"] else None,
            "kline_return": kline_evidence,
            "divergence_confirmed": True,
            "strict_macd_auxiliary": evidence.get("strict_macd_divergence") is True,
            "reference_area": evidence.get("prev_area"),
            "current_area": evidence.get("curr_area"),
        },
        "invalidation_price": invalidation,
    }
    return result


def follow_second(code, first, segments, rows, result):
    """Project the current L0 right edge. This function cannot generate a signal."""
    buy = code == "1B"
    second = "2B" if buy else "2S"
    move, ret = ("反弹", "回踩") if buy else ("回落", "反弹")
    boundary = "一买低点" if buy else "一卖高点"
    guard = "高于" if buy else "低于"
    limit = first["price"]

    def step(stage, label, detail, next_step):
        return dict(code=second, stage=stage, stage_cn=label, detail_cn=detail,
                    next_cn=next_step, active=stage not in ("INVALIDATED", "COMPLETED"),
                    first_time=first["observed_at"], first_price=limit)

    def stop(detail):
        return step("INVALIDATED", "已失效", detail, "结束本轮跟踪，等待新的真实一类点。")

    # An old anchor can only match one of the last three legs. Never search for
    # a historical first or reuse its price at a different time.
    stamp = rows[-1]["time"]
    recent = segments[-3:]
    early = result.get("_sublevel_second_status")
    if isinstance(early, dict) and early.get("code") == second:
        if early.get("stage") == "INVALIDATED":
            return stop(f"下级首次{ret}触及{boundary} {limit:g}。")
        if early.get("stage") == "SUBLEVEL_CANDIDATE":
            return step(
                "SUBLEVEL_CANDIDATE", f"{second} 下级候选",
                f"笔级首次{ret}守住{boundary}，可比力度减弱且端点分型已经确认。",
                "父级 L0 尚未落段；候选可撤销，每根闭合 5 分钟 K 线继续复核。",
            )
    start = next((i for i, r in enumerate(recent) if _has_first_anchor(
        {code: first}, r, code, stamp, level="l0")), None)
    if start is None:
        if len(recent) == 3 and str(recent[0].get("t1", "")) >= first["leg_end"]:
            return step("COMPLETED", f"首次{ret}已结束", "已进入后续线段。", "等待新的一类点。")
        return stop("原一类点的时间、价格或相邻关系已变化。")
    legs = recent[start:]
    if len(legs) == 1:
        return step("WAIT_DEPARTURE", f"等首次{move}", f"已确认{boundary} {limit:g}。",
                    f"等待紧邻的首段{move}，不从旧拐点补算。")
    for a, b in zip(legs, legs[1:]):
        if (a.get("idx") is None or b.get("idx") != a["idx"] + 1
                or not parse_dt(a.get("t2"))
                or parse_dt(a.get("t2")) != parse_dt(b.get("t1"))
                or not _same_price(a.get("p2"), b.get("p1"))
                or segment_direction(b) != ("up" if segment_direction(a) == "down" else "down")):
            return stop("后续走势不再与原一类点逐段相连。")
    if len(legs) == 2:
        return step("DEPARTURE", f"首段{move}中", f"已进入一类点后的首段{move}。",
                    f"等该段确认，再检查紧随其后的第一次{ret}。")
    tail = legs[-1]
    if tail.get("is_sure") is True:
        return step("COMPLETED", f"首次{ret}已结束", "当前已不在首次回试中。", "等待新的真实一类点。")
    if code in result.get("_second_inside_center", ()):
        return stop("一类点与其后首段已被同一中枢吸收。")
    value = _closed_return_extreme(rows, tail, "low" if buy else "high",
                                   segment_low(tail) if buy else segment_high(tail))
    if value is None or (value <= limit if buy else value >= limit):
        return stop(f"首次{ret}未严格{guard}{boundary} {limit:g}。")
    if any(r.get("is_sure") is not True for r in legs[:2]):
        return step("DEPARTURE", f"首段{move}待确认", "前两段尚未全部确认。",
                    "仅观察，未确认的前段不能作为二类点证据。")
    pick = result.get("recommendation") or {}
    if (result.get("status") == "TRIGGERED" and pick.get("bsp_code") in (second, second + "+3" + code[-1])
            and first["observed_at"] < stamp and pick.get("confirmation_time") == stamp
            and (pick.get("internal_divergence") or {}).get("confirmed") is True):
        return step("CONFIRMED", f"{pick['bsp_code']} 当下确认",
                    f"首次{ret}守住{boundary}，可比段力度减弱且端点分型通过。",
                    "继续核对当前回试，触及原极值或首次回试结束即退出。")
    diag = result.get("diagnostic") or {}
    waiting = diag.get("candidate_code") in (second, second + "+3" + code[-1])
    return step("FIRST_RETURN", f"首次{ret}中",
                f"当前极值 {value:g} 严格{guard}{boundary} {limit:g}。",
                diag["next_cn"] if waiting else "等待下级回试结构、可比力度和端点分型。")
