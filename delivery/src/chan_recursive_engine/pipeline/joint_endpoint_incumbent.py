"""Bounded cold-full L0->L4 selection over canonical legal partitions.

This module is deliberately a selector, not a qualifier.  Every proposal comes
from the current classifier-owned completion frontier and is replayed through
``use_completion_selection_prefix``.  The canonical classifier, its prefix
validator, projection contract, and the independent final-walk audit remain
the only authorities that can materialize an accepted chain.

The search keeps a few legal intermediate trade-offs because a lower-level
change can temporarily worsen an upper-level endpoint before a later prefix is
reselected.  Final selection is stricter: no endpoint defect may move to a new
root, official coverage may not shrink, and old-domain roots may not be hidden
in pending or historical-prefix units.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from time import monotonic
from typing import Any, Callable, Mapping, Sequence

from .deferred_completion_selection import (
    capture_completion_frontier,
    use_completion_selection_prefix,
    unpartitioned_full_history_scope,
)
from .l0_whole_priority import is_uniform_whole_priority
from .real_endpoint_selection import (
    enumerate_strict_local_paths,
    prove_edge_real_endpoints,
    prove_entry_completed_endpoints,
)
from .recursive_deferred_refinement import (
    cold_unfrozen_selection_allowed,
    entry_hard_clean,
)
from .v26_tail_scope import resolve_tail_scope
from .search_runtime import checkpointed_step, replayed_seconds, runtime_check, yield_selector_budget, require_complete_enumeration, checkpoint_overhead_seconds


DEFAULT_BEAM_WIDTH = 6
DEFAULT_MAX_MATERIALIZATIONS = 48
DEFAULT_SOFT_TIME_BUDGET_SECONDS = 600.0
DEFAULT_MAX_PROPOSALS_PER_STATE_LEVEL = 32
DEFAULT_LOCAL_FOCUS_LIMIT = 12
DEFAULT_LOCAL_PATH_LIMIT = 8
DEFAULT_LOCAL_NODE_CAP = 12000
DEFAULT_LOCAL_TIMEOUT_SECONDS = 5.0


Prefix = tuple[tuple[int, int], ...]


@dataclass
class _State:
    state_id: str
    levels: list[dict[str, Any]]
    frontiers: dict[str, dict[str, Any]]
    overrides: dict[int, Prefix]
    metrics: dict[str, Any]
    lineage: list[dict[str, Any]]
    is_baseline: bool = False


def joint_cold_full_selection_allowed(
    rows: Sequence[Mapping[str, Any]], level: str
) -> bool:
    """Require a verified full, unfrozen cold or rule-change scope."""
    scope = resolve_tail_scope(rows, level)
    evidence = dict((scope or {}).get("scope_evidence") or {})
    return bool(
        cold_unfrozen_selection_allowed(rows, level)
        and unpartitioned_full_history_scope(evidence)
    )


def _revision(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _roots(row: Mapping[str, Any]) -> tuple[int, ...]:
    values = (
        row.get("source_root_l0_segment_indices")
        or row.get("source_l0_segment_indices")
        or []
    )
    if values:
        return tuple(int(value) for value in values)
    idx = row.get("idx")
    return (int(idx),) if idx is not None else ()


def _root_counter(rows: Sequence[Mapping[str, Any]]) -> Counter[int]:
    return Counter(root for row in rows for root in _roots(row))


def _root_set(rows: Sequence[Mapping[str, Any]]) -> frozenset[int]:
    return frozenset(_root_counter(rows))


def _counter_revision(values: Counter[int]) -> str:
    return _revision(sorted((int(key), int(count)) for key, count in values.items()))


def _set_revision(values: frozenset[int] | set[int]) -> str:
    return _revision(sorted(int(value) for value in values))


def _ranges(values: frozenset[int] | set[int], *, limit: int = 24) -> list[list[int]]:
    ordered = sorted(int(value) for value in values)
    if not ordered:
        return []
    ranges: list[list[int]] = []
    start = end = ordered[0]
    for value in ordered[1:]:
        if value == end + 1:
            end = value
            continue
        ranges.append([start, end])
        start = end = value
    ranges.append([start, end])
    if len(ranges) <= limit:
        return ranges
    return ranges[: limit - 1] + [[ranges[limit - 1][0], ranges[-1][1]]]


def _rows_for_unit(
    by_idx: Mapping[int, Mapping[str, Any]], unit: Mapping[str, Any]
) -> list[Mapping[str, Any]]:
    raw_indices = unit.get("segment_indices") or []
    if raw_indices:
        return [by_idx[int(idx)] for idx in raw_indices if int(idx) in by_idx]
    start = unit.get("start_seg_idx")
    end = unit.get("end_seg_idx")
    if start is None or end is None:
        return []
    return [
        by_idx[idx]
        for idx in range(int(start), int(end) + 1)
        if idx in by_idx
    ]


def _failed_endpoint_side_roots(
    rows: Sequence[Mapping[str, Any]],
    proof: Mapping[str, Any],
    mode: str,
    side: str,
    *,
    by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> frozenset[int]:
    if side not in {"start", "end"}:
        raise ValueError("endpoint side must be start or end")
    edge = proof.get("edge") or {}
    start = int(edge.get("start_seg_idx") or -1)
    end = int(edge.get("end_seg_idx") or -1)
    if by_idx is None:
        by_idx = {int(row["idx"]): row for row in rows}
    members = [by_idx[idx] for idx in range(start, end + 1) if idx in by_idx]
    if not members:
        return frozenset()
    detail = proof.get(mode) or {}
    if detail.get(f"{side}_proved") is True:
        return frozenset()
    failed: set[int] = set()
    failed.update(_roots(members[0] if side == "start" else members[-1]))
    for witness in detail.get(f"{side}_witnesses") or []:
        witness_row = by_idx.get(int(witness.get("idx") or -1))
        if witness_row is not None:
            failed.update(_roots(witness_row))
    if mode == "full_source" and detail.get("explicit_envelope_complete") is not True:
        # Missing/invalid full-source data is an interval defect, not merely a
        # boundary-price defect.  Bind all affected roots so it cannot be
        # hidden by moving the cut one atom.
        failed.update(root for row in members for root in _roots(row))
    return frozenset(failed)


def _failed_endpoint_roots(
    rows: Sequence[Mapping[str, Any]],
    proof: Mapping[str, Any],
    mode: str,
    *,
    by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> frozenset[int]:
    return _failed_endpoint_side_roots(
        rows, proof, mode, "start", by_idx=by_idx
    ) | (
        _failed_endpoint_side_roots(rows, proof, mode, "end", by_idx=by_idx)
    )


def _bad_endpoint_record(
    rows: Sequence[Mapping[str, Any]],
    proof: Mapping[str, Any],
    *,
    level: str,
    mode: str,
    side: str,
    by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any] | None:
    detail = proof.get(mode) or {}
    if detail.get(f"{side}_proved") is True:
        return None
    edge = proof.get("edge") or {}
    start = int(edge.get("start_seg_idx") or -1)
    end = int(edge.get("end_seg_idx") or -1)
    if by_idx is None:
        by_idx = {int(row["idx"]): row for row in rows}
    members = [by_idx[idx] for idx in range(start, end + 1) if idx in by_idx]
    if not members:
        return None
    boundary = members[0] if side == "start" else members[-1]
    time_key, price_key = ("t1", "p1") if side == "start" else ("t2", "p2")
    boundary_roots = frozenset(_roots(boundary))
    witness_roots: set[int] = set()
    witness_indices: list[int] = []
    for witness in detail.get(f"{side}_witnesses") or []:
        witness_idx = int(witness.get("idx") or -1)
        witness_row = by_idx.get(witness_idx)
        if witness_row is None:
            continue
        witness_indices.append(witness_idx)
        witness_roots.update(_roots(witness_row))
    if mode == "full_source" and detail.get("explicit_envelope_complete") is not True:
        witness_indices.extend(int(row["idx"]) for row in members)
        witness_roots.update(root for row in members for root in _roots(row))
    identity = (
        str(edge.get("direction") or ""),
        side,
        str(boundary.get(time_key) or ""),
        float(boundary.get(price_key) or 0.0),
    )
    return {
        "level": level,
        "mode": mode,
        "direction": identity[0],
        "side": side,
        "actual_time": identity[2],
        "actual_price": identity[3],
        "identity": identity,
        "identity_revision": _revision(identity),
        "boundary_roots": boundary_roots,
        "witness_roots": frozenset(witness_roots),
        "witness_source_indices": sorted(set(witness_indices)),
        "expected_price": detail.get("expected_start")
        if side == "start"
        else detail.get("expected_end"),
    }


def _focus_records_for_level(
    state: _State, level_number: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Map own and upper endpoint defects into one lower frontier's indices."""
    level = f"L{level_number}"
    entry = state.levels[level_number]
    rows = list((entry.get("payload") or {}).get("segments") or [])
    records: list[dict[str, Any]] = []
    own = state.metrics["levels"].get(level) or _level_metrics(entry)
    for proof in own.get("endpoint_proofs") or []:
        if (
            proof.get("strict_same_level") is True
            and proof.get("strict_full_source") is True
        ):
            continue
        edge = proof.get("edge") or {}
        focus_roots = _failed_endpoint_roots(rows, proof, "same_level") | (
            _failed_endpoint_roots(rows, proof, "full_source")
        )
        records.append(
            {
                "focus_interval": [
                    int(edge["start_seg_idx"]), int(edge["end_seg_idx"])
                ],
                "trigger_level": level,
                "trigger_kind": "same_level_endpoint_defect",
                "trigger_root_count": len(focus_roots),
                "trigger_root_revision": _set_revision(focus_roots),
            }
        )

    # An upper bad endpoint can be caused by an already-hard-clean lower block
    # whose internal real extreme was compressed into one projected atom.  Map
    # the upper boundary and extreme-witness roots back into this level and ask
    # this level's own legal graph for a replacement.  No date, price, symbol,
    # or historical target is consulted.
    for upper_number in range(level_number + 1, len(state.levels)):
        upper_level = f"L{upper_number}"
        upper_entry = state.levels[upper_number]
        upper_rows = list(
            (upper_entry.get("payload") or {}).get("segments") or []
        )
        upper_metrics = state.metrics["levels"].get(upper_level) or _level_metrics(
            upper_entry
        )
        for proof in upper_metrics.get("endpoint_proofs") or []:
            if (
                proof.get("strict_same_level") is True
                and proof.get("strict_full_source") is True
            ):
                continue
            focus_roots = _failed_endpoint_roots(
                upper_rows, proof, "same_level"
            ) | _failed_endpoint_roots(upper_rows, proof, "full_source")
            matched = [
                int(row["idx"])
                for row in rows
                if focus_roots.intersection(_roots(row))
            ]
            if not matched:
                continue
            records.append(
                {
                    "focus_interval": [min(matched), max(matched)],
                    "trigger_level": upper_level,
                    "trigger_kind": "upper_endpoint_defect_mapped_by_root_witnesses",
                    "trigger_root_count": len(focus_roots),
                    "trigger_root_revision": _set_revision(focus_roots),
                }
            )

    unique: dict[tuple[int, int, str, str, str], dict[str, Any]] = {}
    for record in records:
        start, end = record["focus_interval"]
        key = (
            int(start),
            int(end),
            str(record["trigger_level"]),
            str(record["trigger_kind"]),
            str(record["trigger_root_revision"]),
        )
        unique.setdefault(key, record)
    by_trigger: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for value in unique.values():
        by_trigger[str(value["trigger_level"])].append(value)
    trigger_levels = sorted(
        by_trigger,
        key=lambda trigger: (
            trigger == level,
            -int(trigger[1:]),
        ),
    )
    for trigger in trigger_levels:
        by_trigger[trigger].sort(
            key=lambda item: (
                int(item["focus_interval"][0]),
                int(item["focus_interval"][1]),
                str(item["trigger_root_revision"]),
            )
        )
    values = [value for trigger in trigger_levels for value in by_trigger[trigger]]
    if len(values) <= DEFAULT_LOCAL_FOCUS_LIMIT:
        return values, []
    # Upper defect mappings run before same-level defects. Within that order,
    # round-robin trigger levels so one wide window or one noisy level cannot
    # consume the entire explicit focus cap.
    selected: list[dict[str, Any]] = []
    depth = 0
    while len(selected) < DEFAULT_LOCAL_FOCUS_LIMIT:
        added = False
        for trigger in trigger_levels:
            choices = by_trigger[trigger]
            if depth >= len(choices):
                continue
            selected.append(choices[depth])
            added = True
            if len(selected) >= DEFAULT_LOCAL_FOCUS_LIMIT:
                break
        if not added:
            break
        depth += 1
    selected_ids = {id(value) for value in selected}
    omitted = [value for value in values if id(value) not in selected_ids]
    return selected, omitted


