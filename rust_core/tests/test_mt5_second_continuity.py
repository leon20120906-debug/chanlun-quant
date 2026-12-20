"""MT5 carries a proven first only through its first second-point attempt."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from chan_bsp.live_generator import RULES_REVISION
from mt5_sync_support.live_bsp_publication import build_live_publication, live_signal_revision
from mt5_sync_support.live_bsp_publication import _advance_second_tracking


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_touch_observation_ends_formal_tracking_without_inventing_an_alert(side):
    first, anchor = _anchor(side)
    snap = _snapshot(side, "WAIT_STRUCTURE", {first: anchor}, 22)
    candidate = snap["dimension_2_bsp_expectation"]["primary"]
    candidate["formal_trend_bsp"] = False
    candidate["anchor_evidence"]["lookback_mode"] = (
        "bounded_right_edge_lesson21_double_bottom" if side == "buy"
        else "bounded_right_edge_lesson21_double_top")
    _, track = _advance_second_tracking(
        snap, prior_tracking={}, anchors={first: anchor}, current_open=_bar(22)["time"])
    assert track[first]["phase"] == "INVALIDATED" and not track[first]["active"]
    assert candidate["stage"] == "WAIT_STRUCTURE"


def test_merged_second_is_tracked_and_does_not_seed_another_first():
    code, anchor = _anchor("buy")
    snapshot = _snapshot("buy", "TRIGGERED", {code: anchor}, 24)
    snapshot["dimension_2_bsp_expectation"]["primary"]["bsp_type"] = "2B+3B"
    kept, track = _advance_second_tracking(
        snapshot, prior_tracking={}, anchors={code: anchor}, current_open=_bar(24)["time"])
    assert kept == {code: anchor}
    assert track[code]["phase"] == "CONFIRMED" and track[code]["second_code"] == "2B+3B"


def _bar(minute: int) -> dict:
    return {
        "time": f"2026-12-14 09:{minute:02}:00",
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
    }


def _anchor(side: str) -> tuple[str, dict]:
    buy = side == "buy"
    code = "1B" if buy else "1S"
    return code, {
        "source": "live_l1_first_trigger",
        "leg_start": "2026-12-14 09:10:00",
        "leg_end": "2026-12-14 09:20:00",
        "fractal_time": "2026-12-14 09:21:00",
        "direction": "down" if buy else "up",
        "start_price": 110.0 if buy else 90.0,
        "price": 90.0 if buy else 110.0,
        "observed_at": "2026-12-14 09:21:00",
    }


def _snapshot(side: str, stage: str, anchors: dict, minute: int) -> dict:
    buy = side == "buy"
    second = "2B" if buy else "2S"
    first = "1B" if buy else "1S"
    code = first if stage == "FIRST" else second
    return {
        "schema_version": "chan_live_bsp_snapshot_v1",
        "rules_revision": RULES_REVISION,
        "symbol": "TEST", "base_level": "1M",
        "as_of_time": f"2026-12-14 09:{minute + 1:02}:00", "as_of_price": 100.0,
        "expectation_first_anchors": dict(anchors),
        "dimension_1_trend_state": {},
        "dimension_2_bsp_expectation": {
            "primary": {
                "bsp_type": code, "side": side,
                "stage": "TRIGGERED" if stage == "FIRST" else stage,
                "formal_trend_bsp": True,
                "invalidation_price": 90.0 if buy else 110.0,
                "anchor_evidence": {"anchor_seg_idx": 7, "departure_seg_idx": 8},
            },
            "secondary": [],
        },
        "dimension_3_interval_nesting": {"steps": []},
    }


def _prior(code: str, anchor: dict) -> dict:
    return {
        "signal_revision": live_signal_revision(),
        "symbol": "TEST", "base_level": "1M",
        "last_bar_open": "2026-12-14 09:21:00",
        "native_ready": True,
        "first_anchors": {code: anchor},
    }


@pytest.mark.parametrize(("side", "first", "second"), [
    ("buy", "1B", "2B"), ("sell", "1S", "2S"),
])
def test_proven_first_tracks_one_departure_and_return_then_retires(side, first, second):
    code, anchor = _anchor(side)
    assert code == first
    stages = iter([
        "WAIT_STRUCTURE", "WATCH_ZONE", "TRIGGERED", "TRIGGERED",
        "TRIGGERED", "NONE", "NONE",
    ])
    supplied = []

    def generate(**kwargs):
        supplied.append(dict(kwargs["first_anchors"]))
        stage = next(stages)
        snap = _snapshot(side, "FIRST" if stage == "NONE" else stage,
                         kwargs["first_anchors"], int(kwargs["klines"][-1]["time"][14:16]))
        if stage == "NONE":
            snap["dimension_2_bsp_expectation"]["primary"].update(
                bsp_type="WAIT", side="neutral", stage="WAIT_STRUCTURE", formal_trend_bsp=False,
            )
        return snap

    state = _prior(first, anchor)
    with patch("chan_bsp.live_generator.generate_live_bsp_snapshot", side_effect=generate):
        for minute, phase in ((22, "DEPARTURE"), (23, "FIRST_RETURN")):
            out = build_live_publication(
                bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
                klines=[_bar(minute)], native={"source": "test"}, prior=state,
                symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
            )
            state = out["state"]
            assert state["second_class_tracking"][first]["phase"] == phase
            assert first in state["first_anchors"]

        triggered = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(24)], native={"source": "test"}, prior=state,
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
        assert triggered["snapshot"]["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == second
        assert triggered["state"]["second_class_tracking"][first]["phase"] == "CONFIRMED"
        assert first in triggered["state"]["first_anchors"]

        same = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(24)], native={"source": "test"}, prior=triggered["state"],
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
        assert same["snapshot"]["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == second
        assert first in same["state"]["first_anchors"]

        next_bar = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(25)], native={"source": "test"}, prior=same["state"],
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
        assert next_bar["snapshot"]["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == second
        assert first in next_bar["state"]["first_anchors"]

        ended = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(26)], native={"source": "test"}, prior=next_bar["state"],
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
        assert ended["state"]["second_class_tracking"][first]["phase"] == "EXPIRED"
        assert first in ended["state"]["first_anchors"]
        cleared = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(27)], native={"source": "test"}, prior=ended["state"],
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
        assert first not in supplied[-1]
        assert first not in cleared["state"]["first_anchors"]
        assert first not in cleared["state"]["second_class_tracking"]


@pytest.mark.parametrize("stage", ["INVALIDATED", "WAIT_STRUCTURE"])
def test_invalidated_or_discontinuous_attempt_never_creates_a_second(stage):
    first, anchor = _anchor("buy")
    supplied = []

    def generate(**kwargs):
        supplied.append(dict(kwargs["first_anchors"]))
        return _snapshot("buy", stage, kwargs["first_anchors"], 22)

    state = _prior(first, anchor)
    if stage == "WAIT_STRUCTURE":
        state["last_bar_open"] = "2026-12-14 09:20:00"  # gap to 09:22
    with patch("chan_bsp.live_generator.generate_live_bsp_snapshot", side_effect=generate):
        out = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(22)], native={"source": "test"}, prior=state,
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
    if stage == "INVALIDATED":
        assert out["state"]["second_class_tracking"][first]["phase"] == "INVALIDATED"
        assert out["snapshot"]["journal_reconciliation"]["emit_alert"] is False
    else:
        assert supplied == [{}]
        assert not out["state"].get("first_anchors")
        assert not out["state"].get("second_class_tracking")


def test_departure_that_moves_past_first_return_expires_on_next_bar():
    first, anchor = _anchor("buy")
    calls = 0

    def generate(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _snapshot("buy", "WAIT_STRUCTURE", kwargs["first_anchors"], 22)
        snap = _snapshot("buy", "FIRST", kwargs["first_anchors"], 23 + calls - 2)
        snap["dimension_2_bsp_expectation"]["primary"].update(
            bsp_type="WAIT", side="neutral", stage="WAIT_STRUCTURE", formal_trend_bsp=False,
        )
        return snap

    state = _prior(first, anchor)
    with patch("chan_bsp.live_generator.generate_live_bsp_snapshot", side_effect=generate):
        departure = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(22)], native={"source": "test"}, prior=state,
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
        expired = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(23)], native={"source": "test"}, prior=departure["state"],
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
        assert expired["state"]["second_class_tracking"][first]["phase"] == "EXPIRED"
        assert first in expired["state"]["first_anchors"]
        cleared = build_live_publication(
            bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
            klines=[_bar(24)], native={"source": "test"}, prior=expired["state"],
            symbol="TEST", base_level="1M", allow_alerts=True, closed_prefix_proven=True,
        )
    assert first not in cleared["state"]["first_anchors"]
    assert first not in cleared["state"]["second_class_tracking"]
