using Microsoft.Win32;
using System.Collections.ObjectModel;
using System.Windows;
using System.Windows.Controls;

namespace Yagodka.Ota.Desktop;

public partial class MainWindow : Window
{
    private OtaApiClient? _api;
    private readonly ObservableCollection<ChannelDto> _channels = [];
    private readonly ObservableCollection<BuildDto> _builds = [];
    private readonly ObservableCollection<AuditDto> _audit = [];
    private readonly ObservableCollection<AdminDto> _admins = [];
    private string _page = "Overview";

    public MainWindow()
    {
        InitializeComponent();
        OverviewChannelsGrid.ItemsSource = _channels;
        OverviewAuditGrid.ItemsSource = _audit;
        BuildsGrid.ItemsSource = _builds;
        ChannelsGrid.ItemsSource = _channels;
        HistoryGrid.ItemsSource = _audit;
        AdminsGrid.ItemsSource = _admins;
        ApiAddressBox.Text = DesktopSettings.LoadApiAddress();
    }

    private void SetStatus(string message) => GlobalStatus.Text = message;
    private async Task RunBusy(Func<Task> action)
    {
        try { IsEnabled = false; await action(); }
        catch (Exception ex) { MessageBox.Show(this, ex.Message, "YAGODKA OTA", MessageBoxButton.OK, MessageBoxImage.Warning); SetStatus("Operation failed"); }
        finally { IsEnabled = true; }
    }

