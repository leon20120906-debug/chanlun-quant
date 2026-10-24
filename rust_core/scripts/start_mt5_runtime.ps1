param(
    [Parameter(Mandatory=$true)][string]$RepoRoot,
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [ValidateSet('periodic','once')][string]$RunMode = 'periodic'
)
$ErrorActionPreference = 'Stop'
$launchHeld = $false
$schedulerHeld = $false
$launchMutex = $null
$schedulerMutex = $null
$child = $null
$readyPath = $null
$cycleResultPath = $null

function Has-PathToken([string]$command, [string]$path) {
    return $command -match ('(?i)(?:^|[\s"''])' + [regex]::Escape($path) + '(?=$|[\s"''])')
}

function Get-RestSeconds([string]$configPath) {
    $override = [string]$env:MT5_REST_BETWEEN_CYCLES_SECONDS
    if (-not [string]::IsNullOrWhiteSpace($override)) {
        if ($override -notin @('900','1800')) {
            throw 'MT5_REST_BETWEEN_CYCLES_SECONDS must be 900 or 1800.'
        }
        return [int]$override
    }
    $cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $seconds = [int]$cfg.rest_between_cycles_seconds
    if ($seconds -le 0) { throw 'rest_between_cycles_seconds must be a positive integer.' }
    return $seconds
}

function Show-WaitCountdown([int]$Milliseconds, [string]$Reason) {
    $until = [DateTime]::UtcNow.AddMilliseconds($Milliseconds)
    $nextTime = $until.ToLocalTime().ToString('yyyy-MM-dd HH:mm:ss')
    $interactive = -not [Console]::IsOutputRedirected
    Write-Host "$Reason | 下轮开始：$nextTime"
    while ([DateTime]::UtcNow -lt $until) {
        $remaining = [Math]::Max(0, [Math]::Ceiling(($until - [DateTime]::UtcNow).TotalSeconds))
        if ($interactive) { Write-Host ("`r等待下一轮：还剩 {0,4} 秒    " -f $remaining) -NoNewline }
        $sleepMs = [Math]::Min(1000, [Math]::Max(1, ($until - [DateTime]::UtcNow).TotalMilliseconds))
        Start-Sleep -Milliseconds ([int]$sleepMs)
    }
    if ($interactive) { Write-Host "`r等待结束，正在检查并启动下一轮。       " }
}

function Test-DeterministicCycleFailure([string]$resultPath, [string]$token, [int]$runnerPid, [int]$cycleIndex) {
    if (-not (Test-Path -LiteralPath $resultPath)) { return $false }
    try {
        $result = Get-Content -LiteralPath $resultPath -Raw -Encoding UTF8 | ConvertFrom-Json
        return ($result.scheduler_launch_token -eq $token -and
            $result.runner_pid -eq $runnerPid -and
            $result.scheduler_cycle_index -eq $cycleIndex -and
            $result.cycle_failure_class -eq 'deterministic_contract')
    } catch { return $false }
}

