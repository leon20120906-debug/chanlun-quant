from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ...a_share.kline_cache import load_or_fetch_symbol_klines
from ...a_share.models import StockMeta
from ...a_share.universe import load_universe_csv


def fetch_a_share_klines(
    *,
    symbol: str,
    cache_root: str | Path,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    data_source: str = "tdx",
    max_retry: int = 3,
    max_bars: int = 20000,
    refresh: bool = True,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    min_rows_for_cache: int = 800,
) -> list[dict[str, Any]]:
    return load_or_fetch_symbol_klines(
        symbol=symbol,
        cache_root=cache_root,
        base_level=base_level,
        start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive,
        data_source=data_source,
        max_retry=max_retry,
        max_bars=max_bars,
        refresh=refresh,
        fetcher=fetcher,
        min_rows_for_cache=min_rows_for_cache,
    )


def load_a_share_universe(path: str | Path) -> list[StockMeta]:
    return load_universe_csv(path)
