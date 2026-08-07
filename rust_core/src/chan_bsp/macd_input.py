"""Causal, prefix-bounded MACD row sharing.

The MACD implementation is forward recursive, so a validated full frozen
series may be computed once and sliced for replay.  This module makes the
otherwise implicit boundary explicit: a builder may consume only rows aligned
one-for-one with its current K-line prefix.
"""
from __future__ import annotations

import math
import hashlib
import json
from datetime import datetime
from typing import Any, Mapping, Sequence


class ValidatedMacdRows(list[dict[str, Any]]):
    """MACD rows proven to match one exact, strictly increasing K-line prefix."""

    __slots__ = (
        "source_count",
        "source_first_time",
        "source_last_time",
        "source_first_close",
        "source_last_close",
        "macd_revision",
        "_prefix_revisions",
    )

    def __init__(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        source_count: int,
        source_first_time: datetime | None,
        source_last_time: datetime | None,
        source_first_close: float | None,
        source_last_close: float | None,
        macd_revision: str = "",
        prefix_revisions: Sequence[str] | None = None,
    ) -> None:
        super().__init__(dict(row) for row in rows)
        self.source_count = int(source_count)
        self.source_first_time = source_first_time
        self.source_last_time = source_last_time
        self.source_first_close = source_first_close
        self.source_last_close = source_last_close
        if macd_revision:
            self.macd_revision = str(macd_revision)
            self._prefix_revisions = tuple(prefix_revisions or ())
        else:
            self._prefix_revisions = _macd_prefix_revisions(self)
            self.macd_revision = self._prefix_revisions[len(self)]


def _revision_payload_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "time": str(row.get("time") or row.get("time_key") or ""),
        "macd": float(row.get("macd") or 0.0),
        "dif": float(row.get("dif") or 0.0),
        "dea": float(row.get("dea") or 0.0),
    }


