#Requires -Version 5.1
<# Bootstrap a fresh V71 R4F clone without contacting MT5 or moving user files. #>
[CmdletBinding()]
param(
    [switch]$BuildRust,
    [switch]$SkipPip,
    [switch]$Dev,
    [ValidateSet('stable-x86_64-pc-windows-msvc', 'stable-x86_64-pc-windows-gnu')]
    [string]$RustToolchain = 'stable-x86_64-pc-windows-msvc'
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $RepoRoot

function Invoke-Native([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Program $($Arguments -join ' ')" }
}
function Test-Python([string]$Program, [string[]]$Prefix) {
    try {
        $result = & $Program @Prefix -c "import struct,sys; print(f'{sys.version_info.major}.{sys.version_info.minor}|{struct.calcsize(chr(80))*8}')" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $result) { return $false }
        $parts = "$result".Trim().Split('|')
        return ([version]$parts[0] -ge [version]'3.11' -and [int]$parts[1] -eq 64)
    } catch { return $false }
}
function Find-Python {
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python -and (Test-Python $python.Source @())) { return @{ Program=$python.Source; Prefix=@() } }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher -and (Test-Python $launcher.Source @('-3.11'))) { return @{ Program=$launcher.Source; Prefix=@('-3.11') } }
    throw 'Python 3.11+ 64-bit was not found. Install it and enable python.exe or py.exe.'
}
function Ensure-Dir([string]$Relative) {
    $path = Join-Path $RepoRoot $Relative
    if (-not (Test-Path -LiteralPath $path)) { New-Item -ItemType Directory -Path $path | Out-Null }
}
function Copy-Template([string]$SourceRelative, [string]$DestinationRelative) {
    $source = Join-Path $RepoRoot $SourceRelative
    $destination = Join-Path $RepoRoot $DestinationRelative
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing template: $SourceRelative" }
    if (-not (Test-Path -LiteralPath $destination)) {
        Copy-Item -LiteralPath $source -Destination $destination
        Write-Host "created $DestinationRelative"
    }
}

Write-Host "==> V71 R4F repository: $RepoRoot"
foreach ($directory in @('var','output','artifacts','var/a_share/cache','var/a_share/state','var/a_share/runtime','delivery/data/a_share/kline_cache')) { Ensure-Dir $directory }
Copy-Template 'rust_core/config/mt5_sync.local.template.json' 'rust_core/config/mt5_sync.local.json'
Copy-Template 'rust_core/config/a_share_production.local.template.json' 'rust_core/config/a_share_production.local.json'
Copy-Template 'config/telegram.local.template.json' 'config/telegram.local.json'

$pythonPrefix = @()
$venvPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not $SkipPip) {
    $basePython = Find-Python
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        Invoke-Native $basePython.Program (@($basePython.Prefix) + @('-m','venv',(Join-Path $RepoRoot '.venv')))
    }
    if (-not (Test-Python $venvPython @())) { throw "Invalid virtual environment Python: $venvPython" }
    Invoke-Native $venvPython @('-m','pip','install','--upgrade','pip')
    $editable = if ($Dev) { "$RepoRoot\delivery[dev]" } else { "$RepoRoot\delivery" }
    $minor = & $venvPython -c 'import sys; print(sys.version_info.major,sys.version_info.minor,sep=chr(46))'
    if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect virtual environment Python.' }
    if ("$minor".Trim() -eq '3.11') {
        Invoke-Native $venvPython @('-m','pip','install','-c',(Join-Path $RepoRoot 'constraints-windows-py311.txt'),'-e',$editable)
    } else {
        Write-Warning 'Runtime dependency constraints were verified on Python 3.11; this interpreter uses dependency resolution from pyproject.toml.'
        Invoke-Native $venvPython @('-m','pip','install','-e',$editable)
    }
} elseif (-not (Test-Python $venvPython @())) {
    $fallback = Find-Python
    $venvPython = $fallback.Program
    $pythonPrefix = @($fallback.Prefix)
}

if ($BuildRust) {
    $rustup = Get-Command rustup.exe -ErrorAction SilentlyContinue
    if (-not $rustup) { throw 'rustup.exe not found. Install Rust and Visual Studio C++ Build Tools.' }
    $installed = & $rustup.Source toolchain list
    if ($LASTEXITCODE -ne 0) { throw 'Cannot list Rust toolchains.' }
    if (-not ($installed | Where-Object { $_ -like "$RustToolchain*" })) {
        Invoke-Native $rustup.Source @('toolchain','install',$RustToolchain,'--profile','minimal')
    }
    if ($RustToolchain -like '*-gnu' -and (-not (Get-Command gcc.exe -ErrorAction SilentlyContinue) -or -not (Get-Command dlltool.exe -ErrorAction SilentlyContinue))) {
        throw 'GNU toolchain requires MSYS2 MinGW64 gcc.exe and dlltool.exe on PATH. Use MSVC with C++ Build Tools, or add your MSYS2 mingw64/bin directory to this shell PATH.'
    }
    Invoke-Native $rustup.Source @('run',$RustToolchain,'cargo','build','--manifest-path',(Join-Path $RepoRoot 'rust_core\Cargo.toml'),'-p','chan-core-tools','--bins','--release','--locked','--target-dir',(Join-Path $RepoRoot 'rust_core\target'))
}
Invoke-Native $venvPython (@($pythonPrefix) + @((Join-Path $RepoRoot 'scripts\verify_clone.py')))
Write-Host ''
Write-Host 'V71 R4F bootstrap complete. No broker connection or MT5 synchronization was started.'
Write-Host 'Fixed 18-symbol preflight: set MT5_PREFLIGHT_ONLY=1, then run_mt5_sync_18_once.cmd'
Write-Host 'Install/compile indicators only after reviewing delivery\mql and docs\QUICKSTART.md.'
