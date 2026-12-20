from __future__ import annotations

import json
import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "rust_core" / "src"), str(ROOT / "delivery" / "src")]

from a_share_scanner import internal_prediction
from chan_bsp.online.nesting_positioning import (
    LIVE_NESTING_RULES_REVISION,
    build_live_nesting_observations,
    observe_live_nesting_positioning,
)
from mt5_sync_support.native_evidence import (
    cached_native_evidence,
    resolve_native_evidence,
)


BASE = datetime(2026, 1, 1)


def _stamp(minute: int) -> str:
    return (BASE + timedelta(minutes=minute)).strftime("%Y-%m-%d %H:%M:%S")


def _rows(count: int = 30) -> list[dict]:
    return [
        {
            "time": _stamp(idx),
            "closed_at": _stamp(idx + 1),
            "open": 100.0,
            "high": 102.0,
            "low": 98.0,
            "close": 100.0,
            "volume": 10.0 + idx,
        }
        for idx in range(count)
    ]


def _pen_parent(direction: str = "down", count: int = 19) -> tuple[list[dict], list[dict], dict]:
    down_points = [
        1.03999, 1.03847, 1.03896, 1.03843, 1.03985,
        1.03884, 1.03926, 1.03762, 1.03808, 1.03687,
        1.03742, 1.03645, 1.03855, 1.03764, 1.03794,
        1.03643, 1.03719, 1.03494, 1.03645, 1.03413,
    ]
    points = down_points if direction == "down" else [3.0 - value for value in down_points]
    points = points[:count + 1]
    rows = _rows(2 * count + 2)
    for point_idx, price in enumerate(points):
        row = rows[2 * point_idx]
        if point_idx % 2 == 0:
            key = "high" if direction == "down" else "low"
        else:
            key = "low" if direction == "down" else "high"
        row[key] = price
    opposite = "up" if direction == "down" else "down"
    strokes = [
        {
            "idx": 1109 + idx,
            "begin_bar_idx": 2 * idx,
            "end_bar_idx": 2 * idx + 2,
            "direction": direction if idx % 2 == 0 else opposite,
            "t1": rows[2 * idx]["time"],
            "t2": rows[2 * idx + 2]["time"],
            "p1": left, "p2": right,
            "is_sure": True, "is_virtual": False,
        }
        for idx, (left, right) in enumerate(zip(points, points[1:]))
    ]
    parent = {
        "idx": 189, "direction": direction,
        "begin_bar_idx": strokes[0]["begin_bar_idx"],
        "end_bar_idx": strokes[-1]["end_bar_idx"],
        "t1": strokes[0]["t1"], "t2": strokes[-1]["t2"],
        "p1": strokes[0]["p1"], "p2": strokes[-1]["p2"],
        "constituent_stroke_indices": [row["idx"] for row in strokes],
    }
    return rows, strokes, parent


@pytest.mark.parametrize("direction", ["down", "up"])
def test_pen_intercenter_area_separates_historical_and_current_terminal(
    monkeypatch: pytest.MonkeyPatch, direction: str
) -> None:
    rows, strokes, parent = _pen_parent(direction)
    terminal_area = 9.0

    def metrics(*, segments, **_kwargs):
        area_key = "negative_area" if direction == "down" else "positive_area"
        areas = {(1115, 1116, 1117): 10.0, (1121, 1122, 1123): 7.0, (1127,): terminal_area}
        return {
            int(segment["idx"]): {area_key: areas[tuple(segment["native_stroke_indices"])], "bar_count": 3}
            for segment in segments
        }

    monkeypatch.setattr(internal_prediction, "build_segment_macd_metrics_by_idx", metrics)
    proof = internal_prediction.analyze_internal_prediction(
        strokes=strokes, rows=rows, parent=parent, symbol="EURUSD",
    )

    assert proof["classifier_calls"] == 0
    assert [center["core_pen_positions"] for center in proof["centers"]] == [[2, 3, 4], [10, 11, 12], [16, 17, 18]]
    assert [item["pen_positions"] for item in proof["intercenter_connectors"]] == [[7, 8, 9], [13, 14, 15]]
    assert proof["historical_divergence"] is True
    assert proof["historical_comparisons"][0]["area_shrink"] is True
    assert proof["qualified"] is proof["terminal_qualified"] is False
    assert proof["macd"]["previous_leg_macd_area"] == 7.0
    assert proof["macd"]["current_leg_macd_area"] == 9.0

    terminal_area = 5.0
    proof = internal_prediction.analyze_internal_prediction(
        strokes=strokes, rows=rows, parent=parent, symbol="EURUSD",
    )
    assert proof["qualified"] is proof["terminal_qualified"] is True
    assert proof["macd"]["macd_area_shrink"] is True
    assert proof["entry_interval"]["pen_positions"] == [13, 14, 15]
    assert proof["leave_interval"]["pen_positions"] == [19]
    assert proof["formal_bsp"] is proof["execution_claimed"] is False


