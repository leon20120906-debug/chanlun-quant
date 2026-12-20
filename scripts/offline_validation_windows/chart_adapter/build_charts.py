"""Build an offline L0–L4 viewer from Windows acceptance receipts."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from geometry import LEVELS, UNIT_FIELDS, require, verified_geometry
from viewer import render

SCHEMA = "v66_windows_verified_geometry_v1"
HISTORICAL_SCHEMA = "v66_perf9_historical_geometry_preview_v1"
FROZEN_POLICY = "b22595831054b597511836ad6271bc584cc0c4556650d067c11db32ffefb1636"
FROZEN_VERIFIER = "ecd45d16de688297b65cd32dc4bdff12ae2437629c1efc6b8b7721472430275b"
EVIDENCE = (
    "parent_exit.json", "verification_process.json", "independent_verification.json",
    "run/run_manifest.json", "run/summary.json", "run/contract_validation.json",
    "run/source_integrity.json", "run/events.jsonl", "run/windows_gc_receipt.json",
    "run/outcome.json.gz",
)
STATUS_LABELS = {
    "not_started": "待验收",
    "starting": "准备计算",
    "running": "运行回执待完成",
    "calculation_completed": "计算完成，待检查",
    "internal_passed": "内置检查通过，待独立核验",
    "internal_failed": "内置检查失败",
    "independent_failed": "独立核验失败",
    "failed": "运行失败",
    "cancelled": "已取消",
    "timed_out": "运行超时",
    "blocked": "运行受阻",
    "preflight_passed": "仅通过离线预检",
    "evidence_invalid": "结果或证据核对失败",
    "other_profile": "本配置待验收",
    "independent_passed": "保存结果独立核验通过",
}


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(data.encode("utf-8")).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_new(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".next")
    with temporary.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    try:
        temporary.rename(path)
    finally:
        temporary.unlink(missing_ok=True)


def actual_count(value, expected):
    return type(value) is int and value == expected


def nonnegative(value, *, positive=False):
    return type(value) in (int, float) and math.isfinite(value) and (value > 0 if positive else value >= 0)


def load_context(args):
    profile = read_json(args.profile)
    source = read_json(args.source_manifest)
    dataset = read_json(args.dataset_manifest)
    profile_sha = file_sha(args.profile)
    source_manifest_sha = file_sha(args.source_manifest)
    dataset_sha = file_sha(args.dataset_manifest)
    require(profile["schema_version"] == "v66_windows_offline_profile_v1", "Expected a Windows offline profile")
    require(args.expected_profile_sha256.removeprefix("sha256:") == profile_sha, "Windows profile SHA differs")
    require(profile["source_manifest_sha256"] == source_manifest_sha
            and profile["source_revision"] == source["source_revision"] and source["source_files"],
            "Frozen source manifest differs from Windows profile")
    require(profile["dataset_manifest_sha256"] == dataset_sha, "Dataset manifest differs from Windows profile")
    tools = args.handoff / "comparison_tools"
    require(profile["comparison_tool_manifest_sha256"] == file_sha(tools / "tool_manifest.json")
            and file_sha(tools / "verify_full_output.py") == FROZEN_VERIFIER,
            "Saved-output verifier identity differs from the reviewed tool")
    require(len(dataset["symbols"]) == 18
            and len({entry["stub"] for entry in dataset["symbols"]}) == 18
            and len({(entry["symbol"], entry["base_level"]) for entry in dataset["symbols"]}) == 18,
            "Expected the 18 distinct frozen dataset members")
    return profile, profile_sha, source, dataset


def read_attempt(state_path):
    try:
        state = read_json(state_path)
        require(isinstance(state, dict) and isinstance(state.get("status"), str), "Malformed attempt state")
        return state
    except (OSError, ValueError):
        return {"status": "evidence_invalid"}


def validate_market(path, identity, entry, file_record):
    require(file_sha(path) == identity["input_file_sha256"] and path.stat().st_size == file_record["bytes"],
            "Current canonical source file differs from dataset manifest")
    rows = read_json(path)["segments"]
    require(digest(rows) == identity["input_segments_sha256"]
            and [row["idx"] for row in rows] == list(range(1, len(rows) + 1))
            and all(type(row["is_sure"]) is bool for row in rows)
            and len(rows) == entry["sources"]["count"]
            and sum(row["is_sure"] for row in rows) == entry["sources"]["confirmed"],
            "Canonical source rows differ from the bound complete input")
    return rows


def check_verification(verifier, attempt, evidence, path, identity, entry, counts):
    require(verifier["schema_version"] == "saved_full_source_invariants_v2"
            and verifier["passed"] is True and verifier["status"] == "passed"
            and verifier["failed_check_count"] == 0 and verifier["errors"] == [],
            "Independent saved verification did not pass")
    executed = verifier["executed_levels"]
    require(1 <= len(executed) <= 4 and tuple(executed) == LEVELS[:len(executed)],
            "Verifier execution levels are invalid")
    # The frozen CLI runs 75 checks with four executing levels. It omits ten
    # checks per naturally absent executing level after legal recursive exhaustion.
    checks = verifier["checks"]
    check_names = {check["check"] for check in checks}
    require(verifier["check_count"] == len(checks) == len(check_names) == 35 + 10 * len(executed)
            and "run.input_file_sha256" in check_names and all(check["passed"] is True for check in checks),
            "Incomplete independent CLI checks")
    require(verifier["input_sha256"] == identity["input_segments_sha256"]
            and actual_count(verifier["input_count"], entry["sources"]["count"])
            and actual_count(verifier["confirmed_count"], entry["sources"]["confirmed"])
            and verifier["formal_level_counts"] == counts,
            "Independent verification counts/input differ from the associated run")
    expected = {
        "outcome": (attempt / "run/outcome.json.gz", evidence["run/outcome.json.gz"]),
        "run_manifest": (attempt / "run/run_manifest.json", evidence["run/run_manifest.json"]),
        "contract": (attempt / "run/contract_validation.json", evidence["run/contract_validation.json"]),
        "source": (path, identity["input_file_sha256"]),
    }
    require(set(verifier["files"]) == expected.keys() and all(
        Path(verifier["files"][key]["path"]).resolve() == file.resolve()
        and verifier["files"][key]["sha256"] == sha
        for key, (file, sha) in expected.items()
    ), "Independent verification is unbound from the displayed saved result")


def checked_counts(summary):
    counts = summary["formal_level_counts"]
    require(set(counts) == set(LEVELS) and all(type(n) is int and n >= 0 for n in counts.values()),
            "Expected real formal counts for L0 to L4")
    return {level: counts[level] for level in LEVELS}


def read_comparison(root, stub, evidence, identity):
    if root is None:
        return {"status": "comparison_pending"}
    path = root / stub / "equivalence.json"
    if not path.is_file():
        return {"status": "comparison_pending"}
    comparison = read_json(path)
    after = comparison["after"]
    require(comparison["schema_version"] == "full_saved_outcome_equivalence_v1"
            and comparison["policy_sha256"] == FROZEN_POLICY
            and comparison["same_market_input_sha256"] == identity["input_file_sha256"]
            and comparison["same_market_segments_sha256"] == identity["input_segments_sha256"]
            and after["source_revision"] == identity["source_revision"]
            and after["outcome_sha256"] == evidence["run/outcome.json.gz"]
            and after["run_manifest_sha256"] == evidence["run/run_manifest.json"],
            "Strict comparison belongs to a different result or policy")
    passed = (comparison["passed"] is True and comparison["different_field_count"] == 0
              and comparison["complete_business_summary_equal"] is True
              and comparison["raw_diagnostic_readonly_invariants_passed"] is True
              and comparison["independent_input_and_frozen_source_bindings_passed"] is True)
    return {"status": "strict_business_equal" if passed else "strict_comparison_failed",
            "receiptSha256": file_sha(path)}


def read_geometry(outcome_path, rows, verifier):
    # Decode one saved outcome at a time, as the frozen independent CLI does.
    with gzip.open(outcome_path, "rt", encoding="utf-8-sig") as stream:
        outcome = json.load(stream)
    bundle = outcome["bundle"]
    require(digest(bundle) == verifier["bundle_revision"], "Decoded bundle differs from its independent receipt")
    entries = {entry["level"]: entry["payload"] for entry in outcome["report"]["levels"]}
    require(list(entries) == verifier["executed_levels"], "Saved classifier levels differ from independent receipt")
    by_level = {}
    for level in LEVELS:
        published = bundle["levels"][level]
        native = entries.get(level, {})
        by_level[level] = {
            "formal_segments": published["segments"],
            "watch_segments": bundle["watch_segments_by_level"].get(level, []),
            "published_watch_segments": published.get("watch_segments") or [],
            "native_input_segments": native.get("segments") or [],
            "native_final_units": [
                {field: unit.get(field) for field in UNIT_FIELDS}
                for unit in native.get("final_units") or []
            ],
            "classified_at_this_level": level in entries,
        }
    return verified_geometry(by_level, rows, verifier)


def validate_attempt(attempt, state, path, file_record, entry, identity, profile, frozen, args):
    evidence = state["evidence_sha256"]
    require(set(EVIDENCE) <= set(evidence), "Windows attempt completion evidence is incomplete")
    require(all(file_sha(attempt / relative) == evidence[relative] for relative in EVIDENCE),
            "Windows attempt evidence changed after independent verification")
    run = attempt / "run"
    require(not (run / "failure.json").exists(), "Run has a failure receipt")
    receipt = read_json(attempt / "parent_exit.json")
    manifest = read_json(run / "run_manifest.json")
    summary = read_json(run / "summary.json")
    contract = read_json(run / "contract_validation.json")
    integrity = read_json(run / "source_integrity.json")
    gc = read_json(run / "windows_gc_receipt.json")
    verified = read_json(attempt / "independent_verification.json")
    process = read_json(attempt / "verification_process.json")
    common = ("symbol", "base_level", "source_revision", "input_file_sha256", "input_segments_sha256")
    require(all(receipt[key] == manifest[key] == identity[key] for key in common),
            "Child run and parent exit identity differs from exact attempt")
    require(manifest["source_hashes"] == frozen["source_files"]
            and manifest["source_manifest_binding"]["sha256"] == identity["source_manifest_sha256"]
            and manifest["dataset_binding"]["sha256"] == identity["dataset_manifest_sha256"]
            and manifest["force_full"] is True and manifest["cold_isolated_run"] is True
            and manifest["previous_state"] is None and manifest["scope"] == "off",
            "Run does not bind the frozen source and complete isolated input")
    runtime = manifest["runtime_profile_binding"]
    require(runtime["profile_sha256"] == receipt["profile_sha256"] == gc["profile_sha256"] == identity["profile_sha256"]
            and runtime["profile_id"] == profile["profile_id"] and runtime["source_revision"] == identity["source_revision"]
            and gc["manifest_sha256"] == evidence["run/run_manifest.json"]
            and gc["passed"] is True and gc["entry_restored"] is True and gc["manifest_unchanged"] is True,
            "Windows process profile or GC receipt differs from the requested run")
    require(receipt["schema_version"] == "v66_windows_offline_parent_exit_v1"
            and actual_count(receipt["exit_code"], 0) and receipt["cancel_requested"] is False
            and receipt["pid"] == manifest["pid"] == state["child"]["pid"]
            and receipt["creation_filetime"] == state["child"]["creation_filetime"]
            and receipt["exit_filetime"] >= receipt["creation_filetime"],
            "Parent process receipt did not record the exact completed child")
    wall, cpu, peak = (receipt[key] for key in ("wall_seconds", "cpu_seconds", "peak_working_set_bytes"))
    require(nonnegative(wall, positive=True) and nonnegative(cpu, positive=True)
            and nonnegative(receipt["user_cpu_seconds"]) and nonnegative(receipt["kernel_cpu_seconds"])
            and math.isclose(cpu, receipt["user_cpu_seconds"] + receipt["kernel_cpu_seconds"], rel_tol=1e-12)
            and type(peak) is int and peak > 0 and bool(receipt["method"]),
            "Windows parent wall/CPU/peak-working-set evidence is incomplete")
    checks = ("all_production_files_unchanged", "input_file_unchanged", "input_rows_unchanged")
    require(summary["passed"] is True and summary["source_revision"] == identity["source_revision"]
            and contract["passed"] is True and contract["bundle_revision"] == verified["bundle_revision"]
            and all(integrity[key] is True for key in checks) and actual_count(process["exit_code"], 0),
            "Windows internal or independent run did not pass")
    counts = checked_counts(summary)
    require(state["formal_level_counts"] == counts and state["check_count"] == verified["check_count"]
            and nonnegative(summary["build_seconds"], positive=True)
            and summary["build_seconds"] <= summary["total_seconds"] <= wall,
            "Windows process timing or counts differ from completion records")
    check_verification(verified, attempt, evidence, path, identity, entry, counts)
    rows = validate_market(path, identity, entry, file_record)
    try:
        comparison = read_comparison(args.comparisons_root, entry["stub"], evidence, identity)
    except (OSError, ValueError, KeyError, TypeError) as error:
        comparison = {"status": "comparison_unbound", "reason": str(error)}
    data = {
        "schema_version": SCHEMA, "symbol": identity["symbol"],
        "key": identity["input_file_sha256"], "run": profile["profile_id"],
        "currentRun": {
            "phase": profile["profile_id"], "coreBuildSeconds": summary["build_seconds"],
            "totalSeconds": summary["total_seconds"], "processWallSeconds": wall,
            "processCpuSeconds": cpu, "processPeakWorkingSetBytes": peak,
            "processMeasurementMethod": receipt["method"], "formalLevelCounts": counts,
            "acceptanceCategory": "independent_passed",
        },
        "provenance": {
            "sourceRevision": identity["source_revision"], "bundleRevision": verified["bundle_revision"],
            "inputFileSha256": identity["input_file_sha256"], "inputRowsSha256": identity["input_segments_sha256"],
            "outcomeSha256": evidence["run/outcome.json.gz"], "attempt": str(attempt),
            "runtimeProfile": {"profileId": profile["profile_id"], "profileSha256": identity["profile_sha256"]},
            "independentAccepted": True, "savedVerifierChecks": verified["check_count"],
            "savedVerifierSha256": evidence["independent_verification.json"], "comparison": comparison,
            "evidenceSha256": {name: evidence[name] for name in EVIDENCE},
        },
        **read_geometry(run / "outcome.json.gz", rows, verified),
    }
    data["datasetRevision"] = digest(data)
    return data


def collect(args):
    profile, profile_sha, frozen, dataset = load_context(args)
    data, rows = [], []
    for entry in dataset["symbols"]:
        stub = entry["stub"]
        require(stub == Path(stub).name and stub not in (".", ".."), "Invalid manifest symbol directory")
        member = entry["files"]["recursive_sources"]
        path = (args.dataset_manifest.parent / member["path"]).resolve()
        require(path.is_relative_to(args.dataset_manifest.parent), "Source member escapes the dataset root")
        file_record = dataset["files"][member["path"]]
        identity = {
            "symbol": entry["symbol"], "base_level": entry["base_level"], "input_count": entry["sources"]["count"],
            "input_file_sha256": file_record["sha256"].removeprefix("sha256:"),
            "input_segments_sha256": member["segments_canonical_sha256"],
            "source_revision": frozen["source_revision"], "source_manifest_sha256": profile["source_manifest_sha256"],
            "dataset_manifest_sha256": profile["dataset_manifest_sha256"], "profile_sha256": profile_sha,
            "profile_id": profile["profile_id"], "mode": "full",
        }
        state_paths = sorted((args.runs_root / stub).glob("*/attempt_state.json"), reverse=True)
        attempts = []
        invalid_state = False
        for state_path in state_paths:
            state = read_attempt(state_path)
            invalid_state |= state["status"] == "evidence_invalid"
            if all(state.get(key) == value for key, value in identity.items()):
                attempts.append((state_path.parent, state))
        if attempts:
            latest_status = attempts[0][1]["status"]
        elif invalid_state:
            latest_status = "evidence_invalid"
        elif state_paths:
            latest_status = "other_profile"
        else:
            latest_status = "not_started"
        row = {
            "symbol": entry["symbol"], "baseLevel": entry["base_level"], "stub": stub,
            "sourceCount": entry["sources"]["count"], "confirmedCount": entry["sources"]["confirmed"],
            "status": latest_status, "attemptStatuses": [
                {"attempt": attempt.name, "status": state["status"]} for attempt, state in attempts
            ],
        }
        accepted = next(((attempt, state) for attempt, state in attempts if state["status"] == "independent_passed"), None)
        if accepted is not None:
            attempt, state = accepted
            try:
                chart_data = validate_attempt(attempt, state, path, file_record, entry, identity, profile, frozen, args)
            except (OSError, ValueError, TypeError, KeyError, MemoryError) as error:
                row.update(status="evidence_invalid", reason=str(error), attempt=str(attempt))
            else:
                data.append(chart_data)
                row.update(status="independent_passed", attempt=str(attempt),
                           currentRun=chart_data["currentRun"], geometryQA=chart_data["geometryQA"],
                           comparison=chart_data["provenance"]["comparison"],
                           datasetRevision=chart_data["datasetRevision"])
        row["label"] = STATUS_LABELS.get(row["status"], "待验收")
        rows.append(row)
    report = {"mode": "windows_offline_acceptance", "profileId": profile["profile_id"],
              "profileSha256": profile_sha, "sourceRevision": frozen["source_revision"],
              "acceptedCount": len(data), "expectedCount": len(rows), "symbols": rows}
    return data, report


def historical_preview(handoff):
    path = handoff / "visualization/pilot_data/ready/hktech_perf9.json"
    expected_sha = "4be25aa263645623fc460fa8f43914f5c22b9e1bfbd35803ca54ca45be0d3f01"
    require(file_sha(path) == expected_sha, "Frozen historical geometry differs from the handoff")
    data = read_json(path)
    recorded = data.pop("datasetRevision")
    require(recorded == digest(data) and data["geometryQA"]["passed"] is True
            and data["completeFiveLevels"] is True and data["provenance"]["currentFullAccepted"] is True,
            "Historical five-level geometry failed its recorded digest or gate")
    data.update(schema_version=HISTORICAL_SCHEMA, run="historical_perf9",
                currentRun={**data["currentRun"], "phase": "historical_perf9", "acceptanceCategory": "historical_preview"})
    data["provenance"]["historicalGeometrySha256"] = expected_sha
    data["provenance"]["runtimeProfile"] = {"profileId": "历史 P9 · 默认 GC", "profileSha256": None}
    data["datasetRevision"] = digest(data)
    report = {"mode": "historical_preview", "sourceRevision": data["provenance"]["sourceRevision"],
              "historicalGeometrySha256": expected_sha, "acceptedCount": 0, "expectedCount": 0, "symbols": []}
    return [data], report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handoff", type=Path, required=True)
    parser.add_argument("--historical-preview", action="store_true")
    parser.add_argument("--runs-root", type=Path)
    parser.add_argument("--dataset-manifest", type=Path)
    parser.add_argument("--source-manifest", type=Path)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--expected-profile-sha256")
    parser.add_argument("--comparisons-root", type=Path)
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    require(args.output.resolve() != args.report.resolve(), "HTML and report need distinct paths")
    require(not args.output.exists() and not args.report.exists(), "Use fresh HTML and report output paths")
    if args.historical_preview:
        require(not any((args.runs_root, args.dataset_manifest, args.source_manifest, args.profile,
                         args.expected_profile_sha256, args.comparisons_root, args.require_all)),
                "Historical preview uses only the immutable handoff geometry")
        datasets, report = historical_preview(args.handoff)
    else:
        require(all((args.runs_root, args.dataset_manifest, args.source_manifest, args.profile, args.expected_profile_sha256)),
                "Windows mode requires a run root, dataset and source manifests, and explicit profile SHA")
        args.dataset_manifest = args.dataset_manifest.resolve()
        datasets, report = collect(args)
    report["generatedUtc"] = datetime.now(timezone.utc).isoformat()
    report["browserVisualQa"] = "pending"
    if args.require_all and report["acceptedCount"] != report["expectedCount"]:
        write_new(args.report, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        raise SystemExit("18 个品种全部通过独立核验后才生成全批结果浏览器。")
    text, static_qa = render(args.handoff, datasets, report)
    write_new(args.output, text)
    report.update(staticQa=static_qa, html=str(args.output.resolve()), htmlSha256=file_sha(args.output))
    write_new(args.report, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    counts = Counter(row["status"] for row in report["symbols"])
    print(json.dumps({"mode": report["mode"], "datasetCount": len(datasets), "statuses": counts,
                      "output": report["html"], "sha256": report["htmlSha256"]}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"Chart build failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
