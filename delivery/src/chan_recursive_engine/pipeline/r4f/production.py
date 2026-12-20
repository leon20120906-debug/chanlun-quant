"""MT5 integration. Every offset belongs to the current physical source stream."""
from __future__ import annotations

from contextvars import ContextVar
from copy import deepcopy
import hashlib
import json

from ..._release import R4F_RULE
from .. import same_level_recursive as recursive
from .. import frozen_pending_incremental as frozen
from ..final_walk_audit import _AUDIT_REPLAY_CACHE, _v2_centers_from_selected_roles
from ..l0_movement_classifier import _block_to_final_unit, _l0_v2_hard_structure_violations
from ..search_runtime import RuntimeBudgetIncomplete
from ..v26_tail_scope import resolve_tail_scope, rule_change_rebaseline_enabled
from . import R4FBlocked, layers71, solve71, v71
from .evidence import Graph, base, completion_available_frontier

# Only the caller that checked the previous production state may supply this
# prefix. Never accept it from an audit payload or from an offline checkpoint.
_PREFIX = ContextVar("r4f_verified_prefix", default=None)
_STATE_ONLY = {"dynamic", "root_range", "source_root_l0_segment_indices"}


def _require(ok, reason):
    if not ok:
        raise RuntimeError("r4f_" + reason)


