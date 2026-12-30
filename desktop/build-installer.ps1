$ErrorActionPreference = "Stop"
$publishScript = Join-Path $PSScriptRoot "publish.ps1"
$installerScript = Join-Path $PSScriptRoot "installer\YAGODKA-OTA.iss"

& $publishScript -Runtime "win-x64" -Configuration "Release"
if ($LASTEXITCODE -ne 0) {
    throw "Desktop publish failed."
}

$isccPath = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
if (-not $isccPath) {
    $candidate = Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"
    if (Test-Path $candidate) { $isccPath = $candidate }
}
if (-not $isccPath -and ${env:ProgramFiles(x86)}) {
    $candidate = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\\ISCC.exe"
    if (Test-Path $candidate) { $isccPath = $candidate }
}
if (-not $isccPath) {
    throw "Inno Setup 6 is required. Install it, then ensure ISCC.exe is on PATH or in Program Files."
}

& $isccPath $installerScript
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed with exit code $LASTEXITCODE"
}

Write-Host "YAGODKA OTA installer is ready under desktop\artifacts\installer." -ForegroundColor Green
