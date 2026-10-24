from __future__ import annotations

import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths

add_project_paths()

from mt5_sync_support import fractal_bsp
from mt5_sync_support.fractal_publication import (
    build_fractal_bsp_display,
    validate_fractal_bsp_display,
)


GENERATION_A = "sha256:" + "a" * 64
GENERATION_B = "sha256:" + "b" * 64
ALGORITHM_A = "sha256:" + "1" * 64
ALGORITHM_B = "sha256:" + "2" * 64


def _time(index: int) -> str:
    return (datetime(2026, 10, 20, 9, 30) + timedelta(minutes=index)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def _rows(count: int) -> list[dict]:
    return [
        {
            "time": _time(index),
            "open": 10.0,
            "high": 11.0,
            "low": 9.0,
            "close": 10.0 + index / 100,
            "volume": 100,
        }
        for index in range(count)
    ]


def _terminal_source(*, offset: int, count: int) -> dict:
    local_end = count - offset - 1
    return {
        "schema_version": "native_terminal_source_v1",
        "as_of_bar_time": _time(count - 1),
        "as_of_close_time": _time(count),
        "segments": [
            {
                "idx": 17,
                "direction": "down",
                "t1": _time(offset),
                "t2": _time(count - 2),
                "p1": 12.0,
                "p2": 8.0,
                "begin_bar_idx": 0,
                "end_bar_idx": local_end - 1,
                "constituent_stroke_indices": [31, 32, 33],
                "is_sure": False,
            }
        ],
        "strokes": [
            {
                "idx": 31,
                "direction": "down",
                "t1": _time(offset),
                "t2": _time(offset + 1),
                "p1": 12.0,
                "p2": 9.5,
                "begin_bar_idx": 0,
                "end_bar_idx": 1,
                "is_sure": True,
            },
            {
                "idx": 32,
                "direction": "up",
                "t1": _time(offset + 1),
                "t2": _time(offset + 2),
                "p1": 9.5,
                "p2": 11.0,
                "begin_bar_idx": 1,
                "end_bar_idx": 2,
                "is_sure": True,
            },
            {
                "idx": 33,
                "direction": "down",
                "t1": _time(offset + 2),
                "t2": _time(count - 2),
                "p1": 11.0,
                "p2": 8.0,
                "begin_bar_idx": 2,
                "end_bar_idx": local_end - 1,
                "is_sure": False,
            },
        ],
        "fractals": [
            {
                "idx": 99,
                "type": "bottom",
                "formed_at_bar_idx": local_end,
                "raw_begin_bar_idx": local_end - 2,
                "raw_end_bar_idx": local_end,
                "left": {"raw_begin_bar_idx": local_end - 2},
                "middle": {"bar_idx": local_end - 1},
                "right": {"raw_end_bar_idx": local_end},
            }
        ],
    }


def _l0_segments(*, count: int) -> list[dict]:
    return [
        {
            "idx": 1,
            "name": "seg1",
            "direction": "down",
            "t1": _time(4),
            "t2": _time(count - 2),
            "p1": 12.0,
            "p2": 8.0,
            "begin_idx": 4,
            "end_idx": count - 2,
            "is_sure": False,
        }
    ]


def _raw_event(
    *, proof_revision: str = "proof-a", fractal_confirmation_time: str | None = None,
) -> dict:
    fractal_time = fractal_confirmation_time or _time(8)
    return {
        "event_id": "mt5-fractal-fixed-endpoint",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "bsp_code": "1B",
        "bsp_label": "一买",
        "bsp_family": "first",
        "side": "buy",
        "signal_kind": "divergence_fractal",
        "formal_bsp": True,
        "formal_completion": False,
        "execution_claimed": False,
        "event_time": _time(7),
        "event_price": 8.0,
        "fractal_confirmation_time": fractal_time,
        "signal_price": 10.0,
        "invalidation": {"price": 8.0, "operator": "<"},
        "signal_evidence": {
            "verified": True,
            "evidence_revision": proof_revision,
            "fractal": {"type": "bottom", "evidence_time": fractal_time},
        },
    }


def _bundle(
    revision: str = GENERATION_A, algorithm_revision: str = ALGORITHM_A,
) -> dict:
    return {
        "mt5_generation": {"revision": revision},
        "manifest": {"algorithm_revision": algorithm_revision},
    }


def test_aligns_all_native_bar_coordinates_by_one_proven_offset() -> None:
    source = _terminal_source(offset=4, count=10)

    aligned, proof = fractal_bsp.align_terminal_source_to_klines(
        terminal_source=source,
        klines=_rows(10),
        base_level="1M",
    )

    assert proof["offset"] == 4
    assert proof["anchor_count"] >= 6
    assert aligned["segments"][0]["begin_bar_idx"] == 4
    assert aligned["segments"][0]["end_bar_idx"] == 8
    assert aligned["strokes"][1]["begin_bar_idx"] == 5
    assert aligned["fractals"][0]["formed_at_bar_idx"] == 9
    assert aligned["fractals"][0]["middle"]["bar_idx"] == 8
    assert aligned["segments"][0]["idx"] == 17
    assert aligned["segments"][0]["is_sure"] is False


def test_rejects_conflicting_native_time_and_bar_anchors() -> None:
    source = _terminal_source(offset=4, count=10)
    source["strokes"][1]["t2"] = _time(8)

    with pytest.raises(ValueError, match="native_bar_offset_conflict"):
        fractal_bsp.align_terminal_source_to_klines(
            terminal_source=source,
            klines=_rows(10),
            base_level="1M",
        )


def test_incomplete_parent_proof_becomes_actual_non_executable_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = _rows(10)
    source = _terminal_source(offset=4, count=10)

    def derive(**kwargs):
        assert not isinstance(kwargs["klines"], list)
        assert kwargs["rust_payload"]["terminal_source"]["segments"][0][
            "is_sure"
        ] is False
        assert kwargs["rust_payload"]["terminal_source"]["segments"][0][
            "begin_bar_idx"
        ] == 4
        assert kwargs["klines"][-1]["closed_at"] == _time(10)
        return {"events": [_raw_event()], "diagnostics": {"considered": 1}}

    monkeypatch.setattr(fractal_bsp, "derive_fractal_bsp_events", derive)
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda event: True)

    result = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(),
        terminal_source=source,
        klines=rows,
        l0_segments=_l0_segments(count=10),
        symbol="XAUUSD",
        base_level="1M",
        observed_at="2026-10-20T09:40:03+08:00",
    )

    assert len(result["events"]) == 1
    event = result["events"][0]
    assert event["state"] == "TRIGGERED"
    assert event["signal_confirmed"] is True
    assert event["signal_time"] == _time(10)
    assert event["signal_price"] == rows[-1]["close"]
    assert event["formal_completion"] is False
    assert event["execution_allowed"] is False
    assert event["execution_claimed"] is False
    marker = result["display"]["markers"][0]
    assert marker["state"] == "TRIGGERED"
    assert marker["execution_allowed"] is False
    assert marker["formal_bsp"] is True


