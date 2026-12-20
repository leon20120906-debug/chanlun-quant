"""Strict real-endpoint screening for task-local completion selection.

This module changes selection only.  It never manufactures a completion edge,
changes an endpoint, substitutes a source envelope for p1/p2, or promotes a
pending unit.  All candidate edges must already exist in the classifier's
``completed_edges`` frontier.

Two independent endpoint claims are reported:

* ``same_level`` proves the first p1 and last p2 are the directional extrema
  of the members' finite p1/p2 vertices.
* ``full_source`` additionally requires every member to expose finite ``low``
  and ``high`` values and proves those same endpoints against that complete
  source envelope.  Missing envelopes are failures; p1/p2 are never used as a
  fallback.

The strict graph and local enumerator preserve the captured classification
head, alternating direction, contiguous coverage, and the selected path
outside the requested focus window.  Materialization sends every proposal
back through the original prefix selector and hard-clean audit, then follows
formal projections only through L4 (classification stops at L3).
"""
from __future__ import annotations

from collections import defaultdict, deque
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
from math import isfinite
from time import monotonic
from typing import Any, Callable, Iterator, Mapping, Sequence

from .deferred_completion_selection import (
    capture_completion_frontier,
    use_completion_selection_prefix,
)
from .l0_whole_priority import EPSILON
from .recursive_deferred_refinement import (
    cold_unfrozen_selection_allowed,
    entry_hard_clean,
)
from .search_runtime import (
    RuntimeBudgetIncomplete,
    checkpoint_overhead_seconds,
    current_search_runtime,
    runtime_check,
)


_DIRECTIONS = {"up", "down"}
_PROOF_MODES = {"same_level", "full_source"}
_ENDPOINT_PROOF_INDEX: ContextVar[dict[str, Any] | None] = ContextVar(
    "endpoint_proof_index", default=None
)


