"""Source and stage checkpoints for independently verified candidate updates."""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import marshal
from typing import Any

from .deferred_completion_selection import (
    active_completion_selection_prefix,
    completion_frontier_capture_active,
)
from .l1_completion_suffix import _Coordinates
from .l1_window_dependencies import active_l1_edit_roots, active_l1_role_bank
from .v26_tail_scope import tail_scope_memo_binding


@dataclass(frozen=True, slots=True)
class _Seed:
    bank: Any
    first_idx: int
    size: int
    source: tuple[int, ...]
    facts: tuple[tuple[Any, ...], ...]
    decisions: tuple[bytes, ...]
    endpoint_admissions: tuple[tuple[int, ...], ...]


@dataclass(slots=True)
class _Run:
    native: dict[tuple[str, str, str], _Seed] = field(default_factory=dict)
    native_sources: dict[tuple[str, str, str], tuple[int, tuple[bytes, ...]]] = field(default_factory=dict)
    native_completion: dict[tuple[str, str, str], dict[tuple[Any, ...], Any]] = field(default_factory=dict)
    counts: Counter[str] = field(default_factory=Counter)

    def snapshot(self) -> dict[str, Any]:
        return {
            "native_qualification_seeds": len(self.native),
            "native_qualification_levels": sorted({key[0] for key in self.native}),
            **self.counts,
        }


_RUN: ContextVar[_Run | None] = ContextVar("seeded_candidate_rebuild", default=None)


@contextmanager
def use_seeded_candidate_rebuild() -> Iterator[_Run]:
    run = _Run()
    token = _RUN.set(run)
    try:
        yield run
    finally:
        _RUN.reset(token)
        run.native.clear()
        run.native_sources.clear()
        run.native_completion.clear()


@dataclass(slots=True)
class _Pass:
    run: _Run
    key: tuple[str, str, str]
    candidate: bool
    seed: _Seed | None = None
    source_seed: tuple[int, tuple[bytes, ...]] | None = None
    completion_receipts: dict[tuple[Any, ...], Any] = field(default_factory=dict)

    def accept_native(self) -> None:
        if self.seed is not None and not self.candidate:
            if self.key not in self.run.native:
                self.run.native[self.key] = self.seed
                if self.source_seed is not None:
                    self.run.native_sources[self.key] = self.source_seed
                if self.completion_receipts:
                    self.run.native_completion[self.key] = self.completion_receipts


_PASS: ContextVar[_Pass | None] = ContextVar("seeded_qualification_pass", default=None)
_CANDIDATE_SCOPE: ContextVar[bool] = ContextVar("seeded_candidate_scope", default=False)


def causal_completion_receipts(bank, size: int):
    current = _PASS.get()
    if current is None or current.key[0] != "L3" or not 0 < size <= 64:
        return None
    if not current.candidate:
        return current.completion_receipts, True, current.run.counts
    native = current.run.native.get(current.key)
    receipts = current.run.native_completion.get(current.key)
    if native is None or native.bank is not bank or not receipts:
        return None
    return receipts, False, current.run.counts


@contextmanager
def use_projected_candidate_scope() -> Iterator[None]:
    token = _CANDIDATE_SCOPE.set(True)
    try:
        yield
    finally:
        _CANDIDATE_SCOPE.reset(token)


class ResumeUnavailable(Exception):
    """The incremental path could not bind a required stage checkpoint."""


_REQUIRED_STAGES = (
    "source_rows_reused", "raw_graphs_resumed", "qualification_graphs_resumed",
    "completion_graphs_resumed", "v24_solves_resumed", "v26_solves_resumed", "v52_solves_resumed",
)
_RESUME: ContextVar[Counter[str] | None] = ContextVar("verified_level_resume", default=None)
_RAW_TARGET: ContextVar[Sequence[Mapping[str, Any]] | None] = ContextVar("verified_level_raw_target", default=None)


def _projected_facts(source: Sequence[Mapping[str, Any]]) -> tuple[int, tuple[bytes, ...]] | None:
    if not source:
        return None
    first = source[0].get("idx")
    if type(first) is not int:
        return None
    facts = []
    for index, row in enumerate(source, first):
        prices = tuple(row.get(name) for name in ("p1", "p2", "low", "high"))
        roots = row.get("source_root_l0_segment_indices")
        direction = row.get("direction")
        if (
            type(row) is not dict or type(row.get("idx")) is not int or row["idx"] != index
            or any(type(price) is not float for price in prices)
            or direction not in ("up", "down") or row.get("dir") != direction.upper()
            or row.get("is_sure") is not True
            or type(roots) is not list or not roots or any(type(root) is not int for root in roots)
            or type(row.get("t1")) is not str or type(row.get("t2")) is not str
        ):
            return None
        facts.append(marshal.dumps((prices, direction, row["t1"], row["t2"], roots), 2))
    return first, tuple(facts)


