"""Offline tests of scheduler handoff. No terminal or real notification is used."""
import json
import os
from multiprocessing import Pipe
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
import time

import pytest

import mt5_sync_engine as engine
from mt5_sync_support import mt5_broker
from mt5_sync_support.minute_feed import packet_path, validate_packet
from mt5_sync_support.link_health import FILENAME as LINK_HEALTH_FILE, read_link_status


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_mt5_periodic_sync
    return run_mt5_periodic_sync


@pytest.mark.parametrize("keep", [False, True])
def test_only_periodic_feed_transfers_owner(monkeypatch, tmp_path, keep):
    owned, stopped = [], []

    class Supervisor:
        generation = restart_count = 0
        request_timeout_seconds = 120
        is_alive = True

        def __init__(self, **kwargs):
            self.root = kwargs["minute_feed_root"]

        def stop(self):
            stopped.append(self)

        def cleanup_stage_files(self, **kwargs):
            return {}

    monkeypatch.setattr(mt5_broker, "Mt5BrokerSupervisor", Supervisor)
    monkeypatch.setattr(engine, "_run_jobs_supervised", lambda *a, **k: [
        dict(symbol="EURUSD", base_level="1M", status="ok", bars=0)
    ])
    engine.run_cycle(symbols=["EURUSD"], base_levels=["1M"], output_dir=tmp_path / "out",
                     mt5_dir=tmp_path / "mt", rust_bin="unused", window_days=40, overlap_days=5,
                     fetch_chunk_days=14, max_depth=2, start_date="2025-01-01", end_date="",
                     max_workers=1, broker_enabled=True, minute_feed_root=tmp_path / "feed" if keep else None,
                     minute_feed_session_id="offline", retain_minute_broker=owned.append)
    assert (len(owned), len(stopped)) == ((1, 0) if keep else (0, 1))


def test_same_connection_publishes_new_closed_minute_during_wait(tmp_path, monkeypatch, runner):
    class Terminal:
        TIMEFRAME_M1 = 1
        opens = closes = 0
        size = 902

        connected = True

        def initialize(self, *args, **kwargs):
            self.opens += 1
            self.connected = True
            return True

        def shutdown(self):
            self.closes += 1
            self.connected = False

        def terminal_info(self):
            return SimpleNamespace(path=str(tmp_path), connected=self.connected)

        def account_info(self):
            return SimpleNamespace(login=7, server="offline")

        def symbol_select(self, *args):
            return True

        def symbol_info_tick(self, symbol):
            return SimpleNamespace(time=1764547200 + (self.size - 1) * 60 + 5)

        def copy_rates_from_pos(self, sym, timeframe, start, count):
            return [dict(time=1764547200 + i * 60, open=100, high=101, low=99,
                         close=100, tick_volume=10) for i in range(max(0, self.size-count), self.size)]

    terminal = Terminal()
    (tmp_path / "terminal64.exe").write_bytes(b"MZ")
    monkeypatch.setattr(mt5_broker, "_load_mt5", lambda: terminal)
    monkeypatch.setattr(mt5_broker, "_is_bound_terminal_running", lambda path: True)
    monkeypatch.setenv("MT5_SYNC_LAUNCH_TOKEN", "offline")
    result = tmp_path / "cycle.json"
    result.write_text("{}")
    lease = result.with_suffix(".feeding")
    feed = tmp_path / "feed"
    parent, child = Pipe()
    thread = Thread(target=mt5_broker._broker_process_entry,
                    args=(child, str(tmp_path), "", "", 1),
                    kwargs=dict(minute_feed_root=str(feed), minute_feed_symbols=["EURUSD"],
                                minute_feed_session_id="offline"), daemon=True)
    thread.start()
    pongs = []

    class Owner:
        generation = 1

        @property
        def is_alive(self):
            return thread.is_alive()

        def submit(self, req):
            parent.send(req)

        def poll_broker_messages(self):
            while parent.poll():
                message = parent.recv()
                if message["kind"] == "minute_pong":
                    pongs.append(message["generation"])
                yield message

    def wait_until(predicate):
        end = time.monotonic() + 6
        while not predicate():
            assert time.monotonic() < end, "minute feed stalled"
            time.sleep(0.03)

    packet = packet_path(feed, "EURUSD")
    def read():
        return json.loads(packet.read_bytes())

    hold = Thread(target=runner._hold_minute_feed, args=(Owner(), result, 3, 0), daemon=True)
    try:
        wait_until(packet.exists)
        previous = read()
        hold.start()
        wait_until(lambda: lease.is_file() and pongs)
        handoff = json.loads(lease.read_bytes())
        assert handoff == dict(launch_token="offline", cycle=3, runner_pid=os.getpid(), exit_code=0)
        terminal.connected = False
        parent.send({"op": "minute_ping"})
        wait_until(lambda: terminal.opens == 2 and terminal.connected)
        link = read_link_status(
            feed / LINK_HEALTH_FILE,
            session_id="offline",
            now=time.time(),
        )
        assert link["status"] == "connected"
        terminal.size += 1
        wait_until(lambda: read()["last_close"] == previous["proof_open"])
        current = read()
        assert len(validate_packet(current)) == 902
        assert current["last_close"] < current["proof_open"]
        assert terminal.opens == 2 and terminal.closes == 1
        assert current["session_id"] == previous["session_id"]
        lease.unlink()
        hold.join(2)
        assert not hold.is_alive()
    finally:
        parent.send({"op": "shutdown"})
        thread.join(3)
        parent.close()
    assert not thread.is_alive() and terminal.closes == 2