try {
    $root = (Resolve-Path -LiteralPath $RepoRoot).Path.TrimEnd('\')
    $rustRoot = Join-Path $root 'rust_core'
    $scriptPath = Join-Path $rustRoot 'scripts\run_mt5_periodic_sync.py'
    $verifyPath = Join-Path $rustRoot 'scripts\verify_mt5_runtime.py'
    $configPath = Join-Path $rustRoot 'config\mt5_sync.18.json'
    $null = Get-RestSeconds $configPath
    $rustBinPath = Join-Path $rustRoot 'target\release\seg_runner.exe'
    $helperPaths = @(
        (Join-Path $rustRoot 'scripts\start_mt5_runtime.ps1'),
        (Join-Path $rustRoot 'scripts\start_v24_runtime.ps1')
    )
    $entryPaths = @(
        (Join-Path $root 'run_mt5_sync_18_half_hourly.cmd'),
        (Join-Path $root 'run_mt5_sync_18_once.cmd'),
        (Join-Path $root 'run_mt5_sync_v24_18_half_hourly.cmd'),
        (Join-Path $root 'run_mt5_sync_v24_18_once.cmd')
    )
    $configNames = @('mt5_sync.18.json', 'mt5_sync.v24_18.json')
    $logDir = Join-Path $root 'artifacts\mt5_sync\logs'
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null

    $digest = [System.Security.Cryptography.SHA256]::Create()
    try {
        $scope = ([BitConverter]::ToString(
            $digest.ComputeHash([Text.Encoding]::UTF8.GetBytes($root.ToLowerInvariant()))
        )).Replace('-','').Substring(0,20)
    } finally { $digest.Dispose() }

    $launchMutex = New-Object System.Threading.Mutex($false, "Global\ChanMt5Launch_$scope")
    try { $launchHeld = $launchMutex.WaitOne(30000) }
    catch [System.Threading.AbandonedMutexException] { $launchHeld = $true }
    if (-not $launchHeld) { throw 'The previous launch request still owns the launch lock after 30 seconds.' }

    $snapshot = @(Get-CimInstance Win32_Process)
    $self = $snapshot | Where-Object ProcessId -eq $PID | Select-Object -First 1
    if (-not $self) { throw 'Cannot read the coordinator process identity.' }
    $ancestors = @{}
    $cursor = $self
    while ($cursor -and -not $ancestors.ContainsKey([int]$cursor.ProcessId)) {
        $ancestors[[int]$cursor.ProcessId] = $true
        $parentId = [int]$cursor.ParentProcessId
        $cursor = $snapshot | Where-Object ProcessId -eq $parentId | Select-Object -First 1
    }

    $newer = @($snapshot | Where-Object {
        $_.Name -eq 'powershell.exe' -and $_.CommandLine -match '(?i)\s-File\s' -and
        $_.CreationDate -gt $self.CreationDate -and
        ((Has-PathToken $_.CommandLine $helperPaths[0]) -or
         (Has-PathToken $_.CommandLine $helperPaths[1]))
    })
    if ($newer.Count -gt 0) { Write-Host 'A newer launch request exists; this request yields.'; exit 11 }

    $targets = @{}
    foreach ($proc in $snapshot) {
        $id = [int]$proc.ProcessId
        if ($ancestors.ContainsKey($id)) { continue }
        $isEntry = $proc.Name -eq 'cmd.exe' -and $proc.CommandLine -match '(?i)\s/[ck]\s' -and (
            (Has-PathToken $proc.CommandLine $entryPaths[0]) -or
            (Has-PathToken $proc.CommandLine $entryPaths[1]) -or
            (Has-PathToken $proc.CommandLine $entryPaths[2]) -or
            (Has-PathToken $proc.CommandLine $entryPaths[3])
        )
        $isRunner = $proc.Name -match '^python(w)?\.exe$' -and
            $proc.CommandLine -notmatch '(?i)\s-[cm]\s' -and
            (Has-PathToken $proc.CommandLine $scriptPath) -and
            (($proc.CommandLine -match [regex]::Escape($configNames[0])) -or
             ($proc.CommandLine -match [regex]::Escape($configNames[1])))
        $isHelper = $proc.Name -eq 'powershell.exe' -and $proc.CommandLine -match '(?i)\s-File\s' -and (
            (Has-PathToken $proc.CommandLine $helperPaths[0]) -or
            (Has-PathToken $proc.CommandLine $helperPaths[1])
        )
        if (($isEntry -or $isRunner -or $isHelper) -and $proc.CreationDate -lt $self.CreationDate) {
            $targets[$id] = $proc.CreationDate
        }
    }

    $allowedNames = @('cmd.exe','powershell.exe','python.exe','pythonw.exe','seg_runner.exe','cache_filter.exe')
    $stopped = @{}
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    do {
        $snapshot = @(Get-CimInstance Win32_Process)
        do {
            $added = $false
            foreach ($proc in $snapshot) {
                $id = [int]$proc.ProcessId
                if (-not $ancestors.ContainsKey($id) -and -not $targets.ContainsKey($id) -and
                    $targets.ContainsKey([int]$proc.ParentProcessId) -and
                    $allowedNames -contains $proc.Name.ToLowerInvariant()) {
                    $parentId = [int]$proc.ParentProcessId
                    $currentParent = $snapshot | Where-Object ProcessId -eq $parentId | Select-Object -First 1
                    if (-not $currentParent -or $currentParent.CreationDate -ne $targets[$parentId]) { continue }
                    if ($proc.CreationDate -lt $targets[$parentId]) { continue }
                    $targets[$id] = $proc.CreationDate
                    $added = $true
                }
            }
        } while ($added)
        $remaining = @($snapshot | Where-Object {
            $targets.ContainsKey([int]$_.ProcessId) -and
            $targets[[int]$_.ProcessId] -eq $_.CreationDate
        })
        foreach ($proc in $remaining) {
            $id = [int]$proc.ProcessId
            $live = Get-CimInstance Win32_Process -Filter "ProcessId = $id"
            if ($live -and $live.CreationDate -eq $targets[$id]) {
                Write-Host "Stopping older MT5 sync process $id / $($live.Name)"
                Stop-Process -Id $id -Force -ErrorAction Stop
                $stopped[$id] = $true
            }
        }
        if ($remaining.Count -gt 0) { Start-Sleep -Milliseconds 150 }
    } while ($remaining.Count -gt 0 -and [DateTime]::UtcNow -lt $deadline)
    if ($remaining.Count -gt 0) { throw 'An older instance did not exit within 15 seconds.' }

    $foreignRuntime = $null
    try { $foreignRuntime = [System.Threading.Mutex]::OpenExisting('Global\ChanPyVer7Mt5Runtime') }
    catch [System.Threading.WaitHandleCannotBeOpenedException] { }
    if ($foreignRuntime) {
        $foreignRuntime.Dispose()
        throw 'Another process still owns the MT5 runtime lock.'
    }

    $schedulerMutex = New-Object System.Threading.Mutex($false, "Global\ChanMt5Scheduler_$scope")
    try { $schedulerHeld = $schedulerMutex.WaitOne(15000) }
    catch [System.Threading.AbandonedMutexException] { $schedulerHeld = $true }
    if (-not $schedulerHeld) { throw 'The older scheduler did not release its lock within 15 seconds.' }

    $cycle = 1
    $firstReady = $false
    while ($true) {
        # Fresh processes reload production delivery/src every cycle.
        $preflightOutput = @(& $PythonExe -u $verifyPath --config $configPath --rust-bin $rustBinPath)
        $preflightExit = $LASTEXITCODE
        if ($env:MT5_SYNC_LOG_FILE) {
            try { $preflightOutput | Add-Content -LiteralPath $env:MT5_SYNC_LOG_FILE -Encoding UTF8 }
            catch { Write-Host "预检日志写入失败，将继续按实际预检结果运行。" }
        }
        if ($preflightExit -ne 0) { throw "Cycle $cycle preflight failed with exit code $preflightExit." }
        try {
            $preflight = ($preflightOutput -join [Environment]::NewLine) | ConvertFrom-Json
        } catch {
            throw "Cycle $cycle preflight did not return valid JSON: $($_.Exception.Message)"
        }
        if (-not $preflight.passed -or -not $preflight.algorithm_revision -or -not $preflight.rule_version) {
            throw "Cycle $cycle preflight did not return the production rule identity."
        }

        $info = New-Object System.Diagnostics.ProcessStartInfo
        $info.FileName = $PythonExe
        $info.WorkingDirectory = $rustRoot
        $info.UseShellExecute = $false
        $info.Arguments = '-u "' + $scriptPath + '" --config config/mt5_sync.18.json --higher-level-engine sidepath --run-once'
        $launchToken = [Guid]::NewGuid().ToString('N')
        $readyPath = Join-Path $logDir (".ready_$launchToken.json")
        $cycleResultPath = Join-Path $logDir (".cycle_$launchToken.json")
        $info.EnvironmentVariables['MT5_SYNC_READY_FILE'] = $readyPath
        $info.EnvironmentVariables['MT5_SYNC_LAUNCH_TOKEN'] = $launchToken
        $info.EnvironmentVariables['MT5_SYNC_CYCLE_RESULT_FILE'] = $cycleResultPath
        $info.EnvironmentVariables['MT5_SYNC_SCHEDULER_CYCLE'] = [string]$cycle
        $info.EnvironmentVariables['CHAN_EXPECTED_ALGORITHM_REVISION'] = [string]$preflight.algorithm_revision
        $info.EnvironmentVariables['CHAN_EXPECTED_RULE_VERSION'] = [string]$preflight.rule_version
        if ($env:MT5_SYNC_LOG_FILE) {
            $info.EnvironmentVariables['MT5_SYNC_LOG_FILE'] = $env:MT5_SYNC_LOG_FILE
        }
        $child = [System.Diagnostics.Process]::Start($info)
        $ready = $false
        $startupDeadline = [DateTime]::UtcNow.AddSeconds(15)
        while ([DateTime]::UtcNow -lt $startupDeadline) {
            if (Test-Path -LiteralPath $readyPath) {
                $proof = Get-Content -LiteralPath $readyPath -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($proof.runner_pid -ne $child.Id -or $proof.launch_token -ne $launchToken) {
                    throw 'The new runner readiness proof does not match its process identity.'
                }
                $ready = $true
                break
            }
            if ($child.HasExited) { break }
            Start-Sleep -Milliseconds 100
        }
        if (-not $ready -and -not $child.HasExited) {
            $child.Kill()
            throw 'The new runner did not acquire the runtime lock within 15 seconds.'
        }
        if (-not $ready) { throw "The new runner exited early with code $($child.ExitCode)." }
        Remove-Item -LiteralPath $readyPath -Force -ErrorAction SilentlyContinue
        $readyPath = $null
        # The child owns the visible panel; avoid concurrent console output here.
        try {
            @{
                started_at=(Get-Date).ToString('o'); runner_pid=$child.Id; coordinator_pid=$PID
                cycle=$cycle; stopped_process_ids=@($stopped.Keys); log=$env:MT5_SYNC_LOG_FILE
                config=$configPath; refresh_mode='fresh_preflight_and_run_once_per_cycle'
                rule_version=[string]$preflight.rule_version
                algorithm_revision=[string]$preflight.algorithm_revision
            } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $logDir 'active_runtime.json') -Encoding UTF8
        } catch { Write-Host "Could not persist runtime status; runner remains active: $($_.Exception.Message)" }

        if (-not $firstReady) {
            $firstReady = $true
            $launchMutex.ReleaseMutex()
            $launchHeld = $false
        }
        $child.WaitForExit()
        $exitCode = $child.ExitCode
        $runnerPid = $child.Id
        $child.Dispose()
        $child = $null
        if ($RunMode -eq 'once') { exit $exitCode }

        $contractFailed = Test-DeterministicCycleFailure $cycleResultPath $launchToken $runnerPid $cycle
        Remove-Item -LiteralPath $cycleResultPath -Force -ErrorAction SilentlyContinue
        $cycleResultPath = $null
        if ($exitCode -ne 0 -and $contractFailed) {
            Write-Host "第 $cycle 轮出现确定性校验失败，已停止自动重试。请查看运行日志。"
            exit $exitCode
        }
        if ($exitCode -ne 0) {
            Write-Host "第 $cycle 轮未全部成功，退出码 $exitCode；将按原调度规则等待下一轮。"
        }
        $restSeconds = Get-RestSeconds $configPath
        if ($restSeconds -eq 60) {
            $utcNow = [DateTime]::UtcNow
            $waitMs = 60000 - ([int]$utcNow.Second * 1000 + [int]$utcNow.Millisecond) + 1000
            $nextTime = (Get-Date).AddMilliseconds($waitMs).ToString('yyyy-MM-dd HH:mm:ss')
            Show-WaitCountdown -Milliseconds $waitMs -Reason "本轮已结束，等待下一根1分钟K线收盘"
        } else {
            $nextTime = (Get-Date).AddSeconds($restSeconds).ToString('yyyy-MM-dd HH:mm:ss')
            Show-WaitCountdown -Milliseconds ($restSeconds * 1000) -Reason "本轮已结束，按配置间隔等待"
        }
        $cycle += 1
    }
} catch {
    Write-Host "运行启动或调度失败：$($_.Exception.Message)"
    exit 1
} finally {
    if ($cycleResultPath -and (Test-Path -LiteralPath $cycleResultPath)) {
        Remove-Item -LiteralPath $cycleResultPath -Force -ErrorAction SilentlyContinue
    }
    if ($readyPath -and (Test-Path -LiteralPath $readyPath)) {
        Remove-Item -LiteralPath $readyPath -Force -ErrorAction SilentlyContinue
    }
    if ($child) { $child.Dispose() }
    if ($schedulerHeld) { $schedulerMutex.ReleaseMutex() }
    if ($schedulerMutex) { $schedulerMutex.Dispose() }
    if ($launchHeld) { $launchMutex.ReleaseMutex() }
    if ($launchMutex) { $launchMutex.Dispose() }
}
