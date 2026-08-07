from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from .data_sources import fetch_klines_from_source, normalize_base_level, normalize_data_source, resolve_market
from .loaders import load_klines
from .mt5_chunked import parse_date as _parse_date
from .mt5_chunked import resolve_end_date as _resolve_end_date


def load_or_fetch_klines(
    *,
    data_source: str,
    input_path: str | Path | None,
    symbol: str,
    base_level: str,
    start_date: str,
    end_date: str,
    chunk_days: int = 14,
    market: str = "auto",
    instrument: str = "stock",
    max_retry: int = 3,
    max_bars: int = 120000,
    yfinance_auto_adjust: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    source = normalize_data_source(str(data_source))
    resolved_symbol = str(symbol).strip()
    resolved_base_level = normalize_base_level(str(base_level))

    if source == "file":
        if input_path is None:
            raise RuntimeError("data_source=file requires input_path")
        rows = [item.to_dict() for item in load_klines(input_path)]
        if not rows:
            raise RuntimeError("input file has no klines")
        actual_symbol = str(rows[0].get("symbol") or resolved_symbol or "UNKNOWN")
        return rows, {
            "data_source": "file",
            "input": str(Path(input_path)),
            "symbol": actual_symbol,
            "base_level": resolved_base_level,
            "actual_start": str(rows[0]["time"]),
            "actual_end": str(rows[-1]["time"]),
        }

    start_dt = _parse_date(str(start_date))
    end_dt_exclusive = _resolve_end_date(str(end_date))
    if end_dt_exclusive <= start_dt:
        raise RuntimeError(f"invalid date range: {start_dt} -> {end_dt_exclusive}")

    market_text = resolve_market(data_source=source, market=str(market))
    rows = fetch_klines_from_source(
        data_source=source,
        symbol=resolved_symbol,
        base_level=resolved_base_level,
        start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive,
        chunk_days=int(chunk_days),
        market=market_text,
        instrument=str(instrument),
        max_retry=int(max_retry),
        max_bars=int(max_bars),
        yfinance_auto_adjust=bool(yfinance_auto_adjust),
    )
    if not rows:
        raise RuntimeError(f"no klines fetched from {source} for {resolved_symbol}")
    return rows, {
        "data_source": source,
        "symbol": resolved_symbol,
        "base_level": resolved_base_level,
        "market": market_text,
        "instrument": str(instrument),
        "start_date": start_dt.strftime("%Y-%m-%d"),
        "end_date_exclusive": end_dt_exclusive.strftime("%Y-%m-%d"),
        "actual_start": str(rows[0]["time"]),
        "actual_end": str(rows[-1]["time"]),
        "chunk_days": int(chunk_days),
    }


def build_default_prefix(
    *,
    source_meta: dict[str, Any],
    symbol: str,
    base_level: str,
) -> str:
    source = str(source_meta.get("data_source") or "file").lower()
    if source == "file":
        input_path = source_meta.get("input")
        if input_path:
            return f"{Path(str(input_path)).stem}_alternating_v3"
        return f"{str(symbol).lower()}_{str(base_level).lower()}_file_alternating_v3"

    start_text = str(source_meta.get("start_date") or "").replace("-", "")
    end_text = str(source_meta.get("end_date_exclusive") or "").replace("-", "")
    return f"{str(symbol).lower()}_{str(base_level).lower()}_{source}_{start_text}_{end_text}_alternating_v3"


def normalize_snapshot_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for row in rows:
        normalized.append(
            {
                "time": str(row.get("time") or ""),
                "open": float(row.get("open", 0.0) or 0.0),
                "high": float(row.get("high", 0.0) or 0.0),
                "low": float(row.get("low", 0.0) or 0.0),
                "close": float(row.get("close", 0.0) or 0.0),
                "volume": float(row.get("volume", 0.0) or 0.0),
                "symbol": str(row.get("symbol") or ""),
            }
        )
    return normalized


__all__ = [
    "build_default_prefix",
    "load_or_fetch_klines",
    "normalize_snapshot_rows",
]
