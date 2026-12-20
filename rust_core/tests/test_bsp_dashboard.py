import json

import mt5_sync_support.bsp_dashboard as dashboard
from mt5_sync_support.bsp_dashboard import BspDashboard, select_row
from mt5_sync_support.minute_monitor import STATE_SCHEMA, _atomic_json, _chart_frame, _state_path


def test_current_signal_wins_then_withdrawal_and_recheck_do_not_duplicate():
    turn = dict(code="3B", stage="formal", side="buy", observed_at="2026-01-09 09:02:00",
                endpoint_time="2026-01-09 09:00:00", price=108.2, limit=107., identity="v")
    frame = dict(as_of=turn["observed_at"], published_utc=100, current=True, item=turn)
    deep = dict(status="ok", source_generation_revision="g", live_bsp_panel=dict(as_of_time=frame["as_of"]),
                markers=[dict(status="ACTIVE", bsp_code="3B", side="buy", signal_time=frame["as_of"],
                              fractal_confirmation_time=frame["as_of"], event_price=108.2, signal_price=109.1)])
    assert select_row("X", {}, deep, 100, 100)["stage"] == "pending"
    row = select_row("X", frame, None, 0, 101)
    assert (row["source"], row["point_price"], row["point_time"]) == ("minute", 108.2, turn["endpoint_time"])
    assert select_row("X", frame, deep, 100, 101)["source"] == "both"
    stale = select_row("X", frame, deep, 100, 300)
    assert (stale["stage"], stale["code"], stale["signal_time"]) == (
        "stale_formal", "3B", frame["as_of"],
    )
    assert stale["stale"] is True and "原正式点时间" in stale["detail"]
    next_bar = _chart_frame(dict(proof_open="2026-01-09 09:03:00", published_utc=160, rows=[]),
                            dict(status="no_new_endpoint", state={"opportunities": {}}), frame)
    assert select_row("X", next_bar, deep, 100, 161)["stage"] == "invalid"


def test_dashboard_order_heartbeat_session_and_stop(tmp_path):
    symbols = ["中国A50指数 Micro", "黄金", "日本225指数", "美国原油 - 现货."] + [f"T{i}" for i in range(14)]
    board = BspDashboard(symbols, tmp_path, tmp_path / "deep", tmp_path / "Files", "s", "v")
    for symbol, stage in zip(symbols, ["warning", "formal", "formal"]):
        event = dict(stage=stage, code="1S", side="sell", price=100., limit=None,
                     observed_at="2026-01-09 09:02:00", endpoint_time="2026-01-09 09:00:00")
        _atomic_json(_state_path(tmp_path, symbol), dict(
            schema=STATE_SCHEMA, session_id="other" if symbol==symbols[2] else "s", rules_revision="v",
            symbol=symbol, chart=dict(current=True, as_of=event["observed_at"], published_utc=100, item=event)))
    board.refresh(now=101)
    first = json.loads(board.target.read_text(encoding="utf-8"))
    assert first["execution_allowed"] is False and first["count"] == 18
    assert [r["symbol"] for r in first["rows"][:2]] == symbols[1::-1]
    assert first["rows"][2]["stage"] == "pending"
    board.refresh(now=107)
    second = json.loads(board.target.read_text(encoding="utf-8"))
    assert second["digest"] == first["digest"] and second["heartbeat"] == 107
    board.refresh(online=False, now=108)
    stopped = json.loads(board.target.read_text(encoding="utf-8"))
    assert not stopped["online"] and all(r["point_price"] is None for r in stopped["rows"])


