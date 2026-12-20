[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$TaskName = 'ChanPy_Ver7_CN_Daily_OfficialScan',
    [string]$Repository = '',
    [string]$Python = '',
    [string]$ProductionLocal = '',
    [string]$RunAsUser = 'SYSTEM',
    [string]$BackupTaskName = '',
    [switch]$Enable
)

$ErrorActionPreference = 'Stop'
if (-not $WhatIfPreference) {
    throw 'A股分析已停用，不再注册计划任务。'
}

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# WhatIf is intentionally usable by an operator without elevation.  A real
# run must reject before it creates the backup directory or exports a task;
# otherwise a failed preflight could leave files behind while still claiming
# that installation was never attempted.
if (-not $WhatIfPreference -and -not (Test-IsAdministrator)) {
    throw 'Administrator elevation is required for real Scheduled Task installation; rerun with -WhatIf for a read-only preview.'
}
if ($RunAsUser -ne 'SYSTEM') {
    throw 'RunAsUser is fixed to SYSTEM for the unattended production scanner.'
}

if (-not $Repository) {
    $Repository = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
}
$Repository = (Get-Item -LiteralPath $Repository -ErrorAction Stop).FullName
$script = Join-Path $Repository 'scripts\a_share\run_daily_supervised.py'
if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "Entrypoint not found: $script" }
$localConfig = if ($ProductionLocal) { $ProductionLocal } else { Join-Path $Repository 'rust_core\config\a_share_production.local.json' }
if (-not (Test-Path -LiteralPath $localConfig -PathType Leaf)) { throw "Production local config not found: $localConfig" }
if (-not $Python) {
    $pythonCommand = Get-Command python.exe -ErrorAction Stop
    $Python = $pythonCommand.Source
}
if (-not [IO.Path]::IsPathRooted($Python) -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Python must be an existing absolute executable path (PATH lookup is not persisted): $Python"
}
$Python = (Get-Item -LiteralPath $Python).FullName
$script = (Get-Item -LiteralPath $script).FullName
$localConfig = (Get-Item -LiteralPath $localConfig).FullName
$ledgerCheck = @'
import json
import sys
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
config_path = Path(sys.argv[2]).resolve()
config = json.loads(config_path.read_text(encoding="utf-8"))
ledger = config.get("historical_ledger")
if not isinstance(ledger, dict):
    raise SystemExit("historical_ledger block is required")
if ledger.get("enabled") is not True:
    raise SystemExit("historical_ledger.enabled must be true before -Enable")
raw_path = str(ledger.get("path") or "").strip()
if not raw_path:
    raise SystemExit("historical_ledger.path is required")
db_path = Path(raw_path)
if not db_path.is_absolute():
    db_path = (repo / db_path).resolve()
if db_path.parent == repo or not str(db_path).lower().endswith((".sqlite", ".sqlite3", ".db")):
    raise SystemExit(f"historical_ledger.path must be an explicit state database: {db_path}")
base = str(ledger.get("base_generation") or "").strip()
rules = str(ledger.get("rules_fingerprint") or "").strip()
if not base or not rules:
    raise SystemExit("historical_ledger.base_generation and rules_fingerprint are required")
sys.path.insert(0, str(repo / "scripts"))
from _paths import add_project_paths
add_project_paths()
from a_share_scanner.historical_ledger import HistoricalLedger, historical_rules_fingerprint
if not db_path.is_file():
    raise SystemExit(f"historical ledger database does not exist: {db_path}")
ledger_obj = HistoricalLedger(db_path)
metadata = ledger_obj.metadata()
if metadata.get("bootstrap_complete") != "true":
    raise SystemExit("historical ledger bootstrap_complete is not true")
seed = str(metadata.get("bootstrap_seed_generation") or "").strip()
if seed and seed != base and metadata.get("generation") != base:
    raise SystemExit("historical ledger bootstrap seed does not match config")
if not seed:
    raise SystemExit("historical ledger bootstrap_seed_generation is missing")
if metadata.get("rules_fingerprint") != rules:
    raise SystemExit("historical ledger rules_fingerprint does not match config")
