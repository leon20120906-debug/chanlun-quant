"""Derive and fingerprint the native Windows adaptation of the frozen harness."""
from __future__ import annotations

import argparse
import difflib
from pathlib import Path
import platform
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from win_runtime import PROFILE_SCHEMA, ROOT, SCOPE, bind_harness, file_sha, read_json, write_json


def derive_runner(original):
    replacements = [
        ("import resource\n", ""),
        ("from gc7000_runtime_profile import PHASE, applied_profile, load_profile",
         "sys.path.insert(0, str(Path(__file__).resolve().parent))\n\n"
         "from win_runtime import applied_profile, bind_cpu, peak_rss_kib, validate_profile"),
        ("parser.add_argument('--source-manifest', type=Path)", "parser.add_argument('--source-manifest', type=Path, required=True)"),
        ("parser.add_argument('--dataset-manifest', type=Path)", "parser.add_argument('--dataset-manifest', type=Path, required=True)"),
        ("sys.excepthook = early_failure\n",
         "sys.excepthook = early_failure\n"
         "if sys.flags.hash_randomization or os.environ.get('PYTHONHASHSEED') != '0':\n"
         "    raise ValueError('Use the Windows supervisor with PYTHONHASHSEED=0')\n"
         "runtime_profile_binding = validate_profile(args.runtime_profile, args.runtime_profile_sha256, root,\n"
         "                                           args.source_manifest.resolve(), args.dataset_manifest.resolve())\n"
         "cpu_affinity = bind_cpu(runtime_profile_binding['cpu_index'])\n"),
        ("from performance_observers import PerformanceObservers",
         "offline_tools = root / 'scripts' / 'offline_validation'\n"
         "sys.path.insert(1, str(offline_tools))\n"
         "from performance_observers import PerformanceObservers"),
        ("runtime_profile_binding = load_profile(args.runtime_profile, args.runtime_profile_sha256, Path(__file__))\n", ""),
        ("GC7000 is restricted to the unchanged frozen P9 production source",
         "The authority revision differs from the bound Windows profile"),
        ("v66_multi_symbol_full_runner_gc7000_v1", "v66_multi_symbol_full_runner_windows_v1"),
        ("'runtime_phase': PHASE,", "'runtime_phase': runtime_profile_binding['profile_id'],"),
        ("sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None", "cpu_affinity"),
        ("(Path(__file__).parent / 'performance_observers.py').read_bytes()", "(offline_tools / 'performance_observers.py').read_bytes()"),
        ("resource.getrusage(resource.RUSAGE_SELF).ru_maxrss", "peak_rss_kib()"),
    ]
    adapted = original
    for needle, replacement in replacements:
        if needle not in adapted:
            raise ValueError(f"Derivation anchor is missing: {needle}")
        adapted = adapted.replace(needle, replacement)
    return '"""Native Windows V66 offline harness, derived from the frozen GC7000 runner."""\n' + adapted[adapted.index('"""', 3) + 4:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--source-manifest", type=Path, required=True)
    parser.add_argument("--dataset-manifest", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--profiles", type=Path, required=True)
    parser.add_argument("--revision-label", required=True)
    parser.add_argument("--cpu-index", type=int, required=True)
    args = parser.parse_args()
    if (sys.platform, platform.python_implementation(), platform.python_version()) != ("win32", "CPython", "3.12.14"):
        parser.error("Generate here with the measured Windows CPython 3.12.14")
    source_root = args.source_root.resolve()
    original_files = bind_harness(source_root)
    original_path = source_root / "scripts" / "offline_validation" / "gc7000_run_symbol_full.py"
    original = original_path.read_text(encoding="utf-8")
    adapted = derive_runner(original)
    runner = ROOT / "windows_run_symbol_full.py"
    if runner.exists() and runner.read_bytes() != adapted.encode("utf-8"):
        raise ValueError("Derived runner differs from an existing Windows harness")
    if not runner.exists():
        runner.write_bytes(adapted.encode("utf-8"))
    tool_manifest = args.tools / "tool_manifest.json"
    tools = read_json(tool_manifest)
    for name, expected in tools["files"].items():
        if file_sha(args.tools / name) != expected:
            raise ValueError(f"Comparison tool differs: {name}")
    exe = Path(sys.executable).resolve()
    manifest = read_json(args.source_manifest)
    base = {
        "schema_version": PROFILE_SCHEMA,
        "scope": SCOPE,
        "source_revision": manifest["source_revision"],
        "source_manifest_sha256": file_sha(args.source_manifest),
        "dataset_manifest_sha256": file_sha(args.dataset_manifest),
        "comparison_tool_manifest_sha256": file_sha(tool_manifest),
        "entry_thresholds": [700, 10, 10],
        "gc_enabled": True,
        "cpu_index": args.cpu_index,
        "interpreter": {
            "implementation": platform.python_implementation(),
            "version": platform.python_version(),
            "os": sys.platform,
            "machine": platform.machine(),
            "executable_sha256": file_sha(exe),
            "dll_sha256": file_sha(exe.with_name("python312.dll")),
        },
        "windows_files": {name: file_sha(ROOT / name) for name in
                          ("win_runtime.py", "windows_run_symbol_full.py", "windows_supervisor.py")},
        "frozen_linux_files": original_files,
    }
    args.profiles.mkdir(parents=True, exist_ok=True)
    patch = args.profiles / "windows_harness.patch"
    difference = "".join(difflib.unified_diff(
        original.splitlines(keepends=True), adapted.splitlines(keepends=True),
        fromfile="scripts/offline_validation/gc7000_run_symbol_full.py",
        tofile="scripts/offline_validation_windows/windows_run_symbol_full.py",
    ))
    patch.write_bytes(difference.encode("utf-8"))
    for threshold in (700, 7000):
        profile = {**base, "profile_id": f"{args.revision_label}-Windows-GC{threshold}-v1", "threshold0": threshold}
        path = args.profiles / f"gc{threshold}.json"
        if path.exists() and read_json(path) != profile:
            raise ValueError(f"Refusing to overwrite a different frozen Windows profile: {path}")
        if not path.exists():
            write_json(path, profile)
        print(f"{file_sha(path)} {path.resolve()}")


if __name__ == "__main__":
    main()
