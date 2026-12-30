using System.Text.Json;

namespace Yagodka.Ota.Desktop;

internal sealed record DesktopPreferences(bool NotificationsEnabled = true, bool MinimizeToTray = true);

internal static class DesktopSettings
{
    private static readonly string SettingsDirectory = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "YAGODKA", "OTA");
    private static readonly string SettingsPath = Path.Combine(SettingsDirectory, "settings.json");

    public static string LoadApiAddress()
    {
        try
        {
            if (File.Exists(SettingsPath))
            {
                using var document = JsonDocument.Parse(File.ReadAllText(SettingsPath));
                if (document.RootElement.TryGetProperty("apiAddress", out var value) &&
                    Uri.TryCreate(value.GetString(), UriKind.Absolute, out var uri) &&
                    (uri.Scheme == Uri.UriSchemeHttps || (uri.Scheme == Uri.UriSchemeHttp && uri.IsLoopback)))
                    return uri.ToString();
            }
        }
        catch { }
        return "https://ota.example.com/";
    }

    public static DesktopPreferences LoadPreferences()
    {
        try
        {
            if (!File.Exists(SettingsPath)) return new DesktopPreferences();
            using var document = JsonDocument.Parse(File.ReadAllText(SettingsPath));
            var root = document.RootElement;
            return new DesktopPreferences(
                root.TryGetProperty("notificationsEnabled", out var notifications) ? notifications.GetBoolean() : true,
                root.TryGetProperty("minimizeToTray", out var minimize) ? minimize.GetBoolean() : true);
        }
        catch { return new DesktopPreferences(); }
    }

    public static void Save(string address, DesktopPreferences preferences)
    {
        Directory.CreateDirectory(SettingsDirectory);
        var temporary = SettingsPath + ".tmp";
        var payload = JsonSerializer.Serialize(new
        {
            apiAddress = address.Trim(),
            notificationsEnabled = preferences.NotificationsEnabled,
            minimizeToTray = preferences.MinimizeToTray
        });
        File.WriteAllText(temporary, payload);
        if (File.Exists(SettingsPath)) File.Replace(temporary, SettingsPath, null);
        else File.Move(temporary, SettingsPath);
    }

    public static void SaveApiAddress(string address) => Save(address, LoadPreferences());
}