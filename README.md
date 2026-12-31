# YAGODKA OTA

Self-hosted release control plane for YAGODKA NEXT Android APK updates.

## Current implementation

- FastAPI backend and native Windows administration application (.NET 10 / WPF). The legacy React dashboard remains temporarily during the transition; the desktop app is the primary operator interface.
- PostgreSQL persistence with SQLAlchemy and Alembic migrations.
- Four seeded release channels: stable/beta × akane/vk-stock.
- Immutable APK registry, server-side APK inspection, Android `apksigner` verification, package ID and trusted signing-certificate checks.
- Argon2id administrator authentication, HttpOnly sessions, CSRF protection, RBAC, TOTP MFA and audit history.
- Private local or S3-compatible artifact storage, GitHub Releases import and verified APK download.
- Release readiness checks, audited publication/rollback and staged rollout with telemetry and automatic pause thresholds.
- Ed25519-signed per-channel update manifests.
- Backup scheduler, local/remote backup replication, strict archive verification and disaster-recovery CLI.
- Backup health diagnostics verify the newest local archive's manifest and SHA-256 contents, report scheduler freshness and consecutive failures, and compare the latest archive's size/hash metadata with the remote vault. Remote metadata matching is not represented as a full remote read-back verification.
- Native desktop workspaces for overview, APK registry, GitHub Releases, release channels, rollout, administrators, MFA, audit history, storage and backup archive verification.
- GitHub Actions workflow for self-contained Windows x64 EXE publishing. See [desktop/README.md](desktop/README.md).

APK import requires an authenticated `owner` or `admin` session and a valid CSRF token. Uploading an APK only registers an immutable artifact; it does not publish to a channel.

## Release channels

- `stable-akane`
- `stable-vk-stock`
- `beta-akane`
- `beta-vk-stock`

Publication is a separate audited action. Rollback moves a channel pointer to an earlier immutable artifact; both operations create audit events.

## Local deployment

1. Copy the root `.env.example` to `.env`.
2. Replace the example PostgreSQL password with a strong random value.
3. Keep `OTA_UPLOAD_TOKEN` empty until the upload workflow is ready to be used by an administrator. When enabled, set a long random secret and keep it outside source control.
4. Start the stack with `docker compose up --build`.
5. The API listens on `http://127.0.0.1:8000` by default. Keep it behind HTTPS and an authenticated reverse proxy before exposing it beyond localhost.

The APK volume is private and is not served as a public static directory. Database schema migrations run before the API starts. GitHub source settings are passed to the API container from the root `.env` file.

## API health checks

- `GET /health` remains a backward-compatible process liveness response.
- `GET /health/live` is the explicit liveness probe and does not depend on external services.
- `GET /health/ready` checks database connectivity with a lightweight `SELECT 1`; it returns HTTP 200 only when the database is reachable and HTTP 503 otherwise. The response exposes only dependency status, not connection details or credentials.
- Docker Compose configures the API container healthcheck against `/health/ready`, so an API process with an unavailable database is not reported as healthy.

These endpoints do not replace backup verification, artifact-storage checks, or a full operational monitoring system.

### Backup recovery status

- `GET /api/v1/backups/status` reports a sanitized overall status, local archive count, latest archive integrity result, scheduler freshness/failures, and remote vault replication state.
- The latest local archive is checked against its embedded manifest and SHA-256 descriptors. A corrupt or unreadable archive is reported as an integrity error.
- Remote replication status distinguishes an unavailable vault, a missing latest archive, a metadata mismatch and a size/SHA-256 metadata match. The latter is explicitly a metadata check; it is not a full download-and-rehash of the remote object.
- Scheduler error details are not returned by the status API; only the presence of a recent error is exposed, so command output or credentials cannot leak into the desktop summary.
- `POST /api/v1/backups/verify` remains the explicit full archive verification action. `GET /api/v1/system/integrity` returns a read-only consistency audit for channels, publications, rollouts, telemetry, audit history, administrator accounts, MFA decryptability and active sessions. Backup restore remains a server-side CLI operation.


## Artifact storage diagnostics

