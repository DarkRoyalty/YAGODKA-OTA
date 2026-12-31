using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text.Json;

namespace Yagodka.Ota.Desktop;

public sealed class OtaApiClient : IDisposable
{
    private readonly CookieContainer _cookies = new();
    private readonly HttpClient _http;
    private readonly JsonSerializerOptions _json = new(JsonSerializerDefaults.Web) { PropertyNameCaseInsensitive = true };
    public Uri BaseUri { get; }
    public string? CsrfToken { get; private set; }
    public AdminIdentity? Identity { get; private set; }

    public OtaApiClient(string baseUrl)
    {
        if (!Uri.TryCreate(baseUrl.Trim().TrimEnd('/') + "/", UriKind.Absolute, out var uri)
            || (uri.Scheme != Uri.UriSchemeHttps && !(uri.Scheme == Uri.UriSchemeHttp && uri.IsLoopback))
            || string.IsNullOrWhiteSpace(uri.Host)
            || !string.IsNullOrEmpty(uri.UserInfo)
            || !string.IsNullOrEmpty(uri.Query)
            || !string.IsNullOrEmpty(uri.Fragment))
            throw new ArgumentException("Enter an HTTPS API address without embedded credentials, query parameters or fragments. HTTP is allowed only for localhost development.");
        BaseUri = uri;
        var handler = new HttpClientHandler
        {
            CookieContainer = _cookies,
            UseCookies = true,
            AutomaticDecompression = DecompressionMethods.All,
            // Never forward the authenticated session through an automatic redirect.
            AllowAutoRedirect = false
        };
        _http = new HttpClient(handler) { BaseAddress = BaseUri, Timeout = TimeSpan.FromMinutes(5) };
        _http.DefaultRequestHeaders.TryAddWithoutValidation("Origin", BaseUri.GetLeftPart(UriPartial.Authority));
        _http.DefaultRequestHeaders.UserAgent.ParseAdd("YAGODKA-OTA-Desktop/1.0");
    }

    private string Url(string path) => path.TrimStart('/');

    private const int MaximumJsonResponseBytes = 8 * 1024 * 1024;

    private async Task<T> ReadAsync<T>(HttpResponseMessage response, CancellationToken ct = default)
    {
        if (!response.IsSuccessStatusCode)
        {
            // Do not read or surface arbitrary error bodies: they may contain credentials,
            // submitted values, or unexpectedly large payloads.
            throw new HttpRequestException(
                $"API request failed with HTTP {(int)response.StatusCode} ({response.StatusCode}).",
                null,
                response.StatusCode);
        }

        if (response.Content.Headers.ContentLength is > MaximumJsonResponseBytes)
            throw new InvalidDataException("The API response exceeds the permitted JSON size.");

        await using var source = await response.Content.ReadAsStreamAsync(ct);
        using var buffer = new MemoryStream();
        var chunk = new byte[32 * 1024];
        int read;
        while ((read = await source.ReadAsync(chunk, ct)) > 0)
        {
            if (buffer.Length + read > MaximumJsonResponseBytes)
                throw new InvalidDataException("The API response exceeds the permitted JSON size.");
            await buffer.WriteAsync(chunk.AsMemory(0, read), ct);
        }

        if (buffer.Length == 0)
            throw new InvalidDataException("The API returned an empty response.");
        return JsonSerializer.Deserialize<T>(buffer.GetBuffer().AsSpan(0, checked((int)buffer.Length)), _json)
            ?? throw new InvalidDataException("The API returned an empty response.");
    }

    public async Task<AdminIdentity> LoginAsync(string username, string password, string? totp, CancellationToken ct = default)
    {
        using var response = await _http.PostAsJsonAsync(Url("api/v1/auth/login"), new { username, password, totp_code = string.IsNullOrWhiteSpace(totp) ? null : totp }, _json, ct);
        var data = await ReadAsync<LoginResponse>(response, ct);
        CsrfToken = data.CsrfToken;
        Identity = new AdminIdentity(data.Id, data.Username, data.Role, data.CsrfToken, data.MfaEnabled);
        return Identity;
    }

