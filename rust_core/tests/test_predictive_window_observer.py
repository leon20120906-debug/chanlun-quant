from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from chan_bsp.online.predictive_window import (
    OBSERVATION_SCHEMA,
    PredictiveWindowConflict,
    PredictiveWindowError,
    PredictiveWindowObserver,
)


START = datetime(2025, 1, 1, 10)


def _clock(index: int, *, rules: str = "rules-v1") -> dict:
    return {
        "as_of_bar_seq": index,
        "as_of_bar_close_time": str(START + timedelta(minutes=index + 1)),
        "generation_seq": index + 1,
        "snapshot_revision": f"snapshot-{index}",
        "rules_revision": rules,
    }


def _row(
    index: int,
    histogram: float,
    area: float,
    *,
    stage: str = "PREWATCH",
    side: str = "sell",
    revision: str | None = None,
    full_context: bool = False,
    cost: bool | None = None,
) -> dict:
    opened = START + timedelta(minutes=index)
    directional = histogram if side == "sell" else -histogram
    extreme_price = 110.0 if side == "sell" else 108.0
    return {
        "schema_version": OBSERVATION_SCHEMA,
        "opportunity_id": "stable-opportunity",
        "source_stage": stage,
        "symbol": "XAUUSD",
        "base_level": "1M",
        "structure_level": "L0",
        "operation_level": "L1",
        "side": side,
        "comparison_fingerprint": "comparison-a-center",
        "c_origin_fingerprint": "c-origin",
        "closed_bar_seq": index,
        "closed_bar_open_time": str(opened),
        "closed_bar_close_time": str(opened + timedelta(minutes=1)),
        "period_seconds": 60,
        "high": 110.0,
        "low": 108.0,
        "close": 109.0,
        "histogram": histogram,
        "macd_revision": f"macd-prefix-{index}",
        "macd_periods": [24, 52, 18],
        "area_unit": "directional_histogram_sum",
        "a_directional_area": 100.0,
        "c_struct_directional_area": min(area, 5.0),
        "c_visible_directional_area": area,
        "current_bar_directional_area": max(directional, 0.0),
        "structure_ok": True,
        "price_position_ok": True,
        "current_extreme_time": str(START),
        "current_extreme_price": extreme_price,
        "fractal_valid": index >= 1,
        "fractal_extreme_time": str(START) if index >= 1 else None,
        "fractal_extreme_price": extreme_price if index >= 1 else None,
        "fractal_confirmed_at": (
            str(START + timedelta(minutes=2)) if index >= 1 else None
        ),
        "full_context_ok": full_context,
        "context_blockers": [] if full_context else ["outer_quality_blocked"],
        "cost_gate_ok": cost,
        "source_revision": revision or f"source-{index}",
        "received_at": str(opened + timedelta(minutes=1, seconds=5)),
    }


def _feed(
    observer: PredictiveWindowObserver,
    values: list[float],
    *,
    side: str = "sell",
) -> list[dict]:
    area = 0.0
    outputs = []
    for index, histogram in enumerate(values):
        area += max(histogram if side == "sell" else -histogram, 0.0)
        outputs.append(
            observer.observe_frame(
                observations=[_row(index, histogram, area, side=side)],
                clock=_clock(index),
            )
        )
    return outputs


def test_dynamic_area_phase_and_earlier_fractal() -> None:
    observer = PredictiveWindowObserver(symbol="XAUUSD", base_level="1M")
    output = _feed(observer, [5.0, 4.0, 3.0])[-1]
    result = output["results"][0]
    assert result["phase"] == "CONTRACTING"
    assert result["contraction_count"] == 2
    assert result["local_timing_ready"] is True
    assert result["would_be_execution_eligible"] is False
    assert [event["event_type"] for event in output["new_events"]] == [
        "LOCAL_TIMING"
    ]
    assert "cost_unknown" in result["blockers"]
    assert output["execution_allowed"] is False

    reexpanding = PredictiveWindowObserver(symbol="XAUUSD", base_level="1M")
    result = _feed(reexpanding, [5.0, 2.0, 3.0])[-1]["results"][0]
    assert result["phase"] == "EXTENDING"
    assert result["contraction_count"] == 0
    assert result["local_timing_ready"] is False


