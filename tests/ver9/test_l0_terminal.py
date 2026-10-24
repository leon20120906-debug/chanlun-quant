from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from chan_recursive_engine.signals import l0_terminal as terminal


BASE = datetime(2026, 1, 1)


def _stamp(minute: int) -> str:
    return (BASE + timedelta(minutes=minute)).strftime("%Y-%m-%d %H:%M:%S")


def _klines(*, direction: str, break_then_fail: bool = False) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for minute in range(81):
        close = 100.0
        low, high = 99.0, 102.0
        if minute == 76:
            low, high = (98.0, 102.0) if direction == "down" else (99.0, 103.0)
        if minute == 79:
            close = 106.0 if direction == "down" else 94.0
            low, high = (99.0, 107.0) if direction == "down" else (93.0, 102.0)
        if minute == 80 and break_then_fail:
            low, high = (97.0, 102.0) if direction == "down" else (99.0, 104.0)
        rows.append(
            {
                "time": _stamp(minute),
                "open": 100.0,
                "high": high,
                "low": low,
                "close": close,
                "volume": 1.0,
            }
        )
    return rows


def _source(*, direction: str, current_extreme: float | None = None, formal: bool = False) -> dict[str, object]:
    if direction == "down":
        points = ((110.0, 100.0), (100.0, 105.0), (105.0, current_extreme or 98.0))
        kind, extreme_key = "bottom", "low"
    else:
        points = ((90.0, 100.0), (100.0, 95.0), (95.0, current_extreme or 103.0))
        kind, extreme_key = "top", "high"
    directions = (direction, "up" if direction == "down" else "down", direction)
    times = ((70, 72), (72, 74), (74, 76))
    strokes = []
    for idx, ((p1, p2), stroke_direction, (start, end)) in enumerate(zip(points, directions, times)):
        strokes.append(
            {
                "idx": idx,
                "t1": _stamp(start),
                "t2": _stamp(end),
                "p1": p1,
                "p2": p2,
                "direction": stroke_direction,
                "is_sure": idx < 2,
                "is_virtual": idx == 2,
            }
        )
    segment = {
        "idx": 9,
        "t1": strokes[0]["t1"],
        "t2": strokes[-1]["t2"],
        "p1": strokes[0]["p1"],
        "p2": strokes[-1]["p2"],
        "direction": direction,
        "is_sure": formal,
        "constituent_stroke_indices": [0, 1, 2],
        "termination": {
            "reason": "native_segment_end" if formal else "",
            "all_constituent_strokes_sure": formal,
            "element_inside_is_sure": formal,
            "retained_eigen_third_was_sure": formal,
            "native_end_known_at": None,
        },
    }
    middle = {
        "time_begin": _stamp(76),
        "time_end": _stamp(76),
        "high": 103.0 if direction == "up" else 102.0,
        "low": 98.0 if direction == "down" else 99.0,
    }
    return {
        "schema_version": 1,
        "as_of_bar_time": _stamp(80),
        "as_of_close_time": _stamp(81),
        "strokes": strokes,
        "segments": [segment],
        "fractals": [
            {
                "idx": 4,
                "type": kind,
                "middle": {**middle, extreme_key: points[-1][1]},
                "formed_at_time": _stamp(78),
            }
        ],
    }


def _metrics(*, direction: str, weak: bool = True) -> dict[int, dict[str, float]]:
    base = {
        "positive_area": 0.0,
        "negative_area": 0.0,
        "macd_positive_peak": 0.0,
        "macd_negative_peak_abs": 0.0,
        "dif_high": 0.0,
        "dif_low": 0.0,
        "dea_high": 0.0,
        "dea_low": 0.0,
        "bar_count": 3.0,
    }
    result = {idx: dict(base) for idx in (0, 1, 2)}
    if direction == "down":
        result[0].update(negative_area=10.0, macd_negative_peak_abs=4.0, dif_low=-5.0, dea_low=-4.0)
        result[2].update(
            negative_area=4.0 if weak else 12.0,
            macd_negative_peak_abs=2.0 if weak else 5.0,
            dif_low=-3.0 if weak else -6.0,
            dea_low=-2.0 if weak else -5.0,
        )
    else:
        result[0].update(positive_area=10.0, macd_positive_peak=4.0, dif_high=5.0, dea_high=4.0)
        result[2].update(
            positive_area=4.0 if weak else 12.0,
            macd_positive_peak=2.0 if weak else 5.0,
            dif_high=3.0 if weak else 6.0,
            dea_high=2.0 if weak else 5.0,
        )
    return result


def _patch_metrics(monkeypatch: pytest.MonkeyPatch, *, direction: str, weak: bool = True) -> None:
    monkeypatch.setattr(terminal, "compute_macd_rows", lambda *_, **__: [])
    monkeypatch.setattr(
        terminal,
        "build_segment_macd_metrics_by_idx",
        lambda **_: {idx + 1: metric for idx, metric in _metrics(direction=direction, weak=weak).items()},
    )


