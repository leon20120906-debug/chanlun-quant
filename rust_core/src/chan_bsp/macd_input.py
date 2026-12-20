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
from collections import OrderedDict
from datetime import datetime
from types import MappingProxyType
from typing import Any, Iterator, Mapping, Sequence, overload


# The fast path is deliberately capability-gated.  A public caller can still
# construct ``KlinePrefixView(rows)`` for compatibility, but that view is not
# trusted to be a complete closed prefix and therefore never enters the
# single-state MACD recurrence.  Only the production adapter's private
# factory owns this token.
_TRUSTED_PREFIX_CAPABILITY = object()


def _time_token(row: Mapping[str, Any]) -> str:
    value = (
        row.get("time")
        or row.get("datetime")
        or row.get("timestamp")
        or row.get("time_key")
        or ""
    )
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _order_revision(time_index: Sequence[datetime], raw_tokens: Sequence[str]) -> str:
    payload = {
        "count": len(time_index),
        "times": [value.isoformat() for value in time_index],
        "raw_tokens": list(raw_tokens),
    }
    return "sha256:" + hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _immutable_row(row: Mapping[str, Any]) -> Mapping[str, Any]:
    return row if isinstance(row, MappingProxyType) else MappingProxyType(dict(row))


def _readonly_row(row: Mapping[str, Any]) -> Mapping[str, Any]:
    """Expose a source row without handing callers a writable raw mapping."""
    if isinstance(row, MappingProxyType):
        return row
    try:
        return MappingProxyType(row)  # type: ignore[arg-type]
    except TypeError:
        return MappingProxyType(dict(row))


class _LazyPrefixRevisions(Sequence[str]):
    """Indexable prefix revisions without eagerly hashing every prefix.

    The previous implementation materialised one SHA-256 digest per bar even
    though production only needs the current full-prefix revision.  Keeping
    one unfinished full-prefix state and hashing arbitrary shorter prefixes
    only on demand preserves the old slice/advance API without per-bar digest
    storage on the normal path.
    """

    __slots__ = ("_rows", "_cache", "_full_hasher")

    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        # Prefix revisions are snapshots.  Keeping immutable row mappings here
        # prevents a caller mutating a returned row from changing a revision
        # observed by a successor snapshot.
        self._rows = tuple(_immutable_row(row) for row in rows)
        self._cache: dict[int, str] = {}
        hasher = hashlib.sha256()
        hasher.update(b"[")
        for index, row in enumerate(self._rows):
            if index:
                hasher.update(b",")
            hasher.update(_revision_row_bytes(row))
        self._full_hasher = hasher
        self._cache[len(self._rows)] = _revision_digest(hasher)

    @classmethod
    def _from_state(
        cls,
        rows: Sequence[Mapping[str, Any]],
        hasher: Any,
    ) -> "_LazyPrefixRevisions":
        instance = cls.__new__(cls)
        instance._rows = tuple(_immutable_row(row) for row in rows)
        instance._cache = {len(instance._rows): _revision_digest(hasher)}
        instance._full_hasher = hasher.copy()
        return instance

    def copy_state(self) -> Any:
        """Return a copyable unfinished canonical SHA-256 state."""
        return self._full_hasher.copy()

    def append_rows(
        self,
        rows: Sequence[Mapping[str, Any]],
    ) -> "_LazyPrefixRevisions":
        appended = tuple(_immutable_row(row) for row in rows)
        hasher = self._full_hasher.copy()
        offset = len(self._rows)
        for index, row in enumerate(appended):
            if offset + index:
                hasher.update(b",")
            hasher.update(_revision_row_bytes(row))
        return self._from_state(self._rows + appended, hasher)

    def __len__(self) -> int:
        return len(self._rows) + 1

    def __getitem__(self, index: int | slice) -> str | tuple[str, ...]:
        if isinstance(index, slice):
            start, stop, step = index.indices(len(self))
            return tuple(self[item] for item in range(start, stop, step))
        item = int(index)
        if item < 0:
            item += len(self)
        if item < 0 or item >= len(self):
            raise IndexError(item)
        cached = self._cache.get(item)
        if cached is not None:
            return cached
        hasher = hashlib.sha256()
        hasher.update(b"[")
        for position in range(item):
            row = self._rows[position]
            if position:
                hasher.update(b",")
            hasher.update(_revision_row_bytes(row))
        revision = _revision_digest(hasher)
        self._cache[item] = revision
        return revision


