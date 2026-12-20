"""Describe the original comparison receipts without modifying the comparison policy."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


POLICY = "b22595831054b597511836ad6271bc584cc0c4556650d067c11db32ffefb1636"
# These seven post-run counters are sourced from the role bank in
# l1_raw_suffix.py, selection_suffix.py and l0_whole_priority.py.
AUDIT_COUNTERS = frozenset({
    "raw_graph_suffix_builds", "raw_starts_reused", "raw_suffix_ends_reused",
    "selection_suffix_reuse_calls", "selection_suffix_starts_reused",
    "v26_suffix_reuse_calls", "v26_suffix_starts_reused",
})
COUNTER_PATH = re.compile(r"/candidate_rebuild_runtime/dependency_reuse/upper_levels/L[1-3]/audit/([^/]+)$")


def read_json(path):
    return json.loads(Path(path).read_bytes())


def file_sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_file(path, expected):
    if file_sha(path) != expected:
        raise ValueError(f"Receipt digest differs: {path}")
    return read_json(path)


def is_known_audit_counter(diff):
    found = COUNTER_PATH.search(diff["path"])
    return (found is not None and found[1] in AUDIT_COUNTERS
            and diff["reason"] in ("removed", "added", "value_changed")
            and all(value is None or type(value) is int for value in (diff["before"], diff["after"])))


def describe(row):
    run = verified_file(row["receipt"], row["receipt_sha256"])
    if (run["symbol"], run["state"], run["strict_passed"]) != (
        row["symbol"], row["state"], row["strict_passed"]
    ):
        raise ValueError("Comparison index disagrees with original receipt")
    result = {
        "symbol": run["symbol"], "state": run["state"], "strict_passed": run["strict_passed"],
        "wall_seconds": run["wall_seconds"], "before_state": run.get("before", {}).get("state"),
        "after_state": run.get("after", {}).get("state"), "receipt": row["receipt"],
        "receipt_sha256": row["receipt_sha256"], "exception": run.get("exception"),
    }
    if "comparison_receipt" not in run:
        return result
    cmp = verified_file(run["comparison_receipt"], run["comparison_receipt_sha256"])
    if cmp["policy_sha256"] != POLICY:
        raise ValueError("Comparison used an unexpected policy")
    diffs = cmp["differences"]
    counters = [entry for entry in diffs if is_known_audit_counter(entry)]
    count = cmp["different_field_count"]
    fully_listed = cmp["differences_truncated"] is False and count == len(diffs)
    result.update(
        comparison_receipt=run["comparison_receipt"],
        comparison_receipt_sha256=run["comparison_receipt_sha256"],
        comparison_passed=cmp["passed"],
        diagnostic_acceptance_passed=cmp.get("acceptance_passed"),
        complete_business_summary_equal=cmp["complete_business_summary_equal"],
        scope_and_input_bound=cmp["independent_input_and_frozen_source_bindings_passed"],
        raw_diagnostic_readonly_invariants_passed=cmp["raw_diagnostic_readonly_invariants_passed"],
        different_field_count=count, all_differences_listed=fully_listed,
        old_contract_corrected=run.get("old_saved_contract_correction", {}).get("passed"),
        only_known_audit_runtime_counters_differ=(fully_listed and count > 0 and count == len(counters)),
        audit_runtime_counter_fields=dict(Counter(row["path"].rsplit("/", 1)[-1] for row in counters)),
        unclassified_paths=[entry["path"] for entry in diffs if not is_known_audit_counter(entry)],
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--dataset-manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    batch = read_json(args.batch)
    if batch["plan_only"] is not False or batch["dataset_manifest_sha256"] != file_sha(args.dataset_manifest):
        raise ValueError("Expected a real comparison batch bound to the supplied input manifest")
    symbols = read_json(args.dataset_manifest)["symbols"]
    rows = [describe(row) for row in batch["attempts"]]
    actual = [row["symbol"] for row in rows]
    expected = [row["symbol"] for row in symbols]
    if actual != expected[:len(actual)]:
        raise ValueError("Comparison record order or symbol identity differs")
    readings = [row for row in rows if "comparison_receipt" in row]
    all_finished = actual == expected
    report = {
        "schema_version": "v66_windows_saved_comparison_summary_v1",
        "comparison_policy_sha256": POLICY, "original_batch": str(args.batch.resolve()),
        "original_batch_sha256": file_sha(args.batch),
        "all_symbols_have_terminal_comparison_records": all_finished,
        "terminal_comparison_rows": len(rows), "complete_pairs_read": len(readings),
        "states": dict(Counter(row["state"] for row in rows)),
        "business_summaries_equal": sum(row["complete_business_summary_equal"] is True for row in readings),
        "pairs_with_only_audit_runtime_count_differences": sum(
            row["only_known_audit_runtime_counters_differ"] for row in readings),
        "pairs_with_unclassified_differences": [row["symbol"] for row in readings
            if row["unclassified_paths"] or not row["all_differences_listed"]],
        "scope": "This report describes original comparison differences. All original strict and diagnostic flags are retained.",
        "symbols": rows,
    }
    stage = args.out.with_suffix(args.out.suffix + ".next")
    stage.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stage.replace(args.out)
    print(json.dumps({key: value for key, value in report.items() if key != "symbols"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
