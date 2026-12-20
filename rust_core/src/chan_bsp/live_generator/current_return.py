"""Inspect the actual children to the right of a developing L1 extreme.

This observation never adds a segment to V70, promotes an L0 swing to L1,
or supplies a first anchor. Its lifetime is the original departure only.
"""
from __future__ import annotations

import hashlib
import json

from chan_bsp.outer_intervals import interval_span

from .common import as_float, parse_dt, segment_direction, segment_high, segment_low
from .expectations import (
    _closed_return_extreme, _current_divergence_center, _has_first_anchor,
    _make_expectation, _next_leg, _same_price,
)
from .trend_state import _continuous_l0_pair


def _lower_digest(leg, bars):
    start, stop = parse_dt(leg.get("t1")), parse_dt(leg.get("t2"))
    if not start or not stop or start >= stop:
        return None
    rows = []
    for r in reversed(bars):
        when = parse_dt(r.get("time") or r.get("datetime"))
        if when is None:
            return None
        if when < start:
            break
        if when <= stop:
            rows.append((str(when), r.get("open"), r.get("high"), r.get("low"), r.get("close")))
    rows.reverse()
    if not rows or parse_dt(rows[0][0]) != start or parse_dt(rows[-1][0]) != stop:
        return None
    return hashlib.sha256(json.dumps(rows, allow_nan=False).encode()).hexdigest()


def observed_lower_turn(trend, nested, bars, cutoff):
    """Keep a genuinely observed lower turn separate from an L1 first (lesson 53)."""
    steps = nested["steps"]
    lower, trigger = steps[2]["evidence"], steps[4]["evidence"]
    end = trigger.get("endpoint_contract") or {}
    fx = trigger.get("matched_fractal") or {}
    active = trend["l1"].get("active_tail")
    if (not active or trend.get("fixed_origin_observation_levels")
            or not trend["l1"]["scope_boundary"].get("verified")
            or steps[4]["status"] != "PASS" or not end.get("valid")
            or parse_dt(fx.get("formed_at_time")) != cutoff
            or lower.get("l0_regime") != "TWO_CENTER_TREND"
            or not lower.get("divergence_confirmed")
            or parse_dt(active["t2"]) != parse_dt(end.get("time"))
            or not _same_price(active["p2"], end.get("price"))):
        return None
    digest = _lower_digest(active, bars)
    if digest:
        return dict(t1=active["t1"], t2=active["t2"], p1=active["p1"], p2=active["p2"],
                    observed_at=str(cutoff), prices_sha256=digest)


def _matches_lower(observed, leg, bars):
    return bool(observed and leg and observed.get("prices_sha256") and bars
                and parse_dt(observed.get("observed_at")) is not None
                and parse_dt(observed["observed_at"]) <= parse_dt(bars[-1].get("time") or bars[-1].get("datetime"))
                and all(parse_dt(observed.get(k)) == parse_dt(leg.get(k)) for k in ("t1", "t2"))
                and all(_same_price(observed.get(k), leg.get(k)) for k in ("p1", "p2"))
                and observed["prices_sha256"] == _lower_digest(leg, bars))


def _third_center(trend, departure, approved):
    l1 = trend["l1"]
    center = l1.get("reference_center")
    if not center or not _current_divergence_center(center, trend, approved):
        return None
    end = center["end_seg_idx"]
    recent = l1["recent_confirmed_segments"]
    if not recent or not _next_leg(recent[-1], departure):
        return None
    if (l1.get("prior_third_bsp_on_reference_center") or {}).get("has_prior_third_bsp"):
        return None
    zd, zg = center["zd"], center["zg"]
    if zd is None or zg is None or zd >= zg:
        return None
    # The developing parent may still own its entry. A single leg that
    # crosses the same core before the breakout is not a previous retest.
    if recent[-1]["idx"] == end + 1:
        link = recent[-1]
        if (link.get("is_sure") is not True or segment_direction(link) == segment_direction(departure)
                or segment_low(link) > zg or segment_high(link) < zd):
            return None
    elif recent[-1]["idx"] != end:
        return None
    if (segment_low(departure) > zg or segment_high(departure) < zd
            or not _continuous_l0_pair(recent[-1], departure)):
        return None
    return center


