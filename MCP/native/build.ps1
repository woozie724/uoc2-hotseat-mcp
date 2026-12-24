param(
    [string]$Configuration = "Release"
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$project = Split-Path -Parent $here
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path -LiteralPath $vswhere)) {
    throw "Visual Studio installer vswhere.exe was not found."
}
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) {
    throw "No Visual Studio C++ x64 toolchain is installed."
}
$vcvars = Join-Path $vs "VC\Auxiliary\Build\vcvars64.bat"
$buildDir = Join-Path $here "build"
New-Item -ItemType Directory -Force -Path $buildDir | Out-Null

$source = Join-Path $here "bridge.cpp"
$object = Join-Path $buildDir "bridge.obj"
$dll = Join-Path $here "bridge.dll"
$command = @"
call "$vcvars" >nul
cl /nologo /std:c++17 /EHsc /O2 /MT /LD /DUNICODE /D_UNICODE "$source" /Fo"$object" /Fe"$dll" /link /INCREMENTAL:NO
"@
$batch = Join-Path $buildDir "build.cmd"
Set-Content -LiteralPath $batch -Value $command -Encoding ascii
& cmd.exe /d /c "`"$batch`""
if ($LASTEXITCODE -ne 0) {
    throw "bridge.dll compilation failed with exit code $LASTEXITCODE"
}
Write-Output "Built $dll"