if not metadata.get("rule_epoch_semantic_digest"):
    raise SystemExit("historical ledger rule epoch semantic digest is missing")
if rules != historical_rules_fingerprint():
    raise SystemExit("historical ledger rules_fingerprint is not the real code fingerprint")
if not ledger_obj.integrity_check().get("ok"):
    raise SystemExit("historical ledger integrity_check failed")
print(json.dumps({"ok": True, "path": str(db_path), "base_generation": base, "rules_fingerprint": rules}, ensure_ascii=False))
'@
$ledgerCheckOutput = $ledgerCheck | & $Python - $Repository $localConfig
if ($LASTEXITCODE -ne 0) {
    throw "Historical ledger production preflight failed: $ledgerCheckOutput"
}
Write-Output ("Historical ledger preflight: " + $ledgerCheckOutput)
$runtimeDir = Join-Path $Repository 'var\a_share\runtime'
$backupDir = Join-Path $runtimeDir 'task_backups'
if ($WhatIfPreference) {
    # Avoid even creating the rollback directory in WhatIf mode.
} else {
    New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
}

# Export an explicitly requested predecessor task for rollback.  We never
# enable, disable, delete, or mutate any existing live task in this script.
if ($BackupTaskName) {
    if ($PSCmdlet.ShouldProcess($BackupTaskName, 'export predecessor task for rollback')) {
        $backupPath = Join-Path $backupDir (('{0}-{1}.xml' -f ($BackupTaskName -replace '[^A-Za-z0-9_.-]', '_'), (Get-Date -Format 'yyyyMMdd-HHmmss')))
        & schtasks.exe /Query /TN $BackupTaskName /XML | Out-File -LiteralPath $backupPath -Encoding utf8
        if ($LASTEXITCODE -ne 0) {
            Remove-Item -LiteralPath $backupPath -Force -ErrorAction SilentlyContinue
            throw "Backup task export failed; refusing to register replacement: $BackupTaskName"
        }
    }
}

$actionArguments = ('"{0}" --production-local "{1}" --timeout-seconds 14400' -f $script, $localConfig)
$description = 'V8 CN A-share official daily scan supervisor; the task name retains the Ver7 compatibility ID. Telegram is delivered by supervisor only. SYSTEM/service principal is required for unattended execution.'

# Construct the task as ScheduledTasks CIM objects.  Register-ScheduledTask
# -Force replaces the definition in one Task Scheduler operation; there is no
# unregister gap in which the old task disappears or a new task can run before
# its disabled gate is present.
$action = New-ScheduledTaskAction `
    -Execute $Python `
    -Argument $actionArguments `
    -WorkingDirectory $Repository `
    -ErrorAction Stop
$trigger = New-ScheduledTaskTrigger `
    -Weekly `
    -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday `
    -WeeksInterval 1 `
    -At ([datetime]::Parse('19:00:00')) `
    -ErrorAction Stop
$settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable `
    -WakeToRun `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4 -Minutes 10) `
    -RestartCount 2 `
    -RestartInterval (New-TimeSpan -Minutes 30) `
    -Disable `
    -ErrorAction Stop
$principal = New-ScheduledTaskPrincipal `
    -UserId SYSTEM `
    -LogonType ServiceAccount `
    -RunLevel Highest `
    -ErrorAction Stop
$registrationPerformed = $false
if ($PSCmdlet.ShouldProcess($TaskName, 'register/replace disabled V8 task definition (Ver7 task-name compatibility)')) {
    # -ErrorAction Stop is deliberate: a failed registration must terminate
    # immediately and must not fall through to readback or enablement.
    try {
        Register-ScheduledTask `
            -TaskName $TaskName `
            -TaskPath '\' `
            -Action $action `
            -Trigger $trigger `
            -Settings $settings `
            -Principal $principal `
            -Description $description `
            -Force `
            -ErrorAction Stop | Out-Null
    } catch {
        throw "Failed to register Scheduled Task '$TaskName': $($_.Exception.Message)"
    }
    $registrationPerformed = $true
} elseif (-not $WhatIfPreference) {
    throw 'Scheduled Task registration was declined; no readback or enablement was attempted.'
}

