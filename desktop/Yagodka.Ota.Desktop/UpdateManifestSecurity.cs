using System.Security.Cryptography;
using NSec.Cryptography;
using System.Text.Encodings.Web;
using System.Text.Json;

namespace Yagodka.Ota.Desktop;

internal static class UpdateManifestSecurity
{
    private const long MaximumPackageSizeBytes = 500L * 1024 * 1024;
    private static readonly JsonDocumentOptions DocumentOptions = new()
    {
        AllowTrailingCommas = false,
        CommentHandling = JsonCommentHandling.Disallow,
        MaxDepth = 16
    };

    public static VerifiedUpdateManifest Verify(
        ReadOnlySpan<byte> envelopeBytes,
        string expectedKeyId,
        string pinnedPublicKeyBase64,
        string expectedPublisherThumbprint,
        Version currentVersion,
        Uri apiBaseUri,
        string expectedChannelId)
    {
        if (envelopeBytes.IsEmpty || envelopeBytes.Length > 128 * 1024)
            throw new InvalidDataException("Update manifest envelope size is invalid.");
        if (string.IsNullOrWhiteSpace(expectedKeyId) ||
            string.IsNullOrWhiteSpace(pinnedPublicKeyBase64) ||
            string.IsNullOrWhiteSpace(expectedPublisherThumbprint))
            throw new InvalidOperationException("The update signing key and publisher certificate pins must be configured in the trusted Desktop build.");
        if (currentVersion is null) throw new ArgumentNullException(nameof(currentVersion));
        if (apiBaseUri is null) throw new ArgumentNullException(nameof(apiBaseUri));

        byte[] publicKey;
        byte[] expectedThumbprint;
        try
        {
            publicKey = Convert.FromBase64String(pinnedPublicKeyBase64);
            expectedThumbprint = Convert.FromHexString(NormalizeThumbprint(expectedPublisherThumbprint));
        }
        catch (FormatException ex)
        {
            throw new CryptographicException("The embedded update trust configuration is malformed.", ex);
        }
        if (publicKey.Length != 32)
            throw new CryptographicException("The pinned Ed25519 public key must contain exactly 32 bytes.");

        using var envelope = JsonDocument.Parse(envelopeBytes.ToArray(), DocumentOptions);
        var root = envelope.RootElement;
        var keyId = RequiredString(root, "key_id");
        if (!string.Equals(keyId, expectedKeyId, StringComparison.Ordinal))
            throw new CryptographicException("The update manifest key ID does not match the pinned key.");

        if (!root.TryGetProperty("payload", out var payload) || payload.ValueKind != JsonValueKind.Object)
            throw new InvalidDataException("The signed update payload is missing.");
        var signedPayloadBase64 = RequiredString(root, "signed_payload_b64");
        var signatureBase64 = RequiredString(root, "signature");
        byte[] signedPayload;
        byte[] signature;
        try
        {
            signedPayload = Convert.FromBase64String(signedPayloadBase64);
            signature = Convert.FromBase64String(signatureBase64);
        }
        catch (FormatException ex)
        {
            throw new CryptographicException("The update manifest signature encoding is invalid.", ex);
        }
        if (signature.Length != 64 || signedPayload.Length > 96 * 1024)
            throw new CryptographicException("The Ed25519 signature or signed payload has an invalid size.");

        var canonicalPayload = Canonicalize(payload);
        if (!CryptographicOperations.FixedTimeEquals(canonicalPayload, signedPayload))
            throw new CryptographicException("The signed bytes do not match the manifest payload.");
        var algorithm = SignatureAlgorithm.Ed25519;
        var pinnedKey = PublicKey.Import(algorithm, publicKey, KeyBlobFormat.RawPublicKey);
        if (!algorithm.Verify(pinnedKey, signedPayload, signature))
            throw new CryptographicException("The Ed25519 update manifest signature is invalid.");

        if (RequiredInt64(payload, "manifest_version") != 1)
            throw new InvalidDataException("Unsupported update manifest version.");
        var channelId = RequiredString(payload, "channel_id");
        if (!string.Equals(channelId, expectedChannelId, StringComparison.Ordinal))
            throw new InvalidDataException("The update manifest belongs to a different release channel.");
        if (RequiredString(payload, "artifact_type") != "windows-exe" ||
            RequiredString(payload, "architecture") != "x64" ||
            RequiredString(payload, "variant") != "windows-x64")
            throw new InvalidDataException("The update is not a Windows x64 EXE artifact.");

        var artifactId = RequiredString(payload, "artifact_id");
        if (!Guid.TryParse(artifactId, out _))
            throw new InvalidDataException("The update artifact ID is invalid.");
        if (!string.Equals(RequiredString(payload, "package_id"), "YAGODKA OTA", StringComparison.Ordinal))
            throw new InvalidDataException("The update package product identity is invalid.");

        var versionText = RequiredString(payload, "version_name");
        if (!Version.TryParse(versionText, out var releaseVersion) || releaseVersion <= currentVersion)
            throw new InvalidDataException("The update version is invalid or is not newer than the installed version.");
        if (RequiredInt64(payload, "version_code") < 1)
            throw new InvalidDataException("The update version code is invalid.");

        var publisherThumbprint = NormalizeThumbprint(RequiredString(payload, "publisher_thumbprint"));
        var actualThumbprint = Convert.FromHexString(publisherThumbprint);
        if (!CryptographicOperations.FixedTimeEquals(actualThumbprint, expectedThumbprint))
            throw new CryptographicException("The EXE publisher in the signed manifest does not match the pinned certificate.");

        var sizeBytes = RequiredInt64(payload, "size_bytes");
        if (sizeBytes is < 1 or > MaximumPackageSizeBytes)
            throw new InvalidDataException("The update package size is outside the permitted range.");
        var sha256 = RequiredString(payload, "sha256");
        if (sha256.Length != 64 || !sha256.All(Uri.IsHexDigit))
            throw new InvalidDataException("The update package SHA-256 value is invalid.");

        var downloadPath = RequiredString(payload, "download_path");
        var expectedPath = $"/api/v1/artifacts/{artifactId}/download";
        if (!string.Equals(downloadPath, expectedPath, StringComparison.Ordinal))
            throw new InvalidDataException("The signed update download path is invalid.");
        var downloadUri = new Uri(apiBaseUri, downloadPath);
        if (downloadUri.Scheme != apiBaseUri.Scheme ||
            !string.Equals(downloadUri.IdnHost, apiBaseUri.IdnHost, StringComparison.OrdinalIgnoreCase) ||
            downloadUri.Port != apiBaseUri.Port ||
            !string.IsNullOrEmpty(downloadUri.UserInfo) ||
            !string.IsNullOrEmpty(downloadUri.Query) ||
            !string.IsNullOrEmpty(downloadUri.Fragment) ||
            (downloadUri.Scheme != Uri.UriSchemeHttps && !(downloadUri.Scheme == Uri.UriSchemeHttp && downloadUri.IsLoopback)))
            throw new InvalidDataException("The update download URI is not on the configured API origin.");

        if (!DateTimeOffset.TryParse(
                RequiredString(payload, "generated_at"),
                System.Globalization.CultureInfo.InvariantCulture,
                System.Globalization.DateTimeStyles.None,
                out var generatedAt))
            throw new InvalidDataException("The update manifest timestamp is malformed.");
        var now = DateTimeOffset.UtcNow;
        if (generatedAt == default || generatedAt > now.AddMinutes(5))
            throw new InvalidDataException("The update manifest timestamp is invalid or in the future.");

        if (payload.TryGetProperty("rollout", out var rollout) && rollout.ValueKind == JsonValueKind.Object &&
            rollout.TryGetProperty("status", out var rolloutStatus) && rolloutStatus.ValueKind == JsonValueKind.String)
        {
            var state = rolloutStatus.GetString();
            if (state == "paused")
                throw new InvalidOperationException("The staged rollout is paused; this update is temporarily unavailable.");
            if (state is not ("not_started" or "completed"))
                throw new InvalidOperationException("The staged rollout has not reached full release; this update is not yet available to the general channel.");
        }

        return new VerifiedUpdateManifest(
            channelId, artifactId, releaseVersion, downloadUri,
            sha256.ToLowerInvariant(), sizeBytes, publisherThumbprint, generatedAt);
    }

