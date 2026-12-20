"""A-share 5M live rules. Assertions cover the decision before publishing."""
from __future__ import annotations

from datetime import datetime, timedelta
import json

import pytest

from a_share_scanner import current_l0 as stock
from a_share_scanner.position_ledger import load_position_ledger
from chan_bsp.live_generator.l0 import evaluate_l0_setup


def _ledger(path, **overrides):
    pos = dict(symbol="sh.600000", position_id="lot", opened_at="2026-12-10 14:00:00",
               quantity=100, sellable_quantity=100)
    pos.update(overrides)
    path.write_text(json.dumps(dict(schema_version="a_share_position_ledger_v1",
        as_of="2026-12-11 09:00:00", valid_until="2026-12-11 15:30:00", positions=[pos])))
    return load_position_ledger(path)


def test_holding_gate_before_sell_evaluation(tmp_path, monkeypatch):
    now = datetime(2026, 12, 11, 15, 5)
    stamp = "2026-12-11 15:00:00"
    check = dict(symbol="sh.600000", bar_time=stamp, now=now)
    path = tmp_path / "holdings.json"
    ledger = _ledger(path)
    assert stock.can_scan_sell(**check, ledger=ledger)
    assert not stock.can_scan_sell(**dict(check, now=now + timedelta(hours=1)), ledger=ledger)
    assert not stock.can_scan_sell(**dict(check, bar_time="2026-12-10 15:00:00"), ledger=ledger)
    for other in (load_position_ledger(None), _ledger(path, sellable_quantity=0),
                  _ledger(path, sold_quantity=100, sellable_quantity=0),
                  _ledger(path, symbol="sh.600004"), _ledger(path, closed_at=stamp)):
        assert not stock.can_scan_sell(**check, ledger=other)

    # A rising right edge cannot confirm a sell without a holding.  It may
    # still enter the current-only lower-level detector for a buy candidate.
    monkeypatch.setattr(stock, "run_rust_l0", lambda *a, **kw: {
        "segments": [{"dir": "UP", "p1": 1, "p2": 2}], "bar_count": 800})
    observed = []
    def evaluate(**kwargs):
        observed.append(kwargs["allow_sell"])
        return dict(status="NO_CURRENT_SIGNAL", recommendation=None, anchors={},
                    diagnostic={"reason_code":"SELL_SCAN_SKIPPED_UNHELD"})
    monkeypatch.setattr(stock, "_evaluate_native", evaluate)
    rows = [{"time": str(now - timedelta(minutes=5*i))} for i in range(800, 0, -1)]
    result = stock.analyze_current_l0(symbol="sh.600000", rows=rows, ledger=load_position_ledger(None),
                                     now=now, previous=None, work_dir=tmp_path)
    assert result["recommendation"] is None and not result["sell_enabled"] and observed == []


def _setup(kind, sell=False, *, single=False):
    def price(p):
        return round(220 - p if sell else p, 6)

    def stamp(i):
        return str(datetime(2026, 12, 1) + timedelta(minutes=5*i))

    def leg(i, start, end, a, b, sure=True):
        a, b = price(a), price(b)
        return dict(idx=i, t1=stamp(start), t2=stamp(end), p1=a, p2=b, low=min(a,b), high=max(a,b),
                    direction="up" if b>a else "down", is_sure=sure)

    def center(i, a, b, lo, hi):
        zd, zg = sorted([price(a), price(b)])
        dd, gg = sorted([price(lo), price(hi)])
        return dict(start_seg_idx=i, end_seg_idx=i+2, zd=zd, zg=zg, dd=dd, gg=gg, is_sure=True,
                    segment_count=3, start_time=stamp(times[i-1]), end_time=stamp(times[i+2]),
                    core_segment_indices=[i,i+1,i+2], segment_indices=[i,i+1,i+2],
                    parent_source_level_local_indices=list(range(1, len(outer))))

    paths = {"one": [146,132,138,130,136,114,120,112,118],
             "two": [130,110,120,100,118],
             "three": [90,110,100,107,101,118], "touch": [90,110,100,108.2,101,118],
             "range": [132,114,120,112,118]}
    outer = paths[kind]
    pens = [118,110,113,109.5,112.5,108.2]
    durations = [32,22,22,22,13]
    if kind == "one" and not single:
        pens = [118,110.944,113.59,110.356,113.1,109.15,110.1,108.95,110.,108.2]
        durations = [21,10,10,10,32,22,22,22,13]
    bars, times = [], []

    def bar(x):
        bars.append(dict(time=stamp(len(bars)), open=price(x), close=price(x), low=price(x), high=price(x)))

    start = outer[0] + (10 if kind in ("three", "touch") else -10)
    for _ in range(300):
        bar(start)
    for j in range(1, 31):
        bar(start + (outer[0]-start)*j/30)
    times.append(len(bars)-1)
    for path, lengths in [(outer, [40]*(len(outer)-2)+[190]), (pens, durations)]:
        for a,b,n in zip(path, path[1:], lengths):
            for j in range(1, n+1):
                bar(a+(b-a)*j/n)
            times.append(len(bars)-1)
    bar(110.1)
    k = len(outer)-1
    recent = [leg(i+1, times[i], times[i+1], a,b) for i,(a,b) in enumerate(zip(outer,outer[1:]))]
    tail = leg(k+1,times[k],times[-1],118,108.2,False)
    strokes = [leg(i,times[k+i],times[k+i+1],a,b,i<len(pens)-2) for i,(a,b) in enumerate(zip(pens,pens[1:]))]
    frac = dict(type="top" if sell else "bottom", confirmed=True, formed_at_time=bars[-1]["time"],
                middle=dict(time_begin=tail["t2"],time_end=tail["t2"],low=price(108.2),high=price(108.2)),
                left=dict(time_begin=bars[-3]["time"]))
    centers, third, anchors = [], None, {}
    if kind == "one":
        centers = [center(2,132,136,130,138), center(6,114,118,112,120)]
    elif kind == "range":
        centers = [center(2,114,118,112,120)]
    elif kind == "two":
        a=recent[-2]
        anchors["1S" if sell else "1B"] = dict(source="live_l0_first_trigger", leg_start=a["t1"],
            direction=a["direction"], start_price=a["p1"], price=a["p2"], observed_at=a["t2"])
    else:
        third = center(2,101,outer[3],100,110)
    return dict(recent=recent, tail=tail, centers=centers, third_center=third, rows=bars,
                strokes=strokes, fractals=[frac], first_anchors=anchors)


