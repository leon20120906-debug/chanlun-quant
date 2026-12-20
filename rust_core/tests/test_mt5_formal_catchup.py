"""M1 catch-up checks. No terminal or real notification is used."""
import json
from datetime import datetime, timedelta

import pytest

from mt5_sync_support.minute_feed import MinuteFeedPublisher, packet_path
from mt5_sync_support.minute_monitor import process_packet, reserve_formal_notice


START = datetime(2026, 1, 9, 9)


def _packet(root, count, session="A"):
    pub = MinuteFeedPublisher(root, ["TEST"], generation=1, session_id=session)
    pub.observe("TEST", [
        dict(time=str(START + timedelta(minutes=i)), open=105, high=110, low=100, close=106)
        for i in range(count)
    ])
    proof = START + timedelta(minutes=count)
    pub.proofs["TEST"] = str(proof)
    pub.server_ticks["TEST"] = int((proof - datetime(1970, 1, 1)).total_seconds())
    assert pub._publish("TEST")
    return json.loads(packet_path(root, "TEST").read_bytes())


def _evaluate(*, rows, **kwargs):
    n = len(rows)
    signal = str(datetime.fromisoformat(rows[-1]["time"]) + timedelta(minutes=1))
    alerts = []
    if n in {8, 19, 24, 32}:
        sell = n == 19
        alerts.append(dict(code="1S" if sell else "3B", side="sell" if sell else "buy",
                           stage="warning" if n == 24 else "formal", price=110 if sell else 100,
                           time=signal, fractal_time=signal, message="current", identity=f"id{n}"))
    return dict(state={"withdrawn": ["id8"] if n == 12 else []}, alerts=alerts, status="ok")


_evaluate.RULES_REVISION = "same-rule"


@pytest.fixture
def run(tmp_path, monkeypatch):
    clock = [0]
    monkeypatch.setattr("mt5_sync_support.minute_feed.time.time", lambda: clock[0])
    shown = []

    def process(n, session="A", age=0, guard=True, notify=None, enabled=True):
        clock[0] = 1_800_000_000 + n * 60
        packet = _packet(tmp_path / "feed", n, session)
        return process_packet(packet=packet, symbol="TEST", state_root=tmp_path, output_root=tmp_path,
                              work_root=tmp_path, rust_bin=tmp_path / "unused", evaluator=_evaluate,
                              notifier=notify or (lambda title, body: shown.append((title, body)) or True),
                              now=lambda: clock[0] + age, current_guard=lambda: guard,
                              expected_session_id=session, notifications_enabled=enabled)

    assert process(2)["status"] == "baselined_silently"
    return process, shown


@pytest.mark.parametrize("session", ["A", "new-run"])
def test_thirty_minute_gap_keeps_current_first_and_catches_both_formals(run, session):
    process, shown = run
    report = process(32, session)
    assert len(shown) == 3 and report["catchup_count"] == 2
    assert "正式出现" in shown[0][0]
    assert "历史补报" in shown[1][0] and "09:08:00" in shown[1][1]
    assert "24 分" in shown[1][1] and "已失效" in shown[1][1]
    assert "一卖" in shown[2][0] and "09:19:00" in shown[2][1]
    assert process(32, session)["status"] == "unchanged"
    process(33, "next-run")
    assert len(shown) == 3


def test_already_claimed_turn_and_old_warning_are_not_repeated(tmp_path, run):
    process, shown = run
    assert reserve_formal_notice(tmp_path, symbol="TEST", code="3B", side="buy",
                                 fractal_time="2026-01-09 09:08:00", price=100., source="committed")
    report = process(31)
    assert report["catchup_count"] == len(shown) == 1 and "一卖" in shown[0][0]
    assert not reserve_formal_notice(tmp_path, symbol="TEST", code="1S", side="sell",
                                     fractal_time="2026-01-09 09:19:00", price=110., source="committed")
    state = json.loads(next((tmp_path / "state").glob("*.json")).read_bytes())
    assert not state["chart"]["item"]


def test_superseded_packet_is_recovered_and_explicit_failure_retries_on_next_close(run):
    process, shown = run
    result = process(8, guard=False)
    assert not shown and result["pending_formal_count"] == 1
    calls = []
    result = process(9, notify=lambda *a: calls.append(a) or False)
    assert len(calls) == 1 and result["pending_formal_count"] == 1
    result = process(10, "new-run")
    assert len(shown) == result["catchup_count"] == 1 and result["pending_formal_count"] == 0
    process(11)
    assert len(shown) == 1


def test_late_latest_is_historical_and_ambiguous_result_is_not_repeated(run):
    process, shown = run
    assert process(8, age=92)["catchup_count"] == 1
    assert "历史补报" in shown[0][0]
    def timeout(*args):
        shown.append(args)
        raise TimeoutError()
    assert not process(20, notify=timeout)["alerts"][0]["notified"]
    process(21)
    assert len(shown) == 2


def test_disabled_is_silent(run):
    process, shown = run
    process(32, enabled=False)
    process(33)
    assert not shown


def test_first_periodic_start_only_checks_last_thirty_minutes(tmp_path):
    shown = []
    packet = _packet(tmp_path / "feed", 39)
    report = process_packet(
        packet=packet, symbol="TEST", state_root=tmp_path, output_root=tmp_path,
        work_root=tmp_path, rust_bin=tmp_path / "unused", evaluator=_evaluate,
        notifier=lambda *args: shown.append(args) or True, notifications_enabled=True,
        expected_session_id="A", initial_lookback_minutes=30, now=lambda: packet["published_utc"],
    )
    assert report["new_close_count"] == 30
    assert report["catchup_count"] == len(shown) == 2
    assert "09:19:00" in shown[0][1] and "09:32:00" in shown[1][1]
    assert all("历史补报" in title for title, _ in shown)


def test_upgrade_recovers_only_unreported_formal_and_marks_touch(tmp_path, run):
    process, shown = run
    process(10, enabled=False)
    path = next((tmp_path / "state").glob("*.json"))
    state = json.loads(path.read_bytes())
    state.pop("pending_formals")
    state["prior"]["opportunities"] = {"3B": dict(
        identity="id8", stage="formal", code="3B", side="buy", price=99., limit=100.,
        observed_at="2026-01-09 09:08:00", endpoint_time="2026-01-09 09:06:00")}
    path.write_text(json.dumps(state), encoding="utf-8")
    assert process(11)["catchup_count"] == 1
    assert "已失效" in shown[0][1]
    process(12)
    assert len(shown) == 1


def test_checkpoint_failure_before_popup_leaves_turn_recoverable(run, monkeypatch):
    from mt5_sync_support import minute_monitor
    process, shown = run
    original = minute_monitor._atomic_json
    def fail_once(path, payload):
        if payload.get("fast_delivery_records", {}).get("id8", {}).get("status") == "RESERVED":
            raise OSError("checkpoint unavailable")
        original(path, payload)
    with monkeypatch.context() as patch:
        patch.setattr(minute_monitor, "_atomic_json", fail_once)
        with pytest.raises(OSError, match="checkpoint unavailable"):
            process(9)
    assert not shown
    assert process(9)["catchup_count"] == 1
    assert len(shown) == 1
