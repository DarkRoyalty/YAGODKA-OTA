param(
    [Parameter(Mandatory = $true)]
    [string[]]$Path
)

$ErrorActionPreference = "Stop"
$pfxBase64 = [Environment]::GetEnvironmentVariable("YAGODKA_CODESIGN_PFX_BASE64")
$pfxPassword = [Environment]::GetEnvironmentVariable("YAGODKA_CODESIGN_PFX_PASSWORD")

if ([string]::IsNullOrWhiteSpace($pfxBase64) -or [string]::IsNullOrWhiteSpace($pfxPassword)) {
    throw "Code signing is not configured. Set YAGODKA_CODESIGN_PFX_BASE64 and YAGODKA_CODESIGN_PFX_PASSWORD in the process environment."
}

$signtool = (Get-Command signtool.exe -ErrorAction SilentlyContinue).Source
if (-not $signtool) {
    $programFilesX86 = [Environment]::GetEnvironmentVariable("ProgramFiles(x86)")
    $kitsRoot = if ($programFilesX86) { Join-Path $programFilesX86 "Windows Kits\10\bin" } else { $null }
    if ($kitsRoot -and (Test-Path $kitsRoot)) {
        $candidate = Get-ChildItem $kitsRoot -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\x64\\signtool\.exe$" } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($candidate) { $signtool = $candidate.FullName }
    }
}
if (-not $signtool) {
    throw "Windows SDK SignTool was not found. Install the Windows 10/11 SDK."
}

$tempPfx = Join-Path ([IO.Path]::GetTempPath()) ("yagodka-codesign-" + [guid]::NewGuid().ToString("N") + ".pfx")
try {
    [IO.File]::WriteAllBytes($tempPfx, [Convert]::FromBase64String($pfxBase64))
    foreach ($item in $Path) {
        $fullPath = [IO.Path]::GetFullPath($item)
        if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
            throw "Signing target does not exist: $fullPath"
        }

        & $signtool sign /fd SHA256 /td SHA256 /tr "http://timestamp.digicert.com" /f $tempPfx /p $pfxPassword $fullPath
        if ($LASTEXITCODE -ne 0) { throw "Authenticode signing failed for $fullPath (exit $LASTEXITCODE)." }

        & $signtool verify /pa /v $fullPath
        if ($LASTEXITCODE -ne 0) { throw "Authenticode signature verification failed for $fullPath (exit $LASTEXITCODE)." }
        Write-Host "Authenticode signature verified: $fullPath" -ForegroundColor Green
    }
}
finally {
    if (Test-Path -LiteralPath $tempPfx) { Remove-Item -LiteralPath $tempPfx -Force }
    $pfxBase64 = $null
    $pfxPassword = $null
}