- `GET /api/v1/storage/status` is available to authenticated administrators and reports a sanitized operational summary without exposing filesystem paths, bucket names, credentials or raw provider errors.
- Local storage reports volume capacity, free space, top-level APK count and stored bytes. It performs a short-lived create/write/remove probe to verify that the API process can write to the configured directory; the probe file is removed immediately.
- S3-compatible storage reports whether the configured bucket endpoint can be reached. A bucket reachability check does not prove that the configured identity can upload or delete objects, so write capability is deliberately reported as unknown rather than guessed.
- Storage status is diagnostic only. It does not repair permissions, create buckets, modify APKs or delete stored artifacts.

## Security notes

- SHA-256 identifies the exact uploaded bytes; it does not establish publisher identity.
- APK imports are rejected unless Android `apksigner verify` succeeds and both the package ID and signer SHA-256 match the selected variant's configured allowlist. The API container must have Android SDK Build Tools (`apksigner`) installed and reachable via `APK_APKSIGNER_PATH`. Missing tool/configuration fails closed. Configure `OTA_PACKAGE_ID_AKANE`, `OTA_PACKAGE_ID_VK_STOCK`, `OTA_CERT_SHA256_AKANE` and `OTA_CERT_SHA256_VK_STOCK` through deployment secrets/environment; never guess these values.
- Upload-token protection is an interim machine credential, not the final administrator authentication system.
- The native Kotlin updater and production deployment hardening remain future work.
- Android installation must always use the system installation flow and user confirmation.
- Never commit production secrets, signing keys, keystores, tokens or `.env` files.

## Windows desktop application

The primary administration experience is being moved to a native Windows executable. The WPF client connects directly to the existing FastAPI service over HTTPS; the backend remains responsible for authentication, role enforcement, APK verification, immutable artifact storage, release publication, rollout state, audit history and backups. No database passwords, GitHub tokens, S3 credentials, APK signing keys or manifest private keys are embedded in the EXE.

The desktop client includes administrator sign-in and MFA management, overview, APK registry/import, GitHub Releases import, release channel publication and rollback, staged rollout controls and telemetry, owner-only administrator management, audit history, storage/backup status, archive browsing and integrity verification. Backup restore remains a deliberate server-side CLI operation. Publishing always runs the server-side release-readiness checks and requires a separate confirmation. Viewer role is read-only. Build a self-contained Windows x64 executable with:

```powershell
dotnet publish desktop/Yagodka.Ota.Desktop/Yagodka.Ota.Desktop.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true
```

GitHub Actions also produces a downloadable Windows x64 build artifact whenever desktop sources change on `main`. See [desktop/README.md](desktop/README.md) for setup and API-origin requirements. The desktop client sends the API origin for the existing login/CSRF checks; include that HTTPS origin in `OTA_ALLOWED_ORIGINS`.

## Architecture

- `backend/` — FastAPI, SQLAlchemy, Alembic and APK inspection.
- `desktop/` — native Windows administration application and single-file EXE publishing workflow.
- `web/` — legacy React dashboard retained during migration; not required by the desktop client.
- `android/` — planned Kotlin updater integration.
- `deploy/` — deployment configuration.

## License

License to be selected before public distribution.


## Administrator access

There is no public registration. Create the first account from the backend container after applying migrations:

```bash
python -m app.cli --username owner --role owner
```

The command prompts for the password twice; passwords must be 12–256 characters and are hashed with Argon2id. Administrator roles are `owner`, `admin`, and `viewer`. Upload requires an authenticated owner/admin session plus a CSRF token. Sessions use random opaque cookies; only SHA-256 token hashes are stored in the database. Cookies are HttpOnly and SameSite=Lax, and Secure in production. Login attempts are throttled in the database. Set `OTA_ALLOWED_ORIGINS` to the exact HTTPS frontend origins before production deployment.

The API exposes `POST /api/v1/auth/login`, `GET /api/v1/auth/me`, `POST /api/v1/auth/csrf`, and `POST /api/v1/auth/logout`. The CSRF endpoint rotates and returns a token for the current session; the `/me` endpoint remains read-only. Owners can change administrator roles through the audited owner-only role endpoint; the API prevents demoting the last active owner. TOTP MFA enrollment and verification are enabled. Configure the encryption key before enrolling accounts.