def test_pen_internal_rejects_a_response_pen_outside_current_parent() -> None:
    rows, strokes, parent = _pen_parent("down", count=18)
    parent = {**parent,
              "constituent_stroke_indices": parent["constituent_stroke_indices"][:-1],
              "end_bar_idx": strokes[-2]["end_bar_idx"],
              "t2": strokes[-2]["t2"], "p2": strokes[-2]["p2"]}
    proof = internal_prediction.analyze_internal_prediction(
        strokes=strokes, rows=rows, parent=parent, symbol="EURUSD",
    )
    assert proof["qualified"] is False
    assert proof["whole_parent_exact_once"] is False
    assert proof["reasons"] == ["parent_stroke_members_not_exact_current_parent"]


def test_pen_internal_needs_an_intercenter_baseline_for_terminal_warning() -> None:
    rows, strokes, parent = _pen_parent("down", count=7)
    proof = internal_prediction.analyze_internal_prediction(
        strokes=strokes, rows=rows, parent=parent, symbol="EURUSD",
    )
    assert len(proof["centers"]) == 1
    assert proof["historical_divergence"] is proof["qualified"] is False
    assert proof["reasons"] == ["same_direction_intercenter_baseline_missing"]


def _native_source() -> dict:
    strokes = []
    points = [110.0, 100.0, 106.0, 96.0, 104.0, 94.0, 102.0]
    for idx, (left, right) in enumerate(zip(points, points[1:])):
        strokes.append(
            {
                "idx": idx,
                "begin_bar_idx": idx,
                "end_bar_idx": idx + 1,
                "direction": "down" if idx % 2 == 0 else "up",
                "t1": _stamp(idx),
                "t2": _stamp(idx + 1),
                "p1": left,
                "p2": right,
                "is_sure": True,
                "is_virtual": False,
            }
        )
    return {
        "schema_version": 1,
        "as_of_bar_time": _stamp(9),
        "as_of_close_time": _stamp(10),
        "strokes": strokes,
        "segments": [
            {
                "idx": 10,
                "begin_bar_idx": 0,
                "end_bar_idx": 3,
                "constituent_stroke_indices": [0, 1, 2],
            },
            {
                "idx": 11,
                "begin_bar_idx": 3,
                "end_bar_idx": 6,
                "constituent_stroke_indices": [3, 4, 5],
            },
        ],
        "fractals": [],
    }


def test_short_verified_observer_window_recovers_only_from_same_close():
    from mt5_sync_support.native_evidence import recover_short_window

    full = _native_source()
    cut = dict(full, strokes=full["strokes"][3:], segments=full["segments"][1:])
    snapshot = {"dimension_3_interval_nesting": {
        "steps": [{}, {}, {"evidence": {"terminal_l0_start": _stamp(1)}}],
    }}
    history = _rows(10)
    def recover(source, response):
        return recover_short_window(source, snapshot, closed_rows=history,
                                    base_level="1M", loader=lambda: response)
    restored = recover(cut, {"bar_count": 10, "terminal_source": full})
    assert restored["strokes"] == full["strokes"] and len(cut["strokes"]) == 3
    assert recover(restored, None) is restored
    for mismatched in (dict(full, as_of_close_time=_stamp(11)), cut):
        with pytest.raises(ValueError, match="native_target_recovery_unverified"):
            recover(cut, {"bar_count": 10, "terminal_source": mismatched})