def test_touch_invalidates_expectation_before_deep_refresh():
    frame = dict(as_of="2026-01-09 09:03:00", published_utc=160, current=True,
                 recent=[dict(time="2026-01-09 09:02:00", low=107., high=112.)])
    deep = dict(status="ok", source_generation_revision="g", live_bsp_panel=dict(as_of_time="2026-01-09 09:02:00"),
                near_markers=[dict(status="ACTIVE", bsp_code="3B", side="buy", signal_price=110.,
                                   invalidation_price=107., signal_time="2026-01-09 09:02:00")])
    assert select_row("X", frame, deep, 100, 161)["stage"] == "invalid"
    frame["recent"][0]["low"] = 107.01
    assert select_row("X", frame, deep, 100, 161)["stage"] == "near"


def test_stale_warning_is_retained_with_original_time_but_cannot_be_resurrected():
    signal_time = "2026-01-09 09:02:00"
    frame = dict(
        as_of="2026-01-09 09:05:00", published_utc=100, current=False,
        recent=[dict(time="2026-01-09 09:03:00", low=107.5, high=112.)],
    )
    warning = dict(
        status="ACTIVE", bsp_code="PZBC_B", side="buy", signal_price=108.2,
        invalidation_price=107., signal_time=signal_time,
        warning_reason="盘背买预警，等待分型确认",
    )
    deep = dict(
        status="ok", source_generation_revision="generation-a",
        live_bsp_panel=dict(as_of_time=signal_time), warning_markers=[warning],
    )
    row = select_row("X", frame, deep, 100, 300)
    assert (row["stage"], row["source"], row["signal_time"], row["point_time"]) == (
        "stale_warning", "full", signal_time, signal_time,
    )
    assert row["point_price"] == 108.2 and row["stale"] is True
    assert row["original_stage"] == "warning" and "原预警时间" in row["detail"]

    # The minute lane has seen the invalidation price. An old committed warning
    # remains invalid and cannot reappear merely because the host clock is stale.
    frame["recent"][0]["low"] = 107.
    invalid = select_row("X", frame, deep, 100, 300)
    assert invalid["stage"] == "invalid"

    # A newer minute withdrawal also wins over the old committed generation.
    frame.update(recent=[], withdrawn_at="2026-01-09 09:04:00")
    withdrawn = select_row("X", frame, deep, 100, 300)
    assert withdrawn["stage"] == "invalid"


def test_stale_wait_does_not_masquerade_as_a_signal_and_future_generation_is_rejected():
    frame = dict(as_of="2026-01-09 09:05:00", published_utc=100, current=False)
    wait = dict(
        status="ok", source_generation_revision="generation-a",
        live_bsp_panel=dict(as_of_time="2026-01-09 09:02:00", stage="WAIT_STRUCTURE"),
    )
    row = select_row("X", frame, wait, 100, 300)
    assert row["stage"] == "stale" and not row["code"] and row["stale"] is True

    future = dict(
        status="ok", source_generation_revision="generation-b",
        live_bsp_panel=dict(as_of_time="2026-01-09 09:06:00"),
        warning_markers=[dict(
            status="ACTIVE", bsp_code="3S", side="sell", signal_price=111.,
            invalidation_price=112., signal_time="2026-01-09 09:06:00",
        )],
    )
    rejected = select_row("X", frame, future, 100, 300)
    assert rejected["stage"] == "stale" and not rejected["code"]


def test_fresh_minute_lane_keeps_old_warning_as_historical_pending_recheck():
    signal_time = "2026-01-09 09:02:00"
    frame = dict(
        as_of="2026-01-09 09:06:00", published_utc=300, current=False,
        status="no_new_endpoint", recent=[],
    )
    deep = dict(
        status="ok", source_generation_revision="generation-a",
        live_bsp_panel=dict(as_of_time=signal_time),
        warning_markers=[dict(
            status="ACTIVE", bsp_code="PZBC_B", side="buy", signal_price=108.2,
            invalidation_price=107., signal_time=signal_time,
        )],
    )
    row = select_row("X", frame, deep, 100, 301)
    assert (row["stage"], row["signal_time"], row["stale"]) == (
        "stale_warning", signal_time, True,
    )
    assert "完整结构待复核" in row["detail"]

    # MAX_AGE remains inclusive at 150 seconds and stale immediately after.
    frame["as_of"] = signal_time
    assert select_row("X", frame, deep, 150, 300)["stage"] == "warning"
    assert select_row("X", frame, deep, 150, 301)["stage"] == "stale_warning"