### Managing administrator accounts

The owner can list accounts with `GET /api/v1/admins` and update a role or disable/enable an account with `PATCH /api/v1/admins/{admin_id}`. These mutation requests require the current session's `X-CSRF-Token`. Disabling an account revokes all of its active sessions. The API prevents demoting or disabling the last active owner. The dashboard exposes these controls only to owner accounts. Account provisioning remains a backend CLI operation; public registration is intentionally unavailable.


### Publishing and rollback

Verified APK artifacts are immutable. An owner or admin can publish a matching variant to a release channel with `POST /api/v1/channels/{channel_id}/publish` and JSON `{"build_id":"..."}`. The operation updates only the channel's current-artifact pointer and records a publication plus audit event; it does not rewrite the APK. `POST /api/v1/channels/{channel_id}/rollback` moves the pointer to the previous publication. Both operations require an authenticated owner/admin session and a valid CSRF token. The channel list exposes the current artifact ID. The dashboard can select compatible registered artifacts and trigger publish/rollback. The GitHub workspace can import a selected release asset into a channel candidate slot, after which the artifact appears preselected in that channel's publication controls. The publish operation runs server-side readiness checks and rejects missing/mismatched package identity, signer fingerprint, missing artifact files, size mismatches or SHA-256 mismatches. Before publish and rollout start/advance/resume, the server also runs the system-wide integrity audit; critical registry, administrator/MFA or artifact-storage inconsistencies block release operations. Emergency pause remains available. Rollback remains available only when its specific previous APK passes a fresh size and SHA-256 verification. This includes streaming every registered APK from its configured storage provider and comparing the actual bytes with the registered size and SHA-256. Same-version and downgrade publications require an explicit confirmation flag; rollback remains a separate audited pointer change. Before publication, `GET /api/v1/channels/{channel_id}/release-readiness?build_id=...` checks variant, configured package ID, trusted signer fingerprint, artifact presence, actual size and actual SHA-256. It also compares versionCode with the currently published build. Missing or mismatched trust/storage checks block publishing; same-version and downgrade publications require an explicit browser confirmation.


### Signed updater manifests

The public endpoint `GET /api/v1/manifest/{channel_id}` first streams the currently published APK and verifies its actual size and SHA-256; it refuses to sign a manifest when the artifact is missing or corrupt. It then returns a JSON payload, its exact canonical UTF-8 bytes as `signed_payload_b64`, and an Ed25519 signature. The updater must verify the signature over the decoded `signed_payload_b64` bytes first, then parse those same bytes as JSON; it must not reconstruct JSON for signature verification. The payload identifies the currently published immutable artifact and includes its version, package ID, SHA-256, APK signer fingerprint, size and download path. The corresponding APK is available from `GET /api/v1/artifacts/{build_id}/download`; the endpoint re-verifies the stored bytes against registry size and SHA-256 before serving. The response is immutable-cacheable because artifact IDs never change.

Generate a key pair locally from the backend directory:

```bash
python -m app.manifest_keys
```

Store the printed private-key base64 value only in the deployment secret `OTA_MANIFEST_PRIVATE_KEY_B64`. Pin the matching public-key base64 value in the Android updater, together with the configured `OTA_MANIFEST_KEY_ID`. Never commit the private key. The manifest endpoint fails closed with HTTP 503 when the signing key is absent or invalid. Key rotation requires shipping the new public key in an updater release before switching the server key ID.


## Administrator two-factor authentication (TOTP)

Administrators can enroll an authenticator app from the signed-in control panel. Enrollment is not active until a current six-digit code is confirmed. Once enabled, sign-in requires the password and a valid TOTP code. Enrollment, enablement, disablement, and failed MFA checks are recorded in the audit log.

The server encrypts both pending and active TOTP secrets at rest using Fernet. Configure `OTA_TOTP_ENCRYPTION_KEY` as a deployment secret before enabling MFA. Generate a key locally with:

