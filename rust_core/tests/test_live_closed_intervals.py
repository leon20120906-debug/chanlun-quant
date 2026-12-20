"""Current-only MT5 updates with several closed bars between observations."""
import json
from copy import deepcopy
from unittest.mock import patch

import pytest

from mt5_sync_support.live_bsp_publication import build_live_publication, live_signal_revision
from test_live_bsp_generator import _two_center_down_inputs, _make_terminal_source, _ts
from test_mt5_second_continuity import _bar, _snapshot


def publish(bars, prior, *, bundle=None, native=None, allow=True):
    return build_live_publication(
        bundle=dict(bundle or {}, mt5_generation={"revision": "sha256:" + "a" * 64}),
        klines=bars, native={"source": "test"} if native is None else native, prior=prior,
        symbol="TEST", base_level="1M", closed_prefix_proven=True, allow_alerts=allow,
    )


@pytest.mark.parametrize("problem", ["", "missing", "duplicate", "changed", "bad_price", "rebuild"])
def test_complete_market_interval_not_polling_frequency_authorizes_current_alert(problem):
    bars = [_bar(i) for i in range(10, 47)]
    with patch("chan_bsp.live_generator.generate_live_bsp_snapshot",
               return_value=_snapshot("buy", "WATCH_ZONE", {}, 10)):
        prior = publish(bars[:1], {})["state"]
    if problem == "missing":
        del bars[15]
    if problem == "duplicate":
        bars.insert(15, bars[15])
    if problem == "changed":
        bars[0]["close"] = 100.5
    if problem == "bad_price":
        bars[8]["low"] = None
    with patch("chan_bsp.live_generator.generate_live_bsp_snapshot",
               return_value=_snapshot("buy", "TRIGGERED", {}, 46)) as gen:
        result = publish(bars, prior, allow=problem != "rebuild")
    assert gen.call_count == 1
    assert result["snapshot"]["journal_reconciliation"]["emit_alert"] == (not problem)
    assert gen.call_args.kwargs["remember_first"] == (not problem)


def _first():
    bundle, bars, indic = _two_center_down_inputs()
    native = _make_terminal_source(119, side="buy")
    prior = dict(signal_revision=live_signal_revision(), symbol="TEST", base_level="1M",
                 last_bar_open=_ts(83), native_ready=True)
    with patch("chan_bsp.live_generator.common.compute_macd_rows", return_value=indic):
        result = publish(bars, prior, bundle=bundle, native=native)
    assert result["snapshot"]["dimension_2_bsp_expectation"]["primary"]["stage"] == "TRIGGERED"
    anchor = result["state"]["first_anchors"]["1B"]
    assert anchor["observed_at"] == _ts(120)
    return bundle, bars, native, result["state"]


def append(bars, native, end, price=92):
    for i in range(len(bars), end+1):
        bars.append(dict(time=_ts(i), open=price, close=price, high=price+.5, low=price-.5))
    native.update(as_of_bar_time=_ts(end), as_of_close_time=_ts(end+1))


def test_first_is_frozen_until_the_first_return_then_touch_retires_it():
    from chan_bsp.live_generator import engine
    b, bars, n, state = _first()
    frozen = deepcopy(state["first_anchors"]["1B"])
    append(bars, n, 155)
    with patch.object(engine, "build_interval_nesting_ladder", wraps=engine.build_interval_nesting_ladder) as calc:
        same = publish(bars, state, bundle=b, native=n)
    assert not any(c.args[1]["bsp_type"] == "1B" for c in calc.call_args_list)
    assert same["state"]["first_anchors"]["1B"] == frozen
    assert not same["display"]["markers"]
    assert not same["snapshot"]["journal_reconciliation"]["emit_alert"]
    l1 = b["levels"]["L1"]
    l1["segments"].append(dict(l1["preview_segments"][0], is_sure=True))
    l1["segments"].append(dict(idx=10, t1=_ts(119), t2=_ts(162), p1=89., p2=108.,
                               direction="up", is_sure=True))
    l1["preview_segments"] = [dict(idx=11, t1=_ts(162), t2=_ts(187), p1=108., p2=101.,
                                   direction="down", is_sure=False)]
    append(bars, n, 191, 102)
    ret = publish(bars, same["state"], bundle=b, native=n)
    assert ret["snapshot"]["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == "2B"
    assert ret["state"]["first_anchors"]["1B"] == frozen
    # This hand-built timeline supplies no authoritative L0 projection.
    assert ret["state"]["second_class_tracking"]["1B"]["phase"] == "RETURN_UNVERIFIED"
    assert not ret["display"]["markers"] and not ret["display"]["near_markers"]
    append(bars, n, 227, 103)
    bars[201]["low"] = 89.
    bad = publish(bars, ret["state"], bundle=b, native=n)
    assert bad["state"]["second_class_tracking"]["1B"]["phase"] == "INVALIDATED"
    assert not bad["snapshot"]["journal_reconciliation"]["emit_alert"]
    append(bars, n, 263, 103)
    assert not publish(bars, bad["state"], bundle=b, native=n)["state"]["first_anchors"]


@pytest.mark.parametrize("change", ["history", "endpoint", "member", "origin", "later_low",
                                    "lower_confirmed", "lower_range"])
def test_unverified_first_does_not_survive_revised_evidence(change):
    b, bars, n, state = _first()
    append(bars, n, 155)
    if change == "history":
        bars[67]["close"] += .1
    elif change == "endpoint":
        b["levels"]["L1"]["preview_segments"][0]["t2"] = _ts(118)
    elif change == "member":
        b["centers_by_level"]["L1"][-1]["dd"] -= .1
    elif change == "later_low":
        bars[151]["low"] = 88.
    elif change == "lower_confirmed":
        b["levels"]["L0"]["segments"][0]["is_sure"] = False
    elif change == "lower_range":
        b["levels"]["L0"]["segments"][0]["low"] -= .2
    else:
        state["first_anchors"]["1B"]["observed_at"] = _ts(121)
    result = publish(bars, state, bundle=b, native=n)
    assert not result["state"]["first_anchors"]
    assert not result["snapshot"]["journal_reconciliation"]["emit_alert"]
    assert result["continuity"]["observation_status"] == "ok"


def test_unproven_interval_pauses_but_cannot_rearm_an_old_first_from_a_pivot():
    b, bars, n, state = _first()
    original = deepcopy(state["first_anchors"])
    append(bars, n, 155)
    missing = bars[:130]+bars[131:]
    paused = publish(missing, state, bundle=b, native=n)
    assert not paused["state"]["first_anchors"]
    assert not paused["snapshot"]["journal_reconciliation"]["emit_alert"]
    assert paused["state"]["suspended_first"]["first_anchors"] == original
    append(bars, n, 191)
    later = publish(bars, json.loads(json.dumps(paused["state"])), bundle=b, native=n)
    assert later["state"]["first_anchors"] == original
    assert "suspended_first" not in later["state"]
    assert not later["snapshot"]["journal_reconciliation"]["emit_alert"]
    no_history = publish(bars, {}, bundle=b, native=n)
    assert not no_history["state"]["first_anchors"]


def test_failed_recheck_cannot_reissue_the_same_first_with_a_fresh_time():
    b, bars, n, state = _first()
    append(bars, n, 120)
    bars[20]["high"] += 1.
    _, _, indic = _two_center_down_inputs()
    indic.append(dict(indic[-1], time=_ts(120), macd=.25))
    with patch("chan_bsp.live_generator.common.compute_macd_rows", return_value=indic):
        result = publish(bars, state, bundle=b, native=n)
    assert not result["state"]["first_anchors"]
    assert not result["display"]["markers"]
    assert not result["snapshot"]["journal_reconciliation"]["emit_alert"]


def test_missing_native_evidence_pauses_without_discarding_first():
    bundle, bars, native, state = _first()
    original = deepcopy(state["first_anchors"])
    append(bars, native, 155)
    paused = publish(bars, state, bundle=bundle, native={})
    assert not paused["state"]["first_anchors"]
    assert not paused["display"]["markers"]
    append(bars, native, 191)
    resumed = publish(bars, paused["state"], bundle=bundle, native=native)
    assert resumed["state"]["first_anchors"] == original
    assert not resumed["snapshot"]["journal_reconciliation"]["emit_alert"]


@pytest.mark.parametrize("changed", [False, True])
def test_same_first_survives_parent_settlement_only_at_its_exact_pivot(changed):
    bundle, bars, native, state = _first()
    l1 = bundle["levels"]["L1"]
    l1["segments"].append(dict(l1["preview_segments"][0], is_sure=True))
    bounce = dict(idx=10, t1=_ts(119), t2=_ts(152), p1=89., p2=108., direction="up",
                  is_sure=False)
    l1["preview_segments"] = [bounce]
    l2 = bundle["levels"]["L2"]
    l2["segments"].append(dict(idx=2, t1=_ts(0), t2=_ts(119), p1=130., p2=89.,
                               direction="down", is_sure=True))
    l2["preview_segments"] = [dict(bounce, idx=3, source_start_segment_idx=10)]
    for c in bundle["centers_by_level"]["L1"]:
        c.update(parent_segment_idx=2, is_sure=True)
    if changed:
        bundle["centers_by_level"]["L1"][0]["zg"] = 119.
    append(bars, native, 155, 102)
    move = publish(bars, state, bundle=bundle, native=native)
    if changed:
        assert not move["state"]["first_anchors"]
        return
    assert move["state"]["second_class_tracking"]["1B"]["phase"] == "DEPARTURE"
    assert move["state"]["first_anchors"] == state["first_anchors"]
    l1["segments"].append(dict(bounce, is_sure=True))
    l1["preview_segments"] = [dict(idx=11, t1=_ts(152), t2=_ts(186), p1=108., p2=101.,
                                   direction="down", is_sure=False)]
    append(bars, native, 191, 102)
    follow = publish(bars, move["state"], bundle=bundle, native=native)
    assert follow["snapshot"]["dimension_1_trend_state"]["l1"]["active_centers"] == []
    assert follow["snapshot"]["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == "2B"
    assert follow["state"]["second_class_tracking"]["1B"]["phase"] == "RETURN_UNVERIFIED"
    assert not follow["display"]["markers"] and not follow["display"]["near_markers"]
    assert follow["state"]["first_anchors"] == state["first_anchors"]


def test_a_new_observation_cannot_backfill_an_older_endpoint():
    b, bars, indic = _two_center_down_inputs()
    native = _make_terminal_source(119, side="buy")
    append(bars, native, 127)
    indic.extend(dict(indic[-1], time=_ts(i)) for i in range(120,128))
    prior = dict(signal_revision=live_signal_revision(), symbol="TEST", base_level="1M",
                 last_bar_open=_ts(126), native_ready=True)
    with patch("chan_bsp.live_generator.common.compute_macd_rows", return_value=indic):
        result = publish(bars, prior, bundle=b, native=native)
    assert result["snapshot"]["dimension_3_interval_nesting"]["historical_endpoint_suppressed"]
    assert not result["display"]["markers"] and not result["state"]["first_anchors"]
    assert not result["snapshot"]["journal_reconciliation"]["emit_alert"]


def test_missing_original_proof_cannot_publish_an_untrackable_first():
    bundle, bars, indic = _two_center_down_inputs()
    native = _make_terminal_source(119, side="buy")
    prior = dict(signal_revision=live_signal_revision(), symbol="TEST", base_level="1M",
                 last_bar_open=_ts(118), native_ready=True)
    with patch("chan_bsp.live_generator.common.compute_macd_rows", return_value=indic), \
            patch("chan_bsp.live_generator.engine.bind_first", return_value=None):
        result = publish(bars, prior, bundle=bundle, native=native)
    assert result["continuity"]["observation_status"] == "ok"
    assert not result["state"]["first_anchors"]
    assert not result["display"]["markers"]
    assert not result["snapshot"]["journal_reconciliation"]["emit_alert"]
    assert result["snapshot"]["dimension_3_interval_nesting"]["first_proof_missing"]


def test_long_current_parent_and_persisted_first_keep_their_full_sources():
    from mt5_sync_support.live_bsp_publication import _detached_right_edge
    rows = [dict(t1=_ts(i), t2=_ts(i+1)) for i in range(110)]
    levels = {"L0": {"segments": rows}, "L1": {"segments": rows}}
    previews = {"L1": {"preview_segments": [{"t1": _ts(100)}]},
                "L2": {"preview_segments": [{"t1": _ts(80)}]}}
    data = dict(levels=levels, mt5_segments_by_level=previews)
    current = _detached_right_edge(data)
    assert current["levels"]["L1"]["segments"][0]["t1"] == _ts(80)
    bound = _detached_right_edge(data, first_anchors={
        "1B": {"leg_start": _ts(30), "parent_start": _ts(20), "proof_sha256": "hash"}})
    assert bound["levels"]["L1"]["segments"][0]["t1"] == _ts(20)
    assert bound["levels"]["L0"]["segments"][0]["t1"] == _ts(30)


def test_fixed_origin_observation_cannot_authorize_a_first():
    from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level

    b, bars, indic = _two_center_down_inputs(short=True)
    native = _make_terminal_source(119, side="buy")
    source = b["levels"]["L0"]
    source["segments"][1].update(p2=106., high=106.)
    source["preview_segments"][0].update(p1=106., high=106.)
    rows = [dict(r, idx=i, source_level_local_indices=[i], source_root_l0_segment_indices=[i])
            for i, r in enumerate(source["segments"] + source["preview_segments"], 1)]
    level = _classify_recursive_level(rows, symbol="TEST", level_name="L0", fixed_classification_head=True)
    assert level["payload"]["final_units"][-1]["fixed_origin_break_wait"]
    source["authoritative_chain_evidence"] = {"entry": level}
    prior = dict(signal_revision=live_signal_revision(), symbol="TEST", base_level="1M",
                 last_bar_open=_ts(118), native_ready=True)
    with patch("chan_bsp.live_generator.common.compute_macd_rows", return_value=indic):
        result = publish(bars, prior, bundle=b, native=native)
    assert not result["display"]["markers"]
    assert not result["state"]["first_anchors"]
    assert result["snapshot"]["dimension_3_interval_nesting"]["final_stage"] == "WATCH_ZONE"
