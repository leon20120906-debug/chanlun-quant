"""Trace why adjacent L0 boundary shifts are accepted or rejected.

This is an offline diagnostic.  It calls the authoritative classifier first,
then enumerates ``-2/+2`` alternatives between internal adjacent final walks.
Manual labels are loaded only after classification and are used solely to
match an expected boundary to an already-computed trace row.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit.analyze_l0_manual_gold_current_code import (  # noqa: E402
    _analysis_payload_from_authoritative,
    _load_root_l0,
)
from scripts.audit.analyze_l0_manual_gold_partition import (  # noqa: E402
    DEFAULT_DOMAIN,
    DEFAULT_MANUAL,
    _load_json,
    analyze,
)


SCHEMA_VERSION = "l0_adjacent_boundary_gate_trace_v1"
GATE_ORDER = (
    "internal_pair",
    "outer_continuity",
    "outer_confirmed",
    "pair_protection",
    "new_odd_min",
    "left_legal",
    "right_legal",
    "left_structure",
    "right_structure",
    "left_confirmation",
    "right_confirmation",
    "direction_alternation",
    "favorable_gain_positive",
)
EPSILON = 1e-10


def _status_map() -> dict[str, str]:
    return {name: "not_evaluated" for name in GATE_ORDER}


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "none", "no"}
    return bool(value)


def _protection_reasons(unit: Mapping[str, Any]) -> list[str]:
    reasons: list[str] = []
    for field in (
        "recursive_projection_blocked",
        "blocked",
        "structure_blocked",
        "walk_structure_blocked",
        "pending",
        "boundary_pending",
        "is_pending",
        "frozen",
        "connector_protected",
        "center_connector_protected",
        "leave_protected",
        "protected",
        "protected_unit",
        "structural_family_protected",
        "single_segment_turn",
        "ggdd_single_segment_turn",
        "endpoint_single_segment_turn",
    ):
        if _truthy(unit.get(field)):
            reasons.append(field)
    for field in (
        "connector_count",
        "leave_count",
        "connector_segment_indices",
        "connector_global_indices",
        "leave_segment_indices",
        "leave_global_indices",
        "leave_seg_idx",
        "fallback_structural_family_ids",
        "fallback_structural_outer_range",
    ):
        if _truthy(unit.get(field)):
            reasons.append(field)
    layer = str(unit.get("source_layer") or "").strip().lower()
    if layer == "fallback_structural_a_b_split":
        reasons.append("source_layer:fallback_structural_a_b_split")
    if any(token in layer for token in ("pending", "singleton", "connector", "leave", "blocked")):
        reasons.append(f"source_layer:{layer}")
    return sorted(set(reasons))


def _unit_indices(unit: Mapping[str, Any]) -> list[int] | None:
    raw = unit.get("segment_indices")
    if not isinstance(raw, (list, tuple)):
        return None
    try:
        indices = [int(value) for value in raw]
    except (TypeError, ValueError):
        return None
    if not indices or indices != list(range(indices[0], indices[-1] + 1)):
        return None
    return indices


def _unit_range(unit: Mapping[str, Any]) -> list[int]:
    return [int(unit.get("global_start", unit.get("start_seg_idx", -1))), int(unit.get("global_end", unit.get("end_seg_idx", -1)))]


def _confirmed_walk(unit: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> tuple[bool, str]:
    from chan_recursive_engine.pipeline.formal_walk_confirmation import assess_formal_walk_confirmation

    protection = _protection_reasons(unit)
    if protection:
        return False, "protected:" + ",".join(protection)
    if str(unit.get("unit_type") or "") != "walk":
        return False, "not_walk"
    if unit.get("is_sure") is False:
        return False, "is_sure_false"
    indices = _unit_indices(unit)
    if indices is None or any(value not in segment_by_idx for value in indices):
        return False, "invalid_indices"
    try:
        result = assess_formal_walk_confirmation(unit, [segment_by_idx[value] for value in indices])
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        return False, f"confirmation_error:{type(exc).__name__}"
    return bool(result.get("confirmed")), str(result.get("reason") or result.get("confirmation_state") or "")


def _candidate(
    domain: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    start_offset: int,
    length: int,
) -> dict[str, Any] | None:
    from chan_recursive_engine.pipeline.l0_movement_classifier import _legal_simple_walk_candidate

    try:
        raw = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain,
            segment_by_idx,
            int(start_offset),
            int(length),
        )
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    if raw is None:
        return None
    candidate = dict(raw)
    candidate["unit_type"] = "walk"
    candidate["segment_count"] = int(length)
    return candidate


def _candidate_confirmation(candidate: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> tuple[bool, str]:
    from chan_recursive_engine.pipeline.formal_walk_confirmation import assess_formal_walk_confirmation

    indices = _unit_indices(candidate)
    if indices is None:
        return False, "invalid_indices"
    try:
        result = assess_formal_walk_confirmation(candidate, [segment_by_idx[value] for value in indices])
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        return False, f"confirmation_error:{type(exc).__name__}"
    return bool(result.get("confirmed")), str(result.get("reason") or result.get("confirmation_state") or "")


def _move(unit: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> float | None:
    from chan_recursive_engine.pipeline.l0_movement_classifier import _candidate_favorable_move

    try:
        value = float(_candidate_favorable_move(unit, segment_by_idx))
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    return value if math.isfinite(value) else None


def enumerate_boundary_gate_traces(
    final_units: Sequence[Mapping[str, Any]],
    l0_segments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return gate-by-gate traces for all internal adjacent walk boundaries."""
    from chan_recursive_engine.pipeline.l0_movement_classifier import _walk_structure_violations

    units = sorted(
        (dict(row) for row in final_units),
        key=lambda row: (_unit_range(row)[0], _unit_range(row)[1]),
    )
    segment_by_idx = {
        int(row.get("global_idx", row.get("idx"))): dict(row)
        for row in l0_segments
        if row.get("global_idx", row.get("idx")) is not None
    }
    traces: list[dict[str, Any]] = []
    for position in range(1, max(1, len(units) - 2)):
        if position + 2 >= len(units):
            break
        previous, left, right, following = units[position - 1 : position + 3]
        for delta in (-2, 2):
            gates = _status_map()
            trace: dict[str, Any] = {
                "pair_position": int(position),
                "delta": int(delta),
                "source_ranges": [_unit_range(left), _unit_range(right)],
                "outer_ranges": [_unit_range(previous), _unit_range(following)],
                "source_layers": [left.get("source_layer"), right.get("source_layer")],
                "partition_profiles": [left.get("partition_profile"), right.get("partition_profile")],
                "gates": gates,
                "first_rejection_gate": None,
                "diagnostic_rule_version": SCHEMA_VERSION,
            }

            def reject(name: str, detail: Any = None) -> None:
                gates[name] = "fail"
                trace["first_rejection_gate"] = name
                if detail is not None:
                    trace[f"{name}_detail"] = detail

            left_indices, right_indices = _unit_indices(left), _unit_indices(right)
            if str(left.get("unit_type") or "") != "walk" or str(right.get("unit_type") or "") != "walk" or left_indices is None or right_indices is None:
                reject("internal_pair", "pair_not_two_contiguous_walk_units")
                traces.append(trace)
                continue
            if left_indices[-1] + 1 != right_indices[0]:
                reject("internal_pair", "pair_not_contiguous")
                traces.append(trace)
                continue
            gates["internal_pair"] = "pass"

            domain = [*left_indices, *right_indices]
            new_boundary = int(left_indices[-1]) + int(delta)
            new_left_length = new_boundary - int(domain[0]) + 1
            new_right_length = int(domain[-1]) - new_boundary
            trace.update({
                "boundary_before": int(left_indices[-1]),
                "boundary_after": int(new_boundary),
                "new_lengths": [int(new_left_length), int(new_right_length)],
            })
            protection = {
                "left": _protection_reasons(left),
                "right": _protection_reasons(right),
            }
            trace["protection_reasons"] = protection

            previous_indices, following_indices = _unit_indices(previous), _unit_indices(following)
            if previous_indices is None or following_indices is None or previous_indices[-1] + 1 != left_indices[0] or right_indices[-1] + 1 != following_indices[0]:
                reject("outer_continuity")
                traces.append(trace)
                continue
            gates["outer_continuity"] = "pass"

            previous_ok, previous_reason = _confirmed_walk(previous, segment_by_idx)
            following_ok, following_reason = _confirmed_walk(following, segment_by_idx)
            if not previous_ok or not following_ok:
                reject("outer_confirmed", {"left": previous_reason, "right": following_reason})
                traces.append(trace)
                continue
            gates["outer_confirmed"] = "pass"

            if protection["left"] or protection["right"]:
                reject("pair_protection", protection)
                traces.append(trace)
                continue
            gates["pair_protection"] = "pass"

            if min(new_left_length, new_right_length) < 3 or new_left_length % 2 == 0 or new_right_length % 2 == 0:
                reject("new_odd_min")
                traces.append(trace)
                continue
            gates["new_odd_min"] = "pass"

            new_left = _candidate(domain, segment_by_idx=segment_by_idx, start_offset=0, length=new_left_length)
            if new_left is None:
                reject("left_legal")
                traces.append(trace)
                continue
            gates["left_legal"] = "pass"
            new_right = _candidate(domain, segment_by_idx=segment_by_idx, start_offset=new_left_length, length=new_right_length)
            if new_right is None:
                reject("right_legal")
                traces.append(trace)
                continue
            gates["right_legal"] = "pass"

            new_left_indices, new_right_indices = _unit_indices(new_left), _unit_indices(new_right)
            left_violations = [] if new_left_indices is None else list(_walk_structure_violations(new_left_indices, segment_by_idx))
            trace["left_structure_violations"] = left_violations
            if new_left_indices is None or left_violations:
                reject("left_structure", left_violations)
                traces.append(trace)
                continue
            gates["left_structure"] = "pass"
            right_violations = [] if new_right_indices is None else list(_walk_structure_violations(new_right_indices, segment_by_idx))
            trace["right_structure_violations"] = right_violations
            if new_right_indices is None or right_violations:
                reject("right_structure", right_violations)
                traces.append(trace)
                continue
            gates["right_structure"] = "pass"

            left_confirmed, left_reason = _candidate_confirmation(new_left, segment_by_idx)
            if not left_confirmed:
                reject("left_confirmation", left_reason)
                traces.append(trace)
                continue
            gates["left_confirmation"] = "pass"
            right_confirmed, right_reason = _candidate_confirmation(new_right, segment_by_idx)
            if not right_confirmed:
                reject("right_confirmation", right_reason)
                traces.append(trace)
                continue
            gates["right_confirmation"] = "pass"

            directions = [
                str(previous.get("direction") or "").lower(),
                str(new_left.get("direction") or "").lower(),
                str(new_right.get("direction") or "").lower(),
                str(following.get("direction") or "").lower(),
            ]
            trace["directions"] = directions
            if any(value not in {"up", "down"} for value in directions) or any(left_dir == right_dir for left_dir, right_dir in zip(directions, directions[1:])):
                reject("direction_alternation", directions)
                traces.append(trace)
                continue
            gates["direction_alternation"] = "pass"

            moves = [_move(left, segment_by_idx), _move(right, segment_by_idx), _move(new_left, segment_by_idx), _move(new_right, segment_by_idx)]
            trace["favorable_moves"] = moves
            if any(value is None for value in moves):
                reject("favorable_gain_positive", "move_unavailable")
                traces.append(trace)
                continue
            gain = float(moves[2] + moves[3] - moves[0] - moves[1])
            trace["favorable_gain"] = gain
            if not math.isfinite(gain) or gain <= EPSILON:
                reject("favorable_gain_positive", gain)
                traces.append(trace)
                continue
            gates["favorable_gain_positive"] = "pass"
            trace["accepted"] = True
            traces.append(trace)
    return traces