```bash
cd backend
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Store the output only in the deployment secret manager or protected environment configuration. Do not commit it, paste it into issue trackers, or reuse the Ed25519 manifest signing key. Keep a protected backup: losing this key makes existing encrypted MFA secrets unreadable. The API fails closed for MFA verification if the key is missing or invalid.



### GitHub Releases source

The dashboard's GitHub workspace reads release metadata and asset information from the repository configured by `GITHUB_REPOSITORY`. The default example points to `DarkRoyalty/Ogonek22222222`. Set `GITHUB_TOKEN` in the deployment environment for private repositories or to use authenticated API limits. The token is never returned by the API or shown in the browser. The integration discovers releases and links to assets. An administrator can import an APK directly into a selected channel's candidate slot; it does not publish automatically. Every imported APK must continue through the existing package ID, signer certificate, size and SHA-256 verification pipeline.

The authenticated endpoints are:

- `GET /api/v1/integrations/github` — source configuration status without exposing credentials.
- `GET /api/v1/integrations/github/releases?limit=20` — release metadata and attached assets.
- `POST /api/v1/integrations/github/import` — imports one APK asset by GitHub asset ID, selected variant and intended channel. The server downloads it with a strict size bound, then performs the same package ID, signer certificate, APK integrity and duplicate SHA-256 checks as a browser upload. The intended channel is recorded in the audit details. Import is audited and never publishes automatically.

### Artifact storage

The default provider is private local filesystem storage configured with `APK_STORAGE_DIR` (or the Docker volume mounted at `/var/lib/yagodka-ota/apks`). An optional S3-compatible provider supports AWS S3 and MinIO. Select it with `OTA_STORAGE_PROVIDER=s3`; configure `OTA_S3_BUCKET`, `OTA_S3_REGION`, optional `OTA_S3_ENDPOINT_URL` (MinIO endpoint), `OTA_S3_ACCESS_KEY_ID`, `OTA_S3_SECRET_ACCESS_KEY`, `OTA_S3_PREFIX` and `OTA_S3_FORCE_PATH_STYLE=true` for MinIO deployments that require path-style addressing. Leave the provider as `local` for the default filesystem mode. The API container needs outbound HTTPS access to the object-storage endpoint.

S3 objects are uploaded under immutable UUID-based keys and remain private: the dashboard and Android updater download through the OTA API, never through public bucket URLs or browser-visible credentials. The API uses the S3 SDK's server-side object operations; no presigned URL or public ACL is issued. Configure bucket-level public access blocking and least-privilege credentials that permit only the required bucket operations (head bucket, `s3:ListBucket` restricted to the configured prefix so missing objects can be distinguished from access-denied responses, get, put and delete for the configured prefix, plus multipart-upload operations such as create, complete, abort and list-parts when required by the SDK). Storage status is available from authenticated `GET /api/v1/storage/status`; it checks bucket connectivity without scanning every object or exposing the bucket name, endpoint, credentials or filesystem path. S3 capacity and artifact totals are intentionally reported as unavailable rather than running expensive bucket-wide scans.

Every registry key includes its provider identity (`local:` or `s3:`), and unprefixed historical keys are interpreted as local. Changing the configured default provider therefore does not redirect existing artifacts. Switching providers does not automatically migrate existing APKs; keep each provider's credentials and data available for all artifacts already registered. Plain FTP is intentionally not supported.

#### Verified storage migration

Use the backend migration command to move registered APKs without changing their bytes or publication history. It is a dry run unless `--apply` is supplied:

```bash
# Preview local -> S3 migration
docker compose exec api python -m app.storage_migration_cli --target-provider s3

# Copy, verify SHA-256 + size, then switch registry pointers
docker compose exec api python -m app.storage_migration_cli --target-provider s3 --apply