@pytest.mark.parametrize("sell", [False, True])
@pytest.mark.parametrize(("kind", "number"), [("one","1"),("two","2"),("three","3")])
def test_current_l0_and_internal_divergence(kind, number, sell):
    args = _setup(kind,sell)
    result = evaluate_l0_setup(**args)
    code = number + ("S" if sell else "B")
    assert result["recommendation"]["bsp_code"] == code
    assert result["recommendation"]["target_level"] == "L0"
    assert result["recommendation"]["confirmation_time"] == args["rows"][-1]["time"]
    if number == "1":
        assert result["anchors"][code]["source"] == "live_l0_first_trigger"
    if number == "2":
        assert evaluate_l0_setup(**dict(args, first_anchors={}))["recommendation"] is None
    assert evaluate_l0_setup(**dict(args, strokes=args["strokes"][-1:]))["recommendation"] is None
    args["fractals"][0]["confirmed"] = False
    assert evaluate_l0_setup(**args)["recommendation"] is None


@pytest.mark.parametrize("sell", [False, True])
def test_consolidation_and_touch_never_recommended(sell):
    # Pens are the available lower-level approximation. One pen center is
    # not an extra veto when the L0 trend and endpoint are already valid.
    accepted = evaluate_l0_setup(**_setup("one", sell, single=True))
    assert accepted["recommendation"]["bsp_code"] == ("1S" if sell else "1B")
    touched = _setup("one", sell, single=True)
    center = touched["centers"][-1]
    field = "low" if sell else "high"
    touched["strokes"][1][field] = center["zg" if sell else "zd"]
    rejected = evaluate_l0_setup(**touched)
    assert rejected["recommendation"] is None
    assert rejected["diagnostic"]["reason_code"] == "FIRST_CENTER_RETEST_WAIT"
    assert evaluate_l0_setup(**_setup("range",sell))["recommendation"] is None
    assert evaluate_l0_setup(**_setup("touch",sell))["recommendation"] is None


@pytest.mark.parametrize("sell", [False, True])
def test_old_endpoint_fractal_is_not_first_published_late(sell):
    args = _setup("one", sell)
    args["fractals"][0]["formed_at_time"] = args["rows"][-3]["time"]
    result = evaluate_l0_setup(**args)
    assert result["recommendation"] is None
    assert result["diagnostic"]["reason_code"] == "ENDPOINT_TRIGGER_WAIT"


