"""Bounded production endpoint-quality refinement over classifier-owned edges.

The production recursive dispatcher calls this only for a verified complete,
unfrozen cold or rule-change-rebaseline scope. It screens the read-only
endpoint diagnostic, enumerates mixed (not all-strict) local paths from the
current classifier frontier, rematerializes through the native-first
postfilter, and adopts a candidate only when the existing V53 whole-chain gate
and a root-cone locality gate both pass.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from time import monotonic
from typing import Any, Mapping, Sequence

from ..diagnostics.endpoint_quality import diagnose_endpoint_quality
from .classifier_candidate_graph_cache import (
    classifier_candidate_graph_cache_snapshot,
)
from .deferred_completion_selection import (
    capture_completion_frontier,
    use_completion_selection_prefix,
)
from .final_walk_audit import audit_final_same_level_walks
from .joint_endpoint_selection import (
    _State,
    _chain_metrics,
    _chain_signature,
    _final_gate,
    joint_cold_full_selection_allowed,
)
from .postfilter_recursive import _classify_postfilter_suffix
from .local_window_rebuild import use_candidate_window
from .l1_window_dependencies import use_l1_edit_roots
from .real_endpoint_selection import prove_edge_real_endpoints
from .same_level_recursive import _classify_recursive_level
from .seeded_candidate_rebuild import use_projected_candidate_scope
from .search_runtime import runtime_check
from .v26_tail_scope import use_cold_full_initialization


POLICY_VERSION = "v54_problem_driven_local_endpoint_selection_v1"
DEFAULT_BUDGETS = {
    "max_paths_per_window": 32,
    "max_nodes_per_window": 12000,
    "timeout_seconds_per_window": 8.0,
    "max_materializations_per_symbol": 24,
    "max_accepted_iterations": 8,
}

_WITNESS_RANGE_KEYS = frozenset(
    {
        "candidate_range",
        "completed_candidate_range",
        "confirmation_root_range",
        "inner_candidate_range",
        "qualified_candidate_range",
        "range",  # completion_chain_steps[].range
        "reverse_structure_range",
        "strict_successor_range",
        "third_bsp_role_frontier_range",
    }
)
_WITNESS_INDEX_LIST_KEYS = frozenset(
    {
        "center_core_global_indices",
        "center_member_global_indices",
        "comparison_seg_indices",
        "excluded_prefix_seg_indices",
        "extreme_seg_indices",
        "selected_center_member_indices",
        "segment_indices",
        "source_segment_indices",
    }
)
_DERIVED_WITNESS_KEYS = frozenset(
    {
        "alternative_ddgg_candidate_indices",
        "retained_cross_interpretation_ddgg_candidate_indices",
        "unit_id",
        "final_unit_id",
        "unit_label",
        "label",
    }
)
_ENDPOINT_DIMENSIONS = (
    ("same_start", "same_level", "start"),
    ("same_end", "same_level", "end"),
    ("full_start", "full_source", "start"),
    ("full_end", "full_source", "end"),
)
_WIDER_WINDOWS = tuple(
    sorted(
        ((before, after) for before in (2, 3, 4) for after in (1, 2)),
        key=lambda value: (sum(value), value),
    )
)


class _UnmappableLocalityEvidence(RuntimeError):
    pass


def _revision(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _roots(row: Mapping[str, Any]) -> tuple[int, ...]:
    values = row.get("source_root_l0_segment_indices") or []
    if not values and row.get("idx") is not None:
        values = [row["idx"]]
    return tuple(int(value) for value in values)


def _completed_prefix(entry: Mapping[str, Any]) -> tuple[tuple[int, int], ...]:
    units = (entry.get("payload") or {}).get("final_units") or []
    return tuple(
        (int(unit["start_seg_idx"]), int(unit["end_seg_idx"]))
        for unit in units
        if unit.get("unit_type") == "walk"
        and unit.get("completion_state") == "complete"
    )


def _completed_edges(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    units = (entry.get("payload") or {}).get("final_units") or []
    return [
        {
            "start_seg_idx": int(unit["start_seg_idx"]),
            "end_seg_idx": int(unit["end_seg_idx"]),
            "direction": str(unit.get("direction") or "").lower(),
            "is_walk": True,
        }
        for unit in units
        if unit.get("unit_type") == "walk"
        and unit.get("completion_state") == "complete"
    ]


def _level_map(result: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {
        str(entry.get("level") or f"L{position}").upper(): entry
        for position, entry in enumerate(result.get("levels") or [])
    }


def _replay_frontier(entry: Mapping[str, Any], symbol: str) -> dict[str, Any]:
    """Capture the native legal graph while forcing the accepted completed prefix."""
    level = str(entry.get("level") or "").upper()
    prefix = _completed_prefix(entry)
    if not prefix:
        return {}
    rows = list((entry.get("payload") or {}).get("segments") or [])
    frontier: dict[str, Any] = {}
    with use_cold_full_initialization(enabled=True):
        with capture_completion_frontier(level, frontier):
            with use_completion_selection_prefix(level, prefix):
                replayed = _classify_recursive_level(rows, symbol=symbol, level_name=level)
    replayed_prefix = _completed_prefix(replayed)
    if replayed_prefix != prefix:
        raise RuntimeError(
            f"local_quality_baseline_replay_prefix_mismatch:{level}:"
            f"expected={prefix}:actual={replayed_prefix}"
        )
    # The raw selected path may include a terminal non-walk edge.  The state
    # frontier must represent exactly the accepted entry's completed prefix;
    # all classifier-owned completed_edges remain available for enumeration.
    frontier["raw_selected_path"] = deepcopy(frontier.get("selected_path") or [])
    frontier["selected_path"] = _completed_edges(entry)
    return frontier


def _frontier_selected_prefix(
    frontier: Mapping[str, Any],
) -> tuple[tuple[int, int], ...]:
    return tuple(
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in frontier.get("selected_path") or []
        if row.get("is_walk") is True
    )


def _cache_counter_delta(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> dict[str, int]:
    before_stats = before.get("stats") or {}
    after_stats = after.get("stats") or {}
    return {
        key: int(after_stats.get(key) or 0) - int(before_stats.get(key) or 0)
        for key in sorted(set(before_stats) | set(after_stats))
    }


def _frontiers_for_levels(
    result: Mapping[str, Any],
    symbol: str,
    levels: set[str] | None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Use classifier-captured graphs; replay only explicitly diagnosed levels."""
    captures = result.get("_quality_frontiers") or {}
    frontiers: dict[str, dict[str, Any]] = {}
    evidence: list[dict[str, Any]] = []
    for position, entry in enumerate(result.get("levels") or []):
        level = str(entry.get("level") or f"L{position}").upper()
        if levels is not None and level not in levels:
            continue
        prefix = _completed_prefix(entry)
        if not prefix:
            evidence.append(
                {"level": level, "source": "none", "reason": "no_completed_prefix"}
            )
            continue
        rows = list((entry.get("payload") or {}).get("segments") or [])
        capture = captures.get(level) if isinstance(captures, Mapping) else None
        captured_frontier = (
            capture.get("frontier") if isinstance(capture, Mapping) else None
        )
        capture_valid = bool(
            isinstance(capture, Mapping)
            and capture.get("status") == "bound"
            and str(capture.get("input_revision") or "") == _revision(rows)
            and tuple(tuple(edge) for edge in capture.get("selected_prefix") or ())
            == prefix
            and isinstance(captured_frontier, Mapping)
            and _frontier_selected_prefix(captured_frontier) == prefix
        )
        if capture_valid:
            frontiers[level] = dict(captured_frontier)
            evidence.append(
                {"level": level, "source": "baseline_classifier_capture", "classifier_calls": 0}
            )
            continue
        try:
            replayed_frontier = _replay_frontier(entry, symbol)
        except RuntimeError as exc:
            if not (
                str(exc).startswith(
                    "local_quality_baseline_replay_prefix_mismatch:"
                )
                or _known_rejection(exc)
            ):
                raise
            evidence.append(
                {
                    "level": level,
                    "source": "none",
                    "classifier_calls": 1,
                    "reason": "selected_baseline_frontier_cannot_be_safely_rebound",
                    "detail": str(exc),
                }
            )
            continue
        frontiers[level] = replayed_frontier
        evidence.append(
            {
                "level": level,
                "source": "bounded_problem_level_replay",
                "classifier_calls": 1,
                "reason": str(
                    (capture or {}).get("reason")
                    if isinstance(capture, Mapping)
                    else "capture_missing"
                ),
            }
        )
    return frontiers, evidence


