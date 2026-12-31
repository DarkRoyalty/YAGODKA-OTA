using Microsoft.Win32;
using System.Collections.ObjectModel;
using System.Windows;
using System.Windows.Controls;
using Forms = System.Windows.Forms;

namespace Yagodka.Ota.Desktop;

public partial class MainWindow : Window
{
    private OtaApiClient? _api;
    private readonly ObservableCollection<ChannelDto> _channels = [];
    private readonly ObservableCollection<BuildDto> _builds = [];
    private readonly ObservableCollection<AuditDto> _audit = [];
    private readonly ObservableCollection<AdminDto> _admins = [];
    private readonly ObservableCollection<BackupArchiveDto> _backupArchives = [];
    private string _page = "Overview";
    private readonly Forms.NotifyIcon _trayIcon;
    private bool _allowClose;
    private DesktopPreferences _preferences = DesktopSettings.LoadPreferences();

    public MainWindow()
    {
        InitializeComponent();
        var desktopVersion = System.Reflection.Assembly.GetExecutingAssembly().GetName().Version;
        DesktopVersionLabel.Text = $"YAGODKA OTA Desktop · {desktopVersion?.ToString(3) ?? "unknown"}";
        _trayIcon = CreateTrayIcon();
        StateChanged += MainWindow_StateChanged;
        OverviewChannelsGrid.ItemsSource = _channels;
        OverviewAuditGrid.ItemsSource = _audit;
        BuildsGrid.ItemsSource = _builds;
        ChannelsGrid.ItemsSource = _channels;
        HistoryGrid.ItemsSource = _audit;
        AdminsGrid.ItemsSource = _admins;
        BackupsGrid.ItemsSource = _backupArchives;
        ApiAddressBox.Text = DesktopSettings.LoadApiAddress();
        SettingsApiAddressBox.Text = ApiAddressBox.Text;
        NotificationsEnabledCheck.IsChecked = _preferences.NotificationsEnabled;
        MinimizeToTrayCheck.IsChecked = _preferences.MinimizeToTray;
    }

    private void SetStatus(string message) => GlobalStatus.Text = message;

    private OtaApiClient RequireSignedIn()
    {
        if (_api?.Identity is null)
            throw new InvalidOperationException("Sign in to the OTA server before performing this action.");
        return _api;
    }

    private OtaApiClient RequireReleaseManager()
    {
        var client = RequireSignedIn();
        if (client.Identity!.Role is not ("owner" or "admin"))
            throw new InvalidOperationException("This action requires an Admin or Owner account.");
        return client;
    }

    private OtaApiClient RequireOwner()
    {
        var client = RequireSignedIn();
        if (client.Identity!.Role != "owner")
            throw new InvalidOperationException("This action requires the Owner role.");
        return client;
    }

    private void ClearAuthenticatedState(string connectionMessage)
    {
        _api?.Dispose();
        _api = null;

        PasswordInput.Clear();
        TotpBox.Clear();
        MfaCodeBox.Clear();
        MfaSecretLabel.Text = "—";
        MfaUriLabel.Text = "—";
        MfaStatusLabel.Text = "MFA status: —";

        _channels.Clear();
        _builds.Clear();
        _audit.Clear();
        _admins.Clear();
        _backupArchives.Clear();

        PublishBuildCombo.ItemsSource = null;
        RolloutChannelCombo.ItemsSource = null;
        GitHubChannelCombo.ItemsSource = null;
        AdminsNavButton.Visibility = Visibility.Collapsed;
        VerifyBackupButton.Visibility = Visibility.Collapsed;
        PreflightBackupButton.Visibility = Visibility.Collapsed;
        ImportExeButton.Visibility = Visibility.Collapsed;
        PublishButton.Visibility = Visibility.Collapsed;
        RollbackChannelButton.Visibility = Visibility.Collapsed;
        ImportGitHubButton.Visibility = Visibility.Collapsed;
        StartRolloutButton.Visibility = Visibility.Collapsed;
        AdvanceRolloutButton.Visibility = Visibility.Collapsed;
        PauseRolloutButton.Visibility = Visibility.Collapsed;
        ResumeRolloutButton.Visibility = Visibility.Collapsed;
        RollbackRolloutButton.Visibility = Visibility.Collapsed;

        WorkspaceView.Visibility = Visibility.Collapsed;
        LoginView.Visibility = Visibility.Visible;
        LogoutButton.Visibility = Visibility.Collapsed;
        IdentityLabel.Text = "Signed out";
        ConnectionLabel.Text = connectionMessage;
        ShowPage("Overview");
    }