    public async Task LogoutAsync(CancellationToken ct = default)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, Url("api/v1/auth/logout"));
        request.Headers.TryAddWithoutValidation("X-CSRF-Token", CsrfToken);
        using var response = await _http.SendAsync(request, ct);
        await ReadAsync<JsonElement>(response, ct);
        CsrfToken = null; Identity = null;
    }

    public async Task<JsonElement> GetServiceMetadataAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("api/v1/meta"), ct);
        return await ReadAsync<JsonElement>(response, ct);
    }

    public async Task<string> GetDatabaseReadinessAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("health/ready"), ct);
        if (response.StatusCode == HttpStatusCode.OK)
            return "Available";
        if (response.StatusCode == HttpStatusCode.ServiceUnavailable)
            return "Unavailable";
        if (response.StatusCode == HttpStatusCode.NotFound)
            return "Not supported (update backend)";
        throw new HttpRequestException($"Readiness endpoint returned HTTP {(int)response.StatusCode}.");
    }

    private async Task<T?> GetJsonAsync<T>(string path, CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url(path), ct);
        var body = await ReadAsync<JsonElement>(response, ct);
        return body.Deserialize<T>(_json);
    }

    public async Task<List<ChannelDto>> GetChannelsAsync(CancellationToken ct = default) =>
        await GetJsonAsync<List<ChannelDto>>("api/v1/channels", ct) ?? [];

    public async Task<List<BuildDto>> GetBuildsAsync(CancellationToken ct = default) =>
        await GetJsonAsync<List<BuildDto>>("api/v1/builds?limit=100", ct) ?? [];

    public async Task<List<AuditDto>> GetAuditAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("api/v1/audit?limit=100"), ct);
        var page = await ReadAsync<JsonElement>(response, ct);
        return page.GetProperty("items").Deserialize<List<AuditDto>>(_json) ?? [];
    }

    public async Task<string> GetStorageSummaryAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("api/v1/storage/status"), ct);
        var json = await ReadAsync<JsonElement>(response, ct);
        var provider = json.TryGetProperty("provider", out var p) ? p.ToString() : "unknown";
        var status = json.TryGetProperty("status", out var state) ? state.ToString() : "unknown";
        var connected = json.TryGetProperty("connected", out var c) ? c.ToString() : "unknown";
        var writable = json.TryGetProperty("writable", out var w) ? w.ToString() : "unknown";
        var message = json.TryGetProperty("message", out var m) ? m.ToString() : "Storage diagnostics are limited by the backend version.";
        var details = new List<string>
        {
            $"Provider: {provider}",
            $"Status: {status}",
            $"Connected: {connected}",
            $"Writable: {writable}"
        };

        if (json.TryGetProperty("artifact_count", out var count) && count.ValueKind == JsonValueKind.Number)
            details.Add($"Artifacts: {count}");
        if (json.TryGetProperty("stored_bytes", out var stored) && stored.ValueKind == JsonValueKind.Number)
            details.Add($"Stored: {FormatStorageBytes(stored.GetInt64())}");
        if (json.TryGetProperty("available_bytes", out var free) && free.ValueKind == JsonValueKind.Number)
            details.Add($"Free: {FormatStorageBytes(free.GetInt64())}");
        if (json.TryGetProperty("capacity_percent", out var capacity) && capacity.ValueKind == JsonValueKind.Number)
            details.Add($"Volume used: {capacity}%");

        details.Add(message);
        return string.Join(" · ", details);
    }

    private static string FormatStorageBytes(long bytes)
    {
        string[] units = ["B", "KB", "MB", "GB", "TB"];
        double value = Math.Max(0, bytes);
        var unit = 0;
        while (value >= 1024 && unit < units.Length - 1)
        {
            value /= 1024;
            unit++;
        }
        return $"{value:0.##} {units[unit]}";
    }

    public async Task<string> GetBackupSummaryAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("api/v1/backups/status"), ct);
        var json = await ReadAsync<JsonElement>(response, ct);
        var lines = new List<string>();
        var overall = json.TryGetProperty("overall_status", out var overallValue) ? overallValue.ToString() : "unknown";
        lines.Add($"Overall recovery status: {overall.ToUpperInvariant()}");

        if (json.TryGetProperty("local", out var local) && local.ValueKind == JsonValueKind.Object)
        {
            var count = local.TryGetProperty("archive_count", out var archiveCount) ? archiveCount.ToString() : "unknown";
            var localStatus = local.TryGetProperty("status", out var state) ? state.ToString() : "unknown";
            var integrity = local.TryGetProperty("integrity", out var integrityData) && integrityData.ValueKind == JsonValueKind.Object
                && integrityData.TryGetProperty("status", out var integrityState) ? integrityState.ToString() : "unknown";
            lines.Add($"Local: {localStatus} · Archives: {count} · Latest integrity: {integrity}");
        }

        if (json.TryGetProperty("scheduler", out var scheduler) && scheduler.ValueKind == JsonValueKind.Object)
        {
            var last = scheduler.TryGetProperty("last_success_at", out var lastValue) ? lastValue.ToString() : "never";
            var overdue = scheduler.TryGetProperty("overdue", out var overdueValue) && overdueValue.ValueKind == JsonValueKind.True;
            var failures = scheduler.TryGetProperty("consecutive_failures", out var failureValue) ? failureValue.ToString() : "0";
            lines.Add($"Scheduler: {(overdue ? "OVERDUE" : "on schedule")} · Last success: {last} · Consecutive failures: {failures}");
            if (scheduler.TryGetProperty("next_attempt_at", out var next) && next.ValueKind == JsonValueKind.String && !string.IsNullOrWhiteSpace(next.ToString()))
                lines.Add($"Next attempt: {next}");
            if (scheduler.TryGetProperty("state_file_error", out var stateError) && stateError.ValueKind == JsonValueKind.True)
                lines.Add("Warning: scheduler state file could not be read.");
            if (scheduler.TryGetProperty("last_error_present", out var hasError) && hasError.ValueKind == JsonValueKind.True)
                lines.Add("Warning: the most recent backup attempt reported an error; inspect protected server logs.");
        }

        if (json.TryGetProperty("remote", out var remote) && remote.ValueKind == JsonValueKind.Object)
        {
            var configured = remote.TryGetProperty("configured", out var configuredValue) && configuredValue.ValueKind == JsonValueKind.True;
            var remoteStatus = remote.TryGetProperty("replication_status", out var replication) ? replication.ToString() : "unknown";
            var connected = remote.TryGetProperty("connected", out var connectedValue) && connectedValue.ValueKind == JsonValueKind.True;
            lines.Add(configured
                ? $"Remote vault: {remoteStatus} · Connection: {(connected ? "available" : "unavailable")}"
                : "Remote vault: not configured");
            if (remote.TryGetProperty("latest_present", out var latestPresent) && latestPresent.ValueKind == JsonValueKind.False)
                lines.Add("Warning: the latest local archive is not confirmed in the remote vault.");
        }

        return string.Join(Environment.NewLine, lines);
    }

    public async Task<System.Text.Json.JsonElement> GetReleaseReadinessAsync(string channelId, string buildId, CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url($"api/v1/channels/{Uri.EscapeDataString(channelId)}/release-readiness?build_id={Uri.EscapeDataString(buildId)}"), ct);
        return await ReadAsync<System.Text.Json.JsonElement>(response, ct);
    }

    public async Task PublishAsync(string channelId, string buildId, bool allowNonIncreasing, CancellationToken ct = default)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, Url($"api/v1/channels/{Uri.EscapeDataString(channelId)}/publish"))
        { Content = JsonContent.Create(new { build_id = buildId, allow_non_increasing_version = allowNonIncreasing }, options: _json) };
        request.Headers.TryAddWithoutValidation("X-CSRF-Token", CsrfToken);
        using var response = await _http.SendAsync(request, ct);
        await ReadAsync<JsonElement>(response, ct);
    }

    public async Task RollbackAsync(string channelId, CancellationToken ct = default)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, Url($"api/v1/channels/{Uri.EscapeDataString(channelId)}/rollback"));
        request.Headers.TryAddWithoutValidation("X-CSRF-Token", CsrfToken);
        using var response = await _http.SendAsync(request, ct);
        await ReadAsync<JsonElement>(response, ct);
    }


    public async Task DownloadArtifactAsync(string buildId, string destinationPath, string expectedSha256, long expectedSize, CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url($"api/v1/artifacts/{Uri.EscapeDataString(buildId)}/download"), HttpCompletionOption.ResponseHeadersRead, ct);
        if (!response.IsSuccessStatusCode)
            await ReadAsync<JsonElement>(response, ct);
        if (expectedSize < 1 || expectedSha256 is null || expectedSha256.Length != 64 ||
            !expectedSha256.All(Uri.IsHexDigit))
            throw new InvalidDataException("Registry artifact integrity metadata is invalid.");
        var fullDestinationPath = Path.GetFullPath(destinationPath);
        var destinationDirectory = Path.GetDirectoryName(fullDestinationPath);
        if (string.IsNullOrWhiteSpace(destinationDirectory) || !Directory.Exists(destinationDirectory))
            throw new DirectoryNotFoundException("The selected download folder does not exist.");
        var partialPath = fullDestinationPath + "." + Guid.NewGuid().ToString("N") + ".partial";
        try
        {
            await using var source = await response.Content.ReadAsStreamAsync(ct);
            using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            long total = 0;
            await using (var destination = new FileStream(partialPath, FileMode.CreateNew, FileAccess.Write, FileShare.None, 1024 * 1024, useAsync: true))
            {
                var buffer = new byte[1024 * 1024];
                int read;
                while ((read = await source.ReadAsync(buffer, ct)) > 0)
                {
                    total += read;
                    if (total > expectedSize) throw new InvalidDataException("Downloaded EXE exceeds the registered artifact size.");
                    digest.AppendData(buffer, 0, read);
                    await destination.WriteAsync(buffer.AsMemory(0, read), ct);
                }
                await destination.FlushAsync(ct);
            }
            var actualSha256 = Convert.ToHexString(digest.GetHashAndReset()).ToLowerInvariant();
            if (total != expectedSize || !string.Equals(actualSha256, expectedSha256, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Downloaded EXE failed its registry size or SHA-256 verification.");
            File.Move(partialPath, fullDestinationPath, overwrite: true);
        }
        catch
        {
            try { File.Delete(partialPath); } catch { }
            throw;
        }
    }

    public async Task<VerifiedUpdateManifest> CheckForUpdateAsync(
        string channelId,
        Version currentVersion,
        CancellationToken ct = default)
    {
        UpdateTrustConfiguration.EnsureConfigured();
        using var response = await _http.GetAsync(
            Url($"api/v1/manifest/{Uri.EscapeDataString(channelId)}"),
            HttpCompletionOption.ResponseHeadersRead, ct);
        if (!response.IsSuccessStatusCode)
            throw new HttpRequestException(
                $"Update manifest request failed with HTTP {(int)response.StatusCode}.",
                null, response.StatusCode);
        if (response.Content.Headers.ContentLength is > 128 * 1024)
            throw new InvalidDataException("The update manifest exceeds the permitted size.");
        await using var source = await response.Content.ReadAsStreamAsync(ct);
        using var buffer = new MemoryStream();
        var chunk = new byte[16 * 1024];
        int read;
        while ((read = await source.ReadAsync(chunk, ct)) > 0)
        {
            if (buffer.Length + read > 128 * 1024)
                throw new InvalidDataException("The update manifest exceeds the permitted size.");
            await buffer.WriteAsync(chunk.AsMemory(0, read), ct);
        }
        return UpdateManifestSecurity.Verify(
            buffer.ToArray(),
            UpdateTrustConfiguration.ManifestKeyId,
            UpdateTrustConfiguration.ManifestPublicKeyBase64,
            UpdateTrustConfiguration.PublisherThumbprint,
            currentVersion,
            BaseUri,
            channelId);
    }

    public async Task DownloadVerifiedUpdateAsync(
        VerifiedUpdateManifest manifest,
        string destinationPath,
        CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(manifest);
        if (manifest.DownloadUri.Scheme != BaseUri.Scheme ||
            !string.Equals(manifest.DownloadUri.IdnHost, BaseUri.IdnHost, StringComparison.OrdinalIgnoreCase) ||
            manifest.DownloadUri.Port != BaseUri.Port)
            throw new InvalidDataException("The verified update URL no longer matches the configured API origin.");

        var fullDestinationPath = Path.GetFullPath(destinationPath);
        var destinationDirectory = Path.GetDirectoryName(fullDestinationPath);
        if (string.IsNullOrWhiteSpace(destinationDirectory) || !Directory.Exists(destinationDirectory))
            throw new DirectoryNotFoundException("The selected update destination folder does not exist.");
        var partialPath = fullDestinationPath + "." + Guid.NewGuid().ToString("N") + ".partial";
        try
        {
            using var response = await _http.GetAsync(
                manifest.DownloadUri, HttpCompletionOption.ResponseHeadersRead, ct);
            if (!response.IsSuccessStatusCode)
                throw new HttpRequestException(
                    $"Update download failed with HTTP {(int)response.StatusCode}.",
                    null, response.StatusCode);
            if (response.Content.Headers.ContentLength is long declared && declared != manifest.SizeBytes)
                throw new InvalidDataException("The update server returned a size that differs from the signed manifest.");

            await using var source = await response.Content.ReadAsStreamAsync(ct);
            using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            long total = 0;
            await using (var destination = new FileStream(
                partialPath, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                1024 * 1024, FileOptions.Asynchronous | FileOptions.WriteThrough))
            {
                var chunk = new byte[1024 * 1024];
                int read;
                while ((read = await source.ReadAsync(chunk, ct)) > 0)
                {
                    total += read;
                    if (total > manifest.SizeBytes)
                        throw new InvalidDataException("The downloaded update exceeds the signed size.");
                    digest.AppendData(chunk, 0, read);
                    await destination.WriteAsync(chunk.AsMemory(0, read), ct);
                }
                await destination.FlushAsync(ct);
                destination.Flush(flushToDisk: true);
            }

            var actualHash = Convert.ToHexString(digest.GetHashAndReset()).ToLowerInvariant();
            if (total != manifest.SizeBytes ||
                !string.Equals(actualHash, manifest.Sha256, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("The downloaded update failed the signed size or SHA-256 check.");

            WindowsAuthenticodeVerifier.Verify(
                partialPath, manifest.PublisherThumbprint, manifest.Version, "YAGODKA OTA");

            File.Move(partialPath, fullDestinationPath, overwrite: true);
        }
        catch
        {
            try { File.Delete(partialPath); } catch { }
            throw;
        }
    }

    public async Task UploadExeAsync(string filePath, CancellationToken ct = default)
    {
        using var form = new MultipartFormDataContent();
        await using var stream = File.OpenRead(filePath);
        using var file = new StreamContent(stream);
        file.Headers.ContentType = new MediaTypeHeaderValue("application/vnd.microsoft.portable-executable");
        form.Add(new StringContent("windows-x64"), "variant");
        form.Add(file, "file", Path.GetFileName(filePath));
        using var request = new HttpRequestMessage(HttpMethod.Post, Url("api/v1/builds")) { Content = form };
        request.Headers.TryAddWithoutValidation("X-CSRF-Token", CsrfToken);
        using var response = await _http.SendAsync(request, ct);
        await ReadAsync<BuildDto>(response, ct);
    }





    public async Task<List<BackupArchiveDto>> GetBackupArchivesAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("api/v1/backups/archives"), ct);
        var root = await ReadAsync<JsonElement>(response, ct);
        return root.GetProperty("items").Deserialize<List<BackupArchiveDto>>(_json) ?? [];
    }

    public async Task<JsonElement> VerifyBackupAsync(string filename, CancellationToken ct = default) =>
        await PostJsonAsync("api/v1/backups/verify", new { filename }, ct);

    public async Task<JsonElement> PreflightBackupRestoreAsync(string filename, CancellationToken ct = default) =>
        await PostJsonAsync("api/v1/backups/preflight", new { filename }, ct);

    public async Task<JsonElement> GetSystemIntegrityAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("api/v1/system/integrity"), ct);
        return await ReadAsync<JsonElement>(response, ct);
    }

    public async Task<JsonElement> EnrollMfaAsync(CancellationToken ct = default) =>
        await PostJsonAsync("api/v1/auth/mfa/enroll", new { }, ct);

    public async Task ConfirmMfaAsync(string code, CancellationToken ct = default)
    {
        _ = await PostJsonAsync("api/v1/auth/mfa/confirm", new { code }, ct);
    }

    public async Task DisableMfaAsync(string code, CancellationToken ct = default)
    {
        _ = await PostJsonAsync("api/v1/auth/mfa/disable", new { code }, ct);
    }

    public async Task<List<AdminDto>> GetAdminsAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("api/v1/admins"), ct);
        return await ReadAsync<List<AdminDto>>(response, ct);
    }

    public async Task UpdateAdminAsync(string adminId, string role, bool disabled, CancellationToken ct = default)
    {
        using var request = new HttpRequestMessage(HttpMethod.Patch, Url($"api/v1/admins/{Uri.EscapeDataString(adminId)}"))
        { Content = JsonContent.Create(new { role, disabled }, options: _json) };
        request.Headers.TryAddWithoutValidation("X-CSRF-Token", CsrfToken);
        using var response = await _http.SendAsync(request, ct);
        await ReadAsync<JsonElement>(response, ct);
    }

    public async Task<List<GitHubAssetDto>> GetGitHubAssetsAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url("api/v1/integrations/github/releases?limit=50"), ct);
        var root = await ReadAsync<JsonElement>(response, ct);
        GitHubRepository = root.TryGetProperty("repository", out var repository) ? repository.GetString() ?? "—" : "—";
        var assets = new List<GitHubAssetDto>();
        foreach (var release in root.GetProperty("items").EnumerateArray())
        {
            var releaseName = release.TryGetProperty("name", out var rn) ? rn.ToString() : "";
            var tag = release.TryGetProperty("tag_name", out var tg) ? tg.ToString() : "";
            var published = release.TryGetProperty("published_at", out var pub) ? pub.ToString() : "";
            if (!release.TryGetProperty("assets", out var releaseAssets)) continue;
            foreach (var asset in releaseAssets.EnumerateArray())
            {
                var name = asset.TryGetProperty("name", out var an) ? an.ToString() : "";
                if (!name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)) continue;
                assets.Add(new GitHubAssetDto(
                    asset.GetProperty("id").GetInt64(), releaseName, tag, name,
                    asset.TryGetProperty("size_bytes", out var size) && size.ValueKind == JsonValueKind.Number ? size.GetInt64() : 0,
                    published));
            }
        }
        return assets;
    }

    public string GitHubRepository { get; private set; } = "—";
    public void SetMfaEnabled(bool enabled) { if (Identity is not null) Identity = Identity with { MfaEnabled = enabled }; }

    public async Task ImportGitHubAssetAsync(long assetId, string? channelId, CancellationToken ct = default)
    {
        using var form = new MultipartFormDataContent();
        form.Add(new StringContent(assetId.ToString(System.Globalization.CultureInfo.InvariantCulture)), "asset_id");
        form.Add(new StringContent("windows-x64"), "variant");
        if (!string.IsNullOrWhiteSpace(channelId)) form.Add(new StringContent(channelId), "channel_id");
        using var request = new HttpRequestMessage(HttpMethod.Post, Url("api/v1/integrations/github/import")) { Content = form };
        request.Headers.TryAddWithoutValidation("X-CSRF-Token", CsrfToken);
        using var response = await _http.SendAsync(request, ct);
        await ReadAsync<BuildDto>(response, ct);
    }

    public async Task<JsonElement> GetRolloutAsync(string channelId, CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url($"api/v1/channels/{Uri.EscapeDataString(channelId)}/rollout"), ct);
        return await ReadAsync<JsonElement>(response, ct);
    }

    public async Task<JsonElement> GetRolloutMetricsAsync(string channelId, CancellationToken ct = default)
    {
        using var response = await _http.GetAsync(Url($"api/v1/channels/{Uri.EscapeDataString(channelId)}/rollout/metrics"), ct);
        return await ReadAsync<JsonElement>(response, ct);
    }

    public async Task<JsonElement> StartRolloutAsync(string channelId, string buildId, CancellationToken ct = default) =>
        await PostJsonAsync($"api/v1/channels/{Uri.EscapeDataString(channelId)}/rollout/start", new { build_id = buildId }, ct);

    public async Task<JsonElement> AdvanceRolloutAsync(string channelId, CancellationToken ct = default) =>
        await PostJsonAsync($"api/v1/channels/{Uri.EscapeDataString(channelId)}/rollout/advance", new { }, ct);

    public async Task<JsonElement> PauseRolloutAsync(string channelId, CancellationToken ct = default) =>
        await PostJsonAsync($"api/v1/channels/{Uri.EscapeDataString(channelId)}/rollout/pause", new { }, ct);

    public async Task<JsonElement> ResumeRolloutAsync(string channelId, CancellationToken ct = default) =>
        await PostJsonAsync($"api/v1/channels/{Uri.EscapeDataString(channelId)}/rollout/resume", new { }, ct);

    public async Task<JsonElement> RollbackRolloutAsync(string channelId, CancellationToken ct = default) =>
        await PostJsonAsync($"api/v1/channels/{Uri.EscapeDataString(channelId)}/rollout/rollback", new { }, ct);

    private async Task<JsonElement> PostJsonAsync(string path, object payload, CancellationToken ct)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, Url(path))
        { Content = JsonContent.Create(payload, options: _json) };
        request.Headers.TryAddWithoutValidation("X-CSRF-Token", CsrfToken);
        using var response = await _http.SendAsync(request, ct);
        return await ReadAsync<JsonElement>(response, ct);
    }

    private sealed class LoginResponse
    {
        [System.Text.Json.Serialization.JsonPropertyName("id")] public string Id { get; set; } = "";
        [System.Text.Json.Serialization.JsonPropertyName("username")] public string Username { get; set; } = "";
        [System.Text.Json.Serialization.JsonPropertyName("role")] public string Role { get; set; } = "";
        [System.Text.Json.Serialization.JsonPropertyName("csrf_token")] public string CsrfToken { get; set; } = "";
        [System.Text.Json.Serialization.JsonPropertyName("mfa_enabled")] public bool MfaEnabled { get; set; }
    }
    public void Dispose() => _http.Dispose();
}
