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

dotnet publish $project -c $Configuration -r $Runtime --self-contained true -p:PublishSingleFile=true -o $output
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