@pytest.mark.parametrize(
    ("direction", "expected_price", "comparison"),
    (("down", 106.0, "lt"), ("up", 94.0, "gt")),
)
def test_weakening_and_closed_bar_reversal_trigger_are_mirrored(
    monkeypatch: pytest.MonkeyPatch, direction: str, expected_price: float, comparison: str
) -> None:
    _patch_metrics(monkeypatch, direction=direction)
    result = terminal.analyze_l0_terminals(
        _source(direction=direction),
        klines=_klines(direction=direction),
        market_time=_stamp(81),
    )

    assert result["errors"] == []
    observation = result["observations"][0]
    assert observation["source_stroke_indices"] == [0, 1, 2]
    assert [row["idx"] for row in observation["compared_strokes"]] == [0, 1, 2]
    assert observation["weakening_candidate"] is True
    assert observation["current_stroke_complete"] is False
    assert observation["local_reversal_triggered"] is True
    assert observation["timing_ready"] is True
    assert observation["phase"] == "triggered"
    assert observation["trigger_evidence_at"] == _stamp(80)
    assert observation["trigger_price"] == expected_price
    assert observation["local_invalidation"]["comparison"] == comparison
    assert result["by_identity"][observation["identity"]] is observation


def test_tail_extension_recomputes_last_stroke_and_revokes_weakening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_metrics(monkeypatch, direction="down")
    first = terminal.analyze_l0_terminals(
        _source(direction="down"), klines=_klines(direction="down"), market_time=_stamp(81)
    )["observations"][0]
    _patch_metrics(monkeypatch, direction="down", weak=False)
    extended = terminal.analyze_l0_terminals(
        _source(direction="down", current_extreme=96.0),
        klines=_klines(direction="down"),
        market_time=_stamp(81),
    )["observations"][0]

    assert first["identity"] == extended["identity"]
    assert first["weakening_candidate"] is True
    assert extended["candidate_extreme"]["price"] == 96.0
    assert extended["weakening_candidate"] is False
    assert extended["local_reversal_triggered"] is True
    assert extended["timing_ready"] is False
    assert extended["phase"] == "observed"
    assert "terminal_macd_weakening_missing" in extended["missing_evidence"]


def test_missing_macd_and_future_fractal_cannot_trigger(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(terminal, "compute_macd_rows", lambda *_, **__: [])
    monkeypatch.setattr(terminal, "build_segment_macd_metrics_by_idx", lambda **_: {})
    local_only = terminal.analyze_l0_terminals(
        _source(direction="down"), klines=_klines(direction="down"), market_time=_stamp(81)
    )["observations"][0]
    assert local_only["weakening_candidate"] is None
    assert local_only["local_reversal_triggered"] is True
    assert local_only["timing_ready"] is False

    source = _source(direction="down", formal=True)
    source["fractals"][0]["formed_at_time"] = _stamp(82)
    missing = terminal.analyze_l0_terminals(
        source, klines=_klines(direction="down"), market_time=_stamp(81)
    )["observations"][0]
    assert missing["weakening_candidate"] is None
    assert missing["formal_ended"] is True
    assert missing["local_reversal_triggered"] is False
    assert missing["timing_ready"] is False
    assert "native_end_known_at_missing" in missing["missing_evidence"]

    _patch_metrics(monkeypatch, direction="down")
    future = terminal.analyze_l0_terminals(
        source, klines=_klines(direction="down"), market_time=_stamp(81)
    )["observations"][0]
    assert future["weakening_candidate"] is True
    assert future["local_reversal_triggered"] is False
    assert future["timing_ready"] is False
    assert future["trigger_evidence_at"] is None
    assert "confirmed_local_fractal_future" in future["missing_evidence"]


def test_later_closed_bar_and_live_quote_invalidate_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_metrics(monkeypatch, direction="down")
    closed = terminal.analyze_l0_terminals(
        _source(direction="down"),
        klines=_klines(direction="down", break_then_fail=True),
        market_time=_stamp(81),
    )["observations"][0]
    assert closed["local_reversal_triggered"] is True
    assert closed["closed_extreme_invalidated"] is True
    assert closed["timing_ready"] is False
    assert closed["phase"] == "invalidated"
    assert closed["local_invalidation"]["triggered_at"] == _stamp(81)

    quote = terminal.analyze_l0_terminals(
        _source(direction="down"),
        klines=_klines(direction="down"),
        market_time=_stamp(81),
        current_price=97.0,
    )["observations"][0]
    assert quote["local_reversal_triggered"] is True
    assert quote["quote_invalidated"] is True
    assert quote["timing_ready"] is False
    assert quote["phase"] == "invalidated"
    assert quote["local_invalidation"]["triggered"] is True
    assert quote["local_invalidation"]["triggered_at"] == _stamp(81)

def test_reliable_native_end_can_confirm_without_local_break(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _source(direction="down", formal=True)
    source["strokes"][-1]["is_sure"] = True
    source["strokes"][-1]["is_virtual"] = False
    source["fractals"] = []
    source["segments"][0]["termination"]["native_end_known_at"] = _stamp(78)
    _patch_metrics(monkeypatch, direction="down")

    observation = terminal.analyze_l0_terminals(
        source, klines=_klines(direction="down"), market_time=_stamp(81)
    )["observations"][0]

    assert observation["weakening_candidate"] is True
    assert observation["formal_ended"] is True
    assert observation["local_reversal_triggered"] is False
    assert observation["timing_ready"] is True
    assert observation["trigger_evidence_at"] == _stamp(78)
    assert observation["trigger_price"] is None
    assert observation["phase"] == "triggered"