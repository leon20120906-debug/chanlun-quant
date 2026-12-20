"""Task-local capture and selection controls for deferred completed paths.

These controls only carry a requested path prefix and a compact classifier
frontier.  They do not add candidates, completion evidence, or retained cuts.
The classifier remains responsible for validating every requested edge against
its current completed-candidate graph.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, MutableMapping, MutableSequence, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Mapping


CompletionPrefix = tuple[tuple[int, int], ...]
FrontierSink = (
    Callable[[dict[str, Any]], None]
    | MutableMapping[str, Any]
    | MutableSequence[dict[str, Any]]
)

_CAPTURE_SINKS: ContextVar[dict[str, FrontierSink]] = ContextVar(
    "deferred_completion_frontier_sinks", default={}
)
_SELECTION_PREFIXES: ContextVar[dict[str, CompletionPrefix]] = ContextVar(
    "deferred_completion_selection_prefixes", default={}
)


def _level(base_level: str) -> str:
    level = str(base_level).strip().upper()
    if not level:
        raise ValueError("deferred completion base_level cannot be empty")
    return level


def _normalize_prefix(prefix: Sequence[Sequence[int]]) -> CompletionPrefix:
    normalized: list[tuple[int, int]] = []
    for position, raw_edge in enumerate(prefix):
        if len(raw_edge) != 2:
            raise ValueError(
                f"deferred completion prefix edge {position} must contain start/end"
            )
        raw_start, raw_end = raw_edge
        if isinstance(raw_start, bool) or isinstance(raw_end, bool):
            raise ValueError("deferred completion prefix indices must be integers")
        try:
            start, end = int(raw_start), int(raw_end)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "deferred completion prefix indices must be integers"
            ) from exc
        if start != raw_start or end != raw_end:
            raise ValueError("deferred completion prefix indices must be integers")
        if start > end:
            raise ValueError(
                f"deferred completion prefix edge {start}-{end} is reversed"
            )
        normalized.append((start, end))
    if not normalized:
        raise ValueError("deferred completion prefix cannot be empty")
    return tuple(normalized)


@contextmanager
def capture_completion_frontier(
    base_level: str, sink: FrontierSink
) -> Iterator[FrontierSink]:
    """Capture one level's compact real completion graph and selected path.

    A mapping sink receives ``update(payload)``; a mutable sequence receives
    ``append(payload)``; a callable is invoked with the payload.  ContextVar
    reset in ``finally`` keeps nested classifier work task-local.
    """
    level = _level(base_level)
    current = dict(_CAPTURE_SINKS.get())
    if level in current:
        raise RuntimeError(f"completion frontier capture already active for {level}")
    if not (
        callable(sink)
        or isinstance(sink, MutableMapping)
        or isinstance(sink, MutableSequence)
    ):
        raise TypeError("completion frontier sink must be callable, mapping, or sequence")
    current[level] = sink
    token = _CAPTURE_SINKS.set(current)
    try:
        yield sink
    finally:
        _CAPTURE_SINKS.reset(token)


@contextmanager
def use_completion_selection_prefix(
    base_level: str, prefix: Sequence[Sequence[int]]
) -> Iterator[CompletionPrefix]:
    """Constrain one cold classifier run to an existing completed-edge prefix."""
    level = _level(base_level)
    normalized = _normalize_prefix(prefix)
    current = dict(_SELECTION_PREFIXES.get())
    if level in current:
        raise RuntimeError(f"completion selection prefix already active for {level}")
    current[level] = normalized
    token = _SELECTION_PREFIXES.set(current)
    try:
        yield normalized
    finally:
        _SELECTION_PREFIXES.reset(token)


def active_completion_selection_prefix(
    base_level: str,
) -> CompletionPrefix | None:
    """Return the current level's immutable prefix for classifier validation."""
    return _SELECTION_PREFIXES.get().get(_level(base_level))


@contextmanager
def suspend_completion_selection_controls(base_level: str) -> Iterator[None]:
    """Hide one level's outer prefix/capture during an internal native replay."""
    level = _level(base_level)
    prefixes = dict(_SELECTION_PREFIXES.get())
    captures = dict(_CAPTURE_SINKS.get())
    prefixes.pop(level, None)
    captures.pop(level, None)
    prefix_token = _SELECTION_PREFIXES.set(prefixes)
    capture_token = _CAPTURE_SINKS.set(captures)
    try:
        yield
    finally:
        _CAPTURE_SINKS.reset(capture_token)
        _SELECTION_PREFIXES.reset(prefix_token)


def completion_frontier_capture_active(base_level: str) -> bool:
    """Return whether compact capture is active for this exact level."""
    return _level(base_level) in _CAPTURE_SINKS.get()


def active_completion_frontier_mapping(base_level: str) -> MutableMapping[str, Any] | None:
    sink = _CAPTURE_SINKS.get().get(_level(base_level))
    return sink if isinstance(sink, MutableMapping) and not callable(sink) else None


def emit_completion_frontier(base_level: str, payload: dict[str, Any]) -> None:
    """Publish a compact classifier-owned frontier when capture is active."""
    sink = _CAPTURE_SINKS.get().get(_level(base_level))
    if sink is None:
        return
    record = dict(payload)
    if callable(sink):
        sink(record)
    elif isinstance(sink, MutableMapping):
        sink.update(record)
    else:
        sink.append(record)


def unpartitioned_full_history_scope(evidence: Mapping[str, Any]) -> bool:
    """Recognize cold initialization or a verified, entirely mutable rebaseline.

    The delivery facade validates the old checkpoint and full input before
    constructing this scope. This predicate adds no candidate qualification.
    Frozen prefixes and retained edges remain independently rejected.
    """
    if evidence.get("rule_change_rebaseline") is True:
        return bool(
            evidence.get("cold_full_initialization") is not True
            and evidence.get("all_current_source") is True
            and evidence.get("old_partition_reused") is False
            and evidence.get("source_closure") is True
            and evidence.get("input_prefix_unchanged") is True
            and evidence.get("expanded_for_higher_target_sources") is False
            and evidence.get("retained_source_edge_count") == 0
            and evidence.get("baseline_dependency_unit_count") == 0
            and evidence.get("window_count_basis") == "full_current_source_after_rule_change"
            and all(str(evidence.get(key) or "").strip() for key in (
                "scope_revision", "baseline_manifest_revision", "baseline_algorithm_revision",
            ))
        )
    return evidence.get("cold_full_initialization") is True
