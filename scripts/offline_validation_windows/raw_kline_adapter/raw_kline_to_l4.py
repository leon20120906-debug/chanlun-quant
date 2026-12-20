"""Regenerate the formal recursive input from saved M1 candles on Windows."""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import time
from zipfile import ZipFile


DEFAULT_RUNNER_DIR = Path(__file__).resolve().parent.parent / "windows_offline"
PYTHON_FLAGS = ("-P", "-s", "-B", "-u", "-X", "utf8")


def canonical_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def canonical_sha(value) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(value)).hexdigest()


def named_symbol(manifest, symbol: str):
    matches = [entry for entry in manifest["symbols"] if entry["symbol"] == symbol and entry["base_level"] == "1M"]
    if len(matches) != 1 or matches[0]["saved_snapshot_ready"] is not True:
        raise ValueError(f"Expected one complete saved M1 entry for {symbol!r}")
    return matches[0]


def relative_member(member: str) -> PurePosixPath:
    path = PurePosixPath(member)
    if path.is_absolute() or str(path) != member or ".." in path.parts or "\\" in member or ":" in member:
        raise ValueError(f"Unsafe manifest member path: {member!r}")
    return path


def check_file(path, binding, file_sha):
    actual = {"bytes": path.stat().st_size, "sha256": file_sha(path)}
    expected = {"bytes": binding["bytes"], "sha256": binding["sha256"].removeprefix("sha256:")}
    if actual != expected:
        raise ValueError(f"File size or digest differs from its manifest: {path}")
    return actual


def extract_member(archive, manifest, selected, role, target, file_sha):
    member = selected["files"][role]["path"]
    relative_member(member)
    if sum(entry.filename == member for entry in archive.infolist()) != 1:
        raise ValueError(f"Expected exactly one archived member for {role}")
    with archive.open(member) as source, target.open("xb") as output:
        shutil.copyfileobj(source, output, length=1024 * 1024)
    return {"archive_member": member, "path": str(target), **check_file(target, manifest["files"][member], file_sha)}


def run_process(command, cwd, env, log_path, process_metrics):
    with log_path.open("xb") as log:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW) as child:
            code = child.wait()
            wall = time.perf_counter() - start
            metrics = process_metrics(int(child._handle))
    return {"command": command, "exit_code": code, "wall_seconds": wall, **metrics}


def regenerate(merged_path, raw_rows, exported, selected, normalize, canonicalize, read_json):
    merged = read_json(merged_path)
    rows = merged["rows"]
    if (merged["symbol"], merged["base_level"], merged["kline_count"], len(rows)) != (
            selected["symbol"], "1M", selected["klines"]["count"], selected["klines"]["count"]):
        raise ValueError("Combined candle identity or row count differs")
    rebased = canonicalize(normalize(raw_rows), rows)
    if any(type(row.get("is_sure")) is not bool for row in rebased):
        raise ValueError("Confirmation flag must remain a JSON boolean")
    if [row["idx"] for row in rebased] != list(range(1, len(rebased) + 1)):
        raise ValueError("Regeneration did not preserve all roots in canonical order")
    offset = selected["sources"]["bar_coordinate_offset"]
    for raw, normalized in zip(raw_rows, rebased, strict=True):
        for index, stamp in (("begin_idx", "t1"), ("end_idx", "t2")):
            coordinate = normalized[index]
            if coordinate != raw[index] + offset or rows[coordinate]["time"] != normalized[stamp]:
                raise ValueError(f"Full candle coordinate did not bind root {normalized['idx']} {index}")
    if canonical_bytes(rebased) != canonical_bytes(exported):
        raise ValueError(f"Regenerated full typed source differs: {canonical_sha(rebased)}")
    return rebased


def fresh_symbol_directory(recursive_root: Path, stub: str) -> Path:
    if not stub or Path(stub).name != stub or stub in (".", "..") or ":" in stub:
        raise ValueError("Invalid dataset stub")
    directory = recursive_root / stub
    if directory.resolve() != directory or (directory.exists() and not directory.is_dir()):
        raise ValueError(f"Invalid recursion target for {stub}: {directory}")
    if directory.is_dir() and any(child.is_dir() for child in directory.iterdir()):
        raise FileExistsError(f"Recursion target already contains an attempt: {directory}")
    return directory


