"""Targeted tests for Ver9 Right-Edge 3-Dimension Live BSP Generator."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "rust_core" / "src", ROOT / "delivery" / "src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from chan_bsp.live_generator import generate_live_bsp_snapshot, project_live_snapshot_to_mt5_lanes
from mt5_sync_support.native_evidence import (
    compact_native_source,
    select_right_edge_native_source,
)


def _ts(minute_offset: int) -> str:
    dt = datetime(2026, 12, 1, 0, 0, 0) + timedelta(minutes=minute_offset)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _forming_l2(start_min, end_min, p1, p2, first_idx):
    direction = "up" if p2 > p1 else "down"
    return {
        "segments": [{"idx": 1, "t1": _ts(start_min - 10), "t2": _ts(start_min),
                      "p1": p1 + (10 if direction == "up" else -10), "p2": p1,
                      "direction": "down" if direction == "up" else "up", "is_sure": True}],
        "preview_segments": [{"idx": 2, "t1": _ts(start_min), "t2": _ts(end_min),
                              "p1": p1, "p2": p2, "is_sure": False,
                              "direction": direction, "source_start_segment_idx": first_idx}],
    }


def _synthetic_klines_and_macd(n: int = 120, *, base: float = 100.0, hist_fn=None):
    klines = []
    macd_rows = []
    for i in range(n):
        t = _ts(i)
        c = base + (i % 5) * 0.1
        klines.append(
            {
                "time": t,
                "open": c,
                "high": c + 0.5,
                "low": c - 0.5,
                "close": c,
                "volume": 100.0,
            }
        )
        h = hist_fn(i) if hist_fn is not None else -1.0
        macd_rows.append(
            {
                "time": t,
                "close": c,
                "dif": h * 1.2,
                "dea": h * 0.7,
                "macd": h,
            }
        )
    return klines, macd_rows


def _make_terminal_source(last_bar_idx: int, *, side: str, stroke_diverged: bool = True):
    # 3 strokes inside terminal L0 leg, ending with a turn and confirmed fractal
    if side == "buy":
        strokes = [
            {"idx": 1, "t1": _ts(80), "t2": _ts(92), "p1": 94.0, "p2": 90.0, "direction": "down", "is_sure": True, "begin_bar_idx": 80, "end_bar_idx": 92},
            {"idx": 2, "t1": _ts(92), "t2": _ts(98), "p1": 90.0, "p2": 92.0, "direction": "up", "is_sure": True, "begin_bar_idx": 92, "end_bar_idx": 98},
            {"idx": 3, "t1": _ts(98), "t2": _ts(110), "p1": 92.0, "p2": 89.0, "direction": "down", "is_sure": True, "begin_bar_idx": 98, "end_bar_idx": 110},
            {"idx": 4, "t1": _ts(110), "t2": _ts(last_bar_idx), "p1": 89.0, "p2": 91.2, "direction": "up", "is_sure": False, "begin_bar_idx": 110, "end_bar_idx": last_bar_idx},
        ]
        fractals = [
            {
                "idx": 10,
                "type": "bottom",
                "confirmed": True,
                "formed_at_bar_idx": last_bar_idx,
                "formed_at_time": _ts(last_bar_idx + 1),
                "left": {"time_begin": _ts(last_bar_idx - 1)},
                "middle": {"low": 89.0, "high": 90.0, "time_begin": _ts(last_bar_idx), "time_end": _ts(last_bar_idx)},
            }
        ]
    else:
        strokes = [
            {"idx": 1, "t1": _ts(80), "t2": _ts(92), "p1": 106.0, "p2": 110.0, "direction": "up", "is_sure": True, "begin_bar_idx": 80, "end_bar_idx": 92},
            {"idx": 2, "t1": _ts(92), "t2": _ts(98), "p1": 110.0, "p2": 108.0, "direction": "down", "is_sure": True, "begin_bar_idx": 92, "end_bar_idx": 98},
            {"idx": 3, "t1": _ts(98), "t2": _ts(110), "p1": 108.0, "p2": 111.0, "direction": "up", "is_sure": True, "begin_bar_idx": 98, "end_bar_idx": 110},
            {"idx": 4, "t1": _ts(110), "t2": _ts(last_bar_idx), "p1": 111.0, "p2": 109.0, "direction": "down", "is_sure": False, "begin_bar_idx": 110, "end_bar_idx": last_bar_idx},
        ]
        fractals = [
            {
                "idx": 10,
                "type": "top",
                "confirmed": True,
                "formed_at_bar_idx": last_bar_idx,
                "formed_at_time": _ts(last_bar_idx + 1),
                "left": {"time_begin": _ts(last_bar_idx - 1)},
                "middle": {"low": 110.0, "high": 111.0, "time_begin": _ts(last_bar_idx), "time_end": _ts(last_bar_idx)},
            }
        ]
    return {
        "schema_version": 1,
        "as_of_bar_time": _ts(last_bar_idx),
        "as_of_close_time": _ts(last_bar_idx + 1),
        "segments": [
            {"idx": 1, "t1": _ts(80), "t2": _ts(last_bar_idx), "p1": strokes[0]["p1"], "p2": strokes[-1]["p2"], "direction": "down" if side == "buy" else "up", "constituent_stroke_indices": [1, 2, 3, 4], "begin_bar_idx": 80, "end_bar_idx": last_bar_idx}
        ],
        "strokes": strokes if stroke_diverged else strokes[:1],
        "fractals": fractals,
    }


def _two_center_down_inputs(*, reference_hist=-12.0, short=False):
    # Hist: strong negative on prev L0 (60..74) and prev stroke (80..92),
    # much weaker negative on terminal L0 (80..115) and terminal stroke (98..110),
    # rolling up on last bars (115..119).
    def hist_fn(i: int) -> float:
        if 40 <= i <= 55:
            return reference_hist  # connecting leg between center A and B
        if 60 <= i <= 74:
            return -4.0  # prev L0 down inside active L1
        if 80 <= i <= 92:
            return -2.2  # prev stroke down inside terminal L0
        if 98 <= i <= 110:
            return -0.7  # terminal stroke down (shrinking!)
        if i >= 115:
            return -0.2 + (i - 115) * 0.08  # rolling up
        return -0.3

    klines, macd_rows = _synthetic_klines_and_macd(120, base=91.0, hist_fn=hist_fn)
    bundle = {
        "levels": {
            "L2": _forming_l2(0, 110, 130, 89, 1),
            "L1": {
                "segments": [
                    {"idx": 1, "t1": _ts(0), "t2": _ts(15), "p1": 130.0, "p2": 115.0, "direction": "down", "is_sure": True},
                    {"idx": 2, "t1": _ts(15), "t2": _ts(25), "p1": 115.0, "p2": 122.0, "direction": "up", "is_sure": True},
                    {"idx": 3, "t1": _ts(25), "t2": _ts(35), "p1": 122.0, "p2": 114.0, "direction": "down", "is_sure": True},
                    {"idx": 4, "t1": _ts(35), "t2": _ts(40), "p1": 114.0, "p2": 120.0, "direction": "up", "is_sure": True},
                    {"idx": 5, "t1": _ts(40), "t2": _ts(50), "p1": 120.0, "p2": 100.0, "direction": "down", "is_sure": True},
                    {"idx": 6, "t1": _ts(50), "t2": _ts(54), "p1": 100.0, "p2": 105.0, "direction": "up", "is_sure": True},
                    {"idx": 7, "t1": _ts(54), "t2": _ts(57), "p1": 105.0, "p2": 99.0, "direction": "down", "is_sure": True},
                    {"idx": 8, "t1": _ts(57), "t2": _ts(60), "p1": 99.0, "p2": 104.0, "direction": "up", "is_sure": True},
                ],
                "preview_segments": [
                    {"idx": 9, "name": "pending_L1", "t1": _ts(60), "t2": _ts(119), "p1": 104.0, "p2": 89.0, "low": 89.0, "high": 104.0, "direction": "down", "is_sure": False, "source_start_segment_idx": 101},
                ],
            },
            "L0": {
                "segments": [
                    {"idx": 101, "t1": _ts(60), "t2": _ts(74), "p1": 104.0, "p2": 93.0, "low": 93.0, "high": 104.0, "direction": "down", "is_sure": True},
                    {"idx": 102, "t1": _ts(74), "t2": _ts(80), "p1": 93.0, "p2": 96.0, "low": 93.0, "high": 96.0, "direction": "up", "is_sure": True},
                ],
                "preview_segments": [
                    {"idx": 103, "t1": _ts(80), "t2": _ts(119), "p1": 96.0, "p2": 89.0, "low": 89.0, "high": 96.0, "direction": "down", "is_sure": False},
                ],
            },
        },
        "centers_by_level": {
            "L1": [
                {"name": "L1C_1", "center_idx": 1, "start_seg_idx": 2, "end_seg_idx": 4, "start_time": _ts(15), "end_time": _ts(40), "zd": 115.0, "zg": 120.0, "dd": 114.0, "gg": 122.0, "segment_count": 3, "parent_segment_idx": 1, "parent_direction": "down", "is_sure": True},
                {"name": "L1C_2", "center_idx": 2, "start_seg_idx": 6, "end_seg_idx": 8, "start_time": _ts(50), "end_time": _ts(60), "zd": 100.0, "zg": 104.0, "dd": 99.0, "gg": 105.0, "segment_count": 3, "parent_segment_idx": 1, "parent_direction": "down", "is_sure": True},
            ]
        },
    }

    if not short:
        # Two distinct centers inside the final decline. The first rebound
        # stays below the outer center's lower boundary at 100.
        times = [60, 61, 62, 63, 64, 74, 76, 78, 80, 119]
        prices = [104, 97, 99, 96.8, 98, 93, 96, 92, 94, 89]
        legs = [dict(idx=101+i, t1=_ts(times[i]), t2=_ts(times[i+1]), p1=a, p2=b,
                     low=min(a,b), high=max(a,b), direction="down" if a>b else "up", is_sure=i<8)
                for i,(a,b) in enumerate(zip(prices,prices[1:]))]
        bundle["levels"]["L0"] = dict(segments=legs[:-1], preview_segments=legs[-1:])
    return bundle, klines, macd_rows


@pytest.mark.parametrize("variation", ["short", "one", "touch", "wick", "bar_wick"])
def test_first_needs_two_inner_centers_and_a_return_outside_b(variation):
    b, bars, macd = _two_center_down_inputs(short=variation=="short")
    children = b["levels"]["L0"]["segments"]
    if variation == "one":
        del children[:4]
        children[0].update(t1=_ts(60), p1=104, high=104)
        for i, r in enumerate(children + b["levels"]["L0"]["preview_segments"]):
            r["idx"] = 101+i
    if variation in ("touch", "wick"):
        children[1]["high"] = 100 if variation=="touch" else 101
    if variation == "bar_wick":
        bars[62]["high"] = 100
    snap = generate_live_bsp_snapshot(bundle=b, klines=bars, prebuilt_macd_rows=macd,
                                       terminal_source=_make_terminal_source(119, side="buy"))
    assert snap["dimension_3_interval_nesting"]["steps"][2]["status"] == "PASS"
    assert snap["dimension_2_bsp_expectation"]["primary"]["stage"] == "DIVERGENCE_WARNING"
    assert not snap["expectation_first_anchors"]
    assert not project_live_snapshot_to_mt5_lanes(snap)["markers"]


@pytest.mark.parametrize("sell", [False, True])
def test_two_centers_need_not_repeat_the_outer_trend_but_must_hold_b(sell):
    from chan_bsp.live_generator.nesting import _first_departure_check, _strict_inner_step

    prices = [104,97,99,96.8,98,97,99,96.8,98,97,99,93,97.8,92,97.5,89]
    if sell:
        prices = [220-x for x in prices]
    legs = [dict(t1=_ts(i), t2=_ts(i+1), p1=a, p2=b, is_sure=i<14)
            for i,(a,b) in enumerate(zip(prices,prices[1:]))]
    bars, macd = _synthetic_klines_and_macd(16, base=128 if sell else 91,
        hist_fn=lambda i: (1 if sell else -1)*(5 if i in (10,11) else 1))
    step = _strict_inner_step(legs, direction="up" if sell else "down", macd_rows=macd, unit_label="L0")
    assert step["status"] == "PASS" and step["evidence"]["l0_regime"] == "CENTER_EXPANSION"
    candidate = dict(bsp_type="1S" if sell else "1B", _reference_center={"zd":100,"zg":120})
    proof, _ = _first_departure_check(candidate, legs, step, bars)
    assert proof["inner_centers"] == 2 and proof["passed"]
    legs[1]["low" if sell else "high"] = 120 if sell else 100
    assert not _first_departure_check(candidate, legs, step, bars)[0]["passed"]


@pytest.mark.parametrize("missing", ["shrink", "zero_axis", "macd_data"])
def test_strict_l0_cannot_replace_l1_trend_divergence(missing):
    bundle, klines, rows = _two_center_down_inputs(reference_hist=-5.0 if missing == "shrink" else -12.0)
    if missing == "zero_axis":
        for row in rows[50:61]:
            row.update(dif=-14.4, dea=-8.4)
    if missing == "macd_data":
        rows[48]["macd"] = None
    snap = generate_live_bsp_snapshot(
        bundle=bundle, klines=klines, prebuilt_macd_rows=rows,
        terminal_source=_make_terminal_source(119, side="buy"),
    )
    _, outer, inner, _, fractal = snap["dimension_3_interval_nesting"]["steps"]
    assert inner["status"] == fractal["status"] == "PASS"
    if missing == "zero_axis":
        assert not outer["evidence"]["center_zero_axis_pullback"]["passed"]
        assert snap["dimension_2_bsp_expectation"]["primary"]["stage"] == "TRIGGERED"
        return
    assert outer["status"] != "PASS"
    assert snap["dimension_2_bsp_expectation"]["primary"]["stage"] == "DIVERGENCE_WARNING"
    assert not snap["expectation_first_anchors"]
    assert not project_live_snapshot_to_mt5_lanes(snap)["markers"]


def test_last_histogram_tick_is_not_an_extra_delay():
    bundle, bars, rows = _two_center_down_inputs()
    rows[-1]["macd"] = rows[-2]["macd"] - .01
    result = generate_live_bsp_snapshot(bundle=bundle, klines=bars, prebuilt_macd_rows=rows,
                                       terminal_source=_make_terminal_source(119, side="buy"))
    fifth = result["dimension_3_interval_nesting"]["steps"][-1]
    assert not fifth["evidence"]["macd_rolling"]
    assert fifth["status"] == "PASS"
    assert result["expectation_first_anchors"]["1B"]["price"] == 89


def test_first_confirmed_at_current_close_can_seed_first_pullback_only_from_that_close():
    bundle, bars, rows = _two_center_down_inputs()
    native = _make_terminal_source(119, side="buy")
    fractal = native["fractals"][0]
    fractal.update(formed_at_time=_ts(120), formed_at_bar_idx=119)
    fractal["left"]["time_begin"] = _ts(117)
    fractal["middle"].update(time_begin=_ts(119), time_end=_ts(119))
    snap = generate_live_bsp_snapshot(
        bundle=bundle, klines=bars, terminal_source=native, base_level="1M", prebuilt_macd_rows=rows,
    )
    assert snap["dimension_2_bsp_expectation"]["primary"]["stage"] == "TRIGGERED"
    assert snap["expectation_first_anchors"]["1B"]["observed_at"] == _ts(120)
    fractal["formed_at_time"] = _ts(121)
    future = generate_live_bsp_snapshot(
        bundle=bundle, klines=bars, terminal_source=native, base_level="1M", prebuilt_macd_rows=rows,
    )
    assert not future["expectation_first_anchors"]
    assert not project_live_snapshot_to_mt5_lanes(future)["markers"]


def test_formal_trigger_prefers_exact_endpoint_fractal_over_later_unmatched_fractal():
    bundle, bars, rows = _two_center_down_inputs()
    native = _make_terminal_source(119, side="buy")
    native["fractals"].append({
        "idx": 11, "type": "bottom", "confirmed": True,
        "formed_at_bar_idx": 119, "formed_at_time": _ts(120),
        "left": {"time_begin": _ts(117)},
        "middle": {"low": 90.0, "high": 90.5, "time_begin": _ts(118), "time_end": _ts(118)},
    })
    snap = generate_live_bsp_snapshot(
        bundle=bundle, klines=bars, terminal_source=native, base_level="1M", prebuilt_macd_rows=rows,
    )
    step5 = snap["dimension_3_interval_nesting"]["steps"][4]
    assert step5["evidence"]["endpoint_matched"] is True
    assert step5["evidence"]["matched_fractal"]["price"] == 89.0
    assert snap["dimension_2_bsp_expectation"]["primary"]["stage"] == "TRIGGERED"

    native["fractals"] = native["fractals"][-1:]
    unmatched = generate_live_bsp_snapshot(
        bundle=bundle, klines=bars, terminal_source=native, base_level="1M", prebuilt_macd_rows=rows,
    )
    assert unmatched["dimension_3_interval_nesting"]["steps"][4]["evidence"]["endpoint_matched"] is False
    assert unmatched["dimension_2_bsp_expectation"]["primary"]["stage"] != "TRIGGERED"


def test_open_l2_uses_selected_confirmed_l1_members_and_global_preview_indices():
    from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
    from chan_recursive_engine.pipeline.same_level_delivery import (
        _mt5_center_payload, _rescan_centers_within_official_boundary_pending_parent, _watch_center,
    )

    bundle, bars, rows = _two_center_down_inputs()
    l1, l2 = (bundle["levels"][k] for k in ("L1", "L2"))
    for seg in l1["segments"]:
        seg["idx"] += 100
        seg["source_root_l0_segment_indices"] = [seg["idx"]]
        seg.update(low=min(seg["p1"], seg["p2"]), high=max(seg["p1"], seg["p2"]))
    l1["preview_segments"][0].pop("idx")
    l2["segments"][0]["idx"] = 38
    l2["preview_segments"][0].pop("idx")
    l2["preview_segments"][0]["source_start_segment_idx"] = 101
    unit = dict(final_unit_id=38, unit_type="boundary_pending", boundary_pending_side="suffix",
                segment_indices=list(range(101, 109)), direction="down", forming_kind="raw_pending")
    raw = _rescan_centers_within_official_boundary_pending_parent(
        source_level="L1", parent_level="L2", source_segments=l1["segments"],
        final_parent_segments=l2["segments"], center_id_offset=0,
        level_payload=dict(rule_version=RULE_VERSION, rules={"endpoint_policy": "legacy_compatible"}, final_units=[unit]),
    )
    selected = [_watch_center(c, reason="official_boundary_pending_parent") for c in raw]
    assert len(selected) == 2 and all(not c["is_sure"] for c in selected)
    bundle["centers_by_level"] = {"L1": []}
    bundle["watch_centers_by_level"] = {"L1": selected}
    bundle["mt5_centers_by_level"] = {"L1": _mt5_center_payload(
        [], preview_centers=selected, level="L1", symbol="TEST", base_level="1M",
        level_segments=[], watch_level_segments=l1["segments"], generated_at=_ts(119),
    )}

    def snapshot():
        return generate_live_bsp_snapshot(bundle=bundle, klines=bars, prebuilt_macd_rows=rows,
                                          terminal_source=_make_terminal_source(119, side="buy"))

    snap = snapshot()
    assert snap["dimension_1_trend_state"]["l1"]["active_tail"]["idx"] == 109
    assert snap["expectation_first_anchors"]["1B"]["price"] == 89.0
    l1["segments"][-1]["is_sure"] = False
    assert not snapshot()["expectation_first_anchors"]


def test_local_single_center_divergence_needs_turn_and_only_warns_inside_l1_core():
    bundle, bars, rows = _two_center_down_inputs()
    l1 = bundle["levels"]["L1"]
    for leg, a, b in zip(l1["segments"][4:], (120, 88, 105, 87), (88, 105, 87, 104)):
        leg.update(p1=a, p2=b)
    bundle["levels"]["L2"] = _forming_l2(0, 57, 130, 87, 1)
    bundle["centers_by_level"]["L1"][-1].update(zd=88, dd=87)
    times, prices = (60, 74, 78, 86, 96, 119), (104, 93, 96, 92, 95, 89)
    legs = [dict(idx=101+i, t1=_ts(times[i]), t2=_ts(times[i+1]), p1=a, p2=b, is_sure=i<4)
            for i, (a, b) in enumerate(zip(prices, prices[1:]))]
    bundle["levels"]["L0"] = dict(segments=legs[:4], preview_segments=legs[4:])
    native = _make_terminal_source(119, side="buy")
    snap = generate_live_bsp_snapshot(bundle=bundle, klines=bars, prebuilt_macd_rows=rows, terminal_source=native)
    lanes = project_live_snapshot_to_mt5_lanes(snap)
    assert not lanes["markers"] and not snap["expectation_first_anchors"]
    warning, = lanes["warning_markers"]
    assert (warning["bsp_code"], warning["target_level"]) == ("L0_PZBC_B", "L0")
    assert not warning["formal_bsp"] and not warning["execution_allowed"]
    native["fractals"] = []
    no_turn = generate_live_bsp_snapshot(bundle=bundle, klines=bars, prebuilt_macd_rows=rows, terminal_source=native)
    assert not project_live_snapshot_to_mt5_lanes(no_turn)["warning_markers"]


def test_two_center_down_trend_1b_triggers_5_layer_nesting():
    bundle, klines, macd_rows = _two_center_down_inputs()
    snap = generate_live_bsp_snapshot(
        bundle=bundle,
        klines=klines,
        prebuilt_macd_rows=macd_rows,
        terminal_source=_make_terminal_source(119, side="buy"),
        symbol="TEST",
        base_level="1M",
    )
    assert snap["historical_bsp_scan_skipped"] is True
    assert snap["dimension_1_trend_state"]["l1"]["regime"] == "DOWN_TREND"
    primary = snap["dimension_2_bsp_expectation"]["primary"]
    assert primary["bsp_type"] == "1B"
    assert primary["formal_trend_bsp"] is True
    assert primary["stage"] == "TRIGGERED"
    assert snap["expectation_first_anchors"]["1B"]["price"] == 89.0
    steps = snap["dimension_3_interval_nesting"]["steps"]
    assert [s["status"] for s in steps[1:]] == ["PASS", "PASS", "PASS", "PASS"]

    # On a later closed prefix the active first settles into the same L1
    # leg, followed by one confirmed rebound and its first pullback.
    later = bundle["levels"]["L1"]
    earlier_first = {**later["preview_segments"][0], "is_sure": True}
    later["segments"] += [
        earlier_first,
        {"idx": 10, "t1": earlier_first["t2"], "t2": _ts(128), "p1": 89.0, "p2": 108.0, "direction": "up", "is_sure": True},
    ]
    later["preview_segments"] = [
        {"idx": 11, "t1": _ts(128), "t2": _ts(139), "p1": 108.0, "p2": 101.0, "direction": "down", "is_sure": False},
    ]
    next_klines, next_macd = _synthetic_klines_and_macd(140, base=102.0)
    next_snap = generate_live_bsp_snapshot(
        bundle=bundle, klines=next_klines, prebuilt_macd_rows=next_macd,
        first_anchors=snap["expectation_first_anchors"], symbol="TEST", base_level="1M",
    )
    assert next_snap["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == "2B"

    # Moving the first low to another bar at the same price loses its proof.
    earlier_first["t2"] = later["segments"][-1]["t1"] = _ts(110)
    moved = generate_live_bsp_snapshot(
        bundle=bundle, klines=next_klines, prebuilt_macd_rows=next_macd,
        first_anchors=snap["expectation_first_anchors"], symbol="TEST", base_level="1M",
    )
    assert moved["dimension_2_bsp_expectation"]["primary"]["bsp_type"] != "2B"


@pytest.mark.parametrize("pen_only", [True, False], ids=["pen-only", "two-times-estimate"])
def test_first_requires_lower_price_and_strength_but_not_line_confluence(pen_only):
    bundle, klines, macd = _two_center_down_inputs()
    source = _make_terminal_source(119, side="buy")
    if pen_only:
        # Weaken the reference L0, leaving the terminal pen divergence intact.
        for row in macd[60:75]:
            row.update(macd=-1.0, dif=-1.2, dea=-0.7)
    else:
        # A short, deep dip takes both lines below their prior lows despite tiny area.
        source["strokes"] = []
        for i, row in enumerate(macd[80:], 80):
            h = -5.0 if i == 90 else (-0.1 if i == 119 else -0.2)
            row.update(macd=h, dif=h * 1.2, dea=h * 0.7)
    snap = generate_live_bsp_snapshot(bundle=bundle, klines=klines, prebuilt_macd_rows=macd, terminal_source=source)
    l0, pen, fractal = snap["dimension_3_interval_nesting"]["steps"][2:]
    assert l0["evidence"]["price_extended"] and not l0["evidence"]["strict_macd_divergence"]
    assert l0["evidence"]["lesson24_2x_early_warning"] is not pen_only
    assert (pen["status"] == "PASS") is pen_only and fractal["status"] == "PASS"
    if not pen_only:
        assert l0["evidence"]["divergence_confirmed"] and l0["evidence"]["area_shrink"]
        assert snap["dimension_2_bsp_expectation"]["primary"]["stage"] == "TRIGGERED"
        assert "1B" in snap["expectation_first_anchors"]
        return
    assert l0["status"] != "PASS"
    primary = snap["dimension_2_bsp_expectation"]["primary"]
    assert (primary["bsp_type"], primary["stage"]) == ("1B", "DIVERGENCE_WARNING")
    assert "1B" not in snap["expectation_first_anchors"]
    lanes = project_live_snapshot_to_mt5_lanes(snap)
    assert not lanes["markers"] and len(lanes["warning_markers"]) == 1


def test_live_open_center_can_show_pzbc_but_cannot_seed_3b():
    """Mirrors real XAUUSD: forming L2 has one live open L1 center and upward breakout."""
    klines, macd_rows = _synthetic_klines_and_macd(100, base=3795.0, hist_fn=lambda i: 1.5)
    bundle = {
        "levels": {
            "L2": {
                "segments": [{"idx": 140, "t1": _ts(0), "t2": _ts(30), "p1": 3684.99, "p2": 3571.38, "direction": "down", "is_sure": True}],
                "preview_segments": [{"idx": 141, "name": "pending_L2", "t1": _ts(30), "t2": _ts(99), "p1": 3571.38, "p2": 3795.38, "direction": "up", "is_sure": False, "source_start_segment_idx": 1017}],
            },
            "L1": {
                "segments": [
                    {"idx": 1017, "t1": _ts(30), "t2": _ts(45), "p1": 3571.38, "p2": 3690.0, "direction": "up", "is_sure": True},
                    {"idx": 1018, "t1": _ts(45), "t2": _ts(55), "p1": 3690.0, "p2": 3637.43, "direction": "down", "is_sure": True},
                    {"idx": 1019, "t1": _ts(55), "t2": _ts(70), "p1": 3637.43, "p2": 3777.71, "direction": "up", "is_sure": True},
                    {"idx": 1020, "t1": _ts(70), "t2": _ts(80), "p1": 3777.71, "p2": 3630.56, "direction": "down", "is_sure": True},
                ],
                "preview_segments": [
                    {"idx": 1021, "name": "pending_L1", "t1": _ts(80), "t2": _ts(99), "p1": 3630.56, "p2": 3795.38, "low": 3630.56, "high": 3795.38, "direction": "up", "is_sure": False, "source_start_segment_idx": 6731},
                ],
            },
            "L0": {"segments": [], "preview_segments": []},
        },
        "centers_by_level": {
            "L1": [{"name": "L1C_OLD", "center_idx": 111, "start_seg_idx": 1011, "end_seg_idx": 1015, "zd": 3646.86, "zg": 3665.47, "dd": 3587.05, "gg": 3702.81, "segment_count": 5, "parent_segment_idx": 140, "is_sure": True}],
        },
        "watch_centers_by_level": {
            "L1": [{"name": "L1PC_1", "center_idx": 1, "start_seg_idx": 1018, "end_seg_idx": 1020, "start_time": _ts(45), "end_time": _ts(80), "zd": 3637.43, "zg": 3679.66, "dd": 3630.56, "gg": 3777.71, "segment_count": 3, "parent_segment_idx": 141, "parent_direction": "up", "lifecycle_state": "LIVE_TAIL_OPEN", "watch_only": True, "is_sure": False}],
        },
    }

    snap = generate_live_bsp_snapshot(bundle=bundle, klines=klines, prebuilt_macd_rows=macd_rows, symbol="XAUUSD")
    l1 = snap["dimension_1_trend_state"]["l1"]
    assert l1["scope_kind"] == "FORMING_L2_WITH_LIVE_L1_CENTER"
    assert l1["reference_center"]["name"] == "L1PC_1"
    assert l1["remaining_segments_to_nine_upgrade"] == 6

    primary = snap["dimension_2_bsp_expectation"]["primary"]
    secondary_types = [s["bsp_type"] for s in snap["dimension_2_bsp_expectation"]["secondary"]]
    # An unconfirmed center can inform PZBC, but no third-class expectation.
    assert primary["bsp_type"] == "PZBC_S"
    assert primary["formal_trend_bsp"] is False
    assert "3B" not in secondary_types


def test_strict_3b_non_touch_invalidation_and_prior_3b_dedupe():
    klines, macd_rows = _synthetic_klines_and_macd(60, base=110.0)

    def _bundle_with_pullback(pull_low: float, *, already_completed_3b: bool = False):
        segs = [
            {"idx": 1, "t1": _ts(0), "t2": _ts(10), "p1": 90.0, "p2": 108.0, "direction": "up", "is_sure": True},
            {"idx": 2, "t1": _ts(10), "t2": _ts(15), "p1": 108.0, "p2": 100.0, "direction": "down", "is_sure": True},
            {"idx": 3, "t1": _ts(15), "t2": _ts(20), "p1": 100.0, "p2": 107.0, "direction": "up", "is_sure": True},
            {"idx": 4, "t1": _ts(20), "t2": _ts(25), "p1": 107.0, "p2": 101.0, "direction": "down", "is_sure": True},
            {"idx": 5, "t1": _ts(25), "t2": _ts(35), "p1": 101.0, "p2": 118.0, "direction": "up", "is_sure": True},
        ]
        if already_completed_3b:
            segs.append({"idx": 6, "t1": _ts(35), "t2": _ts(42), "p1": 118.0, "p2": 110.0, "low": 110.0, "high": 118.0, "direction": "down", "is_sure": True})
            segs.append({"idx": 7, "t1": _ts(42), "t2": _ts(50), "p1": 110.0, "p2": 125.0, "direction": "up", "is_sure": True})
            prev = [{"idx": 8, "t1": _ts(50), "t2": _ts(59), "p1": 125.0, "p2": 115.0, "low": 115.0, "high": 125.0, "direction": "down", "is_sure": False}]
        else:
            prev = [{"idx": 6, "t1": _ts(35), "t2": _ts(59), "p1": 118.0, "p2": pull_low, "low": pull_low, "high": 118.0, "direction": "down", "is_sure": False}]
        return {
            "levels": {"L1": {"segments": segs, "preview_segments": prev}, "L0": {"segments": []}, "L2": _forming_l2(0, 35, 90, 118, 1)},
            "centers_by_level": {"L1": [{"name": "C1", "center_idx": 1, "start_seg_idx": 2, "end_seg_idx": 4, "zd": 101.0, "zg": 107.0, "dd": 100.0, "gg": 108.0, "segment_count": 3, "is_sure": True}]},
        }

    # Exact touch == ZG (107.0) MUST invalidate 3B per V66 rule
    snap_touch = generate_live_bsp_snapshot(bundle=_bundle_with_pullback(107.0), klines=klines, prebuilt_macd_rows=macd_rows)
    assert any(
        c["bsp_type"] == "3B" and c["stage"] == "INVALIDATED"
        for c in [snap_touch["dimension_2_bsp_expectation"]["primary"], *snap_touch["dimension_2_bsp_expectation"]["secondary"]]
    )

    # Strictly above ZG (107.5) -> active WATCH_ZONE 3B
    snap_ok = generate_live_bsp_snapshot(bundle=_bundle_with_pullback(107.5), klines=klines, prebuilt_macd_rows=macd_rows)
    assert snap_ok["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == "3B"
    assert snap_ok["dimension_2_bsp_expectation"]["primary"]["stage"] == "WATCH_ZONE"

    connector_only = _bundle_with_pullback(107.5)
    connector_only["mt5_centers_by_level"] = {"L1": {"centers": []}}
    unowned = generate_live_bsp_snapshot(bundle=connector_only, klines=klines, prebuilt_macd_rows=macd_rows)
    unowned_cases = unowned["dimension_2_bsp_expectation"]
    assert not any(row["bsp_type"] == "3B" for row in [unowned_cases["primary"], *unowned_cases["secondary"]])

    # Already had prior 3B on C1 -> Lesson-49 marks ABOVE_CENTER_AFTER_THIRD_BUY, no duplicate 3B
    snap_dup = generate_live_bsp_snapshot(bundle=_bundle_with_pullback(115.0, already_completed_3b=True), klines=klines, prebuilt_macd_rows=macd_rows)
    assert snap_dup["dimension_1_trend_state"]["l1"]["lesson49_state"] == "ABOVE_CENTER_AFTER_THIRD_BUY"
    assert snap_dup["dimension_2_bsp_expectation"]["primary"]["bsp_type"] != "3B"


def test_unverified_second_cannot_merge_with_an_independent_third():
    klines, macd_rows = _synthetic_klines_and_macd(60, base=110.0)
    # Local bottom at seg 4 (low=100), departure seg 5 (100->118), pullback seg 6 (118->110 > 100 and > ZG=107)
    bundle = {
        "levels": {
            "L1": {
                "segments": [
                    {"idx": 2, "t1": _ts(5), "t2": _ts(15), "p1": 108.0, "p2": 101.0, "direction": "down", "is_sure": True},
                    {"idx": 3, "t1": _ts(15), "t2": _ts(22), "p1": 101.0, "p2": 107.0, "direction": "up", "is_sure": True},
                    {"idx": 4, "t1": _ts(22), "t2": _ts(30), "p1": 107.0, "p2": 100.0, "low": 100.0, "direction": "down", "is_sure": True},
                    {"idx": 5, "t1": _ts(30), "t2": _ts(42), "p1": 100.0, "p2": 118.0, "high": 118.0, "direction": "up", "is_sure": True},
                ],
                "preview_segments": [
                    {"idx": 6, "t1": _ts(42), "t2": _ts(59), "p1": 118.0, "p2": 110.0, "low": 110.0, "high": 118.0, "direction": "down", "is_sure": False},
                ],
            },
            "L0": {"segments": []},
            "L2": _forming_l2(5, 42, 108, 118, 2),
        },
        "centers_by_level": {
            "L1": [{"name": "C1", "center_idx": 1, "start_seg_idx": 2, "end_seg_idx": 4, "zd": 101.0, "zg": 107.0, "dd": 100.0, "gg": 108.0, "segment_count": 3, "is_sure": True}],
        },
    }
    cold = generate_live_bsp_snapshot(bundle=bundle, klines=klines, prebuilt_macd_rows=macd_rows)
    assert cold["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == "3B"
    anchor = {
        "source": "live_l1_first_trigger", "leg_start": _ts(22), "direction": "down",
        "start_price": 107.0, "price": 100.0, "observed_at": _ts(32),
    }
    snap = generate_live_bsp_snapshot(bundle=bundle, klines=klines, prebuilt_macd_rows=macd_rows,
                                      first_anchors={"1B": anchor})
    primary = snap["dimension_2_bsp_expectation"]["primary"]
    # A matching pivot alone no longer proves a first same-level return.
    assert primary["bsp_type"] == "3B"
    pending, = snap["dimension_2_bsp_expectation"]["secondary"]
    assert pending["stage"] == "WAIT_STRUCTURE" and pending["anchor_evidence"]["return_unverified"]
    assert primary["requires_strict_internal_l0_divergence"] is True
    assert primary["stage"] == "WATCH_ZONE"
    assert primary["invalidation_price"] == 107.0


def test_native_evidence_right_edge_window_preserves_backward_compatibility():
    payload = {
        "schema_version": 1,
        "as_of_bar_time": _ts(50),
        "as_of_close_time": _ts(51),
        "segments": [
            {"idx": i, "t1": _ts((i - 1) * 10), "t2": _ts(i * 10), "constituent_stroke_indices": [i], "begin_bar_idx": (i - 1) * 10, "end_bar_idx": i * 10}
            for i in range(1, 6)
        ],
        "strokes": [
            {"idx": i, "t1": _ts((i - 1) * 10), "t2": _ts(i * 10), "begin_bar_idx": (i - 1) * 10, "end_bar_idx": i * 10}
            for i in range(1, 6)
        ],
        "fractals": [
            {"idx": i, "formed_at_bar_idx": i * 10}
            for i in range(1, 6)
        ],
    }
    legacy = compact_native_source(payload)
    assert [s["idx"] for s in legacy["segments"]] == [4, 5]
    assert [s["idx"] for s in legacy["strokes"]] == [4, 5]

    wider = select_right_edge_native_source(payload, min_segments=4)
    assert [s["idx"] for s in wider["segments"]] == [2, 3, 4, 5]
    assert [s["idx"] for s in wider["strokes"]] == [2, 3, 4, 5]

    by_time = select_right_edge_native_source(payload, min_segments=2, earliest_time=_ts(10))
    assert [s["idx"] for s in by_time["segments"]] == [1, 2, 3, 4, 5]


def test_l0_center_chop_and_single_l0_pullback_do_not_confirm():
    from chan_bsp.live_generator import analyze_sublevel_structure

    # 1) Mid-center L0 oscillation must be classified as INSIDE_CENTER_OSCILLATION
    chop_l0 = [
        {"idx": 1, "t1": _ts(0), "t2": _ts(10), "p1": 100.0, "p2": 90.0, "direction": "down"},
        {"idx": 2, "t1": _ts(10), "t2": _ts(20), "p1": 90.0, "p2": 96.0, "direction": "up"},
        {"idx": 3, "t1": _ts(20), "t2": _ts(30), "p1": 96.0, "p2": 91.0, "direction": "down"},
        {"idx": 4, "t1": _ts(30), "t2": _ts(40), "p1": 91.0, "p2": 95.0, "direction": "up"},
    ]
    st = analyze_sublevel_structure(chop_l0, target_direction="down", unit_label="L0")
    assert st["regime"] == "SINGLE_CENTER_CONSOLIDATION"
    assert st["terminal_role"] == "INSIDE_CENTER_OSCILLATION"

    # 2) Pullback 3B with ONLY 1 L0 segment (sharp V pullback strictly > ZG=107)
    #    The pen divergence and confirmed fractal do not replace a second comparable L0.
    def hist_fn(i: int) -> float:
        if 40 <= i <= 50:
            return -3.0  # entry stroke down
        if 68 <= i <= 76:
            return -0.8  # leaving stroke down after stroke center (shrinking!)
        if i >= 78:
            return -0.2 + (i - 78) * 0.1  # rolling up
        return -0.5

    klines, macd_rows = _synthetic_klines_and_macd(82, base=110.0, hist_fn=hist_fn)
    bundle = {
        "levels": {
            "L2": _forming_l2(0, 40, 90, 118, 1),
            "L1": {
                "segments": [
                    {"idx": 1, "t1": _ts(0), "t2": _ts(10), "p1": 90.0, "p2": 108.0, "direction": "up", "is_sure": True},
                    {"idx": 2, "t1": _ts(10), "t2": _ts(15), "p1": 108.0, "p2": 100.0, "direction": "down", "is_sure": True},
                    {"idx": 3, "t1": _ts(15), "t2": _ts(20), "p1": 100.0, "p2": 107.0, "direction": "up", "is_sure": True},
                    {"idx": 4, "t1": _ts(20), "t2": _ts(25), "p1": 107.0, "p2": 101.0, "direction": "down", "is_sure": True},
                    {"idx": 5, "t1": _ts(25), "t2": _ts(40), "p1": 101.0, "p2": 118.0, "direction": "up", "is_sure": True},
                ],
                "preview_segments": [
                    {"idx": 6, "t1": _ts(40), "t2": _ts(81), "p1": 118.0, "p2": 108.2, "low": 108.2, "high": 118.0, "direction": "down", "is_sure": False, "source_start_segment_idx": 50},
                ],
            },
            "L0": {
                "segments": [],
                "preview_segments": [
                    {"idx": 50, "t1": _ts(40), "t2": _ts(81), "p1": 118.0, "p2": 108.2, "low": 108.2, "high": 118.0, "direction": "down", "is_sure": False},
                ],
            },
        },
        "centers_by_level": {
            "L1": [{"name": "C1", "center_idx": 1, "start_seg_idx": 2, "end_seg_idx": 4, "zd": 101.0, "zg": 107.0, "dd": 100.0, "gg": 108.0, "segment_count": 3, "is_sure": True}],
        },
    }
    # Single stroke center (strokes 2,3,4) + leaving stroke 5 breaking down to 108.2 (> ZG=107) with shrunk area + turn stroke 6 + fractal
    ts = {
        "schema_version": 1,
        "as_of_bar_time": _ts(81),
        "as_of_close_time": _ts(82),
        "segments": [{"idx": 1, "t1": _ts(40), "t2": _ts(81), "constituent_stroke_indices": [1, 2, 3, 4, 5, 6], "begin_bar_idx": 40, "end_bar_idx": 81}],
        "strokes": [
            {"idx": 1, "t1": _ts(40), "t2": _ts(50), "p1": 118.0, "p2": 110.0, "direction": "down", "is_sure": True},
            {"idx": 2, "t1": _ts(50), "t2": _ts(56), "p1": 110.0, "p2": 113.0, "direction": "up", "is_sure": True},
            {"idx": 3, "t1": _ts(56), "t2": _ts(62), "p1": 113.0, "p2": 109.5, "direction": "down", "is_sure": True},
            {"idx": 4, "t1": _ts(62), "t2": _ts(68), "p1": 109.5, "p2": 112.5, "direction": "up", "is_sure": True},
            {"idx": 5, "t1": _ts(68), "t2": _ts(76), "p1": 112.5, "p2": 108.2, "direction": "down", "is_sure": True},
            {"idx": 6, "t1": _ts(76), "t2": _ts(81), "p1": 108.2, "p2": 110.5, "direction": "up", "is_sure": False},
        ],
        "fractals": [{"idx": 1, "type": "bottom", "confirmed": True, "formed_at_time": _ts(77), "left": {"time_begin": _ts(75)}, "middle": {"low": 108.2, "high": 109.0, "time_begin": _ts(76), "time_end": _ts(76)}}],
    }
    snap = generate_live_bsp_snapshot(bundle=bundle, klines=klines, prebuilt_macd_rows=macd_rows, terminal_source=ts, symbol="XAUUSD", base_level="1M")
    l0, pen, fractal = snap["dimension_3_interval_nesting"]["steps"][2:]
    assert pen["evidence"]["pen_center_count"] == 1
    assert pen["status"] == "PASS"
    assert fractal["status"] == "WAIT"  # The low at 76 cannot confirm the endpoint at 81.
    assert fractal["evidence"]["matched_fractal"] is None
    assert snap["dimension_2_bsp_expectation"]["primary"]["stage"] == "DIVERGENCE_WARNING"
    assert l0["status"] == "WAIT" and not l0["evidence"]["short_path_eligible"]
    assert not project_live_snapshot_to_mt5_lanes(snap)["markers"]


def test_p1_p2_p3_journal_dedupe_mt5_display_contract_and_workbench_report(tmp_path):
    from chan_bsp.live_generator import (
        reconcile_live_bsp_state,
    )
    from mt5_sync_support.fractal_publication import (
        build_fractal_bsp_display,
        validate_fractal_bsp_display,
    )
    from chan_recursive_engine.notify.mt5_signal_push import _item_from_live_bsp_snapshot
    from a_share_scanner.workbench_report import render_stock_report

    base_snap = {
        "schema_version": "chan_live_bsp_snapshot_v1",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "as_of_time": "2026-12-06 10:00:00",
        "as_of_price": 3700.5,
        "dimension_1_trend_state": {
            "summary_cn": "L2 上涨；L1 离枢回踩；L0 1段",
            "l2": {"regime_cn": "上涨趋势", "phase_cn": "顺势上涨段"},
            "l1": {"regime_cn": "单中枢盘整", "price_position_cn": "在中枢上沿上方"},
            "l0": {"l0_count_inside_current_l1": 3, "l0_structure": {"regime_cn": "无中枢多段 L0"}},
        },
        "dimension_2_bsp_expectation": {
            "primary": {
                "bsp_type": "3B",
                "side": "buy",
                "stage": "DIVERGENCE_WARNING",
                "stage_cn": "③ 次级别背驰预警",
                "formal_trend_bsp": True,
                "headline_cn": "正在盯【三买 3B】",
                "watch_condition_cn": "守住 ZG",
                "invalidation_price": 3679.66,
                "invalidation_rule_cn": "跌破 3679.66 作废",
                "anchor_evidence": {"center_name": "L1PC_1", "zg": 3679.66},
            },
            "secondary": [],
        },
        "dimension_3_interval_nesting": {
            "final_stage": "DIVERGENCE_WARNING",
            "final_stage_cn": "③ 次级别背驰预警",
            "passed_steps": 3,
            "total_steps": 5,
            "steps": [
                {"step": 1, "level": "L2", "status": "PASS", "title_cn": "顺势", "evidence": {}},
                {"step": 2, "level": "L1", "status": "PASS", "title_cn": "3B射程", "evidence": {}},
                {"step": 3, "level": "L0", "status": "PASS", "title_cn": "背驰", "evidence": {}},
                {"step": 4, "level": "笔", "status": "WAIT", "title_cn": "待笔背驰", "evidence": {}},
                {"step": 5, "level": "分型", "status": "WAIT", "title_cn": "待分型", "evidence": {}},
            ],
        },
    }

    j_path = tmp_path / "journal.jsonl"
    s_path = tmp_path / "state.json"

    # 1) First warning emits alert
    r1 = reconcile_live_bsp_state(base_snap, journal_path=j_path, state_path=s_path)
    assert r1["emit_alert"] is True and r1["alert_stage"] == "warning"

    # 2) Same warning repeated on next bar -> deduplicated (no spam!)
    r2 = reconcile_live_bsp_state(base_snap, prior_state=r1["state"], journal_path=j_path, state_path=s_path)
    assert r2["emit_alert"] is False and r2["transition"] == "STEADY"

    # 3) Upgrade to TRIGGERED emits formal alert!
    trig_snap = {
        **base_snap,
        "dimension_2_bsp_expectation": {
            "primary": {**base_snap["dimension_2_bsp_expectation"]["primary"], "stage": "TRIGGERED", "stage_cn": "④ 底层精准触发"},
            "secondary": [],
        },
    }
    r3 = reconcile_live_bsp_state(trig_snap, prior_state=r2["state"], journal_path=j_path, state_path=s_path)
    assert r3["emit_alert"] is True and r3["alert_stage"] == "formal" and r3["transition"] == "STAGE_UPGRADED"

    invalidated = {
        **trig_snap,
        "as_of_time": "2026-12-06 10:01:00",
        "dimension_2_bsp_expectation": {
            "primary": {
                "bsp_type": "WAIT", "side": "neutral", "stage": "WAIT_STRUCTURE",
                "formal_trend_bsp": False, "anchor_evidence": {},
            },
            "secondary": [{
                **trig_snap["dimension_2_bsp_expectation"]["primary"],
                "stage": "INVALIDATED",
            }],
        },
    }
    r4 = reconcile_live_bsp_state(invalidated, prior_state=r3["state"])
    old_key = r3["setup_key"]
    assert r4["emit_alert"] is False
    assert r4["silently_invalidated_setup_keys"] == [old_key]
    assert r4["state"]["tracked_setups"][old_key]["last_stage"] == "INVALIDATED"

    combined_snap = {
        **base_snap,
        "dimension_2_bsp_expectation": {
            "primary": {
                **base_snap["dimension_2_bsp_expectation"]["primary"],
                "bsp_type": "2B+3B",
                "anchor_evidence": {
                    "second": {"anchor_seg_idx": 7, "anchor_low": 3650.0, "departure_seg_idx": 8},
                    "third": {"center_name": "L1PC_1", "zd": 3660.0, "zg": 3679.66, "leave_seg_idx": 9},
                },
            },
            "secondary": [],
        },
    }
    combined = reconcile_live_bsp_state(combined_snap)
    invalid_second = {
        **base_snap,
        "dimension_2_bsp_expectation": {
            "primary": {
                "bsp_type": "2B", "side": "buy", "stage": "INVALIDATED",
                "formal_trend_bsp": False,
                "anchor_evidence": {"anchor_seg_idx": 7, "anchor_low": 3650.0, "departure_seg_idx": 8},
            },
            "secondary": [],
        },
    }
    retired = reconcile_live_bsp_state(invalid_second, prior_state=combined["state"])
    assert retired["emit_alert"] is False
    assert retired["silently_invalidated_setup_keys"] == [combined["setup_key"]]
    assert retired["state"]["tracked_setups"][combined["setup_key"]]["last_stage"] == "INVALIDATED"

    # 4) MT5 fractal_bsp display validation passes with warning_markers & live_bsp_panel!
    gen_rev = "sha256:" + "a" * 64
    lanes_warn = project_live_snapshot_to_mt5_lanes(base_snap, reconciled=r1)
    display_warn = build_fractal_bsp_display(
        warning_markers=lanes_warn["warning_markers"],
        live_bsp_panel=lanes_warn["live_bsp_panel"],
        symbol="XAUUSD",
        base_level="1M",
        source_generation_revision=gen_rev,
    )
    assert validate_fractal_bsp_display(display_warn, gen_rev, expected_symbol="XAUUSD", expected_base_level="1M") == []
    assert display_warn["live_bsp_panel"]["bsp_type"] == "3B"

    # 5) Telegram push adapter builds valid enter item with stop_loss = invalidation_price
    tg_item = _item_from_live_bsp_snapshot(
        {**trig_snap, "journal_reconciliation": r3}, symbol="XAUUSD", base_level="1M"
    )
    assert tg_item is not None and tg_item.action == "enter" and tg_item.stop_loss == 3679.66

    # 6) A-share workbench HTML report embeds live_bsp_snapshot panel
    html_out = render_stock_report({"symbol": "sh.600000", "name": "浦发银行", "klines": [], "live_bsp_snapshot": trig_snap})
    assert "liveBspCard" in html_out and "当下买卖点三维度面板" in html_out

