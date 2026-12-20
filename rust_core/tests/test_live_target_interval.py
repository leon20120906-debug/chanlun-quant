"""Target-bound L0 evidence for the V70 right-edge buy/sell detector."""

from chan_bsp.live_generator.common import extract_level_data, parse_dt
from chan_bsp.live_generator.nesting import (
    _evaluate_step5_fractal_and_macd_trigger,
    _post_target_kline_extreme_broken,
)
from chan_bsp.live_generator.trend_state import _extract_l0_inside_active_l1


def _leg(idx, t1, t2, p1, p2, *, sure=True, source_idx=None):
    row = {
        "idx": idx,
        "t1": f"2026-12-14 {t1}:00",
        "t2": f"2026-12-14 {t2}:00",
        "p1": p1,
        "p2": p2,
        "direction": "up" if p2 > p1 else "down",
        "is_sure": sure,
    }
    if source_idx is not None:
        row.update(
            source_level="L0",
            source_start_segment_idx=source_idx,
        )
    return row


def test_extract_level_data_prefers_the_complete_mt5_preview_suffix():
    confirmed = [_leg(6812, "02:20", "04:08", 3747.50, 3703.35)]
    watch = [
        *confirmed,
        _leg(6815, "04:40", "07:00", 3722.50, 3699.71, sure=False),
        _leg(6816, "07:00", "08:07", 3699.71, 3714.12, sure=False),
        _leg(6817, "08:07", "08:29", 3714.12, 3704.23, sure=False),
    ]
    explicit = [
        _leg(1, "04:40", "07:00", 3722.50, 3699.71, sure=False, source_idx=6815),
        _leg(2, "07:00", "08:07", 3699.71, 3714.12, sure=False, source_idx=6816),
        _leg(3, "08:07", "08:29", 3714.12, 3704.23, sure=False, source_idx=6817),
    ]
    bundle = {
        "levels": {"L0": {"segments": confirmed, "watch_segments": watch}},
        "mt5_segments_by_level": {"L0": {"preview_segments": explicit}},
    }

    level = extract_level_data(bundle, "L0", max_tail_segments=None)

    assert [row["idx"] for row in level["preview_segments"]] == [6815, 6816, 6817]
    assert [(row["t1"], row["t2"]) for row in level["preview_segments"]] == [
        ("2026-12-14 04:40:00", "2026-12-14 07:00:00"),
        ("2026-12-14 07:00:00", "2026-12-14 08:07:00"),
        ("2026-12-14 08:07:00", "2026-12-14 08:29:00"),
    ]


def test_target_interval_stops_at_the_l1_extreme_and_keeps_followup_separate():
    # Mirrors Japan 225: the L1 low is 57,170. Later confirmed 57,795 and
    # unconfirmed swings may confirm/invalidate that low, but cannot prove it.
    confirmed = [
        _leg(5495, "00:00", "00:10", 60533, 58305),
        _leg(5496, "00:10", "00:20", 58305, 58578),
        _leg(5497, "00:20", "00:30", 58578, 57985),
        _leg(5498, "00:30", "00:40", 57985, 58320),
        _leg(5499, "00:40", "00:50", 58320, 57170),
        _leg(5500, "00:50", "01:00", 57170, 58275),
        _leg(5501, "01:00", "01:10", 58275, 57795),
    ]
    previews = [
        _leg(5502, "01:10", "01:20", 57795, 58655, sure=False),
        _leg(5503, "01:20", "01:30", 58655, 58238, sure=False),
    ]
    target = _leg(792, "00:00", "00:50", 60533, 57170, sure=False)
    target["source_start_segment_idx"] = 5495

    result = _extract_l0_inside_active_l1(
        {"segments": confirmed, "preview_segments": previews},
        active_l1_tail=target,
        last_confirmed_l1=None,
        cutoff=parse_dt(previews[-1]["t2"]),
    )

    assert result["target_endpoint_bound"] is True
    assert [row["idx"] for row in result["l0_segments"]] == list(range(5495, 5500))
    assert result["terminal_l0"]["idx"] == 5499
    assert result["terminal_l0"]["p2"] == 57170
    assert [row["idx"] for row in result["post_target_l0_segments"]] == [5500, 5501, 5502, 5503]


