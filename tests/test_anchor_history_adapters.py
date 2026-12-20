"""Stock L0 anchor recovery remains isolated from the shared MT5 L1 path."""
from copy import deepcopy

from test_stock_fractal_signal_integration import _fixture, _patch_producer
from a_share_scanner import fractal_anchor_replay, fractal_history
from a_share_scanner import l0_signals


def test_cold_recovered_anchor_is_consumed_persisted_and_kept_out_of_current_events(
    monkeypatch,
):
    bundle, rows, raw = _fixture()
    _patch_producer(monkeypatch, raw)
    raw["confirmation_time"] = rows[-2]["closed_at"]
    call = lambda previous: l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M",
        expire_minutes=1440, previous_signal_state=previous)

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
    monkeypatch.setattr(l0_signals, "derive_fractal_bsp_events", derive)
    first = call({})
    state = first["signal_state_proposal"]
    assert first["events"] == []
    assert state["records"] == {}
    assert raw["event_id"] in state["first_class_history"]
    assert state["first_class_history_replay"] == {"cursor": 4}
    assert first["diagnostics"]["first_class_anchor_recovery"]["status"] == "recovered"
    assert calls[0]["prefix_verified"] is False
    call(state)
    assert calls[1]["prefix_verified"] is True
    assert calls[1]["previous_history"] == state["first_class_history"]