def test_old_warning_cannot_return_after_invalidation_leaves_last_three_bars():
    rows = [dict(time=f"2026-01-09 09:{i:02}:00", high=112., low=108.) for i in range(32)]
    rows[0]["low"] = 100.  # Earlier than the warning, so not a revocation.
    deep = dict(status="ok", source_generation_revision="g",
                live_bsp_panel=dict(as_of_time=rows[1]["time"]),
                warning_markers=[dict(status="ACTIVE", bsp_code="3B", side="buy",
                                      signal_price=108.2, signal_time=rows[1]["time"], invalidation_price=107.)])
    def stage():
        frame = _chart_frame(dict(proof_open="2026-01-09 09:32:00", published_utc=1900, rows=rows),
                             dict(status="no_new_endpoint", state={}), {})
        return select_row("X", frame, deep, 100, 1901)["stage"]
    assert stage() == "stale_warning"
    rows[3]["low"] = 107.
    assert stage() == "invalid"
    del rows[:4]
    assert stage() == "pending"


def test_dashboard_rejects_signal_from_another_committed_generation(tmp_path, monkeypatch):
    symbol = "X"
    state_root, output_root, mt5_dir = tmp_path / "state", tmp_path / "out", tmp_path / "Files"
    stub = "X_KL_TYPE_K_1M"
    display = output_root / stub / f"{stub}_fractal_bsp.json"
    receipt = display.with_name(f"{stub}_L0_to_L4_publication_receipt.json")
    terminal = mt5_dir / display.name
    generation = mt5_dir / f"{stub}_generation.json"
    live = display.with_name(f"{stub}_live_bsp.json")
    for path, value in (
        (display, {}), (receipt, {}), (terminal, {}), (live, {}),
        (generation, dict(schema_version="sidepath_mt5_generation_v1", symbol=symbol,
                          base_level="1M", revision="generation-b")),
    ):
        _atomic_json(path, value)
    payload = dict(
        status="ok", symbol=symbol, source_generation_revision="generation-a",
        live_bsp_panel=dict(as_of_time="2026-01-09 09:02:00"),
        warning_markers=[dict(
            status="ACTIVE", bsp_code="3S", side="sell", signal_price=111.,
            invalidation_price=112., signal_time="2026-01-09 09:02:00",
        )],
    )
    monkeypatch.setattr(dashboard, "_validate_committed_display", lambda **kwargs: (payload, ""))
    board = BspDashboard([symbol], state_root, output_root, mt5_dir, "session", "rules")
    frame, accepted, _mtime = board._read(symbol)
    assert frame == {} and accepted["status"] == "unavailable"
    assert select_row(symbol, frame, accepted, 100, 101)["stage"] == "pending"


def _link(path, *, session="s", heartbeat=100, status="connected"):
    _atomic_json(path / "_connection.status", {
        "schema": "chan_mt5_link_v1", "session_id": session,
        "heartbeat": heartbeat, "status": status,
    })