class ValidatedMacdRows(list[dict[str, Any]]):
    """MACD rows proven to match one exact, strictly increasing K-line prefix."""

    __slots__ = (
        "source_count",
        "source_first_time",
        "source_last_time",
        "source_first_close",
        "source_last_close",
        "macd_revision",
        "generation_revision",
        "_time_index",
        "_prefix_revisions",
        "_ema_state",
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
        prefix_revisions: Sequence[str] | _LazyPrefixRevisions | None = None,
        time_index: Sequence[datetime] | None = None,
        generation_revision: str = "",
        ema_state: Sequence[float] | None = None,
        copy_rows: bool = True,
    ) -> None:
        # Fast MACD already emits fresh, normalised dicts.  Avoid copying the
        # complete history a second time there; legacy callers retain the old
        # defensive-copy behaviour by using the default.
        super().__init__(
            (dict(row) for row in rows) if copy_rows else rows  # type: ignore[arg-type]
        )
        self.source_count = int(source_count)
        self.source_first_time = source_first_time
        self.source_last_time = source_last_time
        self.source_first_close = source_first_close
        self.source_last_close = source_last_close
        self.generation_revision = str(generation_revision or "")
        if time_index is None:
            self._time_index = tuple(
                value
                for value in (_macd_time(row) for row in self)
                if value is not None
            )
        else:
            self._time_index = tuple(time_index)
        if isinstance(prefix_revisions, _LazyPrefixRevisions):
            self._prefix_revisions = prefix_revisions
        elif prefix_revisions is not None:
            self._prefix_revisions = tuple(prefix_revisions)
        else:
            self._prefix_revisions = _LazyPrefixRevisions(self)
        self._ema_state = (
            tuple(float(value) for value in ema_state)
            if ema_state is not None and len(ema_state) == 3
            else None
        )
        # Production needs only the current full revision.  Prefix revisions
        # remain lazy and are materialised only by slice/advance callers.
        self.macd_revision = str(macd_revision or self._prefix_revisions[len(self)])

    @property
    def time_index(self) -> tuple[datetime, ...]:
        return self._time_index


