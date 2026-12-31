# YAGODKA OTA

Self-hosted release control plane and native Windows administration application for distributing the **YAGODKA OTA Windows x64 EXE**.

## Current implementation

- FastAPI backend and native Windows 10/11 administration client built with .NET 10 / WPF.
- PostgreSQL persistence with SQLAlchemy and Alembic migrations.
- Stable and beta release channels for Windows x64.
- Immutable Windows EXE registry with streamed SHA-256 verification.
- PE validation, version-resource extraction, Authenticode signature verification and pinned publisher-certificate checks.
- Private local or S3-compatible artifact storage and GitHub Releases import for EXE assets.
- Audited publication/rollback, staged rollout controls and telemetry.
- Argon2id administrator authentication, HttpOnly sessions, CSRF, RBAC, TOTP MFA and audit history.
- Backup scheduler, local/remote backup replication, strict archive verification and CLI-only disaster recovery.
- GitHub Actions workflow builds the self-contained Windows x64 administration EXE and per-user installer.

The current release artifact is a Windows executable. Android APK upload, Android package IDs and Android signing checks are no longer part of the active release workflow. The database migration retains old registry rows as legacy data; the active API and Desktop interface expose Windows EXE builds and channels only.

## Release channels

- stable-windows-x64
- beta-windows-x64

A build is registered before publication. Publication is a separate audited operation. Rollback moves the channel pointer to an earlier immutable EXE, but only after the previous file passes fresh size, SHA-256, Authenticode and publisher-pin checks.

## Windows EXE acceptance requirements

The backend accepts only a regular Windows x64 PE EXE with:

- ProductName = YAGODKA OTA by default (configurable with OTA_WINDOWS_PRODUCT_NAME);
- valid four-part Windows file-version metadata;
- a valid Authenticode signature and certificate chain;
- a signer certificate whose SHA-1 thumbprint matches OTA_WINDOWS_PUBLISHER_THUMBPRINT;
- a file size within OTA_WINDOWS_MAX_UPLOAD_BYTES.

The backend verifies the Authenticode signature using osslsigncode and extracts the signer identity using OpenSSL. The container installs these tools. Do not configure a publisher thumbprint until the actual production code-signing certificate has been selected and reviewed. Unsigned CI builds are not accepted into the release registry.

The Desktop project embeds the product and version resources used by the inspector. Its signing scripts accept the PFX only through protected environment variables; never commit the PFX, password, thumbprint secret or decoded key material.

## Local deployment

1. Copy the root .env.example to .env.
2. Replace the PostgreSQL password with a strong random value.
3. Configure OTA_WINDOWS_PUBLISHER_THUMBPRINT with the exact 40-character SHA-1 thumbprint of the trusted code-signing certificate.
4. Keep S3 credentials, MFA encryption keys, manifest keys and administrator secrets outside source control.
5. Start the stack with docker compose up --build.

The API listens on http://127.0.0.1:8000 by default. Keep it behind HTTPS and an authenticated reverse proxy before exposing it beyond localhost. The artifact volume is private and is not served as a public static directory. Database schema migrations run before the API starts.

## Administrator access

There is no public registration. Create the first account from the backend container after applying migrations:

    docker compose exec api python -m app.cli --username owner --role owner

The command prompts for the password twice. Passwords are hashed with Argon2id. Administrator roles are owner, admin, and viewer. Upload, publish and rollback require an authenticated owner/admin session and a valid CSRF token. Sessions use random opaque cookies; only SHA-256 token hashes are stored. Cookies are HttpOnly and SameSite=Lax, and Secure in production.

## Publication safety

Before publish, rollback, rollout progression, manifest generation or artifact download, the backend checks the active Windows release registry and the target artifact. It verifies actual stored bytes, size, SHA-256, Authenticode validity and the pinned publisher thumbprint. Critical system-integrity failures block release operations. Rollout pause remains available as an emergency control.

The public update manifest is signed with Ed25519. The Windows Desktop client verifies the exact canonical payload against an embedded public-key pin and key ID, checks the channel, product, architecture, version, publisher thumbprint, size and SHA-256, then downloads the EXE from the same API origin. The downloaded file is checked again for SHA-256, Windows Authenticode trust, certificate validity, pinned publisher identity and version resources. The current workflow is deliberately manual: the verified EXE is saved to a user-selected path and is never executed, installed or used to replace a running process automatically.

Configure the manifest key pair before distributing an updater-enabled Desktop build. Generate a fresh Ed25519 key pair offline; store only the base64 32-byte private seed in the backend environment variable OTA_MANIFEST_PRIVATE_KEY_B64, and store the matching base64 public key in the GitHub Actions repository variable OTA_MANIFEST_PUBLIC_KEY_B64. Set the same key identifier in backend OTA_MANIFEST_KEY_ID and GitHub variable OTA_MANIFEST_KEY_ID. Set the exact production code-signing certificate SHA-1 thumbprint in backend OTA_WINDOWS_PUBLISHER_THUMBPRINT and GitHub variable OTA_WINDOWS_PUBLISHER_THUMBPRINT. The public key and thumbprint are public trust pins, not secrets; the private manifest seed and code-signing PFX/password remain protected secrets. If any Desktop pin is missing, update checks fail closed. Changing a signing key requires a coordinated new Desktop build with the new public pin.

The GitHub Actions Desktop build also reads OTA_BUILD_VERSION (a stable three-part version, increased for each release) and embeds the three trust pins in the binary. Authenticode PFX material is read only from protected GitHub Secrets. The Windows client does not silently install, execute or replace an update.

## Backup and recovery

Backups contain the PostgreSQL database, the immutable artifact registry and the bytes of every registered artifact. Each artifact is streamed and verified against its registry size and SHA-256 before the archive is finalized. Windows EXE records also preserve artifact type and publisher thumbprint. Restore remains a server-side CLI operation under the exclusive maintenance lock; the API does not expose remote-shell or destructive restore controls.

After a restore, the current database migrations are reapplied, then the read-only system-integrity audit verifies the Windows EXE registry and publisher trust. A blocked report prevents publication and rollout progression until the issue is resolved. Restore never silently replaces conflicting immutable objects.

## Repository layout

- backend/ — FastAPI, SQLAlchemy, Alembic, Windows PE/Authenticode inspection, artifact storage and backup tooling.
- desktop/ — native Windows administration application, code-signing scripts and installer.
- web/ — legacy browser dashboard retained during the transition.
- .github/workflows/ — Windows x64 build workflow.

Never commit production secrets, code-signing certificates, PFX files, tokens or .env files.