def test_connection_health_is_separate_from_monitor_and_market_freshness(tmp_path):
    symbols = ["OPEN", "CLOSED"]
    state_root, output_root, mt5_dir = tmp_path / "state", tmp_path / "deep", tmp_path / "Files"
    feed_root = tmp_path / "feed"
    board = BspDashboard(
        symbols, state_root, output_root, mt5_dir, "s", "v", feed_root=feed_root,
    )
    for symbol, published in zip(symbols, (199, 1)):
        _atomic_json(_state_path(state_root, symbol), {
            "schema": STATE_SCHEMA, "session_id": "s", "rules_revision": "v",
            "symbol": symbol, "chart": {
                "as_of": "2026-01-09 09:02:00", "published_utc": published,
                "current": False,
            },
        })
    _link(feed_root, heartbeat=200)
    board.refresh(now=201)
    data = json.loads(board.target.read_text(encoding="utf-8"))
    assert data["monitor_alive"] is True and data["online"] is True
    assert data["connection_status"] == "connected"
    assert data["market_fresh_count"] == 1
    assert data["structure_fresh_count"] == 0
    stages = {row["symbol"]: row["stage"] for row in data["rows"]}
    assert stages == {"OPEN": "pending", "CLOSED": "stale"}
    _link(feed_root, heartbeat=205)
    board.refresh(now=206)
    next_heartbeat = json.loads(board.target.read_text(encoding="utf-8"))
    assert next_heartbeat["connection_heartbeat"] == 205
    assert next_heartbeat["digest"] == data["digest"]

    _link(feed_root, heartbeat=400)
    board.refresh(now=400)
    all_stale = json.loads(board.target.read_text(encoding="utf-8"))
    assert all_stale["monitor_alive"] is True
    assert all_stale["connection_status"] == "connected"
    assert all_stale["online"] is False
    assert all_stale["market_fresh_count"] == 0


def test_missing_or_disconnected_link_never_shows_green_or_current_signal(tmp_path):
    symbol = "X"
    state_root, output_root, mt5_dir = tmp_path / "state", tmp_path / "deep", tmp_path / "Files"
    feed_root = tmp_path / "feed"
    event = {
        "stage": "formal", "code": "3B", "side": "buy", "price": 108.2,
        "limit": 107.0, "observed_at": "2026-01-09 09:02:00",
        "endpoint_time": "2026-01-09 09:00:00",
    }
    _atomic_json(_state_path(state_root, symbol), {
        "schema": STATE_SCHEMA, "session_id": "s", "rules_revision": "v",
        "symbol": symbol, "chart": {
            "as_of": event["observed_at"], "published_utc": 100,
            "current": True, "item": event,
        },
    })
    board = BspDashboard(
        [symbol], state_root, output_root, mt5_dir, "s", "v", feed_root=feed_root,
    )
    board.refresh(now=101)
    missing = json.loads(board.target.read_text(encoding="utf-8"))
    assert missing["monitor_alive"] is True and missing["online"] is False
    assert missing["connection_status"] == "unavailable"
    assert missing["rows"][0]["stage"] == "stale_formal"
    assert missing["rows"][0]["stale"] is True
    assert "行情连接状态不可用" in missing["rows"][0]["detail"]

    _link(feed_root, heartbeat=102, status="disconnected")
    board.refresh(now=102)
    disconnected = json.loads(board.target.read_text(encoding="utf-8"))
    assert disconnected["online"] is False
    assert disconnected["connection_status"] == "disconnected"
    assert disconnected["rows"][0]["stage"] == "stale_formal"
    assert disconnected["rows"][0]["stale"] is True
    assert "行情连接中断" in disconnected["rows"][0]["detail"]


def test_stopped_monitor_and_expired_link_are_not_online(tmp_path):
    feed_root = tmp_path / "feed"
    board = BspDashboard(
        ["X"], tmp_path / "state", tmp_path / "deep", tmp_path / "Files",
        "s", "v", feed_root=feed_root,
    )
    _link(feed_root, heartbeat=1, status="connected")
    board.refresh(now=100)
    expired = json.loads(board.target.read_text(encoding="utf-8"))
    assert expired["monitor_alive"] is True and expired["online"] is False
    assert expired["connection_status"] == "unavailable"
    assert expired["connection_reason"] == "expired"

    board.refresh(online=False, now=101)
    stopped = json.loads(board.target.read_text(encoding="utf-8"))
    assert stopped["monitor_alive"] is False and stopped["online"] is False
    assert stopped["connection_status"] == "stopped"
    assert stopped["rows"][0]["stage"] == "monitor_stopped"
