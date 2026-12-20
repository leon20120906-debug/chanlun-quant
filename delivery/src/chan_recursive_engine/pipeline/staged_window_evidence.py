"""Bounded, paired upper-level evidence for the isolated staged experiment."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from math import isfinite
from time import perf_counter

from ..diagnostics.endpoint_quality import _lower_source_trace
from . import same_level_recursive
from .final_walk_audit import use_independent_window_audit_cache
from .l0_whole_priority import EPSILON, selected_endpoint_policy, selected_l0_ruleset
from .joint_endpoint_selection import _bad_endpoint_record, _failed_endpoint_side_roots, _roots
from .local_quality_selection import (
    _UnmappableLocalityEvidence,
    _normalize_witness,
    _outside_snapshot,
    _physical_segment_signature,
    _revision,
    _witness_dependency_reaudit,
)
from .postfilter_recursive import _entry_assessment
from .prepared_level_replay import use_prepared_level_replay
from .real_endpoint_selection import prove_edge_real_endpoints, prove_entry_completed_endpoints
from .v26_tail_scope import tail_scope_memo_binding, use_tail_scope


@dataclass(frozen=True)
class _Domain:
    rows: tuple
    left_is_physical: bool
    right_is_physical: bool


def _ordered_signature(rows):
    return tuple(_physical_segment_signature(row) for row in rows)


def _common_ends(left, right):
    prefix = 0
    limit = min(len(left), len(right))
    while prefix < limit and left[prefix] == right[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and left[-suffix - 1] == right[-suffix - 1]:
        suffix += 1
    return prefix, suffix


def _roots_of(rows):
    return tuple(root for row in rows for root in _roots(row))


def _window(domain, prefix, suffix, left_pad, right_pad):
    begin = max(0, prefix - left_pad)
    end = min(len(domain.rows), len(domain.rows) - suffix + right_pad)
    return _Domain(
        domain.rows[begin:end],
        domain.left_is_physical and begin == 0,
        domain.right_is_physical and end == len(domain.rows),
    )


def _unit_roots(unit, rows_by_idx):
    return _roots_of(rows_by_idx[index] for index in unit["segment_indices"])


def _guard_keys(entry):
    payload = entry["payload"]
    rows = payload["segments"]
    by_idx = {row["idx"]: row for row in rows}
    for unit in payload["final_units"]:
        if unit.get("completion_state") != "complete" or unit.get("unit_type") != "walk":
            continue
        roots = _unit_roots(unit, by_idx)
        witness = unit.get("completion_confirmation_witness")
        # Terminal-only evidence at the artificial end cannot anchor an interior read.
        if not isinstance(witness, dict) or str(witness.get("confirmation_channel", "")).startswith("terminal_"):
            continue
        confirm = unit.get("completion_confirming_seg_idx")
        if type(confirm) is not int or confirm >= rows[-1]["idx"]:
            continue
        try:
            binding = _normalize_witness(witness, by_idx)
        except _UnmappableLocalityEvidence:
            continue
        yield (roots, unit["direction"], unit["start_price"], unit["end_price"], binding)


def _core(entry, first_root, last_root):
    """Keep all source evidence, while restricting the partition being compared."""
    payload = entry["payload"]
    by_idx = {row["idx"]: row for row in payload["segments"]}
    units = []
    roots = []
    for unit in payload["final_units"]:
        unit_roots = _unit_roots(unit, by_idx)
        if not unit_roots or unit_roots[-1] < first_root or unit_roots[0] > last_root:
            continue
        if unit_roots[0] < first_root or unit_roots[-1] > last_root:
            return None
        units.append(unit)
        roots.extend(unit_roots)
    projection = [
        row for row in entry["formal_next_segments"]
        if first_root <= _roots(row)[0] <= _roots(row)[-1] <= last_root
    ]
    if not units or roots != [
        root for row in payload["segments"] for root in _roots(row)
        if first_root <= root <= last_root
    ]:
        return None
    return {
        "level": entry["level"],
        "payload": {"segments": payload["segments"], "final_units": units},
        "formal_next_segments": projection,
    }


def _shared_core(before, after, left, right, changed_roots):
    left_roots, right_roots = _roots_of(left.rows), _roots_of(right.rows)
    start_change, end_change = min(changed_roots), max(changed_roots)
    old_keys = list(_guard_keys(before))
    new_keys = set(_guard_keys(after))
    common = [key for key in old_keys if key in new_keys]
    prior = [
        key[0] for key in common
        if max(left_roots[0], right_roots[0]) < key[0][0] and key[0][-1] < start_change
    ]
    following = [
        key[0] for key in common
        if end_change < key[0][0] and key[0][-1] < min(left_roots[-1], right_roots[-1])
    ]
    physical_left = left.left_is_physical and right.left_is_physical and left_roots[0] == right_roots[0]
    physical_right = left.right_is_physical and right.right_is_physical and left_roots[-1] == right_roots[-1]
    # A real confirmed cut on each side of a pair of windows can end
    # the comparison even when no second complete walk follows the edit.
    new_closed_ends = {(key[0][-1], key[1], key[3]) for key in new_keys}
    closed_ends = [
        key[0][-1] for key in old_keys
        if end_change <= key[0][-1]
        and (key[0][-1], key[1], key[3]) in new_closed_ends
    ]
    if not (prior or physical_left) or not (following or physical_right or closed_ends):
        return None
    first_root = left_roots[0] if physical_left else prior[0][-1] + 1
    if physical_right:
        last_root = left_roots[-1]
    elif following:
        last_root = following[-1][0] - 1
    else:
        last_root = max(closed_ends)
    old_core = _core(before, first_root, last_root)
    new_core = _core(after, first_root, last_root)
    if old_core is None or new_core is None:
        return None
    return old_core, new_core, (first_root, last_root), (physical_left, physical_right)


def _endpoint_summary(entry):
    rows = entry["payload"]["segments"]
    by_idx = {row["idx"]: row for row in rows}
    proofs = prove_entry_completed_endpoints(entry)
    records = {}
    for mode in ("same_level", "full_source"):
        for side in ("start", "end"):
            values = [
                record
                for proof in proofs["proofs"]
                if (record := _bad_endpoint_record(
                    rows, proof, level=entry["level"], mode=mode, side=side, by_idx=by_idx,
                )) is not None
            ]
            bindings = {}
            for record in values:
                boundary, witnesses = bindings.setdefault(record["identity"], (set(), set()))
                boundary.update(record["boundary_roots"])
                witnesses.update(record["witness_roots"])
            failed_roots = {
                root for proof in proofs["proofs"]
                for root in _failed_endpoint_side_roots(rows, proof, mode, side, by_idx=by_idx)
            }
            records[mode, side] = (len(values), bindings, failed_roots)
    return proofs, records


def _local_gate(before, after, edit_roots):
    level = after["level"]
    reasons = []
    improvements = []
    details = []

    def reject(reason, **fields):
        reasons.append({"level": level, "reason": reason, **fields})

    def improve(kind):
        improvements.append({"level": level, "kind": kind})

    old_proofs, old_records = _endpoint_summary(before)
    new_proofs, new_records = _endpoint_summary(after)
    for (mode, side), (count, bindings, roots) in new_records.items():
        old_count, old_bindings, old_roots = old_records[mode, side]
        dimension = f"{'same' if mode == 'same_level' else 'full'}_{side}"
        if not roots <= old_roots:
            reject(f"{dimension}_bad_roots_moved_or_added", new_roots=sorted(roots - old_roots))
        if roots < old_roots:
            improve(f"{dimension}_bad_roots_reduced")
        new_bad = set(bindings) - set(old_bindings)
        if new_bad:
            reject(f"{mode}_{side}_new_physical_bad_endpoint", identities=sorted(new_bad))
        for identity in bindings.keys() & old_bindings.keys():
            if any(not a <= b for a, b in zip(bindings[identity], old_bindings[identity])):
                reject(f"{mode}_{side}_physical_binding_moved", identity=identity)
        if count > old_count:
            reject(f"{mode}_{side}_failure_count_increased")
        if count < old_count:
            improve(f"{dimension}_failure_count_reduced")
        if bindings.keys() < old_bindings.keys():
            improve(f"{dimension}_physical_bad_endpoint_removed")
    for field in (
        "strict_same_level_failure_count",
        "strict_full_source_failure_count",
        "projection_hidden_source_extreme_count",
    ):
        if new_proofs[field] > old_proofs[field]:
            reject(f"{field}_increased")
        if new_proofs[field] < old_proofs[field]:
            improve("projection_hidden_count_reduced" if field == "projection_hidden_source_extreme_count" else f"{field}_reduced")

    old_roots = frozenset(_roots_of(before["formal_next_segments"]))
    new_roots = frozenset(_roots_of(after["formal_next_segments"]))
    if not old_roots <= new_roots:
        reject("formal_root_coverage_decreased")
    if old_roots < new_roots:
        improve("formal_root_coverage_increased")

    try:
        old = _outside_snapshot(before, edit_roots)
        new = _outside_snapshot(after, edit_roots)
        for name in (
            "units", "unit_root_ownership", "unit_external_endpoints", "unit_channels",
            "formal", "formal_root_ownership", "formal_external_endpoints",
        ):
            if old[name] != new[name]:
                reject(f"outside_edit_cone_{name}_changed")
        if old["units"] == new["units"] and old["unit_channels"] == new["unit_channels"]:
            for identity, witness in old["unit_witnesses"].items():
                changed = new["unit_witnesses"][identity]
                if witness["normalized"] == changed["normalized"]:
                    continue
                reaudit = _witness_dependency_reaudit(witness, changed, edit_roots)
                if not reaudit["passed"] or old["all_formal"] != new["all_formal"]:
                    reject("outside_unit_completion_dependency_reaudit_failed", unit=_revision(identity))
                details.append({"unit": _revision(identity), "witness_reaudit": reaudit})
    except _UnmappableLocalityEvidence as exc:
        return {"status": "unresolved", "eligible": False, "improvements": [], "rejection_reasons": [
            {"level": level, "reason": "unmappable_completion_evidence", "detail": str(exc)}
        ]}
    return {
        "status": "veto" if reasons else "proved",
        "eligible": not reasons,
        "rejection_reasons": reasons,
        "improvements": improvements,
        "completion_evidence_changes": details,
    }


def _unit_facts(entry):
    payload = entry["payload"]
    by_idx = {row["idx"]: row for row in payload["segments"]}
    facts = set()
    for unit in payload["final_units"]:
        roots = _unit_roots(unit, by_idx)
        confirm = by_idx.get(unit.get("completion_confirming_seg_idx"))
        facts.add((
            roots, unit.get("unit_type"), unit.get("completion_state"), unit.get("direction"),
            unit.get("start_price"), unit.get("end_price"), unit.get("completion_evidence"),
            _physical_segment_signature(confirm) if confirm is not None else None,
        ))
    return facts


def _physical_delta(before, after):
    old, new = _unit_facts(before), _unit_facts(after)
    old_projections = set(_ordered_signature(before["formal_next_segments"]))
    new_projections = set(_ordered_signature(after["formal_next_segments"]))
    return tuple(
        _revision(sorted(values, key=repr))
        for values in (old - new, new - old, old_projections - new_projections, new_projections - old_projections)
    )


def _unresolved(level, reason, changed):
    return {"eligible": False, "status": "unresolved", "improvements": [], "rejection_reasons": [
        {"level": level, "reason": reason, "changed_roots": [min(changed), max(changed)]}
    ]}


def _possible_hidden_extreme_owners(rows):
    # Under the verified V9 rules a completed walk has at least three
    # contiguous atoms. Any containing interval must contain a triple with
    # this owner. With separated prices, endpoint tolerance means equality.
    cold, rebaseline, plan = tail_scope_memo_binding()
    if (
        cold or not rebaseline or not plan or not plan.get("rule_change_rebaseline")
        or selected_l0_ruleset() != "ver9" or selected_endpoint_policy() != "legacy_compatible"
        or len(rows) < 3
    ):
        return None
    try:
        first_idx = rows[0]["idx"]
        if any(type(row["idx"]) is not int or row["idx"] != first_idx + pos for pos, row in enumerate(rows)):
            return None
        prices = [tuple(float(row[key]) for key in ("p1", "p2", "low", "high")) for row in rows]
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    values = sorted({value for row in prices for value in row})
    if any(not isfinite(value) for value in values) or any(
        right - left <= EPSILON for left, right in zip(values, values[1:])
    ):
        return None
    if any(low > min(p1, p2) or high < max(p1, p2) for p1, p2, low, high in prices):
        return None

    possible = set()
    for start in range(len(prices) - 2):
        triple = prices[start:start + 3]
        lowest = min(row[2] for row in triple)
        highest = max(row[3] for row in triple)
        vertex_low = min(min(row[:2]) for row in triple)
        vertex_high = max(max(row[:2]) for row in triple)
        for offset, (_, _, low, high) in enumerate(triple):
            if (low == lowest and vertex_low > low) or (high == highest and vertex_high < high):
                possible.add(start + offset)
    return frozenset(possible)


class UpperEvidence:
    """Compare native upper evidence over matching real source windows."""

    def __init__(self, symbol, emit):
        self.symbol = symbol
        self.emit = emit
        self._windows = {}
        self._comparisons = {}
        self._traces = {}
        self.window_hits = {}
        self.comparison_hits = 0
        self._possible_owners = {}
        self.trace_owners_excluded = 0

    def snapshot(self):
        return {
            "bounded_windows": len(self._windows),
            "comparisons": len(self._comparisons),
            "window_hits": dict(self.window_hits),
            "comparison_hits": self.comparison_hits,
            "trace_receipts": len(self._traces),
            "trace_owners_excluded_by_extrema": self.trace_owners_excluded,
        }

    def trace_owner(self, number, lower, first, last):
        rows = tuple(lower["formal_next_segments"])
        owner_position = next((
            position for position, row in enumerate(rows)
            if row["source_level_local_indices"][0] == first
            and row["source_level_local_indices"][-1] == last
        ), None)
        if owner_position is None or number >= 3:
            return {"status": "absent"}
        owner = rows[owner_position]
        lower_units = lower["payload"]["final_units"]
        source_unit = next(unit for unit in lower_units if unit["final_unit_id"] == owner["source_final_unit_id"])
        rows_revision = _revision(rows)
        key = (number, first, last, rows_revision, _revision((source_unit, lower_units[-2:])))
        if key not in self._traces:
            if rows_revision not in self._possible_owners:
                self._possible_owners[rows_revision] = _possible_hidden_extreme_owners(rows)
            possible = self._possible_owners[rows_revision]
            if possible is not None and owner_position not in possible:
                self.trace_owners_excluded += 1
                self._traces[key] = {
                    "status": "absent",
                    "evidence_level": f"L{number + 1}",
                    "owner_local_segments": [first, last],
                    "reason": "no_containing_triple_can_use_hidden_extreme",
                }
            else:
                self._traces[key] = self._trace_owner(number, lower, rows, owner_position)
        return self._traces[key]

    def _trace_owner(self, number, lower, rows, owner_position):
        level = f"L{number + 1}"
        lower_level = f"L{number}"
        owner = rows[owner_position]
        members = owner["source_level_local_indices"]
        domain = _Domain(rows, True, True)
        pads = (8, 12, 20, 32, 48, 72, 100) if number == 0 else (6, 8, 11, 12, 13, 17, 25)
        prior = None
        seen = set()
        for pad in pads:
            window = _window(domain, owner_position, len(rows) - owner_position - 1, pad, pad)
            if len(window.rows) >= len(rows) or not window.rows:
                continue
            span = (window.rows[0]["idx"], window.rows[-1]["idx"])
            if span in seen:
                continue
            seen.add(span)
            entry = self._classify(level, window, len(rows), available_is_full=True)
            if entry is None:
                continue
            payload = entry["payload"]
            idx = owner["idx"]
            unit = next((
                item for item in payload["final_units"] if idx in item["segment_indices"]
            ), None)
            if unit is None:
                continue
            by_idx = {row["idx"]: row for row in payload["segments"]}
            roots = _unit_roots(unit, by_idx)
            if unit.get("completion_state") == "complete":
                witness = unit.get("completion_confirmation_witness") or {}
                confirming = unit.get("completion_confirming_seg_idx")
                if type(confirming) is not int or confirming not in by_idx:
                    continue
                if confirming >= span[1] and not window.right_is_physical:
                    continue
                if str(witness.get("confirmation_channel", "")).startswith("terminal_") and not window.right_is_physical:
                    continue
                if unit["start_seg_idx"] == span[0] and not window.left_is_physical:
                    continue
                proof = prove_edge_real_endpoints(payload["segments"], unit, _rows_by_idx=by_idx)
                traces = []
                if proof["strict_same_level"] and not proof["strict_full_source"]:
                    traces, unknown, contradictory = _lower_source_trace(
                        proof=proof, rows_by_idx=by_idx, levels={lower_level: lower},
                        execution_level=level,
                    )
                    if unknown or contradictory:
                        continue
                found = [
                    trace for trace in traces
                    if trace.get("direct_lower_segment_indices") == members
                    and trace.get("direct_lower_level") == lower_level
                ]
                token = (
                    "bound" if found else "absent", roots,
                    _physical_segment_signature(by_idx[confirming]), _revision(found),
                )
            else:
                physical_boundary = (
                    window.left_is_physical if unit.get("unit_type") == "historical_prefix_residual"
                    else window.right_is_physical
                )
                if not physical_boundary:
                    continue
                found = []
                token = ("absent", roots, unit.get("unit_type"), unit.get("completion_state"))
            if prior is not None and prior[0] == token:
                return {
                    "status": token[0], "evidence_level": level,
                    "owner_local_segments": [members[0], members[-1]],
                    "upper_walk_roots": [roots[0], roots[-1]],
                    "source_traces": found, "windows": [prior[1], span],
                }
            prior = token, span
        return {
            "status": "unresolved", "evidence_level": level,
            "owner_local_segments": [members[0], members[-1]],
        }

    def compare(self, level_number, before_entry, after_entry, edit_roots, read_roots):
        before = _Domain(tuple(before_entry["formal_next_segments"]), True, True)
        after = _Domain(tuple(after_entry["formal_next_segments"]), True, True)
        return self._assess(level_number + 1, before, after, edit_roots)

    def _classify(self, level, domain, available_count, available_is_full=False):
        key = level, _revision(domain.rows)
        if key not in self._windows:
            _, _, plan = tail_scope_memo_binding()
            if plan is None or plan.get("rule_change_rebaseline") is not True:
                raise RuntimeError("bounded upper evidence requires verified rebaseline")
            started = perf_counter()
            self.emit({
                "event": "upper_probe_start", "level": level,
                "row_count": len(domain.rows), "available_count": available_count,
                "available_is_full": available_is_full,
                "root_range": [_roots(domain.rows[0])[0], _roots(domain.rows[-1])[-1]],
            })
            from .staged_finalization import active_staged_phase, staged_phase

            phase = active_staged_phase()
            with ExitStack() as stack:
                stack.enter_context(use_prepared_level_replay(()))
                stack.enter_context(use_tail_scope(plan))
                stack.enter_context(use_independent_window_audit_cache())
                if phase is not None:
                    stack.enter_context(staged_phase("probe", phase["level"], bounded_input_count=len(domain.rows)))
                entry = same_level_recursive._classify_recursive_level(
                    domain.rows, symbol=self.symbol, level_name=level,
                )
                clean = _entry_assessment(entry)["hard_clean"]
            self.emit({
                "event": "upper_probe_end", "level": level,
                "row_count": len(domain.rows), "hard_clean": clean,
                "wall_seconds": round(perf_counter() - started, 6),
            })
            self._windows[key] = entry if clean else None
        else:
            self.window_hits[level] = self.window_hits.get(level, 0) + 1
        return self._windows[key]

    def _assess(self, number, before, after, edit_roots):
        key = (
            number, _revision(before.rows), _revision(after.rows),
            before.left_is_physical, before.right_is_physical,
            after.left_is_physical, after.right_is_physical, tuple(sorted(edit_roots)),
        )
        if key in self._comparisons:
            self.comparison_hits += 1
        else:
            self._comparisons[key] = self._compare_windows(number, before, after, edit_roots)
        return self._comparisons[key]

    def _compare_windows(self, number, before, after, edit_roots):
        level = f"L{number}"
        neutral = {"eligible": True, "status": "proved", "improvements": [], "rejection_reasons": []}
        if number > 3 or _ordered_signature(before.rows) == _ordered_signature(after.rows):
            return neutral
        prefix, suffix = _common_ends(_ordered_signature(before.rows), _ordered_signature(after.rows))
        changed = _roots_of(before.rows[prefix:len(before.rows) - suffix])
        changed += _roots_of(after.rows[prefix:len(after.rows) - suffix])
        previous = None
        seen = set()
        if number == 1:
            pad_pairs = [(pad, pad) for pad in (12, 20, 32, 48, 72, 100, 128, 160, 192, 224, 256)]
        elif number == 2 and suffix <= 33:
            # Right-edge completion ranking uses the real remaining suffix. A
            # synthetic window end can replace an existing predecessor walk and
            # conceal a changed endpoint. Keep the real right end and retain
            # enough alternative left starts to compare the affected boundaries.
            if not (before.right_is_physical and after.right_is_physical):
                return _unresolved(level, "right_completion_context_incomplete", changed)
            if prefix < 29 and not (before.left_is_physical and after.left_is_physical):
                return _unresolved(level, "predecessor_completion_context_incomplete", changed)
            pad_pairs = [(pad, suffix) for pad in (33, 29, 25)]
        elif number == 2:
            pad_pairs = [(pad, pad) for pad in (11, 17, 25, 33)]
        else:
            pad_pairs = [(pad, pad) for pad in (16, 13, 12, 11, 9, 7, 4)]
        for left_pad, right_pad in pad_pairs:
            left = _window(before, prefix, suffix, left_pad, right_pad)
            right = _window(after, prefix, suffix, left_pad, right_pad)
            if not left.rows or not right.rows:
                continue
            if (
                (before.left_is_physical and before.right_is_physical and len(left.rows) >= len(before.rows))
                or (after.left_is_physical and after.right_is_physical and len(right.rows) >= len(after.rows))
            ):
                continue
            bounds = (len(left.rows), len(right.rows), left.rows[0]["idx"], right.rows[0]["idx"])
            if bounds in seen:
                continue
            seen.add(bounds)
            baseline = self._classify(
                level, left, len(before.rows), before.left_is_physical and before.right_is_physical,
            )
            candidate = self._classify(
                level, right, len(after.rows), after.left_is_physical and after.right_is_physical,
            )
            if baseline is None or candidate is None:
                continue
            shared = _shared_core(baseline, candidate, left, right, changed)
            if shared is None:
                continue
            old, new, roots, edges = shared
            result = _local_gate(old, new, edit_roots)
            child_delta = ()
            if result["eligible"]:
                higher = self._assess(
                    number + 1, _Domain(tuple(old["formal_next_segments"]), *edges),
                    _Domain(tuple(new["formal_next_segments"]), *edges), edit_roots,
                )
                result["improvements"] += higher["improvements"]
                result["rejection_reasons"] += higher["rejection_reasons"]
                result["eligible"] = higher["eligible"]
                result["status"] = higher["status"]
                child_delta = higher.get("physical_delta", ())
            self.emit({
                "event": "upper_probe_frame", "level": level, "root_range": list(roots),
                "status": result["status"],
                "reason_codes": sorted({row["reason"] for row in result["rejection_reasons"]}),
            })
            if result["status"] == "unresolved":
                continue
            delta = (_physical_delta(old, new), child_delta)
            fingerprint = (
                result["status"], delta,
                sorted(_revision(reason) for reason in result["rejection_reasons"]),
                sorted((gain["level"], gain["kind"]) for gain in result["improvements"]),
            )
            if previous is not None and fingerprint == previous[0]:
                return {
                    **result, "physical_delta": delta, "window_root_ranges": [previous[1], roots],
                    "evidence_level": level,
                }
            previous = fingerprint, roots
        return _unresolved(level, "bounded_upper_evidence_did_not_agree", changed)

