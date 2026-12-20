"""Opt-in, outcome-local experiment for rematerializing an L0 interior window."""

from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from typing import Any
import marshal


class L0WindowRebuild:
    """Private snapshots from the ordinary first pass, scoped to one outcome."""

    def __init__(self) -> None:
        self.bindings: dict[str, Any] = {}
        self.qualification: bytes | None = None
        self.walks: dict[tuple[int, int, int], tuple[Any, Any, bytes]] = {}
        self.projections: dict[tuple[int, int, int], tuple[Any, int, bytes]] = {}
        self.attempts: list[dict[str, Any]] = []

    def bind(self, stage: str, inputs: Any) -> str:
        if _ATTEMPT.get() is None:
            if stage in self.bindings:
                return ""
            self.bindings[stage] = deepcopy(inputs)
            return "capture"
        return "reuse" if stage in self.bindings and self.bindings[stage] == inputs else ""

    def count(self, stage: str, outcome: str, length: int) -> None:
        attempt = _ATTEMPT.get()
        if attempt is not None:
            attempt["counts"][f"{stage}_{outcome}"] += 1
            attempt["counts"][f"{stage}_{outcome}_source_segments"] += length

    def snapshot(self) -> dict[str, Any]:
        snapshot = {
            "native_walks": len(self.walks),
            "native_projections": len(self.projections),
            "attempts": deepcopy(self.attempts),
        }
        attempt = _ATTEMPT.get()
        if attempt is not None:
            snapshot["active_attempt"] = {
                "window": list(attempt["window"]),
                "counts": dict(attempt["counts"]),
            }
        return snapshot


_ACTIVE: ContextVar[L0WindowRebuild | None] = ContextVar(
    "l0_window_rebuild_experiment", default=None
)
_ATTEMPT: ContextVar[dict[str, Any] | None] = ContextVar(
    "l0_window_rebuild_attempt", default=None
)


@contextmanager
def use_l0_window_rebuild() -> Iterator[L0WindowRebuild]:
    scope = L0WindowRebuild()
    token = _ACTIVE.set(scope)
    attempt_token = _ATTEMPT.set(None)
    try:
        yield scope
    finally:
        _ATTEMPT.reset(attempt_token)
        _ACTIVE.reset(token)


@contextmanager
def use_candidate_window(window: tuple[int, int] | None) -> Iterator[None]:
    scope = _ACTIVE.get()
    if window is None or scope is None or _ATTEMPT.get() is not None:
        yield
        return
    start, end = window
    if not 0 < start <= end:
        raise ValueError("invalid experimental L0 edit window")
    attempt: dict[str, Any] = {
        "window": (start, end),
        "counts": Counter(),
        "reused_walks": set(),
    }
    token = _ATTEMPT.set(attempt)
    try:
        yield
    finally:
        scope.attempts.append({
            "window": list(window),
            "counts": dict(attempt["counts"]),
        })
        _ATTEMPT.reset(token)


def active_l0_window_rebuild() -> L0WindowRebuild | None:
    return _ACTIVE.get()


def active_candidate_window() -> tuple[int, int] | None:
    attempt = _ATTEMPT.get()
    return attempt["window"] if attempt is not None else None


def freeze_rebuild_data(value: Any) -> bytes | None:
    """Store only serializable evidence from the current run."""
    try:
        return marshal.dumps(value, 4)
    except (TypeError, ValueError):
        return None


def reuse_completed_walk(
    scope: L0WindowRebuild,
    identity: tuple[int, int, int],
    candidate: Mapping[str, Any],
    witness: Mapping[str, Any],
) -> dict[str, Any] | None:
    attempt = _ATTEMPT.get()
    if attempt is None:
        return None
    start, end, _ = identity
    lo, hi = attempt["window"]
    if lo <= end and start <= hi:
        return None
    saved = scope.walks.get(identity)
    if saved is None or saved[0] != candidate or saved[1] != witness:
        return None
    attempt["reused_walks"].add(identity)
    scope.count("walk", "reused", end - start + 1)
    return marshal.loads(saved[2])


def reuse_projection(
    scope: L0WindowRebuild,
    identity: tuple[int, int, int],
    walk: Mapping[str, Any],
    next_idx: int,
) -> dict[str, Any] | None:
    attempt = _ATTEMPT.get()
    if attempt is None or identity not in attempt["reused_walks"]:
        return None
    saved = scope.projections.get(identity)
    if saved is None or saved[0] != walk or saved[1] != next_idx:
        return None
    scope.count("projection", "reused", int(walk["segment_count"]))
    return marshal.loads(saved[2])