def test_native_evidence_cache_requires_current_market_revision(tmp_path: Path) -> None:
    rows = _rows(10)
    source = _native_source()
    stub = "XAUUSD_KL_TYPE_K_1M"
    state_path = tmp_path / f"{stub}_bsp_online_state.json"
    state_path.write_text(
        json.dumps({"cached_native_evidence": cached_native_evidence(source, "market-current")}),
        encoding="utf-8",
    )

    current = resolve_native_evidence(
        terminal_source=None,
        klines=rows,
        base_level="1M",
        symbol_dir=tmp_path,
        stub=stub,
        market_input_revision="market-current",
    )
    stale = resolve_native_evidence(
        terminal_source=None,
        klines=rows,
        base_level="1M",
        symbol_dir=tmp_path,
        stub=stub,
        market_input_revision="market-newer",
    )

    assert current is not None
    assert [segment["idx"] for segment in current["segments"]] == [10, 11]
    assert stale is None

    full = resolve_native_evidence(
        terminal_source=source,
        klines=rows,
        base_level="1M",
        symbol_dir=tmp_path,
        stub=stub,
        market_input_revision="market-current",
        min_segments=2,
        preserve_full_current=True,
    )
    assert full is source


def test_native_evidence_cache_keeps_target_bounded_window(tmp_path: Path) -> None:
    rows = _rows(10)
    source = _native_source()
    # Add two earlier, valid segments so the selected cache is wider than the
    # ordinary two-segment minimum.
    source["segments"] = [
        {
            "idx": 8,
            "begin_bar_idx": 0,
            "end_bar_idx": 1,
            "t1": _stamp(0),
            "t2": _stamp(1),
            "constituent_stroke_indices": [-2],
        },
        {
            "idx": 9,
            "begin_bar_idx": 1,
            "end_bar_idx": 2,
            "t1": _stamp(1),
            "t2": _stamp(2),
            "constituent_stroke_indices": [-1],
        },
        *source["segments"],
    ]
    source["strokes"] = [
        {
            "idx": -2,
            "begin_bar_idx": 0,
            "end_bar_idx": 1,
            "t1": _stamp(0),
            "t2": _stamp(1),
        },
        {
            "idx": -1,
            "begin_bar_idx": 1,
            "end_bar_idx": 2,
            "t1": _stamp(1),
            "t2": _stamp(2),
        },
        *source["strokes"],
    ]
    stub = "XAUUSD_KL_TYPE_K_1M"
    state_path = tmp_path / f"{stub}_bsp_online_state.json"
    cached = cached_native_evidence(
        source,
        "market-current",
        min_segments=2,
        earliest_time=_stamp(0),
    )
    assert cached["selection"] == {
        "min_segments": 2,
        "earliest_time": _stamp(0),
        "segment_count": 4,
    }
    state_path.write_text(
        json.dumps({"cached_native_evidence": cached}),
        encoding="utf-8",
    )

    current = resolve_native_evidence(
        terminal_source=None,
        klines=rows,
        base_level="1M",
        symbol_dir=tmp_path,
        stub=stub,
        market_input_revision="market-current",
        min_segments=2,
    )

    assert current is not None
    assert [segment["idx"] for segment in current["segments"]] == [8, 9, 10, 11]
    assert [stroke["idx"] for stroke in current["strokes"]] == [-2, -1, 0, 1, 2, 3, 4, 5]


def _clock(minute: int) -> dict:
    return {
        "as_of_bar_seq": minute,
        "as_of_bar_close_time": _stamp(minute),
        "generation_seq": minute,
        "snapshot_revision": f"prefix-{minute}",
        "rules_revision": LIVE_NESTING_RULES_REVISION,
    }


def _observation(side: str) -> dict:
    buy = side == "buy"
    code = "1B" if buy else "1S"
    return {
        "observation_id": f"whole-parent-{side}",
        "bsp_code": code,
        "side": side,
        "pivot_time": _stamp(0),
        "pivot_price": 100.0,
        "trigger_price": 101.0 if buy else 99.0,
        "center": {"zd": 95.0, "zg": 105.0},
        "center_root_indices": [1, 2, 3],
        "terminal_l0_root_indices": [7],
        "terminal_geometry": {"t1": _stamp(-6), "t2": _stamp(0), "p2": 100.0},
        "evidence_complete_time": _stamp(1),
        "status": "POSITIONING_READY",
        "formal_bsp": False,
        "execution_allowed": False,
    }


def _payload(side: str, *, native_ended: bool = False) -> dict:
    obs = _observation(side)
    payload = {
        "status": "ok",
        "observations": [obs],
        "evaluations": [obs],
        "internal_evaluations": [],
    }
    if native_ended:
        payload["internal_evaluations"] = [
            {
                "native_segment_end": {
                    "confirmed": True,
                    "root_l0_indices": [7],
                    "t1": _stamp(-6),
                    "t2": _stamp(0),
                    "p2": 100.0,
                }
            }
        ]
    return payload


