"""Only a first seen live may supply an intraday anchor to the closing scan."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from a_share import current_daily as daily, current_intraday as live
from a_share_scanner import current_l0 as stock, current_scan as scan
from chan_bsp.live_generator.expectations import _evaluate_second_bsp_bounded_lookback
from chan_bsp.live_generator.l0 import evaluate_l0_setup
from test_a_share_current_l0 import _setup


def test_fresh_first_to_close_rechecks_comparison_bars_and_rejects_future(tmp_path):
    symbol = "sh.600000"
    setup = _setup("one")
    rows = setup["rows"]
    stamp = datetime.fromisoformat(rows[-1]["time"])
    result = evaluate_l0_setup(**setup)
    first = result.pop("anchors")["1B"]
    first["bars_sha256"] = stock._anchor_digest(first, rows)
    state = dict(symbol=symbol, revision=stock.REVISION, anchors={"1B": first})
    result.update(symbol=symbol, state=state, sell_enabled=False, as_of_time=str(stamp))
    assert live._capture(tmp_path, symbol, rows, result, stamp)
    assert not live._capture(tmp_path, symbol, rows, result, stamp)
    path = tmp_path / live.INTRADAY / "state/sh_600000.json"
    assert not scan._with_intraday_first({}, path, symbol, rows)
    later = rows + [dict(rows[-1], time=str(stamp+timedelta(minutes=m))) for m in (5, 10)]
    carried = scan._with_intraday_first({}, path, symbol, later)
    assert carried["anchors"]["1B"] == first
    previous = dict(setup["tail"], is_sure=True)
    rise = dict(idx=previous["idx"]+1, t1=previous["t2"], t2=later[-2]["time"],
                p1=previous["p2"], p2=119, direction="up", is_sure=True)
    ret = dict(idx=rise["idx"]+1, t1=rise["t2"], t2=later[-1]["time"],
               p1=119, p2=111, direction="down", is_sure=False)
    snapshot = {"l0": {"recent_confirmed_segments": [previous, rise], "active_tail": ret},
                "latest_time": later[-1]["time"]}
    candidate, = _evaluate_second_bsp_bounded_lookback(
        snapshot, first_anchors=carried["anchors"], level="l0")
    assert candidate["stage"] == "WATCH_ZONE" and candidate["bsp_type"] == "2B"
    comparison = next(r for r in later if r["time"] == first["proof_start"])
    assert comparison["time"] < first["leg_start"]
    comparison["close"] += 0.1
    assert not scan._with_intraday_first({}, path, symbol, later)


def test_no_stale_calls_no_daily_launch_before_close(tmp_path, monkeypatch):
    day = date(2026, 12, 11)
    ticks = live._schedule(day)
    assert len(ticks) == 48 and ticks[23].hour == 11 and ticks[24].hour == 13
    assert str(ticks[-1]) == "2026-12-11 15:00:00"
    monkeypatch.setattr(live, "_clock", lambda: ticks[1])
    monkeypatch.setattr(live, "_market_rows", lambda *args: pytest.fail("past snapshot"))
    assert live._observe((tmp_path, "sh.600000", ticks[0]))[1] == "expired"
    monkeypatch.setattr(daily, "_clock", lambda: ticks[0])
    monkeypatch.setattr(daily, "TradingCalendar", lambda path: live.TradingCalendar(live.CODE/live.CALENDAR))
    monkeypatch.setattr(daily, "build_bundle", lambda **kwargs: pytest.fail("must skip"))
    assert daily.launch(tmp_path) == 2
    monkeypatch.setattr(daily, "_clock", lambda: datetime(2026, 12, 13, 9, 20))
    assert daily.launch(tmp_path, intraday=True) == 0
    assert not list(tmp_path.iterdir())


def test_intraday_has_separate_receipt_and_never_reserves_daily(tmp_path, monkeypatch):
    from a_share import run_current_l0 as entry
    monkeypatch.setattr(entry, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "_clock", lambda: datetime(2026, 12, 14, 9, 20))
    monkeypatch.setattr(daily, "TradingCalendar", lambda path: live.TradingCalendar(live.CODE/live.CALENDAR))
    monkeypatch.setattr(daily, "build_bundle", lambda **kw: dict(
        bundle_id="example", manifest_path="manifest.json", bundle_root=str(tmp_path)))
    calls = []
    monkeypatch.setattr(daily, "_launch_via_wmi", lambda args, cwd: calls.append(args) or {"process_id": 3})
    monkeypatch.setattr(daily, "process_identity", lambda pid: dict(alive=True, identity_verified=True))
    for bad in (["--daily"], ["--offline"], ["--positions", "x"], ["--symbols", "600000"]):
        with pytest.raises(SystemExit):
            entry.main(["--intraday", *bad])
    assert entry.main(["--intraday"]) == entry.main(["--intraday"]) == 0
    assert len(calls) == 1 and calls[0][-2].endswith("current_intraday.py")
    assert not (tmp_path/live.DAILY/"2026-12-14").exists()
    assert daily._read(tmp_path/live.INTRADAY/"2026-12-14/request.json")["purpose"] == "intraday"


def test_priorities_are_ordered_and_ignore_stale_or_unranked_hints(tmp_path):
    close = "2026-12-11 15:00:00"
    def row(symbol, tier, **overrides):
        item = dict(symbol=symbol, status="NO_CURRENT_SIGNAL", as_of_time=close,
                    first_buy_watch={"tier": tier})
        return dict(item, **overrides)

    rows = [row("sh.600001", 3), row("sz.000001", 2), row("sz.000002", 1),
            row("sh.600002", 1, as_of_time="2026-12-11 14:55:00"),
            row("sh.600003", 1, status="TRIGGERED"), row("sh.600004", True),
            row("sh.600005", 1, diagnostic={"candidate_code": "1S"}),
            row("sh.600006", None, current_walk={"center_count": 3})]
    live.write_priority(tmp_path, dict(expected_bar_time=close, results=rows))
    hint = daily._read(tmp_path/live.INTRADAY/"priority.json")
    assert hint["symbols"] == ["sz.000002", "sz.000001", "sh.600001"]
    assert hint["tiers"]["3"] == ["sh.600001"]


def test_priority_and_rotation_only_on_new_current_bars(tmp_path, monkeypatch):
    day = date(2026,12,14)
    ticks = live._schedule(day)[:3]
    clock = [ticks[0]]
    monkeypatch.setattr(live, "_schedule", lambda day: ticks)
    monkeypatch.setattr(live, "_clock", lambda: clock[0])
    monkeypatch.setattr(live.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0]+timedelta(seconds=seconds)))
    names = ["sh.600001", "sh.600002", "sz.000001", "sz.000002"]
    monkeypatch.setattr(live, "load_universe_csv", lambda p: [SimpleNamespace(symbol=s) for s in names])
    live.write_priority(tmp_path, {"expected_bar_time": "2026-12-11 15:00:00",
                                   "results": [{"symbol": names[0], "status": "NO_CURRENT_SIGNAL",
                                                "as_of_time": "2026-12-11 15:00:00",
                                                "first_buy_watch": {"tier": 2}}]})
    batches = []

    class Pool:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def map(self, func, jobs):
            items = list(jobs)
            batches.append([x[1] for x in items])
            for _, s, stamp, _ in items:
                assert timedelta(0) <= clock[0]-stamp < timedelta(minutes=5)
                failed = s == names[1] and stamp == ticks[0]
                yield s, "failed_OSError" if failed else "checked", 1 if s == names[0] else None, None

    monkeypatch.setattr(live, "ProcessPoolExecutor", lambda **kwargs: Pool())
    reports = []
    assert live._session(tmp_path, day, live.TradingCalendar(live.CODE/live.CALENDAR),
                         lambda status, **fields: reports.append((status, fields)))
    assert batches == [[names[0], names[1]], [names[0], names[2], names[1]], [names[0], names[3]]]
    assert reports[0][1]["watch_tiers"]["2"] == [names[0]]
    assert reports[1][1]["watch_tiers"] == {"1": [names[0]], "2": [], "3": []}
    assert reports[-1] == ("COMPLETE", {"unobserved": 0})


def test_afternoon_uses_complete_minute_groups_and_keeps_the_morning_close(tmp_path, monkeypatch):
    from chan_recursive_engine.a_share.kline_cache import KlineBatch
    source = dict(provider="tdx", price_adjustment="unadjusted", volume_unit="shares", bar_time_semantics="end")
    symbol = "sh.600000"
    first = datetime(2026, 12, 15, 9, 35)
    cutoff = first.replace(hour=13, minute=5)
    def quote(t, value=10, volume=1):
        return dict(symbol=symbol, time=str(t), open=value, high=value+1, low=value-1, close=value,
                    volume=volume)
    calendar = live.TradingCalendar(live.CODE/live.CALENDAR)
    sessions = [first.date()-timedelta(days=i) for i in range(30,0,-1)]
    cached = KlineBatch([quote(t) for d in sessions if calendar.is_open(d) for t in live._schedule(d)][-800:], source)
    cached[-1] = quote(datetime(2026, 12, 14, 15), volume=5)
    times = [cached[-1]["time"]] + [str(t) for t in live._schedule(cutoff.date()) if t <= cutoff]
    minutes = KlineBatch([quote(datetime.fromisoformat(t)-timedelta(minutes=i), 10 if j==0 else 20-i)
                          for j, t in enumerate(times) for i in range(4,-1,-1)], source)
    monkeypatch.setattr(live, "load_cached_klines", lambda *args, **kw: cached)
    def fetch(**kw):
        assert kw["base_level"] == "1M"
        return minutes
    monkeypatch.setattr(live, "fetch_symbol_klines", fetch)
    bars = live._market_rows(tmp_path, symbol, cutoff)
    assert [r["time"] for r in bars[-len(times):]] == times
    assert bars[-2]["time"].endswith("11:30:00")
    assert bars[-1]["time"].endswith("13:05:00")
    assert [bars[-1][k] for k in ("open","high","low","close","volume")] == [16,21,15,20,5]
    assert bars.provenance["aggregated_from"] == "1M"
    # A missing minute must never be filled or silently re-labelled.
    minutes[-6]["time"] = "2026-12-15 13:00:00"
    with pytest.raises(ValueError, match="minute_grid"):
        live._minute_extension(symbol, datetime.fromisoformat(times[0]), cutoff, cached[-1])
