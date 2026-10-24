"""Recovered anchors reach both formal consumers without republishing 1B/1S."""
from copy import deepcopy

import pytest

from test_stock_fractal_signal_integration import _fixture, _patch_producer
from test_mt5_fractal_bsp import (
    _bundle, _l0_segments, _raw_event, _rows, _terminal_source, _time,
)
from a_share_scanner import fractal_anchor_replay, fractal_bsp as shared, fractal_history
from a_share_scanner import l0_signals
from mt5_sync_support import fractal_bsp as mt5


def test_failed_anchor_does_not_cache_out_another_pending_candidate():
    from mt5_sync_support import higher_level
    state = {"first_class_history_replay": {
        "status": "error", "targets": {
            "failed": {"status": "error"}, "remaining": {"status": "pending"},
        },
    }}
    assert higher_level._fractal_anchor_recovery_pending(state)
    state["first_class_history_replay"]["targets"]["remaining"]["status"] = "complete"
    assert not higher_level._fractal_anchor_recovery_pending(state)


def test_explicit_retry_bypasses_cache_once_for_persisted_error(monkeypatch):
    from mt5_sync_support import higher_level
    state = {"first_class_history_replay": {
        "status": "error", "targets": {
            "failed": {"status": "error", "error_retry_count": 0},
        },
    }}
    assert not higher_level._fractal_anchor_recovery_pending(state)
    monkeypatch.setenv("CHAN_BSP_ANCHOR_RETRY_ERRORS", "1")
    monkeypatch.setenv("CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS", "180")
    assert higher_level._fractal_anchor_recovery_pending(state)
    state["first_class_history_replay"]["targets"]["failed"]["error_retry_count"] = 1
    assert not higher_level._fractal_anchor_recovery_pending(state)


@pytest.mark.parametrize("market", ["stock", "mt5"])
def test_cold_recovered_anchor_is_consumed_persisted_and_kept_out_of_current_events(
    monkeypatch, market,
):
    if market == "stock":
        bundle, rows, raw = _fixture()
        _patch_producer(monkeypatch, raw)
        raw["confirmation_time"] = rows[-2]["closed_at"]
        call = lambda previous: l0_signals.build_l0_signal_bundle(
            bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M",
            expire_minutes=1440, previous_signal_state=previous)
        state_key = "signal_state_proposal"
        consumer = l0_signals
    else:
        rows = _rows(10)
        raw = _raw_event()
        raw["confirmation_time"] = _time(9)
        closed_rows = [dict(row, closed_at=_time(index + 1))
                       for index, row in enumerate(rows)]
        raw.update(symbol="XAUUSD", base_level="1M")
        monkeypatch.setattr(shared, "fractal_signal_verified", lambda event: True)
        call = lambda previous: mt5.build_mt5_fractal_signals(
            bundle=_bundle(), terminal_source=_terminal_source(offset=4, count=10),
            klines=rows, l0_segments=_l0_segments(count=10),
            symbol="XAUUSD", base_level="1M", previous_state=previous)
        state_key = "state"
        consumer = mt5
        rows = closed_rows

    history = fractal_history.reconcile_first_class_history(
        {}, [raw], rows=rows[:-1], prefix_verified=False)
    assert len(history) == 1
    calls = []

    def recover(**kwargs):
        calls.append(kwargs)
        return {"history": deepcopy(history), "replay": {"cursor": 4},
                "diagnostics": {"status": "recovered", "recovered": 1}}

    def derive(**kwargs):
        anchors = kwargs["first_class_anchors"]
        assert len(anchors) == 1
        assert anchors[0]["first_signal_time"] == raw["confirmation_time"]
        assert anchors[0]["first_signal_prefix_rows"] == len(rows) - 1
        return {"events": [], "diagnostics": {}}

    monkeypatch.setattr(fractal_anchor_replay, "recover_first_class_history", recover)
    monkeypatch.setattr(consumer, "derive_fractal_bsp_events", derive)
    first = call({})
    state = first[state_key]
    assert first["events"] == []
    assert state["records"] == {}
    assert raw["event_id"] in state["first_class_history"]
    assert state["first_class_history_replay"] == {"cursor": 4}
    assert first["diagnostics"]["first_class_anchor_recovery"]["status"] == "recovered"
    assert calls[0]["prefix_verified"] is False
    call(state)
    assert calls[1]["prefix_verified"] is True
    assert calls[1]["previous_history"] == state["first_class_history"]
