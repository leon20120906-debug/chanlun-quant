from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any


def parse_date(date_text: str) -> datetime:
    return datetime.strptime(str(date_text).strip(), "%Y-%m-%d")


def resolve_end_date(end_date_text: str) -> datetime:
    if str(end_date_text or "").strip():
        return parse_date(str(end_date_text))
    today = datetime.now().date()
    return datetime.combine(today + timedelta(days=1), datetime.min.time())


def _timeframe_from_level(base_level: str) -> int:
    try:
        import MetaTrader5 as mt5
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"MetaTrader5 import failed: {exc}") from exc

    timeframe_map = {
        "1M": mt5.TIMEFRAME_M1,
        "5M": mt5.TIMEFRAME_M5,
        "15M": mt5.TIMEFRAME_M15,
        "30M": mt5.TIMEFRAME_M30,
        "60M": mt5.TIMEFRAME_H1,
        "1H": mt5.TIMEFRAME_H1,
        "4H": mt5.TIMEFRAME_H4,
        "1D": mt5.TIMEFRAME_D1,
    }
    key = str(base_level or "").strip().upper()
    if key not in timeframe_map:
        supported = ", ".join(sorted(timeframe_map.keys()))
        raise ValueError(f"unsupported base level: {base_level}; supported={supported}")
    return int(timeframe_map[key])


def _format_mt5_display_time(ts: int) -> str:
    # Match the legacy MT5 time basis.
    # pandas.to_datetime(..., unit='s') interprets MT5 epoch seconds as a naive UTC timestamp.
    # The downstream MQ5 drawing flow already expects that same time basis.
    return datetime.utcfromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")


def _normalize_rates(rates: Any, symbol: str) -> list[tuple[int, dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    for raw in rates:
        ts = int(raw["time"])
        dt_text = _format_mt5_display_time(ts)
        volume = float(raw["tick_volume"]) if "tick_volume" in raw.dtype.names else float(raw.get("volume", 0.0))
        rows.append(
            (
                int(ts),
                {
                    "time": dt_text,
                    "open": float(raw["open"]),
                    "high": float(raw["high"]),
                    "low": float(raw["low"]),
                    "close": float(raw["close"]),
                    "volume": volume,
                    "symbol": str(symbol),
                },
            )
        )
    return rows


def fetch_mt5_klines_chunked(
    *,
    symbol: str,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    chunk_days: int = 14,
) -> list[dict[str, Any]]:
    if end_dt_exclusive <= start_dt:
        raise RuntimeError(f"invalid date range: {start_dt} -> {end_dt_exclusive}")

    try:
        import MetaTrader5 as mt5
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"MetaTrader5 import failed: {exc}") from exc

    timeframe = _timeframe_from_level(base_level)
    if not mt5.initialize():
        raise RuntimeError(f"mt5 initialize failed: {mt5.last_error()}")
    try:
        if not mt5.symbol_select(symbol, True):
            raise RuntimeError(f"mt5 symbol_select failed for {symbol}: {mt5.last_error()}")

        chunk_span = timedelta(days=max(1, int(chunk_days)))
        merged: dict[int, dict[str, Any]] = {}
        cursor = start_dt
        while cursor < end_dt_exclusive:
            chunk_end = min(cursor + chunk_span, end_dt_exclusive)
            chunk_begin_ts = int(cursor.timestamp())
            chunk_end_ts = int(chunk_end.timestamp())
            rates = mt5.copy_rates_range(symbol, timeframe, cursor, chunk_end)
            if rates is None:
                raise RuntimeError(
                    f"mt5 copy_rates_range failed: symbol={symbol}, begin={cursor}, end={chunk_end}, err={mt5.last_error()}"
                )
            for ts, row in _normalize_rates(rates, symbol):
                if ts < chunk_begin_ts or ts >= chunk_end_ts:
                    continue
                merged[ts] = row
            cursor = chunk_end
        return [merged[ts] for ts in sorted(merged.keys())]
    finally:
        mt5.shutdown()


__all__ = ["fetch_mt5_klines_chunked", "parse_date", "resolve_end_date"]
