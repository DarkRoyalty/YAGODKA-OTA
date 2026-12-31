using System.Reflection;

namespace Yagodka.Ota.Desktop;

internal static class UpdateTrustConfiguration
{
    private static string Metadata(string key) =>
        Assembly.GetExecutingAssembly().GetCustomAttributes<AssemblyMetadataAttribute>()
            .FirstOrDefault(item => string.Equals(item.Key, key, StringComparison.Ordinal))?.Value?.Trim() ?? "";

    public static string ManifestKeyId => Metadata("OtaManifestKeyId");
    public static string ManifestPublicKeyBase64 => Metadata("OtaManifestPublicKeyBase64");
    public static string PublisherThumbprint => Metadata("OtaPublisherThumbprint");

    public static void EnsureConfigured()
    {
        if (string.IsNullOrWhiteSpace(ManifestKeyId) ||
            string.IsNullOrWhiteSpace(ManifestPublicKeyBase64) ||
            string.IsNullOrWhiteSpace(PublisherThumbprint))
            throw new InvalidOperationException("This Desktop build has no pinned update trust configuration. Configure the GitHub Actions variables and publish a trusted build first.");
    }
}
