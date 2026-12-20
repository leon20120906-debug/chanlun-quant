#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$cache = Join-Path $root '.chan-update'
$boot = Join-Path $cache 'boot'
function Assert-PlainDirectory([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw '更新目录不能使用链接。'
    }
}
$lock = $null
try {
    Assert-PlainDirectory $root
    Assert-PlainDirectory $PSScriptRoot
    if (Test-Path -LiteralPath (Join-Path $root '.git')) { throw '此入口只适用于便携安装目录。' }
    if (-not (Test-Path -LiteralPath $cache)) { [IO.Directory]::CreateDirectory($cache) | Out-Null }
    Assert-PlainDirectory $cache
    $lock = [IO.File]::Open((Join-Path $cache 'update.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    # Run outside the installed interpreter so Windows does not lock the files being upgraded.
    if (-not (Test-Path -LiteralPath (Join-Path $cache 'pending.json'))) {
        $runtime = Join-Path $root 'runtime'
        Assert-PlainDirectory $runtime
        if (-not (Test-Path -LiteralPath $boot)) { [IO.Directory]::CreateDirectory($boot) | Out-Null }
        Assert-PlainDirectory $boot
        foreach ($file in @((Get-ChildItem -LiteralPath $runtime -File | Where-Object {
            $_.Extension -in '.dll','.pyd','.zip','._pth' -or $_.Name -eq 'python.exe'
        })) + @('github_update.py','update_guard.py','release_fetch.py' | ForEach-Object {
            Get-Item -LiteralPath (Join-Path $PSScriptRoot $_)
        })) {
            $target = Join-Path $boot $file.Name
            if (($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
                ((Test-Path -LiteralPath $target) -and ((Get-Item -LiteralPath $target -Force).Attributes -band [IO.FileAttributes]::ReparsePoint))) {
                throw '更新器文件不能使用链接。'
            }
            if (Test-Path -LiteralPath $target) { [IO.File]::Delete($target) }
            [IO.File]::Copy($file.FullName, $target, $false)
        }
    }
    Assert-PlainDirectory $boot
    & (Join-Path $boot 'python.exe') -B -E -X utf8 (Join-Path $boot 'github_update.py')
    $result = $LASTEXITCODE
} catch {
    Write-Host ('更新无法启动。请检查是否有另一个更新正在进行，或目录是否可写。' + $_.Exception.Message)
    $result = 1
} finally {
    if ($lock) { $lock.Dispose() }
}
exit $result
