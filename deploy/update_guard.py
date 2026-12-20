"""Fail-closed Windows activity guard for the portable updater."""
from __future__ import annotations

import base64
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any


_SCHEMA = "chan9.update-activity.v1"
_POWERSHELL = r'''
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$root = [IO.Path]::GetFullPath([Environment]::GetEnvironmentVariable('CHAN9_UPDATE_ROOT')).TrimEnd('\')
$selfProcessId = [int][Environment]::GetEnvironmentVariable('CHAN9_UPDATE_PID')
$processHits = 0
$taskHits = 0
$uncertain = 0

function Test-UnderRoot([string]$PathText) {
    if ([string]::IsNullOrWhiteSpace($PathText)) { return $false }
    try { $full = [IO.Path]::GetFullPath($PathText).TrimEnd('\') } catch { return $false }
    return ($full.Equals($root, [StringComparison]::OrdinalIgnoreCase) -or
        $full.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase))
}

function Test-ContainsRoot([string]$Text) {
    if ([string]::IsNullOrWhiteSpace($Text)) { return $false }
    $at = $Text.IndexOf($root, [StringComparison]::OrdinalIgnoreCase)
    while ($at -ge 0) {
        $after = $at + $root.Length
        if ($after -eq $Text.Length -or '\/"'' ;'.Contains([string]$Text[$after])) { return $true }
        $at = $Text.IndexOf($root, $after, [StringComparison]::OrdinalIgnoreCase)
    }
    return $false
}

$activityNames = @(
    'run_mt5_sync', 'start_mt5_runtime.ps1', 'run_mt5_periodic_sync.py',
    'run_mt5_minute_monitor.py', 'run_a_share_l0.cmd', 'ashare_job.py',
    'current_intraday.py', 'current_daily.py'
)
$nativeNames = @('python.exe', 'pythonw.exe', 'seg_runner.exe', 'cache_filter.exe')
$shellNames = @('powershell.exe', 'pwsh.exe', 'cmd.exe')

$processes = @(Get-CimInstance Win32_Process -ErrorAction Stop)
foreach ($process in $processes) {
    $processId = [int]$process.ProcessId
    if ($processId -eq $selfProcessId -or $processId -eq $PID) { continue }
    $name = ([string]$process.Name).ToLowerInvariant()
    $executable = [string]$process.ExecutablePath
    $command = [string]$process.CommandLine
    if ($nativeNames -contains $name) {
        if ((Test-UnderRoot $executable) -or (Test-ContainsRoot $command)) { $processHits++ }
        continue
    }
    if (($shellNames -contains $name) -and (Test-ContainsRoot $command)) {
        foreach ($token in $activityNames) {
            if ($command.IndexOf($token, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
                $processHits++
                break
            }
        }
    }
}

$now = Get-Date
$taskNames = @('Chan9-Ashare-Intraday', 'Chan9-Ashare-Daily')
$registered = @(Get-ScheduledTask -ErrorAction Stop)
foreach ($taskName in $taskNames) {
    $tasks = @($registered | Where-Object { $_.TaskName -eq $taskName })
    foreach ($task in $tasks) {
        $description = [string]$task.Description
        $mentionsRoot = Test-ContainsRoot $description
        $owned = $description.StartsWith('Chan9 A-share portable task; owner=chan9-ashare-portable-v1;', [StringComparison]::Ordinal)
        $owned = $owned -and $mentionsRoot -and ([string]$task.TaskPath -eq '\')
        $actions = @($task.Actions)
        if ($actions.Count -ne 1) {
            if ($mentionsRoot) { $uncertain++ }
            continue
        }
        $action = $actions[0]
        $actionMentions = (Test-UnderRoot ([string]$action.Execute)) -or
            (Test-UnderRoot ([string]$action.WorkingDirectory)) -or
            (Test-ContainsRoot ([string]$action.Arguments))
        if (-not $owned) {
            if ($mentionsRoot -or $actionMentions) { $uncertain++ }
            continue
        }
        if (-not $actionMentions) {
            $uncertain++
            continue
        }
        if ([string]$task.State -eq 'Running') {
            $taskHits++
            continue
        }
        if ([string]$task.State -eq 'Disabled') { continue }
        try {
            $info = Get-ScheduledTaskInfo -TaskName $task.TaskName -TaskPath $task.TaskPath -ErrorAction Stop
            $next = [DateTime]$info.NextRunTime
            if ($next -gt $now -and $next -le $now.AddMinutes(30)) {
                $taskHits++
                continue
            }
            if ($now.DayOfWeek -notin @('Saturday', 'Sunday')) {
                $scheduled = if ($taskName -eq 'Chan9-Ashare-Intraday') { '09:20' } else { '16:00' }
                $today = [DateTime]::Today.Add([TimeSpan]::ParseExact(
                    $scheduled, 'hh\:mm', [Globalization.CultureInfo]::InvariantCulture))
                if ($now -ge $today.AddMinutes(-30) -and $now -le $today.AddMinutes(10)) {
                    $taskHits++
                }
            }
        } catch {
            $uncertain++
        }
    }
}

[ordered]@{
    schema = 'chan9.update-activity.v1'
    process_count = $processHits
    task_count = $taskHits
    uncertain_count = $uncertain
} | ConvertTo-Json -Compress
'''


