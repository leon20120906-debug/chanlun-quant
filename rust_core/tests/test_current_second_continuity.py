"""Cross-close acceptance. Only market input and the native segment feed are doubles."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from a_share import current_intraday as live
from a_share_scanner import current_l0 as stock, current_scan as scan, current_second
from test_a_share_current_l0 import _setup


def _prefixes(sell, *, breakout=False):
    setup = _setup("one", sell)
    rows = setup["rows"]
    legs = setup["recent"] + [setup["tail"]]

    def price(x):
        return round(220-x if sell else x, 6)

    def snapshot(pens, turn=False):
        segments = [dict(r, idx=i) for i, r in enumerate(legs)]
        segments[-1]["constituent_stroke_indices"] = list(range(len(pens)))
        last = len(rows)-1
        tail = segments[-1]
        fx = dict(type="top" if sell else "bottom", confirmed=True, formed_at_bar_idx=last,
                  formed_at_time=rows[-1]["time"], right={"raw_end_bar_idx": last},
                  left={"time_begin": rows[-3]["time"]},
                  middle=dict(time_begin=tail["t2"], time_end=tail["t2"], low=tail["p2"], high=tail["p2"]))
        terminal = dict(as_of_bar_time=rows[-1]["time"], segments=segments,
                        strokes=pens, fractals=[fx] if turn else [])
        return list(rows), dict(segments=segments, bar_count=len(rows), terminal_source=terminal)

    def bar(x):
        time = str(datetime.fromisoformat(rows[-1]["time"])+timedelta(minutes=5))
        rows.append(dict(time=time, low=price(x), high=price(x), close=price(x), open=price(x)))
        return time

    def extend(i, start, a, b, count, sure):
        for j in range(1, count+1):
            end = bar(a+(b-a)*j/count)
        return dict(idx=i, t1=start, t2=end, p1=price(a), p2=price(b), is_sure=sure,
                    direction="up" if price(b)>price(a) else "down",
                    low=min(price(a), price(b)), high=max(price(a), price(b)))

    yield snapshot(setup["strokes"], True)
    legs[-1]["is_sure"] = True
    move = extend(10, legs[-1]["t2"], 108.2, 151.15 if breakout else 111.15, 190, False)
    legs.append(move)
    yield snapshot([])
    move["is_sure"] = True
    path = [111.15, 109.15, 109.9, 109.025, 109.775, 108.7]
    if breakout:
        path = [151.15, 139.15, 143.65, 138.4, 142.9, 136.45]
    pens = [extend(i, rows[-1]["time"], a, b, count, i<4)
            for i, (a, b, count) in enumerate(zip(path, path[1:], (32,22,22,22,13)))]
    legs.append(dict(pens[-1], idx=11, t1=move["t2"], p1=price(path[0]),
                     low=min(price(path[0]), price(path[-1])), high=max(price(path[0]), price(path[-1]))))
    yield snapshot(pens)
    bar(139.3 if breakout else 109.175)
    yield snapshot(pens, True)
    bar(109.25)
    rows[-1]["high" if sell else "low"] = price(108.2)
    yield snapshot(pens)


def _ledger(path, position_id="same"):
    path.write_text(json.dumps(dict(schema_version="a_share_position_ledger_v1",
        as_of="2026-11-30 15:00:00", valid_until="2026-12-10 15:00:00",
        positions=[dict(position_id=position_id, symbol="sh.600000", quantity=7,
                        sellable_quantity=7, opened_at="2026-11-27 15:00:00")])))


def _tick(tmp_path, monkeypatch, data, ledger):
    rows, native = data
    stamp = datetime.fromisoformat(rows[-1]["time"])
    monkeypatch.setattr(live, "_clock", lambda: stamp)
    monkeypatch.setattr(live, "_market_rows", lambda *args: rows)
    monkeypatch.setattr(stock, "run_rust_l0", lambda *args, **kw: native)
    return live._observe((tmp_path, "sh.600000", stamp, ledger))


@pytest.mark.parametrize("sell", [False, True])
def test_real_decision_continues_through_first_return_and_touch(tmp_path, monkeypatch, sell):
    ledger = tmp_path/"held.json" if sell else None
    if sell:
        _ledger(ledger)
    stages = []
    symbol = "sh.600000"
    prior = None
    for data in _prefixes(sell):
        _, status, _, snapshot = _tick(tmp_path, monkeypatch, data, ledger)
        assert status in ("confirmed", "checked")
        tracked, = snapshot["second_tracks"]
        assert tracked["code"] == ("2S" if sell else "2B")
        stages.append(tracked["stage"])
        assert bool(live._tracked(tmp_path, {symbol})) == tracked["active"]
        path = live._state_path(tmp_path, symbol, "1S" if sell else "1B")
        prior = prior or scan._read_state(path)
    assert stages == ["WAIT_DEPARTURE", "DEPARTURE", "FIRST_RETURN", "CONFIRMED", "INVALIDATED"]
    assert not scan._read_state(path)["anchors"]
    assert not scan._with_intraday_first(prior, path, symbol, data[0], "1S" if sell else "1B")["anchors"]
    assert not _tick(tmp_path, monkeypatch, data, ledger)[-1]


@pytest.mark.parametrize("sell", [False, True])
def test_original_center_breakout_and_touch_retains_only_second(tmp_path, monkeypatch, sell):
    ledger = tmp_path/"held.json" if sell else None
    if sell:
        _ledger(ledger)
    first, move, forming, turn, _ = list(_prefixes(sell, breakout=True))
    for data in (first, move, forming, turn):
        snapshot = _tick(tmp_path, monkeypatch, data, ledger)[-1]
    assert snapshot["second_tracks"][0]["stage"] == "CONFIRMED"
    code = "1S" if sell else "1B"
    anchors = scan._read_state(live._state_path(tmp_path, "sh.600000", code))["anchors"]
    rows, native = turn
    pick = stock._evaluate_native(symbol="sh.600000", rows=rows, native_payload=native,
                                  anchors=anchors)["recommendation"]
    assert pick["bsp_code"] == ("2S+3S" if sell else "2B+3B")
    assert pick["invalidation_price"] == (102 if sell else 118)
    # Keep the same price and endpoint, but let one wick touch the original B.
    rows[-1]["high" if sell else "low"] = pick["invalidation_price"]
    result = stock._evaluate_native(symbol="sh.600000", rows=rows, native_payload=native, anchors=anchors)
    assert result["recommendation"]["bsp_code"] == ("2S" if sell else "2B")


@pytest.mark.parametrize("sell", [False, True])
def test_unsettled_parent_l0_exposes_revocable_sublevel_candidate(sell, monkeypatch):
    rows, native = next(_prefixes(sell))
    first = stock._evaluate_native(
        symbol="sh.600000", rows=rows, native_payload=native, anchors={})
    anchors = first["anchors"]
    p = lambda value: 220-value if sell else value
    segments = [dict(row) for row in native["segments"]]
    segments[-1]["is_sure"] = True
    start = segments[-1]["t2"]
    clock = [datetime.fromisoformat(rows[-1]["time"])]

    def bar(value):
        clock[0] += timedelta(minutes=5)
        price = p(value)
        rows.append(dict(time=str(clock[0]), open=price, high=price, low=price, close=price))
        return str(clock[0])

    values = [108.2,116.2,112.2,118.2,113.2,120.2,114.2,118.2,112.2,116.2,111.2]
    times = [start]
    for value in values[1:]:
        times.append(bar(value))
    formed = bar(112.2)

    def stroke(idx, t1, t2, left, right, sure):
        a, b = p(left), p(right)
        return dict(idx=idx, t1=t1, t2=t2, p1=a, p2=b, low=min(a,b), high=max(a,b),
                    direction="up" if b>a else "down", is_sure=sure)

    strokes = [
        stroke(i, times[i], times[i+1], left, right, i < len(values)-2)
        for i, (left, right) in enumerate(zip(values, values[1:]))
    ]
    departure = stroke(len(segments), start, times[5], values[0], values[5], False)
    departure["constituent_stroke_indices"] = list(range(5))
    returned = stroke(len(segments)+1, times[5], times[-1], values[5], values[-1], False)
    returned["constituent_stroke_indices"] = list(range(5, 10))
    segments.extend([departure, returned])
    key = "high" if sell else "low"
    fractal = dict(
        type="top" if sell else "bottom", confirmed=True,
        formed_at_bar_idx=len(rows)-1, formed_at_time=formed,
        right={"raw_end_bar_idx": len(rows)-1}, left={"time_begin": rows[-3]["time"]},
        middle={key:p(values[-1]), "low":p(values[-1]), "high":p(values[-1]),
                "time_begin":times[-1], "time_end":times[-1]},
    )
    terminal = dict(
        as_of_bar_time=rows[-1]["time"], segments=segments,
        strokes=strokes, fractals=[fractal],
    )
    sign = 1 if sell else -1
    macd = [
        dict(time=row["time"], close=row["close"], macd=sign*.2, dif=sign*.5, dea=sign*.4)
        for row in rows
    ]
    by_time = {row["time"]: row for row in macd}
    by_time[times[6]].update(macd=sign*5, dif=sign*2, dea=sign*2)
    by_time[times[10]].update(macd=sign*1, dif=sign*3, dea=sign*3)
    monkeypatch.setattr(
        current_second, "extract_tail_klines_and_macd",
        lambda *args, **kwargs: (list(rows), macd, 0),
    )
    result = stock._evaluate_native(
        symbol="sh.600000", rows=rows,
        native_payload=dict(segments=segments, bar_count=len(rows), terminal_source=terminal),
        anchors=anchors,
    )
    assert result["recommendation"] is None
    candidate = result["current_sublevel_candidate"]
    assert candidate["bsp_code"] == ("2S" if sell else "2B")
    assert candidate["price"] == p(values[-1])
    assert candidate["formal_bsp"] is False and candidate["revocable"] is True
    assert len(candidate["source_spans"]["departure_strokes"]) == 5
    assert len(candidate["source_spans"]["return_strokes"]) == 5
    assert result["_sublevel_second_status"]["stage"] == "SUBLEVEL_CANDIDATE"


def test_changed_holding_cannot_inherit_a_first_sell(tmp_path, monkeypatch):
    ledger = tmp_path/"held.json"
    _ledger(ledger)
    snapshots = _prefixes(True)
    assert _tick(tmp_path, monkeypatch, next(snapshots), ledger)[-1]["sell_enabled"]
    _ledger(ledger, "replacement")
    assert _tick(tmp_path, monkeypatch, next(snapshots), ledger)[-1] is None
    assert not live._tracked(tmp_path, {"sh.600000"})


def test_revocable_candidate_is_returned_to_the_same_close_watch(tmp_path, monkeypatch):
    data = next(_prefixes(False))
    rows, _ = data
    stamp = rows[-1]["time"]
    candidate = {
        "bsp_code": "3B", "side": "buy", "target_level": "L0",
        "price": 12.3, "invalidation_price": 11.8,
        "observed_at": stamp, "fractal_time": stamp,
        "formal_bsp": False, "revocable": True,
    }
    monkeypatch.setattr(live, "analyze_current_l0", lambda **kwargs: {
        "symbol": kwargs["symbol"], "as_of_time": stamp, "status": "CURRENT_SUBLEVEL_CANDIDATE",
        "sell_enabled": False, "recommendation": None,
        "current_sublevel_candidate": candidate,
        "state": {"symbol": kwargs["symbol"], "revision": stock.REVISION,
                  "as_of_time": stamp, "anchors": {}},
    })
    symbol, status, _, snapshot = _tick(tmp_path, monkeypatch, data, None)
    assert symbol == "sh.600000" and status == "checked"
    assert snapshot["current_sublevel_candidate"] == candidate
    assert snapshot["as_of_time"] == stamp


def test_independent_queue_gets_each_close_including_1500(tmp_path, monkeypatch):
    day = datetime(2026, 12, 14).date()
    times = live._schedule(day)[-4:]
    monkeypatch.setattr(live, "_schedule", lambda day: times)
    clock = [times[0]]
    monkeypatch.setattr(live, "_clock", lambda: clock[0])
    monkeypatch.setattr(live.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0]+timedelta(seconds=seconds)))
    stocks = ["sh.600001", "sh.600002", "sh.600003"]
    monkeypatch.setattr(live, "load_universe_csv", lambda _: [SimpleNamespace(symbol=s) for s in stocks])
    batches = []
    class Pool:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def map(self, func, jobs):
            items = list(jobs)
            batches.append([s for _,s,_,_ in items])
            for _, s, cutoff, _ in items:
                track = None
                if s == stocks[0]:
                    track = dict(symbol=s, as_of_time=str(cutoff), sell_enabled=False,
                                 second_tracks=[dict(code="2B", active=True, stage="DEPARTURE")])
                yield s, "checked", None, track
    monkeypatch.setattr(live, "ProcessPoolExecutor", lambda **kw: Pool())
    assert live._session(tmp_path, day, live.TradingCalendar(live.CODE/live.CALENDAR), lambda *a, **k: None)
    assert batches == [[stocks[0]], stocks[:2], [stocks[0], stocks[2]], [stocks[0]]]
    assert (tmp_path/live.INTRADAY/str(day)/"second_watch.html").is_file()
