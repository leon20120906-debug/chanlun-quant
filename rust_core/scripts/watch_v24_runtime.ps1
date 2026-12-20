param(
    [Parameter(Mandatory=$true)][string]$RepoRoot,
    [Parameter(Mandatory=$true)][string]$LogDir
)
$ErrorActionPreference = 'Stop'
try {
    $resolvedRoot = (Resolve-Path -LiteralPath $RepoRoot).Path.TrimEnd('\')
    $processes = @(Get-CimInstance Win32_Process)
    $runner = $processes | Where-Object {
        $_.Name -match '^python(w)?\.exe$' -and
        $_.CommandLine -match 'run_mt5_periodic_sync\.py' -and
        ($_.CommandLine -match [regex]::Escape($resolvedRoot) -or
         ($processes | Where-Object ProcessId -eq $_.ParentProcessId | Select-Object -ExpandProperty CommandLine) -match [regex]::Escape($resolvedRoot))
    } | Sort-Object CreationDate -Descending | Select-Object -First 1
    if (-not $runner) {
        throw '运行锁已被占用，但未找到本项目的运行进程；请查看是否有其他版本正在同步。'
    }
    $parent = $processes | Where-Object ProcessId -eq $runner.ParentProcessId | Select-Object -First 1
    $earliest = if ($parent) { $parent.CreationDate.AddSeconds(-2) } else { $runner.CreationDate.AddSeconds(-5) }
    $latest = $runner.CreationDate.AddSeconds(2)
    $logFile = Get-ChildItem -LiteralPath $LogDir -Filter '*_launch_*.log' -File |
        Where-Object { $_.Name -match '^(mt5|v24)_launch_' -and $_.CreationTime -ge $earliest -and $_.CreationTime -le $latest } |
        Sort-Object CreationTime -Descending | Select-Object -First 1
    if (-not $logFile) { throw '已找到运行进程，但未找到它的启动日志。' }
    Write-Host "已有 MT5 同步实例在运行，PID=$($runner.ProcessId)。"
    Write-Host '当前窗口显示已有实例的实时日志；关闭本窗口不会停止后台同步。'
    Write-Host "日志：$($logFile.FullName)"
    Write-Host '------------------------------------------------------------'
    Get-Content -LiteralPath $logFile.FullName -Encoding UTF8 -Tail 30 -Wait
} catch {
    Write-Host "无法连接运行日志：$($_.Exception.Message)"
    exit 1
}
