"""Run the frozen Windows MT5 preflight under a read-only guard."""

from __future__ import annotations

import argparse
import builtins
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys


def file_sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run_guarded(source_root: Path, rust_bin: Path) -> None:
    real_import = builtins.__import__

    def guard_mt5(name, *args, **kwargs):
        if name.split(".")[0] == "MetaTrader5":
            raise RuntimeError("Terminal client import would exceed static preflight")
        return real_import(name, *args, **kwargs)

    blocked_events = {
        "socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system",
        "os.startfile", "os.startfile/2", "os.exec", "os.rename", "os.remove", "os.mkdir",
    }
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def guard_side_effects(event, args):
        if event in blocked_events or (event == "open" and args[2] & write_flags):
            raise RuntimeError(f"Side effect blocked during static preflight: {event}")

    sys.addaudithook(guard_side_effects)
    builtins.__import__ = guard_mt5
    script = source_root / "rust_core/scripts/verify_mt5_runtime.py"
    config = source_root / "rust_core/config/mt5_sync.18.json"
    sys.argv = [str(script), "--config", str(config), "--rust-bin", str(rust_bin)]
    runpy.run_path(str(script), run_name="__main__")


def run_powershell_parser(script: Path) -> dict:
    command = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$tokens = $null
$errors = $null
$null = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:V66_STATIC_PREFLIGHT_SCRIPT, [ref]$tokens, [ref]$errors)
[pscustomobject]@{error_count=$errors.Count; errors=@($errors | ForEach-Object Message)} |
    ConvertTo-Json -Compress
"""
    result = subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
        env={**os.environ, "V66_STATIC_PREFLIGHT_SCRIPT": str(script)},
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(result.stdout)


def guarded_receipt(root: Path, rust_bin: Path) -> dict:
    env = os.environ.copy()
    env.pop("CHAN_MT5_CYCLE_DELIVERY_SRC", None)
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()),
         "--guarded", str(root), str(rust_bin)],
        capture_output=True,
        encoding="utf-8",
        env=env,
    )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Frozen preflight did not return JSON: {proc.stderr}") from error
    return {"exit_code": proc.returncode, "report": report}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--rust-bin", type=Path, required=True)
    parser.add_argument("--expected-revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.source_root.resolve(strict=True)
    output = args.output.resolve()
    if output.exists() or output.is_relative_to(root):
        parser.error("The receipt must be a new file outside the source tree")

    launcher_script = root / "rust_core/scripts/start_mt5_runtime.ps1"
    paths = (
        "run_mt5_sync_18_once.cmd", "run_mt5_sync_18_half_hourly.cmd",
        "rust_core/scripts/start_mt5_runtime.ps1", "rust_core/scripts/verify_mt5_runtime.py",
        "rust_core/config/mt5_sync.18.json",
    )
    default_bin = root / "rust_core/target/release/seg_runner.exe"
    host_bin = args.rust_bin.resolve(strict=True)
    parser_report = run_powershell_parser(launcher_script)
    default = guarded_receipt(root, default_bin)
    host = guarded_receipt(root, host_bin)
    for result in (default, host):
        report = result["report"]
        if (report["algorithm_revision"] != args.expected_revision
                or report["symbol_count"] != 18
                or Path(report["delivery_source"]).resolve() != root / "delivery/src"):
            raise RuntimeError("Launcher's configuration or selected rule has a different identity")

    passed = parser_report["error_count"] == 0 and host["exit_code"] == 0 and host["report"]["passed"] is True
    evidence = {
        "schema_version": "v66_windows_mt5_static_preflight_v1",
        "passed_with_existing_binary_paths": passed,
        "source_root": str(root),
        "source_revision": args.expected_revision,
        "python_executable": sys.executable,
        "tool_sha256": file_sha(Path(__file__)),
        "entry_files_sha256": {name: file_sha(root / name) for name in paths},
        "powershell_parse": parser_report,
        "frozen_default_paths": default,
        "existing_binary_paths": host,
        "file_presence_observations": {
            str(path): {"present": path.is_file(), "sha256": file_sha(path) if path.is_file() else None}
            for path in (host_bin, host_bin.with_name("cache_filter.exe"))
        },
        "scope": "PowerShell parsing and filesystem/package availability checks. Python preflight was guarded against terminal imports, network, child processes and file writes. Binary code and production launchers were not executed.",
    }
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(evidence, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps({"passed": passed, "receipt": str(output)}))
    return 0 if passed else 2


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--guarded":
        run_guarded(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit(main())