def test_missing_target_unit_cannot_be_replaced_by_a_later_same_direction_leg():
    # Mirrors Gold: the omitted down leg reaches 3699.71, while the last
    # available down leg only reaches 3704.23.
    target = _leg(1034, "02:20", "07:00", 3747.50, 3699.71, sure=False)
    target["source_start_segment_idx"] = 6812
    available = [
        _leg(6812, "02:20", "04:08", 3747.50, 3703.35),
        _leg(6813, "04:08", "04:40", 3703.35, 3722.50),
        _leg(6817, "08:07", "08:29", 3714.12, 3704.23, sure=False),
    ]

    result = _extract_l0_inside_active_l1(
        {"segments": available[:2], "preview_segments": available[2:]},
        active_l1_tail=target,
        last_confirmed_l1=None,
        cutoff=parse_dt(available[-1]["t2"]),
    )

    assert result["target_endpoint_bound"] is False
    assert result["l0_segments"] == []
    assert result["terminal_l0"] is None
    assert result["post_target_l0_segments"] == []
    assert result["source_contiguous_to_target"] is False


def test_a_later_new_extreme_invalidates_the_stale_target_endpoint():
    target = _leg(20, "00:00", "00:30", 120, 100, sure=False)
    target["source_start_segment_idx"] = 9000
    rows = [
        _leg(1, "00:00", "00:10", 120, 105),
        _leg(2, "00:10", "00:20", 105, 112),
        _leg(3, "00:20", "00:30", 112, 100, sure=False),
        _leg(4, "00:30", "00:40", 100, 110, sure=False),
        _leg(5, "00:40", "00:50", 110, 99, sure=False),
    ]

    result = _extract_l0_inside_active_l1(
        {"segments": rows[:2], "preview_segments": rows[2:]},
        active_l1_tail=target,
        last_confirmed_l1=None,
        cutoff=parse_dt(rows[-1]["t2"]),
    )

    assert result["post_target_extreme_broken"] is True
    assert result["target_evidence_eligible"] is False


def test_unconfirmed_intermediate_or_broken_followup_never_proves_the_target():
    target = _leg(20, "00:00", "00:30", 120, 100, sure=False)
    rows = [
        _leg(1, "00:00", "00:10", 120, 105),
        _leg(2, "00:10", "00:20", 105, 112, sure=False),
        _leg(3, "00:20", "00:30", 112, 100, sure=False),
        _leg(4, "00:31", "00:40", 100, 110, sure=False),
    ]
    result = _extract_l0_inside_active_l1(
        {"segments": rows[:1], "preview_segments": rows[1:]},
        active_l1_tail=target,
        last_confirmed_l1=None,
        cutoff=parse_dt(rows[-1]["t2"]),
    )

    assert result["target_endpoint_bound"] is True
    assert result["intermediate_sources_confirmed"] is False
    assert result["post_target_source_contiguous"] is False
    assert result["target_evidence_eligible"] is False


def test_a_later_closed_wick_breaks_the_target_even_when_the_close_holds():
    target = _leg(20, "00:00", "00:30", 120, 100, sure=False)
    rows = [
        {"time": "2026-12-14 00:31:00", "low": 99.5, "close": 100.2},
        {"time": "2026-12-14 00:32:00", "low": 100.1, "close": 101.0},
    ]

    assert _post_target_kline_extreme_broken(rows, target=target, side="buy") is True
    assert _post_target_kline_extreme_broken(rows[1:], target=target, side="buy") is False


def test_fractal_middle_may_merge_after_the_target_without_moving_its_time():
    expectation = {"stage": "WATCH_ZONE", "side": "buy"}
    bars = [
        {"time": f"2026-12-14 00:{minute}:00", "close": 101.0}
        for minute in (29, 30, 31, 32)
    ]
    macd = [
        {"time": bars[-2]["time"], "macd": -2.0},
        {"time": bars[-1]["time"], "macd": -1.0},
    ]
    fractal = {
        "type": "bottom",
        "confirmed": True,
        "formed_at_time": "2026-12-14 00:32:00",
        "middle": {
            "low": 100.0,
            "time_begin": "2026-12-14 00:29:00",
            "time_end": "2026-12-14 00:31:00",
        },
    }

    step = _evaluate_step5_fractal_and_macd_trigger(
        expectation,
        terminal_source={
            "as_of_bar_time": "2026-12-14 00:32:00",
            "as_of_close_time": "2026-12-14 00:33:00",
            "fractals": [fractal],
        },
        tail_klines=bars,
        macd_rows=macd,
        endpoint_contract={
            "valid": True,
            "price": 100.0,
            "time": "2026-12-14 00:30:00",
        },
    )

    assert step["status"] == "PASS"
    assert step["evidence"]["endpoint_matched"] is True
