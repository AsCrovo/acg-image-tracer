<#
.SYNOPSIS
    One-click build script for ACG Image Tracer PC Windows Installer (Setup.exe).

.DESCRIPTION
    1. Reads APP_VERSION from pc-app/core/config.py.
    2. Packages AcgImageTracerPC.exe with PyInstaller (build_exe.py) into a staging dir.
    3. Audits the staged bundle to ensure no personal configs, API keys, DBs, or browser profiles exist.
    4. Runs AcgImageTracerPC.exe --smoke-test.
    5. Compiles pc-app/installer/acg_image_tracer.iss with Inno Setup (ISCC.exe).
    6. Removes old AcgImageTracerPC-*-setup.exe files from OutputDir (default: D:\orca\acg-image-tracer\dist)
       and places ONLY the latest Setup.exe there.
#>
[CmdletBinding()]
param(
    [switch]$SkipExeBuild,
    [switch]$RegenIcon,
    [string]$OutputDir = "",
    [string]$StagingDir = "",
    [switch]$KeepStaging
)

$ErrorActionPreference = "Stop"

$PcAppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $PcAppDir
if ([string]::IsNullOrWhiteSpace($OutputDir)) {
    $OutputDir = Join-Path $RepoRoot "dist"
}
if ([string]::IsNullOrWhiteSpace($StagingDir)) {
    $StagingDir = Join-Path $env:TEMP "acg-pc-installer-build"
}

$IssPath = Join-Path $PcAppDir "installer\acg_image_tracer.iss"
if (-not (Test-Path $IssPath)) {
    throw "Inno Setup script not found: $IssPath"
}

# 1. Resolve APP_VERSION from core/config.py
$VersionCmd = "import sys; sys.path.insert(0, r'$PcAppDir'); from core.config import APP_VERSION; print(APP_VERSION)"
$AppVersion = (& python -c $VersionCmd).Trim()
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($AppVersion)) {
    throw "Failed to read APP_VERSION from core/config.py"
}
Write-Host "==> Target version: v$AppVersion" -ForegroundColor Cyan

