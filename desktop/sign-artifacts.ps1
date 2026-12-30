param(
    [Parameter(Mandatory = $true)]
    [string[]]$Path
)

$ErrorActionPreference = "Stop"
$pfxBase64 = [Environment]::GetEnvironmentVariable("YAGODKA_CODESIGN_PFX_BASE64")
$pfxPassword = [Environment]::GetEnvironmentVariable("YAGODKA_CODESIGN_PFX_PASSWORD")

$expectedThumbprint = [Environment]::GetEnvironmentVariable("YAGODKA_CODESIGN_CERT_THUMBPRINT")
if ([string]::IsNullOrWhiteSpace($pfxBase64) -or [string]::IsNullOrWhiteSpace($pfxPassword)) {
    throw "Code signing is not configured. Set YAGODKA_CODESIGN_PFX_BASE64 and YAGODKA_CODESIGN_PFX_PASSWORD in the process environment."
}
if ([string]::IsNullOrWhiteSpace($expectedThumbprint)) {
    throw "Set YAGODKA_CODESIGN_CERT_THUMBPRINT to pin the expected Authenticode publisher certificate."
}
$expectedThumbprint = ($expectedThumbprint -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
if ($expectedThumbprint.Length -ne 40) {
    throw "YAGODKA_CODESIGN_CERT_THUMBPRINT must contain exactly 40 hexadecimal characters."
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
$pfxBytes = $null
$certificate = $null
try {
    try { $pfxBytes = [Convert]::FromBase64String($pfxBase64) }
    catch { throw "The supplied code-signing PFX value is not valid Base64." }
    if ($pfxBytes.Length -lt 1 -or $pfxBytes.Length -gt 10485760) {
        throw "The supplied code-signing PFX has an invalid size."
    }
    $certificate = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
        $pfxBytes,
        $pfxPassword,
        [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet
    )
    $actualThumbprint = ($certificate.Thumbprint -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
    if (-not [string]::Equals($actualThumbprint, $expectedThumbprint, [StringComparison]::Ordinal)) {
        throw "The supplied PFX does not match the pinned Authenticode publisher certificate."
    }
    if (-not $certificate.HasPrivateKey) {
        throw "The pinned Authenticode certificate does not contain a private key."
    }
    $now = [DateTime]::UtcNow
    if ($now -lt $certificate.NotBefore.ToUniversalTime() -or $now -gt $certificate.NotAfter.ToUniversalTime()) {
        throw "The Authenticode publisher certificate is outside its validity period."
    }
    $keyUsage = $certificate.Extensions | Where-Object { $_ -is [System.Security.Cryptography.X509Certificates.X509KeyUsageExtension] } | Select-Object -First 1
    if ($null -ne $keyUsage -and -not ($keyUsage.KeyUsages -band [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::DigitalSignature)) {
        throw "The Authenticode publisher certificate does not permit digital signatures."
    }
    $enhancedKeyUsage = $certificate.Extensions | Where-Object { $_ -is [System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension] } | Select-Object -First 1
    if ($null -ne $enhancedKeyUsage) {
        $hasCodeSigningEku = $false
        foreach ($oid in $enhancedKeyUsage.EnhancedKeyUsages) {
            if ($oid.Value -eq "1.3.6.1.5.5.7.3.3") { $hasCodeSigningEku = $true; break }
        }
        if (-not $hasCodeSigningEku) {
            throw "The Authenticode publisher certificate is not valid for code signing."
        }
    }
    [IO.File]::WriteAllBytes($tempPfx, $pfxBytes)
    foreach ($item in $Path) {
        $fullPath = [IO.Path]::GetFullPath($item)
        if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
            throw "Signing target does not exist: $fullPath"
        }

        & $signtool sign /fd SHA256 /td SHA256 /tr "http://timestamp.digicert.com" /f $tempPfx /p $pfxPassword $fullPath
        if ($LASTEXITCODE -ne 0) { throw "Authenticode signing failed for $fullPath (exit $LASTEXITCODE)." }

        & $signtool verify /pa /v $fullPath
        if ($LASTEXITCODE -ne 0) { throw "Authenticode signature verification failed for $fullPath (exit $LASTEXITCODE)." }

        $signature = Get-AuthenticodeSignature -LiteralPath $fullPath
        if ($signature.Status -ne [System.Management.Automation.SignatureStatus]::Valid -or
            $null -eq $signature.SignerCertificate) {
            throw "Windows does not report a valid Authenticode signature for $fullPath."
        }
        $signedThumbprint = ($signature.SignerCertificate.Thumbprint -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
        if (-not [string]::Equals($signedThumbprint, $expectedThumbprint, [StringComparison]::Ordinal)) {
            throw "The signed artifact publisher does not match the pinned Authenticode certificate: $fullPath"
        }
        Write-Host "Pinned Authenticode publisher verified: $fullPath" -ForegroundColor Green
    }
}
finally {
    if ($null -ne $certificate) { $certificate.Dispose() }
    if ($null -ne $pfxBytes) {
        [System.Security.Cryptography.CryptographicOperations]::ZeroMemory($pfxBytes)
    }
    if (Test-Path -LiteralPath $tempPfx) { Remove-Item -LiteralPath $tempPfx -Force }
    $pfxBase64 = $null
    $pfxPassword = $null
    $expectedThumbprint = $null
}
