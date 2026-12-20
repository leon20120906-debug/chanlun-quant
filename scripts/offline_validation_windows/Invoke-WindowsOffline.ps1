[CmdletBinding(DefaultParameterSetName = 'Symbols')]
param(
    [Parameter(Mandatory)][string] $SourceRoot,
    [Parameter(Mandatory)][string] $SourceManifest,
    [Parameter(Mandatory)][string] $DatasetManifest,
    [Parameter(Mandatory)][string] $Tools,
    [Parameter(Mandatory)][string] $Profile,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string] $ProfileSha256,
    [Parameter(Mandatory)][string] $Output,
    [Parameter(Mandatory)][string] $Python,
    [Parameter(Mandatory, ParameterSetName = 'Symbols')][string[]] $Symbol,
    [Parameter(Mandatory, ParameterSetName = 'All')][switch] $All,
    [switch] $PreflightOnly,
    [switch] $RetryFailed,
    [switch] $Fresh
)

$ErrorActionPreference = 'Stop'
$runArgs = @(
    '-P', '-s', '-B', '-u', '-X', 'utf8',
    (Join-Path $PSScriptRoot 'windows_supervisor.py'),
    '--source-root', $SourceRoot,
    '--source-manifest', $SourceManifest,
    '--dataset-manifest', $DatasetManifest,
    '--tools', $Tools,
    '--profile', $Profile,
    '--profile-sha256', $ProfileSha256.ToLowerInvariant(),
    '--output', $Output
)
if ($All) {
    $runArgs += '--all'
} else {
    foreach ($name in $Symbol) { $runArgs += @('--symbol', $name) }
}
if ($PreflightOnly) { $runArgs += '--preflight-only' }
if ($RetryFailed) { $runArgs += '--retry-failed' }
if ($Fresh) { $runArgs += '--fresh' }

& $Python @runArgs
exit $LASTEXITCODE
