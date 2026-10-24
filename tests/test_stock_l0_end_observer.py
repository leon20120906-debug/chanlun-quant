from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta

import a_share_scanner.l0_end_observer as observer


def _rows(count: int = 60) -> list[dict]:
    start = datetime(2026, 7, 1, 9, 35)
    rows = []
    for idx in range(count):
        close = 10.0
        rows.append({"time": (start + timedelta(minutes=5 * idx)).strftime("%Y-%m-%d %H:%M:%S"),
                     "closed_at": (start + timedelta(minutes=5 * idx)).strftime("%Y-%m-%d %H:%M:%S"),
                     "open": close, "high": 10.5, "low": 9.5, "close": close, "volume": 100 + idx})
    rows[0].update(open=11.8, high=12.0, low=11.5, close=11.7)
    rows[2].update(open=9.2, high=9.4, low=9.0, close=9.1)
    rows[4].update(open=10.8, high=11.0, low=10.5, close=10.9)
    rows[6].update(open=8.3, high=8.5, low=8.0, close=8.2)
    rows[8].update(open=8.6, high=9.0, low=8.4, close=8.8)
    rows[9].update(open=10.8, high=11.4, low=10.7, close=11.2)
    rows[10].update(open=11.1, high=11.3, low=10.8, close=11.0)
    return rows


def _bundle() -> dict:
    atom = {"idx": 1, "begin_idx": 0, "end_idx": 6, "dir": "DOWN", "direction": "down",
            "t1": "2026-07-01 09:35:00", "t2": "2026-07-01 10:05:00", "p1": 12.0, "p2": 8.0,
            "is_sure": False, "source_root_l0_segment_indices": [1]}
    entry = {"idx": 5, "begin_idx": -2, "end_idx": -1, "dir": "DOWN", "direction": "down",
             "t1": "2026-07-01 09:25:00", "t2": "2026-07-01 09:30:00", "p1": 13.0, "p2": 11.0,
             "is_sure": True, "source_root_l0_segment_indices": [5]}
    connector = {"idx": 6, "begin_idx": -1, "end_idx": 0, "dir": "UP", "direction": "up",
                 "t1": "2026-07-01 09:30:00", "t2": "2026-07-01 09:35:00", "p1": 11.0, "p2": 12.0,
                 "is_sure": True, "source_root_l0_segment_indices": [6]}
    unit = {"final_unit_id": 9, "completion_state": "forming", "direction": "down",
            "unit_type": "boundary_pending",
            "is_sure": False, "boundary_pending_side": "suffix", "forming_kind": "raw_pending",
            "unresolved_reason": "rightmost_walk_still_forming", "segment_indices": [5, 6, 1]}
    return {"analysis_report": {"levels": [{"level": "L0", "payload": {
        "segments": [entry, connector, atom], "final_units": [unit]}}]}}


def _rust(rows: list[dict], *, bottom: bool) -> dict:
    strokes = [
        {"idx": 0, "begin_bar_idx": 0, "end_bar_idx": 2, "begin_klc_idx": 0, "end_klc_idx": 2,
         "direction": "down", "t1": rows[0]["time"], "t2": rows[2]["time"], "p1": 12.0, "p2": 9.0,
         "is_sure": True, "is_virtual": False},
        {"idx": 1, "begin_bar_idx": 2, "end_bar_idx": 4, "begin_klc_idx": 2, "end_klc_idx": 4,
         "direction": "up", "t1": rows[2]["time"], "t2": rows[4]["time"], "p1": 9.0, "p2": 11.0,
         "is_sure": True, "is_virtual": False},
        {"idx": 2, "begin_bar_idx": 4, "end_bar_idx": 6, "begin_klc_idx": 4, "end_klc_idx": 6,
         "direction": "down", "t1": rows[4]["time"], "t2": rows[6]["time"], "p1": 11.0, "p2": 8.0,
         "is_sure": False, "is_virtual": True},
    ]
    native = {"idx": 0, "begin_bar_idx": 0, "end_bar_idx": 6, "direction": "down",
              "t1": rows[0]["time"], "t2": rows[6]["time"], "p1": 12.0, "p2": 8.0,
              "is_sure": False, "constituent_stroke_indices": [0, 1, 2]}
    fractals = []
    if bottom:
        fractals.append({"idx": 6, "type": "bottom", "confirmed": True, "formed_at_bar_idx": 8,
                         "formed_at_time": "deliberately-wrong-open-label",
                         "middle": {"low": 8.0}, "right": {"raw_end_bar_idx": 8}})
    return {"segments": [{"idx": 0, "begin_idx": 0, "end_idx": 6, "dir": "DOWN",
                           "t1": rows[0]["time"], "t2": rows[6]["time"], "p1": 12.0, "p2": 8.0,
                           "is_sure": False}],
            "terminal_source": {"as_of_bar_time": rows[-1]["time"], "segments": [native],
                                "strokes": strokes, "fractals": fractals}}


