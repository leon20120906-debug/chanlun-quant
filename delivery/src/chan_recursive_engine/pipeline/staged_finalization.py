"""Finalize each source level before starting the next native classifier.

Each level is classified once, exhausts its own candidate proposals, and is
committed before the next level's full classifier is allowed to start.  A
candidate can ask ``UpperEvidence`` for a bounded proof about dependent upper
evidence, but cannot start an upper-level full classification.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from math import isfinite
from time import perf_counter
from typing import Any

from ..diagnostics.endpoint_quality import diagnose_endpoint_quality
from .joint_endpoint_selection import _final_gate
from .l1_window_dependencies import use_l1_edit_roots
from .l0_whole_priority import EPSILON
from .local_quality_selection import (
    DEFAULT_BUDGETS,
    _ScopeInputIndex,
    _cone_roots,
    _counts,
    _enumerate_scope,
    _has_endpoint_improvement,
    _locality_gate,
    _quality_scopes,
    _roots,
    _revision,
    _state,
    _materialize,
)
from .postfilter_recursive import classify_postfilter_recursive
from .seeded_candidate_rebuild import use_projected_candidate_scope
from .local_window_rebuild import use_candidate_window
from .search_runtime import runtime_check


def _frontiers_for_levels(result, symbol, levels):
    """Consume bound current products; never replay a full staged level."""
    from .postfilter_recursive import _completed_prefix, _frontier_selected_prefix
    from .staged_dependencies import active_staged_dependencies

    owner = active_staged_dependencies()
    frontiers, evidence = {}, []
    for entry in result.get("levels") or []:
        level = entry["level"]
        if levels is not None and level not in levels:
            continue
        prefix = _completed_prefix(entry)
        if not prefix:
            continue
        binding = (result.get("_quality_frontiers") or {}).get(level) or {}
        frontier = binding.get("frontier")
        if binding.get("status") != "bound" or not frontier or _frontier_selected_prefix(frontier) != prefix:
            if owner is None:
                raise RuntimeError(f"staged_bound_frontier_missing:{level}")
            binding = owner.bind_selected_frontier(owner.current_rows[level], level, entry)
            frontier = binding["frontier"]
        frontiers[level] = dict(frontier)
        evidence.append({"level": level, "source": "staged_bound_current_graph", "classifier_calls": 0})
    return frontiers, evidence


LEVELS = ("L0", "L1", "L2", "L3")
Emit = Callable[[Mapping[str, Any]], None]
_PHASE: ContextVar[dict[str, Any] | None] = ContextVar(
    "staged_finalization_phase", default=None
)


@contextmanager
def staged_phase(
    mode: str,
    level: str,
    *,
    bounded_input_count: int | None = None,
) -> Iterator[None]:
    """Expose native, candidate, and dependency work to execution guards."""
    token = _PHASE.set(
        {
            "mode": str(mode),
            "level": str(level).upper(),
            "bounded_input_count": bounded_input_count,
        }
    )
    try:
        yield
    finally:
        _PHASE.reset(token)


def active_staged_phase() -> dict[str, Any] | None:
    value = _PHASE.get()
    return dict(value) if value is not None else None


@dataclass
class _Budget:
    maximum: int
    maximum_accepted: int
    used: int = 0
    accepted: int = 0

    def take(self) -> bool:
        if self.used >= self.maximum:
            return False
        self.used += 1
        return True


def _emit(emit: Emit | None, event: Mapping[str, Any]) -> None:
    if emit is not None:
        emit(dict(event))


def _prefix_context(result: Mapping[str, Any], number: int) -> dict[str, Any]:
    """Continue from a committed prefix without constructing an upper result."""
    levels = list(result.get("levels") or [])
    if len(levels) != number:
        raise RuntimeError(
            f"staged_prefix_level_count_mismatch:expected={number}:actual={len(levels)}"
        )
    current = [dict(row) for row in levels[-1].get("formal_next_segments") or []]
    return {
        "start_number": number,
        "current": current,
        "levels": levels,
        "native_levels": list(result.get("native_levels") or []),
        "level_reports": list(result.get("level_reports") or []),
        "formal_outputs": list(result.get("formal_outputs") or []),
        "pending_diagnostics": list(result.get("pending_diagnostics") or []),
        "level_inputs": [
            [dict(row) for row in (entry.get("payload") or {}).get("segments") or []]
            for entry in levels
        ],
        "quality_frontiers": dict(result.get("_quality_frontiers") or {}),
        "execution_sink": {},
    }


def _run_full_level(
    physical_l0: Sequence[Mapping[str, Any]],
    incumbent: Mapping[str, Any] | None,
    *,
    symbol: str,
    number: int,
    emit: Emit | None,
) -> dict[str, Any]:
    level = LEVELS[number]
    committed_prefix = deepcopy(list((incumbent or {}).get("levels") or []))
    _emit(emit, {"event": "level_full_start", "level": level})
    with staged_phase("full", level):
        from .staged_dependencies import active_staged_dependencies

        owner = active_staged_dependencies()
        if owner is not None:
            source = physical_l0 if incumbent is None else incumbent["levels"][-1]["formal_next_segments"]
            owner.prepare_current(source, level)
        result = classify_postfilter_recursive(
            physical_l0,
            symbol=symbol,
            max_level=number + 1,
            capture_quality_frontiers=True,
            **(
                {"_suffix_context": _prefix_context(incumbent, number)}
                if incumbent is not None
                else {}
            ),
        )
    if len(result.get("levels") or []) not in {number, number + 1}:
        raise RuntimeError(f"staged_native_level_missing:{level}")
    if list(result.get("levels") or [])[:number] != committed_prefix:
        raise RuntimeError(
            f"staged_upper_classification_mutated_committed_prefix:{level}"
        )
    _emit(
        emit,
        {
            "event": "level_full_end",
            "level": level,
            "input_count": int(result["levels"][number].get("input_segment_count") or 0)
            if len(result["levels"]) > number else 0,
            "formal_projection_count": len(
                result["levels"][number].get("formal_next_segments") or []
            ) if len(result["levels"]) > number else 0,
        },
    )
    return result


def _scope_identity(scope: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        str(scope.get("level") or "").upper(),
        int(scope["focus_start_seg_idx"]),
        int(scope["focus_end_seg_idx"]),
        str(scope.get("window_mode") or ""),
        int(scope.get("predecessor_units") or 0),
        int(scope.get("successor_units") or 0),
    )


def _projected_owner_records(
    entry: Mapping[str, Any], level: str
) -> list[dict[str, Any]]:
    """Find direct-lower owners hidden by a projected row's p1/p2 vertices."""
    records: list[dict[str, Any]] = []
    for row in entry.get("formal_next_segments") or []:
        try:
            direction = str(row.get("direction") or row.get("dir") or "").lower()
            p1 = float(row["p1"])
            p2 = float(row["p2"])
            low = float(row["low"])
            high = float(row["high"])
            owner = [int(value) for value in row["source_level_local_indices"]]
        except (KeyError, TypeError, ValueError):
            continue
        if (
            direction not in {"up", "down"}
            or not owner
            or not all(isfinite(value) for value in (p1, p2, low, high))
        ):
            continue
        if direction == "up":
            hidden_sides = [
                side
                for side, hidden in (
                    ("start", low < p1 - EPSILON),
                    ("end", high > p2 + EPSILON),
                )
                if hidden
            ]
        else:
            hidden_sides = [
                side
                for side, hidden in (
                    ("start", high > p1 + EPSILON),
                    ("end", low < p2 - EPSILON),
                )
                if hidden
            ]
        if not hidden_sides:
            continue
        records.append(
            {
                "execution_level": f"L{int(level[1:]) + 1}",
                "start_seg_idx": int(row.get("idx") or 0),
                "end_seg_idx": int(row.get("idx") or 0),
                "final_unit_id": row.get("source_final_unit_id"),
                "route": "lower_source_trace",
                "source_trace": [
                    {
                        "direct_lower_level": level,
                        "direct_lower_segment_indices": owner,
                    }
                ],
                "projected_owner": {
                    "projected_seg_idx": int(row.get("idx") or 0),
                    "owner_start_seg_idx": owner[0],
                    "owner_end_seg_idx": owner[-1],
                    "hidden_sides": hidden_sides,
                },
            }
        )
    return records