# Reverse direction: S3 -> local
docker compose exec api python -m app.storage_migration_cli --target-provider local
docker compose exec api python -m app.storage_migration_cli --target-provider local --apply
```

Optional filters: `--build-id <uuid>`, `--variant <variant>`, and `--limit <count>`. The command streams each source artifact to temporary local storage, verifies it against the registry, writes the destination object, reads the destination back and verifies SHA-256 and size again. Only then does it update that build's `storage_key` and add an audit event. It can resume after an interrupted run by verifying and reusing an already-copied destination object. Original source objects are never deleted automatically.

Keep both source and target storage reachable during migration. Configure S3 credentials even when the active default provider is still `local`; the migration command selects its target explicitly. After migrating the complete registry, change `OTA_STORAGE_PROVIDER` for subsequent uploads and restart the API. Take a database backup first, and retain the original storage until the new deployment has been operationally confirmed.


### Staged rollout

A published artifact can be released gradually per channel. Start a rollout at **Internal / test**, then advance manually through **5% → 25% → 50% → 100%**. Each transition, pause, resume and rollback is written to the administrator audit log. The rollout state is persisted separately from immutable APK artifacts and is included in the Ed25519-signed channel manifest as `rollout.status`, `rollout.stage` and `rollout.percent`.

The dashboard can pause or resume a rollout, advance one stage at a time, or stop and roll the channel pointer back to the previous publication. A normal channel rollback also marks an active rollout as rolled back. Rollout start requires the selected artifact to already be published to that channel and to pass the existing readiness checks.

**Android integration status:** the YAGODKA NEXT source now contains a client that verifies the signed manifest, computes a stable SHA-256 device cohort from the installation UUID + channel + signed salt, applies rollout percentages, validates the APK package/signing certificate/hash, and opens Android's system installer. It remains disabled until the Android build receives `YAGODKA_OTA_BASE_URL` and the pinned public key as Gradle properties, then ships to users. Internal/test is debug-build-only.

The Android updater also reports anonymous download/install/failure events. The backend stores only an HMAC hash of the installation UUID. Once `OTA_TELEMETRY_HASH_KEY` is configured and clients ship, the dashboard shows real metrics and can automatically pause an active rollout when the configured failure threshold is crossed. It does not automatically roll back.


### Rollout telemetry and automatic pause

The Android updater can report `downloaded`, `installed` and `failed` events to `POST /api/v1/telemetry/rollout`. It sends a random installation UUID, channel ID, artifact ID, event and optional short failure code. The API stores only an HMAC-SHA256 hash of that installation UUID; the raw identifier is not persisted. The HMAC key is supplied as `OTA_TELEMETRY_HASH_KEY` (minimum 32 characters) and must be kept in the deployment secret store. Repeated reports for the same installation, channel, artifact and event are deduplicated. Requests are rate-limited per peer address using an HMAC-derived rate-limit key; the raw IP address is not stored by this telemetry limiter.

The authenticated channel metrics endpoint is `GET /api/v1/channels/{channel_id}/rollout/metrics`. It reports unique installations, downloads, successful installs, failures and the failure rate for the current rollout artifact. Configure automatic pause with `OTA_ROLLOUT_AUTO_PAUSE_FAILURE_RATE` (default 0.10) and `OTA_ROLLOUT_AUTO_PAUSE_MIN_SAMPLE` (default 20). Once the minimum completed-install sample is reached, a failure rate at or above the threshold automatically pauses an active rollout and writes a system audit event. It never automatically rolls back an artifact.

Telemetry is optional until the Android updater sends events. Without `OTA_TELEMETRY_HASH_KEY`, the ingestion endpoint fails closed with HTTP 503; rollout control and signed manifests remain available.


## YAGODKA OTA updater

The application contains an optional signed OTA checker and staged-rollout client. It is disabled unless the following Gradle properties are supplied locally or through the protected build environment:

```properties
YAGODKA_OTA_BASE_URL=https://ota.example.com
YAGODKA_OTA_MANIFEST_PUBLIC_KEY_B64=<pinned-public-key-from-OTA-key-generation>
YAGODKA_OTA_CHANNEL=stable-akane
YAGODKA_OTA_VARIANT=akane
```

Generate the Ed25519 keypair using `backend/app/manifest_keys.py` in the YAGODKA OTA repository. Store only the private key in the OTA backend secret `OTA_MANIFEST_PRIVATE_KEY_B64`; pin the matching public key in `YAGODKA_OTA_MANIFEST_PUBLIC_KEY_B64` for the Android build. Do not commit either deployment configuration or private key. The manifest key ID is currently pinned as `primary`.

The updater verifies the Ed25519 signature over the exact signed payload bytes, checks channel, package ID, variant and increasing versionCode, applies a stable SHA-256 device cohort using the signed rollout salt, downloads only from the configured HTTPS host, verifies APK size, SHA-256 and signing-certificate fingerprint, and then opens Android's system package installer. It never performs a silent install. Internal/test rollout is available only to debug builds; release builds enter the percentage cohort stages.

A random installation UUID is stored locally and sent only with rollout telemetry. The OTA backend HMAC-hashes it before persistence. A successful installation is reported on the next app launch after the installed versionCode reaches the pending target. Set the OTA telemetry HMAC key on the backend to enable reporting.


## Database and APK backups

A dedicated Compose service creates a complete backup archive containing a PostgreSQL custom-format dump, a registry snapshot and every registered APK. APK bytes are streamed and checked against the registry SHA-256 and size before the archive is finalized. The resulting archive is verified again immediately after creation. Backup files are written with owner-only permissions to the persistent `ota_backups` Docker volume; the service never deletes source artifacts.

The scheduler runs once immediately after startup, then every `OTA_BACKUP_INTERVAL_SECONDS` (default 86400 seconds). Failed runs retry after `OTA_BACKUP_RETRY_SECONDS` (default 900 seconds); the dashboard marks backups overdue after the configured interval plus `OTA_BACKUP_OVERDUE_GRACE_SECONDS` (default 7200 seconds). Retention uses generations rather than a single age cutoff: keep the newest archive from each of the latest 7 days, 4 weeks and 12 months by default (`OTA_BACKUP_KEEP_DAILY`, `OTA_BACKUP_KEEP_WEEKLY`, `OTA_BACKUP_KEEP_MONTHLY`). Older local archives are pruned only after a successful backup cycle; when a remote vault is configured, an old archive is retained unless its remote object has matching size and SHA-256 metadata. Keep an additional off-host copy of the backup volume: a Docker volume on the same host is not protection against host or disk loss. For production, place the backup volume on encrypted storage or replicate it to a separately protected, encrypted off-site destination. Database backups contain administrator hashes and encrypted MFA secrets, so restrict access accordingly. Preserve `OTA_TOTP_ENCRYPTION_KEY` separately; losing it prevents decrypting backed-up MFA secrets.

Manual operations:

```bash
# Create a backup immediately
docker compose exec backup python -m app.backup_cli --create

