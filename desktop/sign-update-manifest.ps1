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

$pfxBytes = $null
$certificate = $null
$rsa = $null
try {
    try {
        $pfxBytes = [Convert]::FromBase64String($env:YAGODKA_CODESIGN_PFX_BASE64)
    }
    catch {
        throw "The supplied code-signing PFX value is not valid Base64."
    }
    if ($pfxBytes.Length -lt 1 -or $pfxBytes.Length -gt 10485760) {
        throw "The supplied code-signing PFX has an invalid size."
    }

    # Import directly from memory. Never write the private-key container to disk.
    $certificate = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
        $pfxBytes,
        $env:YAGODKA_CODESIGN_PFX_PASSWORD,
        [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet
    )

    $actualThumbprint = & $normalize $certificate.Thumbprint
    if (-not [string]::Equals($actualThumbprint, $expectedThumbprint, [StringComparison]::Ordinal)) {
        throw "The supplied PFX does not match the pinned update publisher certificate."
    }

    $now = [DateTime]::UtcNow
    if ($now -lt $certificate.NotBefore.ToUniversalTime() -or $now -gt $certificate.NotAfter.ToUniversalTime()) {
        throw "The manifest-signing certificate is outside its validity period."
    }

    $keyUsage = $certificate.Extensions | Where-Object { $_ -is [System.Security.Cryptography.X509Certificates.X509KeyUsageExtension] } | Select-Object -First 1
    if ($null -ne $keyUsage -and -not ($keyUsage.KeyUsages -band [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::DigitalSignature)) {
        throw "The manifest-signing certificate does not permit digital signatures."
    }

    $enhancedKeyUsage = $certificate.Extensions | Where-Object { $_ -is [System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension] } | Select-Object -First 1
    if ($null -ne $enhancedKeyUsage) {
        $hasCodeSigningEku = $false
        foreach ($oid in $enhancedKeyUsage.EnhancedKeyUsages) {
            if ($oid.Value -eq "1.3.6.1.5.5.7.3.3") { $hasCodeSigningEku = $true; break }
        }
        if (-not $hasCodeSigningEku) {
            throw "The manifest-signing certificate is not valid for code signing."
        }
    }

    $rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($certificate)
    if ($null -eq $rsa) {
        throw "The manifest-signing certificate does not contain an RSA private key."
    }
    if ($rsa.KeySize -lt 2048) {
        throw "The manifest-signing RSA key must be at least 2048 bits."
    }

    $resolvedManifestPath = (Resolve-Path -LiteralPath $ManifestPath).Path
    $bytes = [System.IO.File]::ReadAllBytes($resolvedManifestPath)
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
    $resolvedSignaturePath = [System.IO.Path]::GetFullPath($SignaturePath)
    [System.IO.File]::WriteAllText(
        $resolvedSignaturePath,
        [Convert]::ToBase64String($signature),
        [System.Text.Encoding]::ASCII
    )

    [PSCustomObject]@{
        ManifestPath = $resolvedManifestPath
        SignaturePath = $resolvedSignaturePath
        PublisherThumbprint = $actualThumbprint
        SignatureAlgorithm = "RSA-SHA256-PKCS1-v1_5"
        PrivateKeyPersistedToDisk = $false
    }
}
finally {
    if ($null -ne $rsa) { $rsa.Dispose() }
    if ($null -ne $certificate) { $certificate.Dispose() }
    if ($null -ne $pfxBytes) {
        [System.Security.Cryptography.CryptographicOperations]::ZeroMemory($pfxBytes)
    }
}