def _attach_manual_matches(report: Mapping[str, Any], traces: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    by_boundary: dict[int, list[dict[str, Any]]] = {}
    for trace in traces:
        boundary = trace.get("boundary_after")
        if boundary is not None:
            by_boundary.setdefault(int(boundary), []).append(dict(trace))
    rows: list[dict[str, Any]] = []
    for record in report["comparisons"]["all"]["records"]:
        if str(record.get("error_family") or "") == "full_exact":
            continue
        expected_end = int(record["end"])
        matches = by_boundary.get(expected_end, [])
        rows.append({
            "manual_segment_id": int(record.get("manual_segment_id") or 0),
            "manual_range": [int(record["start"]), expected_end],
            "manual_length": int(record["length"]),
            "error_family": str(record.get("error_family") or ""),
            "candidate_count": len(matches),
            "candidates": matches,
        })
    return rows


def run(
    *,
    input_path: Path,
    manual_path: Path = DEFAULT_MANUAL,
    domain_start: int = DEFAULT_DOMAIN[0],
    domain_end: int = DEFAULT_DOMAIN[1],
) -> dict[str, Any]:
    from chan_recursive_engine.pipeline.same_level_recursive import classify_same_level_authoritative

    root_rows, _ = _load_root_l0(input_path)
    classified_rows = root_rows[: int(domain_end)]
    outcome = classify_same_level_authoritative(
        classified_rows,
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="adjacent-boundary-gate-trace",
        force_full=True,
    )
    analysis_payload, _ = _analysis_payload_from_authoritative(
        outcome["report"],
        expected_input_count=len(classified_rows),
    )
    traces = enumerate_boundary_gate_traces(analysis_payload["units"], analysis_payload["l0"])
    manual_payload = _load_json(manual_path)
    comparison = analyze(
        manual_payload,
        analysis_payload,
        manual_path=manual_path,
        html_path=input_path,
        domain_start=int(domain_start),
        domain_end=int(domain_end),
    )
    matched = _attach_manual_matches(comparison, traces)
    return {
        "schema_version": SCHEMA_VERSION,
        "as_of_root_idx": int(domain_end),
        "trace_count": len(traces),
        "accepted_count": sum(bool(row.get("accepted")) for row in traces),
        "first_rejection_counts": dict(sorted(Counter(str(row.get("first_rejection_gate") or "accepted") for row in traces).items())),
        "traces": traces,
        "manual_error_matches": matched,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, required=True)
    parser.add_argument("--manual", type=Path, default=DEFAULT_MANUAL)
    parser.add_argument("--domain-start", type=int, default=DEFAULT_DOMAIN[0])
    parser.add_argument("--domain-end", type=int, default=DEFAULT_DOMAIN[1])
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args(argv)
    report = run(
        input_path=args.input_json,
        manual_path=args.manual,
        domain_start=args.domain_start,
        domain_end=args.domain_end,
    )
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("schema_version", "as_of_root_idx", "trace_count", "accepted_count", "first_rejection_counts")}, ensure_ascii=False))
    print(f"json_out={args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
