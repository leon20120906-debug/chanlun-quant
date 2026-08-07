from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from chan_recursive_engine.chan_core.Math.MACD import CMACD


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_time_key(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _row_time_key(row: Mapping[str, Any]) -> datetime | None:
    existing = row.get("time_key")
    if isinstance(existing, datetime):
        return existing
    return parse_time_key(row.get("time"))


def compute_macd_rows(
    klines: Sequence[Mapping[str, Any]],
    *,
    fast: int = 24,
    slow: int = 52,
    signal: int = 18,
) -> list[dict[str, Any]]:
    rows = [dict(item) for item in klines]
    rows.sort(key=lambda item: _row_time_key(item) or datetime.min)
    model = CMACD(fastperiod=int(fast), slowperiod=int(slow), signalperiod=int(signal))
    result: list[dict[str, Any]] = []
    for raw in rows:
        time_key = _row_time_key(raw)
        if time_key is None:
            continue
        close = _as_float(raw.get("close"))
        item = model.add(close)
        result.append(
            {
                "time": str(raw.get("time") or ""),
                "time_key": time_key,
                "close": close,
                "dif": float(item.DIF),
                "dea": float(item.DEA),
                "macd": float(item.macd),
            }
        )
    return result