# List archives
docker compose exec backup python -m app.backup_cli --list

# Verify an archive and all contained SHA-256 hashes
docker compose exec backup python -m app.backup_cli --verify /var/lib/yagodka-ota/backups/yagodka-ota-YYYYMMDDTHHMMSSZ.tar

# Run a read-only restore readiness report (checks pg_restore, target PostgreSQL and APK storage)
docker compose --profile maintenance run --rm restore --preflight /var/lib/yagodka-ota/backups/yagodka-ota-YYYYMMDDTHHMMSSZ.tar

# Audit the live restored system without changing any data
docker compose exec api python -m app.backup_cli --verify-system

# Preview restore (does not change the database)
docker compose --profile maintenance run --rm restore --restore /var/lib/yagodka-ota/backups/yagodka-ota-YYYYMMDDTHHMMSSZ.tar
```

The authenticated Desktop Storage workspace also offers **Preflight restore** for a selected archive. It reports `READY`, `WARNING` or `BLOCKED`, including archive integrity, PostgreSQL tool/server compatibility, target database reachability and existing/missing APK objects. The administrator-only `POST /api/v1/backups/preflight` endpoint is read-only. It never restores data, creates a safety backup, writes to artifact storage or changes the target database. `WARNING` means some APK objects are absent and would need to be restored; for S3, read access is checked but write permission cannot be confirmed without changing the bucket. `BLOCKED` means a compatibility, connectivity or integrity requirement is not satisfied. A preflight report is not a guarantee that a later maintenance restore will succeed. The restore command intentionally stops at a verified dry-run. A destructive database restore must be performed as a controlled maintenance operation using the dedicated `restore` service under the `maintenance` Compose profile. The restore process takes an exclusive PostgreSQL advisory lock; API traffic and scheduled backup work acquire compatible shared locks, so new requests wait and in-flight work drains before replacement. The process creates a fresh safety backup and restores matching APK objects and PostgreSQL under that lock. For local APK storage, preserve the complete `apk_storage` volume together with the database archive. For S3, take a versioned or independently replicated snapshot of the configured artifact prefix. Do not restore only the database while its referenced APK objects are missing. After restoration, run the backup verifier and the release-readiness checks before reopening publishing and rollout controls.

The archive contains the PostgreSQL dump and APKs, but not deployment secrets, TLS keys, Ed25519 manifest private keys or the TOTP encryption key. Back up those secrets separately in a secret manager. The backup service uses the same database and artifact-storage credentials as the API and has read-only access to the local APK volume.


### Off-site backup replication and monitoring

For disaster recovery beyond the Docker host, configure a **separate private S3-compatible backup bucket**. Use dedicated credentials with access only to the backup bucket/prefix; do not reuse the artifact bucket credentials if separate credentials can be issued. Set `OTA_BACKUP_S3_BUCKET`, `OTA_BACKUP_S3_REGION`, optional `OTA_BACKUP_S3_ENDPOINT_URL`, `OTA_BACKUP_S3_ACCESS_KEY_ID`, `OTA_BACKUP_S3_SECRET_ACCESS_KEY` and `OTA_BACKUP_S3_PREFIX` in the protected deployment environment. Enable bucket versioning and server-side encryption, block public access, and use lifecycle policies that are at least as long as the required recovery window.

The backup worker verifies a local archive before uploading it. It then checks the remote object's size and stored SHA-256 metadata. If the remote key already exists, it is accepted only when its size and checksum metadata match; otherwise the operation fails closed. Remote replication failure does not delete the local archive and prevents the scheduler from applying retention cleanup during that failed cycle.


#### Backup health alerts and retention

The Storage dashboard now reports the scheduler's last attempt and last successful backup, overdue state, consecutive failures, alert delivery state and active generation-retention policy. The scheduler persists this state in the backup volume so it survives container restarts. A failure triggers an optional HTTPS webhook notification; repeat alerts are throttled by `OTA_BACKUP_ALERT_COOLDOWN_SECONDS` (default six hours). Configure `OTA_BACKUP_ALERT_WEBHOOK_URL` only with a trusted HTTPS endpoint. The webhook receives a short operational message and error class, not credentials or exception text. If no webhook is configured, failures remain visible in the dashboard and worker logs.

PostgreSQL backup creation exports a repeatable-read MVCC snapshot and uses that same snapshot for both `pg_dump` and the build-registry manifest. This prevents a concurrent upload from producing a database dump and artifact list from different points in time. Archive verification rejects unexpected entries, links, non-regular files, duplicate paths, mismatched registry/artifact IDs, and checksum or size discrepancies before restore begins. S3-compatible backup vaults can use `OTA_BACKUP_S3_FORCE_PATH_STYLE=true` for MinIO endpoints.

Manual remote replication:

```bash
docker compose exec backup python -m app.backup_cli --replicate /var/lib/yagodka-ota/backups/yagodka-ota-YYYYMMDDTHHMMSSZ.tar
```

The authenticated dashboard endpoint `GET /api/v1/backups/status` reports local archive count, latest archive metadata, remote-vault connectivity and whether the latest local archive is present remotely. The Storage workspace displays these values. A connected bucket alone is not a successful backup; the latest-copy indicator must report **Present**.

#### Disaster recovery sequence

1. Provision a replacement host and install the same or compatible PostgreSQL major version and the same YAGODKA OTA release.
2. Recover the deployment secrets separately, including PostgreSQL credentials, `OTA_TOTP_ENCRYPTION_KEY`, manifest signing private key and S3 credentials. Never expect these secrets to be inside the archive.
3. Retrieve the selected archive from the remote vault to a protected local path. Verify it with `python -m app.backup_cli --verify <archive>` before any restore operation.
4. Run the read-only preflight with the maintenance-profile restore service. The apply operation acquires the exclusive advisory lock automatically; it waits for active API requests and the scheduled backup job, then creates a fresh safety backup. A separate stop of the API and backup worker is not required for this coordinated path.
5. The restore command restores only missing immutable artifact objects referenced by the archive manifest to their original provider/key locations and refuses conflicting existing objects. For disaster recovery to a replacement host, provision or restore the matching artifact storage first; do not change database registry pointers to a different provider without a separately planned migration.
6. The restore command applies PostgreSQL using the matching `pg_restore` tooling in a single transaction. SQLite archives remain verification-only and are not accepted by automated restore.
7. Verify every restored artifact against the manifest SHA-256 and size, then start the API and run release-readiness checks before re-enabling publishing or rollout operations.

The restore CLI defaults to a verified **dry-run**. Its archive parser validates the exact manifest-to-file inventory and rejects links, unexpected files, path traversal, duplicate entries and mismatched registry/artifact metadata before it touches storage. Its apply path requires both `--apply --confirm-restore` and the explicit `OTA_RESTORE_ACK=I_UNDERSTAND_DATABASE_REPLACEMENT` environment acknowledgement. It first acquires an exclusive PostgreSQL advisory maintenance lock, waits for in-flight API requests and scheduled backup work to finish, reruns the read-only preflight, and creates a fresh pre-restore safety backup. It then restores missing immutable APK objects, refuses conflicting existing objects, and only then invokes `pg_restore`. API requests wait while the lock is held and return a retryable `503` if the lock cannot be acquired within five seconds; the scheduled backup worker, manual backup CLI operations and API startup migrations use the same shared lock. The lock is released automatically when the restore process exits, including on failure. It supports PostgreSQL-format archives; SQLite archives remain verification-only. Use the dedicated `restore` Compose service under the `maintenance` profile: it has writable access to the APK and backup volumes, while the always-on backup scheduler retains read-only APK access. This is a controlled operator procedure, not an unattended failover system. Restoring database state without its corresponding APK objects can leave channels pointing at unavailable artifacts.


Remote recovery commands:

```bash
# Download a named archive from the private remote vault and verify it
docker compose run --rm backup python -m app.backup_cli --download-remote yagodka-ota-YYYYMMDDTHHMMSSZ.tar --destination /var/lib/yagodka-ota/backups/recovery.tar