def _patch_macd(monkeypatch) -> None:
    monkeypatch.setattr(observer, "build_segment_macd_metrics_by_idx",
                        lambda **_: {1: {"macd_revision": "m"}, 2: {"macd_revision": "m"}})
    monkeypatch.setattr(observer, "strict_segment_macd_divergence",
                        lambda *_args, **_kwargs: {"available": True, "strict_macd_divergence": True,
                                                   "macd_area_shrink": True, "dif_divergence": True})


def _outer_watch(rows: list[dict]) -> dict:
    payload = _bundle()["analysis_report"]["levels"][0]["payload"]
    atoms = {row["idx"]: row for row in payload["segments"]}
    unit = payload["final_units"][-1]
    return {"events": [{
        "event_id": "outer-trend", "symbol": "600000", "base_level": "5M", "target_level": "L0",
        "side": "buy", "state": "WATCH", "observation_category": "STRUCTURE_DIVERGENCE_PREDICTION",
        "event_time": rows[6]["time"], "event_price": 8.0, "observed_at": rows[-1]["time"],
        "divergence_prediction": {"status": "WATCH_ONLY", "qualified": True,
                                  "divergence_kind": "TREND_DIVERGENCE",
                                  "previous_center": {"center_id": 1},
                                  "comparison_center": {"center_id": 2},
                                  "macd_auxiliary": {"strict_macd_divergence": True},
                                  "entry_leg": deepcopy(atoms[5]), "exit_leg": deepcopy(atoms[1])},
        "critical_leg": {"segment_idx": 1, "root_l0_segment_indices": [1]},
        "owner_unit": {"final_unit_id": unit["final_unit_id"],
                       "segment_indices": list(unit["segment_indices"]), "direction": "down",
                       "completion_state": "forming", "unit_type": "boundary_pending",
                       "forming_kind": "raw_pending", "current_leave_segment_idx": 1},
    }]}


def _step(previous: dict, rows: list[dict], observed_at: str, *, bottom: bool, replay: bool = True,
          outer_watch: dict | None = None):
    outer_watch = _outer_watch(rows) if outer_watch is None else outer_watch
    return observer.reconcile_l0_end_observer(
        previous, bundle=_bundle(), rust_payload=_rust(rows, bottom=bottom), rows=rows,
        symbol="600000", base_level="5M", strategy_revision="rev", observed_at=observed_at,
        replay=replay, outer_watch_bundle=outer_watch)


