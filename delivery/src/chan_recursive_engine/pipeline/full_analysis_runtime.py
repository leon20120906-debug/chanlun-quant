"""Scoped interpreter tuning for allocation-heavy complete analysis.

This changes collection frequency only.  Search budgets, candidate sets, rule
contexts and completed/pending decisions remain owned by the existing engine.
The default threshold floors are (50000, 20, 20). Caller thresholds that are
higher, zero, or negative are preserved; disabled collection stays disabled.
``CHAN_ANALYSIS_GC_THRESHOLD0=0`` disables the tuning for a baseline comparison.

GC settings belong to the process, not to a ContextVar.  Overlapping callers
therefore share a short-lock-protected lease; the lock is never held while an
analysis runs.  The final caller restores the entry thresholds only if nobody
outside this helper has replaced them in the meantime.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import gc
import os
import threading
from typing import Callable, Iterator, ParamSpec, TypeVar


DEFAULT_GC_THRESHOLD0 = 50_000
DEFAULT_GC_THRESHOLD1 = 20
DEFAULT_GC_THRESHOLD2 = 20
GC_THRESHOLD_ENV = "CHAN_ANALYSIS_GC_THRESHOLD0"
_P = ParamSpec("_P")
_R = TypeVar("_R")
_lock = threading.RLock()
_active_users = 0
_original_thresholds: tuple[int, int, int] | None = None
_owned_thresholds: tuple[int, int, int] | None = None


def _reset_after_fork() -> None:
    # A forked process does not inherit the parent's live analyses.  A fresh
    # lock also avoids inheriting a lock held by a vanished sibling thread.
    global _lock, _active_users, _original_thresholds, _owned_thresholds
    if (_original_thresholds is not None and _owned_thresholds is not None
            and gc.get_threshold() == _owned_thresholds):
        gc.set_threshold(*_original_thresholds)
    _lock = threading.RLock()
    _active_users = 0
    _original_thresholds = None
    _owned_thresholds = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def _configured_threshold0() -> int:
    value = os.environ.get(GC_THRESHOLD_ENV, str(DEFAULT_GC_THRESHOLD0)).strip()
    try:
        threshold = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{GC_THRESHOLD_ENV} must be a nonnegative integer") from exc
    if threshold < 0:
        raise ValueError(f"{GC_THRESHOLD_ENV} must be a nonnegative integer")
    return threshold


def _raised_thresholds(current: tuple[int, int, int], threshold0: int) -> tuple[int, int, int]:
    """Apply floors only to positive thresholds; retain explicit zero values."""
    return (
        max(current[0], threshold0) if current[0] > 0 else current[0],
        max(current[1], DEFAULT_GC_THRESHOLD1) if current[1] > 0 else current[1],
        max(current[2], DEFAULT_GC_THRESHOLD2) if current[2] > 0 else current[2],
    )


@contextmanager
def use_full_analysis_runtime() -> Iterator[None]:
    """Apply (50000, 20, 20) threshold floors during the shared analysis lease.

    The environment variable configures generation 0; zero opts out of every
    adjustment. Disabled GC and generation-0 zero bypass the entire profile.
    Other zero thresholds and higher caller thresholds are never changed.
    GC enablement, debug flags, frozen objects and callbacks are untouched.
    """
    global _active_users, _original_thresholds, _owned_thresholds
    requested = _configured_threshold0()
    process_id = os.getpid()
    leased = False
    try:
        if requested:
            with _lock:
                current = gc.get_threshold()
                if _active_users:
                    # Join before the previous owner can restore.  If an
                    # external owner changed the GC state, leave it alone.
                    if gc.isenabled() and current == _owned_thresholds:
                        raised = _raised_thresholds(current, requested)
                        if raised != current:
                            gc.set_threshold(*raised)
                            _owned_thresholds = raised
                    _active_users += 1
                    leased = True
                elif gc.isenabled() and current[0] > 0:
                    raised = _raised_thresholds(current, requested)
                    if raised != current:
                        gc.set_threshold(*raised)
                        _original_thresholds = current
                        _owned_thresholds = raised
                        _active_users = 1
                        leased = True
        yield
    finally:
        if leased and os.getpid() == process_id:
            with _lock:
                _active_users -= 1
                if _active_users == 0:
                    original, owned = _original_thresholds, _owned_thresholds
                    _original_thresholds = None
                    _owned_thresholds = None
                    if (original is not None and owned is not None
                            and gc.get_threshold() == owned):
                        gc.set_threshold(*original)


def full_analysis_runtime(function: Callable[_P, _R]) -> Callable[_P, _R]:
    """Preserve a public builder's call signature while scoping GC tuning."""
    @wraps(function)
    def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with use_full_analysis_runtime():
            return function(*args, **kwargs)
    return wrapped