def test_disconnected_bound_terminal_exits_for_scheduler_without_busy_retry(tmp_path, monkeypatch):
    class Terminal:
        TIMEFRAME_M1 = 1

        def __init__(self):
            self.connected = True
            self.opens = 0
            self.closes = 0

        def initialize(self, *args, **kwargs):
            self.opens += 1
            return True

        def shutdown(self):
            self.closes += 1

        def terminal_info(self):
            return SimpleNamespace(path=str(tmp_path), connected=self.connected)

        def account_info(self):
            return SimpleNamespace(login=7, server="offline")

        def last_error(self):
            return (-6, "Terminal: Authorization failed")

    terminal = Terminal()
    (tmp_path / "terminal64.exe").write_bytes(b"MZ")
    monkeypatch.setattr(mt5_broker, "_load_mt5", lambda: terminal)
    monkeypatch.setattr(mt5_broker, "_is_bound_terminal_running", lambda path: False)
    feed = tmp_path / "feed"
    parent, child = Pipe()
    thread = Thread(
        target=mt5_broker._broker_process_entry,
        args=(child, str(tmp_path / "stage"), "", "", 1),
        kwargs=dict(
            minute_feed_root=str(feed),
            minute_feed_symbols=["EURUSD"],
            minute_feed_session_id="offline",
        ),
        daemon=True,
    )
    thread.start()
    while True:
        assert parent.poll(2)
        message = parent.recv()
        if message.get("kind") == "ready":
            assert message == {"kind": "ready", "generation": 1}
            break
    terminal.connected = False
    parent.send({"op": "minute_ping"})
    messages = []
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            if parent.poll(0.1):
                messages.append(parent.recv())
                if any(row.get("ready") is False for row in messages):
                    break
        except (EOFError, OSError):
            break
    thread.join(3)
    assert not thread.is_alive()
    assert terminal.opens == 1 and terminal.closes == 2
    link = read_link_status(
        feed / LINK_HEALTH_FILE,
        session_id="offline",
        now=time.time(),
    )
    assert link["status"] == "unavailable"
    failure = next(row for row in messages if row.get("ready") is False)
    assert failure["error_type"] == "Mt5BrokerConnectionUnavailable"
    assert "mt5_link_disconnected" in failure["error"]
    parent.close()


def _fetch_timeout_job(job):
    from datetime import datetime, timedelta
    if job["symbol"] == "NEXT":
        return {"symbol": "NEXT", "status": "ok"}
    start = datetime(2026, 1, 1)
    try:
        job["_fetch_client"].fetch_rows(job["symbol"], "1M", start,
                                        start + timedelta(minutes=1), timeout_seconds=0.08)
    except mt5_broker.Mt5BrokerTimeout as exc:
        return {"symbol": job["symbol"], "status": "ok", "timeout": str(exc)}
    raise AssertionError("missing timeout")


def test_router_exhausted_quote_retry_does_not_abort_round(tmp_path):
    class SilentBroker:
        generation = 0
        is_alive = True
        def router_channels(self):
            return dict(stage_root=str(tmp_path), cycle_id="offline", generation=self.generation)
        def submit(self, req):
            pass
        def poll_broker_messages(self):
            return []
        def restart(self):
            self.generation += 1

    broker = SilentBroker()
    jobs = [dict(symbol=symbol, base_level="1M") for symbol in ("STALL", "NEXT")]
    results = engine._run_jobs_supervised(jobs, _fetch_timeout_job, 1, 8, broker_supervisor=broker)
    assert [r["symbol"] for r in results] == ["STALL", "NEXT"]
    assert "after one retry" in results[0]["timeout"]
    assert results[1]["status"] == "ok" and broker.generation == 2


def test_abandoned_coordinator_releases_wait(monkeypatch, runner, tmp_path):
    result = tmp_path / "cycle.json"
    result.write_text("{}")
    monkeypatch.setenv("MT5_SYNC_LAUNCH_TOKEN", "offline")
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: 0, time=lambda: 1e11))
    runner._hold_minute_feed(SimpleNamespace(is_alive=True), result, 7, 1)
    assert json.loads(result.with_suffix(".feeding").read_bytes())["exit_code"] == 1
