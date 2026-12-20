"""Actual source reads for an unchanged BSP decision in the current symbol."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ConfirmedLimit:
    probe: int
    limit: int
    exact: bool


@dataclass(frozen=True, slots=True)
class SourceReads:
    start: int
    stop: int
    limits: tuple[ConfirmedLimit, ...] = ()
    physical_end: bool = False


@dataclass(frozen=True, slots=True)
class BoundBspReads:
    start_offset: int
    row_tokens: tuple[int, ...]
    limits: tuple[ConfirmedLimit, ...]
    end_offset: int | None


class ReadCollector:
    def __init__(self) -> None:
        self.start: int | None = None
        self.stop = 0
        self.limits: set[ConfirmedLimit] = set()
        self.physical_end = False
        self.valid = True

    def record(self, reads: SourceReads | None) -> None:
        if reads is None:
            self.valid = False
            return
        self.start = reads.start if self.start is None else min(self.start, reads.start)
        self.stop = max(self.stop, reads.stop)
        self.limits.update(reads.limits)
        self.physical_end |= reads.physical_end

    def merge(self, child: ReadCollector) -> None:
        if not self.valid:
            return
        self.valid &= child.valid
        if child.start is not None:
            self.record(SourceReads(child.start, child.stop, tuple(child.limits), child.physical_end))


class BspDependencyIndex:
    """Match only the read rows, with explicit proof of observation bounds."""

    def __init__(
        self, tokens: tuple[int, ...], first_idx: int, next_unconfirmed: Sequence[int],
    ) -> None:
        self.tokens = tokens
        self.first_idx = first_idx
        self.next_unconfirmed = next_unconfirmed
        self.collector: ReadCollector | None = None

    @contextmanager
    def capture(self) -> Iterator[ReadCollector]:
        collector = ReadCollector()
        prior = self.collector
        self.collector = collector
        try:
            yield collector
        finally:
            self.collector = prior
            if prior is not None:
                prior.merge(collector)

    def record(self, reads: SourceReads | None) -> None:
        if self.collector is not None:
            self.collector.record(reads)

    def include_matched_proof(self, proof: BoundBspReads | None, anchor_idx: int) -> None:
        if self.collector is None:
            return
        if proof is None:
            self.record(None)
            return
        if not proof.row_tokens and not proof.limits and proof.end_offset is None:
            return
        anchor = anchor_idx - self.first_idx
        start = anchor + proof.start_offset
        self.record(SourceReads(
            start, start + len(proof.row_tokens),
            tuple(ConfirmedLimit(anchor + guard.probe, anchor + guard.limit, guard.exact)
                  for guard in proof.limits),
            proof.end_offset is not None,
        ))

    def bind(self, collector: ReadCollector, anchor_idx: int) -> BoundBspReads | None:
        start = collector.start
        anchor = anchor_idx - self.first_idx
        if not collector.valid or not 0 <= anchor < len(self.tokens):
            return None
        if start is None:
            return BoundBspReads(0, (), (), None)
        stop = collector.stop
        if not 0 <= start <= stop <= len(self.tokens):
            return None
        return BoundBspReads(
            start - anchor,
            self.tokens[start:stop],
            tuple(ConfirmedLimit(item.probe - anchor, item.limit - anchor, item.exact)
                  for item in sorted(collector.limits, key=lambda row: (row.probe, row.limit, row.exact))),
            len(self.tokens) - anchor if collector.physical_end else None,
        )

    def matches(self, proof: BoundBspReads, anchor_idx: int) -> bool:
        anchor = anchor_idx - self.first_idx
        start = anchor + proof.start_offset
        stop = start + len(proof.row_tokens)
        if not 0 <= anchor < len(self.tokens) or not 0 <= start <= stop <= len(self.tokens):
            return False
        if proof.end_offset is not None and anchor + proof.end_offset != len(self.tokens):
            return False
        if self.tokens[start:stop] != proof.row_tokens:
            return False
        for guard in proof.limits:
            probe = anchor + guard.probe
            if not 0 <= probe < len(self.next_unconfirmed):
                return False
            observed = self.next_unconfirmed[probe]
            expected = anchor + guard.limit
            if observed < expected or (guard.exact and observed != expected):
                return False
        return True
