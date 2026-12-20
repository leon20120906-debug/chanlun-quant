"""Reuse verified upper-level selections when only source annotations change."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import marshal
import os
from typing import Any

from .deferred_completion_selection import (
    active_completion_frontier_mapping,
    active_completion_selection_prefix,
    emit_completion_frontier,
    unpartitioned_full_history_scope,
)
from .v26_tail_scope import current_tail_scope_resolution, resolve_tail_scope, tail_scope_memo_binding


_SOURCE_ANNOTATIONS = frozenset({
    "segment_count",
    "source_level_local_indices",
    "source_final_unit_label",
    "confirmation_metadata",
    "source_walk_right_boundary_pending_range",
})
_PROJECTION_ALIASES = (
    "confirmed_l1_segments", "candidate_l1_segments",
    "confirmed_l1_count", "candidate_l1_count",
)
_UNREPLAYABLE_SCOPE_FIELDS = (
    "errors", "retained_source_edges", "fixed_prefix_edges", "fixed_historical_prefix_units",
)
_MAX_ENTRIES_PER_LEVEL = 8
_MAX_RECEIPT_BYTES = 4 * 1024 * 1024


@dataclass
class _UpperSourceReplay:
    entries: dict[str, dict[bytes, bytes]] = field(default_factory=dict)
    restored: Counter[str] = field(default_factory=Counter)


_ACTIVE: ContextVar[_UpperSourceReplay | None] = ContextVar("upper_source_replay", default=None)


@contextmanager
def use_upper_source_replay() -> Iterator[_UpperSourceReplay]:
    replay = _UpperSourceReplay()
    token = _ACTIVE.set(replay)
    try:
        yield replay
    finally:
        _ACTIVE.reset(token)
        replay.entries.clear()


@dataclass(frozen=True)
class _BoundSource:
    replay: _UpperSourceReplay
    key: bytes
    level: str
    frontier: Mapping[str, Any]

    def load(self, source: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
        entries = self.replay.entries.get(self.level)
        receipt = entries.get(self.key) if entries else None
        if receipt is None:
            return None
        from .l0_movement_classifier import confirm_l1_segments_from_l0_same_level_walks
        from .l0_whole_priority import normalize_source, same_level_geometry_rows

        payload, frontier, prior_scope = marshal.loads(receipt)
        rows = same_level_geometry_rows(normalize_source(source), base_level=self.level)
        resolution = resolve_tail_scope(rows, self.level)
        if resolution is None or resolution.get("status") != "new_level":
            return None
        resolution.update(prior_scope)
        payload["segments"] = rows
        confirmation = confirm_l1_segments_from_l0_same_level_walks(payload)
        payload["l1_confirmation"] = confirmation
        for name in _PROJECTION_ALIASES:
            payload[name] = confirmation[name]
        emit_completion_frontier(self.level, frontier)
        entries[self.key] = entries.pop(self.key)
        self.replay.restored[self.level] += 1
        return payload

    def freeze(self, payload: Mapping[str, Any]) -> bytes | None:
        scope = current_tail_scope_resolution(self.level) or {}
        diagnostics = payload.get("whole_priority_diagnostics") or {}
        window = diagnostics.get("tail_window_optimization") or {}
        if (
            not self.frontier.get("selected_path")
            or scope.get("status") not in {"new_level", "resolved"}
            or any(scope.get(name) for name in _UNREPLAYABLE_SCOPE_FIELDS)
            or window.get("scope_status") != "resolved"
            or not unpartitioned_full_history_scope(window.get("scope_evidence") or {})
            or (window.get("cold_short_pending_initialization") or {}).get("activated")
            or payload.get("final_residuals")
            or not (payload.get("validation") or {}).get("is_valid_full_cover")
        ):
            return None
        skeleton = dict(payload)
        for name in ("segments", "l1_confirmation", *_PROJECTION_ALIASES):
            skeleton.pop(name, None)
        try:
            receipt = marshal.dumps((skeleton, dict(self.frontier), dict(scope)), 4)
        except (ValueError, TypeError):
            return None
        return receipt if len(receipt) <= _MAX_RECEIPT_BYTES else None

    def commit(self, receipt: bytes) -> None:
        entries = self.replay.entries.setdefault(self.level, {})
        if len(entries) >= _MAX_ENTRIES_PER_LEVEL:
            entries.pop(next(iter(entries)))
        entries[self.key] = receipt


def bind_upper_source_replay(
    rows: Sequence[Mapping[str, Any]], *, symbol: str, level: str, fixed_head: bool,
) -> _BoundSource | None:
    replay = _ACTIVE.get()
    if replay is None or fixed_head or level not in {"L2", "L3"} or not rows:
        return None
    if active_completion_selection_prefix(level) is not None:
        return None
    frontier = active_completion_frontier_mapping(level)
    cold, rebaseline, plan = tail_scope_memo_binding()
    if (
        frontier is None or frontier or cold or not rebaseline
        or not plan or plan.get("rule_change_rebaseline") is not True
    ):
        return None
    from .l0_whole_priority import RULE_VERSION, selected_endpoint_policy, selected_l0_ruleset

    if selected_l0_ruleset() != "ver9" or selected_endpoint_policy() != "legacy_compatible":
        return None
    if any(type(row) is not dict for row in rows):
        return None
    rule_env = sorted((key, value) for key, value in os.environ.items() if key.startswith("CHAN_"))
    row_facts = [
        {key: value for key, value in row.items() if key not in _SOURCE_ANNOTATIONS}
        for row in rows
    ]
    try:
        key = marshal.dumps((symbol, level, RULE_VERSION, rule_env, plan["scope_revision"], row_facts), 2)
    except (KeyError, ValueError, TypeError):
        return None
    return _BoundSource(replay, key, level, frontier)
