"""Broker-owned M1 feed and current-only monitor lifecycle."""
from __future__ import annotations

import json
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from mt5_sync_support.minute_feed import POLL_BATCH_SIZE, MinuteFeedPublisher, packet_path, validate_packet
from mt5_sync_support.minute_monitor import process_packet
from mt5_sync_support import local_marker_notifications
from mt5_sync_support.closed_bars import kline_close_time


class FakeMt5:
    TIMEFRAME_M1 = 1

    def __init__(self, rows):
        self.rows = rows

    def symbol_select(self, symbol, selected):
        return symbol == "EURUSD" and selected is True

    def copy_rates_from_pos(self, symbol, timeframe, start, count):
        assert (symbol, timeframe, start) == ("EURUSD", 1, 0)
        return self.rows[-count:]

    def symbol_info_tick(self, symbol):
        stamp = int(self.rows[-1]["time"]) + 30
        return SimpleNamespace(time=stamp, time_msc=stamp * 1000)


def bars(count, start=1764547200):
    return [
        {"time": start + i * 60, "open": 100 + i / 10000,
         "high": 101 + i / 10000, "low": 99 + i / 10000,
         "close": 100.5 + i / 10000, "tick_volume": 7 + i}
        for i in range(count)
    ]


def retime(packet, value):
    from mt5_sync_support.minute_feed import _json_bytes
    import hashlib
    packet["published_utc"] = int(value)
    public = {key: item for key, item in packet.items() if key != "packet_revision"}
    packet["packet_revision"] = "sha256:" + hashlib.sha256(_json_bytes(public)).hexdigest()
    return packet


def test_broker_feed_has_closed_prefix_and_open_bar_proof(tmp_path):
    np = pytest.importorskip("numpy")
    assert POLL_BATCH_SIZE == 6
    raw = bars(9002)
    for row in raw:
        row.update({key: np.float64(row[key]) for key in ("open", "high", "low", "close")})
        row["time"] = np.int64(row["time"])
    mt5 = FakeMt5(raw)
    publisher = MinuteFeedPublisher(
        tmp_path, ["EURUSD"], generation=4, session_id="cycle-4", poll_seconds=0.2
    )
    assert publisher.poll(mt5, now=1.0) == {"EURUSD": "published"}
    packet = json.loads(packet_path(tmp_path, "EURUSD").read_text(encoding="utf-8"))
    rows = validate_packet(packet, symbol="EURUSD", minimum_rows=9000)
    assert len(rows) == 9001
    assert rows[-1]["time"] < packet["proof_open"]
    assert packet["generation"] == 4 and packet["session_id"] == "cycle-4"
    assert publisher.poll(mt5, now=1.1) == {}
    first_published = packet["published_utc"]
    assert publisher.poll(mt5, now=6.1) == {"EURUSD": "unchanged"}
    unchanged = json.loads(packet_path(tmp_path, "EURUSD").read_text(encoding="utf-8"))
    assert unchanged["published_utc"] == first_published

    # A broker replacement in the same scheduler session restores the large
    # prefix before applying its short live tail.
    replacement = MinuteFeedPublisher(
        tmp_path, ["EURUSD"], generation=5, session_id="cycle-4", poll_seconds=0.2
    )
    replacement.poll(FakeMt5(raw[-258:]), now=1.0)
    restored = json.loads(packet_path(tmp_path, "EURUSD").read_text(encoding="utf-8"))
    assert restored["closed_count"] == 9001