def test_cross_stage_restart_outbox_duplicate_and_ack(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    observer = PredictiveWindowObserver(
        state_path, symbol="XAUUSD", base_level="1M"
    )
    output = None
    for index, (histogram, area) in enumerate(zip([5.0, 4.0, 3.0], [5.0, 9.0, 12.0])):
        prewatch = _row(index, histogram, area)
        watch = {
            **prewatch,
            "source_stage": "WATCH",
            "source_revision": f"watch-{index}",
        }
        output = observer.observe_frame(
            observations=[prewatch, watch], clock=_clock(index)
        )
    assert output is not None
    timing = next(
        event for event in output["new_events"]
        if event["event_type"] == "LOCAL_TIMING"
    )
    assert timing["source_stages"] == ["PREWATCH", "WATCH"]
    assert len(output["pending_events"]) == 2

    duplicate = observer.observe_frame(
        observations=[_row(2, 3.0, 12.0, stage="WATCH", revision="volatile")],
        clock=_clock(2),
    )
    assert duplicate["duplicate"] is True
    assert duplicate["new_events"] == []

    observer.acknowledge(
        [event["event_id"] for event in output["pending_events"]]
    )
    restarted = PredictiveWindowObserver(
        state_path, symbol="XAUUSD", base_level="1M"
    )
    later = restarted.observe_frame(
        observations=[_row(3, 2.0, 14.0, stage="WATCH")],
        clock=_clock(3),
    )
    assert later["new_events"] == []
    assert later["pending_events"] == []
    assert timing["event_id"] in {
        event["event_id"] for event in restarted.snapshot()["event_journal"]
    }


def test_config_upgrade_stale_and_corrupt_ledger_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_path = tmp_path / "state.json"
    observer = PredictiveWindowObserver(
        state_path, symbol="XAUUSD", base_level="1M"
    )
    _feed(observer, [5.0, 4.0, 3.0])
    old_event_ids = {
        event["event_id"] for event in observer.snapshot()["event_journal"]
    }
    upgraded = PredictiveWindowObserver(
        state_path,
        symbol="XAUUSD",
        base_level="1M",
        contraction_bars=3,
    )
    before_failed_write = upgraded.snapshot()
    real_persist = upgraded._persist

    def fail_write() -> None:
        raise OSError("simulated state write failure")

    monkeypatch.setattr(upgraded, "_persist", fail_write)
    with pytest.raises(OSError):
        upgraded.observe_frame(
            observations=[_row(3, -1.0, 12.0, stage="WATCH")],
            clock=_clock(3, rules="rules-v2"),
        )
    assert upgraded.snapshot() == before_failed_write
    assert upgraded._config_changed is True
    monkeypatch.setattr(upgraded, "_persist", real_persist)
    output = upgraded.observe_frame(
        observations=[_row(3, -1.0, 12.0, stage="WATCH")],
        clock=_clock(3, rules="rules-v2"),
    )
    assert output["results"][0]["phase"] == "CLOSED"
    state = upgraded.snapshot()
    assert state["config_history"][-1]["event_locks_preserved"] is True
    assert old_event_ids.issubset(
        {event["event_id"] for event in state["event_journal"]}
    )

    stale = upgraded.observe_frame(
        observations=[_row(1, 4.0, 9.0)],
        clock=_clock(1, rules="rules-v2"),
    )
    assert stale["stale"] is True
    assert stale["new_events"] == []

    missing_lock = dict(state)
    missing_lock.pop("consumed_action_opportunity_ids")
    state_path.write_text(json.dumps(missing_lock), encoding="utf-8")
    with pytest.raises(PredictiveWindowError):
        PredictiveWindowObserver(state_path, symbol="XAUUSD", base_level="1M")

    tampered = dict(state)
    tampered["consumed_action_opportunity_ids"] = []
    state_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(PredictiveWindowError):
        PredictiveWindowObserver(state_path, symbol="XAUUSD", base_level="1M")


def test_area_mismatch_same_prefix_rewrite_and_off_fail_safe(
    tmp_path: Path,
) -> None:
    observer = PredictiveWindowObserver(symbol="XAUUSD", base_level="1M")
    observer.observe_frame(
        observations=[_row(0, 5.0, 5.0)], clock=_clock(0)
    )
    with pytest.raises(PredictiveWindowConflict):
        observer.observe_frame(
            observations=[_row(1, 4.0, 8.0)], clock=_clock(1)
        )
    rewrite = _row(0, 5.0, 5.0)
    rewrite["high"] = 109.5
    with pytest.raises(PredictiveWindowConflict):
        observer.observe_frame(observations=[rewrite], clock=_clock(0))

    state_path = tmp_path / "off.json"
    off = PredictiveWindowObserver(
        state_path, symbol="XAUUSD", base_level="1M", mode="off"
    )
    result = off.observe_frame(
        observations=[_row(0, 5.0, 5.0)], clock=_clock(0)
    )
    assert result["mode"] == "off"
    assert result["new_events"] == []
    assert result["execution_allowed"] is False
    assert state_path.exists() is False


def test_new_histogram_wave_cannot_reuse_previous_wave_preparation() -> None:
    observer = PredictiveWindowObserver(symbol="XAUUSD", base_level="1M")
    area = 0.0
    outputs = []
    for index, histogram in enumerate([5.0, 4.0, 0.0, 3.0, 0.0]):
        area += max(histogram, 0.0)
        row = _row(index, histogram, area)
        row.update(
            fractal_valid=index == 4,
            fractal_extreme_time=str(START) if index == 4 else None,
            fractal_extreme_price=110.0 if index == 4 else None,
            fractal_confirmed_at=(
                str(START + timedelta(minutes=5)) if index == 4 else None
            ),
        )
        outputs.append(
            observer.observe_frame(observations=[row], clock=_clock(index))
        )
    assert outputs[-1]["results"][0]["local_timing_ready"] is False
    assert not any(
        event["event_type"] == "LOCAL_TIMING"
        for output in outputs
        for event in output["new_events"]
    )

    empty = PredictiveWindowObserver(symbol="XAUUSD", base_level="1M")
    empty.observe_frame(observations=[], clock=_clock(0))
    revised_clock = {**_clock(0), "snapshot_revision": "revised-empty-prefix"}
    with pytest.raises(PredictiveWindowConflict):
        empty.observe_frame(observations=[], clock=revised_clock)