def _safe_rows(end: int, side: str = "buy") -> list[dict]:
    low, high = ((100.0, 101.0) if side == "buy" else (99.0, 100.0))
    return [
        {
            "time": _stamp(idx),
            "open": 100.0,
            "high": high,
            "low": low,
            "close": 100.0,
            "volume": 1.0,
        }
        for idx in range(1, end + 1)
    ]


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_first_hint_and_48_closed_bar_expiry_are_symmetric(side: str) -> None:
    state = observe_live_nesting_positioning(payload={"status": "ok"}, clock=_clock(0))
    state = observe_live_nesting_positioning(
        payload=_payload(side), clock=_clock(1), previous_state=state, klines=_safe_rows(1, side)
    )
    assert len(state["new_alerts"]) == 1
    assert state["alerts"][0]["first_hint_time"] == _stamp(1)
    identity = f"whole-parent-{side}"

    state = observe_live_nesting_positioning(
        payload=_payload(side), clock=_clock(48), previous_state=state, klines=_safe_rows(48, side)
    )
    assert state["records"][identity]["status"] == "ACTIVE"
    state = observe_live_nesting_positioning(
        payload=_payload(side), clock=_clock(49), previous_state=state, klines=_safe_rows(49, side)
    )
    assert state["records"][identity]["status"] == "EXPIRED"
    assert state["records"][identity]["status_reason"] == "candidate_age_exceeded_48_closed_bars"


@pytest.mark.parametrize(
    ("side", "break_row"),
    [
        ("buy", {"low": 99.0, "high": 100.5}),
        ("sell", {"low": 99.5, "high": 101.0}),
    ],
)
def test_new_extreme_withdraws_live_hint(side: str, break_row: dict) -> None:
    state = observe_live_nesting_positioning(payload={"status": "ok"}, clock=_clock(0))
    state = observe_live_nesting_positioning(
        payload=_payload(side), clock=_clock(1), previous_state=state, klines=_safe_rows(1)
    )
    row = {**_safe_rows(2)[-1], **break_row}
    state = observe_live_nesting_positioning(
        payload=_payload(side), clock=_clock(2), previous_state=state, klines=[row]
    )
    record = state["records"][f"whole-parent-{side}"]
    assert record["status"] == "INVALIDATED"
    assert record["status_reason"] == "positioning_extreme_broken"
    assert state["alerts"][0]["formal_bsp"] is False


def test_native_segment_end_is_not_formal_bsp_confirmation() -> None:
    state = observe_live_nesting_positioning(payload={"status": "ok"}, clock=_clock(0))
    state = observe_live_nesting_positioning(
        payload=_payload("buy"), clock=_clock(1), previous_state=state, klines=_safe_rows(1)
    )
    state = observe_live_nesting_positioning(
        payload=_payload("buy", native_ended=True),
        clock=_clock(2),
        previous_state=state,
        klines=_safe_rows(2),
    )

    record = state["records"]["whole-parent-buy"]
    assert record["status"] == "NATIVE_SEGMENT_ENDED"
    assert record["status_reason"] == "native_parent_end_confirmed_formal_BSP_pending"
    assert record["issued"]["formal_bsp"] is False
    assert state["formal_bsp"] is state["execution_allowed"] is False


def test_old_fractal_alerts_only_on_current_watch_to_ready_transition() -> None:
    ready = _observation("buy")
    ready["evidence_complete_time"] = _stamp(-1)
    watch = {**ready, "status": "WATCH"}

    state = observe_live_nesting_positioning(
        payload={"status": "ok", "observations": [], "evaluations": [watch]},
        clock=_clock(0),
    )
    state = observe_live_nesting_positioning(
        payload={"status": "ok", "observations": [ready], "evaluations": [ready]},
        clock=_clock(1),
        previous_state=state,
        klines=_safe_rows(1),
    )
    assert len(state["new_alerts"]) == 1
    assert state["new_alerts"][0]["first_hint_time"] == _stamp(1)
    assert state["records"]["whole-parent-buy"]["status_reason"] == (
        "whole_parent_divergence_and_fractal_first_observed"
    )

    warmup_ready = observe_live_nesting_positioning(
        payload={"status": "ok", "observations": [ready], "evaluations": [ready]},
        clock=_clock(0),
    )
    warmup_ready = observe_live_nesting_positioning(
        payload={"status": "ok", "observations": [ready], "evaluations": [ready]},
        clock=_clock(1),
        previous_state=warmup_ready,
        klines=_safe_rows(1),
    )
    assert warmup_ready["alerts"] == []


