# YAGODKA OTA

Self-hosted release control plane for YAGODKA NEXT Android APK updates.

## Project status

Early scaffold. The repository currently contains the product specification and implementation plan; deployment and update delivery are not active yet.

## Architecture

- `backend/` — FastAPI service, PostgreSQL persistence, signed update manifests.
- `web/` — React + TypeScript administration dashboard.
- `android/` — Kotlin client integration notes and contract fixtures.
- `deploy/` — local development and deployment configuration.

## Release channels

Four independent channels are planned:

- `stable-akane`
- `stable-vk-stock`
- `beta-akane`
- `beta-vk-stock`

Uploading an APK does not publish it. Publication is a separate audited action. Artifacts are immutable; rollback changes a channel pointer to a previously published build.

## Security principles

- HTTPS for all client and administrator traffic.
- Signed update manifests (Ed25519) and independent APK SHA-256 verification.
- Android package name, variant, version code and APK signing certificate checks.
- Admin sessions in secure HttpOnly cookies, CSRF protection, role-based access and audit events.
- No silent installation or bypass of Android's system installation confirmation.

## Local development

Backend and frontend setup instructions will be added with their respective application scaffolds. Never commit production secrets, signing keys, keystores, tokens or `.env` files.

## License

License to be selected before public distribution.
