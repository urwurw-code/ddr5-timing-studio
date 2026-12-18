param(
    [switch]$SkipTests
)
# Automatic versioning: 2.2 -> 2.3 -> 2.4 -> ... (minor only, no patch).
# The first build uses VERSION as-is; each next successful build increments minor.
# Auto-increment never switches to major 3: set it manually only when requested.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
$version = (& python (Join-Path $PSScriptRoot "versioning.py") begin-build).Trim()
Write-Host "Build version: $version"
try {
    & (Join-Path $PSScriptRoot "build.ps1") -SkipTests:$SkipTests
    if ($LASTEXITCODE -ne 0) { throw "build.ps1 failed." }
    & (Join-Path $PSScriptRoot "build_onefile.ps1") -Version $version
    if ($LASTEXITCODE -ne 0) { throw "build_onefile.ps1 failed." }
    & python (Join-Path $PSScriptRoot "versioning.py") finish-build $version
    if ($LASTEXITCODE -ne 0) { throw "Could not record the built version." }
    Write-Host "Built: dist\DDR5TimingStudio_$version.exe"
} catch {
    Write-Error $_
    exit 1
}