def _formal_event(side: str) -> dict:
    return {
        "bsp_code": "1B" if side == "buy" else "1S",
        "side": side,
        "event_time": _stamp(0),
        "event_price": 100.0,
        "event_revision": "formal-current-prefix",
        "center": {"core_root_l0_segment_indices": [1, 2, 3]},
        "critical_leg": {"root_l0_segment_indices": [7]},
    }


def test_unavailable_payload_cannot_issue_or_formally_upgrade_retained_rows() -> None:
    retained = _payload("buy")
    retained["status"] = "unavailable"

    warmup = observe_live_nesting_positioning(payload={"status": "ok"}, clock=_clock(0))
    unavailable = observe_live_nesting_positioning(
        payload=retained,
        clock=_clock(1),
        previous_state=warmup,
        klines=_safe_rows(1),
        formal_events=[_formal_event("buy")],
    )
    assert unavailable["alerts"] == []
    assert unavailable["records"] == {}
    assert unavailable["observation_status"] == "blocked"

    active = observe_live_nesting_positioning(
        payload=_payload("buy"),
        clock=_clock(1),
        previous_state=warmup,
        klines=_safe_rows(1),
    )
    blocked = observe_live_nesting_positioning(
        payload=retained,
        clock=_clock(2),
        previous_state=active,
        klines=_safe_rows(2),
        formal_events=[_formal_event("buy")],
    )
    assert blocked["records"]["whole-parent-buy"]["status"] == "UNKNOWN"
    assert blocked["records"]["whole-parent-buy"]["status_reason"] == "current_native_source_unavailable"
    assert blocked["formal_bsp"] is blocked["execution_allowed"] is False


def test_native_segment_end_survives_unavailable_and_warmup_but_not_risk_limits() -> None:
    state = observe_live_nesting_positioning(payload={"status": "ok"}, clock=_clock(0))
    state = observe_live_nesting_positioning(
        payload=_payload("buy"), clock=_clock(1), previous_state=state, klines=_safe_rows(1)
    )
    ended = observe_live_nesting_positioning(
        payload=_payload("buy", native_ended=True),
        clock=_clock(2),
        previous_state=state,
        klines=_safe_rows(2),
    )
    assert ended["records"]["whole-parent-buy"]["status"] == "NATIVE_SEGMENT_ENDED"

    unavailable_payload = {**_payload("buy"), "status": "unavailable"}
    unavailable = observe_live_nesting_positioning(
        payload=unavailable_payload,
        clock=_clock(3),
        previous_state=deepcopy(ended),
        klines=_safe_rows(3),
        formal_events=[_formal_event("buy")],
    )
    assert unavailable["records"]["whole-parent-buy"]["status"] == "NATIVE_SEGMENT_ENDED"

    changed_clock = {**_clock(4), "rules_revision": "changed-source-policy"}
    warmup = observe_live_nesting_positioning(
        payload=_payload("buy"),
        clock=changed_clock,
        previous_state=unavailable,
        klines=_safe_rows(4),
    )
    assert warmup["records"]["whole-parent-buy"]["status"] == "NATIVE_SEGMENT_ENDED"

    broken_row = {**_safe_rows(5)[-1], "low": 99.0}
    broken = observe_live_nesting_positioning(
        payload=_payload("buy"),
        clock=_clock(5),
        previous_state=warmup,
        klines=[broken_row],
    )
    assert broken["records"]["whole-parent-buy"]["status"] == "INVALIDATED"

    expired = observe_live_nesting_positioning(
        payload=unavailable_payload,
        clock=_clock(49),
        previous_state=deepcopy(ended),
        klines=_safe_rows(49),
    )
    assert expired["records"]["whole-parent-buy"]["status"] == "EXPIRED"