class KlinePrefixView(Sequence[Mapping[str, Any]]):
    """Read-only view over a K-line prefix.

    Direct construction is intentionally *untrusted*.  The production adapter
    uses the private capability-gated factory below after its closed-bar
    selector has completed.  A trusted view carries one parsed, strictly
    increasing time index plus an immutable proof binding generation, row
    count, every raw time token, every close, endpoints, and order revision.
    Any source mutation invalidates the proof and causes the resolver to use
    the old strict path.
    """

    __slots__ = (
        "_rows",
        "_time_index",
        "_raw_time_tokens",
        "_close_snapshot",
        "_proof",
        "_trusted",
    )

    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self._rows = rows
        self._time_index: tuple[datetime, ...] | None = None
        self._raw_time_tokens: tuple[str, ...] = ()
        self._close_snapshot: tuple[float, ...] = ()
        self._proof: Mapping[str, Any] = MappingProxyType({})
        self._trusted = False

    @classmethod
    def _from_verified_closed_prefix(
        cls,
        rows: Sequence[Mapping[str, Any]],
        *,
        capability: object,
        generation_revision: str,
        tail_time: datetime | None = None,
        closed_prefix_proven: bool = True,
        time_index: Sequence[datetime] | None = None,
        raw_time_tokens: Sequence[str] | None = None,
        order_revision: str = "",
    ) -> "KlinePrefixView":
        if capability is not _TRUSTED_PREFIX_CAPABILITY:
            raise PermissionError("trusted K-line prefix capability is private")
        generation = str(generation_revision or "").strip()
        if not generation:
            raise ValueError("trusted K-line prefix requires a generation revision")
        view = cls(rows)
        if time_index is not None:
            parsed = list(time_index)
            if len(parsed) != len(rows):
                raise ValueError("K-line prefix time index length mismatch")
            if any(not isinstance(value, datetime) for value in parsed):
                raise ValueError("K-line prefix time index contains an invalid timestamp")
            if any(left >= right for left, right in zip(parsed, parsed[1:])):
                raise ValueError("K-line prefix timestamps must be strictly increasing")
            raw_tokens = list(raw_time_tokens or (_time_token(row) for row in rows))
            if len(raw_tokens) != len(rows):
                raise ValueError("K-line prefix raw time token length mismatch")
            if any(not isinstance(row, Mapping) for row in rows):
                raise ValueError("K-line prefix contains a non-mapping row")
        else:
            parsed = []
            raw_tokens = []
            for row in rows:
                if not isinstance(row, Mapping):
                    raise ValueError("K-line prefix contains a non-mapping row")
                parsed_time = _kline_time(row)
                if parsed_time is None:
                    raise ValueError("K-line prefix contains an invalid timestamp")
                if parsed and parsed_time <= parsed[-1]:
                    raise ValueError("K-line prefix timestamps must be strictly increasing")
                parsed.append(parsed_time)
                raw_tokens.append(_time_token(row))
        close_snapshot = tuple(_close(row) for row in rows)
        if any(value is None for value in close_snapshot):
            raise ValueError("K-line prefix contains an invalid close")
        if tail_time is not None and parsed and tail_time <= parsed[-1]:
            raise ValueError("closed-prefix tail proof must be later than the prefix")
        order = str(order_revision or _order_revision(parsed, raw_tokens))
        proof = {
            "schema_version": "kline_closed_prefix_proof_v1",
            "closed_prefix": bool(closed_prefix_proven),
            "generation_revision": generation,
            "row_count": len(parsed),
            "first_time": parsed[0].isoformat() if parsed else "",
            "last_time": parsed[-1].isoformat() if parsed else "",
            "tail_time": tail_time.isoformat() if tail_time is not None else "",
            "order_revision": order,
        }
        view._time_index = tuple(parsed)
        view._raw_time_tokens = tuple(raw_tokens)
        view._close_snapshot = tuple(
            value for value in close_snapshot if value is not None
        )
        view._proof = MappingProxyType(proof)
        view._trusted = True
        return view

    @property
    def is_trusted(self) -> bool:
        return bool(self._trusted)

    @property
    def closed_prefix_proof(self) -> Mapping[str, Any]:
        return self._proof

    @property
    def generation_revision(self) -> str:
        return str(self._proof.get("generation_revision") or "")

    @property
    def time_index(self) -> tuple[datetime, ...]:
        if self._time_index is None:
            parsed = tuple(_kline_time(row) for row in self._rows)
            if any(value is None for value in parsed):
                raise ValueError("K-line prefix contains an invalid timestamp")
            self._time_index = tuple(value for value in parsed if value is not None)
        return self._time_index

    def _proof_matches_source(self) -> bool:
        if not self._trusted or not self._proof.get("closed_prefix"):
            return False
        if len(self._rows) != int(self._proof.get("row_count") or -1):
            return False
        try:
            raw_tokens = tuple(_time_token(self._raw_row(index)) for index in range(len(self._rows)))
        except AttributeError:
            return False
        if raw_tokens != self._raw_time_tokens:
            return False
        if len(self._close_snapshot) != len(self._rows):
            return False
        try:
            if any(
                _close(self._raw_row(index)) != self._close_snapshot[index]
                for index in range(len(self._rows))
            ):
                return False
        except (AttributeError, IndexError, TypeError, ValueError):
            return False
        # The generation/file binding was validated before this view was
        # created.  Recomputing a 565k-row SHA-256 on every resolver call
        # defeats that proof; compare the immutable token/close/index binding.
        return len(self.time_index) == len(self._rows) and bool(
            self._proof.get("order_revision")
        )

    def __len__(self) -> int:
        return len(self._rows)

    @overload
    def __getitem__(self, index: int) -> Mapping[str, Any]: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[Mapping[str, Any]]: ...

    def __getitem__(
        self, index: int | slice
    ) -> Mapping[str, Any] | Sequence[Mapping[str, Any]]:
        if isinstance(index, slice):
            start, stop, step = index.indices(len(self._rows))
            return tuple(
                _readonly_row(self._rows[item])
                for item in range(start, stop, step)
            )
        return _readonly_row(self._rows[index])

    def __iter__(self) -> Iterator[Mapping[str, Any]]:
        for index in range(len(self._rows)):
            yield _readonly_row(self._rows[index])

    def _raw_row(self, index: int) -> Mapping[str, Any]:
        """Internal zero-copy row access for trusted hot loops."""
        return self._rows[index]


