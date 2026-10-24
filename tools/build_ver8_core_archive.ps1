[CmdletBinding()]
param(
    [string]$SourceRoot,
    [string]$OutputPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($SourceRoot)) {
    $SourceRoot = Split-Path -Parent $PSScriptRoot
}
if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $OutputPath = Join-Path (Split-Path -Parent $PSScriptRoot) 'chan_py_ver8_core_20260904.zip'
}

$sourceInfo = Get-Item -LiteralPath $SourceRoot -Force
if (-not $sourceInfo.PSIsContainer) {
    throw "SourceRoot is not a directory: $SourceRoot"
}
$sourceRootFull = $sourceInfo.FullName.TrimEnd('\', '/')
$outputFull = [System.IO.Path]::GetFullPath($OutputPath)
$outputParent = Split-Path -Parent $outputFull
if (-not (Test-Path -LiteralPath $outputParent -PathType Container)) {
    throw "Output directory does not exist: $outputParent"
}

$includeRoots = @(
    'README.md',
    'LICENSE',
    'VERSION',
    'requirements.txt',
    'pytest.ini',
    '.gitignore',
    '.gitattributes',
    'CONTRIBUTING.md',
    'ACKNOWLEDGMENTS.md',
    '.github',
    'config',
    'tools',
    'docs',
    'delivery',
    'rust_core',
    'scripts',
    'tests'
)

$excludePatterns = @(
    'output/',
    'var/',
    'artifacts/',
    'archive/',
    'rengong/',
    '.git/',
    '.head_diagnostic*/',
    '.learnings/',
    'rust_core/target/',
    'delivery/artifacts/',
    'delivery/src/*.egg-info/**',
    '**/__pycache__/**',
    '**/.pytest_cache/**',
    '**/*.pyc',
    '**/*.pyo',
    '**/*.ex5',
    '**/*.local.json',
    'temporary files (*.tmp, *.bak, *.swp, *~)'
)

function Get-RelativeArchivePath {
    param(
        [Parameter(Mandatory = $true)][System.IO.FileInfo]$File,
        [Parameter(Mandatory = $true)][string]$Root
    )

    $fullName = $File.FullName
    if (-not $fullName.StartsWith($Root, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "File is outside SourceRoot: $fullName"
    }
    $relative = $fullName.Substring($Root.Length) -replace '^[\\/]+', ''
    return ($relative -replace '\\', '/')
}

function Test-ExcludedArchivePath {
    param([Parameter(Mandatory = $true)][string]$EntryName)

    $normalized = $EntryName.TrimStart('/')
    $parts = @($normalized.Split('/'))
    $leaf = $parts[-1]

    if ($parts -contains '__pycache__' -or $parts -contains '.pytest_cache' -or $parts -contains 'target') {
        return $true
    }
    if ($parts -contains 'artifacts' -or $parts -contains 'archive' -or $parts -contains 'output' -or $parts -contains 'var' -or $parts -contains 'rengong' -or $parts -contains '.git' -or $parts -contains '.learnings') {
        return $true
    }
    if (@($parts | Where-Object { $_ -like '.head_diagnostic*' }).Count -gt 0) {
        return $true
    }
    if ($normalized -match '^delivery/src/[^/]+\.egg-info(?:/|$)') {
        return $true
    }
    if ($leaf -match '(?i)\.(?:pyc|pyo|ex5|local\.json)$') {
        return $true
    }
    if ($leaf -match '(?i)\.(?:tmp|bak|swp)$' -or $leaf -match '~$') {
        return $true
    }
    return $false
}

$fileByEntry = @{}
foreach ($rootEntry in $includeRoots) {
    $candidate = Join-Path $sourceRootFull $rootEntry
    if (-not (Test-Path -LiteralPath $candidate)) {
        throw "Required include root is missing: $rootEntry"
    }

    $candidateInfo = Get-Item -LiteralPath $candidate -Force
    if ($candidateInfo.PSIsContainer) {
        $children = @(Get-ChildItem -LiteralPath $candidateInfo.FullName -Recurse -Force -File)
        foreach ($child in $children) {
            if (($child.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                continue
            }
            $entryName = Get-RelativeArchivePath -File $child -Root $sourceRootFull
            if (Test-ExcludedArchivePath -EntryName $entryName) {
                continue
            }
            if ($fileByEntry.ContainsKey($entryName)) {
                throw "Duplicate archive path: $entryName"
            }
            $fileByEntry[$entryName] = $child
        }
    }
    else {
        if (($candidateInfo.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Required include root is a reparse point: $rootEntry"
        }
        $entryName = Get-RelativeArchivePath -File $candidateInfo -Root $sourceRootFull
        if (-not (Test-ExcludedArchivePath -EntryName $entryName)) {
            if ($fileByEntry.ContainsKey($entryName)) {
                throw "Duplicate archive path: $entryName"
            }
            $fileByEntry[$entryName] = $candidateInfo
        }
    }
}

$payloadFiles = @($fileByEntry.GetEnumerator() | Sort-Object Name | ForEach-Object { $_.Value })
if ($payloadFiles.Count -eq 0) {
    throw 'No payload files were selected'
}

$gitSummary = [ordered]@{
    available = $false
    head = $null
    dirty = $null
    status_entry_count = 0
    status_counts = [ordered]@{}
    status_sample = @()
}
$gitCommand = Get-Command git.exe -ErrorAction SilentlyContinue
if ($null -ne $gitCommand) {
    $gitSafeDirectory = "safe.directory=$($sourceRootFull -replace '\\', '/')"
    $headOutput = @(& $gitCommand.Source -c $gitSafeDirectory -C $sourceRootFull rev-parse --verify HEAD 2>$null)
    $headExitCode = $LASTEXITCODE
    $statusOutput = @(& $gitCommand.Source -c $gitSafeDirectory -C $sourceRootFull status --short --untracked-files=normal 2>$null)
    $statusExitCode = $LASTEXITCODE
    if ($headExitCode -eq 0 -and $statusExitCode -eq 0) {
        $gitSummary.available = $true
        if ($headOutput.Count -gt 0) {
            $gitSummary.head = [string]$headOutput[0].Trim()
        }
        $gitSummary.status_entry_count = $statusOutput.Count
        $gitSummary.dirty = ($statusOutput.Count -gt 0)
        foreach ($statusLine in $statusOutput) {
            $statusCode = if ($statusLine.Length -ge 2) { $statusLine.Substring(0, 2) } else { $statusLine }
            $statusCode = $statusCode.Trim()
            if ([string]::IsNullOrWhiteSpace($statusCode)) {
                $statusCode = '??'
            }
            if (-not $gitSummary.status_counts.Contains($statusCode)) {
                $gitSummary.status_counts[$statusCode] = 0
            }
            $gitSummary.status_counts[$statusCode]++
        }
        $gitSummary.status_sample = @($statusOutput | Select-Object -First 20)
    }
}

$fileRecords = @()
foreach ($payloadFile in $payloadFiles) {
    $entryName = Get-RelativeArchivePath -File $payloadFile -Root $sourceRootFull
    $fileHash = (Get-FileHash -LiteralPath $payloadFile.FullName -Algorithm SHA256).Hash.ToUpperInvariant()
    $fileRecords += [pscustomobject][ordered]@{
        path = $entryName
        size_bytes = [int64]$payloadFile.Length
        sha256 = $fileHash
    }
}

$payloadBytes = [int64](($fileRecords | ForEach-Object { [int64]$_.size_bytes } | Measure-Object -Sum).Sum)
$manifest = [ordered]@{
    schema_version = 1
    generated_at_utc = (Get-Date).ToUniversalTime().ToString('o', [System.Globalization.CultureInfo]::InvariantCulture)
    source_root = $sourceRootFull
    package_type = 'core_engineering_snapshot'
    include_roots = $includeRoots
    exclude_patterns = $excludePatterns
    git = $gitSummary
    manifest_file = 'CORE_PACKAGE_MANIFEST.json'
    manifest_is_excluded_from_file_hashes = $true
    file_count = $fileRecords.Count
    payload_bytes = $payloadBytes
    files = $fileRecords
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$manifestJson = $manifest | ConvertTo-Json -Depth 8
$manifestBytes = $utf8NoBom.GetBytes($manifestJson + [Environment]::NewLine)

$tempPath = "$outputFull.$([Guid]::NewGuid().ToString('N')).tmp.zip"
$backupPath = "$outputFull.$([Guid]::NewGuid().ToString('N')).replace.bak"
$tempRootFull = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath()).TrimEnd('\', '/')
$stagePath = Join-Path $tempRootFull ("chan_py_ver8_core_stage_" + [Guid]::NewGuid().ToString('N'))
$stageCreated = $false
$tempZipCreated = $false
try {
    New-Item -ItemType Directory -Path $stagePath -Force | Out-Null
    $stageCreated = $true

    $manifestStagePath = Join-Path $stagePath 'CORE_PACKAGE_MANIFEST.json'
    [System.IO.File]::WriteAllText($manifestStagePath, $manifestJson + [Environment]::NewLine, $utf8NoBom)

    foreach ($payloadFile in $payloadFiles) {
        $entryName = Get-RelativeArchivePath -File $payloadFile -Root $sourceRootFull
        $stageFilePath = Join-Path $stagePath ($entryName -replace '/', [System.IO.Path]::DirectorySeparatorChar)
        $stageFileParent = Split-Path -Parent $stageFilePath
        if (-not (Test-Path -LiteralPath $stageFileParent -PathType Container)) {
            New-Item -ItemType Directory -Path $stageFileParent -Force | Out-Null
        }
        Copy-Item -LiteralPath $payloadFile.FullName -Destination $stageFilePath -Force
    }

    $stageTopLevelPaths = @(Get-ChildItem -LiteralPath $stagePath -Force | Select-Object -ExpandProperty FullName)
    if ($stageTopLevelPaths.Count -eq 0) {
        throw 'Staging directory is empty'
    }
    $tempZipCreated = $true
    Compress-Archive -Path $stageTopLevelPaths -DestinationPath $tempPath -CompressionLevel Optimal -Force
    if (-not (Test-Path -LiteralPath $tempPath -PathType Leaf)) {
        throw 'Compress-Archive did not create the temporary ZIP'
    }

    if (Test-Path -LiteralPath $outputFull -PathType Leaf) {
        if (Test-Path -LiteralPath $backupPath) {
            throw "Refusing to overwrite an existing replacement backup: $backupPath"
        }
        [System.IO.File]::Replace([string]$tempPath, [string]$outputFull, [string]$backupPath, $true)
        if (Test-Path -LiteralPath $backupPath) {
            Remove-Item -LiteralPath $backupPath -Force
        }
    }
    else {
        [System.IO.File]::Move($tempPath, $outputFull)
    }
    $tempZipCreated = $false
}
finally {
    if ($stageCreated) {
        $stageFullForCleanup = [System.IO.Path]::GetFullPath($stagePath).TrimEnd('\', '/')
        $safeStagePrefix = $tempRootFull + [System.IO.Path]::DirectorySeparatorChar
        if (-not $stageFullForCleanup.StartsWith($safeStagePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing to remove staging path outside the temporary root: $stageFullForCleanup"
        }
        if (Test-Path -LiteralPath $stageFullForCleanup) {
            Remove-Item -LiteralPath $stageFullForCleanup -Recurse -Force
        }
    }
    if ($tempZipCreated -and (Test-Path -LiteralPath $tempPath)) {
        Remove-Item -LiteralPath $tempPath -Force
    }
    if (Test-Path -LiteralPath $backupPath) {
        Remove-Item -LiteralPath $backupPath -Force
    }
}

$archiveInfo = Get-Item -LiteralPath $outputFull -Force
$archiveHash = (Get-FileHash -LiteralPath $outputFull -Algorithm SHA256).Hash.ToUpperInvariant()
Write-Output ('ARCHIVE=' + $outputFull)
Write-Output ('FILE_COUNT=' + $fileRecords.Count)
Write-Output ('PAYLOAD_BYTES=' + $payloadBytes)
Write-Output ('SIZE_BYTES=' + $archiveInfo.Length)
Write-Output ('SHA256=' + $archiveHash)