def test_prefix_replay_advances_four_watch_only_stages(monkeypatch):
    _patch_macd(monkeypatch)
    rows = _rows()
    state, public = _step({}, rows[:7], "2026-10-10T10:00:00+08:00", bottom=False)
    event = public["events"][0]
    assert event["stage"] == "END_CANDIDATE"
    first_seen = event["first_seen_at"]

    state, public = _step(state, rows[:9], "2026-10-10T10:01:00+08:00", bottom=True)
    assert public["events"][0]["stage"] == "BOTTOM_FRACTAL"
    assert public["events"][0]["stage_evidence"]["BOTTOM_FRACTAL"]["evidence_time"] == rows[8]["closed_at"]
    state, public = _step(state, rows[:10], "2026-10-10T10:02:00+08:00", bottom=True)
    assert public["events"][0]["stage"] == "BREAKOUT"
    state, public = _step(state, rows[:11], "2026-10-10T10:03:00+08:00", bottom=True)
    event = public["events"][0]
    assert event["stage"] == "RETEST_HOLDS"
    assert event["first_seen_at"] == first_seen
    assert event["bsp_code"] is None
    assert event["evidence"]["parent_unit_direction"] == "down"
    assert event["formal_bsp"] is event["execution_claimed"] is event["formal_completion"] is False
    assert event["confirmation_time"] is None
    assert event["native_segment_end"]["confirmed"] is False
    assert event["whole_segment_stroke_analysis"]["stroke_count"] == 3
    assert [row["kind"] for row in event["transitions"]] == [
        "FIRST_SEEN", "BOTTOM_FRACTAL", "BREAKOUT", "RETEST_HOLDS"]


def test_last_three_macd_does_not_select_or_confirm_end(monkeypatch):
    _patch_macd(monkeypatch)
    monkeypatch.setattr(observer, "strict_segment_macd_divergence", lambda *_a, **_k: {
        "available": True, "strict_macd_divergence": False})
    _, public = _step({}, _rows()[:11], "actually-processed-now", bottom=True)
    event = public["events"][0]
    assert event["stage"] == "RETEST_HOLDS"
    assert event["stroke_exhaustion"]["status"] == "LOCAL_EXHAUSTION_NOT_OBSERVED"
    assert event["native_segment_end"]["confirmed"] is False
    assert event["bsp_code"] is None


