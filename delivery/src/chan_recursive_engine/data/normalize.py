from __future__ import annotations

from typing import Any, Mapping, Sequence


def normalize_kline_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in rows:
        item = dict(raw)
        normalized.append(
            {
                "time": str(item.get("time") or item.get("datetime") or item.get("timestamp") or item.get("date") or ""),
                "open": float(item.get("open", 0.0) or 0.0),
                "high": float(item.get("high", 0.0) or 0.0),
                "low": float(item.get("low", 0.0) or 0.0),
                "close": float(item.get("close", 0.0) or 0.0),
                "volume": float(item.get("volume", 0.0) or 0.0),
                **({"symbol": str(item.get("symbol") or item.get("code") or "").strip()} if item.get("symbol") or item.get("code") else {}),
            }
        )
    return normalized