def _level_metrics(entry: Mapping[str, Any]) -> dict[str, Any]:
    payload = entry.get("payload") or {}
    rows = list(payload.get("segments") or [])
    by_idx = {int(row["idx"]): row for row in rows}
    input_counter = _root_counter(rows)
    input_roots = frozenset(input_counter)
    complete_roots: set[int] = set()
    pending_roots: set[int] = set()
    historical_roots: set[int] = set()
    blocked_roots: set[int] = set()
    complete_counter: Counter[int] = Counter()
    unit_counter: Counter[int] = Counter()
    for unit in payload.get("final_units") or []:
        unit_rows = _rows_for_unit(by_idx, unit)
        unit_values = [root for row in unit_rows for root in _roots(row)]
        unit_counter.update(unit_values)
        unit_type = str(unit.get("unit_type") or "")
        completion_state = str(unit.get("completion_state") or "")
        if unit_type == "walk" and completion_state == "complete":
            complete_roots.update(unit_values)
            complete_counter.update(unit_values)
        elif unit_type == "historical_prefix_residual":
            historical_roots.update(unit_values)
        elif completion_state == "blocked" or unit_type == "residual":
            blocked_roots.update(unit_values)
        else:
            pending_roots.update(unit_values)
    formal_rows = list(entry.get("formal_next_segments") or [])
    formal_counter = _root_counter(formal_rows)
    formal_roots = frozenset(formal_counter)
    endpoint = prove_entry_completed_endpoints(entry)
    same_bad: set[int] = set()
    full_bad: set[int] = set()
    side_bad: dict[str, set[int]] = {
        f"{mode}_{side}_bad_roots": set()
        for mode in ("same", "full")
        for side in ("start", "end")
    }
    side_counts: Counter[str] = Counter()
    bad_endpoint_records: dict[str, list[dict[str, Any]]] = {
        key: []
        for key in ("same_start", "same_end", "full_start", "full_end")
    }
    entry_level = str(entry.get("level") or "")
    for proof in endpoint.get("proofs") or []:
        if proof.get("strict_same_level") is not True:
            same_bad.update(
                _failed_endpoint_roots(
                    rows, proof, "same_level", by_idx=by_idx
                )
            )
        if proof.get("strict_full_source") is not True:
            full_bad.update(
                _failed_endpoint_roots(
                    rows, proof, "full_source", by_idx=by_idx
                )
            )
        for short_mode, proof_mode in (
            ("same", "same_level"),
            ("full", "full_source"),
        ):
            detail = proof.get(proof_mode) or {}
            for side in ("start", "end"):
                if detail.get(f"{side}_proved") is True:
                    continue
                key = f"{short_mode}_{side}"
                side_counts[key] += 1
                side_bad[f"{key}_bad_roots"].update(
                    _failed_endpoint_side_roots(
                        rows, proof, proof_mode, side, by_idx=by_idx
                    )
                )
                record = _bad_endpoint_record(
                    rows,
                    proof,
                    level=entry_level,
                    mode=proof_mode,
                    side=side,
                    by_idx=by_idx,
                )
                if record is not None:
                    bad_endpoint_records[key].append(record)
    hard_clean, hard_evidence = entry_hard_clean(entry)
    unit_exact = unit_counter == input_counter
    # Edge walks may be deliberately nonprojectable under the existing
    # contract.  Formal coverage must therefore be proved independently and
    # may be a strict subset of completed coverage; it may never invent or
    # duplicate a completed root.
    projection_exact = bool(
        all(count == 1 for count in formal_counter.values())
        and all(
            count <= complete_counter.get(root, 0)
            for root, count in formal_counter.items()
        )
    )
    return {
        "level": str(entry.get("level") or ""),
        "hard_clean": bool(hard_clean),
        "hard_evidence": hard_evidence,
        "input_counter": input_counter,
        "formal_counter": formal_counter,
        "input_roots": input_roots,
        "complete_roots": frozenset(complete_roots),
        "formal_roots": formal_roots,
        "pending_roots": frozenset(pending_roots),
        "historical_roots": frozenset(historical_roots),
        "blocked_roots": frozenset(blocked_roots),
        "unit_root_exact_once": bool(unit_exact),
        "input_root_unique": all(count == 1 for count in input_counter.values()),
        "formal_projection_root_exact": bool(projection_exact),
        "same_failure_count": int(
            endpoint.get("strict_same_level_failure_count") or 0
        ),
        "full_failure_count": int(
            endpoint.get("strict_full_source_failure_count") or 0
        ),
        "projection_hidden_count": int(
            endpoint.get("projection_hidden_source_extreme_count") or 0
        ),
        "same_bad_roots": frozenset(same_bad),
        "full_bad_roots": frozenset(full_bad),
        **{
            key: frozenset(values) for key, values in side_bad.items()
        },
        **{
            f"{key}_failure_count": int(side_counts[key])
            for key in ("same_start", "same_end", "full_start", "full_end")
        },
        **{
            f"{key}_bad_endpoint_records": records
            for key, records in bad_endpoint_records.items()
        },
        **{
            f"{key}_bad_endpoint_identities": frozenset(
                record["identity"] for record in records
            )
            for key, records in bad_endpoint_records.items()
        },
        "endpoint_proofs": endpoint.get("proofs") or [],
    }


