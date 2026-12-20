"""Opt-in memo for audited postfilter native level products.

Entries are private to one explicit outcome context.  A miss is only pending;
the caller must commit it after the first independent entry assessment returns.
Every returned value is decoded from a marshal snapshot to isolate mutations.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import marshal
from time import perf_counter
from typing import Any, Callable, Iterator, Mapping


_SCHEMA = "postfilter_level_memo_v1"
_MAX_ENTRY_BYTES = 256 * 1024 * 1024
_MAX_TOTAL_BYTES = 384 * 1024 * 1024
_MAX_ENTRIES = 96


class PostfilterLevelMemo:
    def __init__(self) -> None:
        self._entries: dict[str, bytes] = {}
        self._entry_levels: dict[str, str] = {}
        self._counts: Counter[str] = Counter()
        self._seconds: Counter[str] = Counter()

    def execute(
        self,
        *,
        level: str,
        identity: Mapping[str, Any],
        compute: Callable[[], Mapping[str, Any]],
    ) -> tuple[dict[str, Any], tuple[str, bytes, str] | None]:
        """Return an isolated value and an audit-gated commit token on miss."""
        name = str(level).upper()
        self._counts["logical_classifier_calls"] += 1
        self._counts[f"{name}.logical_classifier_calls"] += 1
        key_started = perf_counter()
        try:
            # Version 2 preserves exact builtin types and sequence/mapping
            # order without making object-sharing topology part of identity.
            encoded = marshal.dumps((_SCHEMA, identity), 2)
        except (TypeError, ValueError):
            self._counts["key_bypasses"] += 1
            self._counts[f"{name}.key_bypasses"] += 1
            value = dict(compute())
            self._counts["full_compute_calls"] += 1
            self._counts[f"{name}.full_compute_calls"] += 1
            return value, None
        finally:
            self._seconds["key_seconds"] += perf_counter() - key_started
        key = hashlib.sha256(encoded).hexdigest()
        payload = self._entries.get(key)
        if payload is not None:
            load_started = perf_counter()
            value = marshal.loads(payload)
            self._seconds["load_seconds"] += perf_counter() - load_started
            self._counts["hits"] += 1
            self._counts[f"{name}.hits"] += 1
            return value, None

        self._counts["misses"] += 1
        self._counts[f"{name}.misses"] += 1
        compute_started = perf_counter()
        value = dict(compute())
        self._seconds["full_compute_seconds"] += perf_counter() - compute_started
        self._counts["full_compute_calls"] += 1
        self._counts[f"{name}.full_compute_calls"] += 1
        store_started = perf_counter()
        try:
            frozen = marshal.dumps(value, 4)
        except (TypeError, ValueError):
            self._counts["store_bypasses"] += 1
            self._counts[f"{name}.store_bypasses"] += 1
            return value, None
        finally:
            self._seconds["freeze_seconds"] += perf_counter() - store_started
        if len(frozen) > _MAX_ENTRY_BYTES:
            self._counts["oversized"] += 1
            self._counts[f"{name}.oversized"] += 1
            return value, None
        # Decode even on the first call: neither caller mutation nor audit
        # annotation can change the pending immutable snapshot.
        return marshal.loads(frozen), (key, frozen, name)

    def commit_after_audit(self, token: tuple[str, bytes, str] | None) -> None:
        """Publish one pending snapshot only after independent audit returned."""
        if token is None:
            return
        key, payload, level = token
        prior = self._entries.get(key)
        projected_bytes = (
            sum(len(value) for value in self._entries.values())
            - (len(prior) if prior is not None else 0)
            + len(payload)
        )
        if (
            projected_bytes > _MAX_TOTAL_BYTES
            or (prior is None and len(self._entries) >= _MAX_ENTRIES)
        ):
            self._counts["capacity_bypasses"] += 1
            self._counts[f"{level}.capacity_bypasses"] += 1
            return
        self._entries[key] = payload
        self._entry_levels[key] = level
        self._counts["audited_stores"] += 1
        self._counts[f"{level}.audited_stores"] += 1

    def snapshot(self) -> dict[str, Any]:
        by_level: Counter[str] = Counter()
        for key, level in self._entry_levels.items():
            by_level[level] += len(self._entries[key])
        return {
            "schema": _SCHEMA,
            "active": True,
            "entries": len(self._entries),
            "serialized_bytes": sum(len(value) for value in self._entries.values()),
            "serialized_bytes_by_level": dict(sorted(by_level.items())),
            "counts": dict(sorted(self._counts.items())),
            "seconds": {
                key: float(value)
                for key, value in sorted(self._seconds.items())
            },
        }

    def clear(self) -> None:
        self._entries.clear()
        self._entry_levels.clear()


_ACTIVE: ContextVar[PostfilterLevelMemo | None] = ContextVar(
    "postfilter_level_memo", default=None
)


def active_postfilter_level_memo() -> PostfilterLevelMemo | None:
    return _ACTIVE.get()


@contextmanager
def use_postfilter_level_memo() -> Iterator[PostfilterLevelMemo]:
    owner = PostfilterLevelMemo()
    token = _ACTIVE.set(owner)
    try:
        yield owner
    finally:
        owner.clear()
        _ACTIVE.reset(token)


__all__ = [
    "PostfilterLevelMemo",
    "active_postfilter_level_memo",
    "use_postfilter_level_memo",
]
