"""Reuse raw starts whose complete source and BSP suffix still match."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
import marshal

from .bsp_dependency_index import BoundBspReads, ReadCollector
from .l1_window_dependencies import _role_facts, active_l1_role_bank


_IDX_LIST_FIELDS = frozenset({
    "segment_indices", "prefix3_range", "candidate_range", "range",
    "excluded_prefix_seg_indices", "comparison_seg_indices", "extreme_seg_indices",
    "selected_center_member_indices", "selected_center_core_indices",
    "overrun_extreme_member_indices",
})
_OFFSET_LIST_FIELDS = frozenset({"left_member_offsets", "right_member_offsets"})
_OFFSET_FIELDS = frozenset({"start_offset", "end_offset", "required_end_offset"})
_PREFIX_ENABLED = ContextVar("raw_prefix_checkpoints_enabled", default=False)
_MAX_PREFIX_BYTES = 32 * 1024 * 1024
RAW_PREFIX_STRIDE = 48


@contextmanager
def use_raw_prefix_checkpoints() -> Iterator[None]:
    token = _PREFIX_ENABLED.set(True)
    try:
        yield
    finally:
        _PREFIX_ENABLED.reset(token)


class UnboundRawCoordinates(ValueError):
    pass


def _rebind(value: Any, position_delta: int, index_delta: int, key: str = "") -> Any:
    if key in _IDX_LIST_FIELDS or key.endswith("_global_indices"):
        if type(value) is not list or any(type(item) is not int for item in value):
            raise UnboundRawCoordinates(key)
        return [item + index_delta for item in value]
    if key in _OFFSET_LIST_FIELDS:
        if type(value) is not list or any(type(item) is not int for item in value):
            raise UnboundRawCoordinates(key)
        return [item + position_delta for item in value]
    if key.endswith(("_global_idx", "_seg_idx")):
        if value is None:
            return None
        if type(value) is not int:
            raise UnboundRawCoordinates(key)
        return value + index_delta
    if key in _OFFSET_FIELDS:
        if type(value) is not int:
            raise UnboundRawCoordinates(key)
        return value + position_delta
    if key.endswith(("_idx", "_indices", "_offset", "_offsets", "_position")):
        if not key.endswith("_candidate_relative_offset"):
            raise UnboundRawCoordinates(key)
    if type(value) is dict:
        return {
            child_key: _rebind(child, position_delta, index_delta, child_key)
            for child_key, child in value.items()
        }
    if type(value) in (list, tuple):
        return type(value)(_rebind(child, position_delta, index_delta) for child in value)
    return value


# The native batch is an optional spelling of _rebind(..., -offset, 0).
# Keep the schema here, and use the original walk for unknown coordinates,
# custom containers, alternate readers or an older/missing extension.
try:
    from ._candidate_binding import move_candidates as _move_candidates
except (ImportError, OSError):
    _move_candidates = None

_INITIAL_REBIND = (_rebind, _rebind.__code__, _IDX_LIST_FIELDS, _OFFSET_LIST_FIELDS, _OFFSET_FIELDS)
_MOVE_SCHEMA = tuple(tuple(sorted(names)) for names in _INITIAL_REBIND[2:])


def moved_raw_graph(graph, offset):
    if (_move_candidates is None or type(graph) is not dict or len(graph) < 32
            or type(offset) is not int or not 0 < offset <= 16384
            or _rebind is not _INITIAL_REBIND[0] or _rebind.__code__ is not _INITIAL_REBIND[1]
            or _IDX_LIST_FIELDS is not _INITIAL_REBIND[2]
            or _OFFSET_LIST_FIELDS is not _INITIAL_REBIND[3] or _OFFSET_FIELDS is not _INITIAL_REBIND[4]):
        return None
    return _move_candidates(graph, offset, *_MOVE_SCHEMA)


@dataclass(frozen=True, slots=True)
class RawStart:
    candidates: list[dict[str, Any]]
    considered: int
    rejected: dict[str, int]
    guard_witnesses: list[dict[str, Any]]
    ddgg_witnesses: list[dict[str, Any]]
    ddgg_proof_count: int

    def save(self) -> bytes:
        return marshal.dumps(
            (self.candidates, self.considered, self.rejected, self.guard_witnesses,
             self.ddgg_witnesses, self.ddgg_proof_count),
            4,
        )

    @classmethod
    def load(cls, encoded: bytes) -> RawStart:
        return cls(*marshal.loads(encoded))


@dataclass(frozen=True, slots=True)
class RawSuffixSeed:
    source_tokens: tuple[int, ...]
    domain_start: int
    first_idx: int
    size: int
    mode: tuple[bool, bool]
    starts: tuple[bytes, ...]

    @property
    def extra_tail(self) -> int:
        return len(self.source_tokens) - self.domain_start - self.size


@dataclass(frozen=True, slots=True)
class RawPrefixCheckpoint:
    stop: int
    extrema: tuple[float, float, float, float, float, float, float, float]
    extrema_origins: tuple[int, int, int, int]
    first_three: tuple[float | None, float | None, bool]
    raw_start: bytes
    reads: BoundBspReads
    ddgg_hint: dict[str, Any] | None
    ddgg_verified: bool | None
    open_events: tuple[bytes, ...] = ()


@dataclass(frozen=True, slots=True)
class _RawPrefixSeed:
    tokens: tuple[int, ...]
    size: int
    starts: dict[int, list[RawPrefixCheckpoint]]


def _prefix_ddgg_hint(ddgg: Any, start: int, stop: int) -> dict[str, Any] | None:
    if ddgg is None:
        return None
    hint = ddgg.witnesses_by_start[start]
    return hint if hint is not None and hint["required_end_offset"] < stop else None


class RawPrefixPlan:
    """Resume a raw start after a verified unchanged prefix of its end scan."""

    def __init__(self, scan: RawSuffixScan) -> None:
        self.scan = scan
        self.rolling = getattr(scan.bank, "_standalone_append", False) is True
        self.stride = 3 if self.rolling else min(RAW_PREFIX_STRIDE, max(3, scan.size // 8))
        self.key = (scan.mode, scan.index.first_idx, scan.domain_start)
        self.seed = scan.bank.raw_prefix_seeds.get(self.key)
        self.capture = self.seed is None and scan.bank.raw_prefix_bytes < _MAX_PREFIX_BYTES
        self.starts: dict[int, list[RawPrefixCheckpoint]] = {}
        self.bytes = 0
        self.unchanged = 0
        if self.seed is not None:
            for pos in range(scan.domain_start, scan.domain_start + min(scan.size, self.seed.size)):
                if self.seed.tokens[pos] != scan.index.tokens[pos]:
                    break
                self.unchanged += 1

    def resume(self, start: int, ddgg: Any, *, count: bool = True) -> RawPrefixCheckpoint | None:
        if self.seed is None or start + self.stride > self.unchanged:
            return None
        for item in reversed(self.seed.starts.get(start, ())):
            if item.stop > self.unchanged or item.stop > self.scan.size:
                continue
            if item.ddgg_hint != _prefix_ddgg_hint(ddgg, start, item.stop):
                continue
            if not self.scan.index.matches(item.reads, self.scan.first_idx + start):
                continue
            if item.open_events and not self.scan.index.confirm(item.open_events):
                continue
            if item.ddgg_verified is not None:
                key = (start, item.ddgg_hint["required_end_offset"])
                if key in ddgg._role_proof_cache and ddgg._role_proof_cache[key] is not item.ddgg_verified:
                    continue
                if count:
                    ddgg._role_proof_cache[key] = item.ddgg_verified
            if count:
                self.scan.bank.counts["raw_prefix_starts_reused"] += 1
                self.scan.bank.counts["raw_prefix_ends_reused"] += item.stop - start
            return item
        return None

    def checkpoint(
        self, start: int, stop: int, extrema, origins, first_three,
        raw_start: RawStart, collector: ReadCollector, ddgg: Any,
    ) -> bool:
        reads = self.scan.index.bind(collector, self.scan.first_idx + start)
        if reads is None:
            return False
        result = raw_start.save()
        hint = _prefix_ddgg_hint(ddgg, start, stop)
        verified = None if hint is None else ddgg._role_proof_cache.get(
            (start, hint["required_end_offset"])
        )
        cost = len(result) + 8 * len(reads.row_tokens) + 64 * len(reads.limits) + 512
        if self.scan.bank.raw_prefix_bytes + self.bytes + cost > _MAX_PREFIX_BYTES:
            self.capture = False
            return False
        self.bytes += cost
        self.starts.setdefault(start, []).append(RawPrefixCheckpoint(
            stop, extrema, origins, first_three, result, reads, hint, verified,
        ))
        self.scan.bank.counts["raw_prefix_checkpoints_saved"] += 1
        return True

    def advance(
        self, start: int, prior: RawPrefixCheckpoint | None, reads: ReadCollector,
        extrema, origins, first_three, ddgg: Any,
    ) -> None:
        """Store only a validated prefix of this private, append-only scan.

        A resumed start already rechecked the inherited BSP bounds and DD/GG
        evidence. The active collector also carries those reads into the next
        generation. A proof touching the old physical end cannot extend.
        Retain the previous valid checkpoint as a conservative fallback.
        """
        scan = self.scan
        anchor = scan.first_idx + start
        bound = scan.index.bind(reads, anchor)
        item = prior
        if (bound is not None and bound.end_offset is None
                and not any(g.exact and start + g.limit == scan.size
                            for g in bound.limits)):
            hint = _prefix_ddgg_hint(ddgg, start, scan.size)
            verified = None if hint is None else ddgg._role_proof_cache.get(
                (start, hint["required_end_offset"])
            )
            # Keep every still-open query of the resumed prefix as well as
            # all new ones. Only the current suffix's own raw graph may use it.
            queries = set(prior.open_events) if prior is not None else set()
            queries.update(getattr(reads, "open_events", ()))
            if len(queries) > 512:
                return
            item = RawPrefixCheckpoint(
                scan.size, extrema, origins, first_three,
                scan.records[-1], bound, hint, verified, tuple(sorted(queries)),
            )
        if item is None:
            return
        cost = len(item.raw_start) + 8 * len(item.reads.row_tokens) + 128 * len(item.reads.limits) + 1536
        cost += sum(96 + len(q) for q in item.open_events)
        if scan.bank.raw_prefix_bytes + self.bytes + cost > _MAX_PREFIX_BYTES:
            return
        self.starts[start] = [item]
        self.bytes += cost
        scan.bank.counts["append_checkpoint_updated" if item is not prior
                         else "append_checkpoint_kept"] += 1

    def finish(self) -> None:
        if self.rolling:
            # At most two generations are alive, under the same combined cap.
            self.scan.bank.raw_prefix_seeds.clear()
            self.scan.bank.raw_prefix_bytes = 0
        if self.starts:
            self.scan.bank.raw_prefix_seeds[self.key] = _RawPrefixSeed(
                self.scan.index.tokens, self.scan.size, self.starts,
            )
            self.scan.bank.raw_prefix_bytes += self.bytes


class RawSuffixScan:
    def __init__(self, bank, index, domain_start: int, first_idx: int, size: int, mode) -> None:
        self.bank = bank
        self.index = index
        self.domain_start = domain_start
        self.first_idx = first_idx
        self.size = size
        self.mode = mode
        self.records: list[bytes] = []
        self.prefix_plan = RawPrefixPlan(self) if _PREFIX_ENABLED.get() else None
        self.seed: RawSuffixSeed | None = None
        self.reuse_from = size
        extra_tail = len(index.tokens) - domain_start - size
        for seed in bank.raw_suffix_seeds:
            if seed.mode != mode or seed.extra_tail != extra_tail:
                continue
            matched = 0
            for before, current in zip(reversed(seed.source_tokens), reversed(index.tokens)):
                if before != current:
                    break
                matched += 1
            reusable = min(seed.size, size, max(0, matched - extra_tail))
            if size - reusable < self.reuse_from:
                self.reuse_from = size - reusable
                self.seed = seed
        if self.seed is None:
            bank.counts["raw_graph_full_builds"] += 1
        else:
            bank.counts["raw_graph_suffix_builds"] += 1

    def lookup(self, start: int, *, count: bool = True) -> RawStart | None:
        seed = self.seed
        if seed is None or start < self.reuse_from:
            return None
        position_delta = self.size - seed.size
        index_delta = self.first_idx - seed.first_idx + position_delta
        try:
            options, considered, rejected, guard, ddgg, ddgg_proof_count = marshal.loads(
                seed.starts[start - position_delta]
            )
            if position_delta or index_delta:
                options = _rebind(options, position_delta, index_delta)
                guard = _rebind(guard, position_delta, index_delta)
                ddgg = _rebind(ddgg, position_delta, index_delta)
        except (EOFError, TypeError, ValueError, IndexError):
            if count:
                self.bank.counts["raw_start_rebind_fallbacks"] += 1
            return None
        if count:
            self.bank.counts["raw_starts_reused"] += 1
        return RawStart(options, considered, rejected, guard, ddgg, ddgg_proof_count)

    def save(self, result: RawStart) -> None:
        self.records.append(result.save())

    def finish(self) -> None:
        seed = RawSuffixSeed(
            self.index.tokens, self.domain_start, self.first_idx, self.size,
            self.mode, tuple(self.records),
        )
        if len(seed.starts) != self.size:
            raise ValueError("partial raw suffix receipt")
        seeds = self.bank.raw_suffix_seeds
        seeds.insert(0, seed)
        del seeds[4:]
        if self.prefix_plan is not None:
            self.prefix_plan.finish()


def open_raw_suffix_scan(
    rows: Sequence[Mapping[str, Any]],
    by_idx: Mapping[int, Mapping[str, Any]],
    bsp_context: Any,
    *,
    endpoint_policy: str,
    use_nine_shortcut: bool,
    apply_third_bsp_gate: bool,
    apply_reverse_origin_gate: bool,
    has_explicit_bounds: bool,
) -> RawSuffixScan | None:
    bank = active_l1_role_bank()
    if bank is None:
        bank = getattr(bsp_context, "_standalone_raw_bank", None)
    index = getattr(bsp_context, "_bsp_reads", None)
    if (
        bank is None or index is None or len(rows) < bank.min_domain_rows
        or endpoint_policy != "legacy_compatible"
        or not apply_third_bsp_gate or has_explicit_bounds
    ):
        return None
    first_idx = rows[0].get("idx")
    if type(first_idx) is not int:
        return None
    position = first_idx - index.first_idx
    if position < 0 or position + len(rows) > len(index.tokens):
        return None
    previous = None
    for offset, row in enumerate(rows):
        idx = first_idx + offset
        direction = row.get("direction")
        facts = _role_facts(row)
        indexed = by_idx.get(idx)
        if (
            facts is None or row["idx"] != idx or direction not in {"up", "down"}
            or previous == direction or bank.source_tokens.get(facts) != index.tokens[position + offset]
            or (indexed is not row and (
                indexed is None or indexed.get("idx") != idx or _role_facts(indexed) != facts
            ))
        ):
            return None
        previous = direction
    # Receipts contain the raw per-start result before any reverse-origin
    # filtering. Both callers can resume the same scan. The gated caller
    # still applies its original ordered filter to the assembled graph.
    scan = RawSuffixScan(
        bank, index, position, first_idx, len(rows),
        (use_nine_shortcut, bool(bsp_context.protect_origin_prefix)),
    )
    if apply_reverse_origin_gate:
        key = "raw_gated_scan_resumed" if scan.seed is not None else "raw_gated_scan_seeded"
        bank.counts[key] += 1
    return scan