def test_monitor_baselines_then_alerts_only_new_current_close(tmp_path):
    feed = tmp_path / "feed"
    state = tmp_path / "state"
    publisher = MinuteFeedPublisher(feed, ["EURUSD"], generation=1, session_id="cycle")
    mt5 = FakeMt5(bars(9002))
    publisher.poll(mt5, now=1.0)
    packet1 = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    calls = []

    stage = ["warning"]

    def evaluate_minute(**kwargs):
        calls.append(kwargs["rows"][-1]["time"])
        close = str(kline_close_time(kwargs["rows"][-1], base_level="1M"))
        count = int((kwargs["prior"] or {}).get("count", 0)) + 1
        return {
            "state": {"count": count}, "status": "ok",
            "alerts": [{
                "code": "2B", "side": "buy", "stage": stage[0],
                "price": kwargs["rows"][-1]["close"], "time": close, "fractal_time": close,
                "message": "current 2B", "identity": "EURUSD|2B|" + stage[0],
            }],
        }

    evaluate_minute.RULES_REVISION = "test-v1"
    notices = []
    baseline = process_packet(
        packet=packet1, symbol="EURUSD", state_root=state,
        output_root=tmp_path / "output", work_root=tmp_path / "work",
        rust_bin=tmp_path / "seg_runner.exe", evaluator=evaluate_minute,
        notifier=lambda title, body: notices.append((title, body)) or True,
        notifications_enabled=True, now=lambda: packet1["published_utc"],
    )
    assert baseline["status"] == "baselined_silently" and not notices

    mt5.rows = bars(9003)
    publisher.poll(mt5, now=7.0)
    packet2 = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    retime(packet2, packet1["published_utc"] + 60)
    current = process_packet(
        packet=packet2, symbol="EURUSD", state_root=state,
        output_root=tmp_path / "output", work_root=tmp_path / "work",
        rust_bin=tmp_path / "seg_runner.exe", evaluator=evaluate_minute,
        notifier=lambda title, body: notices.append((title, body)) or True,
        notifications_enabled=True, now=lambda: packet2["published_utc"],
    )
    assert current["new_close_count"] == 1 and current["alert_count"] == 1
    assert current["alerts"][0]["delivery"] == "current"
    assert notices == [("EURUSD 2B 当下候选", "current 2B")]
    again = process_packet(
        packet=packet2, symbol="EURUSD", state_root=state,
        output_root=tmp_path / "output", work_root=tmp_path / "work",
        rust_bin=tmp_path / "seg_runner.exe", evaluator=evaluate_minute,
        notifier=lambda *_: False, notifications_enabled=True,
        now=lambda: packet2["published_utc"],
    )
    assert again["status"] == "unchanged"
    stage[0] = "formal"
    mt5.rows = bars(9004)
    publisher.poll(mt5, now=13.0)
    packet3 = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    retime(packet3, packet2["published_utc"] + 60)
    formal = process_packet(
        packet=packet3, symbol="EURUSD", state_root=state,
        output_root=tmp_path / "output", work_root=tmp_path / "work",
        rust_bin=tmp_path / "seg_runner.exe", evaluator=evaluate_minute,
        notifier=lambda title, body: notices.append((title, body)) or True,
        notifications_enabled=True, now=lambda: packet3["published_utc"],
    )
    assert formal["alerts"][0]["stage"] == "formal"
    assert formal["alerts"][0]["notified"] is True
    assert notices == [("EURUSD 2B 当下候选", "current 2B"), ("EURUSD 2B 正式出现", "current 2B")]


