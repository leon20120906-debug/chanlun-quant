"""Observation must never stand in for a confirmed first or an anchor."""
from datetime import datetime

from a_share_scanner import current_priority as watch
from chan_bsp.live_generator.l0 import evaluate_l0_setup
from test_a_share_current_l0 import _setup


def _tier(args):
    result = evaluate_l0_setup(**args)
    assert not result["recommendation"] and not result["anchors"]
    return watch.first_buy_watch(result=result, direction="down", **{
        k: args[k] for k in ("recent", "tail", "centers", "strokes", "rows")})


def test_tiers_need_selected_down_centers_and_strict_pens():
    args = _setup("one")
    # At the same current endpoint with no confirmed bottom, only observe.
    args["fractals"] = []
    assert _tier(args)["tier"] == 1
    args["strokes"] = args["strokes"][-1:]
    assert _tier(args)["tier"] == 2
    args["centers"][0]["zd"] = args["centers"][1]["zg"]
    assert _tier(args) is None


def test_review_only_when_later_departure_breaks_member_low():
    args = _setup("one")
    leg = args["tail"]
    prev = dict(leg, t2="2026-12-03 20:35:00", p2=105, low=105, is_sure=True)
    rebound = dict(idx=leg["idx"]+1, t1=prev["t2"], t2="2026-12-03 20:50:00",
                   is_sure=True, p1=105, p2=116, low=105, high=116, direction="up")
    args["recent"].extend([prev, rebound])
    leg.update(idx=leg["idx"]+2, t1=rebound["t2"], p1=116, high=116)
    assert datetime.fromisoformat(leg["t2"]) > datetime.fromisoformat(leg["t1"])
    review = _tier(args)
    assert review["tier"] == 3 and review["evidence"]["prior_low"] == 105
    assert review["evidence"]["rebound_high"] == 116
    leg["p2"] = leg["low"] = args["centers"][-1]["dd"]
    assert _tier(args) is None
    leg["p2"] = leg["low"] = 108.2
    rebound["is_sure"] = False
    assert _tier(args) is None
