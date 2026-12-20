"""Offline protocol, recorded-notice projection and CLI tests; no MT5 terminal."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import run_nested_live as cli
import mt5_close_feed as source
import mt5_close_shadow as chart


BROKER = datetime(2026, 2, 2, 9)
UTC = datetime(2026, 2, 2, tzinfo=timezone.utc)
SYMBOL = "恒生.后缀"
FORECAST = "FORECAST_SHADOW_NOTICE"
TIMING = "LOCAL_TIMING_SHADOW_NOTICE"
REVISION = "LOCAL_TIMING_REVISION_SHADOW_NOTICE"


def stamp(i, seconds=0):
    return (BROKER + timedelta(minutes=i, seconds=seconds)).isoformat(sep=" ")


def packet(rows, *, symbol=SYMBOL, tick=None, exported=int(UTC.timestamp())):
    return {
        "schema": source.FEED_SCHEMA, "symbol": symbol, "base_level": "1M",
        "start": rows[0]["time"], "proof_open": rows[-1]["time"],
        "server_tick": tick or rows[-1]["time"], "exported_utc": exported, "rows": rows,
    }


def bar(i, *, low=105, high=113):
    return {"time": stamp(i), "open": 110, "high": high, "low": low, "close": 110, "volume": i + 1}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_feed_protocol_and_entire_verified_prefix(tmp_path):
    feed = source.Mt5CloseFeed(tmp_path, SYMBOL, normalize=cli.normalize_rows)
    feed.feed_path.parent.mkdir()
    assert feed.feed_path.name == "恒生_后缀_M1_feed.json"
    assert source.safe_file_token(" 指数'A/B\\C:D.X ") == "指数_A_B_C_D_X"
    for invalid in ("", "   ", "A\t", "A\x7f", "A|B", 'A"B', "A>B", "A?B", "A*B", "A" * 256):
        with pytest.raises(ValueError):
            source.safe_file_token(invalid)

    data = packet([bar(0), bar(1), {"time": stamp(2), "close": "not closed", "low": -999}])
    write_json(feed.feed_path, data)
    rows, clocks = feed.read()
    old = source.verified_feed_prefix(rows, clocks, None, cli.digest)
    assert rows[-1] == {"time": stamp(2)}
    assert (old["closed_count"], clocks["proof_open"]) == (2, stamp(2))

    for field, value, reason in [
        ("schema", "wrong", "schema_mismatch"),
        ("symbol", "恒生_后缀", "symbol_mismatch"),
        ("base_level", "M1", "level_mismatch"),
        ("start", stamp(1), "start_proof_or_export_invalid"),
        ("proof_open", stamp(3), "start_proof_or_export_invalid"),
        ("server_tick", "2026-02-02T09:02:00Z", "market_time_invalid"),
        ("exported_utc", True, "start_proof_or_export_invalid"),
    ]:
        write_json(feed.feed_path, {**data, field: value})
        with pytest.raises(ValueError, match=reason):
            feed.read()
    write_json(feed.feed_path, packet([bar(0), {"time": stamp(1, 3)}]))
    with pytest.raises(ValueError, match="aligned"):
        feed.read()
    write_json(feed.feed_path, packet([bar(0), {"time": stamp(1)}]))
    rolled_rows, rolled_clocks = feed.read()
    with pytest.raises(ValueError, match="rolled_back"):
        source.verified_feed_prefix(rolled_rows, rolled_clocks, old, cli.digest)
    write_json(feed.feed_path, packet([{**bar(0), "volume": 9000}, bar(1), bar(2), {"time": stamp(3)}]))
    changed_rows, changed_clocks = feed.read()
    with pytest.raises(ValueError, match="history_changed"):
        source.verified_feed_prefix(changed_rows, changed_clocks, old, cli.digest)
    write_json(feed.feed_path, packet([bar(0), bar(1), bar(2), {"time": stamp(3)}]))
    new_rows, new_clocks = feed.read()
    assert source.verified_feed_prefix(new_rows, new_clocks, old, cli.digest)["closed_count"] == 3


def test_channel_writer_rejects_foreign_links_and_second_writer(tmp_path):
    feed = source.Mt5CloseFeed(tmp_path / "Files", SYMBOL, normalize=cli.normalize_rows)
    feed.chart_path.parent.mkdir(parents=True)
    with feed.chart_writer(), pytest.raises(RuntimeError, match="already_has_a_writer"):
        with feed.chart_writer():
            pytest.fail("second writer acquired the chart")
    other = tmp_path / "unrelated.json"
    other.write_text("untouched", encoding="utf-8")
    os.link(other, feed.chart_path)
    with pytest.raises(ValueError, match="single_regular_file"):
        source.atomic_write_json(feed.chart_path, {"unsafe": True})
    assert other.read_text(encoding="utf-8") == "untouched"
    with pytest.raises(ValueError, match="isolated"):
        source.prepare_output(feed.chart_path.parent / "ledger", tmp_path / "shared", feed.files_root)


def test_delivery_requires_matching_market_proof_and_fresh_utc():
    utc = int(UTC.timestamp())
    receipt = {
        "receipt_kind": "single_append_observed", "market_close_time": stamp(1),
        "read_at_utc": UTC.isoformat(), "proof_bar_open_time": stamp(1),
        "mt5_close_feed": {"proof_open": stamp(1), "server_tick": stamp(1, 2), "exported_utc": utc - 2},
    }
    assert chart.delivery_kind(receipt, utc + 1) == "current"  # Broker time is nine hours ahead.
    assert chart.delivery_kind(receipt, utc + 1, recovered=True) == "recovered"
    for kind, expected in [
        ("initial_warmup", "warmup"), ("batch_backfill", "backfill"), ("restart_backfill", "restart"),
    ]:
        assert chart.delivery_kind({**receipt, "receipt_kind": kind}, utc + 1) == expected
    for change in [
        {"proof_open": stamp(2)}, {"server_tick": stamp(0)}, {"server_tick": stamp(100)},
        {"exported_utc": utc - 31}, {"exported_utc": utc + 1},
    ]:
        copy = {**receipt, "mt5_close_feed": {**receipt["mt5_close_feed"], **change}}
        assert chart.delivery_kind(copy, utc + 1) == "delayed"
    assert chart.delivery_kind(receipt, utc + 31) == "delayed"


def observed(code, oid="original", *, price=105, pivot=4):
    sign = 1 if code == "3B" else -1
    def mirror(value):
        return 100 + sign * (value - 100)

    center = (99, 100) if code == "3B" else (100, 101)
    return {
        "bsp_code": code, "side": "buy" if sign == 1 else "sell", "opportunity_id": oid,
        "current_extreme_time": stamp(pivot), "current_extreme_price": mirror(price),
        "structure_ok": True, "price_position_ok": True, "boundary": 100,
        "identity": {
            "zd": center[0], "zg": center[1], "return_origin": [stamp(2), mirror(115)],
            "core": [[stamp(i), stamp(i + 1), mirror(99), mirror(101)] for i in range(-4, -1)],
            "departure": [stamp(-1), stamp(2), mirror(99), mirror(115)],
        },
    }


def delivered(kind, observation, notice_id, **extra):
    return {"event": {
        "event_type": kind, "event_id": notice_id, "opportunity_id": observation["opportunity_id"],
        "bsp_code": observation["bsp_code"], "notification_key": "notified",
        "anchor": [observation["current_extreme_time"], observation["current_extreme_price"]], **extra,
    }, "local_delivery": {"recovered": False}}


def project(setups, i, code, *, lo=105, hi=113, observation=None, ready=True, records=()):
    candle = (bar(i, low=lo, high=hi) if code == "3B"
              else {**bar(i), "high": 200 - lo, "low": 200 - hi, "open": 90, "close": 90})
    frame = {
        "evidence": {"as_of_close_time": stamp(i + 1), "third_observations": [observation] if observation else []},
        "result": {"results": [{"opportunity_id": observation["opportunity_id"],
                                "forecast_ready": ready, "local_timing_ready": ready}] if observation else []},
    }
    return [marker for marker, _ in chart._project(setups, frame, candle, records, cli.digest)]


@pytest.mark.parametrize("code", ("3B", "3S"))
def test_timing_then_revision_then_hard_boundary_is_symmetric(code):
    setups, old = {}, observed(code)
    forecast = delivered(FORECAST, old, "forecast")
    timing = delivered(TIMING, old, "timing")
    assert [m["id"] for m in project(setups, 8, code, observation=old, records=[forecast, timing])] == [
        "forecast", "timing",
    ]
    # Equality at both the notified wick and departure origin is not a break.
    assert project(setups, 9, code, observation=old, hi=115) == []
    invalid, = project(setups, 10, code, observation=old, lo=104, ready=False)
    assert (invalid["kind"], invalid["parent_notice_id"], invalid["anchor_price"]) == (
        "timing_invalid", "timing", old["current_extreme_price"],
    )
    assert project(setups, 11, code, lo=104, observation=old, ready=False) == []

    new = observed(code, "verified-variant", price=103, pivot=10)
    correction = delivered(
        REVISION, new, "correction", opportunity_id="original", current_opportunity_id="verified-variant",
        original_notice_id="timing", original_notification_key="notified", replaces_event_id="timing",
        previous_anchor=timing["event"]["anchor"], previous_anchor_broken_at=stamp(11), revision_no=1,
    )
    replacement, = project(setups, 12, code, lo=103, observation=new, records=[correction])
    assert (replacement["kind"], replacement["parent_notice_id"]) == ("revision", "timing")
    assert project(setups, 13, code, lo=103, observation=new) == []
    # Touching the fixed boundary is structural and wins over a timing break.
    invalid, = project(setups, 14, code, lo=100)
    assert (invalid["kind"], invalid["parent_notice_id"]) == ("setup_invalid", "correction")
    assert project(setups, 15, code, lo=99, hi=116) == []


@pytest.mark.parametrize("code", ("3B", "3S"))
def test_only_notified_forecast_tracks_evidence_and_origin(code):
    setups, first = {}, observed(code)
    assert project(setups, 7, code, observation=first) == []
    project(setups, 8, code, observation=first, records=[delivered(FORECAST, first, "forecast")])
    pending, = project(setups, 9, code, hi=115)
    assert (pending["kind"], pending["parent_notice_id"]) == ("evidence_pending", "forecast")
    unrelated = observed(code, "unrelated")
    unrelated["identity"]["core"][0][2] += 1
    assert project(setups, 10, code, observation=unrelated) == []  # Still the same pending episode.
    assert next(iter(setups.values()))["pending"]
    alias = observed(code, "matched-fixed-identity")
    assert project(setups, 11, code, observation=alias) == []
    assert not next(iter(setups.values()))["pending"]
    soft, = project(setups, 12, code, observation={**alias, "price_position_ok": False})
    assert soft["kind"] == "evidence_pending" and soft["id"] != pending["id"]
    hard, = project(setups, 13, code, hi=116)
    assert (hard["kind"], hard["parent_notice_id"]) == ("setup_invalid", "forecast")


@pytest.mark.parametrize("code", ("3B", "3S"))
def test_same_close_verified_revision_replaces_instead_of_invalidating(code):
    setups, old = {}, observed(code)
    timing = delivered(TIMING, old, "timing")
    project(setups, 8, code, observation=old, records=[timing])
    new = observed(code, "variant", price=103, pivot=8)
    correction = delivered(
        REVISION, new, "correction", opportunity_id="original", current_opportunity_id="variant",
        original_notice_id="timing", original_notification_key="notified", replaces_event_id="timing",
        previous_anchor=timing["event"]["anchor"], previous_anchor_broken_at=stamp(10), revision_no=1,
    )
    unrelated = deepcopy(correction)
    unrelated["event"]["replaces_event_id"] = "wrong-head"
    with pytest.raises(ValueError, match="chain_head"):
        project(deepcopy(setups), 9, code, observation=new, lo=104, records=[unrelated])
    assert [m["kind"] for m in project(setups, 9, code, observation=new, lo=104, records=[correction])] == [
        "revision",
    ]


@pytest.fixture
def offline_cli(monkeypatch, tmp_path):
    from chan_bsp.online import predictive_observation_view as visible
    from chan_recursive_engine.signals import nested_bsp
    import nested_file_shadow_watch as watch
    import nested_predictive_replay as predictive

    files = tmp_path / "TerminalSim" / "MQL5" / "Files"
    feed = source.Mt5CloseFeed(files, SYMBOL, normalize=cli.normalize_rows)
    feed.feed_path.parent.mkdir(parents=True)
    output = tmp_path / "isolated-ledger"
    runner = tmp_path / "runner"
    runner.write_bytes(b"offline mocked Rust identity")
    calls = []
    rows = [bar(i, low=104 if i == 102 else 100 if i == 103 else 105) for i in range(108)]

    def prefixes(*, rows, warmup_count, replay_bars, **_):
        calls.append((warmup_count, replay_bars))
        assert len(rows) == warmup_count + replay_bars
        for n in range(warmup_count, len(rows) + 1):
            opened = rows[n - 1]["time"]
            cutoff = cli.kline_close_time(rows[n - 1], base_level="1M").isoformat(sep=" ")
            yield {"prefix_bar_count": n, "closed_bar_time": cutoff, "l0_revision": "test-l0",
                   "segments": [], "terminal_source": {
                       "schema_version": 1, "as_of_bar_time": opened, "as_of_close_time": cutoff,
                   }}

    def analysis(bundle, *, klines, observed_at, market_time, current_price, source_revision, mode, **_):
        nested_bsp._macd_capture.get().update(periods=(24, 52, 18), rows=nested_bsp.compute_macd_rows(klines))
        return {"symbol": bundle["symbol"], "observed_at": observed_at, "market_time": market_time,
                "current_price": current_price, "source_revision": source_revision, "mode": mode,
                "quality_blocked": False, "hypotheses": []}

    def view(*, closed_klines, market_cutoff, closed_bar_seq, source_revision, **_):
        most_recent = closed_klines[-1]
        obs = observed("3B", pivot=99)
        return {
            "as_of_close_time": market_cutoff, "source_revision": source_revision, "observations": [],
            "third_observations": [{
                **obs, "source_revision": source_revision, "closed_bar_seq": closed_bar_seq,
                "closed_bar_close_time": market_cutoff, "closed_bar_open_time": most_recent["time"],
                "period_seconds": 60, "close": most_recent["close"], "histogram": len(closed_klines) - 110,
                "price_position_ok": most_recent["low"] > obs["boundary"],
                "fractal_valid": True, "fractal": {"valid": True, "extreme_time": stamp(99),
                                                  "extreme_price": 105, "confirmed_at": stamp(100)},
            }],
        }

    monkeypatch.setattr(watch, "iter_l0_prefix_journal", prefixes)
    monkeypatch.setattr(watch, "sidepath_algorithm_revision", lambda: "test-rules")
    monkeypatch.setattr(cli, "sidepath_algorithm_revision", lambda: "test-rules")
    monkeypatch.setattr(cli, "build_bundle", lambda _, symbol: ({"symbol": symbol}, {"passed": True}))
    monkeypatch.setattr(cli, "analyze_nested_live", analysis)
    monkeypatch.setattr(cli, "now", UTC.isoformat)
    monkeypatch.setattr(predictive, "build_predictive_window_evidence", lambda **_: {"observations": []})
    monkeypatch.setattr(visible, "build_observation_view", view)

    def export(count):
        data = packet([*rows[:count], {"time": rows[count]["time"], "low": "never eligible"}])
        write_json(feed.feed_path, data)

    def run(*, cycles=1, out=output, symbol=SYMBOL, args=None):
        if args is None:
            args = ["--mt5-shadow-files", str(files), "--symbol", symbol]
        monkeypatch.setattr(sys, "argv", [
            "run_nested_live", *args, "--output", str(out), "--rust-bin", str(runner),
            "--warmup-bars", "100", "--watch", "--cycles", str(cycles), "--predictive-visible-shadow",
        ])
        cli.main()

    return run, export, feed, output, calls


def test_cli_queues_only_proven_closes_and_keeps_canonical_notices(offline_cli, monkeypatch, capsys):
    import nested_file_shadow_watch as watch

    run, export, feed, output, calls = offline_cli
    with pytest.raises(SystemExit):
        run(args=["--mt5-shadow-files", str(feed.files_root)])
    polls = iter((None, 99, 100, 101, 102))
    charts = []

    def poll(_):
        if feed.chart_path.is_file():
            charts.append(read_json(feed.chart_path))
        upcoming = next(polls)
        if upcoming is None:
            feed.feed_path.write_bytes(b'{"rows":[')
        else:
            export(upcoming)

    with monkeypatch.context() as patch:
        patch.setattr(watch.time, "sleep", poll)
        run(cycles=6)
    charts.append(read_json(feed.chart_path))
    assert calls == [(100, 0), (101, 0), (102, 0)]
    assert [c["market_cutoff"] for c in charts] == [stamp(i) for i in (100, 101, 102)]
    assert len({c["revision"] for c in charts}) == len(charts)
    assert charts[0]["markers"] == []
    assert all(c["schema"] == source.CHART_SCHEMA and c["symbol"] == SYMBOL
               and c["base_level"] == "1M" and c["status"] == "ok"
               and c["formal_bsp"] is False and c["execution_allowed"] is False for c in charts)
    markers = charts[-1]["markers"]
    assert [(m["kind"], m["delivery"]) for m in markers] == [("forecast", "current"), ("timing", "current")]
    assert all(set(m) == {"id", "kind", "code", "market_cutoff", "close", "anchor_time", "anchor_price",
                          "delivery", "read_utc", "written_utc", "parent_notice_id"} for m in markers)
    canonical = output / "predictive_visible_shadow" / "events"
    assert {p.stem for p in canonical.glob("*.json")} == {m["id"] for m in markers}
    for marker in markers:
        record = read_json(canonical / (marker["id"] + ".json"))
        assert record["event"]["event_id"] == marker["id"]
        assert record["event"]["market_cutoff"] == marker["market_cutoff"]
        assert record["event"]["anchor"] == [marker["anchor_time"], marker["anchor_price"]]
    logs = capsys.readouterr().out
    assert all(reason in logs for reason in ("input_file_missing", "input_json_not_ready", "mt5_close_warmup_waiting"))
    with pytest.raises(ValueError, match="binding_mismatch"):
        run(args=["--klines", str(feed.feed_path)])
    before = feed.chart_path.read_bytes()
    with pytest.raises(ValueError, match="symbol_mismatch"):
        run(out=output.with_name("collision"), symbol=SYMBOL.replace(".", "_"))
    with pytest.raises(ValueError, match="unowned_or_newer"):
        run(out=output.with_name("second-writer"))
    assert feed.chart_path.read_bytes() == before


def test_commit_interruption_and_missing_chart_do_not_reissue_invalidation(offline_cli, monkeypatch):
    run, export, feed, output, calls = offline_cli
    export(100)
    run()
    export(102)
    run()
    original = read_json(feed.chart_path)
    old_timing = original["markers"][-1]
    assert (old_timing["kind"], old_timing["delivery"]) == ("timing", "restart")
    export(103)
    writer = chart.atomic_write_json

    def interrupt(path, value, **kwargs):
        if path == feed.chart_path:
            raise OSError("offline chart writer interruption")
        return writer(path, value, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(chart, "atomic_write_json", interrupt)
        with pytest.raises(OSError, match="writer interruption"):
            run()
    assert read_json(feed.chart_path) == original
    stored = read_json(output / chart.PROJECTION_NAME)["markers"]
    broken = stored[-1]
    assert broken["kind"] == "timing_invalid" and broken["parent_notice_id"] == old_timing["id"]
    run()
    fixed = read_json(feed.chart_path)
    assert fixed["market_cutoff"] == stamp(103)
    assert fixed["markers"][-1] == {**broken, "delivery": "recovered"}
    seen = {"schema": source.SEEN_SCHEMA, "symbol": SYMBOL, "revision": fixed["revision"],
            "market_cutoff": fixed["market_cutoff"], "seen_utc": int(UTC.timestamp()),
            "chart_id": "123", "marker_count": len(fixed["markers"]), "last_marker_id": broken["id"]}
    write_json(feed.seen_path, seen)
    feed.chart_path.unlink()
    run()  # Same feed, no native replay; restore the existing event and revision.
    assert read_json(feed.chart_path) == fixed
    assert calls == [(100, 0), (101, 1), (103, 0)]
    assert [m["kind"] for m in read_json(output / chart.PROJECTION_NAME)["markers"]] == [
        "forecast", "timing", "timing_invalid",
    ]
    assert read_json(feed.seen_path) == seen  # Python never claims that a chart was displayed.
    export(104)
    run()
    latest = read_json(feed.chart_path)
    assert latest["markers"][-1]["kind"] == "setup_invalid"
    assert latest["markers"][-1]["parent_notice_id"] == old_timing["id"]
    future = {**latest, "market_cutoff": stamp(105), "revision": "newer-foreign-chart"}
    write_json(feed.chart_path, future)
    with pytest.raises(ValueError, match="unowned_or_newer"):
        run()
    assert read_json(feed.chart_path) == future