@pytest.mark.parametrize("side,code,deep_first", [("buy", "3B", False), ("sell", "3S", True)])
def test_fractal_close_formal_notice_once_across_both_senders(tmp_path, monkeypatch, side, code, deep_first):
    from chan_bsp import live_generator
    from mt5_sync_support import minute_signals

    symbol = "EURUSD"
    feed, state = tmp_path / "feed", tmp_path / "mt5_minute_signals"
    publisher = MinuteFeedPublisher(feed, [symbol], generation=1, session_id="test")
    mt5 = FakeMt5(bars(5))
    publisher.poll(mt5, now=1)
    initial = json.loads(packet_path(feed, symbol).read_text(encoding="utf-8"))
    mt5.rows = bars(6)
    publisher.poll(mt5, now=1.5)
    packet = json.loads(packet_path(feed, symbol).read_text(encoding="utf-8"))
    retime(packet, initial["published_utc"] + 60)
    close, middle = packet["proof_open"], packet["rows"][-2]["time"]
    price = 98.0 if side == "buy" else 102.0
    fx = dict(type="bottom" if side == "buy" else "top", confirmed=True, formed_at_time=close,
              middle=dict(time_begin=middle, time_end=middle, low=98., high=102.))
    def native(rows, *args):
        last = rows[-1]
        assert last["time"] < close
        return {"bar_count": len(rows), "terminal_source": {
            "as_of_bar_time": last["time"], "as_of_close_time": str(kline_close_time(last, base_level="1M")),
            "fractals": [fx] if last["time"] == packet["last_close"] else [],
        }, "segments": [{"p2": 100., "is_sure": True}, {"p2": 100., "is_sure": True},
                        {"t2": middle, "p2": price, "is_sure": False}]}
    monkeypatch.setattr(minute_signals, "run_rust_l0", native)
    monkeypatch.setattr(minute_signals, "build_official_sidepath_snapshot", lambda *a, **kw: {
        "manifest": {"status": "ok", "quality_gate": {"sidepath_production_ready": True}},
        "mt5_generation": {"revision": "sha256:" + "1" * 64},
    })
    primary = dict(bsp_type=code, side=side, stage="TRIGGERED", formal_trend_bsp=True, anchor_evidence={})
    steps = [dict(step=i, status="PASS", evidence={}) for i in range(1, 6)]
    steps[2]["evidence"] = {"divergence_confirmed": True}
    steps[4]["evidence"] = dict(endpoint_contract=dict(valid=True, price=price, time=middle),
                                endpoint_matched=True, matched_fractal=dict(formed_at_time=close, price=price))
    monkeypatch.setattr(live_generator, "generate_live_bsp_snapshot", lambda **kw: {
        "symbol": symbol, "base_level": "1M", "as_of_price": 100.,
        "dimension_2_bsp_expectation": {"primary": primary},
        "dimension_3_interval_nesting": {"steps": steps},
    })
    shown = []
    def notice(title, body):
        shown.append((title, body))
        return True
    def process(p):
        return process_packet(packet=p, symbol=symbol, state_root=state, output_root=tmp_path,
                              work_root=tmp_path / "work", rust_bin=tmp_path / "unused",
                              evaluator=minute_signals.evaluate_minute, notifications_enabled=True,
                              notifier=notice, now=lambda: p["published_utc"])
    assert process(initial)["status"] == "baselined_silently"
    deep_state = tmp_path / "mt5_local_marker_notification_state.json"
    deep_state.write_text(json.dumps({"schema": local_marker_notifications.STATE_SCHEMA,
                                      "initialized_scopes": ["EURUSD|1M"]}), encoding="utf-8")
    item = dict(scope="EURUSD|1M", symbol=symbol, base_level="1M", side=side, bsp_code=code,
                time=close, price=100., fractal_confirmation_time=close, event_price=price,
                stage="formal", identity="formal|deep")
    monkeypatch.setattr(local_marker_notifications, "collect_committed_display_alerts",
                        lambda manifest: ([item], [], {"EURUSD|1M"}))
    def commit():
        return local_marker_notifications.notify_committed_local_markers(
            manifest={}, state_path=deep_state, notifier=notice)
    if deep_first:
        assert commit()["notified"]
    alert, = process(packet)["alerts"]
    assert alert["stage"] == "formal" and alert["fractal_time"] == alert["time"] == close
    assert alert["notified"] is not deep_first
    if not deep_first:
        assert "正式出现" in shown[0][0]
        assert commit()["suppressed_formal_count"] == 1
    assert process(packet)["status"] == "unchanged" and len(shown) == 1

    # A lower-level turn has the same fractal but no L1 authority.
    primary.update(stage="DIVERGENCE_WARNING", formal_trend_bsp=False,
                   anchor_evidence={"current_return": True})
    prior = json.loads(next((state / "state").glob("*.json")).read_text(encoding="utf-8"))["prior"]
    baseline = minute_signals.evaluate_minute(symbol=symbol, rows=initial["rows"], prior={},
                    output_root=tmp_path, work_dir=tmp_path, rust_bin=tmp_path / "unused")
    candidate = minute_signals.evaluate_minute(symbol=symbol, rows=packet["rows"], prior=baseline["state"],
                    output_root=tmp_path, work_dir=tmp_path, rust_bin=tmp_path / "unused")
    assert candidate["alerts"][0]["stage"] == "warning"
    assert prior["last_noted_fractal"] == close

    # A delayed calculation must not re-label the previous close as current.
    primary.update(stage="TRIGGERED", formal_trend_bsp=True, anchor_evidence={})
    steps[4]["evidence"]["matched_fractal"]["formed_at_time"] = fx["formed_at_time"] = packet["last_close"]
    stale = minute_signals.evaluate_minute(symbol=symbol, rows=packet["rows"], prior=baseline["state"],
                    output_root=tmp_path, work_dir=tmp_path, rust_bin=tmp_path / "unused")
    assert stale["status"] == "not_current_formal" and not stale["alerts"]


