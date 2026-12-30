using System.Text.Json;

namespace Yagodka.Ota.Desktop;

internal static class DesktopSettings
{
    private static readonly string SettingsPath = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "YAGODKA", "OTA", "settings.json");

    public static string LoadApiAddress()
    {
        try
        {
            if (File.Exists(SettingsPath))
            {
                using var document = JsonDocument.Parse(File.ReadAllText(SettingsPath));
                if (document.RootElement.TryGetProperty("apiAddress", out var value) &&
                    Uri.TryCreate(value.GetString(), UriKind.Absolute, out var uri) &&
                    uri.Scheme is "https" or "http")
                    return uri.ToString();
            }
        }
        catch { }
        return "https://ota.example.com/";
    }

    public static void SaveApiAddress(string address)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(SettingsPath)!);
        var temporary = SettingsPath + ".tmp";
        File.WriteAllText(temporary, JsonSerializer.Serialize(new { apiAddress = address }));
        if (File.Exists(SettingsPath)) File.Replace(temporary, SettingsPath, null);
        else File.Move(temporary, SettingsPath);
    }
}
