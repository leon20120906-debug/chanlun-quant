"""Closed-bar selection shared by structure, MACD, and online decisions."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence


_PERIOD_MINUTES = {
    "1M": 1,
    "5M": 5,
    "15M": 15,
    "30M": 30,
    "60M": 60,
    "1H": 60,
    "4H": 240,
    "1D": 1440,
}
_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y.%m.%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y.%m.%d %H:%M",
)


def period_delta(base_level: str) -> timedelta:
    level = str(base_level or "").strip().upper()
    minutes = _PERIOD_MINUTES.get(level)
    if minutes is None:
        raise ValueError(f"unsupported base level for closed-bar proof: {base_level!r}")
    return timedelta(minutes=minutes)


def parse_kline_open_time(value: Any) -> datetime:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    raise ValueError(f"invalid kline time: {value!r}")


def kline_close_time(row: Mapping[str, Any], *, base_level: str) -> datetime:
    raw = row.get("time") or row.get("datetime") or row.get("timestamp")
    return parse_kline_open_time(raw) + period_delta(base_level)


def select_proven_closed_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    as_of_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return only bars with a later-row proof, or an explicit UTC clock proof.

    The repository's persisted MT5 timestamps may reflect broker-time
    formatting, so production does not infer closure from the workstation
    clock.  With no explicit ``as_of_utc``, every row except the final source
    row is proven closed by the existence of a strictly later row.  Tests or a
    future fetch adapter with a verified UTC domain may pass ``as_of_utc`` to
    use the configured period for the final row as well.
    """
    delta = period_delta(base_level)
    normalized: list[tuple[datetime, dict[str, Any]]] = []
    previous_open: datetime | None = None
    for raw in rows:
        if not isinstance(raw, Mapping):
            raise ValueError("kline rows must be mappings")
        value = raw.get("time") or raw.get("datetime") or raw.get("timestamp")
        opened = parse_kline_open_time(value)
        if previous_open is not None and opened <= previous_open:
            raise ValueError("kline rows must be strictly increasing by open time")
        previous_open = opened
        normalized.append((opened, deepcopy(dict(raw))))
    if as_of_utc is None:
        return [row for _, row in normalized[:-1]]
    cutoff = as_of_utc
    if cutoff.tzinfo is not None:
        cutoff = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
    return [row for opened, row in normalized if opened + delta <= cutoff]


__all__ = [
    "kline_close_time",
    "parse_kline_open_time",
    "period_delta",
    "select_proven_closed_rows",
]
