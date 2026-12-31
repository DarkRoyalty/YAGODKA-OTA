$ErrorActionPreference = "Stop"
$publishScript = Join-Path $PSScriptRoot "publish.ps1"
$projectFile = Join-Path $PSScriptRoot "Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj"
$installerScript = Join-Path $PSScriptRoot "installer\YAGODKA-OTA.iss"

[xml]$projectXml = Get-Content -LiteralPath $projectFile -Raw
$defaultVersion = $projectXml.Project.PropertyGroup |
    Where-Object { $_.Version } |
    Select-Object -First 1 -ExpandProperty Version
$appVersion = if ($env:OTA_BUILD_VERSION) { $env:OTA_BUILD_VERSION } else { $defaultVersion }
if ($appVersion -notmatch '^\d+\.\d+\.\d+
if ([string]::IsNullOrWhiteSpace($appVersion)) {
    throw "The desktop project version is missing from the project file."
}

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
    $candidate = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
    if (Test-Path $candidate) { $isccPath = $candidate }
}
if (-not $isccPath) {
    throw "Inno Setup 6 is required. Install it, then ensure ISCC.exe is on PATH or in Program Files."
}

& $isccPath "/DAppVersion=$appVersion" $installerScript
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed with exit code $LASTEXITCODE"
}

if ($env:YAGODKA_CODESIGN_PFX_BASE64 -and $env:YAGODKA_CODESIGN_PFX_PASSWORD -and $env:YAGODKA_CODESIGN_CERT_THUMBPRINT) {
    $installer = Join-Path $PSScriptRoot "artifacts\installer\YAGODKA-OTA-Setup-x64.exe"
    & (Join-Path $PSScriptRoot "sign-artifacts.ps1") -Path $installer
    if ($LASTEXITCODE -ne 0) { throw "Installer Authenticode signing failed." }
} else {
    Write-Warning "Code signing is not configured; the installer will remain unsigned."
}

Write-Host "YAGODKA OTA installer is ready under desktop\artifacts\installer." -ForegroundColor Green
) {
    throw "OTA_BUILD_VERSION must be a stable three-part version such as 1.2.3."
}
$env:OTA_BUILD_VERSION = $appVersion
if ([string]::IsNullOrWhiteSpace($appVersion)) {
    throw "The desktop project version is missing from the project file."
}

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
    $candidate = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
    if (Test-Path $candidate) { $isccPath = $candidate }
}
if (-not $isccPath) {
    throw "Inno Setup 6 is required. Install it, then ensure ISCC.exe is on PATH or in Program Files."
}

& $isccPath "/DAppVersion=$appVersion" $installerScript
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed with exit code $LASTEXITCODE"
}

if ($env:YAGODKA_CODESIGN_PFX_BASE64 -and $env:YAGODKA_CODESIGN_PFX_PASSWORD -and $env:YAGODKA_CODESIGN_CERT_THUMBPRINT) {
    $installer = Join-Path $PSScriptRoot "artifacts\installer\YAGODKA-OTA-Setup-x64.exe"
    & (Join-Path $PSScriptRoot "sign-artifacts.ps1") -Path $installer
    if ($LASTEXITCODE -ne 0) { throw "Installer Authenticode signing failed." }
} else {
    Write-Warning "Code signing is not configured; the installer will remain unsigned."
}

Write-Host "YAGODKA OTA installer is ready under desktop\artifacts\installer." -ForegroundColor Green
