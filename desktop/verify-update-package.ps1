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

$ErrorActionPreference = "Stop"
$resolvedPath = (Resolve-Path -LiteralPath $Path).Path
$file = Get-Item -LiteralPath $resolvedPath
if ($file.Length -ne $ExpectedSizeBytes) {
    throw "Package size mismatch. Expected $ExpectedSizeBytes bytes, got $($file.Length)."
}

$actualHash = (Get-FileHash -LiteralPath $resolvedPath -Algorithm SHA256).Hash
if (-not [string]::Equals($actualHash, $ExpectedSha256, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Package SHA-256 does not match the signed manifest."
}

$signature = Get-AuthenticodeSignature -LiteralPath $resolvedPath
if ($signature.Status -ne [System.Management.Automation.SignatureStatus]::Valid) {
    throw "Authenticode signature is not valid: $($signature.Status) — $($signature.StatusMessage)"
}
if ($null -eq $signature.SignerCertificate) {
    throw "Authenticode signer certificate is missing."
}

$normalize = {
    param([string]$Value)
    return (($Value -replace '[^0-9A-Fa-f]', '').ToUpperInvariant())
}
$actualThumbprint = & $normalize $signature.SignerCertificate.Thumbprint
$expectedThumbprint = & $normalize $ExpectedPublisherThumbprint
if ($actualThumbprint.Length -ne 40 -or
    -not [string]::Equals($actualThumbprint, $expectedThumbprint, [StringComparison]::Ordinal)) {
    throw "Authenticode signer thumbprint does not match the pinned publisher."
}

[PSCustomObject]@{
    Path = $resolvedPath
    SizeBytes = $file.Length
    Sha256 = $actualHash.ToLowerInvariant()
    SignatureStatus = $signature.Status.ToString()
    Publisher = $signature.SignerCertificate.Subject
    PublisherThumbprint = $actualThumbprint
    TimestampCertificate = if ($signature.TimeStamperCertificate) { $signature.TimeStamperCertificate.Subject } else { $null }
}