# Preview the complete archive; no changes are made
docker compose --profile maintenance run --rm restore --restore /var/lib/yagodka-ota/backups/recovery.tar

# Explicitly acknowledge database replacement and restore APKs + PostgreSQL
docker compose --profile maintenance run --rm -e OTA_RESTORE_ACK=I_UNDERSTAND_DATABASE_REPLACEMENT restore --restore /var/lib/yagodka-ota/backups/recovery.tar --apply --confirm-restore

```

After PostgreSQL and APK registry verification, the restore process streams and checks every registered APK against the database's size and SHA-256, then runs the read-only system integrity audit and includes its `healthy`, `warning` or `blocked` result and `release_operations_allowed` flag in the CLI report. A `blocked` report does not undo the database restore, but publish and rollback remain denied until critical inconsistencies are resolved. The same audit is available through `GET /api/v1/system/integrity` and the Desktop Storage workspace's **Audit system integrity** action. It checks all four required channels, channel-to-build pointers, publication history, rollout state and telemetry references, audit-history metadata, enabled owner availability, administrator credential metadata, MFA-secret decryptability and active session references. It reports counts and issue categories only; it never exposes usernames, password hashes, session tokens or MFA material, and never modifies or repairs data. You can rerun it independently with `python -m app.backup_cli --verify-system`. If a separate remote vault is configured, keep the backup worker's S3 credentials scoped to the backup bucket and the artifact storage credentials scoped to the artifact bucket. The backup status endpoint and Storage dashboard show whether the newest local archive has a matching remote object.
