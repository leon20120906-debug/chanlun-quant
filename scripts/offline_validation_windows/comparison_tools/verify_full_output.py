"""Read-only saved-output invariant verification for any full-source V66 run.

This script imports no engine module and never invokes a classifier or broker.
It checks the saved authoritative output, recorded independent audits, projection
provenance and the exact bundle revision bound by the recorded contract result.
It does not re-run the structural-rule audit or claim first-knowable OHLC replay.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sys
import traceback


EXECUTED_LEVELS = ("L0", "L1", "L2", "L3")
ALL_LEVELS = (*EXECUTED_LEVELS, "L4")
REQUIRED_VALIDATIONS = (
    "no_internal_residual", "compound_unresolved_tail_valid",
    "boundary_pending_only_at_edges", "pending_only_at_physical_right",
    "no_internal_pending_gap", "confirmed_plus_pending_exactly_covers_input",
    "no_even_confirmed_unit", "no_same_direction_adjacent_walk",
    "l1_projection_sequence_valid", "projected_count_matches_final_walks",
    "projected_direction_matches_source_walk", "only_edge_nonprojectable_walks",
)
EMPTY_VALIDATION_LISTS = (
    "missing_input_segment_indices", "duplicate_input_segment_indices",
    "unknown_input_segment_indices", "internal_boundary_pending_positions",
    "recursive_projection_hard_gap_ids", "illegal_unit_ids",
    "same_direction_adjacent_pairs",
)
SOURCE_FIELDS = ("idx", "begin_idx", "end_idx", "p1", "p2", "low", "high", "t1", "t2", "is_sure")
PRIVATE_NORMALIZATION_FIELDS = frozenset((
    "_v60_observation_explicit_source_fields", "_v65_failed_breakout_missing_source_fields",
))
COMPACT_FIELDS = (
    "idx", "name", "begin_idx", "end_idx", "t1", "t2", "p1", "p2", "high", "low", "dir", "direction", "is_sure",
    "source_level", "source_level_local_indices", "source_root_l0_segment_indices",
    "source_final_unit_id", "source_final_unit_label", "source_layer", "segment_count",
    "source_is_ggdd_single_segment_turn", "ggdd_single_segment_turn", "rule",
    "source_is_single_segment_turn", "single_segment_turn",
)
SCHEMA_BASIS = {
    "executed_and_terminal_levels": "same_level_delivery._coordinate_lane_context: payload-backed L0-L3 are executed; L4 is terminal_output and has no classified final_units. staged_finalization.run_staged_finalization stops only when blocked or no formal next input remains; an unblocked empty projection is valid exhaustion, not a manufactured L4.",
    "L0_formal_and_watch": "same_level_delivery.build_l0_to_l4_delivery: watch retains the entire canonical input; formal L0 filters only explicit is_sure=False, not historical-prefix unit types. Counts and confirmation flags are derived from the actual input; leading and trailing unconfirmed rows are retained in watch.",
    "output_segment_count": "same_level_recursive._classify_recursive_level: output_segment_count=len(formal_next_segments), while next_segments is the separate watch projection.",
    "projectable_unit_types": "same_level_recursive._project_confirmed_walks_to_next_level_with_snapshot: all_walks filters unit_type=='walk'; legal one-segment turns remain walk units and carry separate flags. No minimum source-count check is imposed here.",
    "formal_coordinates": "same_level_delivery._single_chain_formal_segments: preserve compact fields, reindex idx/name, and map source_level_local_indices through the lower formal publication map.",
    "private_source_normalization": "Only _v60_observation_explicit_source_fields and _v65_failed_breakout_missing_source_fields are ignored for upper-input identity; prices, time, direction, confirmation, source maps, order, and all other fields must match.",
    "contract_binding": "same_level_sidepath_contracts validation records bundle_revision=_revision(bundle), using canonical JSON SHA256 over the complete saved bundle.",
}


def read_json(path: Path):
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8-sig") as stream:
            return json.load(stream)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def file_sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def revision(value) -> str:
    digest = hashlib.sha256()
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    for part in encoder.iterencode(value):
        digest.update(part.encode("utf-8"))
    return "sha256:" + digest.hexdigest()


def clean_normalization(rows):
    return [{key: value for key, value in row.items() if key not in PRIVATE_NORMALIZATION_FIELDS} for row in rows]


def compact(row):
    return {key: row.get(key) for key in COMPACT_FIELDS if key in row}


def contiguous(values):
    return bool(values) and all(type(value) is int for value in values) and values == list(range(values[0], values[-1] + 1))


def verify(outcome, contract, source, run_manifest):
    checks = []
    errors = []

    def check(name, ok, detail=None):
        row = {"check": name, "passed": bool(ok)}
        if detail is not None:
            row["detail"] = detail
        checks.append(row)
        if not ok:
            errors.append(row)

    original = source["segments"]
    input_rev = revision(original)
    input_ids = [row.get("idx") for row in original]
    confirmed_ids = {row["idx"] for row in original if row.get("is_sure") is True}
    unconfirmed_ids = {row["idx"] for row in original if row.get("is_sure") is False}
    first_confirmed = min(confirmed_ids) if confirmed_ids else None
    last_confirmed = max(confirmed_ids) if confirmed_ids else None
    leading_unconfirmed = {idx for idx in unconfirmed_ids if first_confirmed is not None and idx < first_confirmed}
    trailing_unconfirmed = {idx for idx in unconfirmed_ids if last_confirmed is not None and idx > last_confirmed}
    check("input.canonical_revision_bound", input_rev == run_manifest.get("input_segments_sha256") and ("sha256" not in source or input_rev == source["sha256"]), input_rev)
    check("input.contiguous_one_based_sources", bool(original) and all(type(idx) is int for idx in input_ids) and input_ids == list(range(1, len(original) + 1)))
    check("input.explicit_confirmation_flags", all(type(row.get("is_sure")) is bool for row in original))
    check("input.no_unconfirmed_inside_confirmed_range", not confirmed_ids or unconfirmed_ids == leading_unconfirmed | trailing_unconfirmed, {"unconfirmed_indices": sorted(unconfirmed_ids), "leading_count": len(leading_unconfirmed), "trailing_count": len(trailing_unconfirmed)})
    check("run.full_cold_source_binding", run_manifest.get("input_segments_sha256") == input_rev and run_manifest.get("input_count") == len(original) and run_manifest.get("confirmed_count") == len(confirmed_ids) and run_manifest.get("force_full") is True and run_manifest.get("previous_state") is None and run_manifest.get("cold_isolated_run") is True and run_manifest.get("scope") == "off")

    report = outcome["report"]
    bundle = outcome["bundle"]
    manifest = bundle["manifest"]
    levels = report.get("levels") or []
    by_level = {entry.get("level"): entry for entry in levels}
    executed_levels = [entry.get("level") for entry in levels]
    check("report.contiguous_executed_levels", 1 <= len(levels) <= len(EXECUTED_LEVELS) and executed_levels == list(EXECUTED_LEVELS[:len(levels)]), executed_levels)
    last_projection = levels[-1].get("formal_next_segments") if levels else None
    expected_highest = f"L{len(levels)}" if last_projection else executed_levels[-1] if executed_levels else "L0"
    check("report.no_unexecuted_nonempty_level", len(levels) == len(EXECUTED_LEVELS) or last_projection == [], {"executed": executed_levels, "last_formal_next_count": len(last_projection or [])})
    check("report.complete_unblocked", report.get("status") == "complete" and report.get("blocked") is False, {"status": report.get("status"), "blocked": report.get("blocked")})
    check("report.requested_L4_actual_materialized_level", report.get("requested_max_level") == 4 and report.get("highest_materialized_level") == expected_highest and manifest.get("highest_materialized_level") == expected_highest, {"expected": expected_highest, "report": report.get("highest_materialized_level"), "manifest": manifest.get("highest_materialized_level")})
    check("manifest.status_ok", manifest.get("status") == "ok", manifest.get("status"))
    runs = manifest.get("level_runs") or []
    check("manifest.level_runs_exact", [item.get("level") for item in runs] == executed_levels)
    bundle_levels = bundle.get("levels") or {}
    check("bundle.level_keys_exact", set(bundle_levels) == set(ALL_LEVELS))
    coordinate_context = manifest.get("coordinate_context") or {}
    for lane in ("formal", "watch"):
        contexts = (coordinate_context.get(lane) or {}).get("levels") or {}
        observed_status = {level: (contexts.get(level) or {}).get("execution_status") for level in ALL_LEVELS}
        expected_status = {level: "executed" if level in executed_levels else "not_executed_no_input" for level in EXECUTED_LEVELS}
        expected_status["L4"] = "terminal_output"
        check(f"manifest.{lane}.execution_status", observed_status == expected_status, observed_status)
        terminal = contexts.get("L4") or {}
        check(f"manifest.{lane}.L4_is_projection_only", not terminal.get("final_units") and not terminal.get("classified_segment_indices"))

    # A saved contract is accepted only if it binds this exact saved bundle.
    bundle_rev = revision(bundle)
    check("contract.exact_bundle_revision", contract.get("bundle_revision") == bundle_rev, {"actual": bundle_rev, "contract": contract.get("bundle_revision")})
    check("contract.passed_zero_errors", contract.get("passed") is True and contract.get("error_count") == 0 and contract.get("errors") == [], {"error_count": contract.get("error_count"), "errors": contract.get("errors")})
    gate = manifest.get("quality_gate") or {}
    required_gate = ("structural_validation_passed", "strict_zero_audit_failure", "sidepath_production_ready", "sidepath_core_stable")
    zero_gate = ("unresolved_failure_count", "middle_failure_count", "middle_severe_failure_count", "middle_minor_failure_count", "edge_failure_count", "severe_anomaly_count")
    check("quality_gate.required_passes", all(gate.get(key) is True for key in required_gate), {key: gate.get(key) for key in required_gate})
    check("quality_gate.zero_failures", all(gate.get(key) == 0 for key in zero_gate), {key: gate.get(key) for key in zero_gate})
    check("quality_gate.sidepath_baseline", gate.get("business_baseline") == "sidepath_accepted_rules" and gate.get("main_flow_result_comparison_used_as_gate") is False)

    level_results = []
    projections = {}
    for level in executed_levels:
        entry = by_level.get(level)
        if not isinstance(entry, dict):
            check(f"{level}.entry_present", False)
            continue
        payload = entry.get("payload") or {}
        rows = payload.get("segments") or []
        units = payload.get("final_units") or []
        ids = [row.get("idx") for row in rows]
        consumed = [idx for unit in units for idx in unit.get("segment_indices") or []]
        check(f"{level}.exact_once", bool(rows) and ids == consumed and len(consumed) == len(set(consumed)), {"input_count": len(ids), "consumed_count": len(consumed)})
        bad_units = [unit.get("final_unit_id") for unit in units if not contiguous(unit.get("segment_indices") or []) or unit.get("start_seg_idx") != (unit.get("segment_indices") or [None])[0] or unit.get("end_seg_idx") != (unit.get("segment_indices") or [None])[-1] or unit.get("segment_count") != len(unit.get("segment_indices") or [])]
        check(f"{level}.unit_ranges_bound", not bad_units, bad_units)
        validation = entry.get("validation") or {}
        bad_validation = [key for key in REQUIRED_VALIDATIONS if validation.get(key) is not True]
        false_boolean_fields = [key for key, value in validation.items() if type(value) is bool and value is False]
        check(f"{level}.all_validation_flags", not bad_validation and not false_boolean_fields, {"missing_or_false_required": bad_validation, "false_boolean_fields": false_boolean_fields})
        bad_lists = {key: validation.get(key) for key in EMPTY_VALIDATION_LISTS if validation.get(key) != []}
        check(f"{level}.no_validation_errors", not bad_lists and validation.get("recursive_projection_hard_gap_count") == 0 and validation.get("final_residual_count") == 0, bad_lists)
        audit = (payload.get("fallback_repair") or {}).get("after_audit") or {}
        failing_unit_audits = [item.get("final_unit_id") for item in audit.get("unit_audits") or [] if item.get("status") == "fail"]
        check(f"{level}.independent_audit_zero_fail", type(audit.get("fail_count")) is int and audit["fail_count"] == 0 and not audit.get("failed_units") and not failing_unit_audits, {"pass_count": audit.get("pass_count"), "fail_count": audit.get("fail_count"), "failing_unit_ids": failing_unit_audits})
        formal = entry.get("formal_next_segments")
        check(f"{level}.formal_next_present", isinstance(formal, list))
        formal = formal if isinstance(formal, list) else []
        projections[level] = formal
        check(f"{level}.declared_counts", entry.get("input_segment_count") == len(rows) and entry.get("output_segment_count") == len(formal))
        row_by_id = {row["idx"]: row for row in rows}
        unit_by_sources = {tuple(unit.get("segment_indices") or []): unit for unit in units}
        projection_errors = []
        for projected in formal:
            atom_ids = projected.get("source_level_local_indices") or []
            problem = []
            unit = unit_by_sources.get(tuple(atom_ids))
            if projected.get("is_sure") is not True or projected.get("source_level") != level or not contiguous(atom_ids) or any(idx not in row_by_id for idx in atom_ids):
                problem.append("unconfirmed_or_invalid_source_span")
            elif any(row_by_id[idx].get("is_sure") is not True for idx in atom_ids):
                problem.append("unconfirmed_source_promoted")
            if unit is None or unit.get("unit_type") != "walk" or unit.get("completion_state") != "complete" or unit.get("recursive_projection_blocked") is True:
                problem.append("not_a_completed_projectable_walk")
            elif projected.get("source_final_unit_id") != unit.get("final_unit_id") or projected.get("direction") != unit.get("direction"):
                problem.append("walk_identity_or_direction_mismatch")
            if atom_ids and all(idx in row_by_id for idx in atom_ids):
                atom_rows = [row_by_id[idx] for idx in atom_ids]
                root_ids = list(dict.fromkeys(root for row in atom_rows for root in row.get("source_root_l0_segment_indices") or []))
                if projected.get("source_root_l0_segment_indices") != root_ids or not root_ids or not set(root_ids) <= confirmed_ids:
                    problem.append("root_provenance_mismatch_or_live_tail_promoted")
                expected_geometry = {"p1": atom_rows[0]["p1"], "p2": atom_rows[-1]["p2"], "t1": atom_rows[0]["t1"], "t2": atom_rows[-1]["t2"], "low": min(row["low"] for row in atom_rows), "high": max(row["high"] for row in atom_rows)}
                if any(projected.get(key) != value for key, value in expected_geometry.items()):
                    problem.append("geometry_not_actual_source_envelope")
            if problem:
                projection_errors.append({"idx": projected.get("idx"), "problems": problem})
        check(f"{level}.formal_projection_source_proofs", not projection_errors, {"count": len(projection_errors), "examples": projection_errors[:25]})
        if level == "L0":
            mismatches = []
            for actual, original_row in zip(rows, original):
                wrong = [key for key in SOURCE_FIELDS if actual.get(key) != original_row.get(key)]
                if str(actual.get("direction") or actual.get("dir") or "").lower() != str(original_row.get("dir") or "").lower():
                    wrong.append("direction")
                if actual.get("source_root_l0_segment_indices") != [original_row["idx"]]:
                    wrong.append("source_root_l0_segment_indices")
                if wrong:
                    mismatches.append({"idx": original_row["idx"], "fields": wrong})
            check("L0.full_original_source_identity", len(rows) == len(original) and not mismatches, {"count": len(mismatches), "examples": mismatches[:25]})
            nonformal_errors = []
            for idx in sorted(unconfirmed_ids):
                owners = [unit for unit in units if idx in (unit.get("segment_indices") or [])]
                owner = owners[0] if len(owners) == 1 else {}
                valid = len(owners) == 1 and owner.get("unit_type") != "walk" and owner.get("completion_state") != "complete" and owner.get("is_sure") is False and owner.get("recursive_projection_blocked") is True and owner.get("frozen") is not True and owner.get("completion_confirming_seg_idx") is None and owner.get("completion_confirmation_witness") is None
                if idx in leading_unconfirmed:
                    valid = valid and owner is units[0] and owner.get("unit_type") == "historical_prefix_residual"
                if idx in trailing_unconfirmed:
                    valid = valid and owner is units[-1] and owner.get("unit_type") == "boundary_pending" and owner.get("completion_state") == "forming" and owner.get("end_seg_idx") == input_ids[-1]
                if not valid:
                    nonformal_errors.append({"idx": idx, "owner_count": len(owners), "unit_type": owner.get("unit_type"), "completion_state": owner.get("completion_state")})
            check("L0.all_unconfirmed_sources_remain_nonformal", not nonformal_errors, {"leading_count": len(leading_unconfirmed), "trailing_count": len(trailing_unconfirmed), "errors": nonformal_errors[:25]})
        else:
            predecessor = f"L{int(level[1:]) - 1}"
            expected_sources = projections.get(predecessor) or []
            check(f"{level}.input_is_actual_lower_formal_projection", clean_normalization(rows) == clean_normalization(expected_sources))
        forming_units = [unit for unit in units if unit.get("unit_type") == "boundary_pending" and unit.get("completion_state") == "forming"]
        level_results.append({
            "level": level,
            "input_count": len(rows),
            "final_unit_count": len(units),
            "unit_types": dict(Counter(unit.get("unit_type") for unit in units)),
            "completed_confirmed_walk_count": sum(
                unit.get("unit_type") == "walk"
                and unit.get("completion_state") == "complete"
                and unit.get("is_sure") is True
                and unit.get("recursive_projection_blocked") is not True
                for unit in units
            ),
            "forming_pending_count": len(forming_units),
            "forming_pending_units": [
                {key: unit.get(key) for key in ("final_unit_id", "start_seg_idx", "end_seg_idx", "segment_count", "direction", "is_sure", "recursive_projection_blocked")}
                for unit in forming_units
            ],
            "formal_next_count": len(formal),
            "audit_pass_count": audit.get("pass_count"),
            "audit_fail_count": audit.get("fail_count"),
            "validation": validation,
            "last_units": [{key: unit.get(key) for key in ("unit_type", "start_seg_idx", "end_seg_idx", "direction", "completion_state", "is_sure")} for unit in units[-3:]],
        })

    # Reconstruct publication coordinates, rather than comparing raw local IDs
    # with reindexed formal IDs or assuming an existing L4 key means completion.
    watch_l0 = (bundle.get("watch_segments_by_level") or {}).get("L0") or []
    watch_errors = []
    for actual, source_row in zip(watch_l0, original):
        wrong = [key for key in SOURCE_FIELDS if actual.get(key) != source_row.get(key)]
        if actual.get("source_root_l0_segment_indices") != [source_row["idx"]]:
            wrong.append("source_root_l0_segment_indices")
        if wrong:
            watch_errors.append({"idx": source_row["idx"], "fields": wrong})
    check("watch.L0_retains_full_original_stream", len(watch_l0) == len(original) and not watch_errors, {"count": len(watch_errors), "examples": watch_errors[:25]})
    source_map = {}
    expected_l0 = []
    for row in watch_l0:
        if row.get("is_sure") is False:
            continue
        index = len(expected_l0) + 1
        actual = dict(row)
        actual.update(idx=index, name=f"seg{index}")
        expected_l0.append(actual)
        source_map[row["idx"]] = index
    check("formal.L0_confirmed_only", len(expected_l0) == len(confirmed_ids) and (bundle_levels.get("L0") or {}).get("segments") == expected_l0)
    for level in EXECUTED_LEVELS:
        formal = projections.get(level) or []
        next_level = f"L{int(level[1:]) + 1}"
        expected = []
        next_map = {}
        missing = []
        for index, raw in enumerate(formal, start=1):
            atom_ids = raw.get("source_level_local_indices") or []
            missing.extend(idx for idx in atom_ids if idx not in source_map)
            mapped = [source_map[idx] for idx in atom_ids if idx in source_map]
            item = compact(raw)
            item.update(idx=index, name=f"seg{index}", source_level_local_indices=mapped, segment_count=len(mapped))
            expected.append(item)
            next_map[raw["idx"]] = index
        actual = (bundle_levels.get(next_level) or {}).get("segments") or []
        check(f"formal.{next_level}.deterministic_projection", not missing and actual == expected, {"expected_count": len(expected), "actual_count": len(actual), "missing_source_ids": missing[:25]})
        source_map = next_map
    l4_rows = (bundle_levels.get("L4") or {}).get("segments") or []
    check("L4.actual_terminal_projection", len(l4_rows) == len(projections.get("L3") or []), {"count": len(l4_rows), "materialized": bool(l4_rows)})
    for level in ALL_LEVELS:
        formal_rows = (bundle_levels.get(level) or {}).get("segments") or []
        invalid_rows = [row.get("idx") for row in formal_rows if row.get("is_sure") is not True or not row.get("source_root_l0_segment_indices") or not set(row["source_root_l0_segment_indices"]) <= confirmed_ids]
        check(f"formal.{level}.no_live_tail_promoted", not invalid_rows, invalid_rows)
    for run in runs:
        level = run.get("level")
        check(f"manifest.{level}.audit_zero_fail", (run.get("fallback_after") or {}).get("fail_count") == 0)

    return {"schema_version": "saved_full_source_invariants_v2", "passed": not errors, "status": "passed" if not errors else "failed", "scope": "Saved-output verification only; no classifier, rule re-audit, broker or publication invoked.", "schema_basis": SCHEMA_BASIS, "input_count": len(original), "confirmed_count": len(confirmed_ids), "unconfirmed_count": len(unconfirmed_ids), "unconfirmed_indices": sorted(unconfirmed_ids), "input_sha256": input_rev, "bundle_revision": bundle_rev, "executed_levels": [entry.get("level") for entry in levels], "highest_materialized_level": report.get("highest_materialized_level"), "formal_level_counts": {level: len((bundle_levels.get(level) or {}).get("segments") or []) for level in ALL_LEVELS}, "quality_gate": gate, "contract_warnings": contract.get("warnings") or [], "levels": level_results, "check_count": len(checks), "failed_check_count": len(errors), "errors": errors, "checks": checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outcome", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--run-manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    paths = {"outcome": args.outcome, "contract": args.contract, "source": args.source, "run_manifest": args.run_manifest or args.outcome.parent / "run_manifest.json"}
    started = datetime.now(timezone.utc).isoformat()
    try:
        documents = {name: read_json(path) for name, path in paths.items()}
        result = verify(**documents)
        source_file_sha = file_sha(args.source)
        file_check = {"check": "run.input_file_sha256", "passed": documents["run_manifest"].get("input_file_sha256") == source_file_sha, "detail": {"actual": source_file_sha, "manifest": documents["run_manifest"].get("input_file_sha256")}}
        result["checks"].append(file_check)
        result["check_count"] = len(result["checks"])
        if not file_check["passed"]:
            result["passed"] = False
            result["status"] = "failed"
            result["errors"].append(file_check)
            result["failed_check_count"] = len(result["errors"])
        result["files"] = {name: {"path": str(path.resolve()), "sha256": file_sha(path)} for name, path in paths.items()}
    except Exception as exc:
        result = {"schema_version": "saved_full_source_invariants_v2", "passed": False, "status": "verification_error", "exception": repr(exc), "traceback": traceback.format_exc(), "files": {name: str(path.resolve()) for name, path in paths.items()}}
    result["started_utc"] = started
    result["finished_utc"] = datetime.now(timezone.utc).isoformat()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    temp = args.out.with_suffix(args.out.suffix + ".next")
    temp.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temp.replace(args.out)
    print(json.dumps({key: result.get(key) for key in ("status", "passed", "executed_levels", "highest_materialized_level", "formal_level_counts", "check_count", "failed_check_count", "errors", "exception")}, ensure_ascii=False))
    return 0 if result.get("passed") else 1


if __name__ == "__main__":
    sys.exit(main())