def test_new_tick_waits_for_matching_open_bar_without_waiting_another_minute(tmp_path):
    publisher = MinuteFeedPublisher(tmp_path, ["EURUSD"], generation=1, session_id="roll")
    mt5 = FakeMt5(bars(5))
    assert publisher.poll(mt5, now=1)["EURUSD"] == "published"
    mt5.symbol_info_tick = lambda _: SimpleNamespace(time=bars(6)[-1]["time"])
    assert publisher.poll(mt5, now=1.25)["EURUSD"] == "awaiting_matching_quote"
    mt5.rows = bars(6)
    assert publisher.poll(mt5, now=1.5)["EURUSD"] == "published"
    packet = json.loads(packet_path(tmp_path, "EURUSD").read_text(encoding="utf-8"))
    assert len(packet["rows"]) == 5
    assert packet["proof_open"] == str(kline_close_time(packet["rows"][-1], base_level="1M"))


def test_revised_prefix_and_catchup_never_backfill_notifications(tmp_path):
    feed = tmp_path / "feed"
    state = tmp_path / "state"
    publisher = MinuteFeedPublisher(feed, ["EURUSD"], generation=1, session_id="cycle")
    mt5 = FakeMt5(bars(9002))
    publisher.poll(mt5, now=1.0)
    first = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    notices = []

    def evaluator(**kwargs):
        return {"state": {"last": kwargs["rows"][-1]["time"]}, "status": "ok", "alerts": []}

    evaluator.RULES_REVISION = "test-v1"
    common = dict(
        symbol="EURUSD", state_root=state, output_root=tmp_path / "output",
        work_root=tmp_path / "work", rust_bin=tmp_path / "seg_runner.exe",
        evaluator=evaluator, notifier=lambda *args: notices.append(args) or True,
        notifications_enabled=True,
    )
    process_packet(packet=first, now=lambda: first["published_utc"], **common)
    changed = json.loads(json.dumps(first))
    changed["rows"][-2]["close"] += 1
    from mt5_sync_support.minute_feed import _json_bytes
    import hashlib
    changed["rows_revision"] = "sha256:" + hashlib.sha256(_json_bytes(changed["rows"])).hexdigest()
    public = {k: v for k, v in changed.items() if k != "packet_revision"}
    changed["packet_revision"] = "sha256:" + hashlib.sha256(_json_bytes(public)).hexdigest()
    result = process_packet(packet=changed, now=lambda: changed["published_utc"], **common)
    assert result["status"] == "baselined_silently" and not notices