def current_return(trend, anchors, approved, bars, lower_turn=None):
    """Return a revocable expectation, only for the uninterrupted right edge."""
    l1, l0 = trend["l1"], trend["l0"]
    departure = l1.get("active_tail")
    inside = l0.get("l0_segments_inside_current_l1") or []
    post = l0.get("post_target_l0_segments") or []
    if (not departure or not inside or not post or trend.get("fixed_origin_observation_levels")
            or not (l1.get("scope_boundary") or {}).get("verified")
            or not l0.get("target_evidence_eligible") or departure.get("is_sure") is not False
            or departure.get("preview_role") or departure.get("observation_break_origin_side")
            or not all(r.get("is_sure") is True for r in inside)):
        return None
    buy = segment_direction(departure) == "up"
    direction = "down" if buy else "up"
    if segment_direction(post[0]) != direction:
        return None
    # An unfinished counterturn can confirm the endpoint fractal. It is
    # neither a new return nor part of the comparison interval.
    tail = post
    if segment_direction(post[-1]) != direction:
        if post[-1].get("is_sure") is not False:
            return None
        tail = post[:-1]
    if not tail or not all(r.get("is_sure") is True for r in tail[:-1]):
        return None
    chain = inside + post
    roots = [i for r in chain for i in r.get("source_root_l0_segment_indices") or ()]
    if (len(roots) != len(chain) or any(type(i) is not int for i in roots)
            or any(a+1 != b for a,b in zip(roots, roots[1:]))
            or not all(_continuous_l0_pair(a,b) for a,b in zip(chain,chain[1:]))):
        return None
    # Do not require a second pair of fully drawn centers before inspecting
    # the lower turn. The price/strength comparison and fractal run on this
    # exact interval in the ladder; a bare pivot can never pass those tests.
    target = interval_span(tail, direction=direction)
    point, peak = target["p2"], departure["p2"]
    edge = _closed_return_extreme(bars, target, "low" if buy else "high",
                                  segment_low(target) if buy else segment_high(target))
    if not _same_price(edge, point):
        return None
    target["is_sure"] = False  # Only the observation is forming. Keep raw children unchanged.
    first_code = "1B" if buy else "1S"
    first = anchors.get(first_code) or {}
    recent = l1["recent_confirmed_segments"]
    prior = recent[-1] if recent else trend.get("_second_predecessor")
    second = bool(
        first.get("proof_sha256") and prior and _has_first_anchor(
            anchors, prior, first_code, trend["latest_time"])
        and _next_leg(prior, departure) and _continuous_l0_pair(prior, departure)
        and (point > first["price"] if buy else point < first["price"])
    )
    if second:
        center_now = l1.get("reference_center") or {}
        if (center_now.get("start_seg_idx", -1) <= prior["idx"]
                and departure["idx"] <= center_now.get("end_seg_idx", -1)):
            return None
    smaller = bool(
        not first and _matches_lower(lower_turn, prior, bars)
        and _next_leg(prior, departure) and _continuous_l0_pair(prior, departure)
        and (point > prior["p2"] if buy else point < prior["p2"])
    )
    center = first.get("origin_center") if second else _third_center(trend, departure, approved)
    boundary = as_float((center or {}).get("zg" if buy else "zd"))
    third = boundary is not None and (
        (peak > boundary and point > boundary) if buy else (peak < boundary and point < boundary))
    if not second and not third and not smaller:
        return None
    origin = dict(departure_end=str(parse_dt(departure["t2"])), departure_price=peak,
                  first_root=roots[len(inside)])
    second_ev = {}
    if second:
        track = (trend.get("_second_tracking") or {}).get(first_code) or {}
        if (track.get("return_origin") and track["return_origin"] != origin
                and track.get("first_observed_at") == first["observed_at"]):
            return None
        second_ev = {"anchor_seg_idx": prior["idx"], "departure_seg_idx": departure["idx"],
                     "anchor_low" if buy else "anchor_high": first["price"],
                     "first_return": dict(origin, ordinal=1, level="L1", source="forming_l0_return")}
    third_ev = dict(center_name=(center or {}).get("name") or "当前中枢",
                    zd=(center or {}).get("zd"), zg=(center or {}).get("zg"),
                    leave_seg_idx=departure["idx"], authority="forming_l0_return")
    suffix = "B" if buy else "S"
    codes = (["2"+suffix] if second or (smaller and not third) else []) + (["3"+suffix] if third else [])
    evidence = (dict(second=second_ev, third=third_ev, merged_from=codes)
                if second and third else second_ev if second else third_ev)
    evidence.update(current_return=True, endpoint_time=target["t2"], endpoint_price=point,
                    departure_end=origin["departure_end"], endpoint_root=roots[len(inside)+len(tail)-1])
    if smaller and not third:
        # Never merge or seed a formal second from a smaller-scale turn.
        evidence.update(smaller_turn=True, anchor_seg_idx=prior["idx"], departure_seg_idx=departure["idx"],
                        lower_turn_time=lower_turn["t2"])
    stop = boundary if third else prior["p2"]
    label = "小转大观察" if smaller and not third else "当下候选"
    return _make_expectation(
        bsp_type="+".join(codes), side="buy" if buy else "sell", stage="WATCH_ZONE",
        formal_trend_bsp=False, headline_cn=f"{'+'.join(codes)} {label}，首次回试 {point:g}",
        watch_condition_cn="下级走势定位，主级别仍在生成，条件失效即撤销。",
        invalidation_price=stop, invalidation_rule_cn=f"触及 {stop:g} 重新核对各项资格",
        target_leg=target, reference_leg=departure, reference_center=center,
        anchor_evidence=evidence,
    )
