"""Reuse right-closed L1 completion evidence on a proved unchanged suffix."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
import marshal

from .l1_window_dependencies import active_l1_role_bank


_ENABLED: ContextVar[bool] = ContextVar("l1_completion_suffix_enabled", default=False)
_SOURCE_LABEL_FIELDS = frozenset({"idx", "name", "source_final_unit_id"})
# These fields are produced by the upper-level source binding rather than by
# the completion decision itself.  They are eligible for a separate, strictly
# scoped rebaseline match only; current rows are still bound and audited by the
# caller.  Keep this list in lockstep with ``upper_source_replay``.
_SOURCE_ANNOTATIONS = frozenset({
    "segment_count",
    "source_level_local_indices",
    "source_final_unit_label",
    "confirmation_metadata",
    "source_walk_right_boundary_pending_range",
})
_GLOBAL_LISTS = frozenset({
    "candidate_range", "completed_candidate_range", "confirmation_root_range",
    "inner_candidate_range", "qualified_candidate_range", "range",
    "reverse_structure_range", "strict_successor_range", "third_bsp_role_frontier_range",
    "prefix3_range", "segment_indices", "source_segment_indices", "center_member_indices",
    "comparison_seg_indices", "excluded_prefix_seg_indices", "extreme_seg_indices",
    "selected_center_member_indices", "prefix_range", "reverse_range",
})
_POSITION_FIELDS = frozenset({
    "start_offset", "end_offset", "required_end_offset", "inner_start_offset", "inner_end_offset",
})
_POSITION_LISTS = frozenset({"left_member_offsets", "right_member_offsets"})
_ROLE_CANDIDATE_ORDINALS = frozenset({
    "alternative_ddgg_candidate_indices",
    "retained_cross_interpretation_ddgg_candidate_indices",
})
_MAX_SEEDS = 4
_MAX_BYTES = 48 * 1024 * 1024
Edge = tuple[int, int]


@contextmanager
def use_l1_completion_suffix() -> Iterator[None]:
    token = _ENABLED.set(True)
    try:
        yield
    finally:
        _ENABLED.reset(token)


def l1_completion_suffix_active(size: int) -> bool:
    bank = active_l1_role_bank()
    return _ENABLED.get() and bank is not None and size >= bank.min_domain_rows


class _UnboundCoordinate(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class _Coordinates:
    old_start: int
    old_size: int
    first_idx: int
    last_physical_idx: int
    offset_delta: int
    index_delta: int

    def _shift_index(self, number: Any, key: str) -> int:
        if type(number) is not int or not self.first_idx + self.old_start <= number <= self.last_physical_idx:
            raise _UnboundCoordinate(key)
        return number + self.index_delta

    def _shift_offset(self, number: Any, key: str) -> int:
        if type(number) is not int or not self.old_start <= number < self.old_size:
            raise _UnboundCoordinate(key)
        return number + self.offset_delta

    def shift(self, value: Any, key: str = "") -> Any:
        if key in _ROLE_CANDIDATE_ORDINALS:
            # These indices enumerate candidate roles inside the same parse.
            if type(value) is not list or any(type(number) is not int or number < 0 for number in value):
                raise _UnboundCoordinate(key)
            return value
        if key in _GLOBAL_LISTS or key.endswith("_global_indices"):
            if type(value) not in (tuple, list):
                raise _UnboundCoordinate(key)
            return type(value)(self._shift_index(number, key) for number in value)
        if key == "initial_segment_idx" or key.endswith(("_global_idx", "_seg_idx")):
            return None if value is None else self._shift_index(value, key)
        if key in _POSITION_FIELDS:
            return self._shift_offset(value, key)
        if key in _POSITION_LISTS:
            if type(value) not in (tuple, list):
                raise _UnboundCoordinate(key)
            return type(value)(self._shift_offset(number, key) for number in value)
        if key in {"first_segment_spans_full_range", "last_segment_spans_full_range"} and type(value) is bool:
            return value
        if key == "relative_offset" or key.endswith("_relative_offset"):
            if value is not None and type(value) is not int:
                raise _UnboundCoordinate(key)
            return value
        if key == "relative_offsets" or key.endswith("_relative_offsets"):
            if type(value) not in (list, tuple) or any(type(number) is not int for number in value):
                raise _UnboundCoordinate(key)
            return value
        if (
            (key in {"idx", "indices", "offset", "position"}
             or key.endswith(("_idx", "_indices", "_offset", "_offsets", "_position", "_range", "_ranges")))
            and key != "source_root_l0_segment_indices"
        ):
            raise _UnboundCoordinate(key)
        if type(value) is dict:
            return {name: self.shift(item, name) for name, item in value.items()}
        if type(value) in (list, tuple):
            return type(value)(self.shift(item) for item in value)
        return value


@dataclass(slots=True)
class CompletionProofs:
    references: dict[Edge, dict[str, Any]] = field(default_factory=dict)
    v47_boundaries: dict[Edge, dict[str, Any]] = field(default_factory=dict)
    immediate: dict[Edge, dict[str, Any]] = field(default_factory=dict)
    rooted: dict[Edge, dict[str, Any]] = field(default_factory=dict)
    legacy_strict: dict[Edge, dict[str, Any]] = field(default_factory=dict)
    successors: dict[Edge, dict[str, Any]] = field(default_factory=dict)
    before_terminal: dict[Edge, tuple[tuple[int, dict[str, Any]], ...]] = field(default_factory=dict)

    def maps(self) -> tuple[dict, ...]:
        return (
            self.references, self.v47_boundaries, self.immediate, self.rooted,
            self.legacy_strict, self.successors, self.before_terminal,
        )


@dataclass(frozen=True, slots=True)
class _Seed:
    first_idx: int
    mode: tuple[Any, ...]
    rows: tuple[bytes, ...]
    physical_tail: tuple[bytes, ...]
    inputs: tuple[bytes, ...]
    records: tuple[bytes, ...]
    annotation_rows: tuple[bytes, ...] | None = None

    @property
    def size(self) -> int:
        return sum(map(
            len,
            (
                *self.rows,
                *(self.annotation_rows or ()),
                *self.physical_tail,
                *self.inputs,
                *self.records,
            ),
        ))


def _row_facts(row: Mapping[str, Any]) -> bytes:
    # The completion builders use actual source geometry and lifecycle. These
    # three labels are rebound by the current source/entry, never by a proof.
    return marshal.dumps(
        tuple((key, value) for key, value in row.items() if key not in _SOURCE_LABEL_FIELDS), 2,
    )


def _annotation_match_facts(row: Mapping[str, Any]) -> bytes:
    """Serialize only completion facts, omitting the verified source labels."""
    return marshal.dumps(
        tuple(
            (key, value)
            for key, value in row.items()
            if key not in _SOURCE_LABEL_FIELDS and key not in _SOURCE_ANNOTATIONS
        ),
        2,
    )


def _verified_rebaseline_scope_revision() -> str | None:
    """Return the active verified rule-change scope, or disable the extension."""
    try:
        from .v26_tail_scope import tail_scope_memo_binding

        cold, rebaseline, plan = tail_scope_memo_binding()
    except (ImportError, KeyError, TypeError, ValueError):
        return None
    if (
        cold
        or not rebaseline
        or not isinstance(plan, Mapping)
        or plan.get("rule_change_rebaseline") is not True
        or plan.get("schema_version") != "rule_change_full_history_rebaseline_v1"
        or not isinstance(plan.get("scope_revision"), str)
        or not str(plan["scope_revision"]).startswith("sha256:")
    ):
        return None
    return str(plan["scope_revision"])


def _verified_annotation_seed_store(bank: Any) -> list[_Seed] | None:
    """Keep annotation-only receipts separate from the ordinary suffix bank."""
    name = "_verified_annotation_completion_suffix_seeds"
    try:
        seeds = getattr(bank, name, None)
        if seeds is None:
            seeds = []
            setattr(bank, name, seeds)
        return seeds
    except (AttributeError, TypeError):
        return None


def _candidate_facts(candidate: Mapping[str, Any], start: int, first_idx: int) -> tuple[Any, ...]:
    """Bind the candidate fields read by nonterminal V27–V47."""
    if candidate["start_offset"] != start:
        raise ValueError("completion graph start does not match its candidate")
    anchor = first_idx + start
    width = candidate["end_offset"] - start + 1
    indices = candidate.get("segment_indices")
    # The V34 endpoint exception checks hard structure using this exact list.
    if (
        type(indices) not in (list, tuple) or len(indices) != width
        or any(type(value) is not int or value != anchor + offset for offset, value in enumerate(indices))
    ):
        raise ValueError("completion candidate source interval is not contiguous")
    events = []
    for event in candidate.get("third_bsp_events") or ():
        positions = tuple(
            event.get(key) for key in (
                "cut_extreme_global_idx", "leave_global_idx", "confirm_global_idx",
            )
        )
        if any(value is not None and (type(value) is not int or value <= 0) for value in positions):
            raise ValueError("completion input has a nonphysical event coordinate")
        events.append((
            event.get("requires_split"), event.get("relation_to_walk"),
            event.get("walk_direction"), event.get("direction"),
            *(None if value is None else value - anchor for value in positions),
        ))
    return (
        width, candidate.get("direction"),
        candidate.get("segment_count"), candidate.get("qualified_by_strict_successor"),
        tuple(events),
    )


class CompletionSuffixScan:
    def __init__(
        self, bank, mode, first_idx, rows, physical_tail, inputs, *,
        annotation_rows: Sequence[bytes] | None = None,
        annotation_scope_revision: str | None = None,
    ) -> None:
        self.bank = bank
        self.annotation_scope_revision = annotation_scope_revision
        self.annotation_reuse_enabled = bool(
            annotation_scope_revision and annotation_rows is not None
        )
        self.mode = (
            (*mode, ("source_annotation_rebaseline", annotation_scope_revision))
            if self.annotation_reuse_enabled else mode
        )
        self.first_idx = first_idx
        self.rows = rows
        self.annotation_rows = tuple(annotation_rows) if annotation_rows is not None else rows
        self.physical_tail = physical_tail
        self.inputs = inputs
        self.reused_records: dict[int, bytes] = {}
        self.reuse_entire_seed = False
        self.proofs = CompletionProofs()
        self.seed_store = (
            _verified_annotation_seed_store(bank)
            if self.annotation_reuse_enabled else bank.completion_suffix_seeds
        )
        if self.annotation_reuse_enabled and self.seed_store is None:
            self.annotation_reuse_enabled = False
            self.annotation_scope_revision = None
            self.mode = mode
            self.annotation_rows = rows
            self.seed_store = bank.completion_suffix_seeds
        best = []
        best_shifted = False
        for seed in self.seed_store:
            expected_mode = self.mode if self.annotation_reuse_enabled else mode
            if seed.mode != expected_mode or seed.physical_tail != physical_tail:
                continue
            seed_match_rows = (
                seed.annotation_rows
                if self.annotation_reuse_enabled else seed.rows
            )
            if seed_match_rows is None or len(seed_match_rows) != len(seed.rows):
                continue
            delta = len(rows) - len(seed.rows)
            index_delta = first_idx - seed.first_idx + delta
            shifted = bool(delta or index_delta)
            matched = []
            for current in range(len(rows) - 1, max(0, delta) - 1, -1):
                prior = current - delta
                current_match_row = self.annotation_rows[current]
                if (
                    seed_match_rows[prior] != current_match_row
                    or seed.inputs[prior] != inputs[current]
                ):
                    break
                coordinates = _Coordinates(
                    prior, len(seed.rows), seed.first_idx,
                    seed.first_idx + len(seed.rows) + len(seed.physical_tail) - 1,
                    delta, index_delta,
                )
                try:
                    record = marshal.loads(seed.records[prior])
                    if shifted:
                        record = tuple(
                            {end + delta: coordinates.shift(witness) for end, witness in stage.items()}
                            for stage in record
                        )
                except _UnboundCoordinate as exc:
                    bank.counts["completion_coordinate_fallbacks"] += 1
                    bank.counts["completion_coordinate_field." + str(exc)] += 1
                    # The whole input suffix is still proved. Recompute this
                    # start; an earlier receipt remains independently valid.
                    continue
                except (EOFError, TypeError, ValueError):
                    bank.counts["completion_coordinate_fallbacks"] += 1
                    continue
                matched.append((current, record, seed.records[prior]))
            if len(matched) > len(best):
                best, best_shifted = matched, shifted
            if len(best) == len(rows):
                break

        if not best:
            bank.counts["completion_nonterminal_full_builds"] += 1
            if self.annotation_reuse_enabled:
                bank.counts["completion_annotation_full_builds"] += 1
            return
        bank.counts["completion_nonterminal_reuse_calls"] += 1
        bank.counts["completion_starts_reused"] += len(best)
        if self.annotation_reuse_enabled:
            bank.counts["completion_annotation_reuse_calls"] += 1
            bank.counts["completion_annotation_starts_reused"] += len(best)
        if best_shifted:
            bank.counts["completion_starts_rebound"] += len(best)
        self.reuse_entire_seed = not best_shifted and len(best) == len(rows)
        self.reused_records = {
            start: marshal.dumps(record, 4) if best_shifted else previous
            for start, record, previous in reversed(best)
        }
        for start, record, _ in reversed(best):
            for stage, values in zip(self.proofs.maps(), record, strict=True):
                stage.update({(start, end): witness for end, witness in values.items()})

    def reuses(self, start: int) -> bool:
        return start in self.reused_records

    def finish(self) -> None:
        if self.reuse_entire_seed:
            return
        maps = self.proofs.maps()
        stages_by_start = {
            start: [{} for _ in maps]
            for start in range(len(self.rows)) if not self.reuses(start)
        }
        for index, stage in enumerate(maps):
            for (start, end), witness in stage.items():
                if start in stages_by_start:
                    stages_by_start[start][index][end] = witness
        records = tuple(
            self.reused_records[start] if self.reuses(start)
            else marshal.dumps(tuple(stages_by_start[start]), 4)
            for start in range(len(self.rows))
        )
        seed = _Seed(
            self.first_idx,
            self.mode,
            self.rows,
            self.physical_tail,
            self.inputs,
            records,
            self.annotation_rows if self.annotation_reuse_enabled else None,
        )
        seeds = self.seed_store
        if seeds is None:
            return
        if seed.size > _MAX_BYTES:
            return
        seeds.insert(0, seed)
        while len(seeds) > _MAX_SEEDS or sum(item.size for item in seeds) > _MAX_BYTES:
            seeds.pop()


def open_l1_completion_scan(
    domain: Sequence[Mapping[str, Any]],
    qualified: Mapping[int, Sequence[Mapping[str, Any]]],
    strict: Mapping[int, Sequence[Mapping[str, Any]]],
    delayed: frozenset[Edge],
    *,
    third_bsp_context: Any,
    segment_by_idx: Mapping[int, Mapping[str, Any]] | None,
    mode: tuple[Any, ...],
) -> CompletionSuffixScan | None:
    bank = active_l1_role_bank()
    if not _ENABLED.get() or bank is None or len(domain) < bank.min_domain_rows or segment_by_idx is None:
        return None
    if third_bsp_context is None or third_bsp_context._bsp_reads is None:
        return None
    context = third_bsp_context.rows
    first_idx = domain[0].get("idx")
    if type(first_idx) is not int or first_idx <= 0:
        return None
    start = first_idx - context[0]["idx"]
    if not 0 <= start <= len(context) - len(domain):
        return None
    try:
        physical_facts = getattr(third_bsp_context, "_completion_physical_facts", None)
        if physical_facts is None:
            physical_facts = tuple(_row_facts(row) for row in context)
            third_bsp_context._completion_physical_facts = physical_facts
        physical = physical_facts[start:]
        for position, row in enumerate(domain):
            idx = first_idx + position
            indexed = segment_by_idx.get(idx)
            if (
                row.get("idx") != idx or context[start + position]["idx"] != idx
                or indexed is None or indexed.get("idx") != idx
                or _row_facts(row) != physical[position]
                or (indexed is not row and _row_facts(indexed) != physical[position])
            ):
                return None
        delayed_by_start = defaultdict(list)
        for left, end in sorted(delayed):
            delayed_by_start[left].append(end - left)
        inputs = tuple(
            marshal.dumps((
                tuple(_candidate_facts(item, pos, first_idx) for item in qualified.get(pos, ())),
                tuple(_candidate_facts(item, pos, first_idx) for item in strict.get(pos, ())),
                tuple(delayed_by_start.get(pos, ())),
            ), 2)
            for pos in range(len(domain))
        )
    except (KeyError, TypeError, ValueError):
        return None
    projected_from = domain[0].get("source_level")
    annotation_scope_revision = (
        _verified_rebaseline_scope_revision()
        if projected_from in {"L1", "L2"} and all(row.get("source_level") == projected_from for row in domain)
        else None
    )
    annotation_rows = (
        tuple(_annotation_match_facts(row) for row in domain)
        if annotation_scope_revision is not None else None
    )
    return CompletionSuffixScan(
        bank, (*mode, third_bsp_context.protect_origin_prefix), first_idx,
        physical[:len(domain)], physical[len(domain):], inputs,
        annotation_rows=annotation_rows,
        annotation_scope_revision=annotation_scope_revision,
    )