def _chain_metrics(levels: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    per_level = {
        str(entry.get("level") or f"L{position}"): _level_metrics(entry)
        for position, entry in enumerate(levels)
    }
    chain_links_exact = True
    chain_geometry_exact = True
    for position in range(1, len(levels)):
        lower = per_level[f"L{position - 1}"]
        upper = per_level[f"L{position}"]
        if lower["formal_counter"] != upper["input_counter"]:
            chain_links_exact = False
        if lower["formal_projection_root_exact"] is not True:
            chain_links_exact = False
        if list(levels[position - 1].get("formal_next_segments") or []) != list(
            (levels[position].get("payload") or {}).get("segments") or []
        ):
            chain_geometry_exact = False
    return {
        "levels": per_level,
        "all_hard_clean": bool(per_level)
        and all(item["hard_clean"] for item in per_level.values()),
        "all_unit_root_exact_once": bool(per_level)
        and all(
            item["unit_root_exact_once"] and item["input_root_unique"]
            for item in per_level.values()
        ),
        "all_formal_projection_root_exact": bool(per_level)
        and all(item["formal_projection_root_exact"] for item in per_level.values()),
        "chain_links_exact": chain_links_exact,
        "chain_geometry_exact": chain_geometry_exact,
    }


def _public_level_metrics(metrics: Mapping[str, Any]) -> dict[str, Any]:
    result = {
        "hard_clean": bool(metrics["hard_clean"]),
        "hard_evidence": dict(metrics.get("hard_evidence") or {}),
        "unit_root_exact_once": bool(metrics["unit_root_exact_once"]),
        "input_root_unique": bool(metrics["input_root_unique"]),
        "formal_projection_root_exact": bool(
            metrics["formal_projection_root_exact"]
        ),
        "same_level_failure_count": int(metrics["same_failure_count"]),
        "full_source_failure_count": int(metrics["full_failure_count"]),
        "projection_hidden_source_extreme_count": int(
            metrics["projection_hidden_count"]
        ),
        "same_start_failure_count": int(metrics["same_start_failure_count"]),
        "same_end_failure_count": int(metrics["same_end_failure_count"]),
        "full_start_failure_count": int(metrics["full_start_failure_count"]),
        "full_end_failure_count": int(metrics["full_end_failure_count"]),
    }
    for name in (
        "input_roots",
        "complete_roots",
        "formal_roots",
        "pending_roots",
        "historical_roots",
        "blocked_roots",
        "same_bad_roots",
        "full_bad_roots",
        "same_start_bad_roots",
        "same_end_bad_roots",
        "full_start_bad_roots",
        "full_end_bad_roots",
    ):
        values = metrics[name]
        result[name] = {
            "count": len(values),
            "revision": _set_revision(values),
            "ranges": _ranges(values),
        }
    result["input_root_multiset_revision"] = _counter_revision(
        metrics["input_counter"]
    )
    result["bad_endpoint_bindings"] = {}
    for dimension in (
        "same_start",
        "same_end",
        "full_start",
        "full_end",
    ):
        bindings = []
        for record in metrics[f"{dimension}_bad_endpoint_records"]:
            bindings.append(
                {
                    "level": record["level"],
                    "mode": record["mode"],
                    "direction": record["direction"],
                    "side": record["side"],
                    "actual_time": record["actual_time"],
                    "actual_price": record["actual_price"],
                    "identity_revision": record["identity_revision"],
                    "expected_price": record["expected_price"],
                    "boundary_roots": {
                        "count": len(record["boundary_roots"]),
                        "revision": _set_revision(record["boundary_roots"]),
                        "ranges": _ranges(record["boundary_roots"]),
                    },
                    "witness_roots": {
                        "count": len(record["witness_roots"]),
                        "revision": _set_revision(record["witness_roots"]),
                        "ranges": _ranges(record["witness_roots"]),
                    },
                    "witness_source_indices": list(
                        record["witness_source_indices"]
                    ),
                }
            )
        result["bad_endpoint_bindings"][dimension] = bindings
    return result


def _public_chain_metrics(metrics: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "all_hard_clean": bool(metrics["all_hard_clean"]),
        "all_unit_root_exact_once": bool(metrics["all_unit_root_exact_once"]),
        "all_formal_projection_root_exact": bool(
            metrics["all_formal_projection_root_exact"]
        ),
        "chain_links_exact": bool(metrics["chain_links_exact"]),
        "chain_geometry_exact": bool(metrics["chain_geometry_exact"]),
        "levels": {
            level: _public_level_metrics(value)
            for level, value in metrics["levels"].items()
        },
    }


def _chain_signature(levels: Sequence[Mapping[str, Any]]) -> str:
    signature: list[dict[str, Any]] = []
    for entry in levels:
        payload = entry.get("payload") or {}
        by_idx = {
            int(row["idx"]): row for row in payload.get("segments") or []
        }
        units = []
        for unit in payload.get("final_units") or []:
            unit_rows = _rows_for_unit(by_idx, unit)
            roots = [root for row in unit_rows for root in _roots(row)]
            units.append(
                (
                    str(unit.get("unit_type") or ""),
                    str(unit.get("completion_state") or ""),
                    str(unit.get("direction") or ""),
                    roots[0] if roots else None,
                    roots[-1] if roots else None,
                    str(unit_rows[0].get("t1") or "") if unit_rows else "",
                    float(unit_rows[0].get("p1") or 0.0) if unit_rows else None,
                    str(unit_rows[-1].get("t2") or "") if unit_rows else "",
                    float(unit_rows[-1].get("p2") or 0.0) if unit_rows else None,
                )
            )
        signature.append({"level": entry.get("level"), "units": units})
    return _revision(signature)


def _task_key(
    state: _State,
    level_number: int,
    prefix: Prefix,
    canonical_l0: Sequence[Mapping[str, Any]],
) -> str:
    if level_number == 0:
        input_rows = list(canonical_l0)
        lower_physical_chain_revision = "root"
    else:
        input_rows = list(
            (state.levels[level_number].get("payload") or {}).get("segments")
            or []
        )
        lower_physical_chain_revision = _chain_signature(
            state.levels[:level_number]
        )
    return _revision(
        {
            "lower_physical_chain_revision": lower_physical_chain_revision,
            "current_level_input_revision": _revision(input_rows),
            "level": f"L{level_number}",
            "selection_prefix": [list(edge) for edge in prefix],
        }
    )


def _selected_completed_prefix(frontier: Mapping[str, Any]) -> Prefix:
    return tuple(
        (int(edge["start_seg_idx"]), int(edge["end_seg_idx"]))
        for edge in frontier.get("selected_path") or []
        if edge.get("is_walk") is True
    )


def _entry_completed_prefix(entry: Mapping[str, Any]) -> Prefix:
    return tuple(
        (int(unit["start_seg_idx"]), int(unit["end_seg_idx"]))
        for unit in (entry.get("payload") or {}).get("final_units") or []
        if unit.get("unit_type") == "walk"
        and unit.get("completion_state") == "complete"
    )


def _alternative_prefix(raw: Mapping[str, Any]) -> Prefix:
    path = list(raw.get("path") or [])
    completed: list[tuple[int, int]] = []
    pending_seen = False
    for edge in path:
        if edge.get("is_walk") is not True:
            pending_seen = True
            continue
        if pending_seen:
            return ()
        completed.append(
            (int(edge["start_seg_idx"]), int(edge["end_seg_idx"]))
        )
    return tuple(completed)


def _interleave_proposals(
    groups: Mapping[str, Sequence[dict[str, Any]]], limit: int
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    strategy_rank = {
        "v52_root_top8": 0,
        "v39_current_graph": 1,
        "local_full_source": 2,
        "local_same_level": 3,
    }
    buckets: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for strategy, proposals in groups.items():
        for proposal in proposals:
            focus = tuple(int(value) for value in proposal.get("focus_interval") or [])
            key = (
                str(strategy),
                str(proposal.get("trigger_level") or ""),
                focus,
                str(proposal.get("proof_mode") or ""),
            )
            buckets[key].append(proposal)
    bucket_keys = sorted(
        buckets,
        key=lambda key: (
            strategy_rank.get(str(key[0]), 99),
            not bool(key[1]),
            -int(str(key[1])[1:]) if str(key[1]).startswith("L") else 0,
            key[2],
            key[3],
        ),
    )
    for key in bucket_keys:
        buckets[key].sort(
            key=lambda proposal: (
                int(proposal.get("source_rank") or 0),
                tuple(proposal["prefix"]),
            )
        )
    result: list[dict[str, Any]] = []
    seen: set[Prefix] = set()
    served_buckets: set[tuple[Any, ...]] = set()
    position = 0
    while len(result) < limit and any(
        position < len(buckets[key]) for key in bucket_keys
    ):
        # Every strategy/focus/proof/trigger window gets its first proposal
        # before any window gets a second, subject only to global prefix dedup.
        for key in bucket_keys:
            group = buckets[key]
            if position >= len(group):
                continue
            proposal = group[position]
            prefix = tuple(tuple(edge) for edge in proposal["prefix"])
            if prefix and prefix not in seen:
                seen.add(prefix)
                result.append(proposal)
                served_buckets.add(key)
                if len(result) >= limit:
                    break
        position += 1
    omitted_buckets = [
        {
            "strategy": key[0],
            "trigger_level": key[1],
            "focus_interval": list(key[2]),
            "proof_mode": key[3],
            "proposal_count": len(buckets[key]),
        }
        for key in bucket_keys
        if key not in served_buckets
    ]
    return result, {
        "bucket_count": len(bucket_keys),
        "served_bucket_count": len(served_buckets),
        "omitted_bucket_count": len(omitted_buckets),
        "omitted_buckets": omitted_buckets,
        "round_policy": (
            "one_per_strategy_focus_proofmode_trigger_bucket_before_second"
        ),
    }


@checkpointed_step('r2_proposal_generation')
def _proposals_for_state_level(
    state: _State,
    level_number: int,
    *,
    max_proposals: int,
    enumeration_cache: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    level = f"L{level_number}"
    if level_number >= len(state.levels):
        return [], {"reason": "level_not_materialized", "generated": 0}
    frontier = state.frontiers.get(level) or {}
    if not frontier:
        return [], {"reason": "frontier_not_captured", "generated": 0}
    current = _selected_completed_prefix(frontier)
    if not current:
        return [], {"reason": "no_completed_path_at_head", "generated": 0}
    actual = _entry_completed_prefix(state.levels[level_number])
    if current != actual:
        return [], {
            "reason": "captured_frontier_selected_path_does_not_match_actual_entry",
            "generated": 0,
            "frontier_prefix_revision": _revision(current),
            "actual_prefix_revision": _revision(actual),
        }
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    raw_alternative_count = 0
    for raw in frontier.get("path_alternatives") or []:
        strategy = str(raw.get("strategy") or "")
        if strategy not in {"v52_root_top8", "v39_current_graph"}:
            continue
        raw_alternative_count += 1
        prefix = _alternative_prefix(raw)
        if prefix and prefix != current:
            groups[strategy].append(
                {
                    "strategy": strategy,
                    "prefix": prefix,
                    "source_rank": int(raw.get("rank") or 0),
                }
            )

    entry = state.levels[level_number]
    focus_records, omitted_focus_records = _focus_records_for_level(
        state, level_number
    )
    local_reports: list[dict[str, Any]] = []
    rows = list((entry.get("payload") or {}).get("segments") or [])
    input_revision = _revision(rows)
    frontier_graph_revision = _revision(frontier.get("completed_edges") or [])
    selected_prefix_revision = _revision(current)
    cache_hits = cache_misses = 0
    for focus_record in focus_records:
        focus = tuple(int(value) for value in focus_record["focus_interval"])
        for proof_mode, strategy in (
            ("full_source", "local_full_source"),
            ("same_level", "local_same_level"),
        ):
            cache_key = _revision(
                {
                    "current_input_revision": input_revision,
                    "frontier_completed_graph_revision": frontier_graph_revision,
                    "selected_prefix_revision": selected_prefix_revision,
                    "focus_interval": list(focus),
                    "proof_mode": proof_mode,
                    "max_paths": DEFAULT_LOCAL_PATH_LIMIT,
                    "node_cap": DEFAULT_LOCAL_NODE_CAP,
                    "timeout_seconds": DEFAULT_LOCAL_TIMEOUT_SECONDS,
                }
            )
            cache_hit = cache_key in enumeration_cache
            if cache_hit:
                enumeration = enumeration_cache[cache_key]
                cache_hits += 1
            else:
                enumeration = enumerate_strict_local_paths(
                    rows,
                    frontier,
                    focus_interval=focus,
                    proof_mode=proof_mode,
                    max_paths=DEFAULT_LOCAL_PATH_LIMIT,
                    node_cap=DEFAULT_LOCAL_NODE_CAP,
                    timeout_seconds=DEFAULT_LOCAL_TIMEOUT_SECONDS,
                )
                # Cache only the read-only enumeration result. Qualification,
                # materialization, audit, and every mutable frontier remain
                # uncached and are rerun through their original owners.
                require_complete_enumeration(enumeration, 'r2_local_enumeration')
                enumeration_cache[cache_key] = enumeration
                cache_misses += 1
            require_complete_enumeration(enumeration, 'r2_local_enumeration')
            local_reports.append(
                {
                    "focus_interval": list(focus),
                    "proof_mode": proof_mode,
                    "trigger_level": focus_record["trigger_level"],
                    "trigger_kind": focus_record["trigger_kind"],
                    "trigger_root_count": focus_record["trigger_root_count"],
                    "trigger_root_revision": focus_record[
                        "trigger_root_revision"
                    ],
                    "status": enumeration.get("status"),
                    "reason": enumeration.get("reason"),
                    "proposal_count": int(enumeration.get("proposal_count") or 0),
                    "enumeration": dict(enumeration.get("enumeration") or {}),
                    "cache_key": cache_key,
                    "cache_hit": cache_hit,
                }
            )
            for raw in enumeration.get("proposals") or []:
                prefix = tuple(
                    (int(edge[0]), int(edge[1]))
                    for edge in raw.get("selection_prefix") or []
                )
                if prefix and prefix != current:
                    groups[strategy].append(
                        {
                            "strategy": strategy,
                            "prefix": prefix,
                            "focus_interval": list(focus),
                            "proof_mode": proof_mode,
                            "trigger_level": focus_record["trigger_level"],
                            "trigger_kind": focus_record["trigger_kind"],
                            "source_rank": int(raw.get("proposal_id") or 0),
                        }
                    )
    proposals, fairness = _interleave_proposals(groups, max_proposals)
    return proposals, {
        "reason": "ok" if proposals else "no_nonbaseline_proposal",
        "selected_prefix_length": len(current),
        "raw_path_alternative_count": raw_alternative_count,
        "endpoint_focus_count": len(focus_records),
        "omitted_focus_count_due_to_explicit_limit": len(
            omitted_focus_records
        ),
        "omitted_root_focus_evidence": [
            {
                "focus_interval": list(record["focus_interval"]),
                "trigger_level": record["trigger_level"],
                "trigger_kind": record["trigger_kind"],
                "trigger_root_count": int(record["trigger_root_count"]),
                "trigger_root_revision": record["trigger_root_revision"],
            }
            for record in omitted_focus_records
        ],
        "local_enumerations": local_reports,
        "strict_local_enumeration_cache_hits": cache_hits,
        "strict_local_enumeration_cache_misses": cache_misses,
        "proposal_fairness": fairness,
        "generated_before_dedup_or_cap": sum(len(values) for values in groups.values()),
        "generated": len(proposals),
        "truncated": sum(len(values) for values in groups.values()) > len(proposals),
    }


def _known_selection_rejection(error: RuntimeError) -> bool:
    message = str(error)
    return message.startswith("deferred_completion_selection_rejected:") or message == (
        "terminal pending reverse completion lost its exact pending suffix"
    )


def _safe_l0_forced_prefix_endpoint_bound(
    state: _State,
    prefix: Prefix,
    baseline: _State,
) -> dict[str, Any]:
    """Prune only when forced completed L0 edges already violate final gates.

    The unforced suffix contributes no lower-bound defects here.  This helper
    never qualifies an edge: every edge must already exist uniquely in the
    current captured legal completion graph, and accepted trials still run the
    canonical classifier and independent audit.
    """
    report: dict[str, Any] = {
        "policy": "forced_complete_L0_prefix_safe_endpoint_lower_bound",
        "pruned_by_safe_l0_endpoint_bound": False,
        "qualification_granted": False,
        "forced_prefix_edge_count": len(prefix),
        "unforced_suffix_assumed_clean": False,
        "violations": [],
        "forced_edge_proofs": [],
    }
    if not prefix or not state.levels:
        report["reason"] = "empty_forced_prefix_or_missing_L0"
        return report
    frontier = state.frontiers.get("L0") or {}
    rows = list((state.levels[0].get("payload") or {}).get("segments") or [])
    legal_edges = list(frontier.get("completed_edges") or [])
    rows_by_idx = {int(row['idx']): row for row in rows}
    dimensions = ("same_start", "same_end", "full_start", "full_end")
    records: dict[str, list[dict[str, Any]]] = {
        dimension: [] for dimension in dimensions
    }
    bad_roots: dict[str, set[int]] = {
        dimension: set() for dimension in dimensions
    }
    for start, end in prefix:
        matches = [
            edge
            for edge in legal_edges
            if int(edge.get("start_seg_idx") or -1) == int(start)
            and int(edge.get("end_seg_idx") or -1) == int(end)
        ]
        if len(matches) != 1:
            report.update(
                reason="forced_prefix_edge_not_uniquely_bound_to_current_legal_graph",
                unbound_edge=[int(start), int(end)],
                matching_edge_count=len(matches),
            )
            return report
        edge = matches[0]
        proof = prove_edge_real_endpoints(rows, edge, _rows_by_idx=rows_by_idx)
        failed_dimensions: list[str] = []
        for short_mode, proof_mode in (
            ("same", "same_level"),
            ("full", "full_source"),
        ):
            detail = proof.get(proof_mode) or {}
            for side in ("start", "end"):
                if detail.get(f"{side}_proved") is True:
                    continue
                dimension = f"{short_mode}_{side}"
                failed_dimensions.append(dimension)
                bad_roots[dimension].update(
                    _failed_endpoint_side_roots(rows, proof, proof_mode, side)
                )
                record = _bad_endpoint_record(
                    rows,
                    proof,
                    level="L0",
                    mode=proof_mode,
                    side=side,
                )
                if record is not None:
                    records[dimension].append(record)
        report["forced_edge_proofs"].append(
            {
                "edge": {
                    "start_seg_idx": int(start),
                    "end_seg_idx": int(end),
                    "direction": str(edge.get("direction") or ""),
                },
                "failed_dimensions": failed_dimensions,
                "rejection_reasons": list(proof.get("rejection_reasons") or []),
            }
        )
    baseline_l0 = baseline.metrics["levels"].get("L0")
    if baseline_l0 is None:
        report["reason"] = "baseline_L0_metrics_missing"
        return report
    for dimension in dimensions:
        root_field = f"{dimension}_bad_roots"
        count_field = f"{dimension}_failure_count"
        identity_field = f"{dimension}_bad_endpoint_identities"
        record_field = f"{dimension}_bad_endpoint_records"
        forced_identities = frozenset(
            record["identity"] for record in records[dimension]
        )
        if len(records[dimension]) > int(baseline_l0[count_field]):
            report["violations"].append(
                {
                    "dimension": dimension,
                    "reason": "forced_failure_count_exceeds_baseline",
                    "forced_count": len(records[dimension]),
                    "baseline_count": int(baseline_l0[count_field]),
                }
            )
        if not set(bad_roots[dimension]).issubset(baseline_l0[root_field]):
            report["violations"].append(
                {
                    "dimension": dimension,
                    "reason": "forced_bad_roots_not_baseline_subset",
                    "forced_root_revision": _set_revision(bad_roots[dimension]),
                }
            )
        if not forced_identities.issubset(baseline_l0[identity_field]):
            report["violations"].append(
                {
                    "dimension": dimension,
                    "reason": "forced_new_physical_bad_endpoint",
                    "forced_identity_revisions": [
                        _revision(identity) for identity in sorted(forced_identities)
                    ],
                }
            )
        baseline_bindings: dict[tuple[Any, ...], dict[str, set[int]]] = {}
        for record in baseline_l0[record_field]:
            binding = baseline_bindings.setdefault(
                tuple(record["identity"]),
                {"boundary": set(), "witness": set()},
            )
            binding["boundary"].update(record["boundary_roots"])
            binding["witness"].update(record["witness_roots"])
        for record in records[dimension]:
            binding = baseline_bindings.get(tuple(record["identity"]))
            if binding is None:
                continue
            if not record["boundary_roots"].issubset(binding["boundary"]):
                report["violations"].append(
                    {
                        "dimension": dimension,
                        "reason": "forced_physical_endpoint_boundary_binding_moved",
                        "identity_revision": record["identity_revision"],
                    }
                )
            if not record["witness_roots"].issubset(binding["witness"]):
                report["violations"].append(
                    {
                        "dimension": dimension,
                        "reason": "forced_extreme_witness_binding_moved",
                        "identity_revision": record["identity_revision"],
                    }
                )
    report.update(
        bound_proved=True,
        reason=(
            "forced_L0_prefix_already_violates_final_no_transfer_gate"
            if report["violations"]
            else "forced_L0_prefix_lower_bound_does_not_prove_rejection"
        ),
        pruned_by_safe_l0_endpoint_bound=bool(report["violations"]),
    )
    return report


@checkpointed_step('r2_materialization')
def _materialize_suffix(
    state: _State,
    *,
    canonical_l0: Sequence[Mapping[str, Any]],
    changed_level: int,
    replacement_prefix: Prefix,
    symbol: str,
    target_level: int,
    classify_level: Callable[..., dict[str, Any]],
) -> tuple[_State | None, dict[str, Any]]:
    # Prefix coordinates are level-local.  A changed lower partition can
    # renumber or regroup every higher formal input, so never replay a stale
    # higher prefix merely because its integers still validate.  Later phases
    # reselect those levels from their newly captured frontiers.
    overrides = {
        number: prefix
        for number, prefix in state.overrides.items()
        if number < changed_level
    }
    overrides[changed_level] = replacement_prefix
    kept_levels = list(state.levels[:changed_level])
    kept_frontiers = {
        f"L{number}": dict(state.frontiers[f"L{number}"])
        for number in range(changed_level)
        if f"L{number}" in state.frontiers
    }
    rows = (
        [dict(row) for row in canonical_l0]
        if changed_level == 0
        else list(kept_levels[-1].get("formal_next_segments") or [])
    )
    rebuilt: list[dict[str, Any]] = []
    rebuilt_frontiers: dict[str, dict[str, Any]] = {}
    applied_levels: set[int] = set()
    rejection: dict[str, Any] = {
        "changed_level": f"L{changed_level}",
        "selection_prefix": [list(edge) for edge in replacement_prefix],
    }
    for number in range(changed_level, target_level):
        if not rows:
            break
        level = f"L{number}"
        if not joint_cold_full_selection_allowed(rows, level):
            rejection.update(
                status="rejected",
                reason="rebuilt_level_is_not_verified_unpartitioned_full_scope",
                rejected_level=level,
            )
            return None, rejection
        frontier: dict[str, Any] = {}
        try:
            with ExitStack() as stack:
                stack.enter_context(capture_completion_frontier(level, frontier))
                prefix = overrides.get(number)
                if prefix is not None:
                    stack.enter_context(use_completion_selection_prefix(level, prefix))
                    applied_levels.add(number)
                entry = classify_level(rows, symbol=symbol, level_name=level)
        except RuntimeError as error:
            if not _known_selection_rejection(error):
                raise
            rejection.update(
                status="rejected",
                reason="canonical_selection_gate_rejected",
                rejected_level=level,
                error=str(error),
            )
            return None, rejection
        hard_clean, evidence = entry_hard_clean(entry)
        if not hard_clean:
            rejection.update(
                status="rejected",
                reason="original_hard_clean_gate_failed",
                rejected_level=level,
                hard_evidence=evidence,
            )
            return None, rejection
        rebuilt.append(entry)
        rebuilt_frontiers[level] = frontier
        rows = list(
            entry.get(
                "formal_next_segments"
                if is_uniform_whole_priority(entry["payload"])
                else "next_segments"
            )
            or []
        )
    unapplied = sorted(
        number
        for number in overrides
        if number >= changed_level and number not in applied_levels
    )
    if unapplied:
        rejection.update(
            status="rejected",
            reason="stored_selection_prefix_level_not_reached",
            unapplied_levels=[f"L{number}" for number in unapplied],
        )
        return None, rejection
    levels = [*kept_levels, *rebuilt]
    frontiers = {**kept_frontiers, **rebuilt_frontiers}
    metrics = _chain_metrics(levels)
    if not (
        metrics["all_hard_clean"]
        and metrics["all_unit_root_exact_once"]
        and metrics["all_formal_projection_root_exact"]
        and metrics["chain_links_exact"]
        and metrics["chain_geometry_exact"]
    ):
        rejection.update(
            status="rejected",
            reason="root_mapping_or_projection_exact_once_failed",
            metrics=_public_chain_metrics(metrics),
        )
        return None, rejection
    lineage = [
        *state.lineage,
        {
            "changed_level": f"L{changed_level}",
            "selection_prefix": [list(edge) for edge in replacement_prefix],
        },
    ]
    materialized = _State(
        state_id=_chain_signature(levels),
        levels=levels,
        frontiers=frontiers,
        overrides=overrides,
        metrics=metrics,
        lineage=lineage,
    )
    rejection.update(
        status="accepted_intermediate_legal_chain",
        state_id=materialized.state_id,
        rebuilt_levels=[str(entry.get("level")) for entry in rebuilt],
    )
    return materialized, rejection


def _objective_vector(state: _State, target_level: int) -> tuple[int, ...]:
    values: list[int] = []
    for number in range(target_level):
        level = state.metrics["levels"].get(f"L{number}")
        if level is None:
            values.extend((10**9, 10**9, 10**9, 10**9, 10**9, 10**9, 10**9))
            continue
        values.extend(
            (
                int(level["full_failure_count"]),
                int(level["same_failure_count"]),
                int(level["projection_hidden_count"]),
                len(level["full_bad_roots"]),
                len(level["same_bad_roots"]),
                -len(level["formal_roots"]),
                len(level["pending_roots"])
                + len(level["historical_roots"])
                + len(level["blocked_roots"]),
            )
        )
    return tuple(values)


def _dominates(left: _State, right: _State, target_level: int) -> bool:
    left_vector = _objective_vector(left, target_level)
    right_vector = _objective_vector(right, target_level)
    return all(a <= b for a, b in zip(left_vector, right_vector)) and any(
        a < b for a, b in zip(left_vector, right_vector)
    )


def _retain_beam(
    states: Sequence[_State], *, width: int, target_level: int
) -> tuple[list[_State], dict[str, Any]]:
    unique: dict[str, _State] = {}
    for state in states:
        unique.setdefault(state.state_id, state)
    values = list(unique.values())
    nondominated = [
        state
        for state in values
        if not any(
            other.state_id != state.state_id
            and _dominates(other, state, target_level)
            for other in values
        )
    ]
    baseline = next((state for state in values if state.is_baseline), None)
    ordered = sorted(
        nondominated,
        key=lambda state: (
            _objective_vector(state, target_level),
            len(state.overrides),
            tuple(sorted(state.overrides)),
            state.state_id,
        ),
    )
    retained: list[_State] = []
    if baseline is not None:
        retained.append(baseline)
    dominated = sorted(
        (
            state for state in values
            if state not in nondominated and not state.is_baseline
        ),
        key=lambda state: (
            tuple(sorted(state.overrides)),
            _objective_vector(state, target_level),
            state.state_id,
        ),
    )
    reserved_diverse_slots = 1 if dominated and width - len(retained) > 0 else 0
    nondominated_first_limit = max(
        0, width - len(retained) - reserved_diverse_slots
    )
    nondominated_added = 0
    for state in ordered:
        if state.state_id not in {item.state_id for item in retained}:
            retained.append(state)
            nondominated_added += 1
        if nondominated_added >= nondominated_first_limit:
            break
    # Joint repair can require one temporarily dominated legal branch. Reserve
    # one slot whenever such a branch exists; do not let five nondominated
    # states silently turn the beam back into greedy per-level selection.
    if reserved_diverse_slots:
        retained.append(dominated[0])
    if len(retained) < width:
        remaining = [
            state for state in [*ordered, *dominated]
            if state.state_id not in {item.state_id for item in retained}
        ]
        seen_shapes = {tuple(sorted(state.overrides)) for state in retained}
        for state in remaining:
            shape = tuple(sorted(state.overrides))
            if shape in seen_shapes and len(remaining) > width:
                continue
            retained.append(state)
            seen_shapes.add(shape)
            if len(retained) >= width:
                break
    return retained[:width], {
        "input_state_count": len(states),
        "unique_state_count": len(values),
        "nondominated_state_count": len(nondominated),
        "retained_state_count": min(width, len(retained)),
        "reserved_temporarily_dominated_slot_used": bool(
            reserved_diverse_slots
        ),
        "temporarily_dominated_retained_count": sum(
            state not in nondominated for state in retained
        ),
    }


def _final_gate(
    candidate: _State, baseline: _State, target_level: int
) -> dict[str, Any]:
    reasons: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []
    if not (
        candidate.metrics["all_hard_clean"]
        and candidate.metrics["all_unit_root_exact_once"]
        and candidate.metrics["all_formal_projection_root_exact"]
        and candidate.metrics["chain_links_exact"]
        and candidate.metrics["chain_geometry_exact"]
    ):
        reasons.append({"reason": "candidate_chain_not_hard_clean_and_root_exact"})
    baseline_l0 = baseline.metrics["levels"].get("L0")
    candidate_l0 = candidate.metrics["levels"].get("L0")
    if baseline_l0 is None or candidate_l0 is None:
        reasons.append({"reason": "missing_L0_metrics"})
    elif candidate_l0["input_counter"] != baseline_l0["input_counter"]:
        reasons.append({"reason": "L0_source_root_multiset_changed"})

    for number in range(target_level):
        level = f"L{number}"
        before = baseline.metrics["levels"].get(level)
        after = candidate.metrics["levels"].get(level)
        if before is None:
            if after is not None and (
                after["same_failure_count"]
                or after["full_failure_count"]
                or after["projection_hidden_count"]
            ):
                reasons.append(
                    {"level": level, "reason": "new_level_introduced_endpoint_defect"}
                )
            elif after is not None:
                improvements.append({"level": level, "kind": "new_clean_level"})
            continue
        if after is None:
            reasons.append({"level": level, "reason": "baseline_level_disappeared"})
            continue
        if number > 0 and not after["input_roots"].issuperset(before["input_roots"]):
            reasons.append({"level": level, "reason": "upper_input_root_coverage_decreased"})
        for field, reason in (
            ("complete_roots", "completed_root_coverage_decreased"),
            ("formal_roots", "formal_root_coverage_decreased"),
        ):
            if not after[field].issuperset(before[field]):
                reasons.append({"level": level, "reason": reason})
            elif after[field] > before[field]:
                improvements.append({"level": level, "kind": reason.replace("decreased", "increased")})
        for field, reason in (
            ("pending_roots", "old_domain_root_moved_to_pending"),
            ("historical_roots", "old_domain_root_moved_to_historical_prefix"),
            ("blocked_roots", "old_domain_root_moved_to_blocked_unit"),
        ):
            newly_hidden_old = (after[field] - before[field]) & before["input_roots"]
            if newly_hidden_old:
                reasons.append(
                    {
                        "level": level,
                        "reason": reason,
                        "root_count": len(newly_hidden_old),
                        "root_revision": _set_revision(newly_hidden_old),
                    }
                )
            if after[field] < before[field]:
                improvements.append({"level": level, "kind": f"{field}_reduced"})
        for field, reason in (
            ("same_bad_roots", "same_level_bad_roots_moved_or_added"),
            ("full_bad_roots", "full_source_bad_roots_moved_or_added"),
        ):
            if not after[field].issubset(before[field]):
                reasons.append({"level": level, "reason": reason})
            elif after[field] < before[field]:
                improvements.append({"level": level, "kind": f"{field}_reduced"})
        for dimension in (
            "same_start",
            "same_end",
            "full_start",
            "full_end",
        ):
            root_field = f"{dimension}_bad_roots"
            count_field = f"{dimension}_failure_count"
            if not after[root_field].issubset(before[root_field]):
                reasons.append(
                    {
                        "level": level,
                        "reason": f"{dimension}_bad_roots_moved_or_added",
                    }
                )
            elif after[root_field] < before[root_field]:
                improvements.append(
                    {"level": level, "kind": f"{root_field}_reduced"}
                )
            if after[count_field] > before[count_field]:
                reasons.append(
                    {
                        "level": level,
                        "reason": f"{count_field}_increased",
                    }
                )
            elif after[count_field] < before[count_field]:
                improvements.append(
                    {"level": level, "kind": f"{count_field}_reduced"}
                )
            identity_field = f"{dimension}_bad_endpoint_identities"
            record_field = f"{dimension}_bad_endpoint_records"
            if not after[identity_field].issubset(before[identity_field]):
                reasons.append(
                    {
                        "level": level,
                        "reason": f"{dimension}_new_physical_bad_endpoint",
                    }
                )
            elif after[identity_field] < before[identity_field]:
                improvements.append(
                    {
                        "level": level,
                        "kind": f"{dimension}_physical_bad_endpoint_removed",
                    }
                )
            before_bindings: dict[tuple[Any, ...], dict[str, set[int]]] = {}
            for record in before[record_field]:
                binding = before_bindings.setdefault(
                    tuple(record["identity"]),
                    {"boundary": set(), "witness": set()},
                )
                binding["boundary"].update(record["boundary_roots"])
                binding["witness"].update(record["witness_roots"])
            for record in after[record_field]:
                identity = tuple(record["identity"])
                binding = before_bindings.get(identity)
                if binding is None:
                    continue
                if not record["boundary_roots"].issubset(binding["boundary"]):
                    reasons.append(
                        {
                            "level": level,
                            "reason": f"{dimension}_physical_endpoint_boundary_binding_moved",
                            "identity_revision": record["identity_revision"],
                        }
                    )
                if not record["witness_roots"].issubset(binding["witness"]):
                    reasons.append(
                        {
                            "level": level,
                            "reason": f"{dimension}_extreme_witness_binding_moved",
                            "identity_revision": record["identity_revision"],
                        }
                    )
        for field, reason in (
            ("same_failure_count", "same_level_failure_count_increased"),
            ("full_failure_count", "full_source_failure_count_increased"),
            ("projection_hidden_count", "projection_hidden_count_increased"),
        ):
            if after[field] > before[field]:
                reasons.append({"level": level, "reason": reason})
            elif after[field] < before[field]:
                improvements.append({"level": level, "kind": f"{field}_reduced"})
    return {
        "eligible": not reasons and bool(improvements),
        "no_transfer_passed": not reasons,
        "strict_improvement": bool(improvements),
        "rejection_reasons": reasons,
        "improvements": improvements,
    }


def _phase_plan(target_level: int, maximum: int) -> list[dict[str, Any]]:
    # Cheap upper levels run first; after bounded L0 exploration they run again
    # so new lower projections can participate in L1->L2->L3 combinations.
    template = [(1, 8), (2, 8), (3, 4), (0, 6), (1, 8), (2, 8), (3, 6)]
    available = [(level, weight) for level, weight in template if level < target_level]
    if not available or maximum <= 0:
        return []
    total_weight = sum(weight for _level, weight in available)
    raw = [maximum * weight / total_weight for _level, weight in available]
    budgets = [max(1, int(value)) for value in raw]
    while sum(budgets) > maximum:
        candidates = [idx for idx, value in enumerate(budgets) if value > 1]
        if not candidates:
            break
        index = max(candidates, key=lambda idx: (budgets[idx] - raw[idx], budgets[idx]))
        budgets[index] -= 1
    while sum(budgets) < maximum:
        index = max(range(len(raw)), key=lambda idx: (raw[idx] - budgets[idx], -idx))
        budgets[index] += 1
    return [
        {"phase": position + 1, "level_number": level, "budget": budget}
        for position, ((level, _weight), budget) in enumerate(zip(available, budgets))
    ]


def select_joint_full_history_chain(
    canonical_l0: Sequence[Mapping[str, Any]],
    baseline_levels: Sequence[Mapping[str, Any]],
    baseline_frontiers: Mapping[str, Mapping[str, Any]],
    *,
    symbol: str,
    target_level: int,
    classify_level: Callable[..., dict[str, Any]],
    beam_width: int = DEFAULT_BEAM_WIDTH,
    max_materializations: int = DEFAULT_MAX_MATERIALIZATIONS,
    soft_time_budget_seconds: float = DEFAULT_SOFT_TIME_BUDGET_SECONDS,
) -> dict[str, Any]:
    """Search a finite legal frontier and return either an improvement or baseline."""
    started = monotonic()
    replay_offset = replayed_seconds()
    checkpoint_overhead_offset = checkpoint_overhead_seconds()
    runtime_check('r2_prepare')
    baseline_level_list = [dict(entry) for entry in baseline_levels]
    baseline_metrics = _chain_metrics(baseline_level_list)
    baseline = _State(
        state_id=_chain_signature(baseline_level_list),
        levels=baseline_level_list,
        frontiers={key: dict(value) for key, value in baseline_frontiers.items()},
        overrides={},
        metrics=baseline_metrics,
        lineage=[],
        is_baseline=True,
    )
    report: dict[str, Any] = {
        "schema_version": "joint_endpoint_selection_v1",
        "policy": "bounded_verified_unpartitioned_current_legal_graph_joint_endpoint_selection",
        "search_is_exhaustive": False,
        "search_scope": (
            "current_frontier_v52_root_top8_current_v39_and_bounded_strict_local_"
            "replacement_then_canonical_prefix_revalidation"
        ),
        "manual_coordinates_or_symbol_targets_used": False,
        "qualification_or_hard_gate_changed": False,
        "canonical_classifier_reused": True,
        "independent_audit_reused": True,
        "baseline_state_id": baseline.state_id,
        "baseline_metrics": _public_chain_metrics(baseline.metrics),
        "budgets": {
            "beam_width": int(beam_width),
            "max_materializations": int(max_materializations),
            "soft_time_budget_seconds": float(soft_time_budget_seconds),
            "max_proposals_per_state_level": DEFAULT_MAX_PROPOSALS_PER_STATE_LEVEL,
            "local_focus_limit": DEFAULT_LOCAL_FOCUS_LIMIT,
            "local_path_limit": DEFAULT_LOCAL_PATH_LIMIT,
            "local_node_cap": DEFAULT_LOCAL_NODE_CAP,
        },
        "phases": [],
        "attempts": [],
        "final_candidates": [],
    }
    if not baseline_levels:
        report.update(status="baseline_retained", reason="baseline_has_no_levels")
        return {"levels": baseline_level_list, "frontiers": baseline.frontiers, "report": report}
    if not joint_cold_full_selection_allowed(canonical_l0, "L0"):
        report.update(
            status="baseline_retained",
            reason="not_verified_unpartitioned_full_history_scope",
        )
        return {"levels": baseline_level_list, "frontiers": baseline.frontiers, "report": report}
    if any(
        (entry.get("payload", {}).get("rules") or {}).get("endpoint_policy")
        != "legacy_compatible"
        for entry in baseline_levels
    ):
        report.update(
            status="baseline_retained", reason="endpoint_policy_is_not_legacy_compatible"
        )
        return {"levels": baseline_level_list, "frontiers": baseline.frontiers, "report": report}

    beam = [baseline]
    all_states: dict[str, _State] = {baseline.state_id: baseline}
    evaluation_cache: dict[
        str, tuple[_State | None, dict[str, Any]]
    ] = {}
    strict_local_enumeration_cache: dict[str, dict[str, Any]] = {}
    total_evaluated = 0
    soft_budget_exceeded = False
    generated_by_level: Counter[str] = Counter()
    evaluated_by_level: Counter[str] = Counter()
    phase_plan = _phase_plan(target_level, max_materializations)
    for phase_spec in phase_plan:
        runtime_check('r2_phase_' + str(phase_spec['phase']))
        phase_started = monotonic()
        number = int(phase_spec["level_number"])
        level = f"L{number}"
        budget = int(phase_spec["budget"])
        if total_evaluated >= max_materializations:
            report["phases"].append(
                {
                    **phase_spec,
                    "level": level,
                    "generated": None,
                    "evaluated": 0,
                    "zero_run": True,
                    "truncated": True,
                    "not_explored_due_to_global_materialization_cap": True,
                    "elapsed_seconds": monotonic() - phase_started,
                }
            )
            continue
        proposal_lists: list[tuple[_State, list[dict[str, Any]], dict[str, Any]]] = []
        generation_reports = []
        nonbaseline_states = [state for state in beam if not state.is_baseline]
        if nonbaseline_states:
            offset = (int(phase_spec["phase"]) - 1) % len(nonbaseline_states)
            nonbaseline_states = (
                nonbaseline_states[offset:] + nonbaseline_states[:offset]
            )
        search_states = [
            *nonbaseline_states,
            *(state for state in beam if state.is_baseline),
        ]
        for state in search_states:
            proposals, generation = _proposals_for_state_level(
                state,
                number,
                max_proposals=DEFAULT_MAX_PROPOSALS_PER_STATE_LEVEL,
                enumeration_cache=strict_local_enumeration_cache,
            )
            proposal_lists.append((state, proposals, generation))
            generation_reports.append(
                {"state_id": state.state_id, **generation}
            )
            generated_by_level[level] += len(proposals)
        raw_tasks: list[tuple[_State, dict[str, Any]]] = []
        max_length = max((len(items) for _state, items, _report in proposal_lists), default=0)
        for position in range(max_length):
            for state, proposals, _generation in proposal_lists:
                if position < len(proposals):
                    raw_tasks.append((state, proposals[position]))
        generated = len(raw_tasks)
        tasks: list[tuple[_State, dict[str, Any], str]] = []
        seen_phase_keys: set[str] = set()
        cached_states: list[_State] = []
        duplicate_skipped = cached_reused = 0
        for state, proposal in raw_tasks:
            task_key = _task_key(
                state, number, proposal["prefix"], canonical_l0
            )
            if task_key in seen_phase_keys:
                duplicate_skipped += 1
                continue
            seen_phase_keys.add(task_key)
            if task_key in evaluation_cache:
                duplicate_skipped += 1
                cached_candidate, cached_attempt = evaluation_cache[task_key]
                if cached_candidate is not None:
                    cached_states.append(cached_candidate)
                    cached_reused += 1
                report["attempts"].append(
                    {
                        "phase": int(phase_spec["phase"]),
                        "changed_level": level,
                        "strategy": proposal["strategy"],
                        "source_state_id": state.state_id,
                        "task_key": task_key,
                        "status": "cached_legal_chain_reused"
                        if cached_candidate is not None
                        else "cached_rejection_skipped",
                        "cached_original_status": cached_attempt.get("status"),
                        "cached_original_reason": cached_attempt.get("reason"),
                    }
                )
                continue
            tasks.append((state, proposal, task_key))
        phase_limit = min(
            budget,
            len(tasks),
            max_materializations - total_evaluated,
        )
        if monotonic() - started - (checkpoint_overhead_seconds() - checkpoint_overhead_offset) + replayed_seconds() - replay_offset > soft_time_budget_seconds and phase_limit:
            yield_selector_budget('r2:' + baseline.state_id, 'r2_soft_budget_boundary')
            # Retain fair phases only in a newly granted execution slice.
            phase_limit = 1
            soft_budget_exceeded = True
        accepted_states: list[_State] = list(cached_states)
        rejected_count = 0
        phase_evaluated = 0
        safe_l0_pruned_count = 0
        for state, proposal, task_key in tasks:
            if phase_evaluated >= phase_limit:
                break
            if (
                phase_evaluated > 0
                and monotonic() - started - (checkpoint_overhead_seconds() - checkpoint_overhead_offset) + replayed_seconds() - replay_offset > soft_time_budget_seconds
            ):
                soft_budget_exceeded = True
                break
            if number == 0:
                safe_bound = _safe_l0_forced_prefix_endpoint_bound(
                    state, proposal["prefix"], baseline
                )
                if safe_bound["pruned_by_safe_l0_endpoint_bound"]:
                    safe_l0_pruned_count += 1
                    attempt = {
                        "phase": int(phase_spec["phase"]),
                        "changed_level": level,
                        "strategy": proposal["strategy"],
                        "source_state_id": state.state_id,
                        "focus_interval": proposal.get("focus_interval"),
                        "proof_mode": proposal.get("proof_mode"),
                        "trigger_level": proposal.get("trigger_level"),
                        "trigger_kind": proposal.get("trigger_kind"),
                        "task_key": task_key,
                        "status": "pruned_by_safe_l0_endpoint_bound",
                        "reason": safe_bound["reason"],
                        "safe_l0_endpoint_bound": safe_bound,
                    }
                    evaluation_cache[task_key] = (None, dict(attempt))
                    report["attempts"].append(attempt)
                    continue
            candidate, attempt = _materialize_suffix(
                state,
                canonical_l0=canonical_l0,
                changed_level=number,
                replacement_prefix=proposal["prefix"],
                symbol=symbol,
                target_level=target_level,
                classify_level=classify_level,
            )
            total_evaluated += 1
            phase_evaluated += 1
            evaluated_by_level[level] += 1
            attempt.update(
                phase=int(phase_spec["phase"]),
                strategy=proposal["strategy"],
                source_state_id=state.state_id,
                focus_interval=proposal.get("focus_interval"),
                proof_mode=proposal.get("proof_mode"),
                trigger_level=proposal.get("trigger_level"),
                trigger_kind=proposal.get("trigger_kind"),
                task_key=task_key,
            )
            evaluation_cache[task_key] = (candidate, dict(attempt))
            report["attempts"].append(attempt)
            if candidate is None:
                rejected_count += 1
                continue
            candidate.lineage[-1].update(
                strategy=proposal["strategy"],
                phase=int(phase_spec["phase"]),
                focus_interval=proposal.get("focus_interval"),
                proof_mode=proposal.get("proof_mode"),
                trigger_level=proposal.get("trigger_level"),
                trigger_kind=proposal.get("trigger_kind"),
            )
            if candidate.state_id not in all_states:
                all_states[candidate.state_id] = candidate
                accepted_states.append(candidate)
        beam, retention = _retain_beam(
            [*beam, *accepted_states], width=beam_width, target_level=target_level
        )
        report["phases"].append(
            {
                **phase_spec,
                "level": level,
                "generated": generated,
                "unique_unevaluated_generated": len(tasks),
                "evaluated": phase_evaluated,
                "zero_run": bool(len(tasks) and phase_evaluated == 0),
                "all_generated_served_from_cache": bool(
                    generated and not tasks
                ),
                "truncated": len(tasks) > phase_evaluated,
                "accepted_intermediate_legal_chain_count": len(accepted_states),
                "duplicate_skipped": duplicate_skipped,
                "cached_legal_chain_reused": cached_reused,
                "pruned_by_safe_l0_endpoint_bound": safe_l0_pruned_count,
                "rejected_count": rejected_count,
                "generation": generation_reports,
                "state_search_order": [state.state_id for state in search_states],
                "beam_retention": retention,
                "elapsed_seconds": monotonic() - phase_started,
            }
        )

    final_eligible: list[tuple[_State, dict[str, Any]]] = []
    for state in all_states.values():
        runtime_check('r2_final_gate')
        gate = _final_gate(state, baseline, target_level)
        report["final_candidates"].append(
            {
                "state_id": state.state_id,
                "is_baseline": state.is_baseline,
                "changed_levels": [f"L{number}" for number in sorted(state.overrides)],
                "lineage": state.lineage,
                "gate": gate,
                "objective_vector": list(_objective_vector(state, target_level)),
            }
        )
        if gate["eligible"]:
            final_eligible.append((state, gate))
    final_eligible.sort(
        key=lambda item: (
            _objective_vector(item[0], target_level),
            -sum(
                len(item[0].metrics["levels"][level]["formal_roots"])
                for level in item[0].metrics["levels"]
            ),
            len(item[0].overrides),
            item[0].state_id,
        )
    )
    chosen = final_eligible[0][0] if final_eligible else baseline
    chosen_gate = final_eligible[0][1] if final_eligible else _final_gate(
        baseline, baseline, target_level
    )
    residual_by_level = {
        level: {
            "same_start": int(metrics["same_start_failure_count"]),
            "same_end": int(metrics["same_end_failure_count"]),
            "full_start": int(metrics["full_start_failure_count"]),
            "full_end": int(metrics["full_end_failure_count"]),
        }
        for level, metrics in chosen.metrics["levels"].items()
    }
    residual_full_source_endpoint_defect_count = sum(
        value["full_start"] + value["full_end"]
        for value in residual_by_level.values()
    )
    residual_same_level_endpoint_defect_count = sum(
        value["same_start"] + value["same_end"]
        for value in residual_by_level.values()
    )
    has_remaining_endpoint_defects = bool(
        residual_full_source_endpoint_defect_count
        or residual_same_level_endpoint_defect_count
    )
    report.update(
        status="selected_strict_improvement" if final_eligible else "baseline_retained",
        reason=(
            "strict_no_transfer_improvement_selected"
            if final_eligible
            else "bounded_search_found_no_strict_no_transfer_improvement"
        ),
        improvement_found=bool(final_eligible),
        target_not_solved=has_remaining_endpoint_defects,
        has_remaining_endpoint_defects=has_remaining_endpoint_defects,
        residual_endpoint_defect_count=(
            residual_full_source_endpoint_defect_count
        ),
        residual_full_source_endpoint_defect_count=(
            residual_full_source_endpoint_defect_count
        ),
        residual_same_level_endpoint_defect_count=(
            residual_same_level_endpoint_defect_count
        ),
        residual_endpoint_defects_by_level=residual_by_level,
        target_status_reason=(
            "selected_or_baseline_chain_still_has_real_endpoint_failures"
            if has_remaining_endpoint_defects
            else "selected_or_baseline_chain_has_no_remaining_real_endpoint_failures"
        ),
        selected_state_id=chosen.state_id,
        selected_changed_levels=[f"L{number}" for number in sorted(chosen.overrides)],
        selected_lineage=chosen.lineage,
        selected_final_gate=chosen_gate,
        selected_metrics=_public_chain_metrics(chosen.metrics),
        generated_by_level=dict(generated_by_level),
        evaluated_by_level=dict(evaluated_by_level),
        total_generated=sum(generated_by_level.values()),
        total_evaluated=total_evaluated,
        duplicate_task_skipped=sum(
            int(phase.get("duplicate_skipped") or 0)
            for phase in report["phases"]
        ),
        pruned_by_safe_l0_endpoint_bound=sum(
            int(phase.get("pruned_by_safe_l0_endpoint_bound") or 0)
            for phase in report["phases"]
        ),
        strict_local_enumeration_cache_entry_count=len(
            strict_local_enumeration_cache
        ),
        strict_local_enumeration_cache_hit_count=sum(
            int(generation.get("strict_local_enumeration_cache_hits") or 0)
            for phase in report["phases"]
            for generation in phase.get("generation") or []
        ),
        strict_local_enumeration_cache_miss_count=sum(
            int(generation.get("strict_local_enumeration_cache_misses") or 0)
            for phase in report["phases"]
            for generation in phase.get("generation") or []
        ),
        materialization_budget_exhausted=total_evaluated >= max_materializations,
        soft_time_budget_exceeded_between_candidates=soft_budget_exceeded,
        elapsed_seconds=monotonic() - started,
        finite_search_limitations=(
            "bounded beam and local graph windows; not a global exhaustive joint search"
        ),
    )
    return {"levels": chosen.levels, "frontiers": chosen.frontiers, "report": report}


__all__ = [
    "joint_cold_full_selection_allowed",
    "select_joint_full_history_chain",
]