@pytest.mark.parametrize("sell", [False, True])
@pytest.mark.parametrize(("kind", "expected"), [("one", "1"), ("three", "3"), ("touch", None), ("range", None)])
def test_native_roles_and_tdx_close_time(kind, expected, sell):
    data = _setup(kind, sell)
    bars = data["rows"]
    segments = [dict(r, idx=i) for i, r in enumerate([*data["recent"], data["tail"]])]
    timestamp = datetime.fromisoformat(bars[-1]["time"])
    last = len(bars) - 1
    frac = dict(data["fractals"][0], formed_at_time=str(timestamp + timedelta(minutes=5)),
                formed_at_bar_idx=last, right={"raw_end_bar_idx": last})
    native = dict(as_of_bar_time=str(timestamp), segments=[
        dict(segments[-1], constituent_stroke_indices=list(range(len(data["strokes"]))))],
        strokes=data["strokes"], fractals=[frac])
    result = stock._evaluate_native(symbol="sh.600000", rows=bars,
        native_payload=dict(segments=segments, terminal_source=native), anchors={})
    if expected is None:
        assert result["recommendation"] is None and not result["anchors"]
    else:
        assert result["recommendation"]["bsp_code"] == expected + ("S" if sell else "B")
        assert result["recommendation"]["fractal_time"] == str(timestamp)
    frac["formed_at_bar_idx"] = last + 1
    assert stock._closed_fractals(native, bars, data["tail"]) == []


def test_offline_cache_miss_and_clock(tmp_path, monkeypatch):
    from a_share_scanner import current_scan as scan

    monkeypatch.setattr(scan, "load_or_fetch_symbol_klines", lambda **kw: pytest.fail("offline fetch"))
    before = datetime(2026, 12, 11, 12, 20)
    report = scan.run_current_scan(repo_root=stock.ROOT, symbols=["600000"], now=before, offline=True,
                                   cache_root=tmp_path / "empty", output_dir=tmp_path / "out")
    assert report["expected_bar_time"] == "2026-12-11 11:30:00"
    assert report["failure_count"] == 1
    assert report["results"][0]["error"] == "offline_cache_miss"
    assert report["recommendations"] == []


def test_holding_rechecked_before_each_symbol_and_at_output(tmp_path, monkeypatch):
    from a_share_scanner import current_scan as scan

    holdings = tmp_path / "positions.json"
    _ledger(holdings)
    now = datetime(2026,12,11,15,5)
    stamp = "2026-12-11 15:00:00"
    rows = [{"time": str(now-timedelta(minutes=5*i))} for i in range(800,0,-1)]
    monkeypatch.setattr(scan, "load_cached_klines", lambda *a, **kw: rows)
    observed = []

    def decide(*, symbol, ledger, **kwargs):
        observed.append(ledger["positions"][0]["sellable_quantity"])
        _ledger(holdings, sellable_quantity=0)
        signal = {"side": "sell", "bsp_code": "1S", "holding_exit_only": True} if len(observed)==1 else None
        return dict(status="TRIGGERED" if signal else "NO_CURRENT_SIGNAL", as_of_time=stamp,
                    symbol=symbol, recommendation=signal, state={"anchors": {}})

    monkeypatch.setattr(stock, "analyze_current_l0", decide)
    report = scan.run_current_scan(repo_root=stock.ROOT, symbols=["600000","600004"], now=now,
                                   offline=True, positions_path=holdings, output_dir=tmp_path / "out")
    assert observed == [100,0] and not report["recommendations"]
    assert report["results"][0]["status"] == "HOLDING_CHANGED"
    assert all(x["recommendation"] is None and "state" not in x for x in report["results"])


def test_stale_intraday_pick_never_published(tmp_path, monkeypatch):
    from a_share_scanner import current_scan as scan

    now = datetime(2026,12,11,14,56)
    rows = [{"time": str(now-timedelta(minutes=i*5+1))} for i in range(799,-1,-1)]
    monkeypatch.setattr(scan, "load_cached_klines", lambda *a, **kw: rows)
    monkeypatch.setattr(stock, "analyze_current_l0", lambda **kw: dict(status="TRIGGERED",
        as_of_time=rows[-1]["time"], symbol=kw["symbol"], state={"anchors": {}},
        recommendation={"side": "buy", "bsp_code": "1B"}))
    report = scan.run_current_scan(repo_root=stock.ROOT, symbols=["600000"], now=now,
        final_now=now+timedelta(minutes=5), offline=True, output_dir=tmp_path / "out")
    assert report["earlier_bar_count"] == 1 and report["recommendations"] == []


def test_touch_only_center_is_a_wait_not_a_scan_failure(monkeypatch):
    # The three members intersect at a single price.
    members = [2, 3, 4]
    rows = {i: dict(t1=str(i), t2=str(i + 1)) for i in members}
    monkeypatch.setattr(stock, "_pending_centers_from_selected_roles", lambda **k: [
        dict(start_seg_idx=2, end_seg_idx=4, segment_indices=members, zd=10, zg=10, dd=9, gg=11)
    ])
    assert stock._current_centers({"direction": "up", "final_unit_id": 1}, members, rows) == (None, None)
