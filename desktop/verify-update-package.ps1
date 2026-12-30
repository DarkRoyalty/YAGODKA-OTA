[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateScript({ Test-Path -LiteralPath $_ -PathType Leaf })]
    [string]$Path,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9A-Fa-f]{64}$')]
    [string]$ExpectedSha256,

    [Parameter(Mandatory = $true)]
    [ValidateRange(1, 524288000)]
    [long]$ExpectedSizeBytes,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9A-Fa-f ]{40,59}$')]
    [string]$ExpectedPublisherThumbprint
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Get-NormalizedThumbprint([string]$Value) {
    return (($Value -replace '[^0-9A-Fa-f]', '').ToUpperInvariant())
}

try {
    $resolvedPath = (Resolve-Path -LiteralPath $Path -ErrorAction Stop).Path
    $file = Get-Item -LiteralPath $resolvedPath -Force
    if (($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw 'Package must not be a symbolic link or reparse-point file.'
    }
    if ($file.Length -ne $ExpectedSizeBytes) {
        throw "Package size mismatch. Expected $ExpectedSizeBytes bytes, got $($file.Length)."
    }

    $expectedHash = $ExpectedSha256.ToUpperInvariant()
    $hashBefore = (Get-FileHash -LiteralPath $resolvedPath -Algorithm SHA256).Hash
    if (-not [string]::Equals($hashBefore, $expectedHash, [StringComparison]::Ordinal)) {
        throw 'Package SHA-256 does not match the verified update manifest.'
    }

    $signature = Get-AuthenticodeSignature -LiteralPath $resolvedPath
    if ($signature.Status -ne [System.Management.Automation.SignatureStatus]::Valid) {
        throw "Authenticode signature is not valid: $($signature.Status) — $($signature.StatusMessage)"
    }
    if ($null -eq $signature.SignerCertificate) {
        throw 'Authenticode signer certificate is missing.'
    }

    $actualThumbprint = Get-NormalizedThumbprint $signature.SignerCertificate.Thumbprint
    $expectedThumbprint = Get-NormalizedThumbprint $ExpectedPublisherThumbprint
    if ($expectedThumbprint.Length -ne 40 -or $actualThumbprint.Length -ne 40 -or
        -not [string]::Equals($actualThumbprint, $expectedThumbprint, [StringComparison]::Ordinal)) {
        throw 'Authenticode signer thumbprint does not match the pinned publisher.'
    }

    # Re-hash after signature inspection to detect replacement or modification
    # between the content-integrity and Authenticode checks.
    $fileAfter = Get-Item -LiteralPath $resolvedPath -Force
    $hashAfter = (Get-FileHash -LiteralPath $resolvedPath -Algorithm SHA256).Hash
    if (($fileAfter.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
        $fileAfter.Length -ne $ExpectedSizeBytes -or
        -not [string]::Equals($hashAfter, $expectedHash, [StringComparison]::Ordinal) -or
        -not [string]::Equals($hashBefore, $hashAfter, [StringComparison]::Ordinal)) {
        throw 'Package changed during verification; discard it and retry with a fresh download.'
    }

    [PSCustomObject]@{
        Path = $resolvedPath
        SizeBytes = $fileAfter.Length
        Sha256 = $hashAfter.ToLowerInvariant()
        SignatureStatus = $signature.Status.ToString()
        Publisher = $signature.SignerCertificate.Subject
        PublisherThumbprint = $actualThumbprint
        TimestampCertificate = if ($signature.TimeStamperCertificate) { $signature.TimeStamperCertificate.Subject } else { $null }
    }
}
catch {
    [Console]::Error.WriteLine("PACKAGE_REJECTED: $($_.Exception.Message)")
    exit 1
}