def _make_verified_closed_prefix_view(
    rows: Sequence[Mapping[str, Any]],
    *,
    generation_revision: str,
    tail_time: datetime | None = None,
    closed_prefix_proven: bool = True,
    time_index: Sequence[datetime] | None = None,
    raw_time_tokens: Sequence[str] | None = None,
    order_revision: str = "",
) -> KlinePrefixView:
    """Internal production-only factory for a complete closed prefix."""
    return KlinePrefixView._from_verified_closed_prefix(
        rows,
        capability=_TRUSTED_PREFIX_CAPABILITY,
        generation_revision=generation_revision,
        tail_time=tail_time,
        closed_prefix_proven=closed_prefix_proven,
        time_index=time_index,
        raw_time_tokens=raw_time_tokens,
        order_revision=order_revision,
    )


def _revision_payload_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "time": str(row.get("time") or row.get("time_key") or ""),
        "macd": float(row.get("macd") or 0.0),
        "dif": float(row.get("dif") or 0.0),
        "dea": float(row.get("dea") or 0.0),
    }


def _revision_row_bytes(row: Mapping[str, Any]) -> bytes:
    time_text = str(row.get("time") or row.get("time_key") or "")
    dea = float(row.get("dea") or 0.0)
    dif = float(row.get("dif") or 0.0)
    macd = float(row.get("macd") or 0.0)
    if (
        time_text.isascii()
        and '"' not in time_text
        and "\\" not in time_text
        and math.isfinite(dea)
        and math.isfinite(dif)
        and math.isfinite(macd)
        and all(ord(ch) >= 32 for ch in time_text)
    ):
        return f'{{"dea":{dea!r},"dif":{dif!r},"macd":{macd!r},"time":"{time_text}"}}'.encode("ascii")
    return json.dumps(
        {
            "time": time_text,
            "macd": macd,
            "dif": dif,
            "dea": dea,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _revision_digest(hasher: Any) -> str:
    current = hasher.copy()
    current.update(b"]")
    return "sha256:" + current.hexdigest()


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


MacdPrefixCacheKey = tuple[str, str, int, int, int, str]

# This cache is deliberately process-local and bounded.  It is an optimisation
# only: a cache miss always follows the existing trusted full computation.
_MACD_PREFIX_CACHE_MAX_ENTRIES = 8
_MACD_PREFIX_CACHE_MAX_ROWS = 1_000_000
_MACD_PREFIX_CACHE: OrderedDict[MacdPrefixCacheKey, _MacdCacheEntry] = OrderedDict()
_MACD_PREFIX_CACHE_ROWS = 0


class _MacdCacheEntry:
    __slots__ = (
        "key",
        "source_count",
        "source_times",
        "source_raw_tokens",
        "source_closes",
        "rows",
        "time_index",
        "generation_revision",
        "source_first_time",
        "source_last_time",
        "source_first_close",
        "source_last_close",
        "ema_state",
        "prefix_revisions",
    )

    def __init__(
        self,
        *,
        key: MacdPrefixCacheKey,
        source_count: int,
        source_times: Sequence[datetime],
        source_raw_tokens: Sequence[str],
        source_closes: Sequence[float],
        rows: Sequence[Mapping[str, Any]],
        time_index: Sequence[datetime],
        generation_revision: str,
        source_first_time: datetime | None,
        source_last_time: datetime | None,
        source_first_close: float | None,
        source_last_close: float | None,
        ema_state: Sequence[float],
        prefix_revisions: _LazyPrefixRevisions,
    ) -> None:
        self.key = key
        self.source_count = int(source_count)
        self.source_times = tuple(source_times)
        self.source_raw_tokens = tuple(source_raw_tokens)
        self.source_closes = tuple(float(value) for value in source_closes)
        self.rows = tuple(_immutable_row(row) for row in rows)
        self.time_index = tuple(time_index)
        self.generation_revision = str(generation_revision or "")
        self.source_first_time = source_first_time
        self.source_last_time = source_last_time
        self.source_first_close = source_first_close
        self.source_last_close = source_last_close
        self.ema_state = tuple(float(value) for value in ema_state)
        self.prefix_revisions = prefix_revisions


def make_macd_cache_key(
    symbol: str,
    base_level: str,
    *,
    fast: int = 24,
    slow: int = 52,
    signal: int = 18,
    algorithm_revision: str = "",
) -> MacdPrefixCacheKey:
    """Build the complete cache identity used by the production resolver."""
    fastperiod = int(fast)
    slowperiod = int(slow)
    signalperiod = int(signal)
    if fastperiod <= 0 or slowperiod <= 0 or signalperiod <= 0:
        raise ValueError("MACD periods must be positive")
    return (
        str(symbol or "").strip().upper(),
        str(base_level or "").strip().upper(),
        fastperiod,
        slowperiod,
        signalperiod,
        str(algorithm_revision or ""),
    )


def _normalise_macd_cache_key(value: Sequence[Any]) -> MacdPrefixCacheKey:
    if not isinstance(value, (tuple, list)) or len(value) != 6:
        raise ValueError(
            "MACD cache key must be (symbol, base_level, fast, slow, signal, algorithm_revision)"
        )
    return make_macd_cache_key(
        str(value[0]),
        str(value[1]),
        fast=int(value[2]),
        slow=int(value[3]),
        signal=int(value[4]),
        algorithm_revision=str(value[5]),
    )


def _clear_macd_prefix_cache() -> None:
    global _MACD_PREFIX_CACHE_ROWS
    _MACD_PREFIX_CACHE.clear()
    _MACD_PREFIX_CACHE_ROWS = 0


def clear_macd_prefix_cache() -> None:
    """Clear the process-local prefix cache (primarily for lifecycle/tests)."""
    _clear_macd_prefix_cache()


def _cache_evict(key: MacdPrefixCacheKey) -> None:
    global _MACD_PREFIX_CACHE_ROWS
    prior = _MACD_PREFIX_CACHE.pop(key, None)
    if prior is not None:
        _MACD_PREFIX_CACHE_ROWS = max(0, _MACD_PREFIX_CACHE_ROWS - len(prior.rows))


def _cache_get(key: MacdPrefixCacheKey) -> _MacdCacheEntry | None:
    entry = _MACD_PREFIX_CACHE.pop(key, None)
    if entry is None:
        return None
    _MACD_PREFIX_CACHE[key] = entry
    return entry


def _cache_set(entry: _MacdCacheEntry) -> None:
    global _MACD_PREFIX_CACHE_ROWS
    _cache_evict(entry.key)
    row_count = len(entry.rows)
    if row_count > _MACD_PREFIX_CACHE_MAX_ROWS:
        return
    _MACD_PREFIX_CACHE[entry.key] = entry
    _MACD_PREFIX_CACHE_ROWS += row_count
    while (
        len(_MACD_PREFIX_CACHE) > _MACD_PREFIX_CACHE_MAX_ENTRIES
        or _MACD_PREFIX_CACHE_ROWS > _MACD_PREFIX_CACHE_MAX_ROWS
    ):
        _, evicted = _MACD_PREFIX_CACHE.popitem(last=False)
        _MACD_PREFIX_CACHE_ROWS = max(0, _MACD_PREFIX_CACHE_ROWS - len(evicted.rows))


def _cache_entry_from_result(
    key: MacdPrefixCacheKey,
    klines: KlinePrefixView,
    result: ValidatedMacdRows,
) -> _MacdCacheEntry | None:
    ema_state = result._ema_state
    prefix_revisions = result._prefix_revisions
    if ema_state is None or not isinstance(prefix_revisions, _LazyPrefixRevisions):
        return None
    source_times = tuple(klines.time_index)
    raw_tokens = tuple(
        _time_token(klines._raw_row(index)) for index in range(len(klines))
    )
    closes = tuple(
        _close(klines._raw_row(index)) for index in range(len(klines))
    )
    if any(value is None for value in closes):
        return None
    return _MacdCacheEntry(
        key=key,
        source_count=len(klines),
        source_times=source_times,
        source_raw_tokens=raw_tokens,
        source_closes=tuple(value for value in closes if value is not None),
        rows=prefix_revisions._rows,
        time_index=result.time_index,
        generation_revision=klines.generation_revision,
        source_first_time=result.source_first_time,
        source_last_time=result.source_last_time,
        source_first_close=result.source_first_close,
        source_last_close=result.source_last_close,
        ema_state=ema_state,
        prefix_revisions=prefix_revisions,
    )


def _snapshot_from_cache(
    entry: _MacdCacheEntry,
    klines: KlinePrefixView,
) -> ValidatedMacdRows:
    return ValidatedMacdRows(
        entry.rows,
        source_count=entry.source_count,
        source_first_time=entry.source_first_time,
        source_last_time=entry.source_last_time,
        source_first_close=entry.source_first_close,
        source_last_close=entry.source_last_close,
        macd_revision=entry.prefix_revisions[entry.source_count],
        prefix_revisions=entry.prefix_revisions,
        time_index=entry.time_index,
        generation_revision=klines.generation_revision,
        ema_state=entry.ema_state,
        copy_rows=False,
    )


def _cache_source_matches(
    entry: _MacdCacheEntry,
    klines: KlinePrefixView,
) -> bool:
    target_count = len(klines)
    if target_count < entry.source_count:
        return False
    try:
        times = klines.time_index
        if len(times) != target_count:
            return False
        for index in range(entry.source_count):
            row = klines._raw_row(index)
            if (
                times[index] != entry.source_times[index]
                or _time_token(row) != entry.source_raw_tokens[index]
                or _close(row) != entry.source_closes[index]
            ):
                return False
        if entry.source_count:
            previous = times[entry.source_count - 1]
            for index in range(entry.source_count, target_count):
                if times[index] <= previous:
                    return False
                previous = times[index]
    except (AttributeError, IndexError, TypeError, ValueError):
        return False
    return True


def _append_cached_rows(
    entry: _MacdCacheEntry,
    klines: KlinePrefixView,
) -> tuple[ValidatedMacdRows, _MacdCacheEntry]:
    target_count = len(klines)
    times = klines.time_index
    fastperiod, slowperiod, signalperiod = entry.key[2:5]
    fast_ema, slow_ema, dea = entry.ema_state
    appended: list[dict[str, Any]] = []
    for index in range(entry.source_count, target_count):
        raw = klines._raw_row(index)
        close = _close(raw)
        if close is None:
            raise ValueError("K-line prefix contains an invalid close")
        if index == 0:
            fast_ema = close
            slow_ema = close
            dif = 0.0
            dea = 0.0
        else:
            # Keep this operation order byte-for-byte equivalent to the cold
            # CMACD recurrence; the prior EMA tail is the only carried state.
            _fast_ema = (2 * close + (fastperiod - 1) * fast_ema) / (fastperiod + 1)
            _slow_ema = (2 * close + (slowperiod - 1) * slow_ema) / (slowperiod + 1)
            dif = _fast_ema - _slow_ema
            dea = (2 * dif + (signalperiod - 1) * dea) / (signalperiod + 1)
            fast_ema = _fast_ema
            slow_ema = _slow_ema
        appended.append(
            {
                "time": str(raw.get("time") or ""),
                "time_key": times[index],
                "close": close,
                "dif": float(dif),
                "dea": float(dea),
                "macd": float(2 * (dif - dea)),
            }
        )
    appended_rows = tuple(_immutable_row(row) for row in appended)
    all_rows = entry.rows + appended_rows
    prefix_revisions = entry.prefix_revisions.append_rows(appended_rows)
    result = ValidatedMacdRows(
        all_rows,
        source_count=target_count,
        source_first_time=times[0] if target_count else None,
        source_last_time=times[-1] if target_count else None,
        source_first_close=_close(klines._raw_row(0)) if target_count else None,
        source_last_close=_close(klines._raw_row(-1)) if target_count else None,
        macd_revision=prefix_revisions[target_count],
        prefix_revisions=prefix_revisions,
        time_index=times,
        generation_revision=klines.generation_revision,
        ema_state=(fast_ema, slow_ema, dea),
        copy_rows=False,
    )
    next_entry = _cache_entry_from_result(entry.key, klines, result)
    if next_entry is None:
        raise RuntimeError("unable to commit cached MACD successor state")
    return result, next_entry


def _prefix_source_matches(
    klines: Sequence[Mapping[str, Any]], rows: ValidatedMacdRows
) -> bool:
    if len(klines) != rows.source_count or len(rows) != rows.source_count:
        return False
    if not klines:
        return True
    trusted_source = isinstance(klines, KlinePrefixView) and klines._proof_matches_source()
    if trusted_source:
        kline_times = klines.time_index
        kline_at = klines._raw_row
    else:
        kline_times = tuple(_kline_time(row) for row in klines)
        kline_at = klines.__getitem__
    if (
        not kline_times
        or kline_times != rows.time_index
        or kline_times[0] != rows.source_first_time
        or kline_times[-1] != rows.source_last_time
        or _close(kline_at(0)) != rows.source_first_close
        or _close(kline_at(len(klines) - 1)) != rows.source_last_close
    ):
        return False
    # EMA state depends on every close, even when length and endpoints match.
    for index, macd_row in enumerate(rows):
        close = _close(kline_at(index))
        if close is None or close != _close(macd_row):
            return False
    return True


def compute_sorted_prefix_macd_rows(
    klines: KlinePrefixView,
    *,
    fast: int = 24,
    slow: int = 52,
    signal: int = 18,
) -> ValidatedMacdRows:
    """Compute MACD over one trusted sorted prefix with a single state.

    The update expressions intentionally mirror ``CMACD.add`` character for
    character.  No ``CMACD_item`` history is retained, and the source time
    index is reused directly instead of reparsing each row's timestamp.
    """
    if not isinstance(klines, KlinePrefixView) or not klines._proof_matches_source():
        raise ValueError("sorted-prefix MACD requires a trusted closed K-line view")
    fastperiod = int(fast)
    slowperiod = int(slow)
    signalperiod = int(signal)
    if fastperiod <= 0 or slowperiod <= 0 or signalperiod <= 0:
        raise ValueError("MACD periods must be positive")
    times = klines.time_index
    result: list[dict[str, Any]] = []
    fast_ema = slow_ema = dea = 0.0
    for index in range(len(klines)):
        raw = klines._raw_row(index)
        close = _close(raw)
        if close is None:
            raise ValueError("K-line prefix contains an invalid close")
        if index == 0:
            fast_ema = close
            slow_ema = close
            dif = 0.0
            dea = 0.0
        else:
            # Keep the operation order identical to CMACD.add.  This matters
            # for exact float parity over a 50k+ XAU history.
            _fast_ema = (2 * close + (fastperiod - 1) * fast_ema) / (fastperiod + 1)
            _slow_ema = (2 * close + (slowperiod - 1) * slow_ema) / (slowperiod + 1)
            dif = _fast_ema - _slow_ema
            dea = (2 * dif + (signalperiod - 1) * dea) / (signalperiod + 1)
            fast_ema = _fast_ema
            slow_ema = _slow_ema
        result.append(
            _immutable_row(
                {
                    "time": str(raw.get("time") or ""),
                    "time_key": times[index],
                    "close": close,
                    "dif": float(dif),
                    "dea": float(dea),
                    "macd": float(2 * (dif - dea)),
                }
            )
        )
    return ValidatedMacdRows(
        result,
        source_count=len(result),
        source_first_time=times[0] if times else None,
        source_last_time=times[-1] if times else None,
        source_first_close=_close(klines._raw_row(0)) if result else None,
        source_last_close=_close(klines._raw_row(-1)) if result else None,
        time_index=times,
        generation_revision=klines.generation_revision,
        ema_state=(fast_ema, slow_ema, dea),
        copy_rows=False,
    )


def _compute_trusted_cold_macd_rows(
    klines: KlinePrefixView,
    cache_key: MacdPrefixCacheKey | None,
) -> ValidatedMacdRows:
    if cache_key is None:
        return compute_sorted_prefix_macd_rows(klines)
    return compute_sorted_prefix_macd_rows(
        klines,
        fast=cache_key[2],
        slow=cache_key[3],
        signal=cache_key[4],
    )


def resolve_prefix_macd_rows(
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
    *,
    cache_key: Sequence[Any] | None = None,
    force_full: bool = False,
) -> ValidatedMacdRows:
    """Return rows aligned exactly to ``klines`` or reject the input.

    Passing more rows than the current prefix is an error, even when their
    indicator values would not enter a segment interval, because those rows
    would still contaminate ``macd_revision`` with future information.
    """
    trusted_view = isinstance(klines, KlinePrefixView) and klines._proof_matches_source()
    normalised_key = (
        _normalise_macd_cache_key(cache_key) if cache_key is not None else None
    )
    if normalised_key is not None and force_full:
        _cache_evict(normalised_key)
    if trusted_view and macd_rows is None:
        trusted = klines  # type: ignore[assignment]
        if normalised_key is None:
            return _compute_trusted_cold_macd_rows(trusted, None)
        entry = None if force_full else _cache_get(normalised_key)
        if entry is not None and _cache_source_matches(entry, trusted):
            if len(trusted) == entry.source_count:
                return _snapshot_from_cache(entry, trusted)
            try:
                successor, successor_entry = _append_cached_rows(entry, trusted)
            except ValueError:
                # Invalid appended input must follow the old cold validator;
                # do not leave a stale recursive tail in the process cache.
                _cache_evict(normalised_key)
                successor = _compute_trusted_cold_macd_rows(
                    trusted, normalised_key
                )
                successor_entry = _cache_entry_from_result(
                    normalised_key, trusted, successor
                )
            if successor_entry is not None:
                _cache_set(successor_entry)
            return successor
        if entry is not None:
            _cache_evict(normalised_key)
        cold = _compute_trusted_cold_macd_rows(trusted, normalised_key)
        cold_entry = _cache_entry_from_result(normalised_key, trusted, cold)
        if cold_entry is not None:
            _cache_set(cold_entry)
        return cold
    if isinstance(klines, KlinePrefixView):
        kline_rows: Sequence[Mapping[str, Any]] = klines
        if any(not isinstance(row, Mapping) for row in kline_rows):
            raise ValueError("K-line prefix contains a non-mapping row")
    else:
        kline_rows = [dict(row) for row in klines if isinstance(row, Mapping)]
        if len(kline_rows) != len(klines):
            raise ValueError("K-line prefix contains a non-mapping row")
    if isinstance(macd_rows, ValidatedMacdRows) and _prefix_source_matches(
        kline_rows, macd_rows
    ):
        generation_matches = True
        if trusted_view and macd_rows.generation_revision:
            generation_matches = (
                macd_rows.generation_revision
                == klines.generation_revision  # type: ignore[union-attr]
            )
        if generation_matches:
            return macd_rows
    if macd_rows is None:
        from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

        if normalised_key is None:
            candidate_rows = compute_macd_rows(kline_rows)
        else:
            candidate_rows = compute_macd_rows(
                kline_rows,
                fast=normalised_key[2],
                slow=normalised_key[3],
                signal=normalised_key[4],
            )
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
        time_index=tuple(value for value in kline_times if value is not None),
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
        source_last_time=full_rows.time_index[count - 1] if count else None,
        source_first_close=full_rows.source_first_close if count else None,
        source_last_close=_close(full_rows[count - 1]) if count else None,
        macd_revision=full_rows._prefix_revisions[count],
        time_index=full_rows.time_index[:count],
        generation_revision=full_rows.generation_revision,
    )
    if not _prefix_source_matches(prefix_klines, sliced):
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
        full_rows.time_index[target_count - 1] if target_count else None
    )
    prefix_rows.source_first_close = (
        full_rows.source_first_close if target_count else None
    )
    prefix_rows.source_last_close = (
        _close(full_rows[target_count - 1]) if target_count else None
    )
    prefix_rows._time_index = full_rows.time_index[:target_count]
    # ``advance_prefix_macd_rows`` is the intentional mutable compatibility
    # API.  Rebind its lazy revision snapshot after extending so a subsequent
    # advance can still address every newly admitted prefix.
    prefix_rows._prefix_revisions = _LazyPrefixRevisions(prefix_rows)
    prefix_rows.generation_revision = full_rows.generation_revision
    prefix_rows.macd_revision = full_rows._prefix_revisions[target_count]
    if not _prefix_source_matches(prefix_klines, prefix_rows):
        raise ValueError("advanced MACD prefix does not match current K-line prefix")
    return prefix_rows


__all__ = [
    "KlinePrefixView",
    "ValidatedMacdRows",
    "advance_prefix_macd_rows",
    "clear_macd_prefix_cache",
    "compute_sorted_prefix_macd_rows",
    "make_macd_cache_key",
    "resolve_prefix_macd_rows",
    "slice_prefix_macd_rows",
]
