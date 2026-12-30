# YAGODKA OTA Desktop

Native Windows administration client for the YAGODKA OTA control plane. This is the primary operator interface; the legacy browser dashboard remains in the repository during migration.

## Stack

- .NET 10 / WPF
- Windows x64, self-contained single-file EXE
- Existing FastAPI service remains the backend and source of truth
- Native HTTP client uses the server's HttpOnly session cookie and CSRF token

## Features

- Administrator sign-in with optional TOTP and automatic return to sign-in after session expiry.
- Overview, APK registry, artifact download with size and SHA-256 verification, and APK import.
- GitHub Releases browser and APK import with server-side package/signing-certificate verification.
- Release channel publication and rollback, with server-side readiness enforcement.
- Staged rollout: internal, 5%, 25%, 50%, 100%; pause/resume/rollback and anonymous telemetry.
- Owner-only administrator role and account enable/disable management.
- Self-service MFA enrollment and disable.
- Audit history, storage status, backup scheduler status, backup archive listing and integrity verification.
- Windows notification-area icon: minimize-to-tray, reopen, refresh, explicit exit, and notifications for APK imports, release publication and rollout actions.

Database restore and destructive recovery operations remain server-side CLI workflows. The desktop client does not expose a remote shell or embed server filesystem paths.

## Run locally

Install the .NET 10 SDK on Windows, then:

```powershell
dotnet run --project .\desktop\Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj
```

Enter the HTTPS API base address and administrator credentials. The app remembers only the API address. Passwords and TOTP codes are not written to local settings.

The API's configured `OTA_ALLOWED_ORIGINS` must include the API origin used by this desktop client, because the native client sends that origin for the existing login/CSRF protections. For example, if the API is served at `https://ota.example.com`, include `https://ota.example.com` in the allowlist. Keep the API behind HTTPS. HTTP is accepted only for localhost development.

The desktop backup archive browser requires the updated FastAPI backend endpoints `GET /api/v1/backups/archives` and `POST /api/v1/backups/verify`. Deploy the backend update before using backup verification in the desktop app.

## Publish a single EXE

With the .NET 10 SDK installed:

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop\publish.ps1
```

Or run the equivalent command:

```powershell
dotnet publish .\desktop\Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true
```

The self-contained executable is produced under `desktop\artifacts\win-x64\YAGODKA OTA.exe` when using the script. GitHub Actions also creates a downloadable Windows x64 build artifact when desktop sources change on `main`.

The desktop client never embeds database credentials, GitHub tokens, S3 keys, APK signing keys or manifest private keys. Those remain on the server. Password and TOTP are not persisted. The API session is held in an in-memory cookie container and is revoked on sign-out.
