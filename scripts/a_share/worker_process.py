"""Shared hidden Windows worker launch, independent of any scanner or sender."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Sequence

CREATE_FLAGS = 0x09000000  # CREATE_NO_WINDOW | CREATE_BREAKAWAY_FROM_JOB


def _b64(value: str) -> str:
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def _launch_via_wmi(argv: Sequence[str], *, cwd: Path) -> dict[str, int]:
    """Ask the external WMI provider to create exactly one process."""

    if os.name != "nt":
        raise RuntimeError("durable A-share launcher requires Windows")
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("PowerShell is unavailable for WMI process creation")
    command_line = subprocess.list2cmdline([str(item) for item in argv])
    script = f"""
$ErrorActionPreference='Stop'
$command=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{_b64(command_line)}'))
$cwd=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{_b64(str(cwd))}'))
$startup=New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{{ShowWindow=[uint16]0;CreateFlags=[uint32]{CREATE_FLAGS}}}
$created=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{CommandLine=$command;CurrentDirectory=$cwd;ProcessStartupInformation=$startup}}
[ordered]@{{return_value=[int]$created.ReturnValue;process_id=[int]$created.ProcessId}} | ConvertTo-Json -Compress
""".strip()
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    completed = subprocess.run(
        [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        cwd=str(cwd), capture_output=True, text=False, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0:
        raise RuntimeError(f"WMI creation PowerShell exit {completed.returncode}")
    stdout = completed.stdout.decode("utf-8-sig", errors="replace")
    lines = [line for line in stdout.splitlines() if line.strip().startswith("{")]
    if not lines:
        raise RuntimeError("WMI creation returned no JSON result")
    result = json.loads(lines[-1])
    return_value = int(result.get("return_value", -1))
    process_id = int(result.get("process_id", 0))
    if return_value != 0 or process_id <= 0:
        raise RuntimeError(f"WMI creation returned code {return_value}")
    return {"return_value": return_value, "process_id": process_id}