def capture_native_source(source, normalized) -> None:
    current = _PASS.get()
    if current is None or current.candidate or current.key in current.run.native:
        return
    raw = _projected_facts(source)
    if raw is not None and raw == _projected_facts(normalized):
        current.source_seed = raw


def prepare_resumed_source(source, normalize):
    """Keep the current annotations and normalize the physical edit once."""
    current = _PASS.get()
    if current is None or not current.candidate:
        return None
    native = current.run.native.get(current.key)
    old = current.run.native_sources.get(current.key)
    if native is None or old is None or native.bank is not active_l1_role_bank():
        return None
    new = _projected_facts(source)
    if new is None or old[0] != new[0]:
        return None
    old_facts, new_facts = old[1], new[1]
    limit = min(len(old_facts), len(new_facts))
    left = 0
    while left < limit and old_facts[left] == new_facts[left]:
        left += 1
    tail = 0
    while tail < limit - left and old_facts[-tail - 1] == new_facts[-tail - 1]:
        tail += 1
    if not (left or tail):
        return None
    right = len(source) - tail
    rows = [dict(row) for row in source[:left]]
    rows.extend(normalize(source[left:right]))
    rows.extend(dict(row) for row in source[right:])
    return rows, left, right


@contextmanager
def use_incremental_level(source_rows_reused: int) -> Iterator[None]:
    current = _PASS.get()
    if current is None or not current.candidate or _RESUME.get() is not None:
        raise RuntimeError("incremental level has no current candidate scope")
    label = f"incremental_{current.key[0].lower()}_"
    counts = Counter(source_rows_reused=source_rows_reused)
    token = _RESUME.set(counts)
    try:
        yield
        for stage in _REQUIRED_STAGES:
            if not counts[stage]:
                raise ResumeUnavailable(stage)
    except ResumeUnavailable as error:
        current.run.counts[label + "rejected"] += 1
        current.run.counts[label + f"rejected.{error}"] += 1
        raise
    else:
        current.run.counts[label + "passes"] += 1
        current.run.counts.update({label + key: value for key, value in counts.items()})
    finally:
        _RESUME.reset(token)


def require_checkpoint(stage: str, reusable: bool) -> None:
    counts = _RESUME.get()
    if counts is not None:
        if not reusable:
            raise ResumeUnavailable(stage)
        counts[stage] += 1


def verify_resume_stages() -> None:
    counts = _RESUME.get()
    if counts is not None:
        for stage in _REQUIRED_STAGES:
            if not counts[stage]:
                raise ResumeUnavailable(stage)


def incremental_raw_target(rows) -> bool:
    return _RAW_TARGET.get() is rows


@contextmanager
def require_raw_checkpoint(rows) -> Iterator[None]:
    if _RESUME.get() is None:
        yield
        return
    token = _RAW_TARGET.set(rows)
    try:
        yield
    finally:
        _RAW_TARGET.reset(token)


@contextmanager
def use_seeded_level_pass(*, level: str, symbol: str, fixed_head: bool) -> Iterator[_Pass | None]:
    run = _RUN.get()
    cold, rebaseline, plan = tail_scope_memo_binding() if run is not None else (False, False, None)
    current = None
    if (
        run is not None and level in {"L1", "L2", "L3"} and not fixed_head and not cold
        and rebaseline and plan is not None and plan.get("rule_change_rebaseline") is True
        and completion_frontier_capture_active(level)
        and active_completion_selection_prefix(level) is None
    ):
        key = (level, symbol, plan["scope_revision"])
        current = _Pass(run, key, _CANDIDATE_SCOPE.get() or bool(active_l1_edit_roots()))
    if current is None and _PASS.get() is None:
        yield None
        return
    token = _PASS.set(current)
    try:
        yield current
    finally:
        _PASS.reset(token)