def test_new_scheduler_session_ignores_old_feed_then_baselines_once(tmp_path):
    feed = tmp_path / "feed"
    publisher = MinuteFeedPublisher(feed, ["EURUSD"], generation=1, session_id="old")
    publisher.poll(FakeMt5(bars(9002)), now=1.0)
    old = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    calls = []

    def evaluator(**kwargs):
        calls.append(len(kwargs["rows"]))
        return {"state": {"ready": True}, "status": "ok", "alerts": []}

    evaluator.RULES_REVISION = "session-test"
    common = dict(
        symbol="EURUSD", state_root=tmp_path / "state", output_root=tmp_path / "output",
        work_root=tmp_path / "work", rust_bin=tmp_path / "seg_runner.exe",
        evaluator=evaluator, notifier=lambda *_: pytest.fail("session baseline notified"),
        notifications_enabled=True, now=lambda: old["published_utc"],
    )
    ignored = process_packet(packet=old, expected_session_id="new", **common)
    assert ignored["status"] == "foreign_scheduler_session" and not calls
    current = dict(old, session_id="new")
    from mt5_sync_support.minute_feed import _json_bytes
    import hashlib
    public = {key: value for key, value in current.items() if key != "packet_revision"}
    current["packet_revision"] = "sha256:" + hashlib.sha256(_json_bytes(public)).hexdigest()
    baseline = process_packet(packet=current, expected_session_id="new", **common)
    assert baseline["status"] == "baselined_silently" and calls == [9001]


def _warning_evaluator(identity):
    def evaluator(**kwargs):
        last = kwargs["rows"][-1]
        return {"state": {"seen": last["time"]}, "status": "ok", "alerts": [{
            "code": "2B", "side": "buy", "stage": "warning", "price": last["low"],
            "time": last["time"], "message": "candidate", "identity": identity,
            "endpoint_time": last["time"], "fractal_time": last["time"],
        }]}
    evaluator.RULES_REVISION = "warning-test"
    return evaluator


def test_stale_tick_cannot_turn_a_late_packet_into_a_current_notice(tmp_path):
    feed, state = tmp_path / "feed", tmp_path / "state"
    publisher = MinuteFeedPublisher(feed, ["EURUSD"], generation=1, session_id="fresh")
    mt5 = FakeMt5(bars(9002))
    publisher.poll(mt5, now=1)
    first = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    evaluator = _warning_evaluator("stale")
    common = dict(symbol="EURUSD", state_root=state, output_root=tmp_path / "out",
                  work_root=tmp_path / "work", rust_bin=tmp_path / "seg_runner.exe",
                  evaluator=evaluator, notifications_enabled=True, expected_session_id="fresh")
    process_packet(packet=first, notifier=lambda *_: True, now=lambda: first["published_utc"], **common)
    mt5.rows = bars(9003)
    publisher.poll(mt5, now=7)
    second = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    retime(second, first["published_utc"] + 60)
    second["server_tick_utc"] = second["published_utc"] - 600
    retime(second, second["published_utc"])
    shown = []
    result = process_packet(packet=second, notifier=lambda *args: shown.append(args) or True,
                            now=lambda: second["published_utc"], **common)
    assert result["alerts"][0]["delivery"] == "silent_catchup"
    assert result["alerts"][0]["notified"] is False and not shown


