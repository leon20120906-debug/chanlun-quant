"""Synthetic L0 inputs. Only the official projector decides the L1/L2 cuts."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from chan_bsp.live_generator.nesting import _evaluate_step2_l1_structure
from chan_recursive_engine.production_api import build_official_sidepath_snapshot
from mt5_sync_support.live_bsp_publication import build_live_publication, live_signal_revision


def _time(i):
    return str(datetime(2026, 1, 5) + timedelta(minutes=i))


def _inputs(prices, *, reverse=False, last_minutes=1):
    # The same closed quotes must be an exact prefix of each subsequent frame.
    values = [round(250 - x if reverse else x, 8) for x in prices]
    bars, rows = [], []
    for i, (a, b) in enumerate(zip(values, values[1:]), 1):
        sure = i < len(values)-1
        start = len(bars)
        for j in range(60 if sure else last_minutes):
            price = round(a + (b-a)*j/60, 8)
            bars.append(dict(time=_time(len(bars)), open=price, high=price, low=price, close=price))
        end = len(bars)
        p2 = b if sure else round(a+(b-a)*last_minutes/60, 8)
        rows.append(dict(idx=i, begin_idx=start, end_idx=end, t1=_time(start), t2=_time(end),
                         p1=a, p2=p2, low=min(a,p2), high=max(a,p2), is_sure=sure,
                         direction="up" if p2 > a else "down"))
    bars.append(dict(time=_time(end), open=p2, high=p2, low=p2, close=p2))
    return rows, bars


def _frame(n, reverse=False, *, breakout=False, unsettled=False):
    # These numbers generate oscillations in L0. No L1 label, center, leg
    # count or projection flag is provided to the recursive classifier.
    path = [103,131,111,149,132,138,130,136,128,142,127,139,114,120,112,118,
            108.2,111.15,109.15,109.9,109.025,109.775,108.7,109.3]
    if breakout:
        path[17:21] = [151.15,121.15,133.9,119.2]
    prices = path[:1]
    for a, b in zip(path, path[1:]):
        prices.extend(round(a+(b-a)*r, 5) for r in (.72,.45,.78,.5,1))
    # Same two-center departure as the independent 1-minute native replay.
    prices[76:80] = [110.944,113.59,110.356,113.1,109.15,110.1,108.95,110.]
    rows, bars = _inputs(prices[:n+1], reverse=reverse)
    if unsettled:
        rows[-2]["is_sure"] = False
    result = build_official_sidepath_snapshot(rows, symbol="EXAMPLE", base_level="1M")
    assert result["manifest"]["status"] == "ok"
    # The fractal adapter is a fixture at the last closed bar, not a Rust run.
    key = "high" if reverse else "low"
    pivot = bars[-2]
    assert all((pivot[key] > r[key] if reverse else pivot[key] < r[key])
               for r in (bars[-3], bars[-1]))
    fx = dict(type="top" if reverse else "bottom", confirmed=True, formed_at_time=_time(len(bars)),
              left={"time_begin":bars[-3]["time"]}, middle=dict(pivot, time_begin=pivot["time"],
                                                              time_end=pivot["time"]))
    native = dict(as_of_bar_time=bars[-1]["time"], as_of_close_time=fx["formed_at_time"],
                  strokes=[], fractals=[fx])
    return result, bars, native


def _publish(frame, prior):
    bundle, bars, native = frame
    result = build_live_publication(bundle=bundle, klines=bars, native=native, prior=prior,
                                    symbol="EXAMPLE", base_level="1M", allow_alerts=True,
                                    closed_prefix_proven=True)
    assert result["continuity"]["observation_status"] == "ok"
    return result


def test_original_six_legs_do_not_prove_an_l1_rebound():
    # The original diagram had no lower-level subdivisions supporting its
    # rebound. Neither its first local low nor its last one is a proven 2B.
    rows, _ = _inputs([118,110,113,109.5,112.5,108.2,111.15,109.15,109.9,109.025,109.775,108.7],
                      last_minutes=60)
    bundle = build_official_sidepath_snapshot(rows, symbol="EXAMPLE", base_level="1M")
    assert not bundle["levels"]["L1"]["segments"]
    entry = bundle["levels"]["L0"]["authoritative_chain_evidence"]["entry"]
    assert not entry["formal_next_segments"]
    assert [u["unit_type"] for u in entry["payload"]["final_units"]] == ["boundary_pending"]


@pytest.fixture(scope="module", params=[False, True], ids=["buy", "sell"])
def projected(request):
    sell = request.param
    first = _frame(85, sell)
    initial = dict(signal_revision=live_signal_revision(), symbol="EXAMPLE", base_level="1M",
                   last_bar_open=first[1][-37]["time"], native_ready=True)
    start = _publish(first, initial)
    assert list(start["state"]["first_anchors"]) == ["1S" if sell else "1B"]
    pullback = _frame(95, sell)
    assert pullback[1][:len(first[1])] == first[1]
    return sell, start["state"], pullback


def test_only_first_projected_return_can_trigger(projected):
    sell, state, frame = projected
    px = lambda p: round(250-p if sell else p, 5)
    l1 = frame[0]["levels"]["L1"]["segments"]
    assert [r["p2"] for r in l1[-2:]] == [px(108.2), px(111.15)]
    result = _publish(frame, state)
    item, = result["display"]["markers"]
    assert item["bsp_code"] == ("2S" if sell else "2B")
    assert item["event_price"] == px(109.15)
    assert result["state"]["first_anchors"] == state["first_anchors"]
    assert not _publish(frame, result["state"])["snapshot"]["journal_reconciliation"]["emit_alert"]
    evidence = result["snapshot"]["dimension_2_bsp_expectation"]["primary"]["anchor_evidence"]
    assert evidence["first_return"]["ordinal"] == 1
    assert evidence["first_return"]["level"] == "L1"

    # A detached combined setup must still describe that exact same return.
    tail = frame[0]["mt5_segments_by_level"]["L1"]["preview_segments"][0]
    merged = dict(stage="WATCH_ZONE", bsp_type="2S+3S" if sell else "2B+3B",
                  side="sell" if sell else "buy", headline_cn="", _target_leg=tail,
                  anchor_evidence={"second": evidence})
    assert _evaluate_step2_l1_structure(merged, macd_rows=[])["status"] == "WAIT"
    merged.update(bsp_type="2S" if sell else "2B", anchor_evidence=evidence)
    assert _evaluate_step2_l1_structure(merged, macd_rows=[])["status"] == "PASS"
    merged["_target_leg"] = dict(tail, p2=tail["p2"] + .25)
    assert _evaluate_step2_l1_structure(merged, macd_rows=[])["status"] == "WAIT"


def test_first_return_is_visible_before_parent_settles(projected):
    sell, state, _ = projected
    frame = _frame(95, sell, unsettled=True)
    live = _publish(frame, state)
    expected = "2S" if sell else "2B"
    item, = live["display"]["warning_markers"]
    assert item["bsp_code"] == expected and item["alert_eligible"]
    assert item["revocable"] and not item["execution_allowed"] and not item["formal_bsp"]
    assert item["event_price"] == (140.85 if sell else 109.15)
    assert not live["display"]["markers"]
    assert live["state"]["first_anchors"] == state["first_anchors"]
    assert not _publish(frame, live["state"])["snapshot"]["journal_reconciliation"]["emit_alert"]
    bad = dict(frame[2], fractals=[])
    assert not any(m["bsp_code"] == expected for m in
                   _publish((*frame[:2], bad), state)["display"]["warning_markers"])
    cold = _publish(frame, {})
    assert not cold["state"]["first_anchors"]
    assert not any(m["bsp_code"] == expected for m in cold["display"]["warning_markers"])
    broken = deepcopy(frame[1])
    broken[-1]["high" if sell else "low"] = 141.8 if sell else 108.2
    failed = _publish((frame[0], broken, frame[2]), state)
    assert not any(m["bsp_code"] == expected for m in failed["display"]["warning_markers"])


@pytest.mark.parametrize("change", ["no_projection", "changed_root", "wrong_boundary", "unconfirmed",
                                     "moved_window"])
def test_a_labeled_return_cannot_replace_its_projection(projected, change):
    sell, state, frame = projected
    bundle = dict(frame[0])
    levels = bundle["levels"] = dict(bundle["levels"])
    levels["L0"] = dict(levels["L0"])
    levels["L1"] = dict(levels["L1"], segments=deepcopy(levels["L1"]["segments"]))
    if change == "no_projection":
        levels["L0"].pop("authoritative_chain_evidence")
    elif change == "changed_root":
        levels["L1"]["segments"][-1]["source_root_l0_segment_indices"][-1] -= 1
    elif change == "wrong_boundary":
        bundle["mt5_segments_by_level"] = deepcopy(bundle["mt5_segments_by_level"])
        bundle["mt5_segments_by_level"]["L1"]["preview_segments"][0]["source_final_unit_id"] += 1
    elif change == "moved_window":
        rows = levels["L0"]["watch_segments"] = deepcopy(levels["L0"]["watch_segments"])
        rows[-2]["source_root_l0_segment_indices"] = rows[-1]["source_root_l0_segment_indices"]
    else:
        levels["L1"]["segments"][-1]["is_sure"] = False
    out = _publish((bundle, *frame[1:]), state)
    assert not out["display"]["markers"]
    assert not out["snapshot"]["journal_reconciliation"]["emit_alert"]
    assert not out["display"]["near_markers"]


def test_later_lower_low_is_not_a_second_chance(projected):
    sell, state, first = projected
    later = _frame(115, sell)
    assert later[1][:len(first[1])] == first[1]
    correct = [111.15,109.15,109.9,109.025,109.775]
    assert [r["p2"] for r in later[0]["levels"]["L1"]["segments"][-5:]] == [
        round(250-x, 5) if sell else x for x in correct]
    assert later[0]["mt5_segments_by_level"]["L1"]["preview_segments"][0]["p2"] == (
        141.3 if sell else 108.7)
    # Even if the first return was never polled, do not move the first to a later one.
    result = _publish(later, state)
    assert not result["state"]["first_anchors"]
    assert not any(r["bsp_code"].startswith("2") for r in result["display"]["markers"])


def test_reassigned_return_start_cannot_restart_the_same_first(projected):
    sell, state, frame = projected
    confirmed = _publish(frame, state)
    prior = deepcopy(confirmed["state"])
    side = "1S" if sell else "1B"
    prior["second_class_tracking"][side]["return_origin"]["departure_price"] += .1
    changed = _publish(frame, prior)
    assert not changed["display"]["markers"]
    assert not changed["state"]["second_class_tracking"][side]["active"]


@pytest.mark.parametrize("sell", [False, True])
def test_only_the_firsts_own_center_can_qualify_a_combined_return(sell):
    original = _frame(85, sell, breakout=True)
    prior = dict(signal_revision=live_signal_revision(), symbol="EXAMPLE", base_level="1M",
                 last_bar_open=original[1][-37]["time"], native_ready=True)
    state = _publish(original, prior)["state"]
    frame = _frame(95, sell, breakout=True)
    assert frame[1][:len(original[1])] == original[1]
    confirmed = _publish(frame, state)
    candidate = confirmed["snapshot"]["dimension_2_bsp_expectation"]["primary"]
    assert candidate["bsp_type"] == ("2S+3S" if sell else "2B+3B")
    assert candidate["stage"] == "TRIGGERED"
    assert not confirmed["snapshot"]["dimension_1_trend_state"]["l1"]["active_centers"]
    assert candidate["invalidation_price"] == (132 if sell else 118)
    assert confirmed["display"]["markers"][0]["alert_eligible"]
    wrong = deepcopy(state)
    wrong["first_anchors"]["1S" if sell else "1B"]["origin_center"]["zg"] += .1
    assert not _publish(frame, wrong)["display"]["markers"]
    # An earlier wick touches B without breaking the final low/high.
    bars = deepcopy(frame[1])
    bars[-200]["high" if sell else "low"] = candidate["invalidation_price"]
    held = _publish((frame[0], bars, frame[2]), confirmed["state"])
    marker, = held["display"]["markers"]
    assert marker["bsp_code"] == ("2S" if sell else "2B")
    assert not marker["alert_eligible"]
