param(
    [Parameter(Mandatory=$true)][string]$RepoRoot,
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [ValidateSet('periodic','once')][string]$RunMode = 'periodic'
)
$ErrorActionPreference = 'Stop'
$MARKET_FRONTIER_BLOCKED = 'market_frontier_blocked'
$launchHeld = $false
$schedulerHeld = $false
$launchMutex = $null
$schedulerMutex = $null
$child = $null
$feedLease = $null
$readyPath = $null
$cycleResultPath = $null
$cycleRuleSource = $null
$cycleRuleSourceInUse = $false
$minuteMonitor = $null
$minuteMonitorStopPath = $null
$minuteMonitorInfo = $null
$minuteMonitorRuleSource = $null
$minuteMonitorReadyPath = $null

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

function Get-LinkRecoveryDelay([int]$count, [int]$normalSeconds) {
    # Bound retries to one scheduler and never go slower than the normal cadence.
    if ($count -lt 1) { return $normalSeconds }
    return [int][Math]::Min([double]$normalSeconds, 60.0 * [Math]::Pow(2, [Math]::Min(5, $count - 1)))
}

function Show-WaitCountdown([int]$Milliseconds, [string]$Reason) {
    $until = [DateTime]::UtcNow.AddMilliseconds($Milliseconds)
    $nextTime = $until.ToLocalTime().ToString('yyyy-MM-dd HH:mm:ss')
    $interactive = -not [Console]::IsOutputRedirected
    Write-Host "$Reason | 下轮开始：$nextTime"
    while ([DateTime]::UtcNow -lt $until) {
        if ($script:feedLease) {
            if ($script:child.HasExited -or $script:minuteMonitor.HasExited) {
                Write-SchedulerStatus "分钟行情进程已退出，提前进入下一轮检查。"
                break
            }
            [IO.File]::SetLastWriteTimeUtc($script:feedLease, [DateTime]::UtcNow)
        }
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

function Get-AuthenticatedCycleResult([string]$resultPath, [string]$token, [int]$runnerPid, [int]$cycleIndex, [string]$parentRunMode) {
    if (-not (Test-Path -LiteralPath $resultPath)) { return $null }
    try {
        $result = Get-Content -LiteralPath $resultPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($result.scheduler_launch_token -ne $token -or
            $result.runner_pid -ne $runnerPid -or
            $result.scheduler_cycle_index -ne $cycleIndex -or
            $result.scheduler_parent_run_mode -ne $parentRunMode) { return $null }
        return $result
    } catch { return $null }
}

function Get-RuleSourceHashes([string]$package) {
    $hashes = @{}
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        foreach ($file in Get-ChildItem -LiteralPath $package -Recurse -File -Filter '*.py' -Force) {
            if ($file.Extension -ne '.py') { continue }
            $relative = $file.FullName.Substring($package.Length + 1)
            $stream = [IO.File]::OpenRead($file.FullName)
            try { $hashes[$relative] = [BitConverter]::ToString($sha.ComputeHash($stream)) }
            finally { $stream.Dispose() }
        }
        # Preserve the engine's optional compiled accelerator in the same checked cycle copy.
        $bindingRelative = 'pipeline\_candidate_binding.pyd'
        $bindingPath = Join-Path $package $bindingRelative
        if (Test-Path -LiteralPath $bindingPath -PathType Leaf) {
            $stream = [IO.File]::OpenRead($bindingPath)
            try { $hashes[$bindingRelative] = [BitConverter]::ToString($sha.ComputeHash($stream)) }
            finally { $stream.Dispose() }
        }
    } finally { $sha.Dispose() }
    return $hashes
}

function New-CycleRuleSource([string]$deliverySource, [string]$snapshot) {
    $package = Join-Path $deliverySource 'chan_recursive_engine'
    $copy = Join-Path $snapshot 'chan_recursive_engine'
    $before = Get-RuleSourceHashes $package
    if (-not $before.ContainsKey('production_api.py')) { throw "Incomplete production rule source: $package" }
    $null = New-Item -ItemType Directory -Path $snapshot
    foreach ($relative in $before.Keys) {
        $destination = Join-Path $copy $relative
        $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
        Copy-Item -LiteralPath (Join-Path $package $relative) -Destination $destination
    }
    $after = Get-RuleSourceHashes $package
    $copied = Get-RuleSourceHashes $copy
    if ($before.Count -ne $after.Count -or $before.Count -ne $copied.Count) {
        throw 'Production rule files changed while preparing the MT5 cycle snapshot.'
    }
    foreach ($relative in $before.Keys) {
        if ($before[$relative] -ne $after[$relative] -or $before[$relative] -ne $copied[$relative]) {
            throw "Production rule source changed while preparing the MT5 cycle snapshot: $relative"
        }
    }
}

function Remove-CycleRuleSource([string]$snapshot, [string]$logDir) {
    if (-not $snapshot -or -not (Test-Path -LiteralPath $snapshot)) { return }
    try {
        $target = Get-Item -LiteralPath $snapshot -Force
        $root = (Resolve-Path -LiteralPath $logDir).Path
        if (-not $target.PSIsContainer -or $target.Parent.FullName -ne $root -or
            $target.Name -cnotmatch '^\.rule_src_[0-9a-f]{32}$' -or
            ($target.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Unexpected MT5 snapshot path: $snapshot"
        }
        Remove-Item -LiteralPath $target.FullName -Recurse -Force
    } catch {
        Write-Warning "Could not remove MT5 cycle snapshot: $($_.Exception.Message)"
    }
}

function Write-SchedulerStatus([string]$message) {
    Write-Host $message
    if ($env:MT5_SYNC_LOG_FILE) {
        try { $message | Add-Content -LiteralPath $env:MT5_SYNC_LOG_FILE -Encoding UTF8 } catch { }
    }
}

function Stop-MinuteMonitor {
    if ($null -eq $script:minuteMonitor -and -not $script:minuteMonitorRuleSource) { return }
    try {
        if ($null -ne $script:minuteMonitor -and -not $script:minuteMonitor.HasExited) {
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($script:minuteMonitorStopPath)) | Out-Null
            [IO.File]::WriteAllText($script:minuteMonitorStopPath, 'stop', [Text.Encoding]::UTF8)
            if (-not $script:minuteMonitor.WaitForExit(5000)) {
                $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
                & $taskkill /PID $script:minuteMonitor.Id /T /F | Out-Null
                $null = $script:minuteMonitor.WaitForExit(2000)
            }
        }
    } finally {
        if ($null -ne $script:minuteMonitor) { $script:minuteMonitor.Dispose() }
        $script:minuteMonitor = $null
        if ($script:minuteMonitorRuleSource -and (Test-Path -LiteralPath $script:minuteMonitorRuleSource)) {
            $target = Get-Item -LiteralPath $script:minuteMonitorRuleSource -Force
            $expectedParent = [IO.Path]::GetFullPath((Join-Path $root 'artifacts\mt5_minute_signals'))
            if ($target.PSIsContainer -and $target.Parent.FullName -eq $expectedParent -and
                $target.Name -cmatch '^\.rule_src_[0-9a-f]{32}$' -and
                -not ($target.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                Remove-Item -LiteralPath $target.FullName -Recurse -Force
            } else { Write-Warning "Minute monitor source snapshot was not removed: $target" }
        }
        $script:minuteMonitorRuleSource = $null
        if ($script:minuteMonitorReadyPath) {
            Remove-Item -LiteralPath $script:minuteMonitorReadyPath -Force -ErrorAction SilentlyContinue
        }
        $script:minuteMonitorReadyPath = $null
    }
}

function Start-MinuteMonitor(
    [string]$pythonExe, [string]$rustRoot, [string]$repoRoot,
    [string]$configPath, [string]$rustBinPath, [string]$cycleRuleSource, [string]$mt5FilesDir,
    [string]$expectedAlgorithm
) {
    if ($RunMode -ne 'periodic') { return }
    if ($null -ne $script:minuteMonitor -and -not $script:minuteMonitor.HasExited) { return }
    if ($null -ne $script:minuteMonitor) { Stop-MinuteMonitor }
    $cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cfg.minute_signals_enabled -ne $true) { return }
    $monitorScript = Join-Path $rustRoot 'scripts\run_mt5_minute_monitor.py'
    $signalModule = Join-Path $rustRoot 'src\mt5_sync_support\minute_signals.py'
    if (-not (Test-Path -LiteralPath $monitorScript -PathType Leaf) -or
        -not (Test-Path -LiteralPath $signalModule -PathType Leaf)) {
        throw 'Minute signal monitor source is incomplete.'
    }
    $outputRoot = [IO.Path]::GetFullPath((Join-Path $rustRoot ([string]$cfg.output_dir)))
    $feedRoot = Join-Path $outputRoot '_minute_feed'
    $stateRoot = Join-Path $repoRoot 'artifacts\mt5_minute_signals'
    $workRoot = Join-Path $stateRoot 'work'
    $script:minuteMonitorStopPath = Join-Path $stateRoot ('.stop_' + $PID)
    $script:minuteMonitorReadyPath = Join-Path $stateRoot ('.ready_' + $PID)
    Remove-Item -LiteralPath $script:minuteMonitorStopPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $script:minuteMonitorReadyPath -Force -ErrorAction SilentlyContinue
    $script:minuteMonitorRuleSource = Join-Path $stateRoot ('.rule_src_' + [Guid]::NewGuid().ToString('N'))
    New-CycleRuleSource $cycleRuleSource $script:minuteMonitorRuleSource
    $minuteLaunchToken = [Guid]::NewGuid().ToString('N')
    $values = @(
        $monitorScript, '--config', $configPath, '--feed-root', $feedRoot,
        '--output-root', $outputRoot, '--state-root', $stateRoot,
        '--work-root', $workRoot, '--rust-bin', $rustBinPath,
        '--delivery-source', $script:minuteMonitorRuleSource,
        '--stop-file', $script:minuteMonitorStopPath,
        '--ready-file', $script:minuteMonitorReadyPath,
        '--launch-token', $minuteLaunchToken,
        '--session-id', $minuteSchedulerSession,
        '--poll-seconds', [string]([double]$cfg.minute_signal_monitor_poll_seconds),
        '--max-workers', [string]([int]$cfg.minute_signal_monitor_max_workers)
    )
    if ($cfg.local_marker_notifications_enabled -eq $true) { $values += '--notifications' }
    if ($cfg.mt5_display_enabled -eq $true -and $mt5FilesDir) {
        $values += @('--mt5-files-dir', $mt5FilesDir)
    }
    foreach ($value in $values) {
        if ([string]$value -match '["\r\n]') { throw 'Minute monitor argument contains a forbidden character.' }
    }
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $pythonExe
    $info.WorkingDirectory = $rustRoot
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.Arguments = ($values | ForEach-Object { '"' + [string]$_ + '"' }) -join ' '
    $info.EnvironmentVariables['PYTHONDONTWRITEBYTECODE'] = '1'
    $info.EnvironmentVariables['MT5_MINUTE_EXPECTED_ALGORITHM'] = $expectedAlgorithm
    $info.EnvironmentVariables['MT5_MINUTE_PARENT_RUN_MODE'] = [string]$RunMode
    $info.EnvironmentVariables['MT5_MINUTE_SCHEDULER_PID'] = [string]$PID
    $info.EnvironmentVariables['MT5_MINUTE_LAUNCH_TOKEN'] = $minuteLaunchToken
    $info.EnvironmentVariables['MT5_MINUTE_SCHEDULER_SESSION'] = $minuteSchedulerSession
    $script:minuteMonitor = [Diagnostics.Process]::Start($info)
    $minuteDeadline = [DateTime]::UtcNow.AddSeconds(10)
    while ([DateTime]::UtcNow -lt $minuteDeadline -and
           -not (Test-Path -LiteralPath $script:minuteMonitorReadyPath) -and
           -not $script:minuteMonitor.HasExited) {
        Start-Sleep -Milliseconds 100
    }
    if (-not (Test-Path -LiteralPath $script:minuteMonitorReadyPath) -or $script:minuteMonitor.HasExited) {
        Stop-MinuteMonitor
        throw 'Minute signal monitor did not become ready within 10 seconds.'
    }
    $minuteReady = Get-Content -LiteralPath $script:minuteMonitorReadyPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($minuteReady.pid -ne $script:minuteMonitor.Id -or
        $minuteReady.delivery_source -ne $script:minuteMonitorRuleSource -or
        $minuteReady.launch_token -ne $minuteLaunchToken -or
        $minuteReady.session_id -ne $minuteSchedulerSession -or
        $minuteReady.parent_pid -ne $PID -or
        -not $minuteReady.worker_probe.pid -or -not $minuteReady.worker_probe.rules_revision) {
        Stop-MinuteMonitor
        throw 'Minute signal monitor readiness proof does not match its process or source.'
    }
    Remove-Item -LiteralPath $script:minuteMonitorReadyPath -Force
    $script:minuteMonitorInfo = @{ pid=$script:minuteMonitor.Id; state_root=$stateRoot; feed_root=$feedRoot }
    Write-SchedulerStatus "逐K线当下提醒已启动 | PID $($script:minuteMonitor.Id)"
}

function Update-RuntimeOutcomeStatus(
    [string]$logDir,
    [int]$cycleIndex,
    [int]$cycleExitCode,
    [int]$successfulCount,
    [string[]]$waitingSymbols,
    [string[]]$failedSymbols,
    [string[]]$marketFrontierSymbols
) {
    $statusPath = Join-Path $logDir 'active_runtime.json'
    if (-not (Test-Path -LiteralPath $statusPath)) { return }
    try {
        $current = Get-Content -LiteralPath $statusPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $status = @{}
        foreach ($property in $current.PSObject.Properties) {
            $status[$property.Name] = $property.Value
        }
        $waiting = @($waitingSymbols | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Sort-Object -Unique)
        $failed = @($failedSymbols | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Sort-Object -Unique)
        $marketFrontier = @($marketFrontierSymbols | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Sort-Object -Unique)
        $status['runtime_state'] = 'cycle_completed'
        $status['completed_at'] = (Get-Date).ToString('o')
        $status['cycle'] = $cycleIndex
        $status['cycle_exit_code'] = $cycleExitCode
        $status['successful_count'] = $successfulCount
        $status['waiting_count'] = $waiting.Count
        $status['waiting_symbols'] = $waiting
        $status['failed_count'] = $failed.Count
        $status['failed_symbols'] = $failed
        # Compatibility for existing panel readers while waiting_symbols is adopted.
        $status['market_frontier_blocked_symbols'] = $marketFrontier
        $status | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
    } catch {
        Write-Host "Could not persist runtime outcome status: $($_.Exception.Message)"
    }
}

function Write-FullException([string]$Prefix, $ErrorRecord) {
    $lines = @(
        "$Prefix",
        "type=$($ErrorRecord.Exception.GetType().FullName)",
        "message=$($ErrorRecord.Exception.Message)",
        "position=$($ErrorRecord.InvocationInfo.PositionMessage)",
        "script_stack=$($ErrorRecord.ScriptStackTrace)"
    )
    $lines | Write-Host
    if ($env:MT5_SYNC_LOG_FILE) {
        try { $lines | Add-Content -LiteralPath $env:MT5_SYNC_LOG_FILE -Encoding UTF8 } catch { }
    }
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
    $deliverySource = Join-Path $root 'delivery\src'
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

    if ($targets.Count -gt 0) {
        Write-Host 'An existing MT5 sync instance is active; this launch will not interrupt it.'
        exit 11
    }

    $stopped = @{}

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
    $minuteSchedulerSession = [Guid]::NewGuid().ToString('N')

    $cycle = 1
    $firstReady = $false
    $lastFailedNames = @()
    $lastWaitingNames = @()
    $lastMarketFrontierNames = @()
    $previousRuleIdentity = ''
    $sourceDriftRetries = 0
    $linkFailures = 0
    while ($true) {
        # Both preflight and every process in this cycle import the same copy.
        $launchToken = [Guid]::NewGuid().ToString('N')
        $cycleRuleSource = Join-Path $logDir (".rule_src_$launchToken")
        New-CycleRuleSource $deliverySource $cycleRuleSource
        $oldRuleSource = $env:CHAN_MT5_CYCLE_DELIVERY_SRC
        try {
            $env:CHAN_MT5_CYCLE_DELIVERY_SRC = $cycleRuleSource
            $preflightOutput = @(& $PythonExe -B -u $verifyPath --config $configPath --rust-bin $rustBinPath)
            $preflightExit = $LASTEXITCODE
        } finally {
            $env:CHAN_MT5_CYCLE_DELIVERY_SRC = $oldRuleSource
        }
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
        if (-not $preflight.passed -or -not $preflight.algorithm_revision -or
            -not $preflight.rule_version -or -not $preflight.minute_runtime_revision) {
            throw "Cycle $cycle preflight did not return the production rule identity."
        }
        if ($env:CHAN_MT5_R4F -eq '1' -and $preflight.rule_version -cne 'ver9_v71_r4f_guarded_chronological') {
            throw 'MT5 18-symbol run requested V71 R4F but the verified cycle source selected a different rule.'
        }
        if ($preflight.delivery_source -ne $cycleRuleSource) {
            throw "Cycle $cycle preflight did not use its verified rule snapshot."
        }
        $ruleIdentity = "$($preflight.rule_version)|$($preflight.algorithm_revision)|$($preflight.minute_runtime_revision)"
        if ($previousRuleIdentity -and $previousRuleIdentity -cne $ruleIdentity) {
            $lastFailedNames = @()
            $lastWaitingNames = @()
            $lastMarketFrontierNames = @()
            Write-SchedulerStatus "第 $cycle 轮已切换规则指纹，按完整配置重新调度。"
            if ($null -ne $script:minuteMonitor) { Stop-MinuteMonitor }
        }
        $previousRuleIdentity = $ruleIdentity
        Start-MinuteMonitor $PythonExe $rustRoot $root $configPath $rustBinPath $cycleRuleSource $preflight.mt5_files_dir $preflight.algorithm_revision

        $info = New-Object System.Diagnostics.ProcessStartInfo
        $info.FileName = $PythonExe
        $info.WorkingDirectory = $rustRoot
        $info.UseShellExecute = $false
        $info.Arguments = '-u "' + $scriptPath + '" --config config/mt5_sync.18.json --higher-level-engine sidepath --run-once'
        $cycleSymbols = @($preflight.symbols)
        if ($cycleSymbols.Count -eq 0) { throw "Cycle $cycle preflight returned no configured symbols." }
        $quotedSymbols = @($cycleSymbols | ForEach-Object { '"' + ([string]$_).Replace('"','\"') + '"' })
        $info.Arguments += ' --symbols ' + ($quotedSymbols -join ' ')
        $readyPath = Join-Path $logDir (".ready_$launchToken.json")
        $cycleResultPath = Join-Path $logDir (".cycle_$launchToken.json")
        $info.EnvironmentVariables['MT5_SYNC_READY_FILE'] = $readyPath
        $info.EnvironmentVariables['MT5_SYNC_LAUNCH_TOKEN'] = $launchToken
        $info.EnvironmentVariables['MT5_SYNC_CYCLE_RESULT_FILE'] = $cycleResultPath
        $info.EnvironmentVariables['MT5_SYNC_SCHEDULER_CYCLE'] = [string]$cycle
        $info.EnvironmentVariables['MT5_SYNC_PARENT_RUN_MODE'] = [string]$RunMode
        $holdFeed = $RunMode -eq 'periodic' -and $null -ne $script:minuteMonitor
        $info.EnvironmentVariables['MT5_SYNC_HOLD_MINUTE_FEED'] = if ($holdFeed) { '1' } else { '0' }
        $info.EnvironmentVariables['CHAN_EXPECTED_ALGORITHM_REVISION'] = [string]$preflight.algorithm_revision
        $info.EnvironmentVariables['CHAN_EXPECTED_RULE_VERSION'] = [string]$preflight.rule_version
        $info.EnvironmentVariables['CHAN_MT5_CYCLE_DELIVERY_SRC'] = $cycleRuleSource
        $info.EnvironmentVariables['MT5_MINUTE_SCHEDULER_SESSION'] = $minuteSchedulerSession
        $info.EnvironmentVariables['PYTHONDONTWRITEBYTECODE'] = '1'
        if ($env:MT5_SYNC_LOG_FILE) {
            $info.EnvironmentVariables['MT5_SYNC_LOG_FILE'] = $env:MT5_SYNC_LOG_FILE
        }
        $child = [System.Diagnostics.Process]::Start($info)
        $cycleRuleSourceInUse = $true
        $ready = $false
        $startupDeadline = [DateTime]::UtcNow.AddSeconds(15)
        while ([DateTime]::UtcNow -lt $startupDeadline) {
            if (Test-Path -LiteralPath $readyPath) {
                $proof = Get-Content -LiteralPath $readyPath -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($proof.runner_pid -ne $child.Id -or
                    $proof.launch_token -ne $launchToken -or
                    $proof.parent_run_mode -ne $RunMode) {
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
                config=$configPath; refresh_mode='verified_rule_snapshot_per_cycle'
                delivery_source=$cycleRuleSource; active_symbols=@($cycleSymbols)
                runtime_state='running'
                minute_monitor=$minuteMonitorInfo
                minute_runtime_revision=[string]$preflight.minute_runtime_revision
                waiting_count=$lastWaitingNames.Count
                waiting_symbols=$lastWaitingNames
                failed_count=$lastFailedNames.Count
                failed_symbols=$lastFailedNames
                market_frontier_blocked_symbols=$lastMarketFrontierNames
                rule_version=[string]$preflight.rule_version
                algorithm_revision=[string]$preflight.algorithm_revision
            } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $logDir 'active_runtime.json') -Encoding UTF8
        } catch { Write-Host "Could not persist runtime status; runner remains active: $($_.Exception.Message)" }

        if (-not $firstReady) {
            $firstReady = $true
            $launchMutex.ReleaseMutex()
            $launchHeld = $false
        }
        $runnerPid = $child.Id
        $leasePath = [IO.Path]::ChangeExtension($cycleResultPath, '.feeding')
        if ($holdFeed) {
            while (-not $child.WaitForExit(500)) {
                if (-not (Test-Path -LiteralPath $leasePath -PathType Leaf)) { continue }
                $feedLease = $leasePath
                $handoff = Get-Content -LiteralPath $feedLease -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($handoff.runner_pid -ne $runnerPid -or $handoff.cycle -ne $cycle -or
                    $handoff.launch_token -cne $launchToken -or $handoff.exit_code -notin @(0,1)) {
                    throw 'Minute feed handoff does not belong to this cycle.'
                }
                $exitCode = [int]$handoff.exit_code
                break
            }
        }
        if (-not $feedLease) {
            $child.WaitForExit()
            $exitCode = $child.ExitCode
            $child.Dispose()
            $child = $null
        }
        $cycleResult = Get-AuthenticatedCycleResult $cycleResultPath $launchToken $runnerPid $cycle $RunMode
        if ($feedLease -and $null -eq $cycleResult) { throw 'Minute feed has no authenticated cycle result.' }
        if (-not $feedLease -and ($exitCode -eq 0 -or $null -ne $cycleResult)) {
            $cycleRuleSourceInUse = $false
            Remove-CycleRuleSource $cycleRuleSource $logDir
            $cycleRuleSource = $null
        }
        # Only the new, source-bound waiting contract may enter the waiting lane.
        # A legacy market_frontier_blocked failure remains a real failed job.
        $waitingBySymbol = @{}
        $invalidWaitingSymbols = @{}
        $failedJobs = @()
        $successfulCount = 0
        $cycleFailureClass = ''
        $waitingContractInvalid = $false
        if ($null -ne $cycleResult) {
            $cycleFailureClass = [string]$cycleResult.cycle_failure_class
            $successfulCount = @($cycleResult.results | Where-Object { $_.status -eq 'ok' }).Count
            $waitingCandidates = @($cycleResult.waiting_jobs) + @($cycleResult.results | Where-Object { $_.status -eq 'waiting' })
            foreach ($waiting in $waitingCandidates) {
                if ($null -eq $waiting) { continue }
                $symbol = [string]$waiting.symbol
                $validEvidence = $waiting.status -eq 'waiting' -and
                    -not [string]::IsNullOrWhiteSpace($symbol) -and
                    -not [string]::IsNullOrWhiteSpace([string]$waiting.waiting_evidence_path) -and
                    -not [string]::IsNullOrWhiteSpace([string]$waiting.waiting_evidence_revision)
                if ($validEvidence -and -not $invalidWaitingSymbols.ContainsKey($symbol)) {
                    $waitingBySymbol[$symbol] = $waiting
                } else {
                    $waitingContractInvalid = $true
                    if (-not [string]::IsNullOrWhiteSpace($symbol) -and -not $invalidWaitingSymbols.ContainsKey($symbol)) {
                        $invalidWaitingSymbols[$symbol] = $true
                        $null = $waitingBySymbol.Remove($symbol)
                        $failedJobs += [pscustomobject]@{
                            symbol=$symbol
                            failure_class='deterministic_contract'
                            waiting_evidence_invalid=$true
                        }
                    }
                }
            }
            foreach ($failed in @($cycleResult.failed_jobs)) {
                if ($null -eq $failed) { continue }
                $symbol = [string]$failed.symbol
                if (-not [string]::IsNullOrWhiteSpace($symbol)) { $null = $waitingBySymbol.Remove($symbol) }
                $failedJobs += $failed
            }
            if ($waitingContractInvalid -and
                ([string]::IsNullOrWhiteSpace($cycleFailureClass) -or $cycleFailureClass -eq $MARKET_FRONTIER_BLOCKED)) {
                $cycleFailureClass = 'deterministic_contract'
            }
        }
        $waitingJobs = @($waitingBySymbol.Values)
        $waitingNames = @($waitingJobs | ForEach-Object { [string]$_.symbol } | Where-Object { $_ } | Sort-Object -Unique)
        $failedNames = @($failedJobs | ForEach-Object { [string]$_.symbol } | Where-Object { $_ } | Sort-Object -Unique)
        $legacyMarketFrontierNames = @($failedJobs | Where-Object { $_.failure_class -eq $MARKET_FRONTIER_BLOCKED } | ForEach-Object { [string]$_.symbol } | Where-Object { $_ } | Sort-Object -Unique)
        $cycleMarketFrontierNames = @(@($waitingNames) + @($legacyMarketFrontierNames) | Sort-Object -Unique)
        $effectiveExitCode = $exitCode
        $hasCycleError = -not [string]::IsNullOrWhiteSpace($cycleFailureClass)
        if ($null -ne $cycleResult -and ($failedJobs.Count -gt 0 -or $hasCycleError) -and $effectiveExitCode -eq 0) {
            $effectiveExitCode = 1
        }
        if ($null -ne $cycleResult) {
            $waitingText = if ($waitingNames.Count -gt 0) { $waitingNames -join ', ' } else { '无' }
            $failedText = if ($failedNames.Count -gt 0) { $failedNames -join ', ' } else { '无' }
            Write-SchedulerStatus "第 $cycle 轮完成：成功 $successfulCount；待定 $($waitingJobs.Count)（$waitingText）；失败 $($failedJobs.Count)（$failedText）。"
            if ($hasCycleError) { Write-SchedulerStatus "整轮错误类别：$cycleFailureClass。" }
        }
        if ($RunMode -eq 'once') {
            Update-RuntimeOutcomeStatus $logDir $cycle $effectiveExitCode $successfulCount $waitingNames $failedNames $cycleMarketFrontierNames
            exit $effectiveExitCode
        }

        Remove-Item -LiteralPath $cycleResultPath -Force -ErrorAction SilentlyContinue
        $cycleResultPath = $null
        if ($exitCode -ne 0 -and $null -eq $cycleResult) {
            throw "Cycle $cycle failed without an authenticated result manifest; exit code $exitCode."
        }
        $sourceDrift = $null -ne $cycleResult -and (
            $cycleResult.cycle_failure_class -eq 'runtime_source_drift' -or
            @($failedJobs | Where-Object { $_.failure_class -eq 'runtime_source_drift' }).Count -gt 0
        )
        if ($sourceDrift) {
            if ($cycleResult.cycle_failure_class -eq 'deterministic_contract') {
                throw "Cycle $cycle reports both rule source drift and an MT5 output contract failure."
            }
            if ($sourceDriftRetries -ge 1) {
                throw "Cycle $cycle still reports rule source drift after a fresh snapshot."
            }
            $sourceDriftRetries += 1
            Write-SchedulerStatus "第 $cycle 轮规则源码指纹冲突，按整轮故障处理。下轮重新取快照和预检。"
        } elseif ($null -ne $cycleResult) {
            $sourceDriftRetries = 0
            if ($waitingNames.Count -gt 0) {
                $waitingSymbolNames = $waitingNames -join ', '
                Write-SchedulerStatus "当前尾部已验证待定：$waitingSymbolNames。下个正常轮次重新检查。"
            }
            if ($legacyMarketFrontierNames.Count -gt 0) {
                $blockedNames = $legacyMarketFrontierNames -join ', '
                Write-SchedulerStatus "当前尾部未通过结构校验：$blockedNames。已保留失败结果，下个正常轮次重新检查。"
            }
        }
        $lastWaitingNames = $waitingNames
        $lastFailedNames = $failedNames
        $lastMarketFrontierNames = $cycleMarketFrontierNames
        Update-RuntimeOutcomeStatus $logDir $cycle $effectiveExitCode $successfulCount $waitingNames $failedNames $cycleMarketFrontierNames
        if ($effectiveExitCode -ne 0 -and -not $sourceDrift) {
            Write-SchedulerStatus "第 $cycle 轮存在失败，退出码 $effectiveExitCode。下一轮继续派发全部配置品种。"
        }
        if ($feedLease) { Write-SchedulerStatus "主计算已结束，等待下一轮期间继续更新分钟行情与买卖点。" }
        $restSeconds = Get-RestSeconds $configPath
        $linkDown = $null -ne $cycleResult -and -not $feedLease -and
            $effectiveExitCode -ne 0 -and $cycleFailureClass -eq 'mt5_link_unavailable' -and
            $successfulCount -eq 0 -and $waitingJobs.Count -eq 0 -and
            $failedJobs.Count -eq $cycleSymbols.Count -and $failedJobs.Count -gt 0 -and
            @($failedJobs | Where-Object { $_.failure_class -ne 'mt5_link_unavailable' -or $_.broker_fatal -ne $true }).Count -eq 0
        if ($linkDown) { $linkFailures++ } else { $linkFailures = 0 }
        if ($linkDown -and $restSeconds -gt 60) {
            $effectiveRest = Get-LinkRecoveryDelay $linkFailures $restSeconds
            Write-SchedulerStatus "MT5 连接不可用，已保留上次成功结果。$effectiveRest 秒后重新检查连接。"
            Show-WaitCountdown -Milliseconds ($effectiveRest * 1000) -Reason "等待终端恢复"
        } elseif ($restSeconds -eq 60) {
            $utcNow = [DateTime]::UtcNow
            $waitMs = 60000 - ([int]$utcNow.Second * 1000 + [int]$utcNow.Millisecond) + 1000
            Show-WaitCountdown -Milliseconds $waitMs -Reason "本轮已结束，等待下一根1分钟K线收盘"
        } else {
            Show-WaitCountdown -Milliseconds ($restSeconds * 1000) -Reason "本轮已结束，按配置间隔等待"
        }
        if ($feedLease) {
            Remove-Item -LiteralPath $feedLease -Force
            $feedLease = $null
            if (-not $child.WaitForExit(15000)) {
                throw 'Previous minute feed did not exit; refusing to start a second MT5 connection.'
            }
            if ($child.ExitCode -ne $exitCode) {
                Write-SchedulerStatus "分钟行情进程退出异常，将重新建立行情连接。"
            }
            $child.Dispose()
            $child = $null
            $cycleRuleSourceInUse = $false
            Remove-CycleRuleSource $cycleRuleSource $logDir
            $cycleRuleSource = $null
        }
        $cycle += 1
    }
} catch {
    Write-FullException '运行启动或调度失败' $_
    exit 1
} finally {
    if ($feedLease) {
        Remove-Item -LiteralPath $feedLease -Force -ErrorAction SilentlyContinue
        if ($child -and $child.WaitForExit(15000)) { $cycleRuleSourceInUse = $false }
    }
    if (-not $cycleRuleSourceInUse) { Remove-CycleRuleSource $cycleRuleSource $logDir }
    if ($cycleResultPath -and (Test-Path -LiteralPath $cycleResultPath)) {
        Remove-Item -LiteralPath $cycleResultPath -Force -ErrorAction SilentlyContinue
    }
    if ($readyPath -and (Test-Path -LiteralPath $readyPath)) {
        Remove-Item -LiteralPath $readyPath -Force -ErrorAction SilentlyContinue
    }
    if ($child) { $child.Dispose() }
    Stop-MinuteMonitor
    if ($schedulerHeld) { $schedulerMutex.ReleaseMutex() }
    if ($schedulerMutex) { $schedulerMutex.Dispose() }
    if ($launchHeld) { $launchMutex.ReleaseMutex() }
    if ($launchMutex) { $launchMutex.Dispose() }
}
