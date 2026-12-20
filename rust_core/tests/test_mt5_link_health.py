"""Offline health checks. No MT5 session or account is used."""
import json

import pytest

from mt5_sync_support import link_health as link
from mt5_sync_support.failure_classification import (
    MT5_LINK_UNAVAILABLE, classify_failure, cycle_failure_class, retry_policy,
)


def test_heartbeat_is_session_bound_rate_limited_and_fails_closed(tmp_path, monkeypatch):
    now = [100]
    monkeypatch.setattr(link.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(link.time, "time", lambda: now[0])
    writer = link.LinkHealth(tmp_path, "active")
    file = tmp_path / link.FILENAME

    def read(session="active"):
        return link.read_link_status(file, session_id=session, now=now[0])

    assert read()["status"] == "unavailable"
    writer.update("connected")
    assert read("previous")["reason"] == "wrong_session"
    now[0] += 1
    writer.update("connected")
    assert read()["heartbeat"] == 100
    for state in ("disconnected", "reconnecting", "connected", "stopped", "connected"):
        writer.update(state)
        assert read()["status"] == state
    now[0] += 31
    assert read()["reason"] == "expired"
    writer.update("connected")
    assert read()["status"] == "connected"
    now[0] -= 1
    assert read()["reason"] == "expired"
    file.write_text("{")
    assert read()["status"] == "unavailable"
    file.write_text(json.dumps(dict(schema=link.SCHEMA, status=[], session_id="active", heartbeat=100)))
    assert read()["reason"] == "invalid"


def test_missing_output_does_not_break_broker_or_publish_false_success(tmp_path, monkeypatch):
    writer = link.LinkHealth(tmp_path, "active")
    def blocked(*args):
        raise PermissionError
    monkeypatch.setattr(link, "_atomic_json", blocked)
    writer.update("connected")
    assert not (tmp_path / link.FILENAME).exists()


@pytest.mark.parametrize("message", [
    "MT5 initialize failed: (-6, 'Terminal: Authorization failed')",
    "mt5_link_disconnected: initial terminal link unavailable",
])
def test_only_broker_bootstrap_gets_whole_cycle_recovery(message):
    error = "minute broker startup failed: Mt5BrokerError: broker bootstrap failed: " + message
    assert classify_failure(message) != MT5_LINK_UNAVAILABLE
    assert classify_failure(error, explicit_class="deterministic_contract") == "deterministic_contract"
    assert cycle_failure_class([dict(status="failed", error=error, failure_class="unknown")]) == MT5_LINK_UNAVAILABLE
    assert not retry_policy(MT5_LINK_UNAVAILABLE)["retry"]
    assert classify_failure("minute broker startup failed: MT5 Files directory mismatch") != MT5_LINK_UNAVAILABLE


def test_disconnect_inside_fetch_aborts_before_next_chunk(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mt5_sync_support import mt5_broker as broker

    (tmp_path / "terminal64.exe").touch()
    terminal = SimpleNamespace(connected=True)
    terminal.terminal_info = lambda: SimpleNamespace(connected=terminal.connected, path=str(tmp_path))
    terminal.account_info = lambda: SimpleNamespace(login=5, server="sample")
    terminal.initialize = lambda **kwargs: True
    terminal.shutdown = lambda: None
    sent = []
    jobs = [dict(op="fetch", generation=1)]
    pipe = SimpleNamespace(send=sent.append, poll=lambda timeout=0: True,
                           recv=lambda: jobs.pop(), close=lambda: None)

    def drop_link(mt5, root, request):
        callback = request["_status_cb"]
        callback({"event": "chunk_start"})
        terminal.connected = False
        callback({"event": "chunk_done", "more_chunks": True})
        pytest.fail("cross-session fetch continued")

    monkeypatch.setattr(broker, "_load_mt5", lambda: terminal)
    monkeypatch.setattr(broker, "_broker_handle_request", drop_link)
    broker._broker_process_entry(pipe, str(tmp_path), "", "", 1, minute_feed_root=str(tmp_path),
                                 minute_feed_symbols=["X"], minute_feed_session_id="s")
    assert sent[-1]["terminal"] and sent[-1]["final"]
    assert json.loads((tmp_path / link.FILENAME).read_bytes())["status"] == "disconnected"