@dataclass(slots=True)
class QualificationSuffix:
    current: _Pass
    bank: Any
    first_idx: int
    source: tuple[int, ...]
    facts: tuple[tuple[Any, ...], ...]
    cut: int
    natural: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    natural_rejections: list[dict[str, Any]] = field(default_factory=list)
    accepted: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    qualifications: dict[tuple[int, int], dict[str, Any]] = field(default_factory=dict)
    rooted: dict[tuple[int, int], dict[str, Any]] = field(default_factory=dict)
    endpoint_admissions: dict[int, tuple[int, ...]] = field(default_factory=dict)
    prefix: _QualificationPrefix | None = None

    def capture(self, natural, natural_rejections, accepted, rejected, qualifications, rooted) -> None:
        if self.current.candidate or self.current.seed is not None:
            return
        by_start = (defaultdict(list), defaultdict(list), defaultdict(dict), defaultdict(dict))
        for table, rejections in zip(by_start[:2], (natural_rejections, rejected), strict=True):
            for witness in rejections:
                table[witness["range"][0] - self.first_idx].append(witness)
        for table, edges in zip(by_start[2:], (qualifications, rooted), strict=True):
            for (start, end), witness in edges.items():
                table[start][end] = witness
        records = tuple(
            marshal.dumps((
                tuple(candidate["end_offset"] for candidate in natural.get(start, ())),
                by_start[0][start],
                tuple(candidate["end_offset"] for candidate in accepted.get(start, ())),
                by_start[1][start],
                by_start[2][start], by_start[3][start],
            ), 4)
            for start in range(len(self.facts))
        )
        self.current.seed = _Seed(
            self.bank, self.first_idx, len(self.facts), self.source, self.facts, records,
            tuple(self.endpoint_admissions.get(start, ()) for start in range(len(self.facts))),
        )
        self.current.run.counts["qualification_native_starts_captured"] += len(self.facts)


def _input_facts(start: int, first_idx: int, size: int, options: Sequence[Mapping[str, Any]]) -> tuple[Any, ...]:
    # V28 and V32 reconstruct the endpoint and source witnesses from the
    # current rows. The only additional candidate inputs are the end order,
    # direction, length tie break and reported endpoint channel of A/B.
    facts = []
    ends = set()
    for candidate in options:
        end = candidate["end_offset"]
        if type(end) is not int or candidate["start_offset"] != start or not start <= end < size or end in ends:
            raise ValueError("unbound qualification edge")
        indices = candidate.get("segment_indices")
        if (
            type(indices) not in (list, tuple) or len(indices) != end - start + 1
            or any(type(idx) is not int or idx != first_idx + start + i for i, idx in enumerate(indices))
        ):
            raise ValueError("unbound qualification candidate source")
        ends.add(end)
        facts.append((end - start, candidate["direction"], candidate.get("segment_count"),
                      candidate.get("partition_endpoint_status")))
    return tuple(facts)


class _QualificationPrefix:
    """A proved source prefix with independently matched successor decisions."""

    def __init__(self, old: _Seed, limit: int, structural) -> None:
        self.old = old
        self.limit = limit
        self.structural = structural
        self.decisions = tuple(marshal.loads(record) for record in old.decisions)
        self.natural_hits = 0
        self.v30_hits = 0

    def natural_subset(self, plan: QualificationSuffix, eligible):
        limit = self.limit
        # The natural reverse-origin decision for an edge uses only shorter
        # eligible edges contained in its interval. Compare that entire
        # induced graph, including the endpoint status in its witnesses.
        for start in range(limit):
            old_ends = tuple(end for end in self.old.endpoint_admissions[start] if end < limit)
            new_ends = tuple(end for end in plan.endpoint_admissions.get(start, ()) if end < limit)
            if old_ends != new_ends:
                return eligible, {}, ()
            old_facts = tuple(f for f in self.old.facts[start] if start + f[0] in old_ends)
            new_facts = tuple(f for f in plan.facts[start] if start + f[0] in new_ends)
            if old_facts != new_facts:
                return eligible, {}, ()

        dirty, accepted = {}, {}
        rejected = []
        for start, options in eligible.items():
            if start >= limit:
                dirty[start] = options
                continue
            by_end = {candidate["end_offset"]: candidate for candidate in options}
            natural, failures, *_ = self.decisions[start]
            known = [dict(by_end[end]) for end in natural if end < limit]
            if known:
                accepted[start] = known
            failed = [proof for proof in failures if proof["range"][1] < plan.first_idx + limit]
            rejected.extend(failed)
            self.natural_hits += len(known) + len(failed)
            dirty[start] = [candidate for candidate in options if candidate["end_offset"] >= limit]
        return dirty, accepted, rejected

    def v30_start(self, plan, start, natural, accepted, rooted):
        facts = plan.facts[start]
        if not facts or facts != self.old.facts[start]:
            return None
        successors = {start + width + 1 for width, *_ in facts}
        if max(successors) > self.limit or plan.endpoint_admissions.get(start, ()) != self.old.endpoint_admissions[start]:
            return None

        # Reverse-origin checks read shorter alternatives at this start and
        # at later starts inside the candidate. Rooted witnesses additionally
        # read the immediately adjacent successor's full decision state.
        for child in range(start + 1, max(successors) + 1):
            old_natural, _, old_ends, _, _, old_rooted = self.decisions[child]
            new = accepted.get(child, ())
            new_ends = tuple(candidate["end_offset"] for candidate in new)
            if old_ends != new_ends:
                return None
            old_facts = tuple(f for f in self.old.facts[child] if child + f[0] in old_ends)
            new_facts = tuple(f for f in plan.facts[child] if child + f[0] in new_ends)
            if old_facts != new_facts:
                return None
            if child in successors and (
                any(end >= self.limit for end in new_ends)
                or old_natural != tuple(candidate["end_offset"] for candidate in natural.get(child, ()))
                or any(old_rooted.get(end + 1) != rooted.get((child, end + 1)) for end in new_ends)
            ):
                return None

        _, _, admitted, rejected, qualification, completion = self.decisions[start]
        options = {candidate["end_offset"]: candidate for candidate in self.structural.get(start, ())}
        restored = [dict(options[end]) for end in admitted]
        for candidate in restored:
            witness = qualification.get(candidate["end_offset"] + 1)
            if witness is not None:
                candidate.update(
                    qualified_by_strict_successor=True, terminal_endpoint_qualified=False,
                    three_seg_strict_successor_qualification_witness=dict(witness),
                )
        self.v30_hits += 1
        return restored, rejected, qualification, completion