def recursive_interval(rust_process, supervisor_process, engine_exit):
    timestamps = (
        rust_process["creation_filetime"], rust_process["exit_filetime"],
        supervisor_process["creation_filetime"], engine_exit["creation_filetime"],
        engine_exit["exit_filetime"], supervisor_process["exit_filetime"],
    )
    if (not all(type(value) is int and value > 0 for value in timestamps)
            or tuple(sorted(timestamps)) != timestamps
            or timestamps[0] == timestamps[1] or timestamps[3] == timestamps[4]):
        raise ValueError("Rust and recursive engine lifetime do not belong to the same ordered run")
    return (timestamps[4] - timestamps[0]) / 10_000_000


def run(args, root, out):
    runner_dir = args.windows_runner_dir.resolve(strict=True)
    sys.path.insert(0, str(runner_dir))
    from win_runtime import file_sha, kernel, memory_counters, process_metrics, read_json, utc, write_json

    rust = args.rust_bin.resolve(strict=True)
    data_manifest = args.dataset_manifest.resolve(strict=True)
    expected_man = read_json(data_manifest)
    expected_symbol = named_symbol(expected_man, args.symbol)
    recursion = args.recursive_output.resolve() if args.recursive_output is not None else out / "recursive"
    stub = expected_symbol["stub"]
    if args.profile is not None:
        if recursion.is_relative_to(root):
            raise ValueError("Recursion output must be outside the source root")
        fresh_symbol_directory(recursion, stub)
    source_record = read_json(args.source_manifest)
    source_revision = source_record["source_revision"]
    source_rel = expected_symbol["files"]["recursive_sources"]["path"]
    frozen_source = data_manifest.parent / relative_member(source_rel)
    normalized_file_binding = check_file(frozen_source, expected_man["files"][source_rel], file_sha)
    frozen_bytes = frozen_source.read_bytes()
    exported = json.loads(frozen_bytes)["segments"]
    expected_sha = expected_symbol["files"]["recursive_sources"]["segments_canonical_sha256"]
    if canonical_sha(exported) != expected_sha:
        raise ValueError("Frozen recursive source digest differs")

    preparation_start = time.perf_counter()
    archive_path = args.archive.resolve(strict=True)
    archive_sha = file_sha(archive_path)
    if archive_sha != args.archive_sha256.removeprefix("sha256:"):
        raise ValueError("Combined-candles archive SHA-256 differs")
    csv_path = out / "analysis_klines.csv"
    merged_path = out / "combined_klines.json"
    old_raw_path = out / "saved_original_rust_source.json"
    with ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        selected = named_symbol(manifest, args.symbol)
        source_binding = selected["files"]["recursive_sources"]
        if (source_binding["path"] != source_rel or source_binding["segments_canonical_sha256"] != expected_sha
                or manifest["files"][source_rel] != normalized_file_binding
                or selected["sources"] != expected_symbol["sources"]):
            raise ValueError("Raw archive and frozen dataset select different recursive input")
        inputs = {
            role: extract_member(archive, manifest, selected, role, path, file_sha)
            for role, path in (("csv", csv_path), ("kline", merged_path), ("raw_sources", old_raw_path))
        }

    identity = manifest["code_identity"]
    rust_sha = file_sha(rust)
    if rust_sha != identity["entry_files_sha256"]["rust_core/target/release/seg_runner.exe"]:
        raise ValueError("Rust executable differs from raw archive provenance")
    stitching_rel = "rust_core/src/mt5_sync_support/stitching.py"
    stitching_path = root / stitching_rel
    stitching_sha = file_sha(stitching_path)
    if stitching_sha != identity["entry_files_sha256"][stitching_rel]:
        raise ValueError("Frozen source handoff formatter differs from raw archive provenance")
    sys.path[:0] = [str(root / "rust_core/src"), str(root / "delivery/src")]
    from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
    from chan_recursive_engine.pipeline.same_level_delivery import sidepath_rule_revision
    from mt5_sync_support import stitching

    if (Path(stitching.__file__).resolve() != stitching_path or RULE_VERSION != identity["rule_version"]
            or sidepath_rule_revision() != source_revision):
        raise ValueError("Unexpected handoff formatter or recursive rule import")

    rust_out = out / "rust.json"
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "CHAN_MT5_CYCLE_DELIVERY_SRC"):
        env.pop(key, None)
    env.update(PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    rust_command = [str(rust), "--freq", "1m", "--output", str(rust_out), "csv", "--file", str(csv_path)]
    write_json(out / "raw_run_manifest.json", {
        "schema_version": "v66_windows_raw_candles_manifest_v1", "created_utc": utc(), "symbol": args.symbol,
        "base_level": "1M", "source_root": str(root), "source_revision": source_revision,
        "source_manifest_sha256": file_sha(args.source_manifest), "dataset_manifest_sha256": file_sha(data_manifest),
        "adapter_sha256": file_sha(Path(__file__)), "windows_runtime_sha256": file_sha(runner_dir / "win_runtime.py"),
        "python_executable": sys.executable, "archive": str(archive_path), "archive_sha256": archive_sha,
        "rust_sha256": rust_sha, "stitching_sha256": stitching_sha, "raw_inputs": inputs,
        "expected_normalized_sha256": expected_sha, "expected_normalized_file": normalized_file_binding,
        "recursion_output_root": str(recursion) if args.profile is not None else None,
        "rust_command": rust_command, "intake_elapsed_seconds": time.perf_counter() - preparation_start,
    })

    measured_start = time.perf_counter()
    rust_process = run_process(rust_command, out, env, out / "rust.log", process_metrics)
    write_json(out / "rust_process.json", rust_process)
    if rust_process["exit_code"] != 0 or file_sha(rust) != rust_sha:
        raise RuntimeError("Rust L0 failed or its executable changed during use")

    normalization_start = time.perf_counter()
    native = read_json(rust_out)
    saved_native = read_json(old_raw_path)
    raw_rows = native["segments"]
    if (native["bar_count"] != selected["klines"]["analysis_csv"]["count"]
            or native["bar_count"] != saved_native["bar_count"]
            or native["segment_count"] != len(raw_rows)
            or len(raw_rows) != saved_native["segment_count"]
            or canonical_bytes(raw_rows) != canonical_bytes(saved_native["segments"])):
        raise ValueError(f"Rerun native source differs from saved ordered typed source: {canonical_sha(raw_rows)}")
    rebased = regenerate(merged_path, raw_rows, exported, selected, stitching.normalize_sidepath_root_l0_segments,
                         stitching.canonicalize_sidepath_root_l0_indices, read_json)
    isolated_dataset = out / "validation_inputs"
    generated = isolated_dataset / relative_member(source_rel)
    generated.parent.mkdir(parents=True)
    isolated_manifest = isolated_dataset / "manifest.json"
    shutil.copyfile(data_manifest, isolated_manifest)
    generated.write_bytes((json.dumps({"segments": rebased}, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
    check_file(generated, normalized_file_binding, file_sha)
    if generated.read_bytes() != frozen_bytes:
        raise ValueError("Regenerated recursive input does not match the frozen bytes")
    native_bars = native["bar_count"]
    input_count = len(raw_rows)
    write_json(out / "raw_to_l0_receipt.json", {
        "passed": True, "symbol": args.symbol, "native_bars": native_bars, "native_source_count": input_count,
        "combined_bars": selected["klines"]["count"], "raw_segments_sha256": canonical_sha(raw_rows),
        "canonical_sha256": canonical_sha(rebased), "normalized_file_sha256": normalized_file_binding["sha256"],
        "confirmed": sum(row["is_sure"] for row in rebased), "unconfirmed_indices": [row["idx"] for row in rebased if not row["is_sure"]],
        "actual_regenerated_input": str(generated), "dataset_manifest": str(isolated_manifest),
        "rust_process_receipt_sha256": file_sha(out / "rust_process.json"),
        "typed_native_matches_archive": True, "global_coordinate_matches_archive": True, "frozen_input_bytes_equal": True,
        "rust_wall_seconds": rust_process["wall_seconds"], "typed_confirmation_wall_seconds": time.perf_counter() - normalization_start,
        "raw_to_l0_wall_seconds": time.perf_counter() - measured_start,
    })
    if args.profile is None:
        return

    # The merged candles and their index map died with regenerate's frame.
    # Release the remaining Rust/JSON representations before the timed child.
    del native, saved_native, raw_rows, exported, rebased, frozen_bytes
    gc.collect()
    symbol_directory = fresh_symbol_directory(recursion, stub)
    memory = memory_counters(kernel.GetCurrentProcess())
    write_json(out / "recursive_launch.json", {
        "recursion_output_root": str(recursion), "target_symbol_directory": str(symbol_directory),
        "actual_regenerated_input": str(generated), "normalized_file_sha256": normalized_file_binding["sha256"],
        "rust_process_receipt_sha256": file_sha(out / "rust_process.json"),
        "raw_parent_current_working_set_bytes": memory.WorkingSetSize,
        "raw_parent_private_commit_bytes": memory.PrivateUsage,
    })
    command = [sys.executable, *PYTHON_FLAGS, str(runner_dir / "windows_supervisor.py"), "--source-root", str(root),
               "--source-manifest", str(args.source_manifest.resolve()), "--dataset-manifest", str(isolated_manifest),
               "--tools", str(args.tools.resolve()), "--profile", str(args.profile.resolve()),
               "--profile-sha256", args.profile_sha256, "--output", str(recursion), "--symbol", args.symbol, "--fresh"]
    supervisor = run_process(command, out, env, out / "supervisor.log", process_metrics)
    write_json(out / "supervisor_process.json", supervisor)
    attempts = [path for path in symbol_directory.iterdir() if path.is_dir()] if symbol_directory.is_dir() else []
    if len(attempts) != 1 or not (attempts[0] / "parent_exit.json").is_file():
        raise RuntimeError("Expected one recursive engine exit receipt")
    parent_exit_path = attempts[0] / "parent_exit.json"
    parent_exit = read_json(parent_exit_path)
    internal = read_json(parent_exit_path.parent / "run/summary.json")
    run_manifest_path = parent_exit_path.parent / "run/run_manifest.json"
    run_manifest = read_json(run_manifest_path)
    checked = read_json(parent_exit_path.parent / "independent_verification.json")
    passed = (supervisor["exit_code"] == parent_exit["exit_code"] == 0 and internal["passed"] is True
              and checked["passed"] is True and parent_exit["input_file_sha256"] == normalized_file_binding["sha256"]
              and parent_exit["input_segments_sha256"] == expected_sha and parent_exit["source_revision"] == source_revision
              and parent_exit["profile_sha256"] == args.profile_sha256.removeprefix("sha256:")
              and parent_exit["symbol"] == run_manifest["symbol"] == args.symbol
              and parent_exit["base_level"] == run_manifest["base_level"] == "1M"
              and parent_exit["pid"] == run_manifest["pid"]
              and Path(run_manifest["input_file"]).resolve() == generated
              and Path(run_manifest["dataset_binding"]["path"]).resolve() == isolated_manifest
              and checked["files"]["run_manifest"]["sha256"] == file_sha(run_manifest_path))
    interval = recursive_interval(rust_process, supervisor, parent_exit)
    write_json(out / "raw_to_l4_receipt.json", {
        "passed": passed, "symbol": args.symbol, "source_revision": source_revision,
        "native_bars": native_bars, "input_count": input_count, "formal_level_counts": internal["formal_level_counts"],
        "raw_to_l4_wall_seconds": interval, "recursion_output_root": str(recursion),
        "timing_scope": "Win32 Rust child creation to recursive engine child exit. Excludes archive extraction and post-exit saved-output checks.",
        "normalized_source_to_l4_parent_seconds": parent_exit["wall_seconds"], "core_seconds": internal["build_seconds"],
        "original_runner_total_seconds": internal["total_seconds"], "overall_including_verification_seconds": time.perf_counter() - measured_start,
        "recorded_utc": utc(), "parent_exit": str(parent_exit_path), "parent_exit_sha256": file_sha(parent_exit_path),
        "rust_creation_filetime": rust_process["creation_filetime"], "rust_exit_filetime": rust_process["exit_filetime"],
        "engine_creation_filetime": parent_exit["creation_filetime"], "engine_exit_filetime": parent_exit["exit_filetime"],
        "independent_verification_checks": checked.get("check_count"),
    })
    if not passed:
        raise RuntimeError("Independent recursive output verification did not pass")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "rust-bin", "source-root", "source-manifest", "dataset-manifest", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--archive-sha256", required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--windows-runner-dir", type=Path, default=DEFAULT_RUNNER_DIR)
    parser.add_argument("--tools", type=Path)
    parser.add_argument("--profile", type=Path, help="Required for full raw→L4; omission stops after exact normalized input proof")
    parser.add_argument("--profile-sha256")
    parser.add_argument("--recursive-output", type=Path, help="Optional runs root for the fresh recursive attempt")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("This version uses native Windows process resource accounting")
    profile_options = (args.profile, args.profile_sha256, args.tools)
    if any((*profile_options, args.recursive_output)) and not all(profile_options):
        parser.error("Full recursion requires --profile, --profile-sha256 and --tools together")
    root = args.source_root.resolve(strict=True)
    out = args.output.resolve()
    if out.is_relative_to(root):
        parser.error("Expected a fresh output directory outside the source tree")
    out.mkdir(parents=True)
    try:
        run(args, root, out)
    except BaseException as error:
        failure = out / "failure.json"
        temporary = failure.with_suffix(".json.next")
        temporary.write_text(json.dumps({"passed": False, "symbol": args.symbol, "exception": repr(error)}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(failure)
        raise
    print(out / ("raw_to_l4_receipt.json" if args.profile else "raw_to_l0_receipt.json"))


if __name__ == "__main__":
    main()