# 2. Locate Inno Setup compiler (ISCC.exe)
function Find-Iscc {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe",
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 7\ISCC.exe"),
        "C:\Program Files\Inno Setup 7\ISCC.exe"
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

$IsccPath = Find-Iscc
if (-not $IsccPath) {
    throw "ISCC.exe (Inno Setup) not found. Install via: winget install --id JRSoftware.InnoSetup -e --scope user"
}
Write-Host "==> Using ISCC: $IsccPath" -ForegroundColor Cyan

$StageDist = Join-Path $StagingDir "dist"
$StageOut = Join-Path $StagingDir "output"
$AppBundleDir = Join-Path $StageDist "AcgImageTracerPC"

try {
    if (-not $SkipExeBuild) {
        if (Test-Path $StagingDir) {
            Remove-Item -Path $StagingDir -Recurse -Force
        }
        New-Item -ItemType Directory -Force -Path $StageDist | Out-Null
        $BuildArgs = @((Join-Path $PcAppDir "build_exe.py"), "--distpath", $StageDist)
        if ($RegenIcon) { $BuildArgs += "--regen-icon" }
        Write-Host "==> Running PyInstaller build into $StageDist ..." -ForegroundColor Cyan
        & python @BuildArgs
        if ($LASTEXITCODE -ne 0) {
            throw "build_exe.py failed with exit code $LASTEXITCODE"
        }
    } else {
        if (-not (Test-Path $AppBundleDir)) {
            $FallbackBundle = Join-Path $PcAppDir "dist\AcgImageTracerPC"
            if (Test-Path $FallbackBundle) {
                $AppBundleDir = $FallbackBundle
            } else {
                throw "-SkipExeBuild specified, but no bundle found at $AppBundleDir or $FallbackBundle"
            }
        }
    }

    $ExePath = Join-Path $AppBundleDir "AcgImageTracerPC.exe"
    if (-not (Test-Path $ExePath)) {
        throw "Built executable missing: $ExePath"
    }

    # 3. Strict privacy audit
    Write-Host "==> Running privacy audit on $AppBundleDir ..." -ForegroundColor Cyan
    $ForbiddenFilePatterns = @(
        "^pc_config\.json$",
        "\.db$",
        "\.db-wal$",
        "\.db-shm$",
        "\.sqlite3?$",
        "^pc_app_error\.log$",
        "^\.env$"
    )
    $ForbiddenDirNames = @(
        "clipboard_cache",
        "browser_profile",
        "social_browser_profile",
        "ascii2d_browser_profile",
        "ascii2d_chrome_profile"
    )
    $Violations = @()
    Get-ChildItem -Path $AppBundleDir -Recurse -Force | ForEach-Object {
        $rel = $_.FullName.Substring($AppBundleDir.Length).TrimStart('\', '/')
        if ($_.PSIsContainer) {
            if ($ForbiddenDirNames -contains $_.Name.ToLowerInvariant()) {
                $Violations += "DIR: $rel"
            }
        } else {
            foreach ($pat in $ForbiddenFilePatterns) {
                if ($_.Name -match $pat) {
                    $Violations += "FILE: $rel"
                    break
                }
            }
        }
    }
    if ($Violations.Count -gt 0) {
        Write-Host "Privacy audit FAILED! Forbidden entries found:" -ForegroundColor Red
        $Violations | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
        throw "Aborting installer build due to privacy audit failure."
    }
    Write-Host "    Privacy audit passed (0 violations)." -ForegroundColor Green

    # 4. Smoke test packaged executable
    Write-Host "==> Running smoke test: $ExePath --smoke-test ..." -ForegroundColor Cyan
    $SmokeProc = Start-Process -FilePath $ExePath -ArgumentList "--smoke-test" -Wait -PassThru -NoNewWindow
    if ($SmokeProc.ExitCode -ne 0) {
        throw "Smoke test failed with exit code $($SmokeProc.ExitCode)"
    }
    Write-Host "    Smoke test passed." -ForegroundColor Green

    # 5. Compile Inno Setup installer into staging output dir
    New-Item -ItemType Directory -Force -Path $StageOut | Out-Null
    $SetupFileName = "AcgImageTracerPC-v$AppVersion-win64-setup.exe"
    $StagedSetupPath = Join-Path $StageOut $SetupFileName

    Write-Host "==> Compiling installer $SetupFileName ..." -ForegroundColor Cyan
    & $IsccPath `
        "/DAppVersion=$AppVersion" `
        "/DSourceDir=$AppBundleDir" `
        "/DOutputDir=$StageOut" `
        $IssPath
    if ($LASTEXITCODE -ne 0) {
        throw "ISCC.exe failed with exit code $LASTEXITCODE"
    }
    if (-not (Test-Path $StagedSetupPath)) {
        throw "Expected installer not generated: $StagedSetupPath"
    }
    $StagedSize = (Get-Item $StagedSetupPath).Length
    if ($StagedSize -lt 1MB) {
        throw "Generated installer is suspiciously small ($StagedSize bytes): $StagedSetupPath"
    }

    # 6. Move verified installer into fixed OutputDir, keeping ONLY the latest version
    New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
    Get-ChildItem -Path $OutputDir -Filter "AcgImageTracerPC-*-setup.exe" -File | ForEach-Object {
        Write-Host "    Removing old installer: $($_.FullName)" -ForegroundColor Yellow
        Remove-Item -Path $_.FullName -Force
    }
    $FinalSetupPath = Join-Path $OutputDir $SetupFileName
    Move-Item -Path $StagedSetupPath -Destination $FinalSetupPath -Force

    $FinalItem = Get-Item $FinalSetupPath
    $SizeMB = [math]::Round($FinalItem.Length / 1MB, 2)
    $Hash = (Get-FileHash -Path $FinalSetupPath -Algorithm SHA256).Hash.ToLowerInvariant()

    Write-Host ""
    Write-Host "==> Installer build succeeded!" -ForegroundColor Green
    Write-Host "    Path   : $($FinalItem.FullName)"
    Write-Host "    Size   : $($FinalItem.Length) bytes ($SizeMB MB)"
    Write-Host "    SHA256 : $Hash"
}
finally {
    if (-not $KeepStaging -and (Test-Path $StagingDir)) {
        Write-Host "==> Cleaning staging directory: $StagingDir" -ForegroundColor DarkGray
        Remove-Item -Path $StagingDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
