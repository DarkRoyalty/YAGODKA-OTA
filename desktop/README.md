# YAGODKA OTA Desktop

Native Windows administration client for the YAGODKA OTA control plane. This is the primary operator interface; the legacy browser dashboard remains in the repository during migration.

## Stack

- .NET 10 / WPF
- Windows x64, self-contained single-file publish
- Existing FastAPI service remains the backend and source of truth
- Native HTTP client uses the server's HttpOnly session cookie and CSRF token

## Run locally

Install the .NET 10 SDK on Windows, then:

```powershell
dotnet run --project .\desktop\Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj
```

Enter the HTTPS API base address and administrator credentials. The app remembers only the API address. Passwords and TOTP codes are kept in memory for the sign-in request and are not written to local settings.

The API's configured `OTA_ALLOWED_ORIGINS` must include the API origin used by this desktop client, because the native client sends that origin for the existing login/CSRF protections. For example, if the API is served at `https://ota.example.com`, include `https://ota.example.com` in the allowlist. Keep the API behind HTTPS.

## Publish a single EXE

```powershell
dotnet publish .\desktop\Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true
```

Output: `desktop\Yagodka.Ota.Desktop\bin\Release\net10.0-windows\win-x64\publish\YAGODKA OTA.exe`

The desktop client currently covers administrator sign-in, MFA code entry, overview, APK listing/import, release channel publication/rollback, audit history and storage/backup health. Release readiness is checked by the server before publication; downgrade and same-version publication require an explicit second-level confirmation flag.

The desktop client never embeds database credentials, GitHub tokens, S3 keys, APK signing keys or manifest private keys. Those remain on the server. Password and TOTP are not persisted. The API session is held in an in-memory cookie container and is revoked on sign-out.
