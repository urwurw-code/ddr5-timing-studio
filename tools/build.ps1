param(
    [switch]$SkipTests
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
$env:PYTHONPATH = Join-Path $Root "src"
$env:PYTHONUTF8 = "1"
$Version = (& python (Join-Path $PSScriptRoot "versioning.py") current).Trim()
& python (Join-Path $PSScriptRoot "versioning.py") prepare | Out-Null

if (-not $SkipTests) {
    $env:QT_QPA_PLATFORM = "offscreen"
    $env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
    python -m pytest -q -p no:cacheprovider
    if ($LASTEXITCODE -ne 0) { throw "Tests failed - build aborted." }
}

python -m PyInstaller --noconfirm --clean "DDR5TimingStudio.spec"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

$exe = Join-Path $Root "dist\DDR5TimingStudio\DDR5TimingStudio.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "EXE not found: $exe" }
Write-Host ("Built: {0} ({1:N1} MB)" -f $exe, ((Get-Item -LiteralPath $exe).Length / 1MB))

$readme = Join-Path $Root "docs\USER_GUIDE_RU.md"
$guideTarget = Join-Path $Root "dist\DDR5TimingStudio\README_RU.md"
if (Test-Path -LiteralPath $readme) { Copy-Item -LiteralPath $readme -Destination $guideTarget -Force }
foreach ($docName in @("CHECKSUM_NOTES.md", "KINGBANK_AGESA_FIX.md", "THEMES.md")) {
    $src = Join-Path $Root "docs\$docName"
    if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination (Join-Path $Root "dist\DDR5TimingStudio\$docName") -Force }
}
$shots = Join-Path $Root "docs\screenshots"
$shotsTarget = Join-Path $Root "dist\DDR5TimingStudio\screenshots"
if (Test-Path -LiteralPath $shots) {
    New-Item -ItemType Directory -Force -Path $shotsTarget | Out-Null
    Copy-Item -Path (Join-Path $shots "*") -Destination $shotsTarget -Force
}
$license = Join-Path $Root "LICENSE"
if (Test-Path -LiteralPath $license) { Copy-Item -LiteralPath $license -Destination (Join-Path $Root "dist\DDR5TimingStudio\LICENSE.txt") -Force }

$zip = Join-Path $Root "dist\DDR5TimingStudio_v${Version}_portable.zip"
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -LiteralPath (Join-Path $Root "dist\DDR5TimingStudio") -DestinationPath $zip -CompressionLevel Optimal
Write-Host ("Archive: {0} ({1:N1} MB)" -f $zip, ((Get-Item -LiteralPath $zip).Length / 1MB))
