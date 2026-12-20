"""Run complete V66 Windows offline attempts and verify the saved outputs."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import msvcrt
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))

from win_runtime import (file_sha, process_is_live, process_metrics, process_times,
                         read_json, utc, validate_profile, write_json)


ROOT = Path(__file__).resolve().parent
PYTHON_FLAGS = ["-P", "-s", "-B", "-u", "-X", "utf8"]
TERMINAL_FILES = (
    "outcome.json.gz", "run_manifest.json", "summary.json", "contract_validation.json",
    "source_integrity.json", "events.jsonl", "windows_gc_receipt.json",
)


@contextmanager
def queue_lock(path):
    with path.open("a+b") as stream:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError(f"Another supervisor holds {path}") from exc
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def emit(event):
    print(json.dumps(event, ensure_ascii=False, allow_nan=False), flush=True)


def child_environment(temp_directory):
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("PYTHON", "CHAN_"))}
    env.update(PYTHONHASHSEED="0", PYTHONIOENCODING="utf-8",
               TEMP=str(temp_directory), TMP=str(temp_directory), TMPDIR=str(temp_directory))
    return env


def bind_tools(tools, profile):
    manifest = tools / "tool_manifest.json"
    if file_sha(manifest) != profile["comparison_tool_manifest_sha256"]:
        raise ValueError("Comparison tool manifest differs from the Windows profile")
    for name, expected in read_json(manifest)["files"].items():
        if file_sha(tools / name) != expected:
            raise ValueError(f"Comparison tool bytes changed: {name}")


def validate_symbol_member(entry, dataset, dataset_manifest):
    source_member = entry["files"]["recursive_sources"]
    path = (dataset_manifest.parent / source_member["path"]).resolve()
    if not path.is_relative_to(dataset_manifest.parent):
        raise ValueError(f"Dataset member escapes its root: {path}")
    expected = dataset["files"][source_member["path"]]
    if path.stat().st_size != expected["bytes"] or file_sha(path) != expected["sha256"].removeprefix("sha256:"):
        raise ValueError(f"Source file differs from dataset manifest: {path}")
    return path, expected["sha256"].removeprefix("sha256:"), source_member["segments_canonical_sha256"]


def update(attempt, state, status, **details):
    value = {**state, "status": status, "updated_utc": utc(), **details}
    write_json(attempt / "attempt_state.json", value)
    emit({"symbol": value["symbol"], "attempt": str(attempt), "status": status, **details})
    return value


def valid_saved_state(attempt, state, preflight):
    if state["status"] != ("preflight_passed" if preflight else "independent_passed"):
        return False
    if not state.get("evidence_sha256"):
        return False
    required = {"parent_exit.json", "run/run_manifest.json"}
    if preflight:
        required.add("run/preflight.json")
    else:
        required.update({"independent_verification.json", *(f"run/{name}" for name in TERMINAL_FILES)})
    return required <= state["evidence_sha256"].keys() and all(
        (attempt / rel).is_file() and file_sha(attempt / rel) == expected
        for rel, expected in state["evidence_sha256"].items()
    )


def select_attempt(attempts, state, args):
    for attempt in sorted(attempts.iterdir(), reverse=True):
        if not attempt.is_dir():
            continue
        path = attempt / "attempt_state.json"
        if not path.is_file():
            continue
        prior = read_json(path)
        child = prior.get("child")
        if child and not (attempt / "parent_exit.json").is_file() \
                and process_is_live(child["pid"], child["creation_filetime"]):
            raise RuntimeError(f"An earlier child is still live for {prior['symbol']}: {attempt}")
        same_binding = all(prior.get(key) == value for key, value in state.items())
        if not same_binding:
            continue
        if valid_saved_state(attempt, prior, args.preflight_only) and not args.fresh:
            return "skip", attempt, prior
        exit_path = attempt / "parent_exit.json"
        if prior["status"] in ("starting", "running", "calculation_completed", "internal_passed") \
                and exit_path.is_file() and read_json(exit_path).get("exit_code") == 0 and not args.fresh:
            return "finalize", attempt, prior
        if not args.retry_failed and not args.fresh:
            return "inspect", attempt, prior
        break
    attempt_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8]
    attempt = attempts / attempt_id
    attempt.mkdir()
    return "launch", attempt, state


def launch(attempt, state, command, env, args):
    state = update(attempt, state, "starting", command=command, cwd=str(args.source_root),
                   interpreter=sys.version, platform=platform.platform())
    with (attempt / "engine.log").open("wb") as log:
        started_utc = utc()
        timer = time.perf_counter()
        child = subprocess.Popen(command, cwd=args.source_root, env=env, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        # Popen retains a Windows process handle through wait. Filetime identifies
        # this process across PID reuse even after a supervisor is restarted.
        handle = int(child._handle)
        state = update(attempt, state, "running",
                       child={"pid": child.pid, "creation_filetime": process_times(handle)[0]},
                       started_utc=started_utc)
        cancelled = False
        try:
            exit_code = child.wait()
        except KeyboardInterrupt:
            cancelled = True
            run = attempt / "run"
            if not run.is_dir():
                # Do not create the directory before the runner validates it is empty.
                while child.poll() is None and not run.is_dir():
                    time.sleep(0.1)
            if child.poll() is None:
                (run / "STOP_REQUESTED").touch()
            exit_code = child.wait()
        wall_seconds = time.perf_counter() - timer
        exited_utc = utc()
        metrics = process_metrics(handle)
    receipt = {
        "schema_version": "v66_windows_offline_parent_exit_v1",
        "symbol": state["symbol"], "base_level": state["base_level"],
        "source_revision": state["source_revision"], "profile_sha256": state["profile_sha256"],
        "input_file_sha256": state["input_file_sha256"], "input_segments_sha256": state["input_segments_sha256"],
        "pid": child.pid, "started_utc": started_utc, "exited_utc": exited_utc,
        "exit_code": exit_code, "wall_seconds": wall_seconds, "cancel_requested": cancelled,
        "timing_scope": "Parent perf_counter immediately before Popen through child.wait return",
        **metrics,
    }
    write_json(attempt / "parent_exit.json", receipt)
    return state


def model_pinned(run, state):
    model = read_json(run / "run_manifest.json")
    return all(model.get(key) == state[key] for key in (
        "symbol", "base_level", "source_revision", "input_file_sha256", "input_segments_sha256"
    )) and model["runtime_profile_binding"]["profile_sha256"] == state["profile_sha256"]


def finalize(attempt, state, input_path, env, args):
    receipt = read_json(attempt / "parent_exit.json")
    run = attempt / "run"
    if receipt["exit_code"] != 0:
        update(attempt, state, "cancelled" if receipt["cancel_requested"] else "failed",
               wall_seconds=receipt["wall_seconds"], exit_code=receipt["exit_code"])
        return False
    if not model_pinned(run, state):
        raise ValueError("Run manifest does not match the exact launch binding")
    if args.preflight_only:
        evidence = {"run/run_manifest.json", "run/preflight.json", "parent_exit.json"}
        preflight = read_json(run / "preflight.json")
        if preflight["passed"] is not True or preflight["engine_executed"] is not False:
            raise ValueError("Preflight outcome violated its execution boundary")
        update(attempt, state, "preflight_passed", wall_seconds=receipt["wall_seconds"],
               evidence_sha256={rel: file_sha(attempt / rel) for rel in sorted(evidence)})
        return True
    summary = read_json(run / "summary.json")
    state = update(attempt, state, "calculation_completed", wall_seconds=receipt["wall_seconds"],
                   build_seconds=summary["build_seconds"], total_seconds=summary["total_seconds"],
                   formal_level_counts=summary["formal_level_counts"])
    integrity = read_json(run / "source_integrity.json")
    contract = read_json(run / "contract_validation.json")
    gc_receipt = read_json(run / "windows_gc_receipt.json")
    if summary["passed"] is not True or contract["passed"] is not True or gc_receipt["passed"] is not True \
            or gc_receipt["manifest_sha256"] != file_sha(run / "run_manifest.json") \
            or not all(integrity.get(key) is True for key in
                       ("all_production_files_unchanged", "input_file_unchanged", "input_rows_unchanged")) \
            or (run / "failure.json").exists():
        update(attempt, state, "internal_failed")
        return False
    state = update(attempt, state, "internal_passed")
    verification = attempt / "independent_verification.json"
    verify = [sys.executable, *PYTHON_FLAGS, str(args.tools / "verify_full_output.py"),
              "--outcome", str(run / "outcome.json.gz"), "--contract", str(run / "contract_validation.json"),
              "--source", str(input_path), "--run-manifest", str(run / "run_manifest.json"), "--out", str(verification)]
    started = time.perf_counter()
    with (attempt / "independent_verification.log").open("ab") as log:
        process = subprocess.run(verify, cwd=args.tools, env=env, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    verify_seconds = time.perf_counter() - started
    write_json(attempt / "verification_process.json", {
        "command": verify, "exit_code": process.returncode, "wall_seconds": verify_seconds, "exited_utc": utc(),
    })
    report = read_json(verification) if verification.is_file() else {}
    if process.returncode != 0 or report.get("passed") is not True:
        update(attempt, state, "independent_failed", verification_seconds=verify_seconds)
        return False
    paths = ["parent_exit.json", "verification_process.json", "independent_verification.json",
             *(f"run/{name}" for name in TERMINAL_FILES)]
    update(attempt, state, "independent_passed", verification_seconds=verify_seconds,
           check_count=report["check_count"],
           evidence_sha256={rel: file_sha(attempt / rel) for rel in paths})
    return True


def run_symbol(entry, dataset, profile, env, args):
    input_path, input_sha, segments_sha = validate_symbol_member(entry, dataset, args.dataset_manifest)
    stub = entry["stub"]
    if Path(stub).name != stub or stub in (".", ".."):
        raise ValueError(f"Invalid dataset stub: {stub}")
    state = {
        "symbol": entry["symbol"], "base_level": entry["base_level"], "input_count": entry["sources"]["count"],
        "input_file_sha256": input_sha, "input_segments_sha256": segments_sha,
        "source_revision": profile["source_revision"], "profile_id": profile["profile_id"],
        "profile_sha256": profile["profile_sha256"], "source_manifest_sha256": profile["source_manifest_sha256"],
        "dataset_manifest_sha256": profile["dataset_manifest_sha256"], "input_file": str(input_path),
        "mode": "preflight" if args.preflight_only else "full",
    }
    attempts = args.output / stub
    attempts.mkdir(exist_ok=True)
    action, attempt, state = select_attempt(attempts, state, args)
    if action == "skip":
        emit({"symbol": state["symbol"], "status": "verified_existing", "attempt": str(attempt)})
        return True
    if action == "inspect":
        emit({"symbol": state["symbol"], "status": "previous_attempt_retained",
              "previous_status": state["status"], "attempt": str(attempt)})
        return False
    if action == "launch":
        command = [sys.executable, *PYTHON_FLAGS, str(ROOT / "windows_run_symbol_full.py"),
                   "--source-root", str(args.source_root), "--input", str(input_path),
                   "--output", str(attempt / "run"), "--symbol", entry["symbol"], "--base-level", entry["base_level"],
                   "--expected-source-revision", profile["source_revision"], "--input-sha256", input_sha,
                   "--source-manifest", str(args.source_manifest), "--dataset-manifest", str(args.dataset_manifest),
                   "--runtime-profile", str(args.profile), "--runtime-profile-sha256", profile["profile_sha256"],
                   "--job-id", attempt.name]
        if args.preflight_only:
            command.append("--preflight-only")
        state = launch(attempt, state, command, env, args)
    return finalize(attempt, state, input_path, env, args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source-root", "source-manifest", "dataset-manifest", "tools", "profile", "output"):
        parser.add_argument("--" + name, required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--profile-sha256", required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--symbol", action="append", help="Run exact manifest symbol; repeat to choose run order")
    selection.add_argument("--all", action="store_true", help="Run all complete manifest members")
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--fresh", action="store_true", help="Measure a fresh attempt even after success")
    parser.add_argument("--retry-failed", action="store_true", help="Keep old evidence and retry an incomplete attempt")
    args = parser.parse_args()
    profile = validate_profile(args.profile, args.profile_sha256, args.source_root,
                               args.source_manifest, args.dataset_manifest)
    bind_tools(args.tools, profile)
    dataset = read_json(args.dataset_manifest)
    by_symbol = {entry["symbol"]: entry for entry in dataset["symbols"]}
    if len(by_symbol) != len(dataset["symbols"]):
        raise ValueError("Dataset symbol names must be unique")
    symbols = args.symbol or list(by_symbol)
    if len(set(symbols)) != len(symbols) or any(symbol not in by_symbol for symbol in symbols):
        parser.error("Supply distinct, exact symbol names from the manifest")
    args.output.mkdir(parents=True, exist_ok=True)
    temp_directory = args.output / "_tmp"
    temp_directory.mkdir(exist_ok=True)
    env = child_environment(temp_directory)
    failed = []
    with queue_lock(args.output / "queue.lock"):
        for symbol in symbols:
            if not run_symbol(by_symbol[symbol], dataset, profile, env, args):
                failed.append(symbol)
    emit({"completed_or_verified": len(symbols) - len(failed), "failed_or_pending": failed})
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