def test_internal_prediction_discovery_is_not_backfilled_to_price_watch(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    rows = _rows()
    def analyze(**kwargs):
        qualified = len(kwargs['rows']) >= 9
        return {"qualified": qualified, "terminal_qualified": qualified,
                "prediction_kind": "CURRENT_TERMINAL_INTERCENTER_MACD_AREA_DIVERGENCE",
                "success_probability": {"status": "UNKNOWN", "value": None}}
    monkeypatch.setattr(prediction, 'analyze_internal_prediction', analyze)
    state, public = _step({}, rows[:7], 'first-price-watch', bottom=False)
    assert public['prediction_candidates'] == []
    state, public = _step(state, rows[:9], 'later-structural-detection', bottom=True)
    candidate = public['prediction_candidates'][0]
    assert candidate['first_seen_at'] == 'later-structural-detection'
    assert candidate['first_seen_market_time'] == rows[8]['time']
    assert candidate['event_time'] == rows[6]['time']
    assert candidate['bsp_code'] is None and candidate['formal_bsp'] is False
    rows[11].update(low=7.9)
    _, public = _step(state, rows[:12], 'new-low-now', bottom=True)
    assert not public['prediction_candidates']
    assert public['ended_predictions'][0]['state'] == 'INVALIDATED'


def _real_parent_geometry(prices):
    rows = _rows()
    strokes = []
    for i, (left, right) in enumerate(zip(prices, prices[1:])):
        direction = 'down' if i % 2 == 0 else 'up'
        begin, end = 2*i, 2*i+2
        rows[begin]['high' if direction == 'down' else 'low'] = left
        rows[end]['low' if direction == 'down' else 'high'] = right
        strokes.append(dict(idx=291+i, begin_bar_idx=begin, end_bar_idx=end,
                            direction=direction, t1=rows[begin]['time'], t2=rows[end]['time'],
                            p1=left, p2=right, is_sure=True, is_virtual=False))
    parent = dict(idx=0, direction='down', begin_bar_idx=strokes[0]['begin_bar_idx'],
                  end_bar_idx=strokes[-1]['end_bar_idx'], t1=strokes[0]['t1'],
                  t2=strokes[-1]['t2'], p1=strokes[0]['p1'], p2=strokes[-1]['p2'],
                  constituent_stroke_indices=[row['idx'] for row in strokes])
    return rows, strokes, parent


def _nineteen_pen_geometry():
    return _real_parent_geometry([
        1.03999, 1.03847, 1.03896, 1.03843, 1.03985,
        1.03884, 1.03926, 1.03762, 1.03808, 1.03687,
        1.03742, 1.03645, 1.03855, 1.03764, 1.03794,
        1.03643, 1.03719, 1.03494, 1.03645, 1.03413,
    ])


def test_internal_model_uses_current_parent_pens_without_V33_or_DDGG(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    rows, strokes, parent = _nineteen_pen_geometry()
    def metrics(**kwargs):
        areas = {(297, 298, 299): 3.0, (303, 304, 305): 2.0, (309,): 1.0}
        return {row['idx']: {'negative_area': areas[tuple(row['native_stroke_indices'])],
                             'bar_count': 3} for row in kwargs['segments']}
    monkeypatch.setattr(prediction, 'build_segment_macd_metrics_by_idx', metrics)
    proof = prediction.analyze_internal_prediction(strokes=strokes, rows=rows,
                                                   parent=parent, symbol='EURUSD')
    assert proof['classifier_calls'] == 0
    assert [row['core_pen_positions'] for row in proof['centers']] == [[2,3,4],[10,11,12],[16,17,18]]
    assert proof['historical_divergence'] is proof['terminal_qualified'] is True
    assert proof['formal_bsp'] is False


def test_intercenter_area_ignores_DIF_DEA_and_uses_area_only(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    rows, strokes, parent = _nineteen_pen_geometry()
    def metrics(**kwargs):
        areas = {(297, 298, 299): 3.0, (303, 304, 305): 2.0, (309,): 1.0}
        return {row['idx']: {'negative_area': areas[tuple(row['native_stroke_indices'])],
                             'bar_count': 3, 'dif_low': -9.0, 'dea_low': -9.0}
                for row in kwargs['segments']}
    monkeypatch.setattr(prediction, 'build_segment_macd_metrics_by_idx', metrics)
    proof = prediction.analyze_internal_prediction(strokes=strokes, rows=rows,
                                                   parent=parent, symbol='EURUSD')
    assert proof['macd']['macd_area_shrink'] is True
    assert proof['macd']['dif_divergence'] is False
    assert proof['macd']['dea_divergence'] is False
    assert proof['qualified'] is True


def test_historical_intercenter_shrink_never_promotes_current_terminal(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    rows, strokes, parent = _nineteen_pen_geometry()
    def metrics(**kwargs):
        areas = {(297, 298, 299): 3.0, (303, 304, 305): 2.0, (309,): 4.0}
        return {row['idx']: {'negative_area': areas[tuple(row['native_stroke_indices'])],
                             'bar_count': 3} for row in kwargs['segments']}
    monkeypatch.setattr(prediction, 'build_segment_macd_metrics_by_idx', metrics)
    proof = prediction.analyze_internal_prediction(strokes=strokes, rows=rows,
                                                   parent=parent, symbol='EURUSD')
    assert proof['historical_divergence'] is True
    assert proof['terminal_qualified'] is proof['qualified'] is False
    assert proof['status'] == 'NO_DIVERGENCE'


def test_withdrawn_internal_prediction_keeps_first_terminal_reason(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    def analyze(**kwargs):
        qualified = len(kwargs['rows']) <= 9
        return {'qualified': qualified, 'terminal_qualified': qualified,
                'prediction_kind': 'CURRENT_TERMINAL_INTERCENTER_MACD_AREA_DIVERGENCE',
                'success_probability': {'status': 'UNKNOWN', 'value': None}}
    monkeypatch.setattr(prediction, 'analyze_internal_prediction', analyze)
    rows = _rows()
    state, _ = _step({}, rows[:9], 'first-structural', bottom=True)
    state, public = _step(state, rows[:11], 'structure-withdrawn-now', bottom=True)
    assert public['ended_predictions'][0]['state'] == 'WITHDRAWN'
    rows[11].update(low=7.9)
    _, public = _step(state, rows[:12], 'parent-new-low-later', bottom=True)
    ended = public['ended_predictions'][0]
    assert ended['state'] == 'WITHDRAWN'
    assert ended['withdrawn_at'] == 'structure-withdrawn-now'
    assert ended['reason'] == 'current_terminal_intercenter_area_not_qualified'


def test_divergence_signal_waits_only_for_current_confirmed_bottom_fractal(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    monkeypatch.setattr(prediction, 'analyze_internal_prediction', lambda **_: {
        'qualified': True, 'terminal_qualified': True,
        'prediction_kind': 'CURRENT_TERMINAL_INTERCENTER_MACD_AREA_DIVERGENCE',
        'success_probability': {'status': 'UNKNOWN', 'value': None}})
    rows = _rows()
    state, public = _step({}, rows[:7], 'divergence-only', bottom=False)
    assert public['events'][0]['internal_structure_analysis']['qualified'] is True
    assert public['prediction_candidates'] == []
    state, public = _step(state, rows[:8], 'right-bar-not-closed-yet', bottom=True)
    assert public['prediction_candidates'] == []
    state, public = _step(state, rows[:9], 'both-conditions-now', bottom=True)
    signal = public['prediction_candidates'][0]
    assert signal['first_seen_at'] == 'both-conditions-now'
    assert signal['first_seen_market_time'] == rows[8]['time']
    assert signal['first_seen_signal_price'] == rows[8]['close']
    assert signal['candidate_low'] == 8.0
    assert signal['outer_divergence_evidence']['qualified'] is True
    assert signal['outer_divergence_evidence']['critical_leg']['root_l0_segment_indices'] == [1]
    assert signal['outer_divergence_evidence']['exit_leg']['idx'] == 1
    assert signal['bottom_fractal_evidence']['evidence_time'] == rows[8]['closed_at']
    assert public['events'][0]['stage'] == 'BOTTOM_FRACTAL'
    assert public['events'][0]['native_segment_end']['confirmed'] is False
    _, public = _step(state, rows[:10], 'later-breakout', bottom=True)
    assert public['events'][0]['stage'] == 'BREAKOUT'
    assert public['prediction_candidates'][0]['first_seen_at'] == 'both-conditions-now'
    assert public['prediction_candidates'][0]['first_seen_signal_price'] == rows[8]['close']
    assert public['prediction_candidates'][0]['formal_bsp'] is False


def test_internal_divergence_and_fractal_are_not_public_without_outer_trend(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    monkeypatch.setattr(prediction, 'analyze_internal_prediction', lambda **_: {
        'qualified': True, 'terminal_qualified': True,
        'prediction_kind': 'CURRENT_TERMINAL_INTERCENTER_MACD_AREA_DIVERGENCE',
        'success_probability': {'status': 'UNKNOWN', 'value': None}})
    rows = _rows()[:9]
    _, public = _step({}, rows, 'processed-now', bottom=True, outer_watch={'events': []})
    event = public['events'][0]
    assert event['internal_structure_analysis']['qualified'] is True
    assert event['prediction_trigger']['outer_trend_divergence_qualified'] is False
    assert event['prediction_trigger']['confirmed_bottom_fractal']['evidence_time'] == rows[8]['time']
    assert public['prediction_candidates'] == []


def test_outer_binding_rejects_unrelated_root_owner_C_and_cutoff(monkeypatch):
    _patch_macd(monkeypatch)
    rows = _rows()[:9]
    _, public = _step({}, rows, 'processed-now', bottom=True)
    event = public['events'][0]
    valid = _outer_watch(rows)
    accepted = observer._outer_trend_divergence_binding(
        event, bundle=_bundle(), rust_payload=_rust(rows, bottom=True),
        outer_watch_bundle=valid, cutoff=rows[-1]['time'])
    assert accepted['qualified'] is True

    mutations = []
    root = deepcopy(valid)
    root['events'][0]['critical_leg']['root_l0_segment_indices'] = [99]
    mutations.append(root)
    owner = deepcopy(valid)
    owner['events'][0]['owner_unit']['final_unit_id'] = 99
    mutations.append(owner)
    terminal_c = deepcopy(valid)
    terminal_c['events'][0]['divergence_prediction']['exit_leg']['idx'] = 6
    mutations.append(terminal_c)
    cutoff = deepcopy(valid)
    cutoff['events'][0]['observed_at'] = rows[-2]['time']
    mutations.append(cutoff)
    assert all(observer._outer_trend_divergence_binding(
        event, bundle=_bundle(), rust_payload=_rust(rows, bottom=True),
        outer_watch_bundle=item, cutoff=rows[-1]['time'])['qualified'] is False
        for item in mutations)


def test_outer_proof_withdrawal_keeps_first_discovery_and_terminal_reason(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    monkeypatch.setattr(prediction, 'analyze_internal_prediction', lambda **_: {
        'qualified': True, 'terminal_qualified': True,
        'prediction_kind': 'CURRENT_TERMINAL_INTERCENTER_MACD_AREA_DIVERGENCE',
        'success_probability': {'status': 'UNKNOWN', 'value': None}})
    rows = _rows()
    state, public = _step({}, rows[:9], 'first-all-three', bottom=True)
    first = public['prediction_candidates'][0]
    state, public = _step(state, rows[:10], 'outer-gone', bottom=True, outer_watch={'events': []})
    ended = public['ended_predictions'][0]
    assert ended['state'] == 'WITHDRAWN'
    assert ended['first_seen_at'] == first['first_seen_at'] == 'first-all-three'
    assert ended['reason'] == 'current_outer_trend_divergence_missing_or_binding_changed'
    rows[10].update(low=7.9, close=8.1)
    state, public = _step(state, rows[:11], 'still-gone', bottom=True, outer_watch={'events': []})
    ended = public['ended_predictions'][0]
    assert ended['withdrawn_at'] == 'outer-gone'
    assert ended['reason'] == 'current_outer_trend_divergence_missing_or_binding_changed'


def test_same_prefix_price_or_age_end_outranks_outer_withdrawal(monkeypatch):
    import a_share_scanner.internal_prediction as prediction
    monkeypatch.setattr(prediction, 'analyze_internal_prediction', lambda **_: {
        'qualified': True, 'terminal_qualified': True,
        'prediction_kind': 'CURRENT_TERMINAL_INTERCENTER_MACD_AREA_DIVERGENCE',
        'success_probability': {'status': 'UNKNOWN', 'value': None}})
    for terminal_state in ('INVALIDATED', 'EXPIRED'):
        rows = _rows()
        state, _ = _step({}, rows[:9], 'first-all-three', bottom=True)
        if terminal_state == 'INVALIDATED':
            rows[9].update(low=7.9, close=8.1)
            terminal_rows = rows[:10]
        else:
            terminal_rows = rows[:56]
        _, public = _step(state, terminal_rows, 'same-prefix-terminal', bottom=True,
                          outer_watch={'events': []})
        ended = public['ended_predictions'][0]
        assert ended['state'] == terminal_state
        assert ended['reason'] == ('new_low_below_frozen_candidate_E' if terminal_state == 'INVALIDATED'
                                    else 'candidate_age_exceeded_48_closed_bars')
        assert 'withdrawn_at' not in ended


def test_whole_profile_retains_early_pens_and_all_directional_comparisons():
    from a_share_scanner.stroke_profile import analyze_whole_stroke_profile
    rows = _rows()
    strokes = _rust(rows, bottom=True)["terminal_source"]["strokes"]
    strokes = [*strokes, {**strokes[1], "idx": 3, "t1": rows[6]["time"], "t2": rows[8]["time"]},
               {**strokes[2], "idx": 4, "t1": rows[8]["time"], "t2": rows[10]["time"]}]
    result = analyze_whole_stroke_profile(strokes=strokes, rows=rows)
    assert [row["stroke"]["idx"] for row in result["strokes"]] == [0, 1, 2, 3, 4]
    assert [r["previous_stroke_idx"] for r in result["terminal_vs_all_prior_directional_comparisons"]] == [0, 2]
    assert len(result["sequential_directional_comparisons"]) == 2
    assert result["strict_internal_structure_verified"] is False


def test_new_low_invalidates_frozen_E_without_moving_identity(monkeypatch):
    _patch_macd(monkeypatch)
    rows = _rows()
    state, public = _step({}, rows[:11], "obs-1", bottom=True)
    event_id = public["events"][0]["event_id"]
    rows[11].update(low=7.9, close=8.1)
    state, public = _step(state, rows[:12], "obs-2", bottom=True)
    assert public["events"] == []
    assert public["ended_events"][0]["event_id"] == event_id
    assert public["ended_events"][0]["state"] == "INVALIDATED"
    assert public["ended_events"][0]["candidate_low"] == 8.0
    assert public["ended_events"][0]["reason"] == "new_low_below_frozen_candidate_E"


def test_candidate_expires_after_48_closed_bars(monkeypatch):
    _patch_macd(monkeypatch)
    rows = _rows()
    for row in rows[7:]:
        row.update(high=10.5, low=9.0, close=10.0)
    initial, _ = _step({}, rows[:7], "obs-1", bottom=False)
    state, public = _step(initial, rows[:56], "obs-2", bottom=False)
    assert public["events"] == []
    assert public["ended_events"][0]["state"] == "EXPIRED"
    assert public["ended_events"][0]["reason"] == "candidate_age_exceeded_48_closed_bars"
    assert public["ended_events"][0]["event_age_bars"] == 49
    rows[58].update(low=7.9, close=8.1)
    _, batch = _step(initial, rows, "obs-3", bottom=False)
    assert batch["ended_events"][0]["state"] == "EXPIRED"
    assert batch["ended_events"][0]["transitions"][-1]["evidence_time"] == rows[55]["time"]
    _, incremental = _step(state, rows, "obs-3", bottom=False)
    assert next(iter(incremental["events"]), None) is None
    assert incremental["ended_events"] == []


def test_cold_prefix_records_processing_time_instead_of_backfilling(monkeypatch):
    _patch_macd(monkeypatch)
    rows = _rows()[:11]
    state, public = _step({}, rows, "2026-10-10T12:00:00+08:00", bottom=True)
    event = public["events"][0]
    assert event["stage"] == "RETEST_HOLDS"
    assert event["first_seen_at"] == "2026-10-10T12:00:00+08:00"
    assert event["first_seen_market_time"] == rows[-1]["closed_at"]
    assert {value["observed_at"] for value in event["stage_first_seen"].values()} == {
        "2026-10-10T12:00:00+08:00"}
    assert event["stage_evidence"]["BOTTOM_FRACTAL"]["evidence_time"] == rows[8]["closed_at"]
    assert state["replay"] is True
    assert [(transition["from_stage"], transition["to_stage"]) for transition in event["transitions"]] == [
        (None, "END_CANDIDATE"), ("END_CANDIDATE", "BOTTOM_FRACTAL"),
        ("BOTTOM_FRACTAL", "BREAKOUT"), ("BREAKOUT", "RETEST_HOLDS")]


def test_changed_retained_prefix_resets_state_explicitly(monkeypatch):
    _patch_macd(monkeypatch)
    rows = _rows()
    state, public = _step({}, rows[:7], "obs-1", bottom=False)
    first_id = public["events"][0]["event_id"]
    changed = deepcopy(rows[:7])
    changed[3]["close"] = 10.1
    state, public = _step(state, changed, "obs-2", bottom=False)
    assert state["previous_prefix_verified"] is False
    assert state["reset_reason"] == "source_prefix_mismatch"
    assert public["events"][0]["event_id"] == first_id
    assert public["events"][0]["first_seen_at"] == "obs-2"
    assert state["symbol"] == "600000"
    earlier = dict(rows[0], time="2026-07-01 09:30:00", closed_at="2026-07-01 09:30:00")
    usable, verified, reason = observer._previous_is_usable(
        state, [earlier, *changed], symbol="600000", base_level="5M",
        strategy_revision="rev", replay=True, cutoff=changed[-1]["time"])
    assert usable is verified is False and reason == "source_prefix_mismatch"
