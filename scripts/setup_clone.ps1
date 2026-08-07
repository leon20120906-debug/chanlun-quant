#Requires -Version 5.1
<#
.SYNOPSIS
  Bootstrap a fresh clone of chan.py_ver8 for local development / smoke use.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_clone.ps1
  powershell -ExecutionPolicy Bypass -File scripts\setup_clone.ps1 -BuildRust
#>
[CmdletBinding()]
param(
    [switch]$BuildRust,
    [switch]$SkipPip,
    [switch]$RunTests
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $RepoRoot
Write-Host "==> repo: $RepoRoot"

function Ensure-Dir([string]$Rel) {
    $p = Join-Path $RepoRoot $Rel
    if (-not (Test-Path $p)) { New-Item -ItemType Directory -Path $p | Out-Null }
    $keep = Join-Path $p '.gitkeep'
    if (-not (Test-Path $keep)) { Set-Content $keep '' -Encoding utf8 }
}

Write-Host '==> runtime directories'
foreach ($d in @(
        'var', 'output', 'artifacts',
        'var/a_share/cache', 'var/a_share/state', 'var/a_share/runtime',
        'delivery/data/a_share/kline_cache'
    )) { Ensure-Dir $d }

function Copy-Template([string]$TemplateRel, [string]$DestRel) {
    $src = Join-Path $RepoRoot $TemplateRel
    $dst = Join-Path $RepoRoot $DestRel
    if (-not (Test-Path $src)) {
        Write-Warning "template missing: $TemplateRel"
        return
    }
    if (Test-Path $dst) {
        Write-Host "    keep existing $DestRel"
        return
    }
    Copy-Item $src $dst
    Write-Host "    created $DestRel (from template)"
}

Write-Host '==> local config templates (no secrets committed)'
Copy-Template 'rust_core/config/mt5_sync.local.template.json' 'rust_core/config/mt5_sync.local.json'
Copy-Template 'delivery/config/mt5_sync.local.template.json' 'delivery/config/mt5_sync.local.json'
Copy-Template 'rust_core/config/a_share_production.local.template.json' 'rust_core/config/a_share_production.local.json'
Copy-Template 'config/telegram.local.template.json' 'config/telegram.local.json'

if (-not $SkipPip) {
    Write-Host '==> pip install'
    python -m pip install --upgrade pip
    python -m pip install -r (Join-Path $RepoRoot 'requirements.txt')
}

Write-Host '==> import smoke'
$env:PYTHONPATH = @(
    (Join-Path $RepoRoot 'delivery\src'),
    (Join-Path $RepoRoot 'rust_core\src'),
    (Join-Path $RepoRoot 'scripts')
) -join ';'
python -c @"
from _paths import REPO_ROOT, DELIVERY_SRC, RUST_CORE_ROOT, add_project_paths
add_project_paths()
import chan_recursive_engine
import mt5_sync_engine
print('OK', REPO_ROOT)
print('delivery', DELIVERY_SRC)
print('rust', RUST_CORE_ROOT)
"@

if ($BuildRust) {
    Write-Host '==> cargo build (release bins)'
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        throw 'cargo not found. Install Rust from https://rustup.rs then re-run with -BuildRust'
    }
    cargo build --manifest-path (Join-Path $RepoRoot 'rust_core\Cargo.toml') --workspace --bins --release
}

if ($RunTests) {
    Write-Host '==> focused pytest (offline)'
    python -m pytest -q `
        tests/test_mt5_indicator_startup_contract.py `
        delivery/tests/test_json_contract.py `
        delivery/tests/test_sidepath_periodic_integration.py `
        delivery/tests/test_sidepath_mt5_indicator.py `
        delivery/tests/test_same_level_sidepath_contracts.py
}

Write-Host ''
Write-Host 'Bootstrap complete.'
Write-Host 'Next:'
Write-Host '  1) Edit rust_core/config/mt5_sync.local.json (symbols / mt5_files_dir)'
Write-Host '  2) cargo build --manifest-path rust_core\Cargo.toml --workspace --bins --release'
Write-Host '  3) python scripts\mt5\smoke_sync_once.py --symbol EURUSD --base-level 1M --days 3'
Write-Host 'Docs: README.md  and  docs/QUICKSTART.md'
