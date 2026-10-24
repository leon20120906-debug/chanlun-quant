from __future__ import annotations

from datetime import datetime
from typing import Any

from ...io.mt5_chunked import fetch_mt5_klines_chunked


def fetch_mt5_klines(
    *,
    symbol: str,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    chunk_days: int = 14,
) -> list[dict[str, Any]]:
    return fetch_mt5_klines_chunked(
        symbol=symbol,
        base_level=base_level,
        start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive,
        chunk_days=chunk_days,
    )
