# Rebuild the x86 SpdRwBridge.exe from tools/upstream/SpdRwBridge.cs.
# Requires the upstream spdrwcore.dll and CPUIDAPI.dll in src/ddr5studio/assets/spdrw.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$assets = Join-Path $root "src\ddr5studio\assets\spdrw"
$csc = "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $csc)) {
    $csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
}
if (-not (Test-Path -LiteralPath $csc)) { throw "csc.exe (.NET Framework 4.x) not found." }
$core = Join-Path $assets "spdrwcore.dll"
if (-not (Test-Path -LiteralPath $core)) { throw "spdrwcore.dll not found: $core" }
& $csc /nologo /platform:x86 /optimize+ "/out:$assets\SpdRwBridge.exe" "/r:$core" (Join-Path $root "tools\upstream\SpdRwBridge.cs")
if ($LASTEXITCODE -ne 0) { throw "SpdRwBridge compilation failed." }
Write-Host "Built $assets\SpdRwBridge.exe"
