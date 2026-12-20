from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from mt5_sync_support import mt5_broker as broker
from mt5_sync_engine import _run_jobs_supervised


class _FakeMt5:
    TIMEFRAME_M1 = object()

    def __init__(self, *, terminal_failure_once: bool = False):
        self.calls = 0
        self.terminal_failure_once = terminal_failure_once

    def symbol_select(self, symbol, enabled):
        assert symbol == "XAUUSD"
        assert enabled is True
        return True

    def last_error(self):
        return (1, "Terminal Call failed")

    def copy_rates_range(self, symbol, timeframe, start, end):
        del symbol, timeframe
        self.calls += 1
        if self.terminal_failure_once and self.calls == 1:
            raise RuntimeError("Terminal Call failed")
        return [
            {"time": int(start.timestamp()), "open": 1.0, "high": 2.0, "low": 1.0, "close": 1.5, "tick_volume": 3},
            {"time": int(start.timestamp()), "open": 9.0, "high": 9.0, "low": 9.0, "close": 9.0, "tick_volume": 9},
            {"time": int(end.timestamp()), "open": 7.0, "high": 7.0, "low": 7.0, "close": 7.0, "tick_volume": 7},
        ]


def test_auto_terminal_binding_and_connection_require_explicit_positive_identity(tmp_path):
    executable = tmp_path / "terminal64.exe"
    executable.write_bytes(b"MZ")

    class Terminal:
        def __init__(self, connected=True):
            self.connected = connected
        def terminal_info(self):
            return SimpleNamespace(path=str(tmp_path), connected=self.connected)
        def account_info(self):
            return SimpleNamespace(login=7, server="offline")
        def last_error(self):
            return (-6, "Terminal: Authorization failed")

    assert broker._bound_terminal_executable(Terminal(), "") == executable.resolve()
    assert broker._terminal_connected(Terminal(), executable)[0] is True
    missing = Terminal()
    missing.terminal_info = lambda: SimpleNamespace(path=str(tmp_path))
    assert broker._terminal_connected(missing, executable)[0] is False
    assert broker._terminal_connected(Terminal(False), executable)[0] is False