    private async Task RunBusy(Func<Task> action)
    {
        try { IsEnabled = false; await action(); }
        catch (Exception ex)
        {
            var message = ex switch
            {
                OperationCanceledException => "The request timed out or was cancelled. Check the connection and try again.",
                HttpRequestException httpError => httpError.Message,
                InvalidDataException => ex.Message,
                InvalidOperationException => ex.Message,
                System.Security.Cryptography.CryptographicException => ex.Message,
                DirectoryNotFoundException => ex.Message,
                UnauthorizedAccessException => "Windows denied access to the selected file or folder.",
                _ => "The operation could not be completed. Check the connection and try again."
            };
            var sessionExpired = ex is HttpRequestException { StatusCode: System.Net.HttpStatusCode.Unauthorized }
                && WorkspaceView.Visibility == Visibility.Visible;
            if (sessionExpired)
            {
                ClearAuthenticatedState("● Session expired");
                message = "Your session has expired. Sign in again.";
            }
            MessageBox.Show(this, message, "YAGODKA OTA", MessageBoxButton.OK, MessageBoxImage.Warning);
            SetStatus(sessionExpired ? "Session expired" : "Operation failed");
        }
        finally { IsEnabled = true; }
    }

    private async void Login_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        _api?.Dispose();
        _api = new OtaApiClient(ApiAddressBox.Text);
        try
        {
            var identity = await _api.LoginAsync(UsernameBox.Text, PasswordInput.Password, TotpBox.Text);
            DesktopSettings.SaveApiAddress(ApiAddressBox.Text.Trim());
            LoginView.Visibility = Visibility.Collapsed;
            WorkspaceView.Visibility = Visibility.Visible;
            LogoutButton.Visibility = Visibility.Visible;
            IdentityLabel.Text = $"{identity.Username} · {identity.Role}";
            ConnectionLabel.Text = "● Connected";
            PasswordInput.Clear();
            TotpBox.Clear();
            LoginMessage.Text = "";
            await RefreshDataAsync();
            ShowPage("Overview");
        }
        catch
        {
            ClearAuthenticatedState("● Sign-in failed");
            throw;
        }
    });

    private async Task RefreshDataAsync()
    {
        if (_api is null) return;
        var channels = await _api.GetChannelsAsync();
        var builds = await _api.GetBuildsAsync();
        var audit = await _api.GetAuditAsync();
        var storage = await _api.GetStorageSummaryAsync();
        var backups = await _api.GetBackupSummaryAsync();
        var backupArchives = await _api.GetBackupArchivesAsync();
        List<AdminDto> admins = _api.Identity?.Role == "owner" ? await _api.GetAdminsAsync() : new List<AdminDto>();
        _channels.Clear(); foreach (var item in channels) _channels.Add(item);
        _builds.Clear(); foreach (var item in builds) _builds.Add(item);
        _audit.Clear(); foreach (var item in audit) _audit.Add(item);
        _admins.Clear(); foreach (var item in admins) _admins.Add(item);
        _backupArchives.Clear(); foreach (var item in backupArchives) _backupArchives.Add(item);
        var canMutateReleases = _api.Identity?.Role is "owner" or "admin";
        AdminsNavButton.Visibility = _api.Identity?.Role == "owner" ? Visibility.Visible : Visibility.Collapsed;
        VerifyBackupButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        PreflightBackupButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        ImportExeButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        PublishButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        RollbackChannelButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        ImportGitHubButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        StartRolloutButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        AdvanceRolloutButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        PauseRolloutButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        ResumeRolloutButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        RollbackRolloutButton.Visibility = canMutateReleases ? Visibility.Visible : Visibility.Collapsed;
        var selectedChannelId = (RolloutChannelCombo.SelectedItem as ChannelDto)?.Id;
        RolloutChannelCombo.ItemsSource = _channels;
        GitHubChannelCombo.ItemsSource = _channels;
        if (selectedChannelId is not null) RolloutChannelCombo.SelectedValue = selectedChannelId;
        ChannelCount.Text = channels.Count.ToString();
        BuildCount.Text = builds.Count.ToString();
        RoleValue.Text = _api.Identity?.Role ?? "—";
        BackupValue.Text = backups.Contains("OVERDUE", StringComparison.OrdinalIgnoreCase) ? "OVERDUE" : "Healthy";
        StorageSummary.Text = storage;
        BackupSummary.Text = backups;
        UpdateBuildChoices();
        SetStatus($"Updated {DateTime.Now:T}");
    }

    private void UpdateBuildChoices()
    {
        var channel = ChannelsGrid.SelectedItem as ChannelDto;
        var previous = PublishBuildCombo.SelectedValue as string;
        var options = _builds.Where(b => channel is null || b.Variant == channel.Variant)
            .Select(b => new BuildOption(b.Id, $"{b.VersionName} ({b.VersionCode}) · {b.Variant} · {b.Id[..Math.Min(8, b.Id.Length)]}")).ToList();
        PublishBuildCombo.ItemsSource = options;
        if (previous is not null && options.Any(o => o.Id == previous)) PublishBuildCombo.SelectedValue = previous;
    }

    private void ShowPage(string page)
    {
        _page = page;
        OverviewPage.Visibility = page == "Overview" ? Visibility.Visible : Visibility.Collapsed;
        SettingsPage.Visibility = page == "Settings" ? Visibility.Visible : Visibility.Collapsed;
        BuildsPage.Visibility = page == "EXE Registry" ? Visibility.Visible : Visibility.Collapsed;
        ChannelsPage.Visibility = page == "Release Channels" ? Visibility.Visible : Visibility.Collapsed;
        HistoryPage.Visibility = page == "History & Audit" ? Visibility.Visible : Visibility.Collapsed;
        GitHubPage.Visibility = page == "GitHub Releases" ? Visibility.Visible : Visibility.Collapsed;
        AdminsPage.Visibility = page == "Administrators" ? Visibility.Visible : Visibility.Collapsed;
        MfaPage.Visibility = page == "Security & MFA" ? Visibility.Visible : Visibility.Collapsed;
        RolloutPage.Visibility = page == "Rollout Manager" ? Visibility.Visible : Visibility.Collapsed;
        StoragePage.Visibility = page == "Storage & Backups" ? Visibility.Visible : Visibility.Collapsed;
        PageTitle.Text = page;
        PageSubtitle.Text = page switch { "Overview" => "Release infrastructure at a glance", "EXE Registry" => "Immutable, Authenticode-verified Windows EXE artifacts", "Release Channels" => "Publish and roll back release pointers", "GitHub Releases" => "Import Windows EXE artifacts from configured GitHub Releases", "Rollout Manager" => "Control staged deployment and monitor anonymous telemetry", "Administrators" => "Manage owner, admin and viewer access", "Security & MFA" => "Protect this administrator account with an authenticator app", "History & Audit" => "Administrative actions and publication history", "Settings" => "Local application preferences and connection configuration", _ => "Artifact storage and disaster recovery" };
    }
    private void Overview_Click(object sender, RoutedEventArgs e) => ShowPage("Overview");
    private void Builds_Click(object sender, RoutedEventArgs e) => ShowPage("EXE Registry");
    private void Channels_Click(object sender, RoutedEventArgs e) => ShowPage("Release Channels");
    private void History_Click(object sender, RoutedEventArgs e) => ShowPage("History & Audit");
    private void Mfa_Click(object sender, RoutedEventArgs e)
    {
        ShowPage("Security & MFA");
        MfaStatusLabel.Text = $"MFA status: {(_api?.Identity?.MfaEnabled == true ? "enabled" : "not enabled")}";
        MfaSecretLabel.Text = "—";
        MfaUriLabel.Text = "—";
        MfaCodeBox.Clear();
    }
    private void GitHub_Click(object sender, RoutedEventArgs e) => ShowPage("GitHub Releases");
    private async void Admins_Click(object sender, RoutedEventArgs e)
    {
        if (_api?.Identity?.Role != "owner") return;
        ShowPage("Administrators");
        await RunBusy(RefreshDataAsync);
    }
    private async void Rollout_Click(object sender, RoutedEventArgs e)
    {
        ShowPage("Rollout Manager");
        if (RolloutChannelCombo.SelectedItem is null && _channels.Count > 0) RolloutChannelCombo.SelectedIndex = 0;
        await RunBusy(RefreshRolloutAsync);
    }
    private void Storage_Click(object sender, RoutedEventArgs e) => ShowPage("Storage & Backups");
    private void Settings_Click(object sender, RoutedEventArgs e)
    {
        SettingsApiAddressBox.Text = DesktopSettings.LoadApiAddress();
        NotificationsEnabledCheck.IsChecked = _preferences.NotificationsEnabled;
        MinimizeToTrayCheck.IsChecked = _preferences.MinimizeToTray;
        SettingsSaveStatus.Text = "";
        ShowPage("Settings");
    }

    private async void CheckUpdate_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        var address = SettingsApiAddressBox.Text.Trim();
        if (string.IsNullOrWhiteSpace(address))
            throw new InvalidOperationException("Enter the HTTPS OTA API address in Desktop settings.");
        using var updater = new OtaApiClient(address);
        var currentVersion = System.Reflection.Assembly.GetExecutingAssembly().GetName().Version
            ?? throw new InvalidOperationException("The installed Desktop version could not be determined.");
        UpdateStatusLabel.Text = "Verifying the signed stable Windows x64 manifest…";
        var update = await updater.CheckForUpdateAsync("stable-windows-x64", currentVersion);
        var prompt = $"A verified release is available.\n\nInstalled: {currentVersion}\nAvailable: {update.Version}\nChannel: {update.ChannelId}\nSize: {update.SizeBytes:N0} bytes\n\nChoose where to save the EXE. It will not be launched or installed.";
        if (MessageBox.Show(this, prompt, "YAGODKA OTA update", MessageBoxButton.OKCancel, MessageBoxImage.Information) != MessageBoxResult.OK)
        {
            UpdateStatusLabel.Text = $"Verified update {update.Version} is available; download cancelled.";
            return;
        }

        var dialog = new SaveFileDialog
        {
            Title = "Save verified YAGODKA OTA update",
            FileName = $"YAGODKA-OTA-{update.Version}-x64.exe",
            DefaultExt = ".exe",
            AddExtension = true,
            Filter = "Windows executable (*.exe)|*.exe",
            OverwritePrompt = true
        };
        if (dialog.ShowDialog(this) != true)
        {
            UpdateStatusLabel.Text = "Update download cancelled.";
            return;
        }

        UpdateStatusLabel.Text = "Downloading and verifying SHA-256 and Authenticode…";
        await updater.DownloadVerifiedUpdateAsync(update, dialog.FileName);
        UpdateStatusLabel.Text = $"Verified EXE saved: {dialog.FileName}";
        MessageBox.Show(this,
            "The update EXE passed the signed-manifest, SHA-256, Authenticode, publisher and version checks.\n\nIt has only been saved. No program was started or installed.",
            "Update verified", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private void SaveSettings_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            var address = SettingsApiAddressBox.Text.Trim();
            if (!Uri.TryCreate(address, UriKind.Absolute, out var uri) ||
                (uri.Scheme != Uri.UriSchemeHttps && !(uri.Scheme == Uri.UriSchemeHttp && uri.IsLoopback)) ||
                string.IsNullOrWhiteSpace(uri.Host) ||
                !string.IsNullOrEmpty(uri.UserInfo) ||
                !string.IsNullOrEmpty(uri.Query) ||
                !string.IsNullOrEmpty(uri.Fragment))
                throw new InvalidOperationException("Enter an HTTPS API address without embedded credentials, query parameters or fragments. HTTP is allowed only for localhost development.");

            var preferences = new DesktopPreferences(
                NotificationsEnabledCheck.IsChecked == true,
                MinimizeToTrayCheck.IsChecked == true);
            DesktopSettings.Save(uri.ToString(), preferences);
            _preferences = preferences;
            ApiAddressBox.Text = uri.ToString();
            SettingsSaveStatus.Text = "Preferences saved for this Windows user.";
            SetStatus("Desktop preferences saved");
        }
        catch (Exception ex)
        {
            SettingsSaveStatus.Text = "Could not save preferences.";
            MessageBox.Show(this, ex.Message, "YAGODKA OTA settings", MessageBoxButton.OK, MessageBoxImage.Warning);
        }
    }
    private async void RunDiagnostics_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) throw new InvalidOperationException("Connect to the OTA server before running diagnostics.");
        DiagnosticsResult.Text = "Checking API metadata and database readiness…";
        var started = System.Diagnostics.Stopwatch.StartNew();
        var metadata = await _api.GetServiceMetadataAsync();
        var databaseStatus = await _api.GetDatabaseReadinessAsync();
        started.Stop();

        var service = metadata.TryGetProperty("service", out var serviceValue) ? serviceValue.ToString() : "unknown";
        var version = metadata.TryGetProperty("api_version", out var versionValue) ? versionValue.ToString() : "unknown";
        var environment = metadata.TryGetProperty("environment", out var environmentValue) ? environmentValue.ToString() : "unknown";
        var serverTime = metadata.TryGetProperty("server_time", out var timeValue) ? timeValue.ToString() : "unavailable";
        var timeStatus = DateTimeOffset.TryParse(serverTime, out var parsedServerTime)
            ? $"Server clock: {parsedServerTime.ToLocalTime():yyyy-MM-dd HH:mm:ss zzz}"
            : "Server clock: unavailable";

        DiagnosticsResult.Text = $"API reachable · {service} · API {version} · Environment: {environment}\n"
            + $"Database: {databaseStatus}\n"
            + $"Endpoint: {_api.BaseUri.GetLeftPart(UriPartial.Authority)}\n"
            + $"Response time: {started.Elapsed.TotalMilliseconds:F0} ms · {timeStatus}";
        SetStatus($"API diagnostics completed in {started.Elapsed.TotalMilliseconds:F0} ms");
    });

    private async void Refresh_Click(object sender, RoutedEventArgs e) => await RunBusy(RefreshDataAsync);
    private void ChannelsGrid_SelectionChanged(object sender, SelectionChangedEventArgs e) => UpdateBuildChoices();

    private async void Logout_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        try
        {
            if (_api is not null)
                await _api.LogoutAsync();
        }
        finally
        {
            ClearAuthenticatedState("● Not connected");
            SetStatus("Signed out");
        }
    });


    private async void DownloadExe_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) return;
        if (BuildsGrid.SelectedItem is not BuildDto build) throw new InvalidOperationException("Select a Windows EXE artifact first.");
        var dialog = new SaveFileDialog { Filter = "Windows executable (*.exe)|*.exe", FileName = build.FileName, Title = "Save Windows EXE artifact" };
        if (dialog.ShowDialog(this) != true) return;
        await _api.DownloadArtifactAsync(build.Id, dialog.FileName, build.Sha256, build.SizeBytes);
        SetStatus($"Downloaded {build.FileName}");
        MessageBox.Show(this, "Windows EXE artifact downloaded and SHA-256 verified.", "Download complete", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private async void UploadExe_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        RequireReleaseManager();
        var dialog = new OpenFileDialog { Filter = "Windows executable (*.exe)|*.exe", Title = "Select YAGODKA OTA EXE to import" };
        if (dialog.ShowDialog(this) != true) return;
        await _api!.UploadExeAsync(dialog.FileName);
        NotifyTray("EXE imported", $"{System.IO.Path.GetFileName(dialog.FileName)} was verified and added to the registry.");
        await RefreshDataAsync();
        ShowPage("EXE Registry");
        MessageBox.Show(this, "Windows EXE imported, Authenticode-verified and registered. It has not been published.", "Import complete", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private async void Publish_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        RequireReleaseManager();
        if (ChannelsGrid.SelectedItem is not ChannelDto channel) throw new InvalidOperationException("Select a release channel first.");
        if (PublishBuildCombo.SelectedValue is not string buildId) throw new InvalidOperationException("Select a compatible Windows EXE artifact.");
        var readiness = await _api!.GetReleaseReadinessAsync(channel.Id, buildId);
        if (!readiness.GetProperty("can_publish").GetBoolean())
            throw new InvalidOperationException("Release readiness blocks publication: " + string.Join(", ", readiness.GetProperty("blocking_checks").EnumerateArray().Select(x => x.ToString())));
        var relation = readiness.GetProperty("version_relation").GetString();
        var allowNonIncreasing = relation is "downgrade" or "same-version";
        var warning = allowNonIncreasing ? $"This artifact is a {relation}. Continue anyway?" : "The server will re-check release readiness before publishing.";
        var allow = MessageBox.Show(this, $"Publish artifact {buildId} to {channel.Id}? {warning}", "Confirm publication", MessageBoxButton.YesNo, MessageBoxImage.Warning) == MessageBoxResult.Yes;
        if (!allow) return;
        await _api!.PublishAsync(channel.Id, buildId, allowNonIncreasing);
        await RefreshDataAsync();
        NotifyTray("Release published", $"Artifact {buildId} was published to {channel.Id}.");
        MessageBox.Show(this, "Publication completed.", "YAGODKA OTA", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private async void Rollback_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        RequireReleaseManager();
        if (ChannelsGrid.SelectedItem is not ChannelDto channel) throw new InvalidOperationException("Select a release channel first.");
        if (MessageBox.Show(this, $"Roll back {channel.Id} to the previous publication?", "Confirm rollback", MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;
        await _api!.RollbackAsync(channel.Id);
        await RefreshDataAsync();
    });


    private async void RefreshBackups_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) return;
        var archives = await _api.GetBackupArchivesAsync();
        _backupArchives.Clear();
        foreach (var item in archives) _backupArchives.Add(item);
        BackupVerifyLabel.Text = $"Loaded {archives.Count} archives";
    });

    private async void SystemIntegrity_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) return;
        var result = await _api.GetSystemIntegrityAsync();
        var status = result.TryGetProperty("status", out var statusValue) ? statusValue.ToString().ToUpperInvariant() : "UNKNOWN";
        var lines = new List<string> { $"SYSTEM INTEGRITY: {status}", "Read-only audit · no data changed" };
        if (result.TryGetProperty("checks", out var checks) && checks.ValueKind == System.Text.Json.JsonValueKind.Object)
        {
            foreach (var section in checks.EnumerateObject())
            {
                var values = section.Value.EnumerateObject()
                    .Where(item => item.Value.ValueKind is System.Text.Json.JsonValueKind.Number or System.Text.Json.JsonValueKind.String)
                    .Select(item => $"{item.Name}={item.Value}")
                    .ToArray();
                if (values.Length > 0) lines.Add($"{section.Name}: {string.Join(" · ", values)}");
            }
        }
        foreach (var section in new[] { "blockers", "warnings" })
        {
            if (!result.TryGetProperty(section, out var entries) || entries.ValueKind != System.Text.Json.JsonValueKind.Array) continue;
            foreach (var entry in entries.EnumerateArray())
                if (entry.ValueKind == System.Text.Json.JsonValueKind.String)
                    lines.Add($"{(section == "blockers" ? "BLOCKER" : "WARNING")}: {entry.GetString()}");
        }
        BackupVerifyLabel.Text = $"System: {status}";
        MessageBox.Show(this, string.Join(Environment.NewLine, lines), "YAGODKA OTA · System integrity",
            MessageBoxButton.OK, status == "BLOCKED" ? MessageBoxImage.Warning : MessageBoxImage.Information);
    });

    private async void VerifyBackup_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) return;
        if (_api.Identity?.Role == "viewer")
            throw new InvalidOperationException("Viewer accounts can list backup archives but cannot verify them.");
        if (BackupsGrid.SelectedItem is not BackupArchiveDto archive)
            throw new InvalidOperationException("Select a backup archive first.");
        if (MessageBox.Show(this, $"Verify archive {archive.Filename}? This reads the archive and checks its database/EXE inventory and SHA-256 values.", "Verify backup", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) return;
        var result = await _api.VerifyBackupAsync(archive.Filename);
        var count = result.TryGetProperty("build_count", out var bc) ? bc.ToString() : "n/a";
        BackupVerifyLabel.Text = $"VERIFIED · {count} Windows EXE artifacts";
        MessageBox.Show(this, $"Backup archive verified. Windows EXE artifacts: {count}.", "Backup verification", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private async void PreflightBackup_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        var api = RequireReleaseManager();
        if (BackupsGrid.SelectedItem is not BackupArchiveDto archive)
            throw new InvalidOperationException("Select a backup archive first.");
        if (MessageBox.Show(this, $"Run read-only restore preflight for {archive.Filename}? No database or artifact data will be changed.", "Restore preflight", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) return;

        var result = await api.PreflightBackupRestoreAsync(archive.Filename);
        var status = result.TryGetProperty("status", out var statusValue) ? statusValue.ToString().ToUpperInvariant() : "UNKNOWN";
        var lines = new List<string> { $"RESTORE PREFLIGHT: {status}", "Read-only inspection · no changes performed" };
        if (result.TryGetProperty("archive", out var archiveInfo))
        {
            var format = archiveInfo.TryGetProperty("format", out var formatValue) ? formatValue.ToString() : "unknown";
            var count = archiveInfo.TryGetProperty("build_count", out var countValue) ? countValue.ToString() : "unknown";
            lines.Add($"Archive: {format} · EXEs: {count}");
        }
        if (result.TryGetProperty("compatibility", out var compatibility))
        {
            var restoreTool = compatibility.TryGetProperty("pg_restore", out var toolValue) ? toolValue.ToString() : "unknown";
            var target = compatibility.TryGetProperty("target_server_version", out var targetValue) ? targetValue.ToString() : "unknown";
            var database = compatibility.TryGetProperty("target_database", out var databaseValue) ? databaseValue.ToString() : "unknown";
            lines.Add($"PostgreSQL: {database} · Target: {target}");
            lines.Add($"Restore tool: {restoreTool}");
        }
        if (result.TryGetProperty("artifact_storage", out var storage))
        {
            var present = storage.TryGetProperty("present_verified", out var presentValue) ? presentValue.ToString() : "0";
            var missing = storage.TryGetProperty("missing_will_be_restored", out var missingValue) ? missingValue.ToString() : "0";
            lines.Add($"Artifacts: {present} already verified · {missing} would need restoration");
        }
        foreach (var section in new[] { "blockers", "warnings" })
        {
            if (!result.TryGetProperty(section, out var entries) || entries.ValueKind != System.Text.Json.JsonValueKind.Array) continue;
            foreach (var entry in entries.EnumerateArray())
                if (entry.ValueKind == System.Text.Json.JsonValueKind.String)
                    lines.Add($"{(section == "blockers" ? "BLOCKER" : "WARNING")}: {entry.GetString()}");
        }
        var report = string.Join(Environment.NewLine, lines);
        BackupVerifyLabel.Text = $"Preflight: {status}";
        MessageBox.Show(this, report, "YAGODKA OTA · Restore preflight", MessageBoxButton.OK,
            status == "BLOCKED" ? MessageBoxImage.Warning : MessageBoxImage.Information);
    });

    private async void MfaEnroll_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) return;
        if (_api.Identity?.MfaEnabled == true) throw new InvalidOperationException("MFA is already enabled.");
        var result = await _api.EnrollMfaAsync();
        MfaSecretLabel.Text = result.TryGetProperty("secret", out var secret) ? secret.ToString() : "Unavailable";
        MfaUriLabel.Text = result.TryGetProperty("otpauth_uri", out var uri) ? uri.ToString() : "Unavailable";
        MfaStatusLabel.Text = "MFA status: enrollment pending — confirm with an authenticator code";
    });

    private async void MfaConfirm_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) return;
        if (string.IsNullOrWhiteSpace(MfaCodeBox.Text)) throw new InvalidOperationException("Enter the current authenticator code.");
        await _api.ConfirmMfaAsync(MfaCodeBox.Text.Trim());
        _api.SetMfaEnabled(true);
        MfaStatusLabel.Text = "MFA status: enabled";
        MfaSecretLabel.Text = "Hidden after confirmation";
        MfaUriLabel.Text = "—";
        MfaCodeBox.Clear();
        MessageBox.Show(this, "Multi-factor authentication is enabled for this account.", "Security updated", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private async void MfaDisable_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) return;
        if (_api.Identity?.MfaEnabled != true) throw new InvalidOperationException("MFA is not enabled.");
        if (string.IsNullOrWhiteSpace(MfaCodeBox.Text)) throw new InvalidOperationException("Enter the current authenticator code to disable MFA.");
        if (MessageBox.Show(this, "Disable multi-factor authentication for this account?", "Confirm MFA disable", MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;
        await _api.DisableMfaAsync(MfaCodeBox.Text.Trim());
        _api.SetMfaEnabled(false);
        MfaStatusLabel.Text = "MFA status: not enabled";
        MfaSecretLabel.Text = "—";
        MfaUriLabel.Text = "—";
        MfaCodeBox.Clear();
    });

    private void AdminsGrid_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (AdminsGrid.SelectedItem is not AdminDto admin) return;
        AdminRoleCombo.SelectedIndex = admin.Role switch { "owner" => 0, "admin" => 1, _ => 2 };
    }

    private async void ApplyAdminRole_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        RequireOwner();
        if (AdminsGrid.SelectedItem is not AdminDto admin) throw new InvalidOperationException("Select an administrator.");
        var role = (AdminRoleCombo.SelectedItem as ComboBoxItem)?.Content?.ToString() ?? admin.Role;
        if (role == admin.Role) return;
        var selfWarning = admin.Username == _api.Identity.Username ? "\nYou are changing your own account role." : "";
        if (MessageBox.Show(this, $"Change {admin.Username} role from {admin.Role} to {role}?{selfWarning}", "Confirm role change", MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;
        await _api.UpdateAdminAsync(admin.Id, role, admin.Disabled);
        await RefreshDataAsync();
    });

    private async void ToggleAdmin_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        RequireOwner();
        if (AdminsGrid.SelectedItem is not AdminDto admin) throw new InvalidOperationException("Select an administrator.");
        var nextDisabled = !admin.Disabled;
        if (admin.Username == _api.Identity.Username && nextDisabled)
            throw new InvalidOperationException("You cannot disable the account currently used by this desktop session.");
        var verb = nextDisabled ? "disable" : "enable";
        if (MessageBox.Show(this, $"{verb} account {admin.Username}?", "Confirm account change", MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;
        await _api.UpdateAdminAsync(admin.Id, admin.Role, nextDisabled);
        await RefreshDataAsync();
    });

    private async void LoadGitHub_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is null) return;
        var assets = await _api.GetGitHubAssetsAsync();
        GitHubAssetsGrid.ItemsSource = assets;
        GitHubRepositoryLabel.Text = $"Repository: {_api.GitHubRepository} · {assets.Count} EXE assets";
        SetStatus($"Loaded GitHub assets at {DateTime.Now:T}");
    });

    private async void ImportGitHub_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        RequireReleaseManager();
        if (GitHubAssetsGrid.SelectedItem is not GitHubAssetDto asset) throw new InvalidOperationException("Select a Windows EXE asset from the release list.");
        var channelId = GitHubChannelCombo.SelectedValue as string;
        if (channelId is not null && _channels.FirstOrDefault(c => c.Id == channelId)?.Variant != "windows-x64")
            throw new InvalidOperationException("The selected channel is not a Windows x64 release channel.");
        if (MessageBox.Show(this, $"Import {asset.Name} from {asset.Tag}?\nThe server will verify the PE file, Authenticode signature and pinned publisher. This does not publish the EXE.", "Confirm GitHub import", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) return;
        await _api!.ImportGitHubAssetAsync(asset.AssetId, channelId);
        await RefreshDataAsync();
        MessageBox.Show(this, "Windows EXE imported and Authenticode-verified. Publication remains a separate action.", "Import complete", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private async void RolloutChannel_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_api is null || !IsLoaded || RolloutPage.Visibility != Visibility.Visible) return;
        await RunBusy(RefreshRolloutAsync);
    }

    private async void RefreshRollout_Click(object sender, RoutedEventArgs e) => await RunBusy(RefreshRolloutAsync);

    private async Task RefreshRolloutAsync()
    {
        if (_api is null || RolloutChannelCombo.SelectedItem is not ChannelDto channel) return;
        var state = await _api.GetRolloutAsync(channel.Id);
        var metrics = await _api.GetRolloutMetricsAsync(channel.Id);
        var stage = state.TryGetProperty("stage", out var st) ? st.ToString() : "internal";
        var status = state.TryGetProperty("status", out var ss) ? ss.ToString() : "not_started";
        var percent = state.TryGetProperty("percent", out var pc) && pc.ValueKind == System.Text.Json.JsonValueKind.Number ? pc.GetInt32() : 0;
        var buildId = state.TryGetProperty("build_id", out var bi) ? bi.ToString() : "—";
        RolloutBuildLabel.Text = $"Channel: {channel.Id} · Artifact: {buildId}";
        RolloutStageLabel.Text = $"{stage.ToUpperInvariant()} · {percent}% · {status.Replace('_', ' ')}";
        RolloutProgress.Value = Math.Clamp(percent, 0, 100);
        var downloaded = metrics.TryGetProperty("downloaded", out var d) ? d.ToString() : "0";
        var installed = metrics.TryGetProperty("installed", out var ins) ? ins.ToString() : "0";
        var failed = metrics.TryGetProperty("failed", out var fail) ? fail.ToString() : "0";
        var devices = metrics.TryGetProperty("unique_devices", out var dev) ? dev.ToString() : "0";
        var failureRate = metrics.TryGetProperty("failure_rate", out var fr) && fr.ValueKind == System.Text.Json.JsonValueKind.Number ? $"{fr.GetDouble():P1}" : "n/a";
        RolloutMetricsLabel.Text = $"Telemetry · downloads: {downloaded} · installs: {installed} · failures: {failed} · unique devices: {devices} · failure rate: {failureRate}";
    }

    private async void StartRollout_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        RequireReleaseManager();
        if (RolloutChannelCombo.SelectedItem is not ChannelDto channel || string.IsNullOrWhiteSpace(channel.CurrentBuild))
            throw new InvalidOperationException("Select a channel with a published artifact.");
        if (MessageBox.Show(this, $"Start staged rollout for {channel.Id}, beginning with the internal stage?", "Start rollout", MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;
        await _api!.StartRolloutAsync(channel.Id, channel.CurrentBuild);
        await RefreshRolloutAsync();
        await RefreshDataAsync();
    });

    private async void AdvanceRollout_Click(object sender, RoutedEventArgs e) => await RunRolloutActionAsync("advance", async id => await _api!.AdvanceRolloutAsync(id));
    private async void PauseRollout_Click(object sender, RoutedEventArgs e) => await RunRolloutActionAsync("pause", async id => await _api!.PauseRolloutAsync(id));
    private async void ResumeRollout_Click(object sender, RoutedEventArgs e) => await RunRolloutActionAsync("resume", async id => await _api!.ResumeRolloutAsync(id));
    private async void RollbackRollout_Click(object sender, RoutedEventArgs e) => await RunRolloutActionAsync("rollback", async id => await _api!.RollbackRolloutAsync(id), true);

    private async Task RunRolloutActionAsync(string action, Func<string, Task<System.Text.Json.JsonElement>> operation, bool destructive = false)
    {
        await RunBusy(async () =>
        {
            RequireReleaseManager();
            if (RolloutChannelCombo.SelectedItem is not ChannelDto channel) throw new InvalidOperationException("Select a rollout channel.");
            var prompt = destructive ? "This will invoke the channel rollback. Continue?" : $"Confirm rollout action: {action}?";
            if (MessageBox.Show(this, prompt, $"Rollout {action}", MessageBoxButton.YesNo, destructive ? MessageBoxImage.Warning : MessageBoxImage.Question) != MessageBoxResult.Yes) return;
            await operation(channel.Id);
            NotifyTray("Rollout updated", $"{channel.Id}: {action}.");
            await RefreshRolloutAsync();
            await RefreshDataAsync();
        });
    }

    private Forms.NotifyIcon CreateTrayIcon()
    {
        var menu = new Forms.ContextMenuStrip();
        menu.Items.Add("Open YAGODKA OTA", null, (_, _) => RestoreFromTray());
        menu.Items.Add("Refresh data", null, async (_, _) =>
        {
            if (_api is not null) await RunBusy(RefreshDataAsync);
            else RestoreFromTray();
        });
        menu.Items.Add(new Forms.ToolStripSeparator());
        menu.Items.Add("Exit", null, (_, _) => ExitApplication());

        var icon = new Forms.NotifyIcon
        {
            Text = "YAGODKA OTA",
            Icon = System.Drawing.SystemIcons.Application,
            ContextMenuStrip = menu,
            Visible = true
        };
        icon.DoubleClick += (_, _) => RestoreFromTray();
        return icon;
    }

    private void NotifyTray(string title, string message)
    {
        if (!_trayIcon.Visible || !_preferences.NotificationsEnabled) return;
        _trayIcon.BalloonTipTitle = title;
        _trayIcon.BalloonTipText = message;
        _trayIcon.BalloonTipIcon = Forms.ToolTipIcon.Info;
        _trayIcon.ShowBalloonTip(4500);
    }

    private void MainWindow_StateChanged(object? sender, EventArgs e)
    {
        if (WindowState != WindowState.Minimized || !_preferences.MinimizeToTray) return;
        Hide();
        ShowInTaskbar = false;
        NotifyTray("YAGODKA OTA is running", "The control center continues running in the notification area.");
    }

    private void RestoreFromTray()
    {
        Show();
        ShowInTaskbar = true;
        WindowState = WindowState.Normal;
        Activate();
    }

    protected override void OnClosing(System.ComponentModel.CancelEventArgs e)
    {
        if (!_allowClose && _preferences.MinimizeToTray)
        {
            e.Cancel = true;
            Hide();
            ShowInTaskbar = false;
            NotifyTray("YAGODKA OTA is still running", "Use the tray menu to reopen or exit the application.");
            return;
        }

        _trayIcon.Visible = false;
        _trayIcon.Dispose();
        _api?.Dispose();
        base.OnClosing(e);
    }

    protected override void OnClosed(EventArgs e)
    {
        base.OnClosed(e);
        System.Windows.Application.Current.Shutdown();
    }

    private void ExitApplication()
    {
        _allowClose = true;
        Close();
    }



}

public sealed record BuildOption(string Id, string Display);