    private static string RequiredString(JsonElement element, string property)
    {
        if (!element.TryGetProperty(property, out var value) ||
            value.ValueKind != JsonValueKind.String ||
            string.IsNullOrWhiteSpace(value.GetString()))
            throw new InvalidDataException($"The update manifest field '{property}' is missing or invalid.");
        return value.GetString()!;
    }

    private static long RequiredInt64(JsonElement element, string property)
    {
        if (!element.TryGetProperty(property, out var value) ||
            value.ValueKind != JsonValueKind.Number ||
            !value.TryGetInt64(out var number))
            throw new InvalidDataException($"The update manifest field '{property}' is missing or invalid.");
        return number;
    }

    private static string NormalizeThumbprint(string value)
    {
        var normalized = new string(value.Where(Uri.IsHexDigit).ToArray()).ToUpperInvariant();
        if (normalized.Length != 40)
            throw new InvalidDataException("The pinned SHA-1 certificate thumbprint must contain exactly 40 hexadecimal characters.");
        return normalized;
    }

    private static byte[] Canonicalize(JsonElement element)
    {
        using var stream = new MemoryStream();
        using (var writer = new Utf8JsonWriter(stream, new JsonWriterOptions
        {
            Indented = false,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping
        }))
        {
            WriteCanonical(writer, element);
        }
        return stream.ToArray();
    }

    private static void WriteCanonical(Utf8JsonWriter writer, JsonElement element)
    {
        switch (element.ValueKind)
        {
            case JsonValueKind.Object:
                writer.WriteStartObject();
                foreach (var property in element.EnumerateObject().OrderBy(p => p.Name, StringComparer.Ordinal))
                {
                    writer.WritePropertyName(property.Name);
                    WriteCanonical(writer, property.Value);
                }
                writer.WriteEndObject();
                break;
            case JsonValueKind.Array:
                writer.WriteStartArray();
                foreach (var item in element.EnumerateArray()) WriteCanonical(writer, item);
                writer.WriteEndArray();
                break;
            case JsonValueKind.String:
                writer.WriteStringValue(element.GetString());
                break;
            case JsonValueKind.Number:
                writer.WriteRawValue(element.GetRawText(), skipInputValidation: false);
                break;
            case JsonValueKind.True:
                writer.WriteBooleanValue(true);
                break;
            case JsonValueKind.False:
                writer.WriteBooleanValue(false);
                break;
            case JsonValueKind.Null:
                writer.WriteNullValue();
                break;
            default:
                throw new InvalidDataException("The update manifest contains an unsupported JSON value.");
        }
    }
}

internal sealed record VerifiedUpdateManifest(
    string ChannelId,
    string ArtifactId,
    Version Version,
    Uri DownloadUri,
    string Sha256,
    long SizeBytes,
    string PublisherThumbprint,
    DateTimeOffset GeneratedAt);
