# YAGODKA OTA Desktop

Native Windows administration client and release artifact manager for YAGODKA OTA.

## Stack

- .NET 10 / WPF
- Windows x64, self-contained single-file EXE
- FastAPI backend remains the source of truth
- Native HTTP client uses the server's HttpOnly session cookie and CSRF token

## Features

- Administrator sign-in with optional TOTP and automatic return to sign-in after session expiry.
- Overview, Windows EXE registry, artifact download with size and SHA-256 verification, and EXE import.
- GitHub Releases browser and EXE import with server-side PE and Authenticode verification.
- Stable/beta Windows x64 publication and rollback, with server-side integrity enforcement.
- Staged rollout controls, telemetry, audit history, owner-only administrator management and self-service MFA.
- Storage diagnostics, backup scheduler status, archive browsing, integrity verification and read-only restore preflight.
- Windows notification-area icon, connection diagnostics and local application preferences.

The active artifact workflow is Windows EXE only. Old Android registry entries are retained as legacy database data and are not displayed or publishable through the current Windows release API.

## Publish the administration EXE

With the .NET 10 SDK installed, run:

    powershell -ExecutionPolicy Bypass -File .\desktop\publish.ps1

Or:

    dotnet publish .\desktop\Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true

The EXE is produced under desktop\artifacts\win-x64\YAGODKA OTA.exe. The project embeds ProductName, AssemblyVersion and FileVersion metadata required by the server-side PE inspector.

The Windows Desktop Build GitHub Actions workflow builds the self-contained EXE and per-user Inno Setup installer when desktop sources change on main. CI artifacts remain unsigned unless protected signing secrets are configured.

## Authenticode signing

Production distribution should use an organization-controlled code-signing certificate. The signing scripts accept a PFX only through protected environment variables:

- YAGODKA_CODESIGN_PFX_BASE64
- YAGODKA_CODESIGN_PFX_PASSWORD
- YAGODKA_CODESIGN_CERT_THUMBPRINT

The scripts verify the certificate thumbprint, validity period and code-signing usage, then sign and verify the EXE/installer. Never commit the PFX, password, thumbprint secret or decoded key material.

The backend independently verifies the uploaded Windows EXE with osslsigncode, checks its x64 PE structure and version resources, extracts the Authenticode signer identity, and compares its 40-character SHA-1 thumbprint with OTA_WINDOWS_PUBLISHER_THUMBPRINT. The configured product name must match OTA_WINDOWS_PRODUCT_NAME (default YAGODKA OTA). Unsigned EXEs or files signed by a different publisher are rejected.

## Update security status

UpdateManifestSecurity.cs contains a fail-closed detached-manifest verifier, and the repository contains separate package-verification and manifest-signing utilities. These components are not connected to an automatic download/install/replace workflow yet. The server's existing signed-manifest endpoint and the Desktop verifier currently use different signature contracts; they must be aligned and configured with the real publisher identity before end-user automatic updates are enabled. Do not treat the presence of the verifier as an enabled updater.

No silent installation or self-replacement is performed. The current Desktop client is an administration tool; it does not remotely execute commands or expose server-side restore operations.

## Roles and recovery

- Viewer: read-only access to release/build data, rollout status, audit history, storage and integrity reports.
- Admin: release/rollout operations, backup verification and read-only restore preflight.
- Owner: all admin capabilities plus administrator account management.

Database restore remains a deliberate server-side CLI operation under the maintenance profile. The Desktop client does not expose a remote shell or destructive restore controls. The backend performs the restore lock, safety backup, schema migration and post-restore Windows EXE integrity audit.

## Run locally

    dotnet run --project .\desktop\Yagodka.Ota.Desktop\Yagodka.Ota.Desktop.csproj

Enter the HTTPS API base address and administrator credentials. The app remembers only the API address. Passwords, TOTP codes, session cookies and API secrets are not written to local settings.

The API's OTA_ALLOWED_ORIGINS must include the API origin used by this desktop client. Keep the API behind HTTPS; HTTP is accepted only for localhost development.
