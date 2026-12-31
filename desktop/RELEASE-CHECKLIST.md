# YAGODKA OTA Desktop release checklist

This checklist is for the final Windows release pass. It is documentation only; none of the commands below are run by the desktop client or automatically during normal development.

## 1. Build environment

- [ ] Use a supported Windows x64 machine.
- [ ] Install the .NET 10 SDK.
- [ ] Install Inno Setup 6.
- [ ] Confirm the working tree is clean and the intended `main` commit is checked out.
- [ ] Keep signing values in protected process/CI environment variables; never place them in source files or command-line arguments.

## 2. Build the standalone executable

From the repository root, run:

```powershell
.\desktop\publish.ps1 -Runtime win-x64 -Configuration Release
```

Confirm that `desktop\artifacts\win-x64\YAGODKA OTA.exe` exists and starts on a clean Windows x64 user profile. The application is self-contained and should not require a separately installed .NET runtime.

## 3. Build the per-user installer

Run:

```powershell
.\desktop\build-installer.ps1
```

Confirm that `desktop\artifacts\installer\YAGODKA-OTA-Setup-x64.exe` exists. Install as a standard user (without elevation), launch from the Start menu, check the optional desktop shortcut, and verify uninstall behavior.

## 4. Signing

If release signing is required, provide all of these process environment variables through the protected release environment:

- `YAGODKA_CODESIGN_PFX_BASE64`
- `YAGODKA_CODESIGN_PFX_PASSWORD`
- `YAGODKA_CODESIGN_CERT_THUMBPRINT`

The signing script checks the pinned certificate, its validity and code-signing suitability, signs with SHA-256 and a trusted timestamp service, and verifies the resulting Authenticode signature and signer thumbprint.

If these values are absent, the scripts intentionally produce unsigned artifacts and print a warning. Do not distribute unsigned artifacts as trusted production releases.

## 5. Desktop smoke test

- [ ] Connect to the intended HTTPS backend using a non-production test account.
- [ ] Confirm that an incorrect password and a failed MFA attempt do not leave sensitive values in the UI.
- [ ] Confirm sign-out clears the local authenticated view, including when server sign-out fails.
- [ ] Confirm a session-expiry response returns the app to the sign-in screen.
- [ ] Check viewer, admin and owner permissions against the server.
- [ ] Import a test APK and confirm import does not publish it.
- [ ] Download a registered APK and compare its SHA-256 and size with the registry.
- [ ] Check release readiness, publish and rollback only in a test channel.
- [ ] Exercise rollout start, advance, pause, resume and rollback only with test telemetry.
- [ ] Check GitHub release import without publishing.
- [ ] Enroll and disable MFA on a disposable test account.
- [ ] Check audit history, storage status, backup archive listing and read-only archive verification.
- [ ] Check minimize-to-tray, notifications, refresh and exit behavior.
- [ ] Run Settings connection diagnostics and confirm the API metadata and database readiness status are displayed separately.
- [ ] Confirm changing the saved API address affects the next sign-in only.
- [ ] Confirm remote API access requires HTTPS and that HTTP is accepted only for loopback development.

## 6. Update security boundary

Automatic update installation remains disabled. Before enabling it, a separate implementation and review must connect all of the following:

1. A pinned publisher certificate and an explicit certificate-rotation policy.
2. Detached manifest signature verification.
3. Strict download-host allowlisting.
4. Downloaded package size and SHA-256 verification.
5. Authenticode verification of the actual downloaded executable against the pinned publisher thumbprint.
6. Reparse-point and file-replacement protections.
7. A safe install/rollback strategy and explicit user-visible update consent.

Manifest metadata alone does not prove that the downloaded executable has a valid Authenticode signature. The package verifier script is a separate verification step and is not currently wired into an automatic updater.

## 7. CI artifact handoff

- [ ] Confirm the `Windows Desktop Build` workflow completed successfully for the intended `main` commit.
- [ ] Download the `YAGODKA-OTA-Windows-x64` artifact and confirm it contains the standalone EXE and installer.
- [ ] Compare the artifact's source commit with the release commit; do not distribute an artifact from a different revision.
- [ ] Treat unsigned artifacts as development/test outputs only.

## 8. Release evidence

Record the following with the release:

- Git commit SHA.
- Windows version and architecture.
- .NET SDK and Inno Setup versions.
- EXE and installer SHA-256 values.
- Authenticode status and signer thumbprint (or an explicit unsigned status).
- Smoke-test result and any known limitations.

Do not mark the desktop release as validated until the Windows build, installer, signing (when required), and smoke-test steps have actually completed.
