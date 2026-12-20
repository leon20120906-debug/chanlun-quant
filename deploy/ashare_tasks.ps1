#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('Menu','Status','EnableBoth','EnableIntraday','EnableDaily','DisableIntraday','DisableDaily','RemoveIntraday','RemoveDaily','Library')]
    [string]$Action = 'Menu'
)

$ErrorActionPreference = 'Stop'
$script:TaskPath = '\'
$script:TaskVersion = 'chan9-ashare-portable-v1'
$script:Root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$script:JobScript = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'ashare_job.py'))
$script:IdentityName = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$script:IdentitySid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value

function Get-ChanRootDigest {
    $bytes = [Text.Encoding]::UTF8.GetBytes($script:Root.ToLowerInvariant())
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Get-ChanTaskSpec([ValidateSet('intraday','daily')][string]$Kind) {
    $isIntraday = $Kind -eq 'intraday'
    $name = if ($isIntraday) { 'Chan9-Ashare-Intraday' } else { 'Chan9-Ashare-Daily' }
    $time = if ($isIntraday) { '09:20' } else { '16:00' }
    $description = 'Chan9 A-share portable task; owner={0}; root_sha256={1}; root={2}; kind={3}' -f `
        $script:TaskVersion, (Get-ChanRootDigest), $script:Root, $Kind
    $pythonw = Join-Path $script:Root 'runtime\pythonw.exe'
    $python = Join-Path $script:Root 'runtime\python.exe'
    if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
        $pythonw = Join-Path $script:Root '.venv\Scripts\pythonw.exe'
        $python = Join-Path $script:Root '.venv\Scripts\python.exe'
    }
    [pscustomobject]@{
        Kind = $Kind
        Name = $name
        Time = $time
        Description = $description
        Pythonw = [IO.Path]::GetFullPath($pythonw)
        Python = [IO.Path]::GetFullPath($python)
        Arguments = '-B -E -X utf8 "{0}" {1}' -f $script:JobScript, $Kind
    }
}

# These wrappers are the test seam. Library mode defines them without invoking Task Scheduler.
function Get-ChanScheduledTasks([string]$Name) {
    @(Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue)
}
function Export-ChanScheduledTask($Task) {
    Export-ScheduledTask -TaskName $Task.TaskName -TaskPath $Task.TaskPath -ErrorAction Stop
}
function Register-ChanScheduledTask($Spec, $Definition) {
    Register-ScheduledTask -TaskName $Spec.Name -TaskPath $script:TaskPath -InputObject $Definition -ErrorAction Stop | Out-Null
}
function Enable-ChanScheduledTask($Spec) {
    Enable-ScheduledTask -TaskName $Spec.Name -TaskPath $script:TaskPath -ErrorAction Stop | Out-Null
}
function Disable-ChanScheduledTask($Spec) {
    Disable-ScheduledTask -TaskName $Spec.Name -TaskPath $script:TaskPath -ErrorAction Stop | Out-Null
}
function Remove-ChanScheduledTask($Spec) {
    Unregister-ScheduledTask -TaskName $Spec.Name -TaskPath $script:TaskPath -Confirm:$false -ErrorAction Stop
}

function Get-XmlValue([xml]$Xml, [Xml.XmlNamespaceManager]$Ns, [string]$XPath) {
    $node = $Xml.SelectSingleNode($XPath, $Ns)
    if ($null -eq $node) { return '' }
    return [string]$node.InnerText
}

function Test-ChanOwnedTaskXml([string]$XmlText, $Spec) {
    try {
        [xml]$xml = $XmlText
        $ns = New-Object Xml.XmlNamespaceManager($xml.NameTable)
        $ns.AddNamespace('t', 'http://schemas.microsoft.com/windows/2004/02/mit/task')
        $days = @($xml.SelectNodes('/t:Task/t:Triggers/t:CalendarTrigger/t:ScheduleByWeek/t:DaysOfWeek/*', $ns) | ForEach-Object Name | Sort-Object)
        $expectedDays = @('Friday','Monday','Thursday','Tuesday','Wednesday')
        $startText = Get-XmlValue $xml $ns '/t:Task/t:Triggers/t:CalendarTrigger/t:StartBoundary'
        $start = [DateTimeOffset]::Parse($startText, [Globalization.CultureInfo]::InvariantCulture)
        $command = Get-XmlValue $xml $ns '/t:Task/t:Actions/t:Exec/t:Command'
        $work = Get-XmlValue $xml $ns '/t:Task/t:Actions/t:Exec/t:WorkingDirectory'
        $actions = @($xml.SelectNodes('/t:Task/t:Actions/*', $ns))
        $triggers = @($xml.SelectNodes('/t:Task/t:Triggers/*', $ns))
        if ($actions.Count -ne 1 -or $triggers.Count -ne 1) { return $false }
        if ([IO.Path]::GetFullPath($command) -ne $Spec.Pythonw) { return $false }
        if ([IO.Path]::GetFullPath($work) -ne $script:Root) { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:Actions/t:Exec/t:Arguments') -cne $Spec.Arguments) { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:RegistrationInfo/t:Description') -cne $Spec.Description) { return $false }
        $userId = Get-XmlValue $xml $ns '/t:Task/t:Principals/t:Principal/t:UserId'
        if ($userId -cne $script:IdentityName -and $userId -cne $script:IdentitySid) { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:Principals/t:Principal/t:LogonType') -ne 'InteractiveToken') { return $false }
        $runLevel = Get-XmlValue $xml $ns '/t:Task/t:Principals/t:Principal/t:RunLevel'
        if ($runLevel -and $runLevel -ne 'LeastPrivilege') { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:Settings/t:MultipleInstancesPolicy') -ne 'IgnoreNew') { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:Settings/t:DisallowStartIfOnBatteries') -ne 'false') { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:Settings/t:StopIfGoingOnBatteries') -ne 'false') { return $false }
        $startWhenAvailable = Get-XmlValue $xml $ns '/t:Task/t:Settings/t:StartWhenAvailable'
        if ($startWhenAvailable -and $startWhenAvailable -ne 'false') { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:Settings/t:RestartOnFailure/t:Count')) { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:Settings/t:ExecutionTimeLimit') -ne 'PT12H') { return $false }
        if ((Get-XmlValue $xml $ns '/t:Task/t:Triggers/t:CalendarTrigger/t:ScheduleByWeek/t:WeeksInterval') -ne '1') { return $false }
        if (($days -join ',') -cne ($expectedDays -join ',')) { return $false }
        if ($start.ToLocalTime().ToString('HH:mm') -ne $Spec.Time) { return $false }
        return $true
    } catch { return $false }
}

function Get-ChanOwnedTask($Spec) {
    $all = @(Get-ChanScheduledTasks $Spec.Name)
    if (-not $all.Count) { return $null }
    if ($all.Count -ne 1 -or [string]$all[0].TaskPath -cne $script:TaskPath) {
        throw "发现同名但不属于本目录的任务：$($Spec.Name)。为避免误操作，已停止。"
    }
    $task = $all[0]
    if (-not (Test-ChanOwnedTaskXml (Export-ChanScheduledTask $task) $Spec)) {
        throw "任务 $($Spec.Name) 的动作、目录、触发时间或所有者与本目录不一致。已拒绝接管。"
    }
    return $task
}

function Assert-ShanghaiTimeZone {
    if ([TimeZoneInfo]::Local.Id -notin @('China Standard Time', 'Asia/Shanghai')) {
        throw '只允许在上海时区启用任务。请先将 Windows 时区设为“(UTC+08:00) 北京、重庆、香港特别行政区、乌鲁木齐”。'
    }
}

function Invoke-ChanPrepare([ValidateSet('intraday','daily','both')][string]$Kind) {
    $spec = Get-ChanTaskSpec ($(if ($Kind -eq 'daily') { 'daily' } else { 'intraday' }))
    if (-not (Test-Path -LiteralPath $spec.Python -PathType Leaf)) { throw "找不到 Python：$($spec.Python)" }
    if (-not (Test-Path -LiteralPath $script:JobScript -PathType Leaf)) { throw "找不到任务入口：$script:JobScript" }
    & $spec.Python -B -E -X utf8 $script:JobScript --prepare $Kind
    if ($LASTEXITCODE -ne 0) { throw "启用前检查失败，错误码 $LASTEXITCODE。没有注册任务。" }
}

function New-ChanDefinition($Spec) {
    $at = [DateTime]::Today.Add([TimeSpan]::ParseExact($Spec.Time, 'hh\:mm', [Globalization.CultureInfo]::InvariantCulture))
    $action = New-ScheduledTaskAction -Execute $Spec.Pythonw -Argument $Spec.Arguments -WorkingDirectory $script:Root
    $trigger = New-ScheduledTaskTrigger -Weekly -WeeksInterval 1 -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $at
    $principal = New-ScheduledTaskPrincipal -UserId $script:IdentityName -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::FromHours(12)) `
        -StartWhenAvailable:$false -WakeToRun:$false
    New-ScheduledTask -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description $Spec.Description
}

function Confirm-ChanEnable([string]$Label) {
    Write-Host ''
    Write-Host '启用前请确认：' -ForegroundColor Yellow
    Write-Host '1. 不要在另一台电脑同时运行同一收盘推送任务。'
    Write-Host '2. 收盘任务可能向已配置并核验的 Telegram 收件人发送正文和图册。'
    Write-Host '3. 任务不会补跑、自动重试或启动 MT5。'
    $answer = Read-Host "准备启用 $Label。确认请输入 ENABLE，其他输入取消"
    return $answer -ceq 'ENABLE'
}

function Enable-ChanKind($Spec) {
    $task = Get-ChanOwnedTask $Spec
    if ($null -eq $task) {
        $definition = New-ChanDefinition $Spec
        Register-ChanScheduledTask $Spec $definition
        $task = Get-ChanOwnedTask $Spec
        if ($null -eq $task) { throw "任务注册后无法核验：$($Spec.Name)" }
    }
    Enable-ChanScheduledTask $Spec
}

function Invoke-ChanEnable([ValidateSet('intraday','daily','both')][string]$Kind) {
    Assert-ShanghaiTimeZone
    $label = if ($Kind -eq 'both') { '盘中与收盘两项任务' } elseif ($Kind -eq 'daily') { '收盘任务' } else { '盘中任务' }
    $targets = if ($Kind -eq 'both') { @('intraday','daily') } else { @($Kind) }
    # Validate all names before changing either task, avoiding a partial two-task enable on a known collision.
    foreach ($target in $targets) { Get-ChanOwnedTask (Get-ChanTaskSpec $target) | Out-Null }
    if (-not (Confirm-ChanEnable $label)) { Write-Host '已取消，没有修改任务。'; return }
    Invoke-ChanPrepare $Kind
    foreach ($target in $targets) { Enable-ChanKind (Get-ChanTaskSpec $target) }
    Write-Host "已启用 $label。" -ForegroundColor Green
}

function Invoke-ChanDisable([ValidateSet('intraday','daily')][string]$Kind) {
    $spec = Get-ChanTaskSpec $Kind
    $task = Get-ChanOwnedTask $spec
    if ($null -eq $task) { Write-Host "任务不存在：$($spec.Name)"; return }
    Disable-ChanScheduledTask $spec
    Write-Host "已禁用：$($spec.Name)。正在运行的实例没有被停止。" -ForegroundColor Green
}

function Invoke-ChanRemove([ValidateSet('intraday','daily')][string]$Kind) {
    $spec = Get-ChanTaskSpec $Kind
    $task = Get-ChanOwnedTask $spec
    if ($null -eq $task) { Write-Host "任务不存在：$($spec.Name)"; return }
    if ([string]$task.State -eq 'Running') {
        throw "任务正在运行，未卸载且未停止：$($spec.Name)。请等待完成后再卸载。"
    }
    Remove-ChanScheduledTask $spec
    Write-Host "已卸载：$($spec.Name)。项目文件和历史结果均保留。" -ForegroundColor Green
}

function Show-ChanStatus {
    Write-Host ''
    Write-Host "项目目录：$script:Root"
    foreach ($kind in @('intraday','daily')) {
        $spec = Get-ChanTaskSpec $kind
        try {
            $task = Get-ChanOwnedTask $spec
            if ($null -eq $task) { $state = '未安装' }
            else { $state = [string]$task.State }
        } catch { $state = '同名冲突：' + $_.Exception.Message }
        Write-Host ('{0,-28} {1,-5} {2}' -f $spec.Name, $spec.Time, $state)
    }
}

function Show-ChanMenu {
    while ($true) {
        Show-ChanStatus
        Write-Host ''
        Write-Host '1  一键启用盘中 + 收盘两项任务（推荐）'
        Write-Host '2  只启用盘中任务'
        Write-Host '3  只启用收盘任务'
        Write-Host '4  禁用盘中任务'
        Write-Host '5  禁用收盘任务'
        Write-Host '6  卸载盘中任务'
        Write-Host '7  卸载收盘任务'
        Write-Host '8  刷新状态'
        $choice = Read-Host '直接回车退出'
        switch ($choice) {
            '1' { Invoke-ChanEnable both }
            '2' { Invoke-ChanEnable intraday }
            '3' { Invoke-ChanEnable daily }
            '4' { Invoke-ChanDisable intraday }
            '5' { Invoke-ChanDisable daily }
            '6' { Invoke-ChanRemove intraday }
            '7' { Invoke-ChanRemove daily }
            '8' { continue }
            ''  { return }
            default { Write-Host '无效选择，没有修改任务。' -ForegroundColor Yellow }
        }
    }
}

if ($Action -eq 'Library') { return }
switch ($Action) {
    'Status'          { Show-ChanStatus }
    'EnableBoth'      { Invoke-ChanEnable both }
    'EnableIntraday'  { Invoke-ChanEnable intraday }
    'EnableDaily'     { Invoke-ChanEnable daily }
    'DisableIntraday' { Invoke-ChanDisable intraday }
    'DisableDaily'    { Invoke-ChanDisable daily }
    'RemoveIntraday'  { Invoke-ChanRemove intraday }
    'RemoveDaily'     { Invoke-ChanRemove daily }
    default           { Show-ChanMenu }
}
