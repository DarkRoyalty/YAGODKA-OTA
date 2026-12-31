using System.Text.Json.Serialization;

namespace Yagodka.Ota.Desktop;

public sealed record AdminIdentity(string Id, string Username, string Role, string CsrfToken, bool MfaEnabled);
public sealed class ChannelDto
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("track")] public string Track { get; set; } = "";
    [JsonPropertyName("variant")] public string Variant { get; set; } = "";
    [JsonPropertyName("current_build")] public string? CurrentBuild { get; set; }
    [JsonPropertyName("status")] public string Status { get; set; } = "";
}
public sealed class BuildDto
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("version_name")] public string VersionName { get; set; } = "";
    [JsonPropertyName("version_code")] public int VersionCode { get; set; }
    [JsonPropertyName("variant")] public string Variant { get; set; } = "";
    [JsonPropertyName("package_id")] public string PackageId { get; set; } = "";
    [JsonPropertyName("file_name")] public string FileName { get; set; } = "";
    [JsonPropertyName("size_bytes")] public long SizeBytes { get; set; }
    [JsonPropertyName("sha256")] public string Sha256 { get; set; } = "";
    [JsonPropertyName("artifact_kind")] public string ArtifactKind { get; set; } = "";
    [JsonPropertyName("publisher_thumbprint")] public string? PublisherThumbprint { get; set; }
    [JsonPropertyName("created_at")] public DateTimeOffset CreatedAt { get; set; }
}
public sealed class AuditDto
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("actor")] public string Actor { get; set; } = "";
    [JsonPropertyName("action")] public string Action { get; set; } = "";
    [JsonPropertyName("target_type")] public string TargetType { get; set; } = "";
    [JsonPropertyName("target_id")] public string TargetId { get; set; } = "";
    [JsonPropertyName("details")] public string? Details { get; set; }
    [JsonPropertyName("created_at")] public DateTimeOffset CreatedAt { get; set; }
}
public sealed record AuditPage(List<AuditDto> Items, int Total);
public sealed record DashboardSnapshot(List<ChannelDto> Channels, List<BuildDto> Builds, List<AuditDto> Audit, string StorageSummary, string BackupSummary);

public sealed record GitHubAssetDto(long AssetId, string ReleaseName, string Tag, string Name, long SizeBytes, string PublishedAt);

public sealed class AdminDto
{
    [System.Text.Json.Serialization.JsonPropertyName("id")] public string Id { get; set; } = "";
    [System.Text.Json.Serialization.JsonPropertyName("username")] public string Username { get; set; } = "";
    [System.Text.Json.Serialization.JsonPropertyName("role")] public string Role { get; set; } = "";
    [System.Text.Json.Serialization.JsonPropertyName("disabled")] public bool Disabled { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("created_at")] public DateTimeOffset CreatedAt { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("last_login_at")] public DateTimeOffset? LastLoginAt { get; set; }
}

public sealed class BackupArchiveDto
{
    [System.Text.Json.Serialization.JsonPropertyName("filename")] public string Filename { get; set; } = "";
    [System.Text.Json.Serialization.JsonPropertyName("size_bytes")] public long SizeBytes { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("modified_at")] public DateTimeOffset ModifiedAt { get; set; }
}
