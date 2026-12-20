"""Reuse already solved selection states on a proved right-closed interval."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import math
from typing import Any

from .l1_window_dependencies import active_l1_role_bank


_ENABLED = ContextVar("selection_suffix_enabled", default=False)
_COUNT_FIELDS = 10
_MAX_SEEDS_PER_SOLVER = 2


@contextmanager
def use_selection_suffix() -> Iterator[None]:
    token = _ENABLED.set(True)
    try:
        yield
    finally:
        _ENABLED.reset(token)


@dataclass(slots=True)
class _Seed:
    geometry: tuple[tuple[float, float], ...]
    facts: dict[int, tuple[Any, ...] | None]
    counts: dict[int, tuple[int, ...]]
    tables: tuple[dict[tuple[int, str], Any], ...]


def _same_rank_geometry(before, current, start, facts, *, origin_quality: bool) -> bool:
    # Terminal alternatives use the physical end p2. Completed alternatives
    # also use their cut p2 and, in the origin-ranked passes, the entire
    # candidate's p1/p2 range for its origin-extreme penalty.
    if before[-1][1] != current[-1][1]:
        return False
    for width, *_ in facts[0]:
        end = start + width
        if before[end - 1][1] != current[end - 1][1]:
            return False
        if origin_quality and before[start:end] != current[start:end]:
            return False
    return True


class SelectionSuffix:
    def __init__(
        self, bank, geometry, solver, mode, selection_end, has_prefix, inspect,
        origin_rank_geometry: bool | None, compact_l3: bool,
    ) -> None:
        self.bank = bank
        self.geometry = geometry
        self.solver = solver
        self.key = (solver, mode)
        self.seed = bank.selection_suffix_seeds.get(self.key)
        self.capture = self.seed is None and not has_prefix
        self.facts: dict[int, tuple[Any, ...] | None] = {}
        self.counts: dict[int, tuple[int, ...]] = {}
        self.reuse_from = len(geometry)
        self.delta = 0
        counts = [0] * _COUNT_FIELDS
        if self.seed is not None:
            self.delta = len(geometry) - len(self.seed.geometry)
            compare_rank_geometry = origin_rank_geometry is not None and self.delta == 0 and not has_prefix
            v24_transitions_only = solver == "v24" and compact_l3 and self.delta == 0 and not has_prefix
            for start in range(len(geometry) - 1, selection_end - 1, -1):
                previous = start - self.delta
                old_facts = self.seed.facts.get(previous)
                if old_facts is None:
                    break
                same_row = self.seed.geometry[previous] == geometry[start]
                same_geometry = (
                    _same_rank_geometry(self.seed.geometry, geometry, start, old_facts, origin_quality=origin_rank_geometry)
                    if compare_rank_geometry else same_row or v24_transitions_only
                )
                if not same_geometry or old_facts != inspect(start, old_facts):
                    break
                self.reuse_from = start
                if not same_row:
                    bank.counts[solver + "_rank_geometry_changed_rows_proved"] += 1
                totals = self.seed.counts[previous]
                for i, value in enumerate(totals):
                    if solver == "v52" and i == _COUNT_FIELDS - 1:
                        counts[i] = max(counts[i], value)
                    else:
                        counts[i] += value
        self.totals = tuple(counts)
        reused = len(geometry) - self.reuse_from
        prefix = {"v24": "v24_suffix", "v26": "v26_suffix", "v52": "selection_suffix"}[solver]
        bank.counts[prefix + ("_reuse_calls" if reused else "_full_solves")] += 1
        bank.counts[prefix + "_starts_reused"] += reused

    def save(self, start: int, facts: tuple[Any, ...] | None, counts: tuple[int, ...]) -> None:
        self.facts[start] = facts
        self.counts[start] = counts

    def finish(self, *tables: dict[tuple[int, str], Any]) -> None:
        if self.capture:
            seeds = self.bank.selection_suffix_seeds
            seeds[self.key] = _Seed(self.geometry, self.facts, self.counts, tables)
            keys = [key for key in seeds if key[0] == self.solver]
            for key in keys[:-_MAX_SEEDS_PER_SOLVER]:
                seeds.pop(key)

    def prior(self, start: int, direction: str, *, table: int, default: Any = None) -> Any:
        if self.seed is None or not self.reuse_from <= start < len(self.geometry):
            return default
        return self.seed.tables[table].get((start - self.delta, direction), default)


def open_selection_suffix(
    domain: Sequence[Mapping[str, Any]],
    *,
    solver: str,
    mode: tuple[bool, ...],
    selection_end: int,
    has_prefix: bool,
    inspect: Callable[[int, tuple[Any, ...]], tuple[Any, ...] | None],
    origin_rank_geometry: bool | None = None,
) -> SelectionSuffix | None:
    bank = active_l1_role_bank()
    # This isolated version holds one already-built DP table per mode.
    if not _ENABLED.get() or bank is None or not bank.min_domain_rows <= len(domain) <= 1024:
        return None
    geometry = []
    for row in domain:
        endpoints = (row.get("p1"), row.get("p2"))
        if any(type(value) is not float or not math.isfinite(value) for value in endpoints):
            return None
        geometry.append(endpoints)
    # First apply the narrower rank-geometry check to the compact L3 solver.
    compact_l3 = len(domain) <= 64 and all(row.get("source_level") == "L2" for row in domain)
    return SelectionSuffix(
        bank, tuple(geometry), solver, mode, selection_end, has_prefix, inspect,
        origin_rank_geometry if compact_l3 else None, compact_l3,
    )


def selection_transition_facts(
    start: int,
    size: int,
    options: Sequence[Mapping[str, Any]],
    formed: Sequence[Mapping[str, Any]],
    shape_count: int,
    waiting_cuts: set[int],
    member_overlap_edges: frozenset[tuple[int, int]],
    raw_allowed: bool | None,
) -> tuple[Any, ...] | None:
    completed = []
    for option in options:
        end = int(option["end_offset"]) + 1
        if int(option["start_offset"]) != start or not start < end <= size:
            return None
        completed.append((
            end - start, str(option["direction"]), int(option.get("strict_endpoint_extreme_score", 0)),
            option.get("terminal_pending_reverse_completion") is True,
            (start, end) in member_overlap_edges,
        ))
    formed_facts = tuple(
        (str(value["direction"]), int(value.get("strict_endpoint_extreme_score", 0)))
        for value in formed
    )
    return (
        tuple(completed), formed_facts, shape_count,
        tuple(sorted(end - start for end in waiting_cuts)), raw_allowed,
    )
