param(
    [string]$PayloadZip = "",
    [string]$Version = ""
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
if (-not $Version) { $Version = (& python (Join-Path $PSScriptRoot "versioning.py") current).Trim() }
if (-not $PayloadZip) { $PayloadZip = Join-Path $Root "dist\DDR5TimingStudio_v${Version}_portable.zip" }
$PayloadZip = (Resolve-Path -LiteralPath $PayloadZip).Path
$hash = (Get-FileHash -LiteralPath $PayloadZip -Algorithm SHA256).Hash.ToLowerInvariant()
$tag = "$Version-" + $hash.Substring(0, 8)

$Work = Join-Path $Root ".build_onefile"
New-Item -ItemType Directory -Force -Path $Work | Out-Null
$template = Get-Content -LiteralPath (Join-Path $PSScriptRoot "OneFileStub.cs.template") -Raw -Encoding UTF8
$source = $template.Replace("__PAYLOAD_TAG__", $tag)
$source = $source.Replace("__VERSION__", $Version).Replace("__VERSION_FOUR__", $Version)
$cs = Join-Path $Work "OneFileStub.cs"
[System.IO.File]::WriteAllText($cs, $source, [System.Text.UTF8Encoding]::new($false))

$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $csc)) { throw "Compiler .NET Framework 4.x not found: $csc" }
$icon = Join-Path $Root "src\ddr5studio\assets\logo.ico"
$outDir = Join-Path $Root "dist"
$outFile = Join-Path $outDir "DDR5TimingStudio_$Version.exe"
$arguments = @(
    "/nologo",
    "/target:winexe",
    "/platform:x64",
    "/optimize+",
    "/out:$outFile",
    "/win32icon:$icon",
    "/r:System.dll",
    "/r:System.Core.dll",
    "/r:System.Windows.Forms.dll",
    "/r:System.IO.Compression.dll",
    "/r:System.IO.Compression.FileSystem.dll",
    "/resource:$PayloadZip,DDR5Payload.zip",
    $cs
)
& $csc @arguments
if ($LASTEXITCODE -ne 0) { throw "csc failed." }
if (-not (Test-Path -LiteralPath $outFile)) { throw "Output not found: $outFile" }
$size = (Get-Item -LiteralPath $outFile).Length
Write-Host ("Single EXE built: {0} ({1:N1} MB), payload={2}, tag={3}" -f $outFile, ($size / 1MB), (Split-Path $PayloadZip -Leaf), $tag)