def test_bound_terminal_reconnect_is_bounded_and_never_supplies_credentials(tmp_path, monkeypatch):
    executable = tmp_path / "terminal64.exe"
    executable.write_bytes(b"MZ")

    class Terminal:
        def __init__(self):
            self.calls = []
            self.connected = False
            self.shutdowns = 0
        def initialize(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            if len(self.calls) == 1:
                return False
            self.connected = True
            return True
        def terminal_info(self):
            return SimpleNamespace(path=str(tmp_path), connected=self.connected)
        def account_info(self):
            return SimpleNamespace(login=7, server="offline")
        def last_error(self):
            return (-6, "Terminal: Authorization failed")
        def shutdown(self):
            self.shutdowns += 1

    terminal = Terminal()
    monkeypatch.setattr(broker, "_is_bound_terminal_running", lambda path: path == executable)
    attempts = broker._initialize_bound_mt5(
        terminal, executable, deadline=time.monotonic() + 2, delays=(0,),
        account_identity=(7, "offline"),
    )
    assert attempts == 2 and terminal.shutdowns == 1
    assert all(args == (str(executable),) for args, _ in terminal.calls)
    assert all(set(kwargs) == {"timeout"} for _, kwargs in terminal.calls)


def test_bound_terminal_reconnect_does_not_retry_unclassified_error(tmp_path, monkeypatch):
    executable = tmp_path / "terminal64.exe"
    executable.write_bytes(b"MZ")

    class Terminal:
        def __init__(self):
            self.calls = 0
        def initialize(self, *args, **kwargs):
            self.calls += 1
            return False
        def last_error(self):
            return (-2, "invalid parameters")
        def shutdown(self):
            pass

    terminal = Terminal()
    monkeypatch.setattr(broker, "_is_bound_terminal_running", lambda path: True)
    with pytest.raises(broker.Mt5BrokerConnectionUnavailable, match="reconnect failed"):
        broker._initialize_bound_mt5(
            terminal, executable, deadline=time.monotonic() + 2,
            account_identity=(7, "offline"), delays=(0, 0),
        )
    assert terminal.calls == 1


def test_bound_terminal_reconnect_rejects_account_or_server_switch(tmp_path, monkeypatch):
    executable = tmp_path / "terminal64.exe"
    executable.write_bytes(b"MZ")

    class Terminal:
        def __init__(self):
            self.calls = 0
        def initialize(self, *args, **kwargs):
            self.calls += 1
            return True
        def terminal_info(self):
            return SimpleNamespace(path=str(tmp_path), connected=True)
        def account_info(self):
            return SimpleNamespace(login=8, server="other")
        def shutdown(self):
            pass

    terminal = Terminal()
    monkeypatch.setattr(broker, "_is_bound_terminal_running", lambda path: True)
    with pytest.raises(broker.Mt5BrokerConnectionUnavailable, match="identity changed"):
        broker._initialize_bound_mt5(
            terminal, executable, deadline=time.monotonic() + 2,
            account_identity=(7, "offline"), delays=(0, 0),
        )
    assert terminal.calls == 1


def test_authorization_failure_on_symbol_select_is_a_terminal_disconnect():
    fake = _FakeMt5()
    fake.symbol_select = lambda *_: False
    fake.last_error = lambda: (-6, "Terminal: Authorization failed")
    with pytest.raises(broker.Mt5BrokerTerminalCallFailed, match="mt5_link_disconnected"):
        broker._fetch_request_rows(fake, _request())


@pytest.mark.parametrize("remaining", [None, 3.0])
def test_broker_bootstrap_uses_bounded_sdk_deadline_and_reports_phases(tmp_path, monkeypatch, remaining):
    class Connection:
        def __init__(self):
            self.messages = []
        def send(self, payload):
            self.messages.append(dict(payload))
        def recv(self):
            return {"op": "shutdown"}
        def close(self):
            pass

    class Terminal:
        def __init__(self):
            self.timeout = None
            self.closed = False
        def initialize(self, *args, **kwargs):
            self.timeout = kwargs["timeout"]
            return True
        def shutdown(self):
            self.closed = True

    connection, terminal = Connection(), Terminal()
    monkeypatch.setattr(broker, "_load_mt5", lambda: terminal)
    deadline = None if remaining is None else time.monotonic() + remaining
    broker._broker_process_entry(connection, str(tmp_path), "", "", 4, deadline)
    assert 0 < terminal.timeout <= 60000
    if remaining is None:
        assert terminal.timeout == 60000
    else:
        assert terminal.timeout <= 2000
    assert terminal.closed
    assert [row["phase"] for row in connection.messages if row["kind"] == "bootstrap_phase"] == [
        "import_mt5", "initialize", "terminal_identity",
    ]
    assert connection.messages[-1] == {"kind": "ready", "generation": 4}
    assert broker.DEFAULT_BROKER_START_TIMEOUT > terminal.timeout / 1000


def test_broker_bootstrap_expired_deadline_does_not_start_sdk(tmp_path, monkeypatch):
    messages = []
    class Connection:
        def send(self, payload):
            messages.append(dict(payload))
        def close(self):
            pass
    class Terminal:
        def initialize(self, *args, **kwargs):
            pytest.fail("expired bootstrap must not initialize the SDK")
        def shutdown(self):
            pass
    monkeypatch.setattr(broker, "_load_mt5", lambda: Terminal())
    broker._broker_process_entry(Connection(), str(tmp_path), "", "", 5, time.monotonic() - 1)
    assert messages[-1]["ready"] is False
    assert messages[-1]["error_type"] == "Mt5BrokerTimeout"
    assert messages[-1]["phase"] == "initialize"
    assert "deadline expired" in messages[-1]["error"]


def _request() -> dict:
    start = datetime(2026, 1, 1)
    end = datetime(2026, 1, 1, 0, 1)
    return {
        "cycle_id": "cycle-1",
        "stub": "XAUUSD_1M",
        "request_id": "window-1",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "start": "2026-01-01 00:00:00",
        "end": "2026-01-01 00:01:00",
        "start_epoch": int(start.timestamp()),
        "end_epoch": int(end.timestamp()),
        "chunk_days": 1,
        "chunk_timeout_seconds": 2.0,
        "deadline_monotonic": time.monotonic() + 2.0,
    }


def test_broker_fetch_is_synchronous_bounded_and_retries_terminal_call(tmp_path):
    fake = _FakeMt5(terminal_failure_once=True)
    with pytest.raises(broker.Mt5BrokerTerminalCallFailed):
        broker._fetch_request_rows(fake, _request())
    assert fake.calls == 1
    assert "threading" not in broker._fetch_request_rows.__code__.co_names


def test_broker_cst_naive_boundary_matches_legacy_epoch_contract():
    request = _request()
    rows, _ = broker._fetch_request_rows(_FakeMt5(), request)
    expected_time = datetime.utcfromtimestamp(request["start_epoch"]).strftime("%Y-%m-%d %H:%M:%S")
    assert [row["time"] for row in rows] == [expected_time]


def test_broker_stage_binding_hash_and_tamper_are_rejected(tmp_path):
    request = _request()
    fake = _FakeMt5()
    rows, _ = broker._fetch_request_rows(fake, request)
    stage_path, digest, count = broker._write_stage(stage_root=tmp_path, request=request, rows=rows)
    client = broker.Mt5BrokerClient(
        address=("127.0.0.1", 1),
        authkey=b"test",
        stage_root=tmp_path,
        cycle_id=request["cycle_id"],
    )
    response = {
        "schema_version": broker.BROKER_RESPONSE_SCHEMA_VERSION,
        "cycle_id": request["cycle_id"],
        "request_id": request["request_id"],
        "stub": request["stub"],
        "symbol": request["symbol"],
        "base_level": request["base_level"],
        "start": request["start"],
        "end": request["end"],
        "start_epoch": request["start_epoch"],
        "end_epoch": request["end_epoch"],
        "stage_path": str(stage_path),
        "sha256": digest,
        "row_count": count,
        "timings": {},
    }
    assert client._read_stage(request, response) == rows
    assert not stage_path.exists()

    stage_path, digest, count = broker._write_stage(stage_root=tmp_path, request=request, rows=rows)
    response.update({"stage_path": str(stage_path), "sha256": digest, "row_count": count})
    payload = json.loads(stage_path.read_text(encoding="utf-8"))
    payload["rows"][0]["close"] = 123.0
    stage_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(broker.Mt5BrokerStageError):
        client._read_stage(request, response)

    stage_path, digest, count = broker._write_stage(stage_root=tmp_path, request=request, rows=rows)
    response.update({"stage_path": str(stage_path), "sha256": digest, "row_count": True})
    with pytest.raises(broker.Mt5BrokerStageError, match="row count"):
        client._read_stage(request, response)


def test_broker_stage_path_cannot_escape_or_cross_request(tmp_path):
    assert broker._stage_path(tmp_path, "a/b", "stub", "r") != broker._stage_path(tmp_path, "a_b", "stub", "r")
    request = _request()
    rows, _ = broker._fetch_request_rows(_FakeMt5(), request)
    stage_path, digest, count = broker._write_stage(stage_root=tmp_path, request=request, rows=rows)
    client = broker.Mt5BrokerClient(
        address=("127.0.0.1", 1),
        authkey=b"test",
        stage_root=tmp_path,
        cycle_id=request["cycle_id"],
    )
    response = {
        "schema_version": broker.BROKER_RESPONSE_SCHEMA_VERSION,
        "cycle_id": request["cycle_id"],
        "request_id": request["request_id"],
        "stub": request["stub"],
        "symbol": request["symbol"],
        "base_level": request["base_level"],
        "start": request["start"],
        "end": request["end"],
        "start_epoch": request["start_epoch"],
        "end_epoch": request["end_epoch"],
        "stage_path": str(stage_path),
        "sha256": digest,
        "row_count": count,
        "timings": {},
    }
    with pytest.raises(broker.Mt5BrokerStageError, match="path binding"):
        client._read_stage(
            request,
            {**response, "stage_path": str(stage_path.with_name("other.json"))},
        )


def _short_hang_or_success(job):
    if job["symbol"] == "HANG":
        time.sleep(3.0)
    return {"symbol": job["symbol"], "status": "ok", "client_seen": "_fetch_client" in job}


class _RestartProbe:
    def __init__(self):
        self.restart_count = 0

    def restart(self):
        self.restart_count += 1
        return {"restart": self.restart_count}


def _fetch_phase_hang(job):
    phase_conn = job.get("_phase_conn")
    if phase_conn is not None:
        phase_conn.send(
            {
                "event": "phase",
                "phase": "fetch",
                "phase_started_monotonic": time.monotonic(),
            }
        )
    if not job.get("_broker_retry_count"):
        time.sleep(3.0)
    return {"symbol": job["symbol"], "status": "ok"}


class _ChunkDeadlineProbe(_RestartProbe):
    def __init__(self):
        super().__init__()
        self.poll_count = 0
        self.emitted = False

    def poll_events(self):
        self.poll_count += 1
        if not self.emitted and self.poll_count >= 5:
            self.emitted = True
            return [{
                "event": "chunk_start",
                "generation": 0,
                "symbol": "FETCH",
                "base_level": "1M",
                "deadline_monotonic": time.monotonic() - 1.0,
            }]
        return []


class _TerminalFailureProbe(_ChunkDeadlineProbe):
    def poll_events(self):
        events = super().poll_events()
        if events:
            events[0]["event"] = "terminal_call_failed"
            events[0].pop("deadline_monotonic", None)
        return events


def test_fetch_chunk_deadline_restarts_and_requeues_fetch_generation(tmp_path):
    del tmp_path
    supervisor = _ChunkDeadlineProbe()
    results = _run_jobs_supervised(
        [{"symbol": "FETCH", "base_level": "1M"}],
        _fetch_phase_hang,
        max_workers=1,
        timeout=1.0,
        broker_supervisor=supervisor,
    )
    assert supervisor.restart_count == 1
    assert results == [{"symbol": "FETCH", "status": "ok"}]


def test_terminal_call_failed_restarts_and_retries_once(tmp_path):
    del tmp_path
    supervisor = _TerminalFailureProbe()
    results = _run_jobs_supervised(
        [{"symbol": "FETCH", "base_level": "1M"}],
        _fetch_phase_hang,
        max_workers=1,
        timeout=1.0,
        broker_supervisor=supervisor,
    )
    assert supervisor.restart_count == 1
    assert results == [{"symbol": "FETCH", "status": "ok"}]


def _worker_reported_broker_timeout(job):
    if not job.get("_broker_retry_count"):
        return {"symbol": job["symbol"], "status": "failed", "broker_timeout": True}
    return {"symbol": job["symbol"], "status": "ok"}


def test_worker_reported_broker_timeout_requeues_same_job_once(tmp_path):
    del tmp_path
    supervisor = _RestartProbe()
    results = _run_jobs_supervised(
        [{"symbol": "FETCH", "base_level": "1M"}],
        _worker_reported_broker_timeout,
        max_workers=1,
        timeout=1.0,
        broker_supervisor=supervisor,
    )
    assert supervisor.restart_count == 1
    assert results == [{"symbol": "FETCH", "status": "ok"}]


def test_analysis_timeout_does_not_restart_healthy_broker(tmp_path):
    del tmp_path
    supervisor = _RestartProbe()
    results = _run_jobs_supervised(
        [{"symbol": "HANG", "base_level": "1M"}, {"symbol": "NEXT", "base_level": "1M"}],
        _short_hang_or_success,
        max_workers=1,
        timeout=1.0,
        broker_supervisor=supervisor,
    )
    by_symbol = {row["symbol"]: row for row in results}
    assert by_symbol["HANG"]["timed_out"] is True
    assert by_symbol["HANG"]["timeout_phase"] == "analysis"
    assert supervisor.restart_count == 0
    assert by_symbol["NEXT"]["client_seen"] is False