def _macd_prefix_revisions(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[str, ...]:
    """Return the exact canonical revision for every prefix, including empty."""
    hasher = hashlib.sha256()
    hasher.update(b"[")
    revisions: list[str] = []

    def current_revision() -> str:
        current = hasher.copy()
        current.update(b"]")
        return "sha256:" + current.hexdigest()

    revisions.append(current_revision())
    for index, row in enumerate(rows):
        if index:
            hasher.update(b",")
        hasher.update(
            json.dumps(
                _revision_payload_row(row),
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        revisions.append(current_revision())
    return tuple(revisions)


def _kline_time(row: Mapping[str, Any]) -> datetime | None:
    from chan_recursive_engine.signals.indicators.macd import parse_time_key

    return parse_time_key(
        row.get("time")
        or row.get("datetime")
        or row.get("timestamp")
        or row.get("time_key")
    )


def _macd_time(row: Mapping[str, Any]) -> datetime | None:
    value = row.get("time_key")
    if isinstance(value, datetime):
        declared = row.get("time")
        if declared not in (None, ""):
            from chan_recursive_engine.signals.indicators.macd import (
                parse_time_key,
            )

            if parse_time_key(declared) != value:
                return None
        return value
    from chan_recursive_engine.signals.indicators.macd import parse_time_key

    return parse_time_key(row.get("time") or value)


def _close(row: Mapping[str, Any]) -> float | None:
    try:
        value = float(row.get("close"))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _endpoints_match(
    klines: Sequence[Mapping[str, Any]], rows: ValidatedMacdRows
) -> bool:
    if len(klines) != rows.source_count or len(rows) != rows.source_count:
        return False
    if not klines:
        return True
    return bool(
        _kline_time(klines[0]) == rows.source_first_time
        and _kline_time(klines[-1]) == rows.source_last_time
        and _close(klines[0]) == rows.source_first_close
        and _close(klines[-1]) == rows.source_last_close
    )


def resolve_prefix_macd_rows(
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
) -> ValidatedMacdRows:
    """Return rows aligned exactly to ``klines`` or reject the input.

    Passing more rows than the current prefix is an error, even when their
    indicator values would not enter a segment interval, because those rows
    would still contaminate ``macd_revision`` with future information.
    """
    kline_rows = [dict(row) for row in klines if isinstance(row, Mapping)]
    if len(kline_rows) != len(klines):
        raise ValueError("K-line prefix contains a non-mapping row")
    if isinstance(macd_rows, ValidatedMacdRows) and _endpoints_match(
        kline_rows, macd_rows
    ):
        return macd_rows
    if macd_rows is None:
        from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

        candidate_rows = compute_macd_rows(kline_rows)
    else:
        candidate_rows = [
            dict(row) for row in macd_rows if isinstance(row, Mapping)
        ]
        if len(candidate_rows) != len(macd_rows):
            raise ValueError("precomputed MACD prefix contains a non-mapping row")
    if len(candidate_rows) != len(kline_rows):
        raise ValueError(
            "precomputed MACD row count must equal current K-line prefix row count"
        )
    kline_times = [_kline_time(row) for row in kline_rows]
    macd_times = [_macd_time(row) for row in candidate_rows]
    if any(value is None for value in kline_times + macd_times):
        raise ValueError("K-line/MACD prefix contains an invalid timestamp")
    if any(left >= right for left, right in zip(kline_times, kline_times[1:])):
        raise ValueError("K-line prefix timestamps must be strictly increasing")
    if kline_times != macd_times:
        raise ValueError("precomputed MACD timestamp does not match K-line prefix")
    kline_closes = [_close(row) for row in kline_rows]
    macd_closes = [_close(row) for row in candidate_rows]
    if any(value is None for value in kline_closes + macd_closes):
        raise ValueError("K-line/MACD prefix contains an invalid close")
    if kline_closes != macd_closes:
        raise ValueError("precomputed MACD close does not match K-line prefix")
    return ValidatedMacdRows(
        candidate_rows,
        source_count=len(kline_rows),
        source_first_time=kline_times[0] if kline_times else None,
        source_last_time=kline_times[-1] if kline_times else None,
        source_first_close=kline_closes[0] if kline_closes else None,
        source_last_close=kline_closes[-1] if kline_closes else None,
    )


def slice_prefix_macd_rows(
    full_rows: ValidatedMacdRows,
    prefix_klines: Sequence[Mapping[str, Any]],
) -> ValidatedMacdRows:
    """Create a trusted current-prefix slice from one validated frozen series."""
    count = len(prefix_klines)
    if count > full_rows.source_count:
        raise ValueError("MACD prefix exceeds validated frozen source")
    if len(full_rows._prefix_revisions) <= count:
        raise ValueError("full MACD series is missing canonical prefix revisions")
    sliced = ValidatedMacdRows(
        full_rows[:count],
        source_count=count,
        source_first_time=full_rows.source_first_time if count else None,
        source_last_time=_macd_time(full_rows[count - 1]) if count else None,
        source_first_close=full_rows.source_first_close if count else None,
        source_last_close=_close(full_rows[count - 1]) if count else None,
        macd_revision=full_rows._prefix_revisions[count],
    )
    if not _endpoints_match(prefix_klines, sliced):
        raise ValueError("MACD prefix slice does not match current K-line prefix")
    return sliced


def advance_prefix_macd_rows(
    *,
    full_rows: ValidatedMacdRows,
    prefix_rows: ValidatedMacdRows,
    prefix_klines: Sequence[Mapping[str, Any]],
) -> ValidatedMacdRows:
    """Advance one trusted MACD prefix in place without copying old rows.

    The full frozen series remains the sole source.  The caller may only grow
    the current prefix, and the resulting revision is the precomputed exact
    canonical revision for that target count.
    """
    target_count = len(prefix_klines)
    current_count = len(prefix_rows)
    if target_count < current_count:
        raise ValueError("validated MACD prefix cannot shrink")
    if target_count > full_rows.source_count:
        raise ValueError("MACD prefix exceeds validated frozen source")
    if len(full_rows._prefix_revisions) <= target_count:
        raise ValueError("full MACD series is missing canonical prefix revisions")
    if (
        prefix_rows.source_count != current_count
        or prefix_rows.macd_revision
        != full_rows._prefix_revisions[current_count]
        or (
            current_count
            and (
                prefix_rows[0] != full_rows[0]
                or prefix_rows[-1] != full_rows[current_count - 1]
            )
        )
    ):
        raise ValueError("current MACD prefix is not bound to the frozen source")
    prefix_rows.extend(
        dict(full_rows[index]) for index in range(current_count, target_count)
    )
    prefix_rows.source_count = target_count
    prefix_rows.source_first_time = (
        full_rows.source_first_time if target_count else None
    )
    prefix_rows.source_last_time = (
        _macd_time(full_rows[target_count - 1]) if target_count else None
    )
    prefix_rows.source_first_close = (
        full_rows.source_first_close if target_count else None
    )
    prefix_rows.source_last_close = (
        _close(full_rows[target_count - 1]) if target_count else None
    )
    prefix_rows.macd_revision = full_rows._prefix_revisions[target_count]
    if not _endpoints_match(prefix_klines, prefix_rows):
        raise ValueError("advanced MACD prefix does not match current K-line prefix")
    return prefix_rows


__all__ = [
    "ValidatedMacdRows",
    "advance_prefix_macd_rows",
    "resolve_prefix_macd_rows",
    "slice_prefix_macd_rows",
]