def test_reserved_notice_is_never_retried_after_ambiguous_display(tmp_path):
    feed, state = tmp_path / "feed", tmp_path / "state"
    publisher = MinuteFeedPublisher(feed, ["EURUSD"], generation=1, session_id="reserve")
    mt5 = FakeMt5(bars(9002))
    publisher.poll(mt5, now=1)
    first = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    evaluator = _warning_evaluator("reserve")
    common = dict(symbol="EURUSD", state_root=state, output_root=tmp_path / "out",
                  work_root=tmp_path / "work", rust_bin=tmp_path / "seg_runner.exe",
                  evaluator=evaluator, notifications_enabled=True, expected_session_id="reserve")
    process_packet(packet=first, notifier=lambda *_: True, now=lambda: first["published_utc"], **common)
    mt5.rows = bars(9003)
    publisher.poll(mt5, now=7)
    second = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    retime(second, first["published_utc"] + 60)
    attempts = []
    def ambiguous(*args):
        attempts.append(args)
        raise TimeoutError("display result unknown")
    result = process_packet(packet=second, notifier=ambiguous,
                            now=lambda: second["published_utc"], **common)
    assert result["alerts"][0]["notified"] is False and len(attempts) == 1
    saved = json.loads(next((state / "state").glob("*.json")).read_text(encoding="utf-8"))
    assert saved["fast_delivery_records"]["reserve"]["status"] == "UNCERTAIN"
    again = process_packet(packet=second, notifier=ambiguous,
                           now=lambda: second["published_utc"], **common)
    assert again["status"] == "unchanged" and len(attempts) == 1


def test_two_hour_broker_clock_offset_uses_source_deltas_not_host_timezone(tmp_path):
    start = int(time.time()) + 7200 - 9002 * 60
    feed, state = tmp_path / "feed", tmp_path / "state"
    publisher = MinuteFeedPublisher(feed, ["EURUSD"], generation=1, session_id="offset")
    mt5 = FakeMt5(bars(9002, start=start))
    publisher.poll(mt5, now=1)
    first = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    evaluator = _warning_evaluator("offset")
    common = dict(symbol="EURUSD", state_root=state, output_root=tmp_path / "out",
                  work_root=tmp_path / "work", rust_bin=tmp_path / "seg_runner.exe",
                  evaluator=evaluator, notifications_enabled=True, expected_session_id="offset")
    process_packet(packet=first, notifier=lambda *_: True, now=lambda: first["published_utc"], **common)
    mt5.rows = bars(9003, start=start)
    publisher.poll(mt5, now=7)
    second = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    retime(second, first["published_utc"] + 60)
    shown = []
    result = process_packet(packet=second, notifier=lambda *args: shown.append(args) or True,
                            now=lambda: second["published_utc"], **common)
    assert result["alerts"][0]["notified"] is True and len(shown) == 1


def test_multiple_consecutive_new_closes_only_notify_latest_current_one(tmp_path):
    feed, state = tmp_path / "feed", tmp_path / "state"
    publisher = MinuteFeedPublisher(feed, ["EURUSD"], generation=1, session_id="multi")
    mt5 = FakeMt5(bars(9002))
    publisher.poll(mt5, now=1)
    first = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    def evaluator(**kwargs):
        last = kwargs["rows"][-1]
        return {"state": {"seen": last["time"]}, "status": "ok", "alerts": [{
            "code": "3B", "side": "buy", "stage": "warning", "price": last["low"],
            "time": last["time"], "message": "candidate", "identity": "multi|" + last["time"],
            "endpoint_time": last["time"], "fractal_time": last["time"],
        }]}
    evaluator.RULES_REVISION = "multi-test"
    common = dict(symbol="EURUSD", state_root=state, output_root=tmp_path / "out",
                  work_root=tmp_path / "work", rust_bin=tmp_path / "seg_runner.exe",
                  evaluator=evaluator, notifications_enabled=True, expected_session_id="multi")
    process_packet(packet=first, notifier=lambda *_: True, now=lambda: first["published_utc"], **common)
    mt5.rows = bars(9005)
    publisher.poll(mt5, now=7)
    second = json.loads(packet_path(feed, "EURUSD").read_text(encoding="utf-8"))
    retime(second, first["published_utc"] + 180)
    shown = []
    result = process_packet(packet=second, notifier=lambda *args: shown.append(args) or True,
                            now=lambda: second["published_utc"], **common)
    assert result["new_close_count"] == 3
    assert [row["delivery"] for row in result["alerts"]] == ["silent_catchup", "silent_catchup", "current"]
    assert len(shown) == 1