    private async void Login_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        _api?.Dispose();
        _api = new OtaApiClient(ApiAddressBox.Text);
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
    });

    private async Task RefreshDataAsync()
    {
        if (_api is null) return;
        var channels = await _api.GetChannelsAsync();
        var builds = await _api.GetBuildsAsync();
        var audit = await _api.GetAuditAsync();
        var storage = await _api.GetStorageSummaryAsync();
        var backups = await _api.GetBackupSummaryAsync();
        var admins = _api.Identity?.Role == "owner" ? await _api.GetAdminsAsync() : [];
        _channels.Clear(); foreach (var item in channels) _channels.Add(item);
        _builds.Clear(); foreach (var item in builds) _builds.Add(item);
        _audit.Clear(); foreach (var item in audit) _audit.Add(item);
        _admins.Clear(); foreach (var item in admins) _admins.Add(item);
        AdminsNavButton.Visibility = _api.Identity?.Role == "owner" ? Visibility.Visible : Visibility.Collapsed;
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
        BuildsPage.Visibility = page == "APK Registry" ? Visibility.Visible : Visibility.Collapsed;
        ChannelsPage.Visibility = page == "Release Channels" ? Visibility.Visible : Visibility.Collapsed;
        HistoryPage.Visibility = page == "History & Audit" ? Visibility.Visible : Visibility.Collapsed;
        GitHubPage.Visibility = page == "GitHub Releases" ? Visibility.Visible : Visibility.Collapsed;
        AdminsPage.Visibility = page == "Administrators" ? Visibility.Visible : Visibility.Collapsed;
        MfaPage.Visibility = page == "Security & MFA" ? Visibility.Visible : Visibility.Collapsed;
        RolloutPage.Visibility = page == "Rollout Manager" ? Visibility.Visible : Visibility.Collapsed;
        StoragePage.Visibility = page == "Storage & Backups" ? Visibility.Visible : Visibility.Collapsed;
        PageTitle.Text = page;
        PageSubtitle.Text = page switch { "Overview" => "Release infrastructure at a glance", "APK Registry" => "Immutable, verified APK artifacts", "Release Channels" => "Publish and roll back release pointers", "GitHub Releases" => "Import APK artifacts from configured GitHub Releases", "Rollout Manager" => "Control staged deployment and monitor anonymous telemetry", "Administrators" => "Manage owner, admin and viewer access", "Security & MFA" => "Protect this administrator account with an authenticator app", "History & Audit" => "Administrative actions and publication history", _ => "Artifact storage and disaster recovery" };
    }
    private void Overview_Click(object sender, RoutedEventArgs e) => ShowPage("Overview");
    private void Builds_Click(object sender, RoutedEventArgs e) => ShowPage("APK Registry");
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
    private async void Refresh_Click(object sender, RoutedEventArgs e) => await RunBusy(RefreshDataAsync);
    private void ChannelsGrid_SelectionChanged(object sender, SelectionChangedEventArgs e) => UpdateBuildChoices();

    private async void Logout_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api is not null) { await _api.LogoutAsync(); _api.Dispose(); _api = null; }
        WorkspaceView.Visibility = Visibility.Collapsed;
        LoginView.Visibility = Visibility.Visible;
        LogoutButton.Visibility = Visibility.Collapsed;
        IdentityLabel.Text = "Signed out";
        ConnectionLabel.Text = "● Not connected";
        SetStatus("Signed out");
    });

    private async void UploadApk_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api?.Identity?.Role == "viewer") throw new InvalidOperationException("Viewer accounts cannot import APKs.");
        var dialog = new OpenFileDialog { Filter = "Android package (*.apk)|*.apk", Title = "Select APK to import" };
        if (dialog.ShowDialog(this) != true) return;
        var variantDialog = new VariantPickerWindow { Owner = this };
        if (variantDialog.ShowDialog() != true) return;
        await _api!.UploadApkAsync(variantDialog.SelectedVariant, dialog.FileName);
        await RefreshDataAsync();
        ShowPage("APK Registry");
        MessageBox.Show(this, "APK imported and verified. It has not been published.", "Import complete", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private async void Publish_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api?.Identity?.Role == "viewer") throw new InvalidOperationException("Viewer accounts cannot publish.");
        if (ChannelsGrid.SelectedItem is not ChannelDto channel) throw new InvalidOperationException("Select a release channel first.");
        if (PublishBuildCombo.SelectedValue is not string buildId) throw new InvalidOperationException("Select a compatible APK artifact.");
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
        MessageBox.Show(this, "Publication completed.", "YAGODKA OTA", MessageBoxButton.OK, MessageBoxImage.Information);
    });

    private async void Rollback_Click(object sender, RoutedEventArgs e) => await RunBusy(async () =>
    {
        if (_api?.Identity?.Role == "viewer") throw new InvalidOperationException("Viewer accounts cannot roll back.");
        if (ChannelsGrid.SelectedItem is not ChannelDto channel) throw new InvalidOperationException("Select a release channel first.");
        if (MessageBox.Show(this, $"Roll back {channel.Id} to the previous publication?", "Confirm rollback", MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;
        await _api!.RollbackAsync(channel.Id);
        await RefreshDataAsync();
    });
}

public sealed record BuildOption(string Id, string Display);

public sealed class VariantPickerWindow : Window
{
    public string SelectedVariant { get; private set; } = "akane";
    public VariantPickerWindow()
    {
        Title = "Select APK variant"; Width = 360; Height = 190; WindowStartupLocation = WindowStartupLocation.CenterOwner;
        Background = System.Windows.Media.Brushes.Black; Foreground = System.Windows.Media.Brushes.White;
        var panel = new StackPanel { Margin = new Thickness(18) };
        panel.Children.Add(new TextBlock { Text = "APK variant", Margin = new Thickness(0,0,0,10) });
        var combo = new ComboBox { ItemsSource = new[] { "akane", "vk-stock" }, SelectedIndex = 0, Margin = new Thickness(0,0,0,16) };
        panel.Children.Add(combo);
        var button = new Button { Content = "Continue", Padding = new Thickness(12,8,12,8) };
        button.Click += (_, _) => { SelectedVariant = combo.SelectedItem?.ToString() ?? "akane"; DialogResult = true; };
        panel.Children.Add(button);
        Content = panel;
    }
}