def open_qualification_suffix(domain, structural, *, context, by_idx) -> QualificationSuffix | None:
    current = _PASS.get()
    if current is None or not domain:
        return None
    bank = active_l1_role_bank()
    index = context._bsp_reads
    if bank is None or index is None:
        return None
    first_idx = domain[0]["idx"]
    start = first_idx - index.first_idx
    size = len(domain)
    if (
        start < 0 or start + size > len(index.tokens)
        or any(row != context.rows[start + i] or by_idx.get(first_idx + i) is not row
               for i, row in enumerate(domain))
    ):
        return None
    try:
        facts = tuple(_input_facts(pos, first_idx, size, structural.get(pos, ())) for pos in range(size))
    except (KeyError, TypeError, ValueError):
        return None
    source = index.tokens[start:]
    plan = QualificationSuffix(current, bank, first_idx, source, facts, size)
    if not current.candidate:
        return plan
    old = current.run.native.get(current.key)
    if old is None or old.bank is not bank or old.source[old.size:] != source[size:]:
        return None
    delta = size - old.size
    idx_delta = first_idx - old.first_idx + delta
    for pos in range(size - 1, max(0, delta) - 1, -1):
        prior = pos - delta
        if old.source[prior] != source[pos] or old.facts[prior] != facts[pos]:
            break
        natural, natural_rejected, accepted, rejected, qualifications, rooted = marshal.loads(old.decisions[prior])
        coordinates = _Coordinates(prior, old.size, old.first_idx, old.first_idx + len(old.source) - 1, delta, idx_delta)
        if idx_delta:
            try:
                natural_rejected = coordinates.shift(natural_rejected)
                rejected = coordinates.shift(rejected)
                qualifications = {end: coordinates.shift(witness) for end, witness in qualifications.items()}
                rooted = {end: coordinates.shift(witness) for end, witness in rooted.items()}
            except ValueError:
                break
        options = {candidate["end_offset"]: candidate for candidate in structural.get(pos, ())}
        for previous, target in ((natural, plan.natural), (accepted, plan.accepted)):
            if previous:
                target[pos] = [dict(options[end + delta]) for end in previous]
        for end, witness in qualifications.items():
            plan.qualifications[(pos, end + delta)] = witness
        for candidate in plan.accepted.get(pos, ()):
            witness = plan.qualifications.get((pos, candidate["end_offset"] + 1))
            if witness is not None:
                candidate.update(
                    qualified_by_strict_successor=True, terminal_endpoint_qualified=False,
                    three_seg_strict_successor_qualification_witness=dict(witness),
                )
        plan.rooted.update({(pos, end + delta): witness for end, witness in rooted.items()})
        plan.natural_rejections.extend(natural_rejected)
        plan.rejected.extend(rejected)
        plan.cut = pos
    if plan.cut == size:
        if current.key[0] == "L3" and old.first_idx == first_idx and old.size == size <= 64:
            stable = 0
            while stable < size and old.source[stable] == source[stable]:
                stable += 1
            if 3 <= stable < size:
                plan.prefix = _QualificationPrefix(old, stable, structural)
                return plan
        return None
    current.run.counts["qualification_candidate_updates"] += 1
    current.run.counts["qualification_candidate_starts_reused"] += size - plan.cut
    current.run.counts["qualification_candidate_starts_rebuilt"] += plan.cut
    return plan