def test_append_preserves_first_signal_time_and_price_across_proof_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda event: True)

    proof = iter((
        ("proof-a", _time(8)),
        ("proof-b", _time(11)),
        ("proof-c", _time(12)),
        ("proof-d", _time(13)),
    ))

    def derive(**_kwargs):
        revision, fractal_time = next(proof)
        return {
            "events": [_raw_event(
                proof_revision=revision,
                fractal_confirmation_time=fractal_time,
            )],
            "diagnostics": {"considered": 1},
        }

    monkeypatch.setattr(
        fractal_bsp,
        "derive_fractal_bsp_events",
        derive,
    )
    first_rows = _rows(10)
    first = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(GENERATION_A),
        terminal_source=_terminal_source(offset=4, count=10),
        klines=first_rows,
        l0_segments=_l0_segments(count=10),
        symbol="XAUUSD",
        base_level="1M",
        observed_at="2026-10-20T09:40:03+08:00",
    )
    second_rows = _rows(11)
    second = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(GENERATION_B),
        terminal_source=_terminal_source(offset=4, count=11),
        klines=second_rows,
        l0_segments=_l0_segments(count=11),
        symbol="XAUUSD",
        base_level="1M",
        previous_state=first["state"],
        observed_at="2026-10-20T09:41:02+08:00",
    )

    assert second["state"]["previous_prefix_verified"] is True
    assert second["events"][0]["signal_time"] == _time(10)
    assert second["events"][0]["signal_price"] == first_rows[-1]["close"]
    assert second["events"][0]["current_proof_revision"] == "proof-b"
    assert second["events"][0]["fractal_confirmation_time"] == _time(8)
    assert second["events"][0]["current_fractal_confirmation_time"] == _time(11)
    assert second["state"]["records"]["mt5-fractal-fixed-endpoint"][
        "first_trigger_fractal_evidence"
    ]["evidence_time"] == _time(8)
    assert second["state"]["scope"] == {"symbol": "XAUUSD", "base_level": "1M"}
    assert second["state"]["expire_minutes"] == 30
    assert second["state"]["algorithm_revision"] == ALGORITHM_A

    rebuilt = build_fractal_bsp_display(
        markers=second["display"]["markers"],
        symbol="XAUUSD",
        base_level="1M",
        source_generation_revision=GENERATION_B,
    )
    assert validate_fractal_bsp_display(
        rebuilt,
        GENERATION_B,
        expected_symbol="XAUUSD",
        expected_base_level="1M",
    ) == []

    config_reset = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(GENERATION_B),
        terminal_source=_terminal_source(offset=4, count=12),
        klines=_rows(12),
        l0_segments=_l0_segments(count=12),
        symbol="XAUUSD",
        base_level="1M",
        previous_state=second["state"],
        observed_at="config-change",
        expire_minutes=31,
    )
    assert config_reset["state"]["previous_prefix_verified"] is False
    assert config_reset["state"]["expire_minutes"] == 31

    algorithm_reset = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(GENERATION_B, ALGORITHM_B),
        terminal_source=_terminal_source(offset=4, count=13),
        klines=_rows(13),
        l0_segments=_l0_segments(count=13),
        symbol="XAUUSD",
        base_level="1M",
        previous_state=config_reset["state"],
        observed_at="algorithm-change",
        expire_minutes=31,
    )
    assert algorithm_reset["state"]["previous_prefix_verified"] is False
    assert algorithm_reset["state"]["algorithm_revision"] == ALGORITHM_B


