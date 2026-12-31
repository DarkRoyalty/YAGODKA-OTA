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

The EXE is produced under desktop\artifacts\win-x64\YAGODKA OTA.exe. Set the GitHub repository variable OTA_BUILD_VERSION to a stable three-part version (for example 1.2.3) before each release; the build embeds matching four-part AssemblyVersion and FileVersion metadata required by the server and update client. If the variable is absent, the script falls back to the project default 1.0.0.

The Windows Desktop Build GitHub Actions workflow builds the self-contained EXE and per-user Inno Setup installer when desktop sources change on main. CI artifacts remain unsigned unless protected signing secrets are configured.

## Authenticode signing

Production distribution should use an organization-controlled code-signing certificate. The signing scripts accept a PFX only through protected environment variables:

- YAGODKA_CODESIGN_PFX_BASE64
- YAGODKA_CODESIGN_PFX_PASSWORD
- YAGODKA_CODESIGN_CERT_THUMBPRINT

The scripts verify the certificate thumbprint, validity period and code-signing usage, then sign and verify the EXE/installer. Never commit the PFX, password, thumbprint secret or decoded key material.

The backend independently verifies the uploaded Windows EXE with osslsigncode, checks its x64 PE structure and version resources, extracts the Authenticode signer identity, and compares its 40-character SHA-1 thumbprint with OTA_WINDOWS_PUBLISHER_THUMBPRINT. The configured product name must match OTA_WINDOWS_PRODUCT_NAME (default YAGODKA OTA). Unsigned EXEs or files signed by a different publisher are rejected.

## Windows update delivery

The Settings page includes an explicit **Check and download verified update** action for stable Windows x64. The Desktop client consumes the backend's exact Ed25519 envelope:

- canonical JSON payload bytes are compared with signed_payload_b64 before signature verification;
- Ed25519 signature and key_id are checked against the public key embedded in the Desktop binary;
- channel, artifact ID, product, Windows x64 architecture, version, publisher thumbprint, file size and SHA-256 are validated;
- the signed download path must resolve to the same HTTPS API origin;
- the downloaded bytes are streamed to a temporary file and checked against the signed size and SHA-256;
- Windows WinVerifyTrust checks the Authenticode signature and certificate chain, then the signer thumbprint, certificate validity, code-signing usage, ProductName and FileVersion are checked again.

The update EXE is moved to the selected destination only after all checks pass. The client never launches the file, silently installs it or replaces a running executable. Installation/self-update remains a separate future stage requiring a dedicated bootstrapper and recovery strategy.

### Trust pin configuration

Set these GitHub repository **Variables** before building a client that should check updates:

- OTA_BUILD_VERSION — stable three-part application version; increase it for every new published Desktop release.

- OTA_MANIFEST_PUBLIC_KEY_B64 — base64 encoding of the 32-byte Ed25519 public key corresponding to the backend signing seed.
- OTA_MANIFEST_KEY_ID — the same key identifier as backend OTA_MANIFEST_KEY_ID (default: primary).
- OTA_WINDOWS_PUBLISHER_THUMBPRINT — the exact 40-character SHA-1 thumbprint of the production Authenticode signer.

The backend receives the matching private seed only through OTA_MANIFEST_PRIVATE_KEY_B64 in its protected environment. Never place the private seed in GitHub Variables, source control, build arguments or Desktop settings. The public key and certificate thumbprint are trust pins and are embedded into the Desktop binary at build time. If any pin is absent, update checking fails closed.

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