def _state(
    result: Mapping[str, Any], frontiers: Mapping[str, Mapping[str, Any]], *, baseline: bool,
    committed_prefix_metrics: Mapping[str, Mapping[str, Any]] | None = None,
) -> _State:
    # The state compares classifier-owned rows and proofs read-only. Keep
    # its outer containers separate from the materialized candidate.
    levels = [dict(entry) for entry in result.get("levels") or []]
    return _State(
        state_id=_chain_signature(levels),
        levels=levels,
        frontiers={key: dict(value) for key, value in frontiers.items()},
        overrides={},
        metrics=_chain_metrics(levels, committed_prefix_metrics=committed_prefix_metrics),
        lineage=[],
        is_baseline=baseline,
    )


def _record_key(record: Mapping[str, Any]) -> str:
    return "|".join(
        str(record.get(key) or "")
        for key in ("symbol", "execution_level", "start_seg_idx", "end_seg_idx", "final_unit_id")
    )


def _quality_scopes(diagnostic: Mapping[str, Any]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, int, int], dict[str, Any]] = {}
    for record in diagnostic.get("records") or []:
        route = str(record.get("route") or "")
        if route == "same_level_endpoint_ranking":
            items = [(record.get("execution_level"), record.get("start_seg_idx"), record.get("end_seg_idx"))]
        elif route == "lower_source_trace":
            items = [
                (
                    trace.get("direct_lower_level"),
                    (trace.get("direct_lower_segment_indices") or [None])[0],
                    (trace.get("direct_lower_segment_indices") or [None])[-1],
                )
                for trace in record.get("source_trace") or []
            ]
        else:
            continue
        for raw_level, raw_start, raw_end in items:
            if raw_level is None or raw_start is None or raw_end is None:
                continue
            key = (str(raw_level).upper(), int(raw_start), int(raw_end))
            scope = grouped.setdefault(
                key,
                {
                    "level": key[0],
                    "focus_start_seg_idx": key[1],
                    "focus_end_seg_idx": key[2],
                    "routes": [],
                    "record_keys": [],
                },
            )
            scope["routes"].append(route)
            scope["record_keys"].append(_record_key(record))
    scopes: list[dict[str, Any]] = []
    for _, scope in grouped.items():
        normalized = {
            **scope,
            "routes": sorted(set(scope["routes"])),
            "record_keys": sorted(set(scope["record_keys"])),
        }
        # Search the exact owning unit first, then the same unit plus one fixed
        # completed neighbor on each side.  They are separate scopes so every
        # truncation and budget omission remains visible.
        scopes.extend(
            (
                {**normalized, "window_mode": "narrow", "predecessor_units": 0, "successor_units": 0},
                {**normalized, "window_mode": "expanded_adjacent", "predecessor_units": 1, "successor_units": 1},
            )
        )
        scopes.extend(
            {
                **normalized,
                "window_mode": f"wider_pre{before}_post{after}",
                "predecessor_units": before,
                "successor_units": after,
            }
            for before, after in _WIDER_WINDOWS
        )
    return sorted(
        scopes,
        key=lambda scope: (
            0
            if scope["window_mode"] in {"narrow", "expanded_adjacent"}
            else 1,
            0 if "lower_source_trace" in scope["routes"] else 1,
            int(str(scope["level"])[1:]),
            int(scope["focus_start_seg_idx"]),
            int(scope.get("predecessor_units") or 0)
            + int(scope.get("successor_units") or 0),
            int(scope.get("predecessor_units") or 0),
        ),
    )


def _proof_penalty(proof: Mapping[str, Any]) -> tuple[int, int, int]:
    same = proof.get("same_level") or {}
    full = proof.get("full_source") or {}
    hidden = proof.get("projection_hidden_source_extreme") or {}
    return (
        int(not bool(same.get("start_proved"))) + int(not bool(same.get("end_proved"))),
        int(not bool(full.get("start_proved"))) + int(not bool(full.get("end_proved"))),
        int(bool(hidden.get("start"))) + int(bool(hidden.get("end"))),
    )


def _add_penalties(values: Sequence[tuple[int, int, int]]) -> tuple[int, int, int]:
    return tuple(sum(value[position] for value in values) for position in range(3))  # type: ignore[return-value]


def _endpoint_bindings(metrics: Mapping[str, Any]) -> dict[str, dict[Any, Any]]:
    output: dict[str, dict[Any, Any]] = {}
    for short, _, _ in _ENDPOINT_DIMENSIONS:
        bindings: dict[Any, Any] = {}
        for record in metrics.get(f"{short}_bad_endpoint_records") or []:
            identity = tuple(record["identity"])
            binding = bindings.setdefault(identity, {"boundary": set(), "witness": set()})
            binding["boundary"].update(record["boundary_roots"])
            binding["witness"].update(record["witness_roots"])
        output[short] = bindings
    return output


def _edge_endpoint_preview(rows, edge, *, level: str, bindings, by_idx) -> dict[str, Any]:
    from .joint_endpoint_selection import _bad_endpoint_record

    proof = prove_edge_real_endpoints(rows, edge, _rows_by_idx=by_idx)
    counts = Counter()
    roots = {short: set() for short, _, _ in _ENDPOINT_DIMENSIONS}
    identities = {short: set() for short, _, _ in _ENDPOINT_DIMENSIONS}
    rejections = []
    for short, mode, side in _ENDPOINT_DIMENSIONS:
        record = _bad_endpoint_record(rows, proof, level=level, mode=mode, side=side, by_idx=by_idx)
        if record is None:
            continue
        counts[short] += 1
        identity = tuple(record["identity"])
        identities[short].add(identity)
        roots[short].update(record["boundary_roots"])
        roots[short].update(record["witness_roots"])
        original = bindings[short].get(identity)
        if original is None:
            rejections.append({"dimension": short, "reason": "new_bad_identity"})
        elif not record["boundary_roots"].issubset(original["boundary"]):
            rejections.append({"dimension": short, "reason": "boundary_binding_expanded"})
        elif not record["witness_roots"].issubset(original["witness"]):
            rejections.append({"dimension": short, "reason": "witness_binding_expanded"})
    hidden = proof.get("projection_hidden_source_extreme") or {}
    counts["hidden_start"] = int(bool(hidden.get("start")))
    counts["hidden_end"] = int(bool(hidden.get("end")))
    return {"counts": counts, "roots": roots, "identities": identities, "eligible": not rejections, "rejections": rejections}


class _ScopeInputIndex:
    """Reuse physical endpoint proofs across windows of one unchanged incumbent."""

    def __init__(self, entry, frontier, level_metrics, *, level: str) -> None:
        self.level = level
        self.selected = _completed_edges(entry)
        self.rows = list((entry.get("payload") or {}).get("segments") or [])
        self.rows_by_idx = {int(row["idx"]): row for row in self.rows}
        self.bindings = _endpoint_bindings(level_metrics)
        self.by_start: dict[int, list[tuple[int, tuple[int, int, str], Mapping[str, Any]]]] = defaultdict(list)
        self.previews: dict[tuple[int, int, str], dict[str, Any]] = {}
        for position, raw in enumerate(frontier.get("completed_edges") or []):
            start, end, direction = self.coordinate(raw)
            if start <= end and direction in {"up", "down"}:
                self.by_start[start].append((position, (start, end, direction), raw))

    @staticmethod
    def coordinate(edge: Mapping[str, Any]) -> tuple[int, int, str]:
        return (
            int(edge["start_seg_idx"]), int(edge["end_seg_idx"]),
            str(edge.get("direction") or "").lower(),
        )

    def edges(self, start: int, end: int):
        # Restore original frontier order, including repeated coordinates.
        scoped = [
            item
            for position in range(start, end + 1)
            for item in self.by_start.get(position, ())
            if item[1][1] <= end
        ]
        for _, coordinate, edge in sorted(scoped, key=lambda item: item[0]):
            yield coordinate, edge

    def preview(self, edge: Mapping[str, Any]) -> dict[str, Any]:
        coordinate = self.coordinate(edge)
        if coordinate not in self.previews:
            self.previews[coordinate] = _edge_endpoint_preview(
                self.rows, edge, level=self.level, bindings=self.bindings,
                by_idx=self.rows_by_idx,
            )
        return self.previews[coordinate]


def _combine_edge_previews(values) -> dict[str, Any]:
    counts = Counter()
    roots = {short: set() for short, _, _ in _ENDPOINT_DIMENSIONS}
    identities = {short: set() for short, _, _ in _ENDPOINT_DIMENSIONS}
    for value in values:
        counts.update(value["counts"])
        for short, _, _ in _ENDPOINT_DIMENSIONS:
            roots[short].update(value["roots"][short])
            identities[short].update(value["identities"][short])
    return {"counts": counts, "roots": roots, "identities": identities}


def _preview_no_increase(after, before) -> bool:
    for short, _, _ in _ENDPOINT_DIMENSIONS:
        if after["counts"][short] > before["counts"][short] or not after["roots"][short].issubset(before["roots"][short]):
            return False
    return not any(after["counts"][key] > before["counts"][key] for key in ("hidden_start", "hidden_end"))


