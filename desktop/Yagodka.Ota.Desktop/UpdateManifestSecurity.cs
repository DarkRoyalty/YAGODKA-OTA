using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Yagodka.Ota.Desktop;

/// <summary>
/// Verifies the detached signature and policy fields of an OTA desktop update manifest.
/// This component is intentionally not wired to a network updater until the publisher
/// certificate and permitted download hosts are configured by the release owner.
/// </summary>
internal static class UpdateManifestSecurity
{
    private const long MaximumPackageSizeBytes = 500L * 1024 * 1024;
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web)
    {
        PropertyNameCaseInsensitive = false
    };

    public static VerifiedUpdateManifest Verify(
        ReadOnlySpan<byte> manifestBytes,
        string detachedSignatureBase64,
        string publisherCertificatePem,
        string expectedPublisherThumbprint,
        Version currentVersion,
        IReadOnlySet<string> allowedDownloadHosts)
    {
        if (manifestBytes.IsEmpty || manifestBytes.Length > 128 * 1024)
            throw new InvalidDataException("Update manifest size is invalid.");
        if (string.IsNullOrWhiteSpace(publisherCertificatePem))
            throw new InvalidOperationException("The trusted update publisher certificate is not configured.");
        if (string.IsNullOrWhiteSpace(expectedPublisherThumbprint))
            throw new InvalidOperationException("The trusted update publisher thumbprint is not configured.");
        if (allowedDownloadHosts is null || allowedDownloadHosts.Count == 0 ||
            allowedDownloadHosts.Any(string.IsNullOrWhiteSpace))
            throw new InvalidOperationException("At least one explicit update download host must be allowlisted.");
        if (string.IsNullOrWhiteSpace(detachedSignatureBase64))
            throw new CryptographicException("The update manifest signature is missing.");
        // A 2048-bit RSA signature is 256 bytes; keep a strict upper bound before decoding.
        if (detachedSignatureBase64.Length > 24 * 1024)
            throw new CryptographicException("The update manifest signature is too large.");
        if (currentVersion is null)
            throw new ArgumentNullException(nameof(currentVersion));

        using var certificate = X509Certificate2.CreateFromPem(publisherCertificatePem);
        var actualThumbprint = NormalizeThumbprint(certificate.Thumbprint);
        var expectedThumbprint = NormalizeThumbprint(expectedPublisherThumbprint);
        if (!CryptographicOperations.FixedTimeEquals(
                Convert.FromHexString(actualThumbprint),
                Convert.FromHexString(expectedThumbprint)))
            throw new CryptographicException("The update manifest certificate does not match the pinned publisher.");

        var now = DateTimeOffset.UtcNow;
        if (now < certificate.NotBefore.ToUniversalTime() || now > certificate.NotAfter.ToUniversalTime())
            throw new CryptographicException("The pinned update publisher certificate is outside its validity period.");

        var keyUsage = certificate.Extensions.OfType<X509KeyUsageExtension>().FirstOrDefault();
        if (keyUsage is not null && !keyUsage.KeyUsages.HasFlag(X509KeyUsageFlags.DigitalSignature))
            throw new CryptographicException("The pinned publisher certificate does not permit digital signatures.");
        var enhancedKeyUsage = certificate.Extensions.OfType<X509EnhancedKeyUsageExtension>().FirstOrDefault();
        if (enhancedKeyUsage is not null &&
            !enhancedKeyUsage.EnhancedKeyUsages.Cast<Oid>().Any(oid => oid.Value == "1.3.6.1.5.5.7.3.3"))
            throw new CryptographicException("The pinned publisher certificate is not valid for code signing.");

        byte[] signature;
        try { signature = Convert.FromBase64String(detachedSignatureBase64); }
        catch (FormatException ex) { throw new CryptographicException("The update manifest signature is malformed.", ex); }

        using var rsa = certificate.GetRSAPublicKey()
            ?? throw new CryptographicException("The pinned publisher certificate does not contain an RSA public key.");
        if (rsa.KeySize < 2048)
            throw new CryptographicException("The pinned publisher RSA key is too small.");
        if (!rsa.VerifyData(manifestBytes, signature, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1))
            throw new CryptographicException("The update manifest signature is invalid.");

        var manifest = JsonSerializer.Deserialize<UpdateManifest>(manifestBytes, JsonOptions)
            ?? throw new InvalidDataException("The update manifest is empty.");
        if (!Version.TryParse(manifest.Version, out var releaseVersion) || releaseVersion <= currentVersion)
            throw new InvalidDataException("The update version is invalid or is not newer than the installed version.");
        if (!Version.TryParse(manifest.MinimumSupportedVersion, out var minimumVersion) || minimumVersion > releaseVersion)
            throw new InvalidDataException("The minimum supported desktop version is invalid.");
        if (currentVersion < minimumVersion)
            throw new InvalidOperationException("This update requires a newer supported desktop baseline.");

        if (!Uri.TryCreate(manifest.DownloadUrl, UriKind.Absolute, out var downloadUri) ||
            downloadUri.Scheme != Uri.UriSchemeHttps ||
            downloadUri.Port != 443 ||
            !string.IsNullOrEmpty(downloadUri.UserInfo) ||
            !string.IsNullOrEmpty(downloadUri.Fragment) ||
            !allowedDownloadHosts.Any(host => string.Equals(host, downloadUri.IdnHost, StringComparison.OrdinalIgnoreCase)))
            throw new InvalidDataException("The update download URL is not HTTPS or its host is not allowlisted.");

        if (manifest.SizeBytes is < 1 or > MaximumPackageSizeBytes)
            throw new InvalidDataException("The update package size is outside the permitted range.");
        if (string.IsNullOrWhiteSpace(manifest.Sha256) || manifest.Sha256.Length != 64 || !manifest.Sha256.All(Uri.IsHexDigit))
            throw new InvalidDataException("The update package SHA-256 value is invalid.");
        if (string.IsNullOrWhiteSpace(manifest.PublisherThumbprint) ||
            !string.Equals(
                NormalizeThumbprint(manifest.PublisherThumbprint),
                expectedThumbprint,
                StringComparison.Ordinal))
            throw new CryptographicException("The package publisher does not match the pinned update publisher.");
        if (string.IsNullOrWhiteSpace(manifest.ReleaseNotes) || manifest.ReleaseNotes.Length > 12000)
            throw new InvalidDataException("Update release notes are missing or too long.");
        if (manifest.PublishedAtUtc == default || manifest.PublishedAtUtc > now.AddMinutes(5))
            throw new InvalidDataException("The update publication timestamp is missing or is in the future.");

        return new VerifiedUpdateManifest(
            releaseVersion,
            downloadUri,
            manifest.Sha256.ToLowerInvariant(),
            manifest.SizeBytes,
            minimumVersion,
            manifest.PublisherThumbprint,
            manifest.ReleaseNotes,
            manifest.PublishedAtUtc);
    }

    private static string NormalizeThumbprint(string value)
    {
        var normalized = new string(value.Where(Uri.IsHexDigit).ToArray()).ToUpperInvariant();
        if (normalized.Length != 40)
            throw new InvalidDataException("A SHA-1 certificate thumbprint must contain exactly 40 hexadecimal characters.");
        return normalized;
    }
}

internal sealed class UpdateManifest
{
    [JsonPropertyName("version")] public string Version { get; set; } = "";
    [JsonPropertyName("download_url")] public string DownloadUrl { get; set; } = "";
    [JsonPropertyName("sha256")] public string Sha256 { get; set; } = "";
    [JsonPropertyName("size_bytes")] public long SizeBytes { get; set; }
    [JsonPropertyName("minimum_supported_version")] public string MinimumSupportedVersion { get; set; } = "";
    [JsonPropertyName("publisher_thumbprint")] public string PublisherThumbprint { get; set; } = "";
    [JsonPropertyName("release_notes")] public string ReleaseNotes { get; set; } = "";
    [JsonPropertyName("published_at_utc")] public DateTimeOffset PublishedAtUtc { get; set; }
}

internal sealed record VerifiedUpdateManifest(
    Version Version,
    Uri DownloadUri,
    string Sha256,
    long SizeBytes,
    Version MinimumSupportedVersion,
    string PublisherThumbprint,
    string ReleaseNotes,
    DateTimeOffset PublishedAtUtc);