if (-not $WhatIfPreference) {
    if (-not $registrationPerformed) { throw 'Internal installer error: real run did not register a task.' }
    $registered = Get-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction Stop
    if ([string]$registered.TaskPath -ne '\') { throw 'Task read-back mismatch: task must be registered at the root task path' }

    # Read back the authoritative CIM objects rather than trusting the input
    # object or an XML rendering.  This validates the full action, trigger,
    # settings, disabled gate, and service principal that Task Scheduler kept.
    $registeredActions = @($registered.Actions)
    if ($registeredActions.Count -ne 1) { throw 'Task read-back mismatch: exactly one Exec action is required' }
    $registeredAction = $registeredActions[0]
    if ([string]$registeredAction.Execute -ne $Python -or [string]$registeredAction.Arguments -ne $actionArguments -or [string]$registeredAction.WorkingDirectory -ne $Repository) {
        throw 'Task read-back mismatch: action is not the requested absolute Python + production config'
    }

    $registeredTriggers = @($registered.Triggers)
    if ($registeredTriggers.Count -ne 1) { throw 'Task read-back mismatch: exactly one weekly trigger is required' }
    $registeredWeekly = $registeredTriggers[0]
    # MSFT_TaskWeeklyTrigger.DaysOfWeek is the CIM bitmask (Monday-Friday =
    # 2+4+8+16+32 = 62).  StartBoundary is UTC on Windows; convert it back to
    # local time before checking the requested 19:00 wall-clock schedule.
    $startBoundary = [DateTimeOffset]::Parse([string]$registeredWeekly.StartBoundary).ToLocalTime()
    if ([string]$registeredWeekly.CimClass.CimClassName -notmatch 'MSFT_TaskWeeklyTrigger' -or [int]$registeredWeekly.DaysOfWeek -ne 62 -or [int]$registeredWeekly.WeeksInterval -ne 1 -or $startBoundary.ToString('HH:mm:ss') -ne '19:00:00' -or $registeredWeekly.Enabled -ne $true) {
        throw 'Task read-back mismatch: exactly Mon-Fri 19:00 weekly trigger is not present'
    }

    $registeredSettings = $registered.Settings
    if ([string]$registeredSettings.MultipleInstances -ne 'IgnoreNew' -or $registeredSettings.StartWhenAvailable -ne $true -or $registeredSettings.WakeToRun -ne $true -or [string]$registeredSettings.ExecutionTimeLimit -ne 'PT4H10M' -or [int]$registeredSettings.RestartCount -ne 2 -or [string]$registeredSettings.RestartInterval -ne 'PT30M') {
        throw 'Task read-back mismatch: IgnoreNew/timeout/retry settings are not exact'
    }
    if ($registeredSettings.Enabled -ne $false) {
        throw 'Task must be registered disabled before explicit enable'
    }

    $registeredPrincipal = $registered.Principal
    if ([string]$registeredPrincipal.UserId -ne 'SYSTEM' -or [string]$registeredPrincipal.LogonType -ne 'ServiceAccount' -or [string]$registeredPrincipal.RunLevel -ne 'Highest') {
        throw 'Task read-back mismatch: unattended service principal is not SYSTEM'
    }

    if (-not $Enable) {
        if ($PSCmdlet.ShouldProcess($TaskName, 'disable task by default')) {
            Disable-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction Stop | Out-Null
        }
        $disabledReadback = Get-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction Stop
        if ($disabledReadback.Settings.Enabled -ne $false) { throw 'Task must remain disabled by default' }
        Write-Output "Registered disabled task: $TaskName"
    } else {
        if ($PSCmdlet.ShouldProcess($TaskName, 'enable task')) {
            Enable-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction Stop | Out-Null
        }
        $enabledReadback = Get-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction Stop
        if ($enabledReadback.Settings.Enabled -ne $true) { throw 'Task enable read-back mismatch' }
        Write-Output "Registered enabled task: $TaskName"
    }
} else {
    Write-Output "WhatIf: no scheduler registration/state change performed"
}
