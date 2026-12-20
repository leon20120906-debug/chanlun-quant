"""Independent L1 role proofs bound to physical rows and current BSP decisions."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import repeat
from math import isfinite
from operator import is_
from sys import getsizeof
from typing import Any
import marshal

from .bsp_dependency_index import BoundBspReads, BspDependencyIndex


_MAX_RECEIPTS_PER_LANE = 16_384
_MAX_BYTES_PER_LANE = 64 * 1024 * 1024
_SOURCE_FACT_MAX_ENTRIES = 8_192
_SOURCE_FACT_MAX_BYTES = 8 * 1024 * 1024
_GLOBAL_ROLE_LISTS = frozenset({
    "selected_core_global_indices",
    "omitted_front_pair_global_indices",
    "prior_same_direction_global_indices",
    "required_earlier_core_global_indices",
    "required_earlier_member_global_indices",
    "center_member_indices",
})
_GLOBAL_ROLE_SCALARS = frozenset({"initial_segment_idx"})


class UnboundRoleCoordinates(ValueError):
    pass


def _role_facts(row: Mapping[str, Any]) -> tuple[Any, ...] | None:
    if type(row) is not dict or type(row.get("idx")) is not int:
        return None
    numeric = tuple(row.get(field) for field in ("p1", "p2", "low", "high"))
    if any(type(value) is not float or not isfinite(value) or value == 0.0 for value in numeric):
        return None
    if type(row.get("is_sure")) is not bool:
        return None
    text = tuple(row.get(field) for field in ("dir", "direction", "t1", "t2"))
    if any(type(value) is not str for value in text):
        return None
    root_value = row.get("source_root_l0_segment_indices")
    if type(root_value) not in (list, tuple) or not root_value:
        return None
    roots = tuple(root_value)
    if any(type(root) is not int for root in roots):
        return None
    return (roots, numeric, text, row["is_sure"])


def _shift_role(value: Any, offset: int, *, old_start: int, old_end: int, key: str = "") -> Any:
    if key in _GLOBAL_ROLE_LISTS:
        if type(value) is not list or any(
            type(item) is not int or not old_start <= item <= old_end for item in value
        ):
            raise UnboundRoleCoordinates(key)
        return [item + offset for item in value]
    if key in _GLOBAL_ROLE_SCALARS:
        if type(value) is not int or not old_start <= value <= old_end:
            raise UnboundRoleCoordinates(key)
        return value + offset
    if key.endswith(("_global_idx", "_global_indices", "_segment_idx", "_seg_idx", "_segment_indices")):
        raise UnboundRoleCoordinates(key)
    if type(value) is dict:
        return {
            child_key: _shift_role(child, offset, old_start=old_start, old_end=old_end, key=child_key)
            for child_key, child in value.items()
        }
    if type(value) in (list, tuple):
        return type(value)(
            _shift_role(child, offset, old_start=old_start, old_end=old_end)
            for child in value
        )
    return value


@dataclass(frozen=True, slots=True)
class RoleReceipt:
    start: int
    end: int
    result: bytes
    validations: tuple[tuple[bytes, tuple[str, ...]], ...]
    read_proof: BoundBspReads | None

    @property
    def size(self) -> int:
        return len(self.result) + sum(len(centers) for centers, _ in self.validations)


class RoleBank:
    """A mutable bank owned by exactly one verified symbol and one proof lane."""

    def __init__(self, min_domain_rows: int = 128) -> None:
        self.min_domain_rows = min_domain_rows
        self.receipts: dict[tuple[Any, ...], RoleReceipt] = {}
        self.return_tail_gates: dict[tuple[Any, ...], bool] = {}
        self.source_tokens: dict[tuple[Any, ...], int] = {}
        self.raw_suffix_seeds: list[Any] = []
        self.raw_prefix_seeds: dict[tuple[Any, ...], Any] = {}
        self.raw_prefix_bytes = 0
        self.completed_walk_receipts: dict[tuple[Any, ...], Any] = {}
        self.completed_walk_bytes = 0
        self.completion_suffix_seeds: list[Any] = []
        self.selection_suffix_seeds: dict[tuple[Any, ...], Any] = {}
        self.bytes = 0
        self.counts: Counter[str] = Counter()
        self._source_fact_memo: dict[bytes, tuple[tuple[Any, ...], int]] = {}
        self._source_fact_bytes = 0

    def _source_facts(self, row: Mapping[str, Any]) -> tuple[Any, ...] | None:
        """Reuse only successfully validated facts, keyed by current content.

        The local index is checked every time but is absent from the original
        facts value, allowing its existing coordinate-rebasing behavior. Marshal
        v2 distinguishes the field/container types without recording aliases.
        Rejections are never cached; unsupported values keep the original path.
        """
        # A custom mapping key can run code even during dict.get. Keep the
        # original read order for that path before attempting any lookup.
        if (type(row) is not dict
                or not all(map(is_, map(type, row), repeat(str)))
                or type(row.get("idx")) is not int):
            return _role_facts(row)
        try:
            key = marshal.dumps((
                row.get("p1"), row.get("p2"), row.get("low"), row.get("high"),
                row.get("is_sure"), row.get("dir"), row.get("direction"),
                row.get("t1"), row.get("t2"), row.get("source_root_l0_segment_indices"),
            ), 2)
        except Exception:
            # Building a speculative key must not change the original early
            # rejection or exception for unusual mapping keys/encoded values.
            return _role_facts(row)
        cached = self._source_fact_memo.get(key)
        if cached is not None:
            return cached[0]
        facts = _role_facts(row)
        if facts is None:
            return None
        # Charge every immutable component, even shared scalars, plus a
        # conservative per-entry allowance for the mapping and (facts, size).
        size = (
            256 + getsizeof(key) + getsizeof(facts)
            + sum(getsizeof(value) for value in facts)
            + sum(getsizeof(value) for group in facts[:3] for value in group)
        )
        if size <= _SOURCE_FACT_MAX_BYTES:
            while self._source_fact_memo and (
                len(self._source_fact_memo) >= _SOURCE_FACT_MAX_ENTRIES
                or self._source_fact_bytes + size > _SOURCE_FACT_MAX_BYTES
            ):
                _old_facts, old_size = self._source_fact_memo.pop(next(iter(self._source_fact_memo)))
                self._source_fact_bytes -= old_size
            self._source_fact_memo[key] = (facts, size)
            self._source_fact_bytes += size
        return facts

    def add(self, key: tuple[Any, ...], receipt: RoleReceipt) -> None:
        size = receipt.size
        if size > _MAX_BYTES_PER_LANE:
            return
        prior = self.receipts.pop(key, None)
        if prior is not None:
            self.bytes -= prior.size
        while self.receipts and (
            len(self.receipts) >= _MAX_RECEIPTS_PER_LANE
            or self.bytes + size > _MAX_BYTES_PER_LANE
        ):
            self.bytes -= self.receipts.pop(next(iter(self.receipts))).size
        self.receipts[key] = receipt
        self.bytes += size

    def index_source(
        self, rows: Sequence[Mapping[str, Any]], next_unconfirmed: Sequence[int],
    ) -> BspDependencyIndex | None:
        if not rows or type(rows[0].get("idx")) is not int:
            return None
        first_idx = rows[0]["idx"]
        tokens = []
        for offset, row in enumerate(rows):
            facts = self._source_facts(row)
            if facts is None or row["idx"] != first_idx + offset:
                return None
            token = self.source_tokens.get(facts)
            if token is None:
                token = len(self.source_tokens)
                self.source_tokens[facts] = token
            tokens.append(token)
        return BspDependencyIndex(tuple(tokens), first_idx, next_unconfirmed)


class L1WindowDependencies:
    def __init__(self, upper_levels: Sequence[str]) -> None:
        minimum_rows = {"L1": 128, "L2": 24, "L3": 8}
        self.level_banks = {
            level: {lane: RoleBank(minimum_rows[level]) for lane in ("classifier", "audit")}
            for level in ("L1", *upper_levels)
        }
        self.local_audit: Counter[str] = Counter()

    def snapshot(self) -> dict[str, Any]:
        levels = {
            level: {
                lane: {"entries": len(bank.receipts), "bytes": bank.bytes,
                       "return_tail_entries": len(bank.return_tail_gates), **bank.counts}
                for lane, bank in banks.items()
            }
            for level, banks in self.level_banks.items()
        }
        l1_lanes = levels.pop("L1")
        return {**l1_lanes, "upper_levels": levels, "local_audit": dict(self.local_audit)}


_SCOPE: ContextVar[L1WindowDependencies | None] = ContextVar("l1_window_dependencies", default=None)
_LANE: ContextVar[RoleBank | None] = ContextVar("l1_window_dependency_lane", default=None)
_EDIT_ROOTS: ContextVar[frozenset[int]] = ContextVar("l1_window_edit_roots", default=frozenset())


@contextmanager
def use_l1_window_dependencies(
    *, upper_levels: Sequence[str] = (),
) -> Iterator[L1WindowDependencies]:
    scope = L1WindowDependencies(upper_levels)
    token = _SCOPE.set(scope)
    try:
        yield scope
    finally:
        _SCOPE.reset(token)


@contextmanager
def use_l1_role_lane(level: str, lane: str) -> Iterator[None]:
    scope = _SCOPE.get()
    if scope is None:
        yield
        return
    banks = scope.level_banks.get(str(level).upper())
    bank = banks[lane] if banks is not None else None
    token = _LANE.set(bank)
    try:
        yield
    finally:
        _LANE.reset(token)


@contextmanager
def use_l1_edit_roots(edit_roots: frozenset[int]) -> Iterator[None]:
    token = _EDIT_ROOTS.set(edit_roots)
    try:
        yield
    finally:
        _EDIT_ROOTS.reset(token)


def active_l1_role_bank() -> RoleBank | None:
    return _LANE.get()


def active_l1_edit_roots() -> frozenset[int]:
    return _EDIT_ROOTS.get()


def active_local_audit_counts() -> Counter[str] | None:
    scope = _SCOPE.get()
    return scope.local_audit if scope is not None else None


def prove_l1_return_tail(
    rows: Sequence[Mapping[str, Any]],
    *,
    protect_origin_prefix: bool,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None,
    compute: Callable[[], bool],
) -> bool:
    """The V45/V47 return gate reads only the explicitly bounded tail."""
    bank = _LANE.get()
    if bank is None or not rows:
        return compute()
    start = rows[0].get("idx")
    if type(start) is not int:
        return compute()
    facts = []
    edit_roots = _EDIT_ROOTS.get()
    for offset, row in enumerate(rows):
        fact = bank._source_facts(row)
        idx = start + offset
        if (
            fact is None or row["idx"] != idx
            or any(root in edit_roots for root in fact[0])
        ):
            return compute()
        if segment_by_idx is not None:
            indexed = segment_by_idx.get(idx)
            if indexed is not row and (
                indexed is None or indexed.get("idx") != idx or bank._source_facts(indexed) != fact
            ):
                return compute()
        facts.append(fact)
    key = (protect_origin_prefix, tuple(facts))
    if key in bank.return_tail_gates:
        bank.counts["return_tail_hits"] += 1
        return bank.return_tail_gates[key]
    result = compute()
    if len(bank.return_tail_gates) >= _MAX_RECEIPTS_PER_LANE:
        del bank.return_tail_gates[next(iter(bank.return_tail_gates))]
    bank.return_tail_gates[key] = result
    bank.counts["return_tail_solves"] += 1
    return result


class ContextRoleProofs:
    """Fast within one full BSP context, checked on every cross-context hit."""

    def __init__(
        self, bank: RoleBank, *, protect_origin_prefix: bool, source: BspDependencyIndex | None,
    ) -> None:
        self.bank = bank
        self.protect_origin_prefix = protect_origin_prefix
        self.source = source
        self.local: dict[tuple[Any, ...], tuple[bytes, BoundBspReads | None]] = {}

    def solve(
        self,
        ordered: Sequence[Mapping[str, Any]],
        modes: tuple[bool, bool, bool],
        validate: Callable[[Sequence[Mapping[str, Any]]], list[str]] | None,
        parse: Callable[[Callable[[Sequence[Mapping[str, Any]]], list[str]] | None], dict[str, Any]],
    ) -> dict[str, Any]:
        if not ordered:
            return parse(validate)
        start = ordered[0].get("idx")
        if type(start) is not int:
            return parse(validate)
        facts = []
        for offset, row in enumerate(ordered):
            fact = self.bank._source_facts(row)
            if fact is None or row["idx"] != start + offset:
                return parse(validate)
            facts.append(fact)
        end = start + len(facts) - 1
        key = (self.protect_origin_prefix, modes, tuple(facts))
        local_key = (start, key)
        cached = self.local.get(local_key)
        if cached is not None:
            self.bank.counts["same_context_hits"] += 1
            result_bytes, read_proof = cached
            if self.source is not None:
                self.source.include_matched_proof(read_proof, start)
            return marshal.loads(result_bytes)

        edit_roots = _EDIT_ROOTS.get()
        outside = not edit_roots or not any(
            root in edit_roots for fact in facts for root in fact[0]
        )
        receipt = self.bank.receipts.get(key) if outside else None
        if receipt is not None:
            same_reads = (
                self.source is not None and receipt.read_proof is not None
                and self.source.matches(receipt.read_proof, start)
            )
            # Replay every validator, including rejected interpretations, when
            # the actual source reads cannot be proved identical.
            matched = same_reads or not receipt.validations
            read_proof = receipt.read_proof if same_reads else None
            if not matched and validate is not None:
                capture = (
                    self.source.capture()
                    if self.source is not None and self.source.collector is not None
                    else nullcontext(None)
                )
                with capture as collector:
                    matched = all(
                        tuple(validate(marshal.loads(centers))) == issues
                        for centers, issues in receipt.validations
                    )
                if matched and self.source is not None and collector is not None:
                    read_proof = self.source.bind(collector, start)
            if matched:
                result = marshal.loads(receipt.result)
                try:
                    if start != receipt.start:
                        result = _shift_role(
                            result, start - receipt.start, old_start=receipt.start, old_end=receipt.end,
                        )
                except UnboundRoleCoordinates:
                    self.bank.counts["unbound_coordinate_misses"] += 1
                else:
                    encoded = receipt.result if start == receipt.start else marshal.dumps(result, 4)
                    self.local[local_key] = (encoded, read_proof)
                    if self.source is not None:
                        self.source.include_matched_proof(read_proof, start)
                    self.bank.counts["cross_context_hits"] += 1
                    if same_reads:
                        self.bank.counts["same_bsp_read_proof_hits"] += 1
                    elif receipt.validations:
                        self.bank.counts["replayed_validator_hits"] += 1
                    if start != receipt.start:
                        self.bank.counts["rebased_role_proofs"] += 1
                    return result
            else:
                self.bank.counts["changed_bsp_misses"] += 1

        validations: list[tuple[bytes, tuple[str, ...]]] = []

        def recording_validator(centers):
            assert validate is not None
            encoded = marshal.dumps(centers, 4)
            issues = validate(centers)
            validations.append((encoded, tuple(issues)))
            return issues

        capture = self.source.capture() if self.source is not None else nullcontext(None)
        with capture as collector:
            result = parse(recording_validator if validate is not None else None)
        read_proof = (
            self.source.bind(collector, start) if self.source is not None and collector is not None else None
        )
        encoded_result = marshal.dumps(result, 4)
        self.local[local_key] = (encoded_result, read_proof)
        self.bank.add(key, RoleReceipt(start, end, encoded_result, tuple(validations), read_proof))
        self.bank.counts["role_solves"] += 1
        if not outside:
            self.bank.counts["inside_edit_solves"] += 1
        return result
