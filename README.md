# YAGODKA OTA

Self-hosted release control plane for YAGODKA NEXT Android APK updates.

## Current implementation

- FastAPI backend and React + TypeScript administration dashboard.
- PostgreSQL persistence with SQLAlchemy and Alembic migrations.
- Four seeded release channels: stable/beta × akane/vk-stock.
- Read-only APK registry endpoints with filtering and pagination.
- Private local artifact storage and a token-gated APK import endpoint.
- APK archive/manifest inspection, version metadata extraction, SHA-256 calculation, Android `apksigner verify` cryptographic verification and trusted per-variant package/certificate allowlists.
- CI checks backend migrations/tests and frontend production build.

The APK import endpoint is disabled until `OTA_UPLOAD_TOKEN` is configured. Uploading an APK only registers an immutable artifact; it does not publish to a channel.

## Release channels

- `stable-akane`
- `stable-vk-stock`
- `beta-akane`
- `beta-vk-stock`

Publication is a separate audited action (not implemented yet). Rollback will move a channel pointer to an earlier artifact.

## Local deployment

1. Copy the root `.env.example` to `.env`.
2. Replace the example PostgreSQL password with a strong random value.
3. Keep `OTA_UPLOAD_TOKEN` empty until the upload workflow is ready to be used by an administrator. When enabled, set a long random secret and keep it outside source control.
4. Start the stack with `docker compose up --build`.
5. The API listens on `http://127.0.0.1:8000` by default. Keep it behind HTTPS and an authenticated reverse proxy before exposing it beyond localhost.

The APK volume is private and is not served as a public static directory. Database schema migrations run before the API starts.

## Security notes

- SHA-256 identifies the exact uploaded bytes; it does not establish publisher identity.
- APK imports are rejected unless Android `apksigner verify` succeeds and both the package ID and signer SHA-256 match the selected variant's configured allowlist. The API container must have Android SDK Build Tools (`apksigner`) installed and reachable via `APK_APKSIGNER_PATH`. Missing tool/configuration fails closed. Configure `OTA_PACKAGE_ID_AKANE`, `OTA_PACKAGE_ID_VK_STOCK`, `OTA_CERT_SHA256_AKANE` and `OTA_CERT_SHA256_VK_STOCK` through deployment secrets/environment; never guess these values.
- Upload-token protection is an interim machine credential, not the final administrator authentication system.
- Signed Ed25519 update manifests, administrator sessions/MFA/RBAC, publication, rollback and Kotlin updater integration remain future work.
- Android installation must always use the system installation flow and user confirmation.
- Never commit production secrets, signing keys, keystores, tokens or `.env` files.

## Architecture

- `backend/` — FastAPI, SQLAlchemy, Alembic and APK inspection.
- `web/` — React + TypeScript administration dashboard.
- `android/` — planned Kotlin updater integration.
- `deploy/` — deployment configuration.

## License

License to be selected before public distribution.
