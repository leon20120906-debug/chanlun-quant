param(
    [Parameter(Mandatory=$true)][string]$RepoRoot,
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [ValidateSet('periodic','once')][string]$RunMode = 'periodic'
)
$current = Join-Path (Resolve-Path -LiteralPath $RepoRoot).Path 'rust_core\scripts\start_mt5_runtime.ps1'
& $current -RepoRoot $RepoRoot -PythonExe $PythonExe -RunMode $RunMode
exit $LASTEXITCODE