def _candidate_scopes(
    diagnostic: Mapping[str, Any], entry: Mapping[str, Any], level: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Combine native current-level problems with projected-owner previews."""
    native = [
        dict(scope)
        for scope in _quality_scopes(diagnostic)
        if str(scope.get("level") or "").upper() == level
    ]
    projected_records = (
        [] if level == "L3" else _projected_owner_records(entry, level)
    )
    projected = [
        dict(scope)
        for scope in _quality_scopes({"records": projected_records})
        if str(scope.get("level") or "").upper() == level
    ]
    native_ids = {_scope_identity(scope) for scope in native}
    projected_ids = {_scope_identity(scope) for scope in projected}
    combined = [
        dict(scope)
        for scope in _quality_scopes(
            {
                "records": [
                    *(diagnostic.get("records") or []),
                    *projected_records,
                ]
            }
        )
        if str(scope.get("level") or "").upper() == level
    ]
    for scope in combined:
        identity = _scope_identity(scope)
        scope["native_scope"] = identity in native_ids
        scope["projected_owner_scope"] = identity in projected_ids
    discovery = {
        "level": level,
        "projected_owner_count": len(projected_records),
        "projected_owner_scope_count": len(projected),
        "native_scope_count": len(native),
        "combined_scope_count": len(combined),
        "projected_owners": [
            dict(record["projected_owner"]) for record in projected_records
        ],
    }
    return combined, discovery


def _current_level_diagnostics(result: Mapping[str, Any], number: int) -> dict[str, Any]:
    # Only the current level can create a scope at this stage. Its direct
    # predecessor remains available for source identity and confirmation checks.
    return diagnose_endpoint_quality(
        {"symbol": result["symbol"], "levels": result["levels"][max(0, number - 1):number + 1]},
        execution_level=LEVELS[number],
    )


def _finalize_level(
    physical_l0: Sequence[Mapping[str, Any]],
    baseline: Mapping[str, Any],
    original_diagnostic: Mapping[str, Any],
    committed_metrics: Mapping[str, Mapping[str, Any]],
    *,
    symbol: str,
    number: int,
    limits: Mapping[str, Any],
    budget: _Budget,
    upper_evidence: Any,
    emit: Emit | None,
) -> tuple[
    dict[str, Any],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    Mapping[str, Any],
]:
    level = LEVELS[number]
    original = baseline
    original_frontiers, _ = _frontiers_for_levels(original, symbol, {level})
    original_state = _state(
        original, original_frontiers, baseline=True, committed_prefix_metrics=committed_metrics,
    )
    incumbent = original
    incumbent_frontiers = original_frontiers
    incumbent_state = original_state
    attempted: set[tuple[int, tuple[tuple[int, int], ...]]] = set()
    repeated_proposals = 0
    attempts: list[dict[str, Any]] = []
    discoveries: list[dict[str, Any]] = []
    trace_checks: list[dict[str, Any]] = []
    trace_cache: dict[tuple[int, int, int, int], Mapping[str, Any]] = {}

    for iteration in range(budget.maximum_accepted - budget.accepted):
        runtime_check("v54_local_quality_iteration")
        if budget.used >= budget.maximum:
            break
        diagnostic_started = perf_counter()
        diagnostic = (
            original_diagnostic
            if iteration == 0
            else _current_level_diagnostics(incumbent, number)
        )
        entry = list(incumbent.get("levels") or [])[number]
        scopes, discovery = _candidate_scopes(diagnostic, entry, level)
        discoveries.append({"iteration": iteration + 1, **discovery})
        _emit(emit, {
            "event": "candidate_discovery",
            "level": level,
            "iteration": iteration + 1,
            "wall_seconds": round(perf_counter() - diagnostic_started, 6),
        })
        if not scopes:
            break
        frontier = incumbent_frontiers.get(level)
        if frontier is None:
            rebound, _ = _frontiers_for_levels(incumbent, symbol, {level})
            frontier = rebound.get(level)
            incumbent_frontiers.update(rebound)
            incumbent_state = _state(
                incumbent, incumbent_frontiers, baseline=(incumbent is original),
                committed_prefix_metrics=committed_metrics,
            )
        if frontier is None:
            raise RuntimeError(f"staged_frontier_unavailable:{level}")
        metrics = (incumbent_state.metrics.get("levels") or {}).get(level) or {}
        prepared = _ScopeInputIndex(entry, frontier, metrics, level=level)
        accepted = False

        for scope_position, scope in enumerate(scopes, 1):
            runtime_check("v54_local_quality_scope")
            proposals, enumeration = _enumerate_scope(
                entry,
                frontier,
                metrics,
                scope,
                limits,
                prepared=prepared,
            )
            for proposal in proposals:
                runtime_check("v54_local_quality_proposal")
                prefix = tuple(tuple(int(value) for value in edge) for edge in proposal["prefix"])
                identity = (iteration, prefix)
                if identity in attempted:
                    repeated_proposals += 1
                    continue
                needs_trace = bool(
                    scope.get("projected_owner_scope") is True
                    and (
                        scope.get("native_scope") is not True
                        or proposal.get("preview_equal_lower_trace") is True
                    )
                )
                trace: Mapping[str, Any] | None = None
                if needs_trace:
                    first = int(scope["focus_start_seg_idx"])
                    last = int(scope["focus_end_seg_idx"])
                    trace_key = (iteration, number, first, last)
                    cached = trace_key in trace_cache
                    if not cached:
                        with staged_phase("evidence", level):
                            trace_cache[trace_key] = upper_evidence.trace_owner(
                                number, entry, first, last
                            )
                    trace = trace_cache[trace_key]
                    status = str(trace.get("status") or "unresolved")
                    if status not in {"bound", "absent", "unresolved"}:
                        raise RuntimeError(
                            f"staged_trace_owner_invalid_status:{level}:{status}"
                        )
                    trace_check = {
                        "level": level,
                        "iteration": iteration + 1,
                        "owner": [first, last],
                        "state_id": incumbent_state.state_id,
                        "status": status,
                        "cached": cached,
                        "evidence": dict(trace),
                    }
                    trace_checks.append(trace_check)
                    _emit(emit, {"event": "trace_owner_check", **trace_check})
                    if status != "bound":
                        continue
                attempted.add(identity)
                if not budget.take():
                    discoveries[-1]["repeated_proposals_skipped"] = repeated_proposals
                    return incumbent, attempts, discoveries, trace_checks, incumbent_state.metrics["levels"][level]
                attempt_id = f"S{number}-{budget.used:03d}"
                window_start = int(enumeration["window_start_seg_idx"])
                window_end = int(enumeration["window_end_seg_idx"])
                window = (window_start, window_end) if number == 0 else None
                edit_hint = frozenset(
                    root
                    for row in (entry.get("payload") or {}).get("segments") or []
                    if window_start <= int(row["idx"]) <= window_end
                    for root in _roots(row)
                )
                _emit(
                    emit,
                    {
                        "event": "candidate_start",
                        "level": level,
                        "attempt_id": attempt_id,
                        "window": [window_start, window_end],
                    },
                )
                with staged_phase("candidate", level), use_candidate_window(
                    window
                ), use_l1_edit_roots(edit_hint), use_projected_candidate_scope():
                    candidate, materialization, candidate_frontiers = _materialize(
                        physical_l0,
                        incumbent,
                        incumbent_state,
                        symbol=symbol,
                        max_level=number + 1,
                        changed_level=level,
                        proposal=prefix,
                    )
                attempt: dict[str, Any] = {
                    "attempt_id": attempt_id,
                    "level": level,
                    "iteration": iteration + 1,
                    "scope_position": scope_position,
                    "focus": [scope["focus_start_seg_idx"], scope["focus_end_seg_idx"]],
                    "window": [window_start, window_end],
                    "proposal_prefix": [list(edge) for edge in prefix],
                    "materialization": materialization,
                    "trace_owner_required": needs_trace,
                    "trace_owner_evidence": dict(trace) if trace is not None else None,
                    "adopted": False,
                }
                attempts.append(attempt)
                if candidate is None:
                    _emit(emit, {"event": "candidate_end", "level": level, "attempt_id": attempt_id, "adopted": False, "reason": materialization.get("reason")})
                    continue
                if hasattr(upper_evidence, "candidate_cold_short"):
                    cold_check = upper_evidence.candidate_cold_short(candidate, number)
                    attempt["candidate_cold_short_check"] = cold_check
                    if cold_check.get("cold_short") is True:
                        attempt["rejection_reason"] = "candidate_introduces_v52_cold_short_pending_initialization"
                        _emit(emit, {"event": "candidate_end", "level": level, "attempt_id": attempt_id,
                                     "adopted": False, "reason": attempt["rejection_reason"]})
                        continue
                if list(candidate.get("levels") or [])[:number] != list(
                    incumbent.get("levels") or []
                )[:number]:
                    raise RuntimeError(
                        f"staged_candidate_mutated_committed_lower_level:{level}"
                    )
                candidate_state = _state(
                    candidate, candidate_frontiers, baseline=False,
                    committed_prefix_metrics=committed_metrics,
                )
                current_gate = _final_gate(candidate_state, incumbent_state, number + 1)
                original_gate = _final_gate(candidate_state, original_state, number + 1)
                candidate_entry = list(candidate.get("levels") or [])[number]
                edit_roots, read_roots = _cone_roots(
                    entry,
                    candidate_entry,
                    frontier,
                    prefix,
                    window_start,
                    window_end,
                )
                locality = _locality_gate(
                    candidate_state,
                    incumbent_state,
                    edit_roots,
                    read_roots,
                )
                # UpperEvidence enters a nested ``probe`` phase for every
                # concrete window and declares that window's exact row bound.
                # The outer evidence phase cannot call a whole classifier.
                with staged_phase("evidence", level):
                    upper = upper_evidence.compare(
                        number,
                        entry,
                        candidate_entry,
                        edit_roots,
                        read_roots,
                    )
                upper_improvement = _has_endpoint_improvement(upper)
                improvement_current = bool(
                    _has_endpoint_improvement(current_gate) or upper_improvement
                )
                improvement_original = bool(
                    _has_endpoint_improvement(original_gate) or upper_improvement
                )
                eligible = bool(
                    current_gate.get("no_transfer_passed") is True
                    and original_gate.get("no_transfer_passed") is True
                    and locality.get("eligible") is True
                    and upper.get("eligible") is True
                    and improvement_current
                    and improvement_original
                )
                attempt.update(
                    gate_against_incumbent=current_gate,
                    gate_against_original=original_gate,
                    locality_gate=locality,
                    upper_evidence=upper,
                    edit_root_indices=sorted(edit_roots),
                    read_root_indices=sorted(read_roots),
                    endpoint_improvement_proved_against_incumbent=improvement_current,
                    endpoint_improvement_proved_against_original=improvement_original,
                )
                if eligible:
                    if hasattr(upper_evidence, "record_accepted_upper"):
                        upper_evidence.record_accepted_upper(number, entry, candidate_entry, upper)
                    attempt["adopted"] = True
                    budget.accepted += 1
                    incumbent = candidate
                    incumbent_frontiers = candidate_frontiers
                    incumbent_state = candidate_state
                    accepted = True
                _emit(
                    emit,
                    {
                        "event": "candidate_end",
                        "level": level,
                        "attempt_id": attempt_id,
                        "adopted": eligible,
                        "upper_status": upper.get("status"),
                    },
                )
                if accepted:
                    break
            if accepted or budget.used >= budget.maximum or budget.accepted >= budget.maximum_accepted:
                break
        if not accepted or budget.used >= budget.maximum or budget.accepted >= budget.maximum_accepted:
            break
    if discoveries:
        discoveries[-1]["repeated_proposals_skipped"] = repeated_proposals
    return incumbent, attempts, discoveries, trace_checks, incumbent_state.metrics["levels"][level]


def run_staged_finalization(
    physical_l0: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    upper_evidence: Any,
    through_level: int = 3,
    budgets: Mapping[str, Any] | None = None,
    emit: Emit | None = None,
) -> dict[str, Any]:
    """Classify and finalize L0..``through_level`` in strict order."""
    if through_level not in range(4):
        raise ValueError("through_level must be between 0 and 3")
    limits = dict(DEFAULT_BUDGETS)
    for key, value in (budgets or {}).items():
        if key not in limits:
            raise ValueError(f"unknown staged quality budget: {key}")
        limits[key] = value
    if any(float(value) <= 0 for value in limits.values()):
        raise ValueError("staged quality budgets must be positive")
    budget = _Budget(
        int(limits["max_materializations_per_symbol"]),
        int(limits["max_accepted_iterations"]),
    )
    result: dict[str, Any] | None = None
    all_attempts: list[dict[str, Any]] = []
    all_discoveries: list[dict[str, Any]] = []
    all_trace_checks: list[dict[str, Any]] = []
    native_counts: dict[str, dict[str, Any]] = {}
    committed_metrics: dict[str, Mapping[str, Any]] = {}
    lifecycle: list[dict[str, Any]] = []
    external_emit = emit
    started = perf_counter()

    def record(event: Mapping[str, Any]) -> None:
        row = {"sequence": len(lifecycle), "elapsed_seconds": round(perf_counter() - started, 6), **dict(event)}
        lifecycle.append(row)
        _emit(external_emit, row)

    emit = record
    if hasattr(upper_evidence, "emit"):
        upper_evidence.emit = record
    cold_short_levels: list[str] = []
    physical_revision = _revision(list(physical_l0))

    for number in range(through_level + 1):
        if result is not None and (
            result.get("blocked") is True
            or not result.get("levels")
            or not result["levels"][-1].get("formal_next_segments")
        ):
            break
        result = _run_full_level(
            physical_l0,
            result,
            symbol=symbol,
            number=number,
            emit=emit,
        )
        level = LEVELS[number]
        if len(result.get("levels") or []) <= number or result.get("blocked") is True:
            break
        if hasattr(upper_evidence, "apply_anticipated_repair"):
            result = upper_evidence.apply_anticipated_repair(result, number)
            result = upper_evidence.close_direct_parent(result, number)
            cold = upper_evidence.prove_native_cold_short(result, number)
            if cold.get("cold_short") is True:
                cold_short_levels = list(cold.get("cold_short_levels") or [])
        diagnostic_started = perf_counter()
        native_diagnostic = _current_level_diagnostics(result, number)
        _emit(emit, {
            "event": "native_diagnostics",
            "level": level,
            "wall_seconds": round(perf_counter() - diagnostic_started, 6),
        })
        native_counts[level] = _counts(native_diagnostic)
        if cold_short_levels or budget.used >= budget.maximum or budget.accepted >= budget.maximum_accepted:
            attempts, discoveries, trace_checks = [], [], []
            level_metrics = None
        else:
            result, attempts, discoveries, trace_checks, level_metrics = _finalize_level(
                physical_l0, result, native_diagnostic, committed_metrics,
                symbol=symbol, number=number, limits=limits, budget=budget,
                upper_evidence=upper_evidence, emit=emit,
            )
        if level_metrics is None:
            native_state = _state(result, {}, baseline=True, committed_prefix_metrics=committed_metrics)
            level_metrics = native_state.metrics["levels"][level]
        committed_metrics[level] = level_metrics
        all_attempts.extend(attempts)
        all_discoveries.extend(discoveries)
        all_trace_checks.extend(trace_checks)
        if hasattr(upper_evidence, "finalized"):
            upper_evidence.finalized.add(level)
        _emit(
            emit,
            {
                "event": "level_finalized",
                "level": level,
                "candidate_count": len(attempts),
                "accepted_attempt_ids": [
                    attempt["attempt_id"]
                    for attempt in attempts
                    if attempt.get("adopted") is True
                ],
                "formal_projection_count": len(
                    result["levels"][number].get("formal_next_segments") or []
                ),
            },
        )

    assert result is not None
    if _revision(list(physical_l0)) != physical_revision:
        raise RuntimeError("staged_physical_input_mutated")
    public = {
        key: deepcopy(value)
        for key, value in result.items()
        if key not in {"_suffix_execution"}
    }
    public["staged_finalization"] = {
        "through_level": LEVELS[through_level],
        "attempts": all_attempts,
        "candidate_discoveries": all_discoveries,
        "trace_owner_checks": all_trace_checks,
        "trace_owner_unresolved": sum(
            check.get("status") == "unresolved" for check in all_trace_checks
        ),
        "candidate_count": len(all_attempts),
        "accepted_attempt_ids": [
            attempt["attempt_id"]
            for attempt in all_attempts
            if attempt.get("adopted") is True
        ],
        "materialization_budget": budget.maximum,
        "materializations": budget.used,
        "accepted_iteration_count": budget.accepted,
        "accepted_iteration_budget": budget.maximum_accepted,
        "lifecycle": lifecycle,
        "native_counts_before_candidates": native_counts,
        "native_counts_scope": "current_level_only",
        "upper_evidence": (
            upper_evidence.snapshot()
            if hasattr(upper_evidence, "snapshot")
            else {
                "bounded_windows": len(getattr(upper_evidence, "_windows", {})),
                "comparisons": len(getattr(upper_evidence, "_comparisons", {})),
            }
        ),
    }
    public["diagnostic_after"] = diagnose_endpoint_quality(public)
    public["quality_selection"] = {
        "schema_version": "problem_driven_local_endpoint_selection_v1",
        "version": "strict_staged_problem_window_selection_v1",
        "status": "not_run" if cold_short_levels or public.get("blocked") else "selected" if budget.accepted else "baseline_retained",
        "reason": "v52_cold_short_pending_initialization_preserved" if cold_short_levels else "native_hard_failure_blocked" if public.get("blocked") else "staged_local_selection_complete",
        "cold_short_levels": cold_short_levels,
        "after_counts": _counts(public["diagnostic_after"]),
        "per_level_native_counts": native_counts,
        "attempts": all_attempts,
        "accepted_changes": [attempt for attempt in all_attempts if attempt.get("adopted") is True],
        "materializations": budget.used,
        "budgets": deepcopy(limits),
        "global_R2_invoked": False, "global_R3_invoked": False,
        "physical_l0_revision": physical_revision,
        "problem_driven_execution": {
            "selection_order": "finalize_current_level_before_next_native_level",
            "candidate_classifier_calls": sum(len((attempt.get("materialization") or {}).get("classifier_calls") or []) for attempt in all_attempts),
            "candidate_full_chain_reclassification": False,
            "unconditional_l0_restart": False,
            "staged_finalization": public["staged_finalization"],
        },
        "unknown_exceptions": "raise",
    }
    return public


__all__ = [
    "active_staged_phase",
    "run_staged_finalization",
    "staged_phase",
]