def _preview_reduction(after, before) -> dict[str, Any]:
    dimensions = tuple(short for short, _, _ in _ENDPOINT_DIMENSIONS) + ("hidden_start", "hidden_end")
    count = {key: int(before["counts"][key]) - int(after["counts"][key]) for key in dimensions}
    identity = {short: len(before["identities"][short] - after["identities"][short]) for short, _, _ in _ENDPOINT_DIMENSIONS}
    roots = {short: len(before["roots"][short] - after["roots"][short]) for short, _, _ in _ENDPOINT_DIMENSIONS}
    return {"count_reduction": count, "identity_reduction": identity, "root_reduction": roots, "strict_improvement": any(v > 0 for v in (*count.values(), *identity.values(), *roots.values()))}


def _enumerate_scope(
    entry: Mapping[str, Any],
    frontier: Mapping[str, Any],
    level_metrics: Mapping[str, Any],
    scope: Mapping[str, Any],
    budgets: Mapping[str, Any],
    *,
    prepared: _ScopeInputIndex | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if prepared is None:
        prepared = _ScopeInputIndex(entry, frontier, level_metrics, level=str(scope["level"]))
    selected = prepared.selected
    if not selected:
        return [], {"reason": "no_completed_selected_path", "nodes": 0, "truncated": False}
    focus_start = int(scope["focus_start_seg_idx"])
    focus_end = int(scope["focus_end_seg_idx"])
    positions = [
        position
        for position, edge in enumerate(selected)
        if int(edge["end_seg_idx"]) >= focus_start
        and int(edge["start_seg_idx"]) <= focus_end
    ]
    if not positions:
        return [], {"reason": "focus_does_not_intersect_selected_completed_path", "nodes": 0, "truncated": False}
    predecessor_units = int(scope.get("predecessor_units") or 0)
    successor_units = int(scope.get("successor_units") or 0)
    left = max(0, min(positions) - predecessor_units)
    right = min(len(selected) - 1, max(positions) + successor_units)
    if right - left + 1 > 7:
        return [], {
            "reason": "window_exceeds_seven_original_completed_units",
            "selected_window_position": [left, right],
            "nodes": 0,
            "truncated": False,
        }
    window_start = int(selected[left]["start_seg_idx"])
    window_end = int(selected[right]["end_seg_idx"])
    prior_direction = str(selected[left - 1]["direction"]) if left else None
    following_direction = str(selected[right + 1]["direction"]) if right + 1 < len(selected) else None

    by_coordinate: dict[tuple[int, int], set[str]] = defaultdict(set)
    raw_by_identity: dict[tuple[int, int, str], dict[str, Any]] = {}
    for coordinate, raw in prepared.edges(window_start, window_end):
        start, end, direction = coordinate
        by_coordinate[(start, end)].add(direction)
        raw_by_identity[coordinate] = dict(raw)
    # A selection prefix carries ranges, not directions.  Ambiguous range
    # identities therefore cannot be proposed safely.
    preview_cache: dict[tuple[int, int, str], Mapping[str, Any]] = {}
    prefilter_pruned = Counter()
    edges = []
    for identity, raw in raw_by_identity.items():
        start, end, _ = identity
        if len(by_coordinate[(start, end)]) != 1:
            prefilter_pruned["ambiguous_coordinate_direction"] += 1
            continue
        preview = prepared.preview(raw)
        preview_cache[identity] = preview
        if not preview["eligible"]:
            for rejection in preview["rejections"]:
                prefilter_pruned[str(rejection["reason"])] += 1
            continue
        edges.append(raw)
    graph: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for edge in edges:
        graph[int(edge["start_seg_idx"])].append(edge)
    for values in graph.values():
        values.sort(
            key=lambda edge: (
                sum(preview_cache[(int(edge["start_seg_idx"]), int(edge["end_seg_idx"]), str(edge["direction"]).lower())]["counts"].values()),
                int(edge["end_seg_idx"]),
                str(edge["direction"]),
            )
        )

    original_window = selected[left : right + 1]
    original_signature = tuple((int(edge["start_seg_idx"]), int(edge["end_seg_idx"])) for edge in original_window)
    original_previews = [prepared.preview(edge) for edge in original_window]
    original_summary = _combine_edge_previews(original_previews)
    max_paths = int(budgets["max_paths_per_window"])
    max_nodes = int(budgets["max_nodes_per_window"])
    timeout = float(budgets["timeout_seconds_per_window"])
    started = monotonic()
    nodes = 0
    raw_paths: list[list[dict[str, Any]]] = []
    truncated_by: list[str] = []

    def visit(cursor: int, previous_direction: str | None, path: list[dict[str, Any]]) -> None:
        nonlocal nodes
        if len(raw_paths) >= max_paths:
            if "path_cap" not in truncated_by:
                truncated_by.append("path_cap")
            return
        if nodes >= max_nodes:
            if "node_cap" not in truncated_by:
                truncated_by.append("node_cap")
            return
        if monotonic() - started >= timeout:
            if "timeout" not in truncated_by:
                truncated_by.append("timeout")
            return
        nodes += 1
        if cursor == window_end + 1:
            if path and (following_direction is None or str(path[-1]["direction"]) != following_direction):
                raw_paths.append([dict(edge) for edge in path])
            return
        for edge in graph.get(cursor, []):
            direction = str(edge["direction"])
            if direction == previous_direction:
                continue
            visit(int(edge["end_seg_idx"]) + 1, direction, [*path, edge])

    visit(window_start, prior_direction, [])
    proposals: list[dict[str, Any]] = []
    for path in raw_paths:
        signature = tuple((int(edge["start_seg_idx"]), int(edge["end_seg_idx"])) for edge in path)
        if signature == original_signature:
            continue
        summary = _combine_edge_previews(
            [
                preview_cache[(int(edge["start_seg_idx"]), int(edge["end_seg_idx"]), str(edge["direction"]).lower())]
                for edge in path
            ]
        )
        if not _preview_no_increase(summary, original_summary):
            continue
        delta = _preview_reduction(summary, original_summary)
        lower_trace = "lower_source_trace" in (scope.get("routes") or [])
        if not lower_trace and not delta["strict_improvement"]:
            continue
        prefix = tuple(
            [(int(edge["start_seg_idx"]), int(edge["end_seg_idx"])) for edge in selected[:left]]
            + list(signature)
            + [(int(edge["start_seg_idx"]), int(edge["end_seg_idx"])) for edge in selected[right + 1 :]]
        )
        proposals.append(
            {
                "prefix": prefix,
                "window_path": signature,
                "preview_delta": delta,
                "preview_equal_lower_trace": bool(
                    lower_trace and not delta["strict_improvement"]
                ),
            }
        )
    proposals.sort(
        key=lambda item: (
            item["preview_equal_lower_trace"],
            -sum(item["preview_delta"]["count_reduction"].values()),
            -sum(item["preview_delta"]["identity_reduction"].values()),
            -sum(item["preview_delta"]["root_reduction"].values()),
            item["window_path"],
        )
    )
    return proposals, {
        "reason": "enumerated",
        "window_start_seg_idx": window_start,
        "window_end_seg_idx": window_end,
        "selected_window_position": [left, right],
        "classifier_owned_edge_count": len(edges),
        "prefilter_pruned": dict(prefilter_pruned),
        "window_mode": scope.get("window_mode"),
        "predecessor_units": predecessor_units,
        "successor_units": successor_units,
        "nodes": nodes,
        "enumerated_path_count": len(raw_paths),
        "proposal_count": len(proposals),
        "elapsed_seconds": monotonic() - started,
        "truncated": bool(truncated_by),
        "truncated_by": truncated_by,
    }


def _known_rejection(error: RuntimeError) -> bool:
    text = str(error)
    return text.startswith("deferred_completion_selection_rejected:") or text == (
        "terminal pending reverse completion lost its exact pending suffix"
    )


def _full_chain_reclassified(
    incumbent: Mapping[str, Any], classifier_calls: Sequence[str]
) -> bool:
    required = {str(entry.get("level")) for entry in incumbent.get("levels") or []}
    actual = set(classifier_calls)
    return bool(required and "L0" in actual and required <= actual)


def _materialize(
    physical_l0: Sequence[Mapping[str, Any]],
    incumbent: Mapping[str, Any],
    incumbent_state: _State,
    *,
    symbol: str,
    max_level: int,
    changed_level: str,
    proposal: Sequence[Sequence[int]],
) -> tuple[dict[str, Any] | None, dict[str, Any], dict[str, dict[str, Any]]]:
    runtime_check("v54_local_quality_materialization_start")
    requested = tuple((int(edge[0]), int(edge[1])) for edge in proposal)
    execution_sink: dict[str, Any] = {"classifier_calls": []}
    try:
        candidate = _classify_postfilter_suffix(
            physical_l0,
            incumbent=incumbent,
            symbol=symbol,
            max_level=int(max_level),
            changed_level=changed_level,
            selection_prefix=requested,
            execution_sink=execution_sink,
        )
    except RuntimeError as exc:
        if not _known_rejection(exc):
            raise
        return None, {
            "reason": "typed_postfilter_suffix_rejected_prefix",
            "error": str(exc),
            "classifier_calls": list(execution_sink.get("classifier_calls") or []),
            "rebuilt_levels": list(execution_sink.get("classifier_calls") or []),
            "full_chain_reclassification": _full_chain_reclassified(
                incumbent, list(execution_sink.get("classifier_calls") or [])
            ),
            "unconditional_l0_restart": False,
        }, {}

    suffix_execution = dict(candidate.get("_suffix_execution") or {})
    classifier_calls = list(
        suffix_execution.get("classifier_calls")
        or execution_sink.get("classifier_calls")
        or []
    )
    candidate_levels = list(candidate.get("levels") or [])
    incumbent_levels = list(incumbent.get("levels") or [])
    changed_number = int(changed_level[1:])
    reused_lower_levels = [
        f"L{number}"
        for number in range(changed_number)
        if number < len(candidate_levels)
        and number < len(incumbent_levels)
        and candidate_levels[number] == incumbent_levels[number]
    ]
    reselected_lower_levels = [
        f"L{number}"
        for number in range(changed_number)
        if f"L{number}" not in reused_lower_levels
    ]
    report = {
        "reason": "materialized_through_typed_postfilter_suffix",
        "selection_override": {changed_level: [list(edge) for edge in requested]},
        "classifier_calls": classifier_calls,
        "rebuilt_levels": list(suffix_execution.get("rebuilt_levels") or classifier_calls),
        "reused_lower_levels": reused_lower_levels,
        "reselected_lower_levels": reselected_lower_levels,
        "reused_upper_levels": list(
            suffix_execution.get("reused_upper_levels") or []
        ),
        "terminated_on_empty_projection": bool(
            suffix_execution.get("terminated_on_empty_projection")
        ),
        "target_reached": bool(suffix_execution.get("target_reached")),
        "full_chain_reclassification": _full_chain_reclassified(incumbent, classifier_calls),
        "unconditional_l0_restart": False,
        "typed_repair_and_direct_lower_refinement_preserved": True,
    }
    if candidate.get("blocked") is True:
        report["reason"] = "typed_postfilter_suffix_blocked"
        return None, report, {}
    levels = candidate_levels
    number = changed_number
    if number >= len(levels):
        report["reason"] = "changed_level_missing_after_typed_suffix"
        return None, report, {}
    actual = _completed_prefix(levels[number])
    if actual != requested:
        report.update(
            reason="typed_postfilter_suffix_did_not_retain_proposal",
            requested_prefix=[list(edge) for edge in requested],
            actual_prefix=[list(edge) for edge in actual],
        )
        return None, report, {}
    incumbent_cold_short = any(
        (((entry.get("payload") or {}).get("whole_priority_diagnostics") or {}).get(
            "cold_short_pending_initialization"
        ) or {}).get("activated") is True
        for entry in incumbent.get("levels") or []
    )
    candidate_cold_short = any(
        (((entry.get("payload") or {}).get("whole_priority_diagnostics") or {}).get(
            "cold_short_pending_initialization"
        ) or {}).get("activated") is True
        for entry in levels
    )
    if candidate_cold_short and not incumbent_cold_short:
        report["reason"] = "candidate_introduced_v52_cold_short_pending"
        return None, report, {}

    frontiers: dict[str, dict[str, Any]] = {}
    for level, frontier in incumbent_state.frontiers.items():
        position = int(str(level).upper().lstrip("L") or 0)
        if (
            position < len(levels)
            and position < len(incumbent_state.levels)
            and list(
                (levels[position].get("payload") or {}).get("segments") or []
            )
            == list(
                (incumbent_state.levels[position].get("payload") or {}).get(
                    "segments"
                )
                or []
            )
            and _frontier_selected_prefix(frontier)
            == _completed_prefix(levels[position])
        ):
            frontiers[str(level).upper()] = dict(frontier)
    for level, capture in (candidate.get("_quality_frontiers") or {}).items():
        if not isinstance(capture, Mapping) or capture.get("status") != "bound":
            continue
        position = int(str(level).upper().lstrip("L") or 0)
        if position >= len(levels):
            continue
        rows = list((levels[position].get("payload") or {}).get("segments") or [])
        frontier = capture.get("frontier")
        prefix = _completed_prefix(levels[position])
        if (
            str(capture.get("input_revision") or "") == _revision(rows)
            and tuple(tuple(edge) for edge in capture.get("selected_prefix") or ())
            == prefix
            and isinstance(frontier, Mapping)
            and _frontier_selected_prefix(frontier) == prefix
        ):
            frontiers[str(level).upper()] = dict(frontier)
    runtime_check("v54_local_quality_materialization_complete")
    return candidate, report, frontiers


def _physical_segment_signature(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        tuple(sorted(_roots(row))),
        str(row.get("t1") or ""), row.get("p1"),
        str(row.get("t2") or ""), row.get("p2"),
        row.get("low"), row.get("high"),
        str(row.get("direction") or ""), bool(row.get("is_sure")),
    )


def _mapped_witness_indices(
    indices: Sequence[Any],
    rows_by_idx: Mapping[int, Mapping[str, Any]],
    *,
    key: str,
) -> tuple[Any, ...]:
    mapped: list[Any] = []
    for value in indices:
        if isinstance(value, bool):
            raise _UnmappableLocalityEvidence(f"{key}:boolean_index:{value!r}")
        try:
            index = int(value)
        except (TypeError, ValueError):
            raise _UnmappableLocalityEvidence(f"{key}:non_integer_index:{value!r}")
        row = rows_by_idx.get(index)
        if row is None:
            raise _UnmappableLocalityEvidence(f"{key}:unknown_source_index:{index}")
        mapped.append(("physical_segment", _physical_segment_signature(row)))
    return tuple(mapped)


def _normalize_witness(value: Any, rows_by_idx: Mapping[int, Mapping[str, Any]], key: str = "") -> Any:
    if (key.endswith("seg_idx") or key.endswith("_global_idx")) and value is not None:
        return _mapped_witness_indices([value], rows_by_idx, key=key)[0]
    if key in _WITNESS_RANGE_KEYS and value is not None:
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise _UnmappableLocalityEvidence(f"{key}:invalid_range:{value!r}")
        try:
            start, end = int(value[0]), int(value[1])
        except (TypeError, ValueError):
            raise _UnmappableLocalityEvidence(f"{key}:non_integer_range:{value!r}")
        if start > end:
            raise _UnmappableLocalityEvidence(f"{key}:reversed_range:{value!r}")
        return _mapped_witness_indices(
            range(start, end + 1), rows_by_idx, key=key
        )
    if key in _WITNESS_INDEX_LIST_KEYS and value is not None:
        if not isinstance(value, (list, tuple)):
            raise _UnmappableLocalityEvidence(f"{key}:invalid_index_list:{value!r}")
        return _mapped_witness_indices(value, rows_by_idx, key=key)
    if isinstance(value, Mapping):
        return tuple(
            (str(child_key), _normalize_witness(child, rows_by_idx, str(child_key)))
            for child_key, child in sorted(value.items(), key=lambda item: str(item[0]))
            if child_key not in _DERIVED_WITNESS_KEYS
        )
    if isinstance(value, (list, tuple)):
        return tuple(_normalize_witness(item, rows_by_idx, key) for item in value)
    if isinstance(value, float):
        return round(value, 12)
    return value


def _outside_snapshot(entry: Mapping[str, Any], cone: frozenset[int]) -> dict[str, Any]:
    payload = entry.get("payload") or {}
    rows = list(payload.get("segments") or [])
    rows_by_idx = {int(row["idx"]): row for row in rows}
    units: list[Any] = []
    ownership: list[Any] = []
    unit_external_endpoints: list[Any] = []
    unit_channels: list[Any] = []
    unit_witnesses: dict[Any, dict[str, Any]] = {}

    def channels(value: Any) -> tuple[tuple[str, str], ...]:
        found: list[tuple[str, str]] = []
        def visit(child: Any) -> None:
            if isinstance(child, Mapping):
                for child_key, nested in child.items():
                    if str(child_key) in {"confirmation_channel", "completion_channel"}:
                        found.append((str(child_key), str(nested or "")))
                    visit(nested)
            elif isinstance(child, (list, tuple)):
                for nested in child:
                    visit(nested)
        visit(value)
        return tuple(sorted(found))

    for unit in payload.get("final_units") or []:
        members = [rows_by_idx.get(int(idx)) for idx in unit.get("segment_indices") or []]
        members = [row for row in members if row is not None]
        roots = frozenset(root for row in members for root in _roots(row))
        semantics = (
            str(unit.get("unit_type") or ""),
            str(unit.get("direction") or ""),
            str(unit.get("completion_state") or ""),
            bool(unit.get("is_sure")),
        )
        ownership.extend((root, *semantics) for root in sorted(roots - cone))
        if members:
            start_roots = frozenset(_roots(members[0]))
            end_roots = frozenset(_roots(members[-1]))
            if start_roots and not start_roots.intersection(cone):
                unit_external_endpoints.append(
                    ("start", tuple(sorted(start_roots)), str(members[0].get("t1") or ""), unit.get("start_price", members[0].get("p1")), *semantics)
                )
            if end_roots and not end_roots.intersection(cone):
                unit_external_endpoints.append(
                    ("end", tuple(sorted(end_roots)), str(members[-1].get("t2") or ""), unit.get("end_price", members[-1].get("p2")), *semantics)
                )
        if roots and not roots.intersection(cone):
            first, last = members[0], members[-1]
            identity = (
                tuple(sorted(roots)),
                str(first.get("t1") or ""), unit.get("start_price", first.get("p1")),
                str(last.get("t2") or ""), unit.get("end_price", last.get("p2")),
                *semantics,
            )
            units.append(identity)
            raw_witness = unit.get("completion_confirmation_witness")
            unit_channels.append((identity, channels(raw_witness)))
            unit_witnesses[identity] = {
                "normalized": (
                    _normalize_witness(unit.get("completion_evidence"), rows_by_idx, "completion_evidence"),
                    _normalize_witness(raw_witness, rows_by_idx, "completion_confirmation_witness"),
                    _normalize_witness(unit.get("completion_confirming_seg_idx"), rows_by_idx, "completion_confirming_seg_idx"),
                ),
                "raw_witness": deepcopy(raw_witness),
                "raw_completion_evidence": deepcopy(unit.get("completion_evidence")),
                "raw_confirming_seg_idx": unit.get("completion_confirming_seg_idx"),
                "rows_by_idx": rows_by_idx,
            }
    formal: list[Any] = []
    all_formal: list[Any] = []
    formal_ownership: list[Any] = []
    formal_external_endpoints: list[Any] = []
    for row in entry.get("formal_next_segments") or []:
        roots = frozenset(_roots(row))
        semantics = (str(row.get("direction") or ""), bool(row.get("is_sure")))
        all_formal.append(_physical_segment_signature(row))
        formal_ownership.extend((root, *semantics) for root in sorted(roots - cone))
        if roots:
            ordered = sorted(roots)
            if ordered[0] not in cone:
                formal_external_endpoints.append(
                    ("start", ordered[0], str(row.get("t1") or ""), row.get("p1"), *semantics)
                )
            if ordered[-1] not in cone:
                formal_external_endpoints.append(
                    ("end", ordered[-1], str(row.get("t2") or ""), row.get("p2"), *semantics)
                )
        if roots and not roots.intersection(cone):
            formal.append(
                (
                    tuple(sorted(roots)), str(row.get("t1") or ""), row.get("p1"),
                    str(row.get("t2") or ""), row.get("p2"), row.get("low"),
                    row.get("high"), *semantics,
                )
            )
    return {
        "units": Counter(units),
        "unit_root_ownership": Counter(ownership),
        "unit_external_endpoints": Counter(unit_external_endpoints),
        "unit_channels": Counter(unit_channels),
        "unit_witnesses": unit_witnesses,
        "formal": Counter(formal),
        "all_formal": Counter(all_formal),
        "formal_root_ownership": Counter(formal_ownership),
        "formal_external_endpoints": Counter(formal_external_endpoints),
    }


def _cone_roots(
    before_entry: Mapping[str, Any],
    after_entry: Mapping[str, Any],
    frontier: Mapping[str, Any],
    proposal: Sequence[Sequence[int]],
    window_start: int,
    window_end: int,
) -> tuple[frozenset[int], frozenset[int]]:
    before_rows = list((before_entry.get("payload") or {}).get("segments") or [])
    after_rows = list((after_entry.get("payload") or {}).get("segments") or [])
    before_by_idx = {int(row["idx"]): row for row in before_rows}
    after_by_idx = {int(row["idx"]): row for row in after_rows}
    selected_coordinates = {
        (int(edge["start_seg_idx"]), int(edge["end_seg_idx"]))
        for edge in _completed_edges(before_entry)
        if int(edge["end_seg_idx"]) >= window_start
        and int(edge["start_seg_idx"]) <= window_end
    }
    selected_coordinates.update(
        (int(edge[0]), int(edge[1]))
        for edge in proposal
        if int(edge[1]) >= window_start and int(edge[0]) <= window_end
    )
    before_edit_indices = set(range(int(window_start), int(window_end) + 1))
    after_edit_indices = set(range(int(window_start), int(window_end) + 1))
    before_indices = set(before_edit_indices)
    after_indices = set(after_edit_indices)
    for edge in frontier.get("completed_edges") or []:
        coordinate = (int(edge["start_seg_idx"]), int(edge["end_seg_idx"]))
        if coordinate not in selected_coordinates:
            continue
        confirming = edge.get("completion_confirming_seg_idx")
        if confirming is not None:
            before_indices.add(int(confirming))
    def collect_dependencies(value: Any, indices: set[int], key: str = "") -> None:
            if isinstance(value, Mapping):
                for child_key, child in value.items():
                    if child_key in _DERIVED_WITNESS_KEYS:
                        continue
                    collect_dependencies(child, indices, str(child_key))
                return
            if isinstance(value, (list, tuple)):
                if key in _WITNESS_RANGE_KEYS and len(value) == 2:
                    try:
                        start, end = int(value[0]), int(value[1])
                    except (TypeError, ValueError):
                        raise _UnmappableLocalityEvidence(
                            f"{key}:non_integer_range:{value!r}"
                        )
                    else:
                        if start > end:
                            raise _UnmappableLocalityEvidence(
                                f"{key}:reversed_range:{value!r}"
                            )
                        indices.update(range(start, end + 1))
                        return
                if key in _WITNESS_INDEX_LIST_KEYS:
                    for child in value:
                        if isinstance(child, bool):
                            raise _UnmappableLocalityEvidence(
                                f"{key}:boolean_index:{child!r}"
                            )
                        try:
                            indices.add(int(child))
                        except (TypeError, ValueError):
                            raise _UnmappableLocalityEvidence(
                                f"{key}:non_integer_index:{child!r}"
                            )
                    return
                for child in value:
                    collect_dependencies(child, indices, key)
                return
            if (key.endswith("seg_idx") or key.endswith("_global_idx")) and value is not None:
                try:
                    indices.add(int(value))
                except (TypeError, ValueError):
                    raise _UnmappableLocalityEvidence(
                        f"{key}:non_integer_index:{value!r}"
                    )
    for entry, indices in (
        (before_entry, before_indices),
        (after_entry, after_indices),
    ):
        for unit in (entry.get("payload") or {}).get("final_units") or []:
            if int(unit.get("end_seg_idx", -1)) < window_start or int(unit.get("start_seg_idx", 10**18)) > window_end:
                continue
            confirming = unit.get("completion_confirming_seg_idx")
            if confirming is not None:
                indices.add(int(confirming))
            collect_dependencies(unit.get("completion_evidence"), indices, "completion_evidence")
            collect_dependencies(
                unit.get("completion_confirmation_witness"),
                indices,
                "completion_confirmation_witness",
            )
    missing_before = sorted(index for index in before_indices if index not in before_by_idx)
    missing_after = sorted(index for index in after_indices if index not in after_by_idx)
    if missing_before or missing_after:
        raise _UnmappableLocalityEvidence(
            f"cone_dependency_missing:before={missing_before}:after={missing_after}"
        )
    edit_roots = frozenset(
        [root for idx in before_edit_indices for root in _roots(before_by_idx[idx])]
        + [root for idx in after_edit_indices for root in _roots(after_by_idx[idx])]
    )
    read_roots = frozenset(
        [root for idx in before_indices for root in _roots(before_by_idx[idx])]
        + [root for idx in after_indices for root in _roots(after_by_idx[idx])]
    )
    return edit_roots, read_roots


def _normalized_roots(value: Any) -> frozenset[int]:
    roots: set[int] = set()
    if isinstance(value, tuple):
        if len(value) == 2 and value[0] == "physical_segment":
            signature = value[1]
            if isinstance(signature, tuple) and signature:
                roots.update(int(root) for root in signature[0])
        else:
            for child in value:
                roots.update(_normalized_roots(child))
    return frozenset(roots)


def _witness_dependency_reaudit(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    edit_roots: frozenset[int],
) -> dict[str, Any]:
    if before["raw_completion_evidence"] != after["raw_completion_evidence"]:
        return {"passed": False, "reason": "completion_evidence_changed"}
    differences: list[dict[str, Any]] = []

    def visit(
        old: Any,
        new: Any,
        old_rows: Mapping[int, Mapping[str, Any]],
        new_rows: Mapping[int, Mapping[str, Any]],
        *,
        path: tuple[str, ...] = (),
        old_parent: Mapping[str, Any] | None = None,
        new_parent: Mapping[str, Any] | None = None,
    ) -> bool:
        if isinstance(old, Mapping) and isinstance(new, Mapping):
            if set(old) != set(new):
                differences.append({"path": list(path), "reason": "mapping_keys_changed"})
                return False
            return all(
                visit(
                    old[key], new[key], old_rows, new_rows,
                    path=(*path, str(key)), old_parent=old, new_parent=new,
                )
                for key in sorted(old, key=str)
                if key not in _DERIVED_WITNESS_KEYS
            )
        if isinstance(old, (list, tuple)) and isinstance(new, (list, tuple)):
            key = path[-1] if path else ""
            if key in _WITNESS_RANGE_KEYS or key in _WITNESS_INDEX_LIST_KEYS:
                old_normalized = _normalize_witness(old, old_rows, key)
                new_normalized = _normalize_witness(new, new_rows, key)
                if old_normalized == new_normalized:
                    return True
                changed_roots = _normalized_roots(old_normalized) | _normalized_roots(new_normalized)
                passed = bool(changed_roots) and changed_roots.issubset(edit_roots)
                differences.append({"path": list(path), "kind": "physical_coordinate_binding", "old_binding": old_normalized, "new_binding": new_normalized, "changed_roots": sorted(changed_roots), "passed": passed})
                return passed
            if len(old) != len(new):
                differences.append({"path": list(path), "reason": "sequence_length_changed"})
                return False
            return all(
                visit(x, y, old_rows, new_rows, path=(*path, str(position)))
                for position, (x, y) in enumerate(zip(old, new))
            )
        key = path[-1] if path else ""
        if key.endswith("seg_idx") or key.endswith("_global_idx"):
            old_normalized = _normalize_witness(old, old_rows, key)
            new_normalized = _normalize_witness(new, new_rows, key)
            if old_normalized == new_normalized:
                return True
            changed_roots = _normalized_roots(old_normalized) | _normalized_roots(new_normalized)
            passed = bool(changed_roots) and changed_roots.issubset(edit_roots)
            differences.append({"path": list(path), "kind": "physical_coordinate_binding", "old_binding": old_normalized, "new_binding": new_normalized, "changed_roots": sorted(changed_roots), "passed": passed})
            return passed
        if old == new:
            return True
        if key in {"return_low", "return_high"} and old_parent and new_parent:
            field = "low" if key.endswith("low") else "high"
            old_idx, new_idx = old_parent.get("return_global_idx"), new_parent.get("return_global_idx")
            try:
                old_row, new_row = old_rows[int(old_idx)], new_rows[int(new_idx)]
                old_number, new_number = float(old), float(new)
                expected_old, expected_new = float(old_row[field]), float(new_row[field])
            except (KeyError, TypeError, ValueError):
                differences.append({"path": list(path), "reason": "return_price_dependency_unverifiable"})
                return False
            dependency_roots = frozenset(_roots(old_row)) | frozenset(_roots(new_row))
            passed = (
                abs(old_number - expected_old) <= 1e-9
                and abs(new_number - expected_new) <= 1e-9
                and _physical_segment_signature(old_row) != _physical_segment_signature(new_row)
                and dependency_roots.issubset(edit_roots)
            )
            differences.append({"path": list(path), "kind": "return_row_price_rebuilt", "field": field, "old_value": old, "new_value": new, "old_dependency_signature": _physical_segment_signature(old_row), "new_dependency_signature": _physical_segment_signature(new_row), "dependency_roots": sorted(dependency_roots), "passed": passed})
            return passed
        differences.append({"path": list(path), "reason": "unapproved_witness_field_changed", "old": old, "new": new})
        return False

    witness_passed = visit(
        before["raw_witness"], after["raw_witness"],
        before["rows_by_idx"], after["rows_by_idx"],
        path=("completion_confirmation_witness",),
    )
    confirming_passed = visit(
        before.get("raw_confirming_seg_idx"),
        after.get("raw_confirming_seg_idx"),
        before["rows_by_idx"],
        after["rows_by_idx"],
        path=("completion_confirming_seg_idx",),
    )
    return {
        "passed": bool(witness_passed and confirming_passed and differences),
        "differences": differences,
    }


def _locality_gate(
    candidate: _State,
    incumbent: _State,
    edit_roots: frozenset[int],
    read_roots: frozenset[int],
) -> dict[str, Any]:
    reasons: list[dict[str, Any]] = []
    level_evidence: dict[str, Any] = {}
    if not candidate.levels or not incumbent.levels:
        return {"eligible": False, "rejection_reasons": [{"reason": "missing_levels"}], "levels": {}}
    before_l0 = list((incumbent.levels[0].get("payload") or {}).get("segments") or [])
    after_l0 = list((candidate.levels[0].get("payload") or {}).get("segments") or [])
    l0_before = [
        (tuple(sorted(_roots(row))), str(row.get("t1") or ""), row.get("p1"), str(row.get("t2") or ""), row.get("p2"), row.get("low"), row.get("high"), str(row.get("direction") or ""), bool(row.get("is_sure")))
        for row in before_l0
    ]
    l0_after = [
        (tuple(sorted(_roots(row))), str(row.get("t1") or ""), row.get("p1"), str(row.get("t2") or ""), row.get("p2"), row.get("low"), row.get("high"), str(row.get("direction") or ""), bool(row.get("is_sure")))
        for row in after_l0
    ]
    if l0_before != l0_after:
        reasons.append({"level": "L0", "reason": "physical_L0_input_changed"})
    for position, before_entry in enumerate(incumbent.levels):
        level = str(before_entry.get("level") or f"L{position}")
        if position >= len(candidate.levels):
            reasons.append({"level": level, "reason": "level_missing_after_candidate"})
            continue
        try:
            before = _outside_snapshot(before_entry, edit_roots)
            after = _outside_snapshot(candidate.levels[position], edit_roots)
        except _UnmappableLocalityEvidence as exc:
            reasons.append(
                {
                    "level": level,
                    "reason": "completion_witness_physical_mapping_unverifiable",
                    "detail": str(exc),
                }
            )
            continue
        comparisons = {
            key: before[key] == after[key]
            for key in (
                "units",
                "unit_root_ownership",
                "unit_external_endpoints",
                "unit_channels",
                "formal",
                "formal_root_ownership",
                "formal_external_endpoints",
            )
        }
        level_evidence[level] = comparisons
        for key, passed in comparisons.items():
            if not passed:
                reasons.append({"level": level, "reason": f"outside_edit_cone_{key}_changed"})
        dependency_reaudit: list[dict[str, Any]] = []
        if comparisons.get("units") and comparisons.get("unit_channels"):
            for identity, before_witness in before["unit_witnesses"].items():
                after_witness = after["unit_witnesses"].get(identity)
                if after_witness is None or before_witness["normalized"] == after_witness["normalized"]:
                    continue
                reaudit = _witness_dependency_reaudit(
                    before_witness, after_witness, edit_roots
                )
                changed_dependency_roots = sorted(
                    {
                        int(root)
                        for difference in reaudit.get("differences") or []
                        for root in (
                            difference.get("changed_roots")
                            or difference.get("dependency_roots")
                            or []
                        )
                    }
                )
                formal_geometry_unchanged = before["all_formal"] == after["all_formal"]
                before_audit = audit_final_same_level_walks(before_entry.get("payload") or {})
                after_audit = audit_final_same_level_walks(
                    (candidate.levels[position].get("payload") or {})
                )
                audit_passed = not before_audit.get("fail_count") and not after_audit.get("fail_count")
                passed = bool(reaudit.get("passed") and formal_geometry_unchanged and audit_passed)
                record = {
                    "unit_physical_identity": identity,
                    "changed_dependency_roots": changed_dependency_roots,
                    "changed_dependency_roots_within_edit": set(changed_dependency_roots).issubset(edit_roots),
                    "edit_root_count": len(edit_roots),
                    "read_root_count": len(read_roots),
                    "witness_field_reaudit": reaudit,
                    "formal_geometry_unchanged": formal_geometry_unchanged,
                    "before_audit_fail_count": int(before_audit.get("fail_count") or 0),
                    "after_audit_fail_count": int(after_audit.get("fail_count") or 0),
                    "passed": passed,
                }
                dependency_reaudit.append(record)
                if not passed:
                    reasons.append({"level": level, "reason": "outside_unit_completion_dependency_reaudit_failed", "unit_revision": _revision(identity)})
        level_evidence[level]["dependency_reaudit"] = dependency_reaudit
    return {
        "eligible": not reasons,
        "edit_root_count": len(edit_roots),
        "edit_root_revision": _revision(sorted(edit_roots)),
        "read_root_count": len(read_roots),
        "read_root_revision": _revision(sorted(read_roots)),
        "rejection_reasons": reasons,
        "levels": level_evidence,
    }


def _counts(diagnostic: Mapping[str, Any]) -> dict[str, Any]:
    summary = diagnostic.get("summary") or {}
    return {
        "completed_walk_count": int(summary.get("completed_walk_count") or 0),
        "endpoint_quality_issue_count": int(summary.get("endpoint_quality_issue_count") or 0),
        "route_counts": deepcopy(summary.get("completed_record_route_counts") or {}),
    }


def _has_endpoint_improvement(gate: Mapping[str, Any]) -> bool:
    """Exclude coverage/segment-count-only changes from endpoint adoption."""
    for improvement in gate.get("improvements") or []:
        kind = str(improvement.get("kind") or "")
        if (
            "physical_bad_endpoint_removed" in kind
            or "bad_roots_reduced" in kind
            or "failure_count_reduced" in kind
            or kind == "projection_hidden_count_reduced"
        ):
            return True
    return False


def _problem_ledger(
    diagnostic: Mapping[str, Any],
    *,
    symbol: str,
    problem_records: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    source = [
        dict(record)
        for record in (problem_records or diagnostic.get("records") or [])
        if str(record.get("symbol") or symbol) == symbol
        and str(record.get("route") or "") in {"", "same_level_endpoint_ranking", "lower_source_trace"}
    ]
    diagnosed = {
        (
            str(record.get("execution_level") or "").upper(),
            int(record.get("start_seg_idx", record.get("start", -1))),
            int(record.get("end_seg_idx", record.get("end", -1))),
        ): record
        for record in diagnostic.get("records") or []
        if record.get("start_seg_idx", record.get("start")) is not None
    }
    ledger = []
    for position, record in enumerate(source, 1):
        key = (
            str(record.get("execution_level") or "").upper(),
            int(record.get("start_seg_idx", record.get("start", -1))),
            int(record.get("end_seg_idx", record.get("end", -1))),
        )
        current = diagnosed.get(key)
        ledger.append(
            {
                "problem_id": str(record.get("id") or f"diagnostic-{position:04d}"),
                "symbol": symbol,
                "execution_level": key[0],
                "start_seg_idx": key[1],
                "end_seg_idx": key[2],
                "diagnostic_route": (current or {}).get("route"),
                "diagnostic_record_key": _record_key(current) if current else None,
                "screen_status": "screened",
                "coverage_status": "covered" if current is not None else "screened_unbound",
                "attempt_ids": [],
                "accepted_change_ids": [],
            }
        )
    return ledger


def refine_local_endpoint_quality(
    physical_l0: Sequence[Mapping[str, Any]],
    *,
    baseline: Mapping[str, Any],
    symbol: str,
    max_level: int = 4,
    budgets: Mapping[str, Any] | None = None,
    problem_records: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return the accepted production chain plus bounded-search evidence."""
    if int(max_level) not in {1, 2, 3, 4}:
        raise ValueError("local quality selection max_level must be between 1 and 4")
    if str(baseline.get("symbol") or symbol) != str(symbol):
        raise ValueError("local quality baseline symbol mismatch")
    if not joint_cold_full_selection_allowed(physical_l0, "L0"):
        raise RuntimeError("local_quality_selection_requires_verified_cold_full_scope")
    if baseline.get("blocked") is True:
        raise RuntimeError("local_quality_selection_requires_hard_clean_baseline")
    limits = dict(DEFAULT_BUDGETS)
    for key, value in (budgets or {}).items():
        if key not in limits:
            raise ValueError(f"unknown local quality budget: {key}")
        limits[key] = value
    if any(float(value) <= 0 for value in limits.values()):
        raise ValueError("local quality budgets must be positive")

    physical_revision = _revision(list(physical_l0))
    original = deepcopy(dict(baseline))
    diagnostic_before = diagnose_endpoint_quality(original)
    ledger = _problem_ledger(
        diagnostic_before, symbol=str(symbol), problem_records=problem_records
    )
    initial_scopes = _quality_scopes(diagnostic_before)
    problem_levels = {str(scope["level"]) for scope in initial_scopes}
    original_frontiers, frontier_evidence = _frontiers_for_levels(
        original, str(symbol), problem_levels
    )
    original_state = _state(original, original_frontiers, baseline=True)
    if not all(
        original_state.metrics.get(name) is True
        for name in (
            "all_hard_clean",
            "all_unit_root_exact_once",
            "all_formal_projection_root_exact",
            "chain_links_exact",
            "chain_geometry_exact",
        )
    ):
        raise RuntimeError("local_quality_selection_requires_hard_clean_baseline")
    incumbent = original
    incumbent_frontiers = original_frontiers
    incumbent_state = original_state
    attempts: list[dict[str, Any]] = []
    accepted_changes: list[dict[str, Any]] = []
    window_limits: list[dict[str, Any]] = []
    attempted_prefixes: set[tuple[str, tuple[tuple[int, int], ...], str]] = set()
    materializations = 0
    graph_cache_before_candidates = classifier_candidate_graph_cache_snapshot()

    for iteration in range(int(limits["max_accepted_iterations"])):
        runtime_check("v54_local_quality_iteration")
        if iteration == 0:
            diagnostic = diagnostic_before
            scopes = initial_scopes
        else:
            diagnostic = diagnose_endpoint_quality(incumbent)
            scopes = _quality_scopes(diagnostic)
        missing_frontier_levels = {
            str(scope["level"])
            for scope in scopes
            if str(scope["level"]) not in incumbent_frontiers
        }
        if missing_frontier_levels:
            rebound_frontiers, rebound_evidence = _frontiers_for_levels(
                incumbent, str(symbol), missing_frontier_levels
            )
            incumbent_frontiers.update(rebound_frontiers)
            frontier_evidence.extend(
                {**row, "iteration": iteration + 1, "phase": "accepted_candidate_rebind"}
                for row in rebound_evidence
            )
            incumbent_state = _state(
                incumbent, incumbent_frontiers, baseline=(incumbent is original)
            )
        if materializations >= int(limits["max_materializations_per_symbol"]):
            window_limits.append(
                {
                    "iteration": iteration + 1,
                    "reason": "materialization_budget_exhausted",
                    "omitted_scope_count": len(scopes),
                    "truncated": True,
                    "materialization_budget_omitted": True,
                }
            )
            break
        accepted_this_iteration = False
        level_entries = _level_map(incumbent)
        scope_indices: dict[str, _ScopeInputIndex] = {}
        for scope_position, scope in enumerate(scopes, 1):
            runtime_check("v54_local_quality_scope")
            level = str(scope["level"])
            entry = level_entries.get(level)
            frontier = incumbent_frontiers.get(level)
            scope_id = f"I{iteration + 1:02d}-S{scope_position:03d}"
            if entry is None or not frontier:
                window_limits.append({"scope_id": scope_id, **scope, "reason": "level_or_frontier_missing", "truncated": False})
                continue
            level_metrics = (incumbent_state.metrics.get("levels") or {}).get(level) or {}
            if level not in scope_indices:
                scope_indices[level] = _ScopeInputIndex(entry, frontier, level_metrics, level=level)
            proposals, enumeration = _enumerate_scope(
                entry,
                frontier,
                level_metrics,
                scope,
                limits,
                prepared=scope_indices[level],
            )
            window_limits.append({"scope_id": scope_id, **scope, **enumeration})
            for proposal in proposals:
                runtime_check("v54_local_quality_proposal")
                if materializations >= int(limits["max_materializations_per_symbol"]):
                    window_limits[-1]["materialization_budget_omitted"] = True
                    break
                prefix = tuple(tuple(edge) for edge in proposal["prefix"])
                cache_key = (level, prefix, incumbent_state.state_id)
                if cache_key in attempted_prefixes:
                    continue
                attempted_prefixes.add(cache_key)
                materializations += 1
                attempt_id = f"A{materializations:03d}"
                window = (
                    int(enumeration["window_start_seg_idx"]),
                    int(enumeration["window_end_seg_idx"]),
                ) if level == "L0" else None
                edit_roots = frozenset(
                    root
                    for row in (entry.get("payload") or {}).get("segments") or []
                    if level in {"L0", "L1"}
                    and int(enumeration["window_start_seg_idx"]) <= int(row["idx"])
                    <= int(enumeration["window_end_seg_idx"])
                    for root in _roots(row)
                )
                with use_candidate_window(window), use_l1_edit_roots(edit_roots), use_projected_candidate_scope():
                    candidate, materialization, candidate_frontiers = _materialize(
                        physical_l0,
                        incumbent,
                        incumbent_state,
                        symbol=str(symbol),
                        max_level=int(max_level),
                        changed_level=level,
                        proposal=prefix,
                    )
                attempt: dict[str, Any] = {
                    "attempt_id": attempt_id,
                    "iteration": iteration + 1,
                    "scope_id": scope_id,
                    "level": level,
                    "focus": [scope["focus_start_seg_idx"], scope["focus_end_seg_idx"]],
                    "record_keys": list(scope.get("record_keys") or []),
                    "proposal_prefix": [list(edge) for edge in prefix],
                    "preview_delta": proposal["preview_delta"],
                    "materialization": materialization,
                    "adopted": False,
                }
                attempts.append(attempt)
                if candidate is None:
                    continue
                candidate_state = _state(candidate, candidate_frontiers, baseline=False)
                if not all(
                    candidate_state.metrics.get(name) is True
                    for name in (
                        "all_hard_clean",
                        "all_unit_root_exact_once",
                        "all_formal_projection_root_exact",
                        "chain_links_exact",
                        "chain_geometry_exact",
                    )
                ):
                    materialization["reason"] = "typed_postfilter_suffix_chain_gate_failed"
                    continue
                window_start = int(enumeration["window_start_seg_idx"])
                window_end = int(enumeration["window_end_seg_idx"])
                gate_current = _final_gate(candidate_state, incumbent_state, int(max_level))
                gate_original = _final_gate(candidate_state, original_state, int(max_level))
                candidate_entry = _level_map(candidate).get(level)
                try:
                    if candidate_entry is None:
                        raise _UnmappableLocalityEvidence(
                            f"candidate_entry_missing:{level}"
                        )
                    edit_roots, read_roots = _cone_roots(
                        entry,
                        candidate_entry,
                        frontier,
                        prefix,
                        window_start,
                        window_end,
                    )
                except _UnmappableLocalityEvidence as exc:
                    edit_roots = frozenset()
                    read_roots = frozenset()
                    locality = {
                        "eligible": False,
                        "edit_root_count": 0,
                        "read_root_count": 0,
                        "rejection_reasons": [
                            {
                                "level": level,
                                "reason": "completion_witness_physical_mapping_unverifiable",
                                "detail": str(exc),
                            }
                        ],
                        "levels": {},
                    }
                else:
                    locality = _locality_gate(
                        candidate_state,
                        incumbent_state,
                        edit_roots,
                        read_roots,
                    )
                attempt["edit_root_indices"] = sorted(edit_roots)
                attempt["read_root_indices"] = sorted(read_roots)
                attempt.update(
                    gate_against_incumbent=gate_current,
                    gate_against_original_baseline=gate_original,
                    locality_gate=locality,
                    endpoint_improvement_proved_against_incumbent=(
                        _has_endpoint_improvement(gate_current)
                    ),
                    endpoint_improvement_proved_against_original=(
                        _has_endpoint_improvement(gate_original)
                    ),
                )
                if not (
                    gate_current.get("eligible") is True
                    and gate_original.get("eligible") is True
                    and locality.get("eligible") is True
                    and attempt["endpoint_improvement_proved_against_incumbent"] is True
                    and attempt["endpoint_improvement_proved_against_original"] is True
                ):
                    continue
                change_id = f"C{len(accepted_changes) + 1:02d}"
                attempt["adopted"] = True
                attempt["accepted_change_id"] = change_id
                accepted_changes.append(
                    {
                        "change_id": change_id,
                        "attempt_id": attempt_id,
                        "iteration": iteration + 1,
                        "level": level,
                        "window": [window_start, window_end],
                        "edit_root_indices": sorted(edit_roots),
                        "read_root_indices": sorted(read_roots),
                        "dependency_reaudit": {
                            level_name: evidence.get("dependency_reaudit") or []
                            for level_name, evidence in (locality.get("levels") or {}).items()
                            if evidence.get("dependency_reaudit")
                        },
                        "improvements": deepcopy(gate_original.get("improvements") or []),
                    }
                )
                incumbent = candidate
                incumbent_frontiers = candidate_frontiers
                incumbent_state = candidate_state
                accepted_this_iteration = True
                break
            if accepted_this_iteration or materializations >= int(limits["max_materializations_per_symbol"]):
                break
        if not accepted_this_iteration:
            break

    if _revision(list(physical_l0)) != physical_revision:
        raise RuntimeError("local_quality_physical_input_mutated")
    diagnostic_after = diagnostic_before
    if accepted_changes:
        # The last rejected iteration already diagnosed this exact incumbent.
        # Reuse only when its complete content still matches that diagnosis.
        diagnostic_after = (
            diagnostic
            if diagnostic.get("classification_unchanged") is True
            and diagnostic.get("classification_input_revision_after")
            == _revision(incumbent)
            else diagnose_endpoint_quality(incumbent)
        )
    graph_cache_after_candidates = classifier_candidate_graph_cache_snapshot()
    graph_cache_candidate_delta = _cache_counter_delta(
        graph_cache_before_candidates, graph_cache_after_candidates
    )
    for row in ledger:
        for attempt in attempts:
            if row.get("diagnostic_record_key") in attempt.get("record_keys", []):
                row["attempt_ids"].append(attempt["attempt_id"])
                if attempt.get("accepted_change_id"):
                    row["accepted_change_ids"].append(attempt["accepted_change_id"])
        if materializations >= int(limits["max_materializations_per_symbol"]) and not row["attempt_ids"]:
            row["coverage_status"] = "omitted_budget"
    result = {
        key: deepcopy(value)
        for key, value in incumbent.items()
        if key not in {"native_levels", "_quality_frontiers", "_suffix_execution"}
    }
    result.update(
        {
            "symbol": str(symbol),
            "requested_max_level": int(max_level),
            "status": "complete",
            "diagnostic_before": diagnostic_before,
            "diagnostic_after": diagnostic_after,
            "problem_ledger": ledger,
            "quality_selection": {
                "version": POLICY_VERSION,
                "status": "selected" if accepted_changes else "baseline_retained",
                "reason": (
                    "local_endpoint_improvement_selected"
                    if accepted_changes
                    else "no_quality_problems"
                    if not initial_scopes
                    else "no_eligible_local_improvement"
                ),
                "baseline_counts": _counts(diagnostic_before),
                "after_counts": _counts(diagnostic_after),
                "attempts": attempts,
                "accepted_changes": accepted_changes,
                "materializations": materializations,
                "budgets": deepcopy(limits),
                "limits": {
                    "materializations_used": materializations,
                    "materialization_budget_exhausted": materializations >= int(limits["max_materializations_per_symbol"]),
                    "accepted_iteration_count": len(accepted_changes),
                    "accepted_iteration_budget_exhausted": len(accepted_changes) >= int(limits["max_accepted_iterations"]),
                    "windows": window_limits,
                    "budget_exhaustion_is_not_no_solution": True,
                },
                "global_R2_invoked": False,
                "global_R3_invoked": False,
                "original_baseline_retained": not accepted_changes,
                "physical_l0_revision": physical_revision,
                "problem_driven_execution": {
                    "initial_scope_count": len(initial_scopes),
                    "initial_problem_levels": sorted(problem_levels),
                    "baseline_frontiers": frontier_evidence,
                    "baseline_frontier_classifier_calls": sum(
                        int(row.get("classifier_calls") or 0)
                        for row in frontier_evidence
                    ),
                    "candidate_classifier_calls": sum(
                        len((attempt.get("materialization") or {}).get("classifier_calls") or [])
                        for attempt in attempts
                    ),
                    "no_problem_reclassification_skipped": not initial_scopes,
                    "candidate_full_chain_reclassification": any(
                        (attempt.get("materialization") or {}).get("full_chain_reclassification")
                        is True
                        for attempt in attempts
                    ),
                    "unconditional_l0_restart": False,
                    "candidate_graph_cache": {
                        "active": bool(
                            graph_cache_before_candidates.get("active")
                            and graph_cache_after_candidates.get("active")
                        ),
                        "before": graph_cache_before_candidates,
                        "after": graph_cache_after_candidates,
                        "delta": graph_cache_candidate_delta,
                        "graph_reuse_hits": int(
                            graph_cache_candidate_delta.get("hits") or 0
                        ),
                        "graph_rebuild_misses": int(
                            graph_cache_candidate_delta.get("misses") or 0
                        ),
                        "classifier_calls_are_not_graph_rebuilds": True,
                    },
                },
                "unknown_exceptions": "raise",
            },
        }
    )
    return result


__all__ = ["DEFAULT_BUDGETS", "POLICY_VERSION", "refine_local_endpoint_quality"]
