"""Compare saved complete V66 runs with the frozen intake tools on Windows."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace
from uuid import uuid4


TOOL_MANIFEST_SHA = "45867495a8295b321c0c7ad7b4aadc5ace239e54fa61a149bbb62421aea29f9a"
REVALIDATOR_SHA = "b3ade81f6ba84aa2e1d85587da2384a06b4495aef35812ad6f29d335b8a4d73a"
CONTRACT_HELPER_SHA = "d444d70f20c32e8b8aba24a5542ce24b862e79b4e4d1c08a1b0d83a869691f2b"
CORRECTED_MANIFEST_SHA = "c203be6235b7ff1a47a87b434ab98f60c1dfb738c407e120b296b2cccec7645c"
RULE_VERSION = "ver9_legal_whole_priority_v66_completeness_and_nine_member_upgrade"
REVIEWED_ERROR = re.compile(r"L[0-3] center [0-9]+: member does not overlap fixed center range")
CONTRACT_FAILURE = "RuntimeError('complete acceptance did not pass; inspect saved summary and contract')"
DEFAULT_RUNTIME = Path(__file__).resolve().parent.parent / "windows_offline" / "win_runtime.py"


def file_sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    temp = path.with_suffix(path.suffix + ".next")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8]


def bind_tools(tools):
    if tools.name != "comparison_tools":
        tools = tools / "comparison_tools"
    tools = tools.resolve(strict=True)
    comparison_manifest = tools / "tool_manifest.json"
    if file_sha(comparison_manifest) != TOOL_MANIFEST_SHA:
        raise ValueError("Unknown frozen comparison tool manifest")
    listed = read_json(comparison_manifest)["files"]
    contract_fix = tools.parent / "contract_fix"
    expected = {tools / name: digest for name, digest in listed.items()}
    expected.update({
        contract_fix / "revalidate_saved_contract.py": REVALIDATOR_SHA,
        contract_fix / "validate_saved_bundle.py": CONTRACT_HELPER_SHA,
        contract_fix / "project/frozen_source_manifest.json": CORRECTED_MANIFEST_SHA,
    })
    if any(file_sha(path) != digest for path, digest in expected.items()):
        raise ValueError("A frozen verifier, policy or contract correction dependency changed")
    return tools, {str(path): digest for path, digest in expected.items()}


def source_binding(path):
    manifest = read_json(path)
    files = manifest.get("source_hashes", manifest.get("source_files"))
    revision = manifest.get("source_revision")
    if not isinstance(files, dict) or not files or not isinstance(revision, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", revision):
        raise ValueError(f"Invalid frozen source manifest: {path}")
    if any(not re.fullmatch(r"[0-9a-f]{64}", value) for value in files.values()):
        raise ValueError(f"Invalid file hashes in source manifest: {path}")
    return {"path": str(path), "sha256": file_sha(path), "revision": revision, "files": files}


def market_binding(dataset, manifest_path, member):
    recursive = member["files"]["recursive_sources"]
    relative = PurePosixPath(recursive["path"])
    if relative.is_absolute() or ".." in relative.parts or "\\" in recursive["path"] or ":" in recursive["path"]:
        raise ValueError(f"Unsafe dataset member: {relative}")
    path = manifest_path.parent / relative
    expected = dataset["files"][recursive["path"]]
    raw = path.read_bytes()
    file_digest = hashlib.sha256(raw).hexdigest()
    rows = json.loads(raw)["segments"]
    if any(type(row.get("idx")) is not int or type(row.get("is_sure")) is not bool for row in rows):
        raise ValueError(f"Dataset has a non-native index or confirmation flag: {path}")
    canonical = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    segments_sha = "sha256:" + hashlib.sha256(canonical).hexdigest()
    trusted_counts = member["sources"]
    if (file_digest != expected["sha256"].removeprefix("sha256:") or len(raw) != expected["bytes"]
            or segments_sha != recursive["segments_canonical_sha256"] or len(rows) != trusted_counts["count"]
            or sum(row["is_sure"] for row in rows) != trusted_counts["confirmed"]
            or [row["idx"] for row in rows] != list(range(1, len(rows) + 1))):
        raise ValueError(f"Dataset member no longer binds complete canonical source: {path}")
    return {"path": str(path), "member": str(relative), "file_sha256": file_digest,
            "segments_sha256": segments_sha, "count": len(rows), "confirmed": trusted_counts["confirmed"],
            "symbol": member["symbol"], "base_level": member["base_level"]}


def direct_run(path):
    if path.is_file() and path.name in {"outcome.json.gz", "run_manifest.json"}:
        return path.parent
    if (path / "run").is_dir() or (path / "attempt_state.json").is_file():
        return path / "run"
    return path


def newest_run(root, stub):
    symbol_root = root / stub
    if not symbol_root.is_dir():
        return None
    for attempt in sorted(symbol_root.iterdir(), reverse=True):
        if not attempt.is_dir():
            continue
        state_path = attempt / "attempt_state.json"
        if state_path.is_file() and read_json(state_path).get("mode") == "preflight":
            continue
        run = direct_run(attempt)
        if (run / "preflight.json").is_file():
            continue
        if state_path.is_file() or (run / "run_manifest.json").is_file():
            return run
    if any((symbol_root / name).is_file() for name in ("run_manifest.json", "failure.json")):
        return symbol_root
    return None


def inspect_run(run, market, source, dataset_sha):
    if run is None:
        return {"state": "missing_run"}
    result = {"path": str(run), "state": "incomplete_run"}
    state_path = run.parent / "attempt_state.json" if run.name == "run" else None
    if state_path is not None and state_path.is_file():
        state = read_json(state_path)
        result["attempt_state"] = state.get("status")
        if state.get("mode") == "preflight":
            return {**result, "state": "preflight_only"}
        if not (run.parent / "parent_exit.json").is_file():
            return {**result, "state": "missing_parent_exit"}
    if (run / "preflight.json").is_file():
        return {**result, "state": "preflight_only"}
    manifest_path = run / "run_manifest.json"
    if not manifest_path.is_file():
        return result
    manifest = read_json(manifest_path)
    recorded_source = manifest.get("source_manifest_binding") or {}
    recorded_dataset = manifest.get("dataset_binding") or {}
    identity = (manifest.get("symbol"), manifest.get("base_level"), manifest.get("input_file_sha256"),
                manifest.get("input_segments_sha256"), manifest.get("input_count"), manifest.get("confirmed_count"))
    expected = tuple(market[name] for name in ("symbol", "base_level", "file_sha256", "segments_sha256", "count", "confirmed"))
    if (identity != expected or manifest.get("source_revision") != source["revision"]
            or manifest.get("source_hashes") != source["files"] or recorded_source.get("sha256") != source["sha256"]
            or recorded_source.get("file_count") != len(source["files"]) or recorded_dataset.get("sha256") != dataset_sha
            or recorded_dataset.get("member") != market["member"] or manifest.get("rule_version") != RULE_VERSION):
        raise ValueError(f"Run manifest does not bind requested market input, source or rule: {run}")
    if not (manifest.get("force_full") is True and manifest.get("previous_state") is None
            and manifest.get("cold_isolated_run") is True and manifest.get("scope") == "off"
            and manifest.get("run_kind") == "full_acceptance" and manifest.get("no_search_budget_changes") is True):
        return {**result, "state": "not_cold_full"}
    result.update(run_manifest_sha256=file_sha(manifest_path), source_revision=source["revision"])

    paths = {name: run / name for name in ("outcome.json.gz", "summary.json", "contract_validation.json", "source_integrity.json", "events.jsonl")}
    failure_path = run / "failure.json"
    failure = read_json(failure_path) if failure_path.is_file() else None
    result["original_failure"] = None if failure is None else {"path": str(failure_path), "exception": failure.get("exception")}
    if not all(path.is_file() and path.stat().st_size for path in paths.values()):
        return result
    summary = read_json(paths["summary.json"])
    contract = read_json(paths["contract_validation.json"])
    integrity = read_json(paths["source_integrity.json"])
    if (summary.get("status") != "completed" or summary.get("report_status") != "complete"
            or summary.get("report_blocked") is not False):
        return {**result, "state": "blocked_or_incomplete"}
    if not (integrity.get("all_production_files_unchanged") is True and integrity.get("input_file_unchanged") is True
            and integrity.get("input_rows_unchanged") is True and integrity.get("source_revision") == source["revision"]):
        return {**result, "state": "original_integrity_failed"}
    errors = contract.get("errors")
    result.update(original_summary_passed=summary.get("passed"), original_contract_passed=contract.get("passed"),
                  original_contract_errors=errors)
    parent_exit = run.parent / "parent_exit.json" if state_path is not None else None
    process_passed = parent_exit is None or not parent_exit.is_file() or read_json(parent_exit).get("exit_code") == 0
    if (summary.get("passed") is True and contract.get("passed") is True and errors == []
            and contract.get("error_count") == 0 and failure is None and process_passed):
        return {**result, "state": "complete_original_pass"}
    if (summary.get("passed") is False and contract.get("passed") is False and isinstance(errors, list) and errors
            and contract.get("error_count") == len(errors) and failure and failure.get("exception") == CONTRACT_FAILURE
            and all(isinstance(error, str) and REVIEWED_ERROR.fullmatch(error) for error in errors)):
        return {**result, "state": "complete_reviewed_overlap_rejection"}
    return {**result, "state": "complete_unreviewed_rejection"}


def run_tool(script_args, stage, attempt, env):
    command = [sys.executable, "-s", "-B", "-u", "-X", "utf8", *map(str, script_args)]
    started = time.perf_counter()
    with (attempt / f"{stage}.log").open("xb") as log:
        child = subprocess.run(command, env=env, cwd=attempt, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    result = {"stage": stage, "command": command, "exit_code": child.returncode, "wall_seconds": time.perf_counter() - started}
    write_json(attempt / f"{stage}_process.json", result)
    return result


def verify_saved(run, side, args, attempt, market, env):
    output = attempt / f"{side}_independent_verification.json"
    stage = run_tool([args.tools / "verify_full_output.py", "--outcome", run / "outcome.json.gz",
                      "--contract", run / "contract_validation.json", "--source", market["path"],
                      "--run-manifest", run / "run_manifest.json", "--out", output], f"{side}_verify", attempt, env)
    checked = read_json(output) if output.is_file() else {}
    return {**stage, "passed": stage["exit_code"] == 0 and checked.get("passed") is True,
            "check_count": checked.get("check_count"), "receipt": str(output),
            "receipt_sha256": file_sha(output) if output.is_file() else None,
            "outcome_sha256": checked.get("files", {}).get("outcome", {}).get("sha256")}


def revalidate_original(run, args, attempt, market, env):
    validator = args.tools.parent / "contract_fix"
    validator_root = validator / "project"
    old_root = args.before_source_root or args.tools.parent / "source_PERF8"
    output = attempt / "corrected_old_contract"
    stage = run_tool([Path(__file__), "--_contract-child", args.windows_runtime, validator / "revalidate_saved_contract.py",
                      "--outcome", run / "outcome.json.gz", "--old-contract", run / "contract_validation.json",
                      "--run-manifest", run / "run_manifest.json", "--input", market["path"], "--output-dir", output,
                      "--source-root", validator_root, "--source-manifest", validator_root / "frozen_source_manifest.json",
                      "--old-source-root", old_root, "--old-source-manifest", args.before_source_manifest], "old_revalidate", attempt, env)
    receipt_path = output / "receipt.json"
    receipt = read_json(receipt_path) if receipt_path.is_file() else {}
    passed = (stage["exit_code"] == 0 and receipt.get("passed") is True and receipt.get("saved_invariants_passed") is True
              and receipt.get("original_contract_passed") is False and receipt.get("classification_engine_executed") is False
              and receipt.get("classification_identity_rewritten") is False)
    return {**stage, "passed": passed, "new_contract_passed": receipt.get("new_contract_passed"),
            "saved_invariant_check_count": receipt.get("saved_invariant_check_count"), "receipt": str(receipt_path),
            "receipt_sha256": file_sha(receipt_path) if receipt_path.is_file() else None,
            "outcome_sha256": receipt.get("original_files", {}).get("outcome", {}).get("sha256")}


def compare_attempt(before, after, args, attempt, market, record):
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONSAFEPATH"):
        env.pop(key, None)
    temp = attempt / "tmp"
    temp.mkdir()
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
               TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), SQLITE_TMPDIR=str(temp))
    if record["after"]["state"] != "complete_original_pass":
        return "candidate_result_unavailable_or_rejected"
    record["after_saved_output_check"] = verify_saved(after, "after", args, attempt, market, env)
    if not record["after_saved_output_check"]["passed"]:
        return "candidate_saved_output_check_failed"

    before_state = record["before"]["state"]
    if before_state in ("missing_run", "incomplete_run", "missing_parent_exit", "blocked_or_incomplete", "preflight_only"):
        return "candidate_only_missing_complete_baseline"
    diagnostic = before_state == "complete_reviewed_overlap_rejection"
    if diagnostic:
        record["old_saved_contract_correction"] = revalidate_original(before, args, attempt, market, env)
        if not record["old_saved_contract_correction"]["passed"]:
            return "old_saved_contract_correction_failed"
    elif before_state == "complete_original_pass":
        record["before_saved_output_check"] = verify_saved(before, "before", args, attempt, market, env)
        if not record["before_saved_output_check"]["passed"]:
            return "baseline_saved_output_check_failed"
    else:
        return "baseline_result_rejected"

    output_dir = attempt / ("diagnostic" if diagnostic else "strict")
    tool = args.tools / ("compare_completed_outputs_diagnostic.py" if diagnostic else "compare_full_outputs.py")
    record["comparison_process"] = run_tool([
        tool, "--before", before / "outcome.json.gz", "--after", after / "outcome.json.gz", "--directory", output_dir,
        "--policy", args.tools / "comparison_policy.json", "--market-input", market["path"],
        "--before-source-manifest", args.before_source_manifest, "--after-source-manifest", args.after_source_manifest,
    ], "diagnostic_compare" if diagnostic else "strict_compare", attempt, env)
    receipt_path = output_dir / ("diagnostic_equivalence.json" if diagnostic else "equivalence.json")
    if not receipt_path.is_file():
        return "comparison_tool_failed_without_receipt"
    receipt = read_json(receipt_path)
    record.update(comparison_receipt=str(receipt_path), comparison_receipt_sha256=file_sha(receipt_path),
                  different_field_count=receipt.get("different_field_count"))
    before_check = record["old_saved_contract_correction" if diagnostic else "before_saved_output_check"]
    for side, check in (("before", before_check), ("after", record["after_saved_output_check"])):
        binding = receipt.get(side, {})
        if (not check["outcome_sha256"] or binding.get("outcome_sha256") != check["outcome_sha256"]
                or binding.get("run_manifest_sha256") != record[side]["run_manifest_sha256"]):
            return "comparison_outcome_or_manifest_binding_changed"
    if diagnostic:
        if not (record["comparison_process"]["exit_code"] == 0 and receipt.get("diagnostic_completed") is True
                and receipt.get("passed") is False and receipt.get("acceptance_passed") is False
                and receipt.get("independent_input_and_frozen_source_bindings_passed") is True):
            return "diagnostic_receipt_failed"
        record["diagnostic_normalized_business_equal"] = receipt.get("normalized_business_equal") is True
        record["diagnostic_acceptance_passed"] = False
        return "diagnostic_equal" if record["diagnostic_normalized_business_equal"] else "diagnostic_different"
    record["strict_passed"] = (record["comparison_process"]["exit_code"] == 0 and receipt.get("passed") is True
                               and receipt.get("independent_input_and_frozen_source_bindings_passed") is True)
    return "strict_equal" if record["strict_passed"] else "strict_failed"


def contract_child(runtime, tool, remaining):
    if file_sha(tool) != REVALIDATOR_SHA:
        raise ValueError("The frozen revalidation tool changed")
    if sys.platform == "win32":
        sys.path.insert(0, str(runtime.parent))
        from win_runtime import peak_rss_kib

        def getrusage(who):
            if who != 0:
                raise ValueError("Only self resource usage is supported")
            return SimpleNamespace(ru_maxrss=peak_rss_kib())

        resource = ModuleType("resource")
        resource.RUSAGE_SELF = 0
        resource.getrusage = getrusage
        sys.modules["resource"] = resource
    sys.path.insert(0, str(tool.parent))
    sys.argv = [str(tool), *remaining]
    runpy.run_path(str(tool), run_name="__main__")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for side in ("before", "after"):
        selection = parser.add_mutually_exclusive_group(required=True)
        selection.add_argument(f"--{side}-runs", type=Path, help="Runs root containing exact dataset stubs")
        selection.add_argument(f"--{side}-attempt", type=Path, help="One exact attempt, run directory or outcome.json.gz")
        parser.add_argument(f"--{side}-source-manifest", type=Path, required=True)
    parser.add_argument("--before-source-root", type=Path, help="Exact old source copy for the overlap rejection correction")
    parser.add_argument("--dataset-manifest", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True, help="Intake bundle root or its comparison_tools directory")
    parser.add_argument("--windows-runtime", type=Path, default=DEFAULT_RUNTIME)
    parser.add_argument("--output", type=Path, required=True, help="Separate D-drive evidence directory for unique attempts")
    selected = parser.add_mutually_exclusive_group(required=True)
    selected.add_argument("--symbol", action="append", help="Repeat an exact original dataset symbol to specify order")
    selected.add_argument("--all", action="store_true")
    parser.add_argument("--plan-only", action="store_true", help="Bind manifests and read small receipts without opening outcomes or running tools")
    args = parser.parse_args()
    for name, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, name, value.resolve())
    if (args.before_attempt or args.after_attempt) and (args.all or len(args.symbol) != 1):
        parser.error("Explicit attempt paths require exactly one --symbol")
    if args.symbol and len(set(args.symbol)) != len(args.symbol):
        parser.error("Requested symbols must be unique")
    guarded = [args.tools, args.dataset_manifest.parent, args.before_source_manifest.parent, args.after_source_manifest.parent,
               args.before_attempt, args.after_attempt, args.before_runs, args.after_runs, args.before_source_root]
    if any(path is not None and args.output.is_relative_to(path if path.is_dir() or not path.suffix else path.parent) for path in guarded):
        parser.error("Comparison output must be separate from all source materials and run records")

    args.tools, tool_hashes = bind_tools(args.tools)
    before_source = source_binding(args.before_source_manifest)
    after_source = source_binding(args.after_source_manifest)
    dataset = read_json(args.dataset_manifest)
    dataset_sha = file_sha(args.dataset_manifest)
    candidates = [entry for entry in dataset["symbols"] if entry.get("saved_snapshot_ready") is True]
    symbols = {entry["symbol"]: entry for entry in candidates}
    if len(symbols) != len(candidates) or not symbols:
        raise ValueError("Expected unique complete dataset symbol identities")
    requested = list(symbols) if args.all else args.symbol
    if not all(symbol in symbols for symbol in requested):
        parser.error("Every requested symbol must exactly match a complete dataset entry")

    batch = args.output / stamp()
    batch.mkdir(parents=True)
    runtime_sha = file_sha(args.windows_runtime) if sys.platform == "win32" else None
    index = {"dataset_manifest_sha256": dataset_sha, "tool_manifest_sha256": TOOL_MANIFEST_SHA,
             "tool_sha256": tool_hashes, "wrapper_sha256": file_sha(Path(__file__)), "windows_runtime_sha256": runtime_sha,
             "interpreter": sys.executable, "plan_only": args.plan_only, "attempts": []}
    write_json(batch / "batch.json", index)
    for symbol in requested:
        member = symbols[symbol]
        stub = member["stub"]
        if Path(stub).name != stub or stub in (".", ".."):
            raise ValueError("Invalid dataset stub")
        attempt = batch / stub
        attempt.mkdir()
        record = {"symbol": symbol, "state": "inspecting", "strict_passed": False, "plan_only": args.plan_only,
                  "before_source_manifest_sha256": before_source["sha256"], "after_source_manifest_sha256": after_source["sha256"]}
        started = time.perf_counter()
        try:
            market = market_binding(dataset, args.dataset_manifest, member)
            before = direct_run(args.before_attempt) if args.before_attempt else newest_run(args.before_runs, stub)
            after = direct_run(args.after_attempt) if args.after_attempt else newest_run(args.after_runs, stub)
            record.update(market=market, before=inspect_run(before, market, before_source, dataset_sha),
                          after=inspect_run(after, market, after_source, dataset_sha))
            write_json(attempt / "receipt.json", record)
            record["state"] = "plan_only" if args.plan_only else compare_attempt(before, after, args, attempt, market, record)
        except Exception as error:
            record.update(state="comparison_error", exception=repr(error), strict_passed=False)
        record["wall_seconds"] = time.perf_counter() - started
        write_json(attempt / "receipt.json", record)
        index["attempts"].append({**{key: record[key] for key in ("symbol", "state", "strict_passed", "wall_seconds")},
                                 "receipt": str(attempt / "receipt.json"), "receipt_sha256": file_sha(attempt / "receipt.json")})
        write_json(batch / "batch.json", index)
        print(json.dumps(index["attempts"][-1], ensure_ascii=False))
    if args.plan_only:
        return 0 if all(row["state"] == "plan_only" for row in index["attempts"]) else 1
    return 0 if all(row["strict_passed"] for row in index["attempts"]) else 1


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--_contract-child":
        contract_child(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4:])
    else:
        raise SystemExit(main())