def test_launcher_starts_only_periodic_monitor_and_owns_shutdown():
    root = Path(__file__).resolve().parents[1]
    helper = (root / "scripts/start_mt5_runtime.ps1").read_text(encoding="utf-8-sig")
    assert "if ($RunMode -ne 'periodic') { return }" in helper
    assert "run_mt5_minute_monitor.py" in helper
    assert "Stop-MinuteMonitor" in helper
    assert "WaitForExit(5000)" in helper and "/PID $script:minuteMonitor.Id /T /F" in helper
    assert "minute_monitor=$minuteMonitorInfo" in helper
    config = json.loads((root / "config/mt5_sync.18.json").read_text(encoding="utf-8-sig"))
    assert config["minute_signals_enabled"] is True
    assert config["minute_signal_monitor_poll_seconds"] == 0.5
    assert config["minute_signal_monitor_max_workers"] == 3
    monitor = (root / "scripts/run_mt5_minute_monitor.py").read_text(encoding="utf-8-sig")
    assert "ProcessPoolExecutor(" in monitor
    assert "pool.submit(_worker_probe).result(timeout=10)" in monitor
    assert "_pid_alive(parent_pid)" in monitor
    assert "workers = min(3, max(1, int(max_workers)))" in monitor
    verifier = (root / "scripts/verify_mt5_runtime.py").read_text(encoding="utf-8-sig")
    assert '"minute_runtime_revision": minute_revision' in verifier
    assert "$preflight.minute_runtime_revision" in helper
    assert "if ($null -ne $script:minuteMonitor) { Stop-MinuteMonitor }" in helper
    assert "$info.EnvironmentVariables['MT5_MINUTE_SCHEDULER_SESSION']" in helper
    assert "--session-id', $minuteSchedulerSession" in helper


def test_feed_uses_authenticated_periodic_authority_even_for_run_once_child(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "minute_feed_periodic_test", root / "scripts/run_mt5_periodic_sync.py"
    )
    periodic = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(periodic)
    output = tmp_path / "output"
    token = "b" * 32
    log = periodic.ROOT.parent / "artifacts/mt5_sync/logs"
    environment = {
        "MT5_SYNC_PARENT_RUN_MODE": "periodic",
        "MT5_SYNC_LAUNCH_TOKEN": token,
        "MT5_SYNC_SCHEDULER_CYCLE": "7",
        "MT5_SYNC_READY_FILE": str(log / f".ready_{token}.json"),
        "MT5_SYNC_CYCLE_RESULT_FILE": str(log / f".cycle_{token}.json"),
        "CHAN_EXPECTED_ALGORITHM_REVISION": "sha256:" + "c" * 64,
        "CHAN_EXPECTED_RULE_VERSION": "test-rule",
    }
    symbols = list(json.loads((periodic.ROOT / "config/mt5_sync.18.json").read_text(encoding="utf-8"))["symbols"])
    context = periodic._local_marker_delivery_context(
        SimpleNamespace(run_once=True, symbols=symbols, base_levels=None,
                        skip_contract_validation=False),
        config_path=periodic.ROOT / "config/mt5_sync.18.json",
        configured_symbols=symbols, selected_symbols=symbols, selected_base_levels=["1M"],
        delivery_source=log / f".rule_src_{token}", environ=environment,
    )
    assert context == {"allowed": True, "source": "verified_scheduler_periodic"}
    assert periodic._minute_feed_root(
        enabled=True, delivery_context=context,
        output_dir=output,
    ) == output / "_minute_feed"
    assert periodic._minute_feed_root(
        enabled=True,
        delivery_context={"allowed": False, "source": "manual_run_once"},
        output_dir=output,
    ) is None