def test_identity_first_appearing_ready_uses_current_discovery_time() -> None:
    state = observe_live_nesting_positioning(
        payload={"status": "ok", "observations": [], "evaluations": []},
        clock=_clock(0),
    )
    ready = _observation("buy")
    ready["evidence_complete_time"] = _stamp(-1)
    state = observe_live_nesting_positioning(
        payload={"status": "ok", "observations": [ready], "evaluations": [ready]},
        clock=_clock(1),
        previous_state=state,
        klines=_safe_rows(1),
    )
    assert len(state["new_alerts"]) == 1
    assert state["new_alerts"][0]["first_hint_time"] == _stamp(1)
    assert state["new_alerts"][0]["evidence_complete_time"] == _stamp(-1)


def test_three_buy_success_uses_real_whole_parent_core(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the 3B success branch without replacing the internal builder/analyzer."""
    from chan_bsp.online import l0_internal
    from chan_recursive_engine.signals import macd_divergence

    rows = _rows(130)
    down_prices = [
        1.03999, 1.03847, 1.03896, 1.03843, 1.03985,
        1.03884, 1.03926, 1.03762, 1.03808, 1.03687,
        1.03742, 1.03645, 1.03855, 1.03764, 1.03794,
        1.03643, 1.03719, 1.03494, 1.03645, 1.03413,
    ]
    scale = 12.0 / (down_prices[0] - down_prices[-1])
    prices = [98.0 + (value - down_prices[-1]) * scale for value in down_prices]
    pen_times = list(range(70, 110, 2))
    strokes = []
    for idx, (left, right) in enumerate(zip(prices, prices[1:])):
        direction = "down" if idx % 2 == 0 else "up"
        begin, end = pen_times[idx], pen_times[idx + 1]
        strokes.append(
            {
                "idx": idx,
                "begin_bar_idx": begin,
                "end_bar_idx": end,
                "direction": direction,
                "t1": _stamp(begin),
                "t2": _stamp(end),
                "p1": left,
                "p2": right,
                "is_sure": True,
                "is_virtual": False,
            }
        )
        begin_key = "high" if direction == "down" else "low"
        end_key = "low" if direction == "down" else "high"
        rows[begin][begin_key] = left
        rows[end][end_key] = right

    target = {
        "idx": 42,
        "begin_bar_idx": 70,
        "end_bar_idx": 108,
        "direction": "down",
        "t1": _stamp(70),
        "t2": _stamp(108),
        "p1": prices[0],
        "p2": prices[-1],
        "is_sure": False,
        "constituent_stroke_indices": list(range(19)),
        "source_root_l0_segment_indices": [7],
    }
    fractal = {
        "idx": 9,
        "type": "bottom",
        "confirmed": True,
        "formed_at_bar_idx": 110,
        "left": {
            "raw_begin_bar_idx": 107,
            "raw_end_bar_idx": 107,
            "time_begin": _stamp(107),
            "time_end": _stamp(107),
        },
        "middle": {
            "raw_begin_bar_idx": 108,
            "raw_end_bar_idx": 108,
            "time_begin": _stamp(108),
            "time_end": _stamp(108),
            "low": prices[-1],
        },
        "right": {
            "raw_begin_bar_idx": 109,
            "raw_end_bar_idx": 110,
            "time_begin": _stamp(109),
            "time_end": _stamp(110),
        },
    }
    terminal_source = {
        "schema_version": 1,
        "as_of_bar_time": _stamp(129),
        "as_of_close_time": _stamp(130),
        "segments": [target],
        "strokes": strokes,
        "fractals": [fractal],
    }

    def atom(idx, direction, start, end, p1, p2, sure=True):
        return {
            "idx": idx,
            "direction": direction,
            "dir": direction.upper(),
            "t1": _stamp(start),
            "t2": _stamp(end),
            "p1": p1,
            "p2": p2,
            "is_sure": sure,
            "source_root_l0_segment_indices": [idx],
        }

    atoms = [
        atom(1, "down", 0, 20, 95.0, 80.0),
        atom(2, "up", 20, 40, 80.0, 100.0),
        atom(3, "down", 40, 60, 100.0, 85.0),
        atom(4, "up", 60, 64, 85.0, 120.0),
        atom(5, "down", 64, 68, 120.0, 100.0),
        atom(6, "up", 68, 70, 100.0, prices[0]),
        atom(7, "down", 70, 108, prices[0], prices[-1], sure=False),
    ]
    l1 = [dict(row) for row in atoms[:3]]
    owner = {
        "final_unit_id": 77,
        "completion_state": "forming",
        "unit_type": "boundary_pending",
        "is_sure": False,
        "boundary_pending_side": "suffix",
        "forming_kind": "raw_pending",
        "unresolved_reason": "rightmost_walk_still_forming",
        "direction": "down",
        "segment_indices": list(range(1, 8)),
        "forming_center_observations": [
            {
                "center_id": 1,
                "segment_indices": [1, 2, 3],
                "core_segment_indices": [1, 2, 3],
                "core_start_seg_idx": 1,
                "end_seg_idx": 3,
                "zd": 110.0,
                "zg": 115.0,
            },
            {
                "center_id": 2,
                "segment_indices": [4, 5, 6],
                "core_segment_indices": [4, 5, 6],
                "core_start_seg_idx": 4,
                "end_seg_idx": 6,
                "leave_seg_idx": 7,
                "zd": 100.0,
                "zg": 105.0,
            },
        ],
    }
    bundle = {
        "levels": {
            "L0": {"segments": atoms[:-1], "watch_segments": atoms},
            "L1": {"segments": l1, "watch_segments": l1},
        },
        "centers_by_level": {"L1": []},
        "watch_centers_by_level": {
            "L1": [
                {
                    "center_id": 10,
                    "core_segment_indices": [1, 2, 3],
                    "segment_indices": [1, 2, 3],
                    "end_seg_idx": 3,
                    "zd": 85.0,
                    "zg": 90.0,
                }
            ]
        },
        "analysis_report": {
            "levels": [{"level": "L0", "payload": {"segments": atoms, "final_units": [owner]}}]
        },
    }

    terminal_area = 1.0

    def metrics(*, segments, **_kwargs):
        result = {}
        for segment in segments:
            idx = int(segment["idx"])
            native_ids = tuple(segment.get("native_stroke_indices") or [])
            if native_ids:
                area = {
                    (6, 7, 8): 3.0,
                    (12, 13, 14): 2.0,
                    (18,): terminal_area,
                }[native_ids]
            else:
                area = 1.8 if idx in {2, 7} else 2.2
            result[idx] = {
                "positive_area": 0.0,
                "negative_area": area,
                "bar_count": 10,
                "dif_low": -1.0,
                "dea_low": -1.0,
                "segment_t1": segment["t1"],
                "segment_t2": segment["t2"],
                "source_root_l0_segment_indices": list(
                    segment.get("source_root_l0_segment_indices") or []
                ),
                "macd_revision": "same-closed-prefix",
            }
        return result

    monkeypatch.setattr(internal_prediction, "build_segment_macd_metrics_by_idx", metrics)
    monkeypatch.setattr(l0_internal, "build_segment_macd_metrics_by_idx", metrics)
    monkeypatch.setattr(macd_divergence, "build_segment_macd_metrics_by_idx", metrics)
    macd_rows = [
        {"time_key": row["time"], "macd": 0.0, "dif": 0.0, "dea": 0.0}
        for row in rows
    ]

    payload = build_live_nesting_observations(
        bundle=bundle,
        terminal_source=terminal_source,
        klines=rows,
        l0_metrics={},
        macd_rows=macd_rows,
        symbol="XAUUSD",
        base_level="1M",
    )

    assert payload["status"] == "ok", payload
    three_buy = [row for row in payload["observations"] if row["bsp_code"] == "3B"]
    assert len(three_buy) == 1, payload
    observation = three_buy[0]
    assert observation["status"] == "POSITIONING_READY"
    assert observation["formal_bsp"] is observation["execution_allowed"] is False
    assert observation["pen_count"] == 19
    assert observation["internal_evidence"]["source_stroke_count"] == 19
    assert observation["internal_evidence"]["whole_parent_exact_once"] is True
    assert observation["internal_evidence"]["qualified"] is True
    assert observation["internal_evidence"]["terminal_qualified"] is True

    terminal_area = 4.0
    historical_only = build_live_nesting_observations(
        bundle=bundle,
        terminal_source=terminal_source,
        klines=rows,
        l0_metrics={},
        macd_rows=macd_rows,
        symbol="XAUUSD",
        base_level="1M",
    )
    assert not [row for row in historical_only["observations"] if row["bsp_code"] == "3B"]
    internal = historical_only["internal_evaluations"][0]["internal_evidence"]
    assert internal["historical_divergence"] is True
    assert internal["terminal_qualified"] is internal["qualified"] is False
