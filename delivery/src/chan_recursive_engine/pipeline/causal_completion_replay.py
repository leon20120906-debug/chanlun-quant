"""Reuse an unchanged positive V45 decision without freezing other channels."""
from __future__ import annotations

from dataclasses import dataclass
import marshal

from .bsp_dependency_index import BoundBspReads, SourceReads
from .l1_window_dependencies import active_l1_role_bank
from .seeded_candidate_rebuild import causal_completion_receipts


@dataclass(frozen=True, slots=True)
class _ReturnReceipt:
    reads: BoundBspReads
    witness: bytes


class ReturnReplay:
    def __init__(self, domain, context, receipts, capture, counts, mode) -> None:
        self.domain = domain
        self.index = context._bsp_reads
        self.position_by_idx = context.position_by_idx
        self.receipts = receipts
        self.capture = capture
        self.counts = counts
        self.mode = (mode, context.protect_origin_prefix, domain[0]["idx"], len(domain))
        self.hits = 0

    def witness(self, candidate, *, in_strict_graph, upper_bound, compute):
        start = int(candidate["start_offset"])
        end = int(candidate["end_offset"])
        anchor = int(self.domain[start]["idx"])
        key = (
            self.mode, start, end, candidate.get("direction"),
            in_strict_graph, candidate.get("qualified_by_strict_successor") is True, upper_bound,
        )
        if not self.capture:
            prior = self.receipts.get(key)
            if prior is not None and self.index.matches(prior.reads, anchor):
                self.index.include_matched_proof(prior.reads, anchor)
                self.hits += 1
                self.counts["completion_causal_v45_reused"] += 1
                return marshal.loads(prior.witness)
            return compute()

        with self.index.capture() as reads:
            value = compute()
            if value is None:
                return None
            return_idx = int(value["return_global_idx"])
            position = self.position_by_idx[return_idx]
            # The direct V45 and return-tail validators read this entire
            # prefix. The nested role and event/return queries separately
            # report any reads that reach farther, including failed probes.
            self.index.record(SourceReads(self.position_by_idx[anchor], position + 1))
        bound = self.index.bind(reads, anchor)
        if bound is not None and key not in self.receipts:
            self.receipts[key] = _ReturnReceipt(bound, marshal.dumps(value, 4))
            self.counts["completion_causal_v45_captured"] += 1
        return value


def open_return_replay(domain, context, by_idx, *, mode) -> ReturnReplay | None:
    bank = active_l1_role_bank()
    owner = causal_completion_receipts(bank, len(domain))
    if owner is None or context is None or context._bsp_reads is None or by_idx is None:
        return None
    start = context.position_by_idx.get(domain[0]["idx"])
    if (
        start is None or len(domain) > len(context.rows) - start
        or any(row != context.rows[start + i] for i, row in enumerate(domain))
        or any(row != by_idx.get(row["idx"]) for row in context.rows)
    ):
        return None
    receipts, capture, counts = owner
    return ReturnReplay(domain, context, receipts, capture, counts, mode)