def _canonical_revision(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + sha256(encoded).hexdigest()


@contextmanager
def use_endpoint_proof_index(
    *,
    input_revision: str,
    frontier_revision: str,
    rule_version: str,
    endpoint_policy: str,
    scope_revision: str,
) -> Iterator[None]:
    """Reuse endpoint geometry proofs inside one explicitly bound search run.

    The cache is process-local and context-local.  Supplied search identities
    are part of every key, while the actual source rows and complete frontier
    are independently hashed before lookup.  The index contains geometry
    proofs only; candidate qualification, classification, audits and
    publication state are deliberately outside this cache.
    """
    identity = {
        "input_revision": str(input_revision).strip(),
        "frontier_revision": str(frontier_revision).strip(),
        "rule_version": str(rule_version).strip(),
        "endpoint_policy": str(endpoint_policy).strip(),
        "scope_revision": str(scope_revision).strip(),
    }
    missing = [key for key, value in identity.items() if not value]
    if missing:
        raise ValueError(
            "endpoint_proof_index_identity_missing:" + ",".join(sorted(missing))
        )
    state = {
        "identity": identity,
        "cache": {},
        "diagnostics": {
            "schema_version": "endpoint_proof_index_diagnostics_v1",
            "scope_identity": dict(identity),
            "lookup_count": 0,
            "hit_count": 0,
            "miss_count": 0,
            "proof_build_count": 0,
            "proof_edge_count": 0,
            "proof_build_seconds": 0.0,
            "lookup_seconds": 0.0,
            "cache_entry_count": 0,
        },
    }
    token = _ENDPOINT_PROOF_INDEX.set(state)
    try:
        yield
    finally:
        _ENDPOINT_PROOF_INDEX.reset(token)


def endpoint_proof_index_diagnostics() -> dict[str, Any] | None:
    """Return a snapshot of the active proof-only cache diagnostics."""
    state = _ENDPOINT_PROOF_INDEX.get()
    if state is None:
        return None
    diagnostics = dict(state["diagnostics"])
    diagnostics["cache_entry_count"] = len(state["cache"])
    return diagnostics


def _level_number(level: str) -> int:
    value = str(level).upper()
    if len(value) != 2 or value[0] != "L" or not value[1].isdigit():
        raise ValueError(f"invalid level: {level!r}")
    number = int(value[1])
    if not 0 <= number <= 3:
        raise ValueError("base_level must be between L0 and L3; L4 cannot create L5")
    return number


def _edge(raw: Mapping[str, Any]) -> dict[str, Any]:
    direction = str(raw.get("direction") or "").lower()
    return {
        "start_seg_idx": int(raw["start_seg_idx"]),
        "end_seg_idx": int(raw["end_seg_idx"]),
        "direction": direction,
    }


def _edge_key(raw: Mapping[str, Any]) -> tuple[int, int]:
    return int(raw["start_seg_idx"]), int(raw["end_seg_idx"])


def _edge_id(raw: Mapping[str, Any]) -> str:
    start, end = _edge_key(raw)
    return f"{start}-{end}:{str(raw.get('direction') or '').lower()}"


def _signature(path: Sequence[Mapping[str, Any]]) -> tuple[tuple[int, int], ...]:
    return tuple(_edge_key(edge) for edge in path)


def _row_map(rows: Sequence[Mapping[str, Any]]) -> dict[int, Mapping[str, Any]]:
    output: dict[int, Mapping[str, Any]] = {}
    for row in rows:
        idx = int(row["idx"])
        if idx in output:
            raise RuntimeError(f"real_endpoint_duplicate_source_idx:{idx}")
        output[idx] = row
    return output


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _close(left: float, right: float) -> bool:
    return abs(left - right) <= EPSILON


def _selected_completed(frontier: Mapping[str, Any]) -> list[dict[str, Any]]:
    path = [
        _edge(raw)
        for raw in (frontier.get("selected_path") or [])
        if raw.get("is_walk") is True
    ]
    if not path:
        raise RuntimeError("real_endpoint_frontier_has_no_selected_completed_path")
    prior: dict[str, Any] | None = None
    for edge in path:
        start, end = _edge_key(edge)
        if start > end or edge["direction"] not in _DIRECTIONS:
            raise RuntimeError("real_endpoint_invalid_selected_edge")
        if prior is not None:
            if int(prior["end_seg_idx"]) + 1 != start:
                raise RuntimeError("real_endpoint_selected_path_not_contiguous")
            if prior["direction"] == edge["direction"]:
                raise RuntimeError("real_endpoint_selected_path_not_alternating")
        prior = edge
    head = int(frontier.get("domain_start_seg_idx", path[0]["start_seg_idx"]))
    if path[0]["start_seg_idx"] != head:
        raise RuntimeError("real_endpoint_selected_path_moved_classification_head")
    return path


def _extreme_witnesses(
    members: Sequence[Mapping[str, Any]], key: str, expected: float
) -> list[dict[str, Any]]:
    witnesses = []
    for row in members:
        value = _finite(row.get(key))
        if value is not None and _close(value, expected):
            witnesses.append(
                {
                    "idx": int(row["idx"]),
                    "t1": row.get("t1"),
                    "t2": row.get("t2"),
                    "field": key,
                    "value": value,
                }
            )
    return witnesses


def _vertex_witnesses(
    members: Sequence[Mapping[str, Any]], expected: float
) -> list[dict[str, Any]]:
    witnesses = []
    for row in members:
        for key in ("p1", "p2"):
            value = _finite(row.get(key))
            if value is not None and _close(value, expected):
                witnesses.append(
                    {
                        "idx": int(row["idx"]),
                        "t1": row.get("t1"),
                        "t2": row.get("t2"),
                        "field": key,
                        "value": value,
                    }
                )
    return witnesses


def prove_edge_real_endpoints(
    rows: Sequence[Mapping[str, Any]],
    edge: Mapping[str, Any],
    *,
    _rows_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Rebuild both endpoint proofs from the supplied source rows.

    The function is intentionally independent of stored edge prices and proof
    text.  It does not itself claim that ``edge`` is legal; callers construct
    selectable graphs only from a captured ``completed_edges`` frontier.
    """
    runtime_check("endpoint_proof_edge")
    normalized = _edge(edge)
    start, end = _edge_key(normalized)
    direction = normalized["direction"]
    # Frontier screening can contain many thousands of edges.  Its caller
    # supplies one already validated index so the source rows are not rebuilt
    # once per edge.  The public two-argument form remains self-contained.
    by_idx = _rows_by_idx if _rows_by_idx is not None else _row_map(rows)
    missing_indices = [idx for idx in range(start, end + 1) if idx not in by_idx]
    members = [by_idx[idx] for idx in range(start, end + 1) if idx in by_idx]
    result: dict[str, Any] = {
        "edge": normalized,
        "member_count": len(members),
        "missing_source_indices": missing_indices,
        "same_level": {
            "start_proved": False,
            "end_proved": False,
            "both_endpoints_proved": False,
        },
        "full_source": {
            "explicit_envelope_complete": False,
            "missing_or_invalid_envelope": [],
            "start_proved": False,
            "end_proved": False,
            "both_endpoints_proved": False,
        },
        "projection_hidden_source_extreme": {"start": False, "end": False},
        "strict_same_level": False,
        "strict_full_source": False,
        "rejection_reasons": [],
    }
    if direction not in _DIRECTIONS:
        result["rejection_reasons"].append("invalid_direction")
        return result
    if start > end:
        result["rejection_reasons"].append("reversed_source_interval")
        return result
    if missing_indices:
        result["rejection_reasons"].append("source_interval_has_gaps")
        return result

    vertices: list[float] = []
    invalid_vertices: list[dict[str, Any]] = []
    for row in members:
        for key in ("p1", "p2"):
            value = _finite(row.get(key))
            if value is None:
                invalid_vertices.append({"idx": int(row["idx"]), "field": key})
            else:
                vertices.append(value)
    first_p1 = _finite(members[0].get("p1")) if members else None
    last_p2 = _finite(members[-1].get("p2")) if members else None
    if invalid_vertices or first_p1 is None or last_p2 is None:
        result["same_level"]["invalid_vertices"] = invalid_vertices
        result["rejection_reasons"].append("nonfinite_same_level_vertex")
        return result

    geometric_low, geometric_high = min(vertices), max(vertices)
    expected_start = geometric_low if direction == "up" else geometric_high
    expected_end = geometric_high if direction == "up" else geometric_low
    same_start = _close(first_p1, expected_start)
    same_end = _close(last_p2, expected_end)
    result["same_level"].update(
        {
            "actual_start_p1": first_p1,
            "actual_end_p2": last_p2,
            "expected_start": expected_start,
            "expected_end": expected_end,
            "geometric_low": geometric_low,
            "geometric_high": geometric_high,
            "start_proved": same_start,
            "end_proved": same_end,
            "both_endpoints_proved": same_start and same_end,
            "start_witnesses": _vertex_witnesses(members, expected_start),
            "end_witnesses": _vertex_witnesses(members, expected_end),
        }
    )
    result["strict_same_level"] = same_start and same_end
    if not same_start:
        result["rejection_reasons"].append("same_level_start_is_not_directional_extreme")
    if not same_end:
        result["rejection_reasons"].append("same_level_end_is_not_directional_extreme")

    lows: list[float] = []
    highs: list[float] = []
    invalid_envelope: list[dict[str, Any]] = []
    for row in members:
        low, high = _finite(row.get("low")), _finite(row.get("high"))
        p1, p2 = _finite(row.get("p1")), _finite(row.get("p2"))
        envelope_contains_vertices = bool(
            low is not None
            and high is not None
            and p1 is not None
            and p2 is not None
            and low <= min(p1, p2) + EPSILON
            and high + EPSILON >= max(p1, p2)
        )
        if (
            low is None
            or high is None
            or low > high + EPSILON
            or not envelope_contains_vertices
        ):
            invalid_envelope.append(
                {
                    "idx": int(row["idx"]),
                    "low": row.get("low"),
                    "high": row.get("high"),
                    "p1": row.get("p1"),
                    "p2": row.get("p2"),
                    "contains_same_level_vertices": envelope_contains_vertices,
                }
            )
            continue
        lows.append(low)
        highs.append(high)
    envelope_complete = not invalid_envelope and len(lows) == len(members)
    result["full_source"]["explicit_envelope_complete"] = envelope_complete
    result["full_source"]["missing_or_invalid_envelope"] = invalid_envelope
    if not envelope_complete:
        result["rejection_reasons"].append("explicit_full_source_envelope_missing_or_invalid")
        return result

    source_low, source_high = min(lows), max(highs)
    source_expected_start = source_low if direction == "up" else source_high
    source_expected_end = source_high if direction == "up" else source_low
    full_start = _close(first_p1, source_expected_start)
    full_end = _close(last_p2, source_expected_end)
    result["full_source"].update(
        {
            "source_low": source_low,
            "source_high": source_high,
            "expected_start": source_expected_start,
            "expected_end": source_expected_end,
            "start_proved": full_start,
            "end_proved": full_end,
            "both_endpoints_proved": full_start and full_end,
            "start_witnesses": _extreme_witnesses(
                members, "low" if direction == "up" else "high", source_expected_start
            ),
            "end_witnesses": _extreme_witnesses(
                members, "high" if direction == "up" else "low", source_expected_end
            ),
        }
    )
    result["projection_hidden_source_extreme"] = {
        "start": same_start and not full_start,
        "end": same_end and not full_end,
    }
    result["strict_full_source"] = (
        result["strict_same_level"] and full_start and full_end
    )
    if not full_start:
        result["rejection_reasons"].append("full_source_start_is_not_directional_extreme")
    if not full_end:
        result["rejection_reasons"].append("full_source_end_is_not_directional_extreme")
    return result


def prove_entry_completed_endpoints(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Audit real endpoints for every completed walk emitted by one level."""
    payload = entry.get("payload") or {}
    rows = list(payload.get("segments") or [])
    by_idx = _row_map(rows)
    proofs = []
    for unit in payload.get("final_units") or []:
        if unit.get("unit_type") != "walk" or unit.get("completion_state") != "complete":
            continue
        proof = prove_edge_real_endpoints(rows, unit, _rows_by_idx=by_idx)
        proof["unit_id"] = unit.get("unit_id")
        proof["unit_label"] = unit.get("label") or unit.get("unit_label")
        proofs.append(proof)
    same_failures = [item for item in proofs if not item["strict_same_level"]]
    full_failures = [item for item in proofs if not item["strict_full_source"]]
    return {
        "level": entry.get("level"),
        "completed_walk_count": len(proofs),
        "strict_same_level_failure_count": len(same_failures),
        "strict_full_source_failure_count": len(full_failures),
        "projection_hidden_source_extreme_count": sum(
            bool(item["projection_hidden_source_extreme"]["start"])
            + bool(item["projection_hidden_source_extreme"]["end"])
            for item in proofs
        ),
        "proofs": proofs,
    }


def _frontier_proofs(
    rows: Sequence[Mapping[str, Any]], frontier: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    runtime_check("endpoint_proof_prepare")
    lookup_started = monotonic()
    index_state = _ENDPOINT_PROOF_INDEX.get()
    cache_key: tuple[str, ...] | None = None
    if index_state is not None:
        identity = index_state["identity"]
        # The caller's durable identities bind this cache to the search run.
        # Independent content revisions prevent a bad or stale declaration
        # from reusing proofs for different rows or a different frontier.
        actual_input_revision = _canonical_revision([dict(row) for row in rows])
        actual_frontier_revision = _canonical_revision(dict(frontier))
        runtime_check("endpoint_proof_prepare")
        cache_key = (
            identity["input_revision"],
            identity["frontier_revision"],
            identity["rule_version"],
            identity["endpoint_policy"],
            identity["scope_revision"],
            actual_input_revision,
            actual_frontier_revision,
        )
        diagnostics = index_state["diagnostics"]
        diagnostics["lookup_count"] += 1
        cached = index_state["cache"].get(cache_key)
        if cached is not None:
            diagnostics["hit_count"] += 1
            diagnostics["lookup_seconds"] += monotonic() - lookup_started
            # Cached proof records are shared read-only within this explicitly
            # immutable search scope.  Internal consumers only filter/read
            # them; qualification and audit outputs remain independently built.
            return cached[0], cached[1]
        diagnostics["miss_count"] += 1

    build_started = monotonic()
    proofs: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    rows_by_idx = _row_map(rows)
    seen: set[str] = set()
    for raw in frontier.get("completed_edges") or []:
        edge = _edge(raw)
        edge_id = _edge_id(edge)
        if edge_id in seen:
            continue
        seen.add(edge_id)
        proof = prove_edge_real_endpoints(rows, edge, _rows_by_idx=rows_by_idx)
        proof["legal_completed_frontier_edge"] = True
        proofs.append(proof)
        by_id[edge_id] = proof
    if index_state is not None and cache_key is not None:
        index_state["cache"][cache_key] = (proofs, by_id)
        diagnostics = index_state["diagnostics"]
        diagnostics["proof_build_count"] += 1
        diagnostics["proof_edge_count"] += len(proofs)
        diagnostics["proof_build_seconds"] += monotonic() - build_started
        diagnostics["lookup_seconds"] += monotonic() - lookup_started
        diagnostics["cache_entry_count"] = len(index_state["cache"])
    return proofs, by_id


def _proof_passes(proof: Mapping[str, Any], proof_mode: str) -> bool:
    if proof_mode == "same_level":
        return proof.get("strict_same_level") is True
    if proof_mode == "full_source":
        return proof.get("strict_full_source") is True
    raise ValueError(f"proof_mode must be one of {sorted(_PROOF_MODES)}")


def _graph_edges(
    proofs: Sequence[Mapping[str, Any]], proof_mode: str
) -> dict[int, list[dict[str, Any]]]:
    runtime_check("endpoint_graph")
    graph: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for proof in proofs:
        if not _proof_passes(proof, proof_mode):
            continue
        edge = dict(proof["edge"])
        graph[int(edge["start_seg_idx"])].append(edge)
    for edges in graph.values():
        edges.sort(key=lambda item: (-int(item["end_seg_idx"]), item["direction"]))
    return graph


def analyze_strict_endpoint_graph(
    rows: Sequence[Mapping[str, Any]],
    frontier: Mapping[str, Any],
    *,
    proof_mode: str = "full_source",
) -> dict[str, Any]:
    """Build the strict subgraph and report head-to-completed-tail reachability."""
    if proof_mode not in _PROOF_MODES:
        raise ValueError(f"proof_mode must be one of {sorted(_PROOF_MODES)}")
    selected = _selected_completed(frontier)
    head = int(frontier.get("domain_start_seg_idx", selected[0]["start_seg_idx"]))
    stop = int(selected[-1]["end_seg_idx"])
    proofs, by_id = _frontier_proofs(rows, frontier)
    graph = _graph_edges(proofs, proof_mode)

    start_state: tuple[int, str | None] = (head, None)
    queue = deque([start_state])
    forward: set[tuple[int, str | None]] = {start_state}
    transitions: list[dict[str, Any]] = []
    while queue:
        runtime_check("endpoint_graph")
        cursor, previous = queue.popleft()
        if cursor == stop + 1:
            continue
        for edge in graph.get(cursor, ()):
            end = int(edge["end_seg_idx"])
            direction = str(edge["direction"])
            if end > stop or direction == previous:
                continue
            next_state = (end + 1, direction)
            transitions.append(
                {"from": [cursor, previous], "edge": edge, "to": [*next_state]}
            )
            if next_state not in forward:
                forward.add(next_state)
                queue.append(next_state)

    finish_states = [state for state in forward if state[0] == stop + 1]
    # Iterative reverse dynamic programming avoids recursion depth failures on
    # full L0 histories while exposing backward reachability independently of
    # whether a node was reached from the current head.
    can_finish_cache: dict[tuple[int, str | None], bool] = {
        (stop + 1, previous): True for previous in (None, "up", "down")
    }
    for cursor in range(stop, head - 1, -1):
        for previous in (None, "up", "down"):
            can_finish_cache[(cursor, previous)] = any(
                int(edge["end_seg_idx"]) <= stop
                and str(edge["direction"]) != previous
                and can_finish_cache.get(
                    (int(edge["end_seg_idx"]) + 1, str(edge["direction"])), False
                )
                for edge in graph.get(cursor, ())
            )

    def can_finish(cursor: int, previous: str | None) -> bool:
        return can_finish_cache.get((cursor, previous), False)

    path_exists = can_finish(head, None)
    furthest = max(state[0] for state in forward)
    blocker_states = sorted(
        (state for state in forward if state[0] <= stop and not can_finish(*state)),
        key=lambda state: (-state[0], str(state[1])),
    )
    first_blocker: dict[str, Any] | None = None
    if not path_exists:
        cursor, previous = blocker_states[0] if blocker_states else (head, None)
        legal_outgoing = []
        for proof in proofs:
            edge = proof["edge"]
            if int(edge["start_seg_idx"]) != cursor:
                continue
            if int(edge["end_seg_idx"]) > stop or edge["direction"] == previous:
                continue
            legal_outgoing.append(
                {
                    "edge": edge,
                    "strict": _proof_passes(proof, proof_mode),
                    "rejection_reasons": list(proof.get("rejection_reasons") or []),
                    "projection_hidden_source_extreme": proof.get(
                        "projection_hidden_source_extreme"
                    ),
                }
            )
        first_blocker = {
            "cursor_seg_idx": cursor,
            "previous_direction": previous,
            "furthest_reachable_cursor": furthest,
            "reason": (
                "no_legal_completed_edge_at_cursor"
                if not legal_outgoing
                else "all_continuations_fail_strict_endpoint_or_strict_suffix"
            ),
            "legal_outgoing": legal_outgoing,
        }

    selected_proofs = []
    for edge in selected:
        proof = by_id.get(_edge_id(edge))
        if proof is None:
            raise RuntimeError(
                f"real_endpoint_selected_edge_missing_from_legal_frontier:{_edge_id(edge)}"
            )
        selected_proofs.append(proof)

    return {
        "schema_version": "real_endpoint_graph_v1",
        "proof_mode": proof_mode,
        "status": "ok" if path_exists else "blocked",
        "classification_head_seg_idx": head,
        "completed_coverage_end_seg_idx": stop,
        "domain_end_seg_idx": int(frontier.get("domain_end_seg_idx", stop)),
        "pending_suffix_preserved_outside_completed_graph": (
            int(frontier.get("domain_end_seg_idx", stop)) > stop
        ),
        "head_preserved": selected[0]["start_seg_idx"] == head,
        "strict_path_exists": path_exists,
        "legal_completed_edge_count": len(proofs),
        "strict_completed_edge_count": sum(
            _proof_passes(proof, proof_mode) for proof in proofs
        ),
        "reachable_state_count": len(forward),
        "finish_states": [[cursor, direction] for cursor, direction in finish_states],
        "backward_reachable_states": [
            [cursor, direction]
            for (cursor, direction), value in sorted(
                can_finish_cache.items(), key=lambda item: (item[0][0], str(item[0][1]))
            )
            if value
        ],
        "first_blocker": first_blocker,
        "selected_path_strict": all(
            _proof_passes(proof, proof_mode) for proof in selected_proofs
        ),
        "selected_path_failures": [
            proof for proof in selected_proofs if not _proof_passes(proof, proof_mode)
        ],
        "edge_proofs": proofs,
        "transitions": transitions,
    }


def enumerate_strict_local_paths(
    rows: Sequence[Mapping[str, Any]],
    frontier: Mapping[str, Any],
    *,
    focus_interval: Sequence[int],
    proof_mode: str = "full_source",
    max_paths: int = 256,
    node_cap: int = 50000,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Enumerate strict replacements while retaining the actual selected exterior."""
    if proof_mode not in _PROOF_MODES:
        raise ValueError(f"proof_mode must be one of {sorted(_PROOF_MODES)}")
    if len(focus_interval) != 2:
        raise ValueError("focus_interval must contain exactly [start_idx, end_idx]")
    focus_start, focus_end = (int(focus_interval[0]), int(focus_interval[1]))
    if focus_start > focus_end:
        raise ValueError("focus_interval start must not exceed end")
    if not 1 <= max_paths <= 4096:
        raise ValueError("max_paths must be in [1, 4096]")
    if node_cap < 1:
        raise ValueError("node_cap must be positive")
    if not 0 < timeout_seconds <= 600:
        raise ValueError("timeout_seconds must be in (0, 600]")

    started = monotonic()
    deadline = started + timeout_seconds
    selected = _selected_completed(frontier)
    positions = [
        pos
        for pos, edge in enumerate(selected)
        if int(edge["end_seg_idx"]) >= focus_start
        and int(edge["start_seg_idx"]) <= focus_end
    ]
    if not positions:
        return {
            "schema_version": "real_endpoint_local_paths_v1",
            "status": "blocked",
            "reason": "focus_interval_does_not_intersect_completed_selected_path",
            "focus_interval": [focus_start, focus_end],
            "proposals": [],
        }
    left, right = positions[0], positions[-1]
    window_start = int(selected[left]["start_seg_idx"])
    window_end = int(selected[right]["end_seg_idx"])
    prior = selected[left - 1]["direction"] if left else None
    following = selected[right + 1]["direction"] if right + 1 < len(selected) else None
    runtime = current_search_runtime()
    local_replayed_start = runtime.replayed_seconds if runtime is not None else 0.0
    local_checkpoint_overhead_start = checkpoint_overhead_seconds()

    def runtime_local_budget_exhausted() -> bool:
        """Charge this local slice for computation, not checkpoint management."""
        checkpoint_overhead = max(
            0.0,
            checkpoint_overhead_seconds() - local_checkpoint_overhead_start,
        )
        return max(0.0, monotonic() - started - checkpoint_overhead) >= float(
            timeout_seconds
        )

    enumeration_identity = {
        "schema_version": "real_endpoint_local_enumeration_identity_v1",
        "rows": [dict(row) for row in rows],
        "frontier": dict(frontier),
        "focus_interval": [focus_start, focus_end],
        "proof_mode": proof_mode,
        "max_paths": int(max_paths),
        "node_cap": int(node_cap),
        "timeout_seconds": float(timeout_seconds),
    }
    completed_namespace = "endpoint_local_enumeration_complete_v1"
    if runtime is not None:
        runtime_check("endpoint_local_complete_replay")
        completed = runtime.load_cursor(completed_namespace, enumeration_identity)
        if completed is not None:
            if (
                not isinstance(completed, Mapping)
                or completed.get("schema_version")
                != "real_endpoint_local_enumeration_complete_v1"
                or completed.get("done") is not True
                or not isinstance(completed.get("result"), Mapping)
            ):
                raise RuntimeError("real_endpoint_local_completion_cursor_invalid")
            logical_elapsed = _finite(completed.get("logical_elapsed_seconds"))
            if logical_elapsed is None or logical_elapsed < 0.0:
                raise RuntimeError("real_endpoint_local_completion_logical_time_invalid")
            runtime.replayed_seconds += logical_elapsed
            return dict(completed["result"])

    def prepare() -> dict[str, Any]:
        proof_started = monotonic()
        prepared_proofs, prepared_by_id = _frontier_proofs(rows, frontier)
        proof_seconds = monotonic() - proof_started
        graph_started = monotonic()
        prepared_graph = _graph_edges(prepared_proofs, proof_mode)
        graph_seconds = monotonic() - graph_started
        return {
            "proofs": prepared_proofs,
            "by_id": prepared_by_id,
            "graph": dict(prepared_graph),
            "proof_seconds": proof_seconds,
            "graph_seconds": graph_seconds,
            "preparation_seconds": proof_started - started,
        }

    prepared = (
        runtime.cached("endpoint_local_prepare", enumeration_identity, prepare)
        if runtime is not None
        else prepare()
    )
    proofs = list(prepared["proofs"])
    by_id = dict(prepared["by_id"])
    graph = {int(key): list(value) for key, value in prepared["graph"].items()}
    proof_seconds = float(prepared["proof_seconds"])
    graph_seconds = float(prepared["graph_seconds"])
    preparation_seconds = float(prepared["preparation_seconds"])
    paths: list[list[dict[str, Any]]]
    nodes: int
    truncated: bool

    if runtime is None:
        paths = []
        nodes = 0
        truncated = False

        def visit(
            cursor: int, previous: str | None, path: list[dict[str, Any]]
        ) -> None:
            nonlocal nodes, truncated
            runtime_check("endpoint_dfs")
            if len(paths) >= max_paths or nodes >= node_cap or monotonic() >= deadline:
                truncated = True
                return
            nodes += 1
            if cursor == window_end + 1:
                if path and (following is None or path[-1]["direction"] != following):
                    paths.append([dict(edge) for edge in path])
                return
            for edge in graph.get(cursor, ()):
                end = int(edge["end_seg_idx"])
                direction = str(edge["direction"])
                if end > window_end or direction == previous:
                    continue
                path.append(edge)
                visit(end + 1, direction, path)
                path.pop()
                if truncated and (len(paths) >= max_paths or nodes >= node_cap):
                    return

        dfs_started = monotonic()
        visit(window_start, prior, [])
        dfs_seconds = monotonic() - dfs_started
    else:
        cursor_namespace = "endpoint_local_dfs_v1"
        saved = runtime.load_cursor(cursor_namespace, enumeration_identity)
        if saved is None:
            cursor_state: dict[str, Any] = {
                "schema_version": "real_endpoint_local_dfs_cursor_v1",
                "stack": [
                    {
                        "cursor": window_start,
                        "previous": prior,
                        "next_edge_index": 0,
                        "entered": False,
                    }
                ],
                "path": [],
                "paths": [],
                "nodes": 0,
                "truncated": False,
                "done": False,
                "dfs_elapsed_seconds": 0.0,
            }
        else:
            cursor_state = dict(saved)
            if cursor_state.get("schema_version") != "real_endpoint_local_dfs_cursor_v1":
                raise RuntimeError("real_endpoint_local_dfs_cursor_schema_invalid")

        stack = [dict(frame) for frame in cursor_state.get("stack") or []]
        path = [dict(edge) for edge in cursor_state.get("path") or []]
        paths = [
            [dict(edge) for edge in replacement]
            for replacement in cursor_state.get("paths") or []
        ]
        nodes = int(cursor_state.get("nodes") or 0)
        truncated = bool(cursor_state.get("truncated"))
        done = bool(cursor_state.get("done"))
        accumulated_dfs_seconds = float(
            cursor_state.get("dfs_elapsed_seconds") or 0.0
        )
        if saved is not None and accumulated_dfs_seconds > 0.0:
            runtime.replayed_seconds += accumulated_dfs_seconds
        dfs_started = monotonic()
        dfs_checkpoint_overhead_start = checkpoint_overhead_seconds()

        def cursor_payload(*, completed: bool, elapsed: float) -> dict[str, Any]:
            return {
                "schema_version": "real_endpoint_local_dfs_cursor_v1",
                "stack": [dict(frame) for frame in stack],
                "path": [dict(edge) for edge in path],
                "paths": [
                    [dict(edge) for edge in replacement] for replacement in paths
                ],
                "nodes": nodes,
                "truncated": truncated,
                "done": completed,
                "dfs_elapsed_seconds": elapsed,
            }

        def elapsed_dfs() -> float:
            checkpoint_overhead = max(
                0.0,
                checkpoint_overhead_seconds() - dfs_checkpoint_overhead_start,
            )
            return accumulated_dfs_seconds + max(
                0.0, monotonic() - dfs_started - checkpoint_overhead
            )

        def pause_for_local_deadline() -> None:
            runtime.save_cursor(
                cursor_namespace,
                enumeration_identity,
                cursor_payload(completed=done, elapsed=elapsed_dfs()),
            )
            raise runtime.incomplete(
                "endpoint_dfs", reason="local_enumeration_budget_exhausted"
            )

        if not done:
            while stack:
                frame = stack[-1]
                if not bool(frame["entered"]):
                    try:
                        runtime_check("endpoint_dfs")
                    except RuntimeBudgetIncomplete as error:
                        runtime.save_cursor(
                            cursor_namespace,
                            enumeration_identity,
                            cursor_payload(completed=False, elapsed=elapsed_dfs()),
                        )
                        raise runtime.incomplete(
                            error.stage, reason=error.reason
                        ) from error
                    if runtime_local_budget_exhausted():
                        pause_for_local_deadline()
                    if len(paths) >= max_paths or nodes >= node_cap:
                        truncated = True
                        stack.clear()
                        path.clear()
                        break
                    nodes += 1
                    frame["entered"] = True
                    if int(frame["cursor"]) == window_end + 1:
                        if path and (
                            following is None or path[-1]["direction"] != following
                        ):
                            paths.append([dict(edge) for edge in path])
                        child = len(stack) > 1
                        stack.pop()
                        if child:
                            path.pop()
                        continue

                edges = graph.get(int(frame["cursor"]), ())
                chosen: dict[str, Any] | None = None
                while int(frame["next_edge_index"]) < len(edges):
                    position = int(frame["next_edge_index"])
                    frame["next_edge_index"] = position + 1
                    edge = edges[position]
                    end = int(edge["end_seg_idx"])
                    direction = str(edge["direction"])
                    if end > window_end or direction == frame["previous"]:
                        continue
                    chosen = edge
                    break
                if chosen is None:
                    child = len(stack) > 1
                    stack.pop()
                    if child:
                        path.pop()
                    continue
                path.append(chosen)
                stack.append(
                    {
                        "cursor": int(chosen["end_seg_idx"]) + 1,
                        "previous": str(chosen["direction"]),
                        "next_edge_index": 0,
                        "entered": False,
                    }
                )

            dfs_seconds = elapsed_dfs()
            done = True
            runtime.save_cursor(
                cursor_namespace,
                enumeration_identity,
                cursor_payload(completed=True, elapsed=dfs_seconds),
            )
        else:
            dfs_seconds = accumulated_dfs_seconds

    def check_finalize_budget() -> None:
        if runtime is None:
            return
        try:
            runtime_check("endpoint_dfs_finalize")
        except RuntimeBudgetIncomplete as error:
            raise runtime.incomplete(error.stage, reason=error.reason) from error
        if runtime_local_budget_exhausted():
            pause_for_local_deadline()

    check_finalize_budget()
    finalize_started = monotonic()
    prefix, suffix = selected[:left], selected[right + 1 :]
    exterior = [*prefix, *suffix]
    exterior_failures = []
    for edge in exterior:
        check_finalize_budget()
        proof = by_id.get(_edge_id(edge))
        if proof is None:
            raise RuntimeError(
                f"real_endpoint_selected_edge_missing_from_legal_frontier:{_edge_id(edge)}"
            )
        if not _proof_passes(proof, proof_mode):
            exterior_failures.append(proof)

    proposals = []
    for proposal_id, replacement in enumerate(paths, start=1):
        check_finalize_budget()
        full_path = [*prefix, *replacement, *suffix]
        if full_path[0]["start_seg_idx"] != selected[0]["start_seg_idx"]:
            raise RuntimeError("real_endpoint_proposal_moved_classification_head")
        if full_path[-1]["end_seg_idx"] != selected[-1]["end_seg_idx"]:
            raise RuntimeError("real_endpoint_proposal_changed_completed_coverage")
        proposals.append(
            {
                "proposal_id": proposal_id,
                "replacement": replacement,
                "replacement_signature": [list(item) for item in _signature(replacement)],
                "selection_prefix": [list(item) for item in _signature(full_path)],
                "is_original_window": _signature(replacement)
                == _signature(selected[left : right + 1]),
            }
        )
    check_finalize_budget()
    finalize_seconds = monotonic() - finalize_started
    time_budget_exhausted = runtime is None and monotonic() >= deadline
    status = "incomplete" if time_budget_exhausted else "ok" if proposals else "blocked"
    reason = (
        "endpoint_enumeration_time_budget_exhausted"
        if time_budget_exhausted
        else None
        if proposals
        else "strict_endpoint_subgraph_has_no_local_full_cover"
    )
    result = {
        "schema_version": "real_endpoint_local_paths_v1",
        "status": status,
        "reason": reason,
        "proof_mode": proof_mode,
        "focus_interval": [focus_start, focus_end],
        "materialized_window": [window_start, window_end],
        "focus_expanded_to_selected_boundaries": [window_start, window_end]
        != [focus_start, focus_end],
        "selected_window_positions": [left, right],
        "classification_head_preserved": True,
        "completed_coverage_preserved": True,
        "outside_window_policy": "retain_actual_selected_prefix_and_suffix",
        "outside_window_existing_strict_failure_count": len(exterior_failures),
        "outside_window_existing_strict_failures": exterior_failures,
        "proposal_count": len(proposals),
        "proposals": proposals,
        "enumeration": {
            "node_count": nodes,
            "node_cap": node_cap,
            "max_paths": max_paths,
            "timeout_seconds": timeout_seconds,
            "truncated": truncated,
            "time_budget_exhausted": time_budget_exhausted,
            "deadline_includes_proof_index_and_graph": True,
            "timings_seconds": {
                "preparation": preparation_seconds,
                "proof_index": proof_seconds,
                "graph": graph_seconds,
                "dfs": dfs_seconds,
                "finalize": finalize_seconds,
                "total": monotonic() - started,
            },
        },
    }
    if runtime is not None:
        local_checkpoint_overhead = max(
            0.0,
            checkpoint_overhead_seconds() - local_checkpoint_overhead_start,
        )
        logical_elapsed_seconds = max(
            0.0, monotonic() - started - local_checkpoint_overhead
        ) + max(
            0.0, runtime.replayed_seconds - local_replayed_start
        )
        runtime.save_cursor(
            completed_namespace,
            enumeration_identity,
            {
                "schema_version": "real_endpoint_local_enumeration_complete_v1",
                "done": True,
                "logical_elapsed_seconds": logical_elapsed_seconds,
                "result": result,
            },
        )
        runtime.clear_cursor(cursor_namespace, enumeration_identity)
    return result


def _known_selection_rejection(error: RuntimeError) -> bool:
    message = str(error)
    return message.startswith("deferred_completion_selection_rejected:") or message == (
        "terminal pending reverse completion lost its exact pending suffix"
    )


def _materialize_to_l4(
    *,
    rows: Sequence[Mapping[str, Any]],
    selection_prefix: Sequence[Sequence[int]],
    base_level: str,
    symbol: str,
    classify_level: Callable[..., dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
    base_number = _level_number(base_level)
    current_rows = list(rows)
    entries: dict[str, dict[str, Any]] = {}
    frontiers: dict[str, dict[str, Any]] = {}
    chain_checks: list[dict[str, Any]] = []
    for number in range(base_number, 4):
        level = f"L{number}"
        frontier: dict[str, Any] = {}
        with ExitStack() as stack:
            stack.enter_context(capture_completion_frontier(level, frontier))
            if number == base_number:
                stack.enter_context(
                    use_completion_selection_prefix(level, selection_prefix)
                )
            entry = classify_level(current_rows, symbol=symbol, level_name=level)
        clean, hard_clean = entry_hard_clean(entry)
        if not clean:
            raise RuntimeError(
                f"real_endpoint_hard_clean_rejected:{level}:{hard_clean}"
            )
        consumed = list((entry.get("payload") or {}).get("segments") or [])
        if consumed != current_rows:
            raise RuntimeError(f"real_endpoint_input_chain_mismatch:{level}")
        formal_next = list(entry.get("formal_next_segments") or [])
        entries[level], frontiers[level] = entry, frontier
        chain_checks.append(
            {
                "classified_level": level,
                "formal_output_level": f"L{number + 1}",
                "input_count": len(current_rows),
                "formal_output_count": len(formal_next),
                "hard_clean": hard_clean,
            }
        )
        current_rows = formal_next
    return entries, frontiers, {
        "classification_stopped_at": "L3",
        "highest_formal_output_level": "L4",
        "L5_generated": False,
        "chain_checks": chain_checks,
        "formal_L4_rows": current_rows,
    }


def materialize_strict_endpoint_proposals(
    *,
    rows: Sequence[Mapping[str, Any]],
    frontier: Mapping[str, Any],
    focus_interval: Sequence[int],
    base_level: str,
    symbol: str,
    classify_level: Callable[..., dict[str, Any]] | None = None,
    proof_mode: str = "full_source",
    max_proposals: int = 20,
    enumeration_cap: int = 256,
    timeout_seconds: float = 300.0,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Enumerate, force through original DP, audit, and project proposals to L4.

    ``materialized`` means original selection and hard-clean gates passed;
    ``accepted`` additionally requires zero endpoint-proof failures at every
    rebuilt level, so a lower-level repair cannot be reported as success after
    transferring the defect upward.
    """
    normalized_level = f"L{_level_number(base_level)}"
    if not 1 <= max_proposals <= 20:
        raise ValueError("max_proposals must be in [1, 20]")
    if not 1 <= enumeration_cap <= 4096:
        raise ValueError("enumeration_cap must be in [1, 4096]")
    if not 0 < timeout_seconds <= 600:
        raise ValueError("timeout_seconds must be in (0, 600]")
    if not cold_unfrozen_selection_allowed(rows, normalized_level):
        raise RuntimeError(
            "real_endpoint_selection_requires_caller_verified_cold_unfrozen_full_scope"
        )
    if classify_level is None:
        from .same_level_recursive import _classify_recursive_level

        classify_level = _classify_recursive_level

    started = monotonic()
    enumeration = enumerate_strict_local_paths(
        rows,
        frontier,
        focus_interval=focus_interval,
        proof_mode=proof_mode,
        max_paths=enumeration_cap,
        timeout_seconds=min(timeout_seconds, 60.0),
    )
    if enumeration["status"] != "ok":
        return {
            "schema_version": "real_endpoint_materialization_v1",
            "status": (
                "incomplete" if enumeration["status"] == "incomplete" else "blocked"
            ),
            "reason": enumeration.get("reason"),
            "enumeration": enumeration,
            "attempts": [],
            "materialized": [],
            "accepted": [],
        }
    deadline = started + timeout_seconds
    attempts: list[dict[str, Any]] = []
    materialized: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    candidates = enumeration["proposals"][:max_proposals]
    for run, proposal in enumerate(candidates, start=1):
        if monotonic() >= deadline:
            break
        if progress:
            progress(
                {
                    "event": "real_endpoint_candidate_started",
                    "run": run,
                    "proposal_id": proposal["proposal_id"],
                }
            )
        attempt: dict[str, Any] = {
            "run": run,
            "proposal_id": proposal["proposal_id"],
            "selection_prefix": proposal["selection_prefix"],
        }
        try:
            entries, frontiers, projection = _materialize_to_l4(
                rows=rows,
                selection_prefix=proposal["selection_prefix"],
                base_level=normalized_level,
                symbol=symbol,
                classify_level=classify_level,
            )
        except RuntimeError as error:
            message = str(error)
            if not (
                _known_selection_rejection(error)
                or message.startswith("real_endpoint_hard_clean_rejected:")
            ):
                raise
            attempt.update(
                status="rejected_by_original_gate",
                reason=message,
                original_hard_clean_passed=False,
                strict_success=False,
            )
            attempts.append(attempt)
            if progress:
                progress(
                    {
                        "event": "real_endpoint_candidate_rejected",
                        "run": run,
                        "proposal_id": proposal["proposal_id"],
                        "reason": message,
                    }
                )
            continue
        endpoint_reports = {
            level: prove_entry_completed_endpoints(entry)
            for level, entry in entries.items()
        }
        failure_field = (
            "strict_same_level_failure_count"
            if proof_mode == "same_level"
            else "strict_full_source_failure_count"
        )
        strict_success = all(
            int(report[failure_field]) == 0 for report in endpoint_reports.values()
        )
        attempt.update(
            status=(
                "strict_success"
                if strict_success
                else "original_hard_clean_passed_but_strict_endpoint_failed"
            ),
            original_hard_clean_passed=True,
            strict_success=strict_success,
            endpoint_failure_counts={
                level: {
                    "same_level": report["strict_same_level_failure_count"],
                    "full_source": report["strict_full_source_failure_count"],
                }
                for level, report in endpoint_reports.items()
            },
        )
        attempts.append(attempt)
        candidate = {
            **proposal,
            "status": attempt["status"],
            "original_hard_clean_passed": True,
            "strict_success": strict_success,
            "entries": entries,
            "frontiers": frontiers,
            "projection": projection,
            "endpoint_reports": endpoint_reports,
        }
        materialized.append(candidate)
        if strict_success:
            accepted.append(candidate)
        if progress:
            progress(
                {
                    "event": (
                        "real_endpoint_candidate_finished"
                        if strict_success
                        else "real_endpoint_candidate_strict_failed"
                    ),
                    "run": run,
                    "proposal_id": proposal["proposal_id"],
                    "strict_success": strict_success,
                    "endpoint_failure_counts": attempt["endpoint_failure_counts"],
                }
            )

    time_budget_exhausted = monotonic() >= deadline
    local_graph_search_exhausted = bool(
        not enumeration["enumeration"]["truncated"]
        and len(enumeration["proposals"]) <= max_proposals
        and len(attempts) == len(candidates)
        and not time_budget_exhausted
    )
    return {
        "schema_version": "real_endpoint_materialization_v1",
        "status": (
            "incomplete" if time_budget_exhausted else "ok" if accepted else "blocked"
        ),
        **(
            {"reason": "endpoint_materialization_time_budget_exhausted"}
            if time_budget_exhausted
            else {}
        ),
        "policy": (
            "frontier_legal_edges_only_then_strict_real_endpoints_then_original_"
            "selection_and_hard_clean_then_formal_projection_through_L4"
        ),
        "qualification_expanded": False,
        "source_atoms_rewritten": False,
        "pending_promoted": False,
        "classification_head_moved": False,
        "enumeration": enumeration,
        "attempts": attempts,
        "materialized": materialized,
        "accepted": accepted,
        "run_count": len(attempts),
        "original_hard_clean_pass_count": len(materialized),
        "accepted_count": len(accepted),
        "strict_success_count": len(accepted),
        "time_budget_exhausted": time_budget_exhausted,
        "run_budget_exhausted": len(enumeration["proposals"]) > max_proposals,
        "search_is_exhaustive": False,
        "search_is_exhaustive_scope": "never_claimed_for_full_completion_graph",
        "local_enumerated_graph_exhausted": local_graph_search_exhausted,
        "elapsed_seconds": monotonic() - started,
    }


__all__ = [
    "analyze_strict_endpoint_graph",
    "endpoint_proof_index_diagnostics",
    "enumerate_strict_local_paths",
    "materialize_strict_endpoint_proposals",
    "prove_edge_real_endpoints",
    "prove_entry_completed_endpoints",
    "use_endpoint_proof_index",
]
