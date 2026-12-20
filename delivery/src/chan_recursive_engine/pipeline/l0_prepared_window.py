"""Outcome-local snapshots for prefix-independent L0 preparation.

The cache is deliberately opt-in and task-local.  A caller first binds the
complete physical/domain/scope/graph identity, then stores only pure marshal
values produced before deferred completion-prefix selection begins.  Loaded
values are decoded afresh so the original solver cannot mutate the snapshot.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import marshal
from time import perf_counter
from typing import Any, Iterator


_SCHEMA = "l0_prepared_window_v1"
_BINDING_CODEC = "marshal_v2_value_semantics_no_reference_table"
_MAX_STAGE_BYTES = 256 * 1024 * 1024


class L0PreparedWindow:
    """One explicit classifier-outcome cache with observable real counters."""

    def __init__(self) -> None:
        self._binding_digest: str | None = None
        self._stages: dict[str, bytes] = {}
        self._stage_bytes: dict[str, int] = {}
        self._counts: Counter[str] = Counter()
        self._seconds: Counter[str] = Counter()

    def bind(self, identity: Any) -> bool:
        """Bind an exact preparation identity; a different identity bypasses.

        A single context represents one full-input classifier outcome.  It is
        intentionally not a multi-input LRU: accidental cross-input reuse is
        less useful and materially harder to audit.
        """
        started = perf_counter()
        try:
            # Marshal v4 records object-reference sharing.  The authoritative
            # raw graph cache can hydrate two value-equal graphs with different
            # internal alias topology, which is not part of classifier identity.
            # Version 2 has no reference table, so the digest binds exact value
            # and type content without treating sharing as semantic state.
            encoded = marshal.dumps((_SCHEMA, identity), 2)
        except (TypeError, ValueError):
            self._counts["binding_bypasses"] += 1
            self._seconds["binding_seconds"] += perf_counter() - started
            return False
        digest = hashlib.sha256(encoded).hexdigest()
        self._seconds["binding_seconds"] += perf_counter() - started
        if self._binding_digest is None:
            self._binding_digest = digest
            self._counts["binding_captures"] += 1
            return True
        if digest == self._binding_digest:
            self._counts["binding_matches"] += 1
            return True
        self._counts["binding_mismatches"] += 1
        return False

    def load(self, stage: str) -> Any | None:
        name = str(stage)
        payload = self._stages.get(name)
        if payload is None:
            self._counts[f"{name}.misses"] += 1
            return None
        started = perf_counter()
        try:
            value = marshal.loads(payload)
        except (EOFError, TypeError, ValueError):
            self._counts[f"{name}.decode_failures"] += 1
            return None
        finally:
            self._seconds[f"{name}.load_seconds"] += perf_counter() - started
        self._counts[f"{name}.hits"] += 1
        return value

    def store(self, stage: str, value: Any) -> bool:
        name = str(stage)
        started = perf_counter()
        try:
            payload = marshal.dumps(value, 4)
        except (TypeError, ValueError):
            self._counts[f"{name}.store_bypasses"] += 1
            self._seconds[f"{name}.store_seconds"] += perf_counter() - started
            return False
        self._seconds[f"{name}.store_seconds"] += perf_counter() - started
        if len(payload) > _MAX_STAGE_BYTES:
            self._counts[f"{name}.oversized"] += 1
            return False
        self._stages[name] = payload
        self._stage_bytes[name] = len(payload)
        self._counts[f"{name}.stores"] += 1
        return True

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": _SCHEMA,
            "binding_codec": _BINDING_CODEC,
            "active": True,
            "bound": self._binding_digest is not None,
            "binding_digest": self._binding_digest or "",
            "stage_bytes": dict(sorted(self._stage_bytes.items())),
            "serialized_bytes": sum(self._stage_bytes.values()),
            "counts": dict(sorted(self._counts.items())),
            "seconds": {
                key: float(value)
                for key, value in sorted(self._seconds.items())
            },
        }

    def clear(self) -> None:
        self._binding_digest = None
        self._stages.clear()
        self._stage_bytes.clear()


_ACTIVE: ContextVar[L0PreparedWindow | None] = ContextVar(
    "l0_prepared_window", default=None
)


def active_l0_prepared_window() -> L0PreparedWindow | None:
    """Return the current explicit cache without creating hidden global state."""
    return _ACTIVE.get()


@contextmanager
def use_l0_prepared_window() -> Iterator[L0PreparedWindow]:
    """Enable one isolated preparation cache for native plus forced-prefix runs."""
    owner = L0PreparedWindow()
    token = _ACTIVE.set(owner)
    try:
        yield owner
    finally:
        owner.clear()
        _ACTIVE.reset(token)
__all__ = [
    "L0PreparedWindow",
    "active_l0_prepared_window",
    "use_l0_prepared_window",
]