@pytest.mark.parametrize(("breach", "expected"), [(True, "INVALIDATED"), (False, "WITHDRAWN")])
def test_missing_proof_is_invalidated_by_price_or_withdrawn(
    monkeypatch: pytest.MonkeyPatch, breach: bool, expected: str,
) -> None:
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda event: True)
    monkeypatch.setattr(
        fractal_bsp,
        "derive_fractal_bsp_events",
        lambda **_kwargs: {"events": [_raw_event()], "diagnostics": {}},
    )
    first = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(), terminal_source=_terminal_source(offset=4, count=10),
        klines=_rows(10), l0_segments=_l0_segments(count=10),
        symbol="XAUUSD", base_level="1M", observed_at="first",
    )

    monkeypatch.setattr(
        fractal_bsp,
        "derive_fractal_bsp_events",
        lambda **_kwargs: {"events": [], "diagnostics": {}},
    )
    rows = _rows(11)
    if breach:
        rows[-1]["low"] = 7.5
    ended = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(), terminal_source=_terminal_source(offset=4, count=11),
        klines=rows, l0_segments=_l0_segments(count=11),
        symbol="XAUUSD", base_level="1M", previous_state=first["state"],
        observed_at="second",
    )

    record = ended["state"]["records"]["mt5-fractal-fixed-endpoint"]
    assert record["state"] == expected
    assert ended["events"] == []
    assert ended["display"]["markers"] == []


def test_one_minute_signal_uses_bar_close_not_open_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda event: True)
    monkeypatch.setattr(
        fractal_bsp,
        "derive_fractal_bsp_events",
        lambda **_kwargs: {"events": [_raw_event()], "diagnostics": {}},
    )
    result = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(), terminal_source=_terminal_source(offset=4, count=10),
        klines=_rows(10), l0_segments=_l0_segments(count=10),
        symbol="XAUUSD", base_level="1M", observed_at="now",
    )

    assert result["events"][0]["signal_time"] == _time(10)
    assert result["events"][0]["signal_price_basis"] == (
        "first_processed_closed_1M_bar_close_not_fill"
    )


def test_mt5_uses_its_own_minute_expiry_without_stock_bar_age_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda event: True)
    monkeypatch.setattr(
        fractal_bsp,
        "derive_fractal_bsp_events",
        lambda **_kwargs: {"events": [_raw_event()], "diagnostics": {}},
    )
    first = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(), terminal_source=_terminal_source(offset=4, count=10),
        klines=_rows(10), l0_segments=_l0_segments(count=10),
        symbol="XAUUSD", base_level="1M", observed_at="first",
    )
    expired = fractal_bsp.build_mt5_fractal_signals(
        bundle=_bundle(), terminal_source=_terminal_source(offset=4, count=41),
        klines=_rows(41), l0_segments=_l0_segments(count=41),
        symbol="XAUUSD", base_level="1M", previous_state=first["state"],
        observed_at="later", expire_minutes=30,
    )

    assert expired["events"] == []
    assert expired["display"]["markers"] == []
    assert expired["state"]["records"]["mt5-fractal-fixed-endpoint"]["state"] == "EXPIRED"