def _inspect(root: Path) -> dict[str, Any]:
    if os.name != "nt":
        raise RuntimeError("仅支持在 64 位 Windows 便携版中执行更新检查。")
    shell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not shell:
        raise RuntimeError("找不到 Windows PowerShell，无法可靠检查运行状态。")
    encoded = base64.b64encode(_POWERSHELL.encode("utf-16le")).decode("ascii")
    environment = dict(os.environ)
    environment["CHAN9_UPDATE_ROOT"] = str(root)
    environment["CHAN9_UPDATE_PID"] = str(os.getpid())
    try:
        completed = subprocess.run(
            [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            encoding="utf-8-sig",
            errors="replace",
            timeout=30,
            check=False,
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("无法可靠检查本目录的运行状态，请稍后重试。") from exc
    if completed.returncode != 0:
        raise RuntimeError("Windows 运行状态检查失败，请稍后重试。")
    lines = [line for line in completed.stdout.splitlines() if line.strip().startswith("{")]
    if len(lines) != 1:
        raise RuntimeError("Windows 运行状态检查结果不完整，请稍后重试。")
    try:
        result = json.loads(lines[0])
        if (
            not isinstance(result, dict)
            or result.get("schema") != _SCHEMA
            or any(type(result.get(key)) is not int for key in
                   ("process_count", "task_count", "uncertain_count"))
            or any(result[key] < 0 for key in
                   ("process_count", "task_count", "uncertain_count"))
        ):
            raise ValueError
        return result
    except (json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("Windows 运行状态检查结果无效，请稍后重试。") from exc


def assert_idle(root: Path) -> None:
    """Raise unless updating this exact portable root is currently safe."""
    source = Path(root)
    try:
        source_stat = source.lstat()
        resolved = source.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError("找不到需要更新的项目目录。") from exc
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if (not resolved.is_dir() or source.is_symlink()
            or getattr(source_stat, "st_file_attributes", 0) & reparse):
        raise RuntimeError("项目目录不是可更新的本地普通目录。")
    result = _inspect(resolved)
    if result["uncertain_count"]:
        raise RuntimeError("无法确认本目录的进程或自动任务状态，更新已停止。")
    if result["process_count"]:
        raise RuntimeError("本目录仍有程序正在运行，请等待任务结束后再更新。")
    if result["task_count"]:
        raise RuntimeError("本目录的自动任务正在运行或即将触发，请稍后再更新。")


__all__ = ["assert_idle"]
