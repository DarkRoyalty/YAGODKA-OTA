[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateScript({ Test-Path -LiteralPath $_ -PathType Leaf })]
    [string]$ManifestPath,

    [string]$SignaturePath
)

$ErrorActionPreference = "Stop"
if (-not $env:YAGODKA_CODESIGN_PFX_BASE64 -or -not $env:YAGODKA_CODESIGN_PFX_PASSWORD) {
    throw "YAGODKA_CODESIGN_PFX_BASE64 and YAGODKA_CODESIGN_PFX_PASSWORD must be supplied by the protected release environment."
}
if (-not $env:YAGODKA_UPDATE_PUBLISHER_THUMBPRINT) {
    throw "YAGODKA_UPDATE_PUBLISHER_THUMBPRINT must pin the expected manifest-signing certificate."
}

$normalize = {
    param([string]$Value)
    return (($Value -replace '[^0-9A-Fa-f]', '').ToUpperInvariant())
}
$expectedThumbprint = & $normalize $env:YAGODKA_UPDATE_PUBLISHER_THUMBPRINT
if ($expectedThumbprint.Length -ne 40) {
    throw "The pinned publisher thumbprint must be a SHA-1 certificate thumbprint (40 hexadecimal characters)."
}

$tempPfx = Join-Path ([System.IO.Path]::GetTempPath()) ("yagodka-manifest-" + [guid]::NewGuid().ToString("N") + ".pfx")
try {
    [System.IO.File]::WriteAllBytes($tempPfx, [Convert]::FromBase64String($env:YAGODKA_CODESIGN_PFX_BASE64))
    $certificate = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
        $tempPfx,
        $env:YAGODKA_CODESIGN_PFX_PASSWORD,
        [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet
    )
    try {
        $actualThumbprint = & $normalize $certificate.Thumbprint
        if (-not [string]::Equals($actualThumbprint, $expectedThumbprint, [StringComparison]::Ordinal)) {
            throw "The supplied PFX does not match the pinned update publisher certificate."
        }
        $now = [DateTime]::UtcNow
        if ($now -lt $certificate.NotBefore.ToUniversalTime() -or $now -gt $certificate.NotAfter.ToUniversalTime()) {
            throw "The manifest-signing certificate is outside its validity period."
        }
        $rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($certificate)
        if ($null -eq $rsa) {
            throw "The manifest-signing certificate does not contain an RSA private key."
        }
        try {
            if ($rsa.KeySize -lt 2048) { throw "The manifest-signing RSA key must be at least 2048 bits." }
            $bytes = [System.IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $ManifestPath).Path)
            if ($bytes.Length -lt 1 -or $bytes.Length -gt 131072) {
                throw "Manifest size must be between 1 byte and 128 KiB."
            }
            $signature = $rsa.SignData(
                $bytes,
                [System.Security.Cryptography.HashAlgorithmName]::SHA256,
                [System.Security.Cryptography.RSASignaturePadding]::Pkcs1
            )
            if ([string]::IsNullOrWhiteSpace($SignaturePath)) {
                $SignaturePath = "$ManifestPath.sig"
            }
            [System.IO.File]::WriteAllText(
                $SignaturePath,
                [Convert]::ToBase64String($signature),
                [System.Text.Encoding]::ASCII
            )
            [PSCustomObject]@{
                ManifestPath = (Resolve-Path -LiteralPath $ManifestPath).Path
                SignaturePath = [System.IO.Path]::GetFullPath($SignaturePath)
                PublisherThumbprint = $actualThumbprint
                SignatureAlgorithm = "RSA-SHA256-PKCS1-v1_5"
            }
        }
        finally {
            $rsa.Dispose()
        }
    }
    finally {
        $certificate.Dispose()
    }
}
finally {
    if (Test-Path -LiteralPath $tempPfx) {
        Remove-Item -LiteralPath $tempPfx -Force
    }
}
