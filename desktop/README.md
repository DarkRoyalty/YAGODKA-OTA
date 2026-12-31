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
- Release channel publication and rollback, with server-side readiness enforcement and a system-wide integrity gate that blocks critical registry or APK storage inconsistencies.
- Staged rollout: internal, 5%, 25%, 50%, 100%; pause/resume/rollback and anonymous telemetry.
- Owner-only administrator role and account enable/disable management.
- Self-service MFA enrollment and disable.
- Audit history, storage status, backup scheduler status, backup archive listing, integrity verification, read-only restore preflight and full system-integrity diagnostics.
- Backup recovery summary distinguishes healthy/degraded/unavailable states, checks the newest local archive's integrity, reports scheduler freshness and consecutive failures, and shows remote-vault replication metadata status without claiming a full remote read-back verification.
- The Storage workspace's **Preflight restore** action checks the selected archive, `pg_restore` availability/version, target PostgreSQL reachability/version and existing APK object consistency. It is read-only and never starts a restore or modifies the target database/storage.
- Windows notification-area icon: minimize-to-tray, reopen, refresh, explicit exit, and notifications for APK imports, release publication and rollout actions.
- Connection diagnostics against the existing public `/api/v1/meta` endpoint and `/health/ready`, including API version, server clock, database reachability and measured response time.
- Artifact storage diagnostics show provider status, connectivity, verified local write capability, APK count, stored bytes, free disk space and volume utilization. For S3, the client explicitly shows write capability as unknown because a read-only bucket reachability probe cannot prove upload permissions.
- Consistent YAGODKA dark styling across tables, selectors, modal APK variant selection, keyboard focus, hover, pressed and disabled button states. Checkbox controls and staged-rollout progress indicators use matching accent styling.

Database restore and destructive recovery operations remain server-side CLI workflows. The desktop client does not expose a remote shell or embed server filesystem paths. During an active restore, API requests wait for the maintenance lock; requests that cannot acquire the lock promptly receive a retryable `503` response. The scheduled backup worker and API startup migrations use the same coordination mechanism.

## Run locally

Install the .NET 10 SDK on Windows, then:

```powershell
dotnet run --project .\desktop\Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj
```

Enter the HTTPS API base address and administrator credentials. The app remembers only the API address. Passwords and TOTP codes are not written to local settings.

The API's configured `OTA_ALLOWED_ORIGINS` must include the API origin used by this desktop client, because the native client sends that origin for the existing login/CSRF protections. For example, if the API is served at `https://ota.example.com`, include `https://ota.example.com` in the allowlist. Keep the API behind HTTPS. HTTP is accepted only for localhost development.

The desktop Storage workspace also calls the administrator-authenticated `GET /api/v1/system/integrity` endpoint. It displays aggregate consistency results for channels, publications, rollouts, telemetry, audit history, administrator accounts, MFA decryptability, active sessions and the actual bytes of every registered APK (size and SHA-256), without exposing account identifiers or secrets. Publish and rollback are denied by the backend while critical system-integrity blockers remain. The backup archive browser requires `GET /api/v1/backups/archives`, `POST /api/v1/backups/verify` and `POST /api/v1/backups/preflight`. Deploy the matching backend update before using these diagnostics in the desktop app.

## Publish a single EXE

With the .NET 10 SDK installed:

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop\publish.ps1
```

Or run the equivalent command:

```powershell
dotnet publish .\desktop\Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true
```

The self-contained executable is produced under `desktop\artifacts\win-x64\YAGODKA OTA.exe` when using the script. The `Windows Desktop Build` GitHub Actions workflow builds both the self-contained EXE and the per-user Inno Setup installer when desktop sources change on `main`, then publishes them together as the `YAGODKA-OTA-Windows-x64` workflow artifact. CI artifacts are unsigned unless protected signing secrets are explicitly configured in a future signing-enabled workflow; do not treat an unsigned CI artifact as a trusted production release.

The desktop client never embeds database credentials, GitHub tokens, S3 keys, APK signing keys or manifest private keys. Those remain on the server. Password and TOTP are not persisted. The API session is held in an in-memory cookie container and is revoked on sign-out.


## Desktop role permissions

The desktop UI mirrors the backend role boundaries and keeps server-side authorization authoritative:

- **Viewer** can inspect release/build data, rollout status, audit history, storage and backup archive listings, and run the non-mutating system-integrity report. Import, publish, rollback, rollout mutation, backup verification and restore preflight controls are hidden; the corresponding action handlers also reject viewer access.
- **Admin** can operate release and rollout workflows and verify backup archives and run read-only restore preflight, but cannot manage administrator accounts.
- **Owner** has the administrator-management page in addition to admin capabilities.

Hiding a control is only a usability measure. The API must continue enforcing every permission independently; the desktop client never treats UI visibility as an authorization boundary.

## Desktop settings

The Settings page stores the API address for the next sign-in, notification preference and minimize-to-tray preference in the current Windows user's Local AppData folder. It does not store passwords, TOTP codes, session cookies or API secrets. Switching the saved API address does not change an already authenticated session; sign out and reconnect to use it. When minimize-to-tray is enabled, closing the window keeps the client in the notification area; when disabled, closing the window exits the application.

## Build a Windows installer

The installer uses a per-user installation under `%LocalAppData%\\Programs\\YAGODKA OTA` and does not request administrator privileges. This keeps the desktop control client within the current Windows user's profile and avoids elevating a routine operator application.

Install [Inno Setup 6](https://jrsoftware.org/isinfo.php), then run:

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop\build-installer.ps1
```