def test_deep_warning_dedupes_only_an_actually_shown_fast_warning(tmp_path, monkeypatch):
    deep_state = tmp_path / "mt5_local_marker_notification_state.json"
    deep_state.write_text(json.dumps({
        "schema": local_marker_notifications.STATE_SCHEMA,
        "initialized_scopes": ["EURUSD|1M"], "records": {}, "scan_log": [],
    }), encoding="utf-8")
    fast = tmp_path / "mt5_minute_signals/state/eur.json"
    fast.parent.mkdir(parents=True)
    fast.write_text(json.dumps({"fast_notified": [{
        "symbol": "EURUSD", "code": "2B", "side": "buy", "stage": "warning",
        "price": 1.075, "fractal_time": "2026-12-15 10:02:00",
    }]}), encoding="utf-8")
    common = {
        "scope": "EURUSD|1M", "symbol": "EURUSD", "base_level": "1M",
        "side": "buy", "bsp_code": "2B", "time": "2026-12-15 10:03:00",
        "price": 1.076, "event_time": "2026-12-15 10:02:00", "event_price": 1.075,
        "fractal_confirmation_time": "2026-12-15 10:02:00", "headline_cn": "current",
    }
    alerts = [
        dict(common, identity="warning|w", stage="warning", alert_token="w",
             fractal_confirmation_time=""),
        dict(common, identity="formal|f", stage="formal", alert_token="f"),
    ]
    monkeypatch.setattr(
        local_marker_notifications, "collect_committed_display_alerts",
        lambda manifest: (alerts, [], {"EURUSD|1M"}),
    )
    shown = []
    result = local_marker_notifications.notify_committed_local_markers(
        manifest={"results": []}, state_path=deep_state,
        notifier=lambda title, body: shown.append((title, body)) or True,
    )
    assert result["suppressed_fast_warning_count"] == 1
    assert result["new_count"] == 1 and shown
    assert "触发买 2B" in shown[0][1]


def test_real_monitor_process_pool_loads_packet_by_path_and_stops(tmp_path):
    root = Path(__file__).resolve().parents[1]
    feed = tmp_path / "feed"
    publisher = MinuteFeedPublisher(feed, ["EURUSD"], generation=1, session_id="d" * 32)
    publisher.poll(FakeMt5(bars(9002)), now=1.0)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"symbols": ["EURUSD"], "base_levels": ["1M"]}), encoding="utf-8")
    stop = tmp_path / "stop"
    state = tmp_path / "state"
    command = [
        sys.executable, "-B", str(root / "scripts/run_mt5_minute_monitor.py"),
        "--config", str(config), "--feed-root", str(feed),
        "--output-root", str(tmp_path / "output"), "--state-root", str(state),
        "--work-root", str(tmp_path / "work"),
        "--rust-bin", str(root / "target/release/seg_runner.exe"),
        "--delivery-source", str(root.parent / "delivery/src"),
        "--stop-file", str(stop), "--ready-file", str(tmp_path / "ready"),
        "--launch-token", "a" * 32,
        "--session-id", "d" * 32,
        "--poll-seconds", "0.1", "--max-workers", "3",
    ]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
           "MT5_MINUTE_PARENT_RUN_MODE": "periodic",
           "MT5_MINUTE_SCHEDULER_PID": str(os.getpid()),
           "MT5_MINUTE_LAUNCH_TOKEN": "a" * 32}
    process = subprocess.Popen(command, cwd=root.parent, env=env)
    try:
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and not list((state / "receipts").glob("*.json")):
            time.sleep(0.1)
        receipts = list((state / "receipts").glob("*.json"))
        assert receipts
        ready = json.loads((tmp_path / "ready").read_text(encoding="utf-8"))
        assert ready["worker_probe"]["pid"] and ready["worker_probe"]["rules_revision"]
        assert ready["parent_pid"] == os.getpid()
        stop.write_text("stop", encoding="utf-8")
        assert process.wait(timeout=8) == 0
        receipt = json.loads(receipts[0].read_text(encoding="utf-8"))
        assert receipt["status"] == "baselined_silently"
    finally:
        if process.poll() is None:
            stop.write_text("stop", encoding="utf-8")
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
