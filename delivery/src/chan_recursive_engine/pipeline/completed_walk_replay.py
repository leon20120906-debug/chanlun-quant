"""Reuse a completed unit after binding its current edge and source reads."""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import marshal
from typing import Any

from .bsp_dependency_index import BoundBspReads, ReadCollector
from .l1_window_dependencies import active_l1_role_bank


_ENABLED = ContextVar("completed_walk_replay_enabled", default=False)
_MAX_ENTRIES = 8_192
_MAX_BYTES = 24 * 1024 * 1024
_TERMINAL_CHANNELS = frozenset({
    "terminal_pending_reverse_no_extreme",
    "terminal_reverse_third_bsp_pending",
    "terminal_short_reverse_origin_break",
})


@contextmanager
def use_completed_walk_replay() -> Iterator[None]:
    token = _ENABLED.set(True)
    try:
        yield
    finally:
        _ENABLED.reset(token)


@dataclass(frozen=True, slots=True)
class _Receipt:
    unit: bytes
    reads: BoundBspReads
    size: int


class CompletedWalkPlan:
    def __init__(self, bank, index, mode, rows, facts) -> None:
        self.bank = bank
        self.index = index
        self.mode = mode
        self.rows = rows
        self.facts = facts

    def key(self, start: int, end: int, candidate, confirmation) -> tuple[Any, ...] | None:
        if (
            type(candidate) is not dict or type(confirmation) is not dict
            or confirmation.get("confirmation_channel") in _TERMINAL_CHANNELS
            or not 0 <= start < end <= len(self.rows)
        ):
            return None
        first = self.rows[start]["idx"]
        indices = candidate.get("segment_indices")
        if (
            type(indices) not in (list, tuple) or len(indices) != end - start
            or any(type(idx) is not int or idx != first + i for i, idx in enumerate(indices))
        ):
            return None
        try:
            edge_facts = marshal.dumps((candidate, confirmation), 2)
        except (TypeError, ValueError):
            return None
        return self.mode, first, self.facts[start:end], edge_facts

    def load(self, key: tuple[Any, ...], *, unit_id: int, asof: int) -> dict[str, Any] | None:
        receipts = self.bank.completed_walk_receipts
        receipt = receipts.get(key)
        if receipt is None or not self.index.matches(receipt.reads, key[1]):
            return None
        try:
            unit = marshal.loads(receipt.unit)
        except (EOFError, TypeError, ValueError):
            return None
        receipts[key] = receipts.pop(key)
        unit["final_unit_id"] = unit_id
        unit["decision_asof_seg_idx"] = asof
        self.bank.counts["completed_walk_templates_reused"] += 1
        return unit

    def store(self, key: tuple[Any, ...], unit: dict[str, Any], collector: ReadCollector) -> None:
        self.bank.counts["completed_walk_templates_built"] += 1
        reads = self.index.bind(collector, key[1])
        if reads is None:
            self.bank.counts["completed_walk_templates_unbound"] += 1
            return
        try:
            frozen = marshal.dumps(unit, 4)
        except (TypeError, ValueError):
            return
        size = (
            len(frozen) + sum(map(len, key[2])) + len(key[3])
            + 8 * len(reads.row_tokens) + 64 * len(reads.limits)
        )
        if size > _MAX_BYTES:
            return
        bank = self.bank
        receipts = bank.completed_walk_receipts
        old = receipts.pop(key, None)
        if old is not None:
            bank.completed_walk_bytes -= old.size
        while receipts and (len(receipts) >= _MAX_ENTRIES or bank.completed_walk_bytes + size > _MAX_BYTES):
            bank.completed_walk_bytes -= receipts.pop(next(iter(receipts))).size
        receipts[key] = _Receipt(frozen, reads, size)
        bank.completed_walk_bytes += size


def open_completed_walk_plan(
    rows: Sequence[Mapping[str, Any]],
    *,
    by_idx: Mapping[int, Mapping[str, Any]],
    context: Any,
    mode: tuple[Any, ...],
) -> CompletedWalkPlan | None:
    bank = active_l1_role_bank()
    index = getattr(context, "_bsp_reads", None)
    if not _ENABLED.get() or bank is None or index is None or not bank.min_domain_rows <= len(rows) <= 2048:
        return None
    first = rows[0].get("idx")
    if type(first) is not int or any(
        type(row) is not dict or row.get("idx") != first + i or by_idx.get(first + i) is not row
        for i, row in enumerate(rows)
    ):
        return None
    try:
        facts = tuple(marshal.dumps(row, 2) for row in rows)
    except (TypeError, ValueError):
        return None
    return CompletedWalkPlan(bank, index, (index.first_idx, *mode), rows, facts)