The script publishes the self-contained EXE and compiles `desktop\installer\YAGODKA-OTA.iss`. The installer output is written to `desktop\artifacts\installer`.

## Authenticode signing

Production distribution should use an organization-controlled code-signing certificate. The signing script accepts a PFX supplied through process environment variables; it writes the PFX to a uniquely named temporary file, removes it in a `finally` block, signs with SHA-256 and an RFC 3161 timestamp, then verifies the signature.

Set `YAGODKA_CODESIGN_PFX_BASE64` to the base64-encoded PFX, `YAGODKA_CODESIGN_PFX_PASSWORD` to its password, and `YAGODKA_CODESIGN_CERT_THUMBPRINT` to the expected 40-character SHA-1 certificate thumbprint in the protected build environment. Before invoking SignTool, the script imports the PFX in an ephemeral key context and checks the pinned thumbprint, certificate validity period, digital-signature usage and code-signing EKU when present. After signing, it runs SignTool verification and independently checks that Windows reports a valid Authenticode signature whose embedded signer thumbprint exactly matches the pin. The PFX is written to a uniquely named temporary file only because SignTool requires a file path; the script removes it in a `finally` block and clears its decoded byte buffer. Do not commit the certificate, password, thumbprint secret configuration, or base64 value to the repository. Without the required variables, builds remain unsigned and the scripts print a warning. A signed update mechanism is deliberately not enabled until a trusted publisher certificate thumbprint is pinned in the desktop application and the update manifest distribution policy is established.

A fail-closed detached-manifest verifier is now present in `UpdateManifestSecurity.cs`. It verifies the manifest bytes with RSA/SHA-256 using a pinned publisher certificate, checks the certificate thumbprint and validity period, rejects non-HTTPS or non-allowlisted download hosts, enforces package size and SHA-256 metadata, checks the minimum supported version, and requires the package publisher thumbprint to match. It does not download, install, replace, or execute anything. It is intentionally not connected to a network endpoint or UI until the release owner supplies the actual publisher certificate, thumbprint, allowed host list, and a documented certificate-rotation process.

The signed manifest payload is UTF-8 JSON. Its detached signature is Base64-encoded RSA PKCS#1 v1.5 with SHA-256 over the exact payload bytes (no reserialization before verification). Required fields:
```json
{
  "version": "1.1.0",
  "download_url": "https://releases.example.com/yagodka-ota/YAGODKA-OTA-1.1.0.exe",
  "sha256": "64-character-lowercase-hex-digest",
  "size_bytes": 12345678,
  "minimum_supported_version": "1.0.0",
  "publisher_thumbprint": "40-character-certificate-thumbprint",
  "release_notes": "Release notes",
  "published_at_utc": "2026-12-30T12:00:00Z"
}
```


To create the detached manifest signature in a protected Windows release environment, set `YAGODKA_CODESIGN_PFX_BASE64`, `YAGODKA_CODESIGN_PFX_PASSWORD`, and `YAGODKA_UPDATE_PUBLISHER_THUMBPRINT`, then run:

```powershell
powershell -ExecutionPolicy Bypass -File .\\desktop\\sign-update-manifest.ps1 `
  -ManifestPath .\\release\\update-manifest.json
```

The signer checks that the PFX certificate matches the separately pinned thumbprint, is currently valid, permits digital signatures/code signing, and contains an RSA private key of at least 2048 bits. It imports the PFX directly from memory using an ephemeral key context (no temporary PFX file), signs the exact manifest file bytes using RSA/SHA-256 PKCS#1 v1.5, writes a Base64 `.sig` file, then disposes the key objects and clears the decoded PFX byte buffer. Supply secrets only through protected environment variables; never commit them or print them in CI logs.

Before any future installer/updater consumes a downloaded package, verify the actual Windows Authenticode signature as well as the manifest hash and size. The standalone fail-closed check is:

```powershell
powershell -ExecutionPolicy Bypass -File .\\desktop\\verify-update-package.ps1 `
  -Path .\\download\\YAGODKA-OTA.exe `
  -ExpectedSha256 <sha256-from-verified-manifest> `
  -ExpectedSizeBytes <size_bytes-from-verified-manifest> `
  -ExpectedPublisherThumbprint <pinned-40-hex-thumbprint>
```

This uses Windows Authenticode trust validation and requires the signer's certificate thumbprint to match the separately pinned publisher identity. A thumbprint merely written into the JSON manifest is not proof of the downloaded file's signer. The script is a verification utility only; it does not install or launch the package. It also rejects reparse-point files and hashes the package again after signature inspection, failing if the file changed during verification. The updater remains disabled until the release owner configures the real certificate, host allowlist, endpoint and rotation procedure.

The example host and digest above are placeholders, not a live update source. Do not enable update delivery until a real release origin and publisher identity have been configured and reviewed. The Settings diagnostics check API reachability only; it is not a database or backup integrity health check. Do not treat a successful metadata response as proof that every backend dependency is healthy.


Desktop controls also include YAGODKA-themed scrollbar tracks and thumbs with hover and drag feedback.
