from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Mapping

_log = logging.getLogger(__name__)


class RealTimeDataFeed:
    """Polls akshare / eastmoney for real-time quotes and minute klines.

    All methods are designed to degrade gracefully when *akshare* is not
    installed – they return empty structures rather than raising, so the
    monitor loop can still be tested with a :class:`ConsolePusher`.
    """

    def __init__(self, symbols: list[str]) -> None:
        self.symbols = [str(s).strip() for s in symbols if str(s).strip()]

    # ------------------------------------------------------------------
    # quotes
    # ------------------------------------------------------------------

    def fetch_quotes(self) -> dict[str, dict[str, Any]]:
        """Return ``{symbol: {price, change, volume, time, name, ...}}``.

        Uses ``akshare.stock_zh_a_spot_em()`` under the hood.  Returns an
        empty dict if the library is unavailable or the call fails.
        """
        rows = self._call_spot_em()
        if not rows:
            return {}
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            code = str(row.get("代码") or row.get("code") or "").strip()
            if code not in self.symbols:
                continue
            result[code] = {
                "symbol": code,
                "name": str(row.get("名称") or row.get("name") or "").strip(),
                "price": _as_float(row.get("最新价") or row.get("price")),
                "change": _as_float(row.get("涨跌幅") or row.get("change")),
                "volume": _as_float(row.get("成交量") or row.get("volume")),
                "time": str(row.get("更新时间") or row.get("time") or "").strip(),
            }
        return result

    def fetch_quote(self, symbol: str) -> dict[str, Any]:
        """Fetch a single symbol's real-time quote."""
        quotes = self.fetch_quotes()
        return quotes.get(str(symbol).strip(), {})

    # ------------------------------------------------------------------
    # minute klines
    # ------------------------------------------------------------------

    def fetch_minute_klines(self, symbol: str, period: str = "1") -> list[dict[str, Any]]:
        """Fetch recent 1‑minute klines for *symbol*.

        Uses ``akshare.stock_zh_a_minute()``.  The returned rows are
        normalised to the dict shape expected by the Chan engine:

        .. code-block:: python

            {
                "time":  str,   # "2024-01-15 09:35"
                "open":  float,
                "high":  float,
                "low":   float,
                "close": float,
                "volume": float,
            }
        """
        rows = self._call_minute(symbol, period)
        return _normalise_minute_rows(rows)

    def _call_spot_em(self) -> list[dict[str, Any]]:
        try:
            import akshare as ak  # type: ignore[import-untyped]
        except ImportError:
            _log.debug("akshare not installed – returning empty quote snapshot")
            return []
        try:
            df = ak.stock_zh_a_spot_em()
            if df is None or df.empty:
                return []
            return df.to_dict(orient="records")
        except Exception:
            _log.warning("akshare.stock_zh_a_spot_em() failed", exc_info=True)
            return []

    def _call_minute(self, symbol: str, period: str) -> list[dict[str, Any]]:
        try:
            import akshare as ak  # type: ignore[import-untyped]
        except ImportError:
            _log.debug("akshare not installed – returning empty minute klines")
            return []
        try:
            df = ak.stock_zh_a_minute(symbol=str(symbol).strip(), period=period)
            if df is None or df.empty:
                return []
            return df.to_dict(orient="records")
        except Exception:
            _log.warning(
                "akshare.stock_zh_a_minute(%s) failed", symbol, exc_info=True
            )
            return []


# ------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalise_minute_rows(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert akshare minute rows into the standard kline shape."""
    if not raw:
        return []
    normalised: list[dict[str, Any]] = []
    for row in raw:
        time_str = str(
            row.get("时间") or row.get("time") or row.get("day") or ""
        ).strip()
        normalised.append(
            {
                "time": time_str,
                "open": _as_float(row.get("开盘") or row.get("open")),
                "high": _as_float(row.get("最高") or row.get("high")),
                "low": _as_float(row.get("最低") or row.get("low")),
                "close": _as_float(row.get("收盘") or row.get("close")),
                "volume": _as_float(row.get("成交量") or row.get("volume")),
            }
        )
    return normalised