def _digest(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def _inputs(raw, level):
    """Use only explicit price/time/confirmation fields and real root identities."""
    result = []
    previous = None
    for i, r in enumerate(raw, 1):
        fields = set(r.get("_v60_observation_explicit_source_fields", r))
        _require({"p1", "p2", "high", "low", "t1", "t2", "is_sure"} <= fields
                 and fields.intersection({"dir", "direction"}), "incomplete_source")
        roots = list(r["source_root_l0_segment_indices"])
        _require(type(r["idx"]) is int and r["idx"] == i and roots and roots[0] > 0
                 and roots == list(range(roots[0], roots[-1] + 1))
                 and (previous is None or previous + 1 == roots[0]), "physical_gap")
        previous = roots[-1]
        row = {key: r[key] for key in (
            "idx", "name", "p1", "p2", "low", "high", "t1", "t2", "dir",
            "direction", "is_sure", "source_level", "source_level_local_indices",
            "source_root_l0_segment_indices",
        )}
        if level:
            _require(r["is_sure"] is True and r["source_level"] == f"L{level - 1}"
                     and r["seen_root"] == r["confirmation_l0_seg_idx"]
                     and r["seen_root"] >= roots[-1], "invalid_parent_clock")
            row["seen_root"] = r["seen_root"]
        else:
            _require(len(roots) == 1 and r["source_level"] == "L0_input"
                     and list(r["source_level_local_indices"]) == roots, "invalid_l0")
        result.append(row)
    return result


def _solve(rows, level, locked):
    runner = (layers71._batch_ends, layers71._head, layers71._graph) if level else (
        lambda data: range(1, len(data) + 1), v71._head, Graph,
    )
    result = v71.play_batches(rows, "guarded", level, 0, None, *runner, locked=locked)
    status = result["status"]
    if status.startswith("budget"):
        raise RuntimeBudgetIncomplete(f"r4f_L{level}", reason=status)
    _require(status == "complete" and result["calls"] == result["source_count"],
             f"unread_or_empty:L{level}:{status}")
    if result["tail_status"] == "blocked":
        raise R4FBlocked(f"r4f_blocked:L{level}:{result['frozen']}:{result['until']}")
    return result


def _clock(row):
    return row.get("seen_root", row["source_root_l0_segment_indices"][-1])


def _edge_from_unit(unit):
    return dict(unit["r4f_edge"], proof=unit["completion_confirmation_witness"],
                roles=unit["l0_whole_priority_role_facts"])


def _materialize(rows, result):
    by_idx = {r["idx"]: r for r in rows}
    units = []
    edges = result["units"]
    start = edges[0]["lo"] if edges else result["start"] - 1
    if start:
        prefix = base._nonwalk(rows[:start], "historical_prefix_residual",
                               "clipped_history_before_dynamic_directional_extreme_anchor")
        prefix["final_unit_id"] = 0
        units.append(prefix)
    cursor = start
    for edge in edges:
        end, read = edge["hi"], edge["at"]
        _require(edge["lo"] == cursor and cursor < end <= edge["event"] <= read <= len(rows)
                 and completion_available_frontier(edge["proof"]) <= read, "edge_clock_or_gap")
        block = dict(edge["candidate"], segment_indices=list(range(cursor + 1, end + 1)),
                     direction=edge["direction"], partition_profile=R4F_RULE)
        unit = _block_to_final_unit(
            unit_id=len(units), label=f"R4F.{cursor + 1}-{end}", source_layer="ver9_whole_priority",
            source_stage1_trend_ids=[], block=block, segment_by_idx=by_idx,
        )
        _require(unit["unit_type"] == "walk" and unit["start_price"] == edge["x"]
                 and unit["end_price"] == edge["y"], "changed_endpoint")
        unit.update(
            is_sure=True, completion_state="complete", recursive_projection_blocked=False,
            source_atoms_all_confirmed=True, completion_evidence=edge["reason"],
            completion_confirmation_witness=edge["proof"], completion_confirming_seg_idx=edge["event"],
            decision_asof_seg_idx=read, confirmation_l0_seg_idx=_clock(by_idx[read]),
            r4f_root_anchor=by_idx[cursor + 1]["source_root_l0_segment_indices"][0] - 1,
            r4f_root_end=by_idx[end]["source_root_l0_segment_indices"][-1],
            r4f_event_seen_l0=_clock(by_idx[edge["event"]]),
            l0_whole_priority_role_facts=edge["roles"], hard_structure_violations=[],
            r4f_edge={k: v for k, v in edge.items() if k not in {"proof", "roles"}},
        )
        units.append(unit)
        cursor = end
    if cursor < len(rows):
        tail = rows[cursor:]
        unit = base._nonwalk(tail, "boundary_pending", "rightmost_walk_still_forming")
        unit.update(final_unit_id=len(units), completion_state="forming", forming_kind="raw_pending",
                    direction=tail[0]["direction"], full_source_range_retained=True,
                    source_atoms_all_confirmed=all(r["is_sure"] for r in tail),
                    r4f_tail_status=result["tail_status"])
        units.append(unit)
    return units


def _check_special_evidence(rows, edges, pos, level):
    """Reconstruct hard cuts and bridge evidence on the actual decision batch."""
    edge = edges[pos]
    freeze = edge.get("freeze_boundary_witness")
    if not freeze and edge["reason"] != solve71.CENTER_EXIT_BRIDGE:
        return
    first = edge["source_domain"]
    previous = next((e for e in reversed(edges[:pos]) if e["hi"] == first - 1), None)
    window = v71.normalize(rows[first - 1:edge["at"]])
    graph = layers71._graph(window, previous) if level else Graph(window, previous)
    if freeze:
        a, b = edge["lo"] - first + 1, edge["hi"] - first + 1
        rebuilt = solve71.guarded_freeze_boundary_witness(graph, a, b, edge["at"])
        _require(rebuilt and _digest(rebuilt) == _digest(freeze), "hard_cut_mismatch")
    if edge["reason"] != solve71.CENTER_EXIT_BRIDGE:
        return
    _require(previous is not None and previous["at"] < edge["at"] and pos + 1 < len(edges),
             "unanchored_bridge")
    _require(not solve71.enumerate_paths(graph), "bridge_over_native_path")
    nxt = edges[pos + 1]
    a, b, c = (value - first + 1 for value in (edge["lo"], edge["hi"], nxt["hi"]))
    proof = solve71.center_exit_bridges(graph).get((a, b))
    _require(proof and proof["bridge_required_next_offset"] == c and nxt["lo"] == edge["hi"]
             and nxt["at"] == edge["at"] and nxt["reason"] == "immediate_strict_reverse"
             and _digest(graph.proofs[b, c]) == _digest(nxt["proof"])
             and _digest(proof) == _digest(edge["proof"]), "unbound_bridge")


def audit(payload):
    """Rebuild from sources before projection. Stored audit flags cannot grant completion."""
    level = int(payload["base_level"][1:])
    _require(payload["rule_version"] == R4F_RULE and payload["rules"]["engine"] == R4F_RULE
             and payload["rules"]["endpoint_policy"] == "legacy_compatible", "audit_profile")
    rows = _inputs(payload["segments"], level)
    active = _PREFIX.get()
    locked = ()
    if active is not None:
        _require(active[:2] == (level, _digest(rows)), "audit_scope_mismatch")
        locked = active[2]
    # Projection and publication can request the same independent audit.
    # Restrict sharing to one build and never use a frozen-tail receipt as a full audit.
    actual = payload["final_units"]
    cache = _AUDIT_REPLAY_CACHE.get() if active is None else None
    if cache is not None:
        key = _digest([payload["rule_version"], payload["rules"], level, rows, actual])
        saved = cache.get("r4f_verified_levels", {}).get(level)
        if saved and saved[0] == key:
            return deepcopy(saved[1])
    result = _solve(rows, level, locked)
    expected = _materialize(rows, result)
    _require(_digest(expected) == _digest(actual), "source_replay_mismatch")
    by_idx = {r["idx"]: r for r in rows}
    audits = []
    position = 0
    for unit in expected:
        row = {k: unit[k] for k in ("final_unit_id", "label", "unit_type", "segment_count",
                                    "segment_indices", "start_seg_idx", "end_seg_idx", "source_layer")}
        if unit["unit_type"] == "walk":
            indices = unit["segment_indices"]
            chunk = [by_idx[i] for i in indices]
            roles = unit["l0_whole_priority_role_facts"]
            _require(all(r["is_sure"] for r in chunk)
                     and _l0_v2_hard_structure_violations(
                         unit, segment_by_idx=by_idx, policy="ver9", role_payload=roles,
                     ) == [], "invalid_walk_structure")
            parsed = _v2_centers_from_selected_roles(unit, indices=indices, rows=chunk, role_payload=roles)
            _require(parsed is not None, "missing_role_evidence")
            _check_special_evidence(rows, result["units"], position, level)
            position += 1
            row.update(status="pass", issue_types=[], structure_violations=[], centers=parsed[0],
                       r4f_unit_revision=_digest(unit))
        elif unit["unit_type"] == "boundary_pending":
            row.update(status="pending", issue_types=["rightmost_walk_still_forming"])
        else:
            row.update(status="excluded", issue_types=["historical_prefix_outside_classification_domain"])
        audits.append(row)
    receipt = dict(
        schema_version="pending_only_composite_audit_v1" if active else "r4f_chronological_audit_v1",
        unit_audits=audits, pass_count=position, fail_count=sum(r["status"] == "fail" for r in audits),
        pending_count=sum(r["status"] == "pending" for r in audits),
        issue_counts={"historical_prefix_outside_classification_domain":
                      sum(r["status"] == "excluded" for r in audits)},
        source_revision=_digest(rows), replayed_from=locked[-1]["at"] if locked else 0,
    )

    if cache is not None and not receipt["fail_count"]:
        cache.setdefault("r4f_verified_levels", {})[level] = (key, deepcopy(receipt))
    return receipt


def _verified_edges(old_level, rows, level):
    """Protect the complete prior evidence horizon, not just the drawn endpoint."""
    if old_level is None:
        return ()
    old = _inputs(old_level["segments"], level)
    receipt = old_level["audit"]
    _require(receipt.get("source_revision") == _digest(old) and receipt.get("fail_count") == 0,
             "frozen_source_revision")
    audits = {row["final_unit_id"]: row for row in receipt["unit_audits"]}
    edges = []
    historical = old_level["final_units"]
    _require(len(audits) == len(historical) == len(receipt["unit_audits"]), "incomplete_frozen_audit")
    for index, unit in enumerate(historical):
        _require(unit["final_unit_id"] == index, "frozen_unit_identity")
        if unit["unit_type"] == "boundary_pending":
            _require(index == len(historical) - 1 and not unit["is_sure"], "invalid_old_tail")
            continue
        if unit["unit_type"] == "historical_prefix_residual":
            _require(index == 0 and frozen._historical_prefix_indices(unit), "invalid_old_head")
            continue
        _require(unit["unit_type"] == "walk", "non_walk_in_frozen_prefix")
        declared = {k: v for k, v in unit.items() if k not in _STATE_ONLY}
        proof = audits[unit["final_unit_id"]]
        _require(proof.get("status") == "pass" and proof.get("r4f_unit_revision") == _digest(declared),
                 "frozen_proof_changed")
        edge = _edge_from_unit(declared)
        _require(not edges or (edges[-1]["hi"] == edge["lo"] and edges[-1]["at"] <= edge["at"]),
                 "frozen_order")
        edges.append(edge)
    _require(len(edges) == receipt["pass_count"] == len(old_level["formal_next_segments"]),
             "missing_frozen_edges")
    if edges:
        read = edges[-1]["at"]
        _require(0 < read <= len(old) and read <= len(rows)
                 and _digest(old[:read]) == _digest(rows[:read]), "frozen_dependency_changed")
        _require(edges[-1].get("state_after") in {"commit", "waiting"}
                 and isinstance(edges[-1].get("prior_after"), list), "missing_batch_cursor")
    return tuple(edges)


def _match_projection(rows, edges, projected, level):
    # Independently bind the production projection to the accepted one, including
    # physical ranges, time and the batch in which a parent first sees its child.
    reference = layers71.project(rows, edges, level)
    _require(len(reference) == len(projected), "lost_projection")
    for edge, ref, row in zip(edges, reference, projected):
        # Aggregating ordinal positions from different levels changes their meaning.
        # Keep the local read index separate from the common physical clock.
        row["decision_asof_seg_idx"] = edge["at"]
        row["seen_root"] = row["confirmation_l0_seg_idx"]
        _require(all(row.get(k) == value for k, value in ref.items()), "projection_mismatch")


def level_entry(raw, level, symbol, *, old_level=None, metadata=None):
    name, parent = f"L{level}", f"L{level + 1}"
    rows = _inputs(raw, level)
    scope = resolve_tail_scope(raw, name) if metadata is None else None
    if scope:
        _require(scope["status"] == "new_level" and not any(scope.get(k) for k in (
            "errors", "fixed_prefix_edges", "fixed_historical_prefix_units",
            "baseline_window_edges", "retained_source_edges",
        )), "partial_history_scope")
    evidence = (scope or {}).get("scope_evidence", {})
    if rule_change_rebaseline_enabled():
        _require(evidence.get("rule_change_rebaseline") is True
                 and evidence.get("all_current_source") is True
                 and evidence.get("old_partition_reused") is False and not old_level,
                 "unverified_rule_change")
    locked = _verified_edges(old_level, rows, level)
    result = _solve(rows, level, locked)
    units = _materialize(rows, result)
    tail = dict(rule="tail_source_closure_structural_completion", scope_evidence=evidence,
                scope_status=(scope or {}).get("status", "not_injected"),
                fixed_prefix_edges=[], retained_source_edges=[], scope_errors=[])
    payload = dict(
        base_level=name, symbol=symbol, rule_version=R4F_RULE,
        rules=dict(engine=R4F_RULE, endpoint_policy="legacy_compatible", selection="guarded"),
        segments=list(raw), final_units=units, pre_fallback_final_units=deepcopy(units),
        whole_priority_diagnostics=dict(tail_window_optimization=tail),
        r4f=dict(status=result["status"], tail_status=result["tail_status"],
                 read=result["until"], gaps=result["gaps"], counts=result["counts"],
                 frozen=result["frozen"], replayed_from=locked[-1]["at"] if locked else 0),
    )
    checked = {}
    token = _PREFIX.set((level, _digest(rows), locked) if metadata is not None else None)
    try:
        projected, snapshot = recursive._project_confirmed_walks_to_next_level_with_snapshot(
            level_payload=payload, input_segments=raw, input_level=name,
            output_level=parent, projection_audit_sink=checked,
        )
    finally:
        _PREFIX.reset(token)
    _require(checked.get("fail_count") == 0 and snapshot == units, "projection_audit_failed")
    frozen._require_current_walk_audit_coverage(checked, units, level_name=name)
    _match_projection(rows, result["units"], projected, level)
    if old_level:
        for prior, current in zip(old_level["formal_next_segments"], projected):
            _require(frozen._frozen_identity(prior) == frozen._frozen_identity(current)
                     and prior["seen_root"] == current["seen_root"]
                     and prior["source_final_unit_id"] == current["source_final_unit_id"]
                     and prior["decision_asof_seg_idx"] == current["decision_asof_seg_idx"]
                     and prior["confirmation_l0_seg_idx"] == current["confirmation_l0_seg_idx"],
                     "frozen_projection_changed")
    payload["fallback_repair"] = dict(
        schema_version="r4f_verified_partition_v1", rules=payload["rules"],
        before_audit=checked, after_audit=checked, repairs=[], reference_partition={},
    )
    if metadata is not None:
        payload["pending_only_incremental"] = dict(metadata)
    recursive._refresh_l1_final_unit_views(payload, input_level=name)
    payload = recursive._attach_v60_extreme_observation(payload, raw, level_name=name)
    validation = recursive._validate_recursive_level(
        level_payload=payload, input_segments=raw, next_segments=projected,
    )
    required = ("no_internal_residual", "boundary_pending_only_at_edges", "pending_only_at_physical_right",
                "no_internal_pending_gap", "confirmed_plus_pending_exactly_covers_input",
                "no_even_confirmed_unit", "no_same_direction_adjacent_walk", "l1_projection_sequence_valid",
                "projected_count_matches_final_walks", "projected_direction_matches_source_walk",
                "only_edge_nonprojectable_walks")
    _require(all(validation[k] for k in required), f"invalid_partition:{name}")
    # Publish a resolved scope only after full coverage, replay and projection agree.
    tail.update(status="applied", reason="r4f_verified_pending" if metadata is not None
                else "r4f_verified_full_history")
    return dict(level=name, next_level=parent, input_segment_count=len(raw),
                output_segment_count=len(projected), validation=validation, payload=payload,
                next_segments=projected, formal_next_segments=projected, timings_ms={})


def build_report(rows, *, symbol, target_level):
    levels = []
    for level in range(target_level):
        if not rows:
            break
        entry = level_entry(rows, level, symbol)
        levels.append(entry)
        rows = entry["formal_next_segments"]
    _require(levels, "empty_l0")
    return dict(
        schema_version="same_level_recursive_l0_to_l4_v2", symbol=symbol,
        requested_max_level=target_level, rules=dict(recursive._RECURSIVE_RULES, classifier=R4F_RULE),
        levels=levels, highest_materialized_level=levels[-1]["next_level"] if rows else levels[-1]["level"],
    )

