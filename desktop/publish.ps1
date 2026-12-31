param(
    [ValidateSet("win-x64")]
    [string]$Runtime = "win-x64",
    [ValidateSet("Release", "Debug")]
    [string]$Configuration = "Release"
)

$ErrorActionPreference = "Stop"
$project = Join-Path $PSScriptRoot "Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj"
$output = Join-Path $PSScriptRoot "artifacts\$Runtime"

if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) {
    throw ".NET 10 SDK is required. Install it from https://dotnet.microsoft.com/download/dotnet/10.0"
}

$buildVersion = if ($env:OTA_BUILD_VERSION) { $env:OTA_BUILD_VERSION } else { "1.0.0" }
if ($buildVersion -notmatch '^\d+\.\d+\.\d+
$manifestPublicKey = if ($env:OTA_MANIFEST_PUBLIC_KEY_B64) { $env:OTA_MANIFEST_PUBLIC_KEY_B64 } else { "" }
$publisherThumbprint = if ($env:OTA_WINDOWS_PUBLISHER_THUMBPRINT) { $env:OTA_WINDOWS_PUBLISHER_THUMBPRINT } else { "" }
if ($env:YAGODKA_CODESIGN_CERT_THUMBPRINT -and $publisherThumbprint) {
    $signingPin = ($env:YAGODKA_CODESIGN_CERT_THUMBPRINT -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
    $updatePin = ($publisherThumbprint -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
    if ($signingPin -ne $updatePin) { throw "The Authenticode signing certificate and embedded update publisher pin do not match." }
}

dotnet publish $project -c $Configuration -r $Runtime --self-contained true -p:PublishSingleFile=true "-p:Version=$buildVersion" "-p:FileVersion=$fileVersion" "-p:AssemblyVersion=$fileVersion" "-p:OtaManifestKeyId=$manifestKeyId" "-p:OtaManifestPublicKeyBase64=$manifestPublicKey" "-p:OtaPublisherThumbprint=$publisherThumbprint" -o $output
if ($LASTEXITCODE -ne 0) {
    throw "Desktop publish failed with exit code $LASTEXITCODE"
}

$exe = Join-Path $output "YAGODKA OTA.exe"
if (-not (Test-Path $exe)) {
    throw "Publish completed but the expected executable was not found: $exe"
}

if ($env:YAGODKA_CODESIGN_PFX_BASE64 -and $env:YAGODKA_CODESIGN_PFX_PASSWORD -and $env:YAGODKA_CODESIGN_CERT_THUMBPRINT) {
    & (Join-Path $PSScriptRoot "sign-artifacts.ps1") -Path $exe
    if ($LASTEXITCODE -ne 0) { throw "Authenticode signing failed." }
} else {
    Write-Warning "Code signing is not configured; the EXE will remain unsigned."
}

Write-Host "YAGODKA OTA Desktop is ready: $exe" -ForegroundColor Green
) { throw "OTA_BUILD_VERSION must be a stable three-part version such as 1.2.3." }
$fileVersion = "$buildVersion.0"
$manifestKeyId = if ($env:OTA_MANIFEST_KEY_ID) { $env:OTA_MANIFEST_KEY_ID } else { "primary" }
$manifestPublicKey = if ($env:OTA_MANIFEST_PUBLIC_KEY_B64) { $env:OTA_MANIFEST_PUBLIC_KEY_B64 } else { "" }
$publisherThumbprint = if ($env:OTA_WINDOWS_PUBLISHER_THUMBPRINT) { $env:OTA_WINDOWS_PUBLISHER_THUMBPRINT } else { "" }

dotnet publish $project -c $Configuration -r $Runtime --self-contained true -p:PublishSingleFile=true "-p:OtaManifestKeyId=$manifestKeyId" "-p:OtaManifestPublicKeyBase64=$manifestPublicKey" "-p:OtaPublisherThumbprint=$publisherThumbprint" -o $output
if ($LASTEXITCODE -ne 0) {
    throw "Desktop publish failed with exit code $LASTEXITCODE"
}

$exe = Join-Path $output "YAGODKA OTA.exe"
if (-not (Test-Path $exe)) {
    throw "Publish completed but the expected executable was not found: $exe"
}

if ($env:YAGODKA_CODESIGN_PFX_BASE64 -and $env:YAGODKA_CODESIGN_PFX_PASSWORD -and $env:YAGODKA_CODESIGN_CERT_THUMBPRINT) {
    & (Join-Path $PSScriptRoot "sign-artifacts.ps1") -Path $exe
    if ($LASTEXITCODE -ne 0) { throw "Authenticode signing failed." }
} else {
    Write-Warning "Code signing is not configured; the EXE will remain unsigned."
}

Write-Host "YAGODKA OTA Desktop is ready: $exe" -ForegroundColor Green
