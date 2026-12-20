"""Request-scoped completion graphs for same-input candidate materialization."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
import marshal

from .v26_tail_scope import tail_scope_memo_binding


Prefix = tuple[tuple[int, int], ...]
PayloadBuilder = Callable[[Prefix], dict[str, Any]]


def replay_identity(
    rows: Sequence[Mapping[str, Any]], *,
    symbol: str, level: str, endpoint_policy: str | None = None,
) -> bytes | None:
    from .l0_whole_priority import RULE_VERSION, selected_endpoint_policy, selected_l0_ruleset

    scope = tail_scope_memo_binding()
    if scope[2] is None and not scope[0]:
        return None
    rules = (RULE_VERSION, selected_l0_ruleset(), endpoint_policy or selected_endpoint_policy())
    try:
        # Version 2 preserves exact data types and values without depending on
        # which equal input values are shared Python objects.
        return marshal.dumps((level, symbol, rules, scope, list(rows)), 2)
    except (ValueError, TypeError):
        return None


class PreparedLevelReplay:
    def __init__(self, levels: Sequence[str]) -> None:
        self.levels = frozenset(levels)
        self._graphs: dict[str, tuple[bytes, PayloadBuilder]] = {}
        self._verified: set[str] = set()
        self._busy = False
        self.payload_replays: Counter[str] = Counter()
        self.misses = 0
        self.walk_templates_built = 0
        self.walk_templates_reused = 0

    def can_capture(self, level: str) -> bool:
        return level in self.levels and level not in self._graphs

    def capture(self, level: str, identity: bytes | None, build: PayloadBuilder) -> bool:
        if identity is None or not self.can_capture(level):
            return False
        self._graphs[level] = (identity, build)
        return True

    def confirm_native_audit(self, level: str, identity: bytes | None) -> None:
        graph = self._graphs.get(level)
        if graph is not None and identity == graph[0]:
            self._verified.add(level)

    def materialize(self, level: str, identity: bytes | None, prefix: Prefix) -> dict[str, Any] | None:
        graph = self._graphs.get(level)
        if graph is None or level not in self._verified or identity != graph[0]:
            self.misses += 1
            return None
        if self._busy:
            raise RuntimeError("prepared_level_replay_is_already_active")
        self._busy = True
        try:
            payload = graph[1](prefix)
        finally:
            self._busy = False
        self.payload_replays[level] += 1
        return payload

    def snapshot(self) -> dict[str, Any]:
        return {
            "captured_levels": sorted(self._graphs),
            "native_audit_verified": bool(self._verified),
            "verified_levels": sorted(self._verified),
            "payload_replays": sum(self.payload_replays.values()),
            "payload_replays_by_level": dict(self.payload_replays),
            "misses": self.misses,
            "walk_templates_built": self.walk_templates_built,
            "walk_templates_reused": self.walk_templates_reused,
        }

    def close(self) -> None:
        self._graphs.clear()
        self._verified.clear()


_ACTIVE: ContextVar[PreparedLevelReplay | None] = ContextVar(
    "prepared_level_replay", default=None,
)


def active_prepared_level_replay() -> PreparedLevelReplay | None:
    return _ACTIVE.get()


@contextmanager
def use_prepared_level_replay(
    levels: Sequence[str] = ("L0",),
) -> Iterator[PreparedLevelReplay]:
    state = PreparedLevelReplay(levels)
    token = _ACTIVE.set(state)
    try:
        yield state
    finally:
        _ACTIVE.reset(token)
        state.close()
