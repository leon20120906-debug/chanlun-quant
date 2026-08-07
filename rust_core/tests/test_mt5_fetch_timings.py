from __future__ import annotations

import sys
from datetime import datetime

from mt5_sync_support.fetch import fetch_mt5_klines_chunked


def test_mt5_fetch_reports_probe_lifecycle_timings(monkeypatch):
    calls = {"initialize": 0, "select": 0, "copy": 0, "shutdown": 0}

    class FakeMt5:
        TIMEFRAME_M1 = object()
        TIMEFRAME_M5 = object()
        TIMEFRAME_M15 = object()
        TIMEFRAME_M30 = object()
        TIMEFRAME_H1 = object()
        TIMEFRAME_H4 = object()
        TIMEFRAME_D1 = object()

        @staticmethod
        def initialize():
            calls["initialize"] += 1
            return True

        @staticmethod
        def symbol_select(symbol, enabled):
            assert symbol == "XAUUSD"
            assert enabled is True
            calls["select"] += 1
            return True

        @staticmethod
        def copy_rates_range(symbol, timeframe, start, end):
            del symbol, timeframe
            calls["copy"] += 1
            raw_time = int(start.timestamp())
            return [
                {
                    "time": raw_time,
                    "open": 1.0,
                    "high": 2.0,
                    "low": 1.0,
                    "close": 1.5,
                    "tick_volume": 3,
                }
            ] if start < end else []

        @staticmethod
        def last_error():
            return (0, "ok")

        @staticmethod
        def shutdown():
            calls["shutdown"] += 1

    monkeypatch.setitem(sys.modules, "MetaTrader5", FakeMt5)
    timings: dict[str, float] = {}
    rows = fetch_mt5_klines_chunked(
        "XAUUSD",
        "1M",
        datetime(2026, 1, 1),
        datetime(2026, 1, 2),
        chunk_days=1,
        timings=timings,
    )
    assert rows
    assert calls == {"initialize": 1, "select": 1, "copy": 1, "shutdown": 1}
    assert {
        "initialize",
        "symbol_select",
        "query",
        "shutdown",
    } <= set(timings)
    assert all(isinstance(timings[key], float) and timings[key] >= 0.0 for key in timings)
