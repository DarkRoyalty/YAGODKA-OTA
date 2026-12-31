import hashlib
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
import hmac
import secrets

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.windows_exe_inspector import inspect_windows_exe
from app.auth import current_admin, login_admin, logout_admin, require_admin, require_csrf, require_origin, _digest
from app.database import DATABASE_URL, engine, get_db, initialize_database
from app.models import AdminSession, AdminUser, AuditEvent, Build, ChannelRecord, LoginRateLimit, Publication, RolloutState, RolloutTelemetry
from app.manifest_signing import sign_manifest
from app.mfa import encrypt_totp_secret, decrypt_totp_secret, generate_totp_secret, make_totp_uri, verify_totp
from app.upload_storage import commit_upload, create_upload_temp, delete_file, open_artifact, verify_artifact
from app.github_releases import GitHubIntegrationError, configuration as github_configuration, download_release_asset, list_releases
from app.storage_status import status as storage_status
from app.backup import BACKUP_DIR, acquire_shared_restore_lock, backup_status, preflight_restore, shared_restore_lock, verify_backup, verify_restored_system

MAX_UPLOAD_BYTES = int(os.getenv("OTA_WINDOWS_MAX_UPLOAD_BYTES", "524288000"))
UPLOAD_CHUNK_BYTES = 1024 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    with shared_restore_lock():
        initialize_database()
    yield


app = FastAPI(title="YAGODKA OTA API", version="0.5.0",
              description="Release control API for the YAGODKA OTA Windows desktop application.")
@app.middleware("http")
async def coordinate_api_traffic_with_restore(request: Request, call_next):
    coordinated = request.method != "OPTIONS" and request.url.path != "/health/live"
    postgres = DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://", "postgres://"))
    if not coordinated or not postgres:
        return await call_next(request)
    try:
        lock_connection = await run_in_threadpool(acquire_shared_restore_lock, 5000)
    except Exception:
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "10"},
            content={"detail": "Maintenance is active or coordination is unavailable; retry this request shortly."},
        )
    try:
        return await call_next(request)
    finally:
        await run_in_threadpool(lock_connection.close)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[value.strip() for value in os.getenv(
        "OTA_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",") if value.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)

Variant = Literal["windows-x64"]
Track = Literal["stable", "beta"]


class Channel(BaseModel):
    id: str
    track: Track
    variant: str
    current_build: str | None = None
    status: Literal["empty", "published"] = "empty"


class BuildSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    version_name: str
    version_code: int
    variant: str
    package_id: str
    file_name: str
    size_bytes: int
    sha256: str
    signing_certificate_sha256: str | None
    artifact_kind: str
    publisher_thumbprint: str | None
    created_at: datetime


class LoginRequest(BaseModel):
    username: str
    password: str
    totp_code: str | None = None


class TotpCodeRequest(BaseModel):
    code: str


class RolloutTelemetryRequest(BaseModel):
    install_id: str = Field(min_length=36, max_length=36)
    channel_id: str = Field(min_length=1, max_length=64)
    artifact_id: str = Field(min_length=36, max_length=36)
    event: Literal["downloaded", "installed", "failed"]
    failure_code: str | None = Field(default=None, max_length=48)


class RoleUpdate(BaseModel):
    role: Literal["owner", "admin", "viewer"]


class AdminAccountUpdate(BaseModel):
    role: Literal["owner", "admin", "viewer"] | None = None
    disabled: bool | None = None


@app.get("/health")
def health() -> dict[str, str]:
    """Backward-compatible liveness endpoint; it does not assert dependency health."""
    return {"status": "ok", "service": "yagodka-ota-api"}


@app.get("/health/live")
def health_live() -> dict[str, str]:
    """Process liveness probe. Keep this independent from external dependencies."""
    return {"status": "ok", "service": "yagodka-ota-api"}


@app.get("/health/ready")
def health_ready():
    """Readiness probe: report ready only when the configured database responds."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "checks": {"database": "unavailable"}},
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(
        content={"status": "ready", "checks": {"database": "ok"}},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/v1/auth/login")
def auth_login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    require_origin(request)
    return login_admin(db, request, response, payload.username, payload.password, payload.totp_code)


@app.post("/api/v1/auth/mfa/enroll")
def auth_mfa_enroll(response: Response, user: AdminUser = Depends(require_csrf), db: Session = Depends(get_db)):
    if user.totp_secret_encrypted:
        raise HTTPException(status_code=409, detail="MFA is already enabled")
    secret = generate_totp_secret()
    try:
        user.totp_pending_secret_encrypted = encrypt_totp_secret(secret)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="MFA encryption is not configured") from exc
    db.add(AuditEvent(id=str(uuid.uuid4()), actor=user.username, action="auth.mfa_enrollment_started", target_type="admin", target_id=user.id))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return {"secret": secret, "otpauth_uri": make_totp_uri(secret, user.username)}


@app.post("/api/v1/auth/mfa/confirm")
def auth_mfa_confirm(payload: TotpCodeRequest, user: AdminUser = Depends(require_csrf), db: Session = Depends(get_db)):
    if user.totp_secret_encrypted:
        raise HTTPException(status_code=409, detail="MFA is already enabled")
    if not user.totp_pending_secret_encrypted:
        raise HTTPException(status_code=409, detail="Start MFA enrollment first")
    try:
        secret = decrypt_totp_secret(user.totp_pending_secret_encrypted)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="MFA verification is unavailable") from exc
    if not verify_totp(secret, payload.code):
        raise HTTPException(status_code=422, detail="Invalid or expired MFA code")
    user.totp_secret_encrypted = user.totp_pending_secret_encrypted
    user.totp_pending_secret_encrypted = None
    db.add(AuditEvent(id=str(uuid.uuid4()), actor=user.username, action="auth.mfa_enabled", target_type="admin", target_id=user.id))
    db.commit()
    return {"mfa_enabled": True}


@app.post("/api/v1/auth/mfa/disable")
def auth_mfa_disable(payload: TotpCodeRequest, user: AdminUser = Depends(require_csrf), db: Session = Depends(get_db)):
    if not user.totp_secret_encrypted:
        raise HTTPException(status_code=409, detail="MFA is not enabled")
    try:
        secret = decrypt_totp_secret(user.totp_secret_encrypted)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="MFA verification is unavailable") from exc
    if not verify_totp(secret, payload.code):
        raise HTTPException(status_code=422, detail="Invalid or expired MFA code")
    user.totp_secret_encrypted = None
    user.totp_pending_secret_encrypted = None
    db.add(AuditEvent(id=str(uuid.uuid4()), actor=user.username, action="auth.mfa_disabled", target_type="admin", target_id=user.id))
    db.commit()
    return {"mfa_enabled": False}


@app.get("/api/v1/auth/me")
def auth_me(user: AdminUser = Depends(current_admin)):
    return {"id": user.id, "username": user.username, "role": user.role, "mfa_enabled": bool(user.totp_secret_encrypted)}


@app.post("/api/v1/auth/csrf")
def issue_csrf(request: Request, user: AdminUser = Depends(current_admin), db: Session = Depends(get_db)):
    require_origin(request)
    session = request.state.admin_session
    csrf_token = __import__("secrets").token_urlsafe(32)
    session.csrf_hash = _digest(csrf_token)
    db.commit()
    return {"csrf_token": csrf_token}


@app.post("/api/v1/auth/logout")
def auth_logout(request: Request, response: Response, user: AdminUser = Depends(require_csrf), db: Session = Depends(get_db)):
    logout_admin(request, response, user, db)
    return {"status": "logged_out"}


def require_owner(user: AdminUser = Depends(current_admin)) -> AdminUser:
    if user.role != "owner":
        raise HTTPException(status_code=403, detail="Owner role required")
    return user


def require_owner_csrf(user: AdminUser = Depends(require_csrf)) -> AdminUser:
    if user.role != "owner":
        raise HTTPException(status_code=403, detail="Owner role required")
    return user


@app.post("/api/v1/admins/{admin_id}/role")
def update_admin_role(admin_id: str, payload: RoleUpdate,
                      actor: AdminUser = Depends(require_owner_csrf),
                      db: Session = Depends(get_db)):
    target = db.get(AdminUser, admin_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Administrator not found")
    if target.role == "owner" and payload.role != "owner":
        owners = db.query(AdminUser).filter(
            AdminUser.role == "owner", AdminUser.disabled.is_(False)
        ).count()
        if owners <= 1:
            raise HTTPException(status_code=409, detail="At least one active owner must remain")
    previous_role = target.role
    target.role = payload.role
    db.add(AuditEvent(
        id=str(uuid.uuid4()), actor=actor.username, action="admin.role_changed",
        target_type="admin", target_id=target.id,
        details=f"username={target.username}; from={previous_role}; to={payload.role}",
    ))
    db.commit()
    return {"id": target.id, "username": target.username, "role": target.role}


@app.get("/api/v1/admins")
def list_admins(actor: AdminUser = Depends(require_owner), db: Session = Depends(get_db)):
    users = db.query(AdminUser).order_by(AdminUser.username.asc()).all()
    return [{
        "id": item.id, "username": item.username, "role": item.role,
        "disabled": item.disabled, "created_at": item.created_at,
        "last_login_at": item.last_login_at,
    } for item in users]


@app.patch("/api/v1/admins/{admin_id}")
def update_admin_account(admin_id: str, payload: AdminAccountUpdate,
                         actor: AdminUser = Depends(require_owner_csrf),
                         db: Session = Depends(get_db)):
    target = db.get(AdminUser, admin_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Administrator not found")
    if payload.role is None and payload.disabled is None:
        raise HTTPException(status_code=422, detail="No account changes supplied")
    next_role = payload.role if payload.role is not None else target.role
    next_disabled = payload.disabled if payload.disabled is not None else target.disabled
    if target.role == "owner" and (next_role != "owner" or next_disabled):
        active_owners = db.query(AdminUser).filter(
            AdminUser.role == "owner", AdminUser.disabled.is_(False)
        ).count()
        if active_owners <= 1:
            raise HTTPException(status_code=409, detail="At least one active owner must remain")
    changes = []
    if next_role != target.role:
        changes.append(f"role:{target.role}->{next_role}")
        target.role = next_role
    if next_disabled != target.disabled:
        changes.append(f"disabled:{target.disabled}->{next_disabled}")
        target.disabled = next_disabled
        if next_disabled:
            now = datetime.now(timezone.utc)
            db.query(AdminSession).filter(
                AdminSession.admin_user_id == target.id,
                AdminSession.revoked_at.is_(None),
            ).update({"revoked_at": now}, synchronize_session=False)
    if changes:
        db.add(AuditEvent(
            id=str(uuid.uuid4()), actor=actor.username, action="admin.account_updated",
            target_type="admin", target_id=target.id,
            details=f"username={target.username}; " + "; ".join(changes),
        ))
        db.commit()
    return {"id": target.id, "username": target.username, "role": target.role, "disabled": target.disabled}


@app.get("/api/v1/audit")
def list_audit_events(
    actor: str | None = Query(default=None, min_length=1, max_length=128),
    action: str | None = Query(default=None, min_length=1, max_length=64),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: AdminUser = Depends(current_admin),
    db: Session = Depends(get_db),
):
    query = db.query(AuditEvent)
    if actor:
        query = query.filter(AuditEvent.actor == actor)
    if action:
        query = query.filter(AuditEvent.action == action)
    total = query.count()
    events = query.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).offset(offset).limit(limit).all()
    return {
        "items": [{
            "id": event.id,
            "actor": event.actor,
            "action": event.action,
            "target_type": event.target_type,
            "target_id": event.target_id,
            "details": event.details,
            "created_at": event.created_at,
        } for event in events],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/v1/channels", response_model=list[Channel])
def list_channels(db: Session = Depends(get_db)) -> list[Channel]:
    records = db.query(ChannelRecord).filter(ChannelRecord.variant == 'windows-x64').order_by(ChannelRecord.track).all()
    return [Channel(id=r.id, track=r.track, variant=r.variant, current_build=r.current_build_id,
                    status="published" if r.current_build_id else "empty") for r in records]


@app.get("/api/v1/manifest/{channel_id}")
def get_signed_manifest(channel_id: str, db: Session = Depends(get_db)):
    channel = db.get(ChannelRecord, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Release channel not found")
    if channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows release channel not found")
    if channel.current_build_id is None:
        raise HTTPException(status_code=404, detail="No build is published to this channel")
    build = db.get(Build, channel.current_build_id)
    if build is None or build.variant != channel.variant or build.artifact_kind != 'windows-exe':
        raise HTTPException(status_code=503, detail="Published artifact registry is inconsistent")
    artifact_check = verify_artifact(build.storage_key, build.sha256, build.size_bytes, build.publisher_thumbprint, build.package_id, build.version_name, build.version_code)
    if (not artifact_check["available"] or not artifact_check["size_matches"] or not artifact_check["sha256_matches"]
            or artifact_check["authenticode_valid"] is not True or artifact_check["publisher_matches"] is not True
            or artifact_check["product_matches"] is not True or artifact_check["version_matches"] is not True):
        raise HTTPException(status_code=503, detail="Published Windows EXE failed storage or Authenticode integrity verification")
    private_key = os.getenv("OTA_MANIFEST_PRIVATE_KEY_B64", "").strip()
    if not private_key:
        raise HTTPException(status_code=503, detail="Manifest signing is not configured")
    rollout = db.get(RolloutState, channel.id)
    rollout_payload = {
        "status": rollout.status if rollout and rollout.build_id == build.id else "not_started",
        "stage": rollout.stage if rollout and rollout.build_id == build.id else "internal",
        "percent": rollout.percent if rollout and rollout.build_id == build.id else 0,
        "cohort_salt": rollout.cohort_salt if rollout and rollout.build_id == build.id else "",
    }
    payload = {
        "manifest_version": 1,
        "channel_id": channel.id,
        "artifact_id": build.id,
        "artifact_type": "windows-exe",
        "architecture": "x64",
        "publisher_thumbprint": build.publisher_thumbprint,
        "variant": build.variant,
        "package_id": build.package_id,
        "version_name": build.version_name,
        "version_code": build.version_code,
        "size_bytes": build.size_bytes,
        "sha256": build.sha256,
        "signing_certificate_sha256": build.signing_certificate_sha256,
        "download_path": f"/api/v1/artifacts/{build.id}/download",
        "rollout": rollout_payload,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        return sign_manifest(payload, private_key, os.getenv("OTA_MANIFEST_KEY_ID", "primary"))
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/v1/artifacts/{build_id}/download")
def download_artifact(build_id: str, db: Session = Depends(get_db)):
    build = db.get(Build, build_id)
    if build is None or build.artifact_kind != "windows-exe":
        raise HTTPException(status_code=404, detail="Windows EXE artifact not found")

    # Artifact UUIDs are identifiers, not access controls. Only builds currently
    # published to a Windows channel may be fetched through the public OTA route.
    published_channels = db.query(ChannelRecord).filter(
        ChannelRecord.current_build_id == build.id,
        ChannelRecord.variant == "windows-x64",
    ).all()
    if not published_channels:
        raise HTTPException(status_code=404, detail="Windows EXE artifact is not published")

    downloadable = False
    for channel in published_channels:
        rollout = db.get(RolloutState, channel.id)
        if rollout is None or rollout.build_id != build.id or rollout.status in {"not_started", "completed"}:
            downloadable = True
            break
    if not downloadable:
        raise HTTPException(status_code=409, detail="Windows EXE artifact is not available during the current staged rollout")

    integrity = verify_artifact(build.storage_key, build.sha256, build.size_bytes, build.publisher_thumbprint, build.package_id, build.version_name, build.version_code)
    if (not integrity["available"] or not integrity["size_matches"] or not integrity["sha256_matches"]
            or integrity["authenticode_valid"] is not True or integrity["publisher_matches"] is not True
            or integrity["product_matches"] is not True or integrity["version_matches"] is not True):
        raise HTTPException(status_code=503, detail="Windows EXE failed storage or Authenticode integrity verification")
    try:
        provider, source, size = open_artifact(build.storage_key)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Artifact file not found") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Artifact storage is unavailable") from exc
    headers = {
        "Cache-Control": "public, max-age=31536000, immutable",
        "Content-Length": str(size),
        "X-Content-Type-Options": "nosniff",
    }
    if provider == "local":
        return FileResponse(
            source, media_type="application/vnd.microsoft.portable-executable",
            filename=build.file_name, headers=headers,
        )

    def stream_s3_object():
        try:
            while chunk := source.read(1024 * 1024):
                yield chunk
        finally:
            source.close()

    safe_filename = build.file_name.replace("\r", "").replace("\n", "").replace('"', "")
    return StreamingResponse(
        stream_s3_object(), media_type="application/vnd.microsoft.portable-executable",
        headers={**headers, "Content-Disposition": f'attachment; filename="{safe_filename}"'},
    )


class PublishRequest(BaseModel):
    build_id: str
    allow_non_increasing_version: bool = False


def require_healthy_release_registry() -> None:
    report = verify_restored_system()
    if report["status"] == "blocked":
        raise HTTPException(
            status_code=409,
            detail="Release operations are blocked because system integrity checks found critical inconsistencies. Review GET /api/v1/system/integrity.",
        )


@app.post("/api/v1/channels/{channel_id}/publish")
def publish_build(channel_id: str, payload: PublishRequest,
                  user: AdminUser = Depends(require_admin), db: Session = Depends(get_db)):
    channel = db.get(ChannelRecord, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Release channel not found")
    if channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows release channel not found")
    build = db.get(Build, payload.build_id)
    if build is None:
        raise HTTPException(status_code=404, detail="Build artifact not found")
    if build.variant != channel.variant:
        raise HTTPException(status_code=422, detail="Build variant does not match the selected channel")
    require_healthy_release_registry()
    readiness = release_readiness(channel_id, payload.build_id, user, db)
    if not readiness["can_publish"]:
        failed = ", ".join(readiness["blocking_checks"])
        raise HTTPException(status_code=409, detail=f"Release readiness checks failed: {failed}")
    if readiness["version_relation"] in {"downgrade", "same-version"} and not payload.allow_non_increasing_version:
        raise HTTPException(status_code=409, detail="Publishing a downgrade or same-version artifact requires explicit confirmation")
    previous = channel.current_build_id
    publication = Publication(
        id=str(uuid.uuid4()), channel_id=channel.id, build_id=build.id,
        previous_build_id=previous, published_by=user.username,
    )
    channel.current_build_id = build.id
    db.add(publication)
    db.add(AuditEvent(
        id=str(uuid.uuid4()), actor=user.username, action="channel.published",
        target_type="channel", target_id=channel.id,
        details=f"build_id={build.id}; previous_build_id={previous or 'none'}",
    ))
    db.commit()
    return {"channel_id": channel.id, "current_build": build.id,
            "previous_build": previous, "publication_id": publication.id}




@app.get("/api/v1/channels/{channel_id}/release-readiness")
def release_readiness(
    channel_id: str,
    build_id: str = Query(..., min_length=1, max_length=36),
    _: AdminUser = Depends(current_admin),
    db: Session = Depends(get_db),
):
    channel = db.get(ChannelRecord, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Release channel not found")
    if channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows release channel not found")
    build = db.get(Build, build_id)
    if build is None:
        raise HTTPException(status_code=404, detail="Build artifact not found")

    checks = {
        "artifact_kind_is_windows_exe": build.artifact_kind == "windows-exe",
        "architecture_matches": build.variant == channel.variant == "windows-x64",
        "product_configured": bool(os.getenv("OTA_WINDOWS_PRODUCT_NAME", "YAGODKA OTA").strip()),
        "product_matches": build.package_id == os.getenv("OTA_WINDOWS_PRODUCT_NAME", "YAGODKA OTA").strip(),
        "publisher_pin_configured": False,
        "publisher_matches": False,
        "artifact_present": False,
        "artifact_size_matches": False,
        "artifact_sha256_matches": False,
        "artifact_authenticode_valid": False,
        "artifact_publisher_matches": False,
        "artifact_product_matches": False,
        "artifact_version_matches": False,
    }
    expected_thumbprint = "".join(ch for ch in os.getenv("OTA_WINDOWS_PUBLISHER_THUMBPRINT", "").upper() if ch in "0123456789ABCDEF")
    checks["publisher_pin_configured"] = len(expected_thumbprint) == 40
    checks["publisher_matches"] = checks["publisher_pin_configured"] and build.publisher_thumbprint == expected_thumbprint

    artifact_check = verify_artifact(build.storage_key, build.sha256, build.size_bytes, build.publisher_thumbprint, build.package_id, build.version_name, build.version_code)
    checks["artifact_present"] = artifact_check["available"]
    checks["artifact_size_matches"] = artifact_check["available"] and artifact_check["size_matches"]
    checks["artifact_sha256_matches"] = artifact_check["available"] and artifact_check["sha256_matches"]
    checks["artifact_authenticode_valid"] = artifact_check["authenticode_valid"] is True
    checks["artifact_publisher_matches"] = artifact_check["publisher_matches"] is True
    checks["artifact_product_matches"] = artifact_check["product_matches"] is True
    checks["artifact_version_matches"] = artifact_check["version_matches"] is True

    current = db.get(Build, channel.current_build_id) if channel.current_build_id else None
    relation = "first-release"
    if current is not None:
        relation = "upgrade" if build.version_code > current.version_code else "same-version" if build.version_code == current.version_code else "downgrade"
    blocking = [name for name, passed in checks.items() if not passed]
    warnings = []
    if relation == "downgrade":
        warnings.append("Selected build has a lower versionCode than the currently published build.")
    elif relation == "same-version" and current and current.id != build.id:
        warnings.append("Selected build has the same versionCode as the currently published artifact.")
    return {
        "channel_id": channel.id,
        "build_id": build.id,
        "version_name": build.version_name,
        "version_code": build.version_code,
        "current_build_id": current.id if current else None,
        "current_version_code": current.version_code if current else None,
        "version_relation": relation,
        "checks": checks,
        "blocking_checks": blocking,
        "warnings": warnings,
        "can_publish": not blocking,
    }


@app.post("/api/v1/channels/{channel_id}/rollback")
def rollback_channel(channel_id: str, user: AdminUser = Depends(require_admin),
                     db: Session = Depends(get_db)):
    channel = db.get(ChannelRecord, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Release channel not found")
    if channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows release channel not found")
    if channel.current_build_id is None:
        raise HTTPException(status_code=409, detail="Channel has no published build")
    latest = db.query(Publication).filter(
        Publication.channel_id == channel.id
    ).order_by(Publication.published_at.desc(), Publication.id.desc()).first()
    if latest is None or latest.previous_build_id is None:
        raise HTTPException(status_code=409, detail="No previous publication is available")
    current = channel.current_build_id
    target = db.get(Build, latest.previous_build_id)
    if target is None:
        raise HTTPException(status_code=409, detail="Previous artifact is no longer available")
    if target.variant != channel.variant or target.artifact_kind != "windows-exe":
        raise HTTPException(status_code=409, detail="Previous artifact does not match the Windows channel")
    target_integrity = verify_artifact(target.storage_key, target.sha256, target.size_bytes, target.publisher_thumbprint, target.package_id, target.version_name, target.version_code)
    if (not target_integrity["available"] or not target_integrity["size_matches"] or not target_integrity["sha256_matches"]
            or target_integrity["authenticode_valid"] is not True or target_integrity["publisher_matches"] is not True
            or target_integrity["product_matches"] is not True or target_integrity["version_matches"] is not True):
        raise HTTPException(status_code=409, detail="Rollback target failed Windows EXE storage or Authenticode integrity verification")
    publication = Publication(
        id=str(uuid.uuid4()), channel_id=channel.id, build_id=target.id,
        previous_build_id=current, published_by=user.username,
    )
    channel.current_build_id = target.id
    db.add(publication)
    db.add(AuditEvent(
        id=str(uuid.uuid4()), actor=user.username, action="channel.rolled_back",
        target_type="channel", target_id=channel.id,
        details=f"from_build_id={current}; to_build_id={target.id}",
    ))
    rollout = db.get(RolloutState, channel.id)
    if rollout and rollout.status in {"active", "paused", "completed"}:
        rollout.status = "rolled_back"
        rollout.updated_at = datetime.now(timezone.utc)
        rollout.updated_by = user.username
        audit_rollout(db, user, channel.id, "rolled_back", rollout)
    db.commit()
    return {"channel_id": channel.id, "current_build": target.id,
            "previous_build": current, "publication_id": publication.id}



ROLLOUT_STAGES = [("internal", 0), ("5", 5), ("25", 25), ("50", 50), ("100", 100)]


def rollout_response(state: RolloutState | None, channel: ChannelRecord) -> dict:
    if state is None:
        return {"channel_id": channel.id, "build_id": channel.current_build_id,
                "stage": "internal", "percent": 0, "status": "not_started",
                "started_at": None, "updated_at": None, "updated_by": None,
                "next_stage": "internal"}
    index = next((i for i, item in enumerate(ROLLOUT_STAGES) if item[0] == state.stage), 4)
    next_stage = ROLLOUT_STAGES[index + 1][0] if index < 4 else None
    return {"channel_id": state.channel_id, "build_id": state.build_id,
            "stage": state.stage, "percent": state.percent, "status": state.status,
            "started_at": state.started_at, "updated_at": state.updated_at,
            "updated_by": state.updated_by, "next_stage": next_stage}


def audit_rollout(db: Session, user: AdminUser, channel_id: str, action: str, state: RolloutState) -> None:
    db.add(AuditEvent(id=str(uuid.uuid4()), actor=user.username, action=f"rollout.{action}",
                      target_type="channel", target_id=channel_id,
                      details=f"build_id={state.build_id}; stage={state.stage}; percent={state.percent}; status={state.status}"))


@app.get("/api/v1/channels/{channel_id}/rollout")
def get_channel_rollout(channel_id: str, _: AdminUser = Depends(current_admin), db: Session = Depends(get_db)):
    channel = db.get(ChannelRecord, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Release channel not found")
    if channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows release channel not found")
    return rollout_response(db.get(RolloutState, channel.id), channel)


@app.post("/api/v1/channels/{channel_id}/rollout/start")
def start_channel_rollout(channel_id: str, payload: PublishRequest,
                          user: AdminUser = Depends(require_admin), db: Session = Depends(get_db)):
    require_healthy_release_registry()
    channel = db.get(ChannelRecord, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Release channel not found")
    if channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows release channel not found")
    if not channel.current_build_id or channel.current_build_id != payload.build_id:
        raise HTTPException(status_code=409, detail="Publish the selected artifact before starting rollout")
    readiness = release_readiness(channel_id, payload.build_id, user, db)
    if not readiness["can_publish"]:
        raise HTTPException(status_code=409, detail="Rollout blocked by release readiness checks")
    state = db.get(RolloutState, channel.id)
    if state and state.status in {"active", "paused"}:
        raise HTTPException(status_code=409, detail="A rollout is already active or paused")
    now = datetime.now(timezone.utc)
    if state is None:
        state = RolloutState(channel_id=channel.id, build_id=payload.build_id, stage="internal",
                             percent=0, status="active", started_at=now, updated_at=now,
                             updated_by=user.username, cohort_salt=secrets.token_hex(16))
        db.add(state)
    else:
        state.build_id, state.stage, state.percent, state.status = payload.build_id, "internal", 0, "active"
        state.started_at, state.updated_at, state.updated_by = now, now, user.username
        state.cohort_salt = secrets.token_hex(16)
    audit_rollout(db, user, channel.id, "started", state)
    db.commit()
    return rollout_response(state, channel)


@app.post("/api/v1/channels/{channel_id}/rollout/advance")
def advance_channel_rollout(channel_id: str, user: AdminUser = Depends(require_admin),
                            db: Session = Depends(get_db)):
    require_healthy_release_registry()
    channel, state = db.get(ChannelRecord, channel_id), db.get(RolloutState, channel_id)
    if channel is None or state is None or channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows rollout not found")
    if state.status != "active":
        raise HTTPException(status_code=409, detail="Only an active rollout can advance")
    if channel.current_build_id != state.build_id:
        raise HTTPException(status_code=409, detail="Published artifact changed; reconcile rollout first")
    index = next((i for i, item in enumerate(ROLLOUT_STAGES) if item[0] == state.stage), -1)
    if index < 0 or index >= 4:
        raise HTTPException(status_code=409, detail="Rollout has reached 100%")
    state.stage, state.percent = ROLLOUT_STAGES[index + 1]
    if state.percent == 100:
        state.status = "completed"
    state.updated_at, state.updated_by = datetime.now(timezone.utc), user.username
    audit_rollout(db, user, channel.id, "advanced", state)
    db.commit()
    return rollout_response(state, channel)


@app.post("/api/v1/channels/{channel_id}/rollout/pause")
def pause_channel_rollout(channel_id: str, user: AdminUser = Depends(require_admin),
                          db: Session = Depends(get_db)):
    channel, state = db.get(ChannelRecord, channel_id), db.get(RolloutState, channel_id)
    if channel is None or state is None or channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows rollout not found")
    if state.status != "active":
        raise HTTPException(status_code=409, detail="Only an active rollout can be paused")
    state.status = "paused"
    state.updated_at, state.updated_by = datetime.now(timezone.utc), user.username
    audit_rollout(db, user, channel.id, "paused", state)
    db.commit()
    return rollout_response(state, channel)


@app.post("/api/v1/channels/{channel_id}/rollout/resume")
def resume_channel_rollout(channel_id: str, user: AdminUser = Depends(require_admin),
                           db: Session = Depends(get_db)):
    require_healthy_release_registry()
    channel, state = db.get(ChannelRecord, channel_id), db.get(RolloutState, channel_id)
    if channel is None or state is None or channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows rollout not found")
    if state.status != "paused":
        raise HTTPException(status_code=409, detail="Only a paused rollout can be resumed")
    if channel.current_build_id != state.build_id:
        raise HTTPException(status_code=409, detail="Published artifact changed; cannot resume rollout")
    state.status = "active"
    state.updated_at, state.updated_by = datetime.now(timezone.utc), user.username
    audit_rollout(db, user, channel.id, "resumed", state)
    db.commit()
    return rollout_response(state, channel)


@app.post("/api/v1/channels/{channel_id}/rollout/rollback")
def rollback_channel_rollout(channel_id: str, user: AdminUser = Depends(require_admin),
                             db: Session = Depends(get_db)):
    channel, state = db.get(ChannelRecord, channel_id), db.get(RolloutState, channel_id)
    if channel is None or state is None or channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows rollout not found")
    if state.status not in {"active", "paused", "completed"}:
        raise HTTPException(status_code=409, detail="This rollout cannot be rolled back")
    rollback_channel(channel_id, user, db)
    return rollout_response(state, channel)



@app.post("/api/v1/telemetry/rollout", status_code=202)
def record_rollout_telemetry(payload: RolloutTelemetryRequest, request: Request, db: Session = Depends(get_db)):
    secret = os.getenv("OTA_TELEMETRY_HASH_KEY", "").strip()
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Rollout telemetry is not configured")
    client_ip = request.client.host if request.client else "unknown"
    rate_key = "telemetry:" + hmac.new(secret.encode("utf-8"), client_ip.encode("utf-8"), hashlib.sha256).hexdigest()
    now = datetime.now(timezone.utc)
    rate_limit = db.get(LoginRateLimit, rate_key)
    if rate_limit is None:
        rate_limit = LoginRateLimit(key=rate_key, window_started_at=now, attempts=0, blocked_until=None)
        db.add(rate_limit)
        db.flush()
    window_started = rate_limit.window_started_at
    if window_started.tzinfo is None:
        window_started = window_started.replace(tzinfo=timezone.utc)
    if window_started < now - timedelta(minutes=1):
        rate_limit.window_started_at = now
        rate_limit.attempts = 0
    if rate_limit.attempts >= 120:
        raise HTTPException(status_code=429, detail="Rollout telemetry rate limit exceeded")
    rate_limit.attempts += 1
    db.commit()
    try:
        install_uuid = uuid.UUID(payload.install_id)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=422, detail="install_id must be a UUID")
    if str(install_uuid) != payload.install_id.lower():
        raise HTTPException(status_code=422, detail="install_id must use canonical UUID format")
    if payload.failure_code and (payload.event != "failed" or len(payload.failure_code) > 48
                                  or not payload.failure_code.replace("_", "").replace("-", "").isalnum()):
        raise HTTPException(status_code=422, detail="Invalid failure_code")
    build = db.get(Build, payload.artifact_id)
    if build is None:
        raise HTTPException(status_code=404, detail="Artifact not found")
    channel = db.get(ChannelRecord, payload.channel_id)
    if channel is None or channel.variant != "windows-x64" or channel.current_build_id != build.id or channel.variant != build.variant:
        raise HTTPException(status_code=409, detail="Artifact is not currently published to this channel")
    install_hash = hmac.new(secret.encode("utf-8"), str(install_uuid).encode("ascii"), hashlib.sha256).hexdigest()
    event = RolloutTelemetry(
        id=str(uuid.uuid4()), channel_id=channel.id, artifact_id=build.id,
        install_hash=install_hash, event=payload.event,
        failure_code=payload.failure_code if payload.event == "failed" else None,
    )
    db.add(event)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return {"accepted": True, "duplicate": True}
    auto_paused = False
    state = db.get(RolloutState, channel.id)
    if payload.event == "failed" and state and state.build_id == build.id and state.status == "active":
        recent = db.query(RolloutTelemetry.event).filter(
            RolloutTelemetry.channel_id == channel.id,
            RolloutTelemetry.artifact_id == build.id,
            RolloutTelemetry.event.in_(["installed", "failed"]),
        ).all()
        sample_size = len(recent)
        failures = sum(1 for (name,) in recent if name == "failed")
        min_sample = max(1, int(os.getenv("OTA_ROLLOUT_AUTO_PAUSE_MIN_SAMPLE", "20")))
        failure_threshold = min(1.0, max(0.01, float(os.getenv("OTA_ROLLOUT_AUTO_PAUSE_FAILURE_RATE", "0.10"))))
        if sample_size >= min_sample and failures / sample_size >= failure_threshold:
            state.status = "paused"
            state.updated_at = datetime.now(timezone.utc)
            state.updated_by = "system:auto-pause"
            db.add(AuditEvent(
                id=str(uuid.uuid4()), actor="system", action="rollout.auto_paused",
                target_type="channel", target_id=channel.id,
                details=f"build_id={build.id}; sample_size={sample_size}; failures={failures}; failure_rate={failures / sample_size:.4f}; threshold={failure_threshold:.4f}",
            ))
            db.commit()
            auto_paused = True
    return {"accepted": True, "duplicate": False, "auto_paused": auto_paused}


@app.get("/api/v1/channels/{channel_id}/rollout/metrics")
def get_rollout_metrics(channel_id: str, _: AdminUser = Depends(current_admin),
                        db: Session = Depends(get_db)):
    channel = db.get(ChannelRecord, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Release channel not found")
    if channel.variant != "windows-x64":
        raise HTTPException(status_code=404, detail="Windows release channel not found")
    state = db.get(RolloutState, channel_id)
    if state is None:
        return {"channel_id": channel_id, "artifact_id": None, "downloaded": 0,
                "installed": 0, "failed": 0, "unique_devices": 0, "failure_rate": None}
    rows = db.query(RolloutTelemetry.event, RolloutTelemetry.install_hash).filter(
        RolloutTelemetry.channel_id == channel_id,
        RolloutTelemetry.artifact_id == state.build_id,
    ).all()
    counts = {"downloaded": 0, "installed": 0, "failed": 0}
    devices = set()
    for event_name, install_hash in rows:
        counts[event_name] = counts.get(event_name, 0) + 1
        devices.add(install_hash)
    attempts = counts["installed"] + counts["failed"]
    threshold = min(1.0, max(0.01, float(os.getenv("OTA_ROLLOUT_AUTO_PAUSE_FAILURE_RATE", "0.10"))))
    min_sample = max(1, int(os.getenv("OTA_ROLLOUT_AUTO_PAUSE_MIN_SAMPLE", "20")))
    return {"channel_id": channel_id, "artifact_id": state.build_id, **counts,
            "unique_devices": len(devices), "sample_size": attempts,
            "failure_rate": round(counts["failed"] / attempts, 4) if attempts else None,
            "auto_pause_failure_rate": threshold, "auto_pause_min_sample": min_sample}


@app.get("/api/v1/builds", response_model=list[BuildSummary])
def list_builds(variant: Variant | None = Query(default=None),
                limit: int = Query(default=50, ge=1, le=100),
                offset: int = Query(default=0, ge=0),
                db: Session = Depends(get_db)) -> list[Build]:
    query = db.query(Build).filter(Build.artifact_kind == 'windows-exe')
    if variant is not None:
        query = query.filter(Build.variant == variant)
    return query.order_by(Build.created_at.desc()).offset(offset).limit(limit).all()


@app.get("/api/v1/builds/{build_id}", response_model=BuildSummary)
def get_build(build_id: str, db: Session = Depends(get_db)) -> Build:
    build = db.get(Build, build_id)
    if build is None or build.artifact_kind != "windows-exe":
        raise HTTPException(status_code=404, detail="Windows EXE build not found")
    return build


@app.post("/api/v1/builds", response_model=BuildSummary, status_code=201)
async def upload_build(variant: Variant = Form(default="windows-x64"), file: UploadFile = File(...),
                       user: AdminUser = Depends(require_admin), db: Session = Depends(get_db)) -> Build:
    original_name = Path((file.filename or "upload.exe").replace("\\", "/")).name
    if not original_name.lower().endswith(".exe"):
        raise HTTPException(status_code=415, detail="Only Windows .exe artifacts are accepted")
    if MAX_UPLOAD_BYTES < 1:
        raise HTTPException(status_code=503, detail="Windows EXE upload size limit is not configured")

    fd, temp_path = create_upload_temp()
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as output:
            while chunk := await file.read(UPLOAD_CHUNK_BYTES):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Windows EXE exceeds the configured upload limit")
                digest.update(chunk)
                output.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="Uploaded Windows EXE is empty")
        try:
            metadata = inspect_windows_exe(temp_path)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Windows EXE validation failed: {exc}") from exc

        sha256 = digest.hexdigest()
        if db.query(Build).filter(Build.sha256 == sha256).first() is not None:
            raise HTTPException(status_code=409, detail="This Windows EXE artifact is already registered")
        build_id = str(uuid.uuid4())
        stored_key = commit_upload(temp_path, f"{build_id}.exe")
        build = Build(
            id=build_id, version_name=metadata.version_name, version_code=metadata.version_code,
            variant=variant, package_id=metadata.product_name, file_name=original_name[:255],
            storage_key=stored_key, size_bytes=size, sha256=sha256,
            signing_certificate_sha256=metadata.publisher_certificate_sha256,
            artifact_kind="windows-exe", publisher_thumbprint=metadata.publisher_thumbprint,
        )
        db.add(build)
        db.add(AuditEvent(
            id=str(uuid.uuid4()), actor=user.username, action="artifact.uploaded",
            target_type="build", target_id=build_id,
            details=f"artifact_kind=windows-exe; architecture=x64; publisher_thumbprint={metadata.publisher_thumbprint}; sha256={sha256}; size_bytes={size}",
        ))
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            delete_file(stored_key)
            raise HTTPException(status_code=409, detail="Artifact conflicts with an existing registry entry") from exc
        db.refresh(build)
        return build
    finally:
        delete_file(temp_path)
        await file.close()



@app.get("/api/v1/meta")
def metadata() -> dict[str, str]:
    return {"service": "YAGODKA OTA", "api_version": "v1",
            "server_time": datetime.now(timezone.utc).isoformat(),
            "environment": os.getenv("APP_ENV", "development")}



@app.get("/api/v1/integrations/github")
def github_integration_status(_: AdminUser = Depends(current_admin)):
    config = github_configuration()
    return {
        **config,
        "token_present": config["authenticated"],
        "token_value": None,
        "releases_endpoint": "/api/v1/integrations/github/releases",
    }


@app.get("/api/v1/integrations/github/releases")
def github_releases(
    limit: int = Query(default=20, ge=1, le=50),
    _: AdminUser = Depends(current_admin),
):
    try:
        releases = list_releases(limit)
    except GitHubIntegrationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"repository": github_configuration()["repository"], "items": releases, "total": len(releases)}


@app.get("/api/v1/storage/status")
def get_storage_status(_: AdminUser = Depends(current_admin)):
    return storage_status()



@app.get("/api/v1/backups/archives")
def list_backup_archives(_: AdminUser = Depends(current_admin)):
    if not BACKUP_DIR.is_dir():
        return {"items": [], "total": 0}
    items = []
    archives = [item for item in BACKUP_DIR.glob("yagodka-ota-*.tar") if not item.is_symlink() and item.is_file()]
    for archive in sorted(archives, key=lambda item: item.stat().st_mtime, reverse=True):
        stat = archive.stat()
        items.append({
            "filename": archive.name,
            "size_bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        })
    return {"items": items, "total": len(items)}


class BackupVerifyRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)


@app.post("/api/v1/backups/verify")
def verify_backup_archive(payload: BackupVerifyRequest, _: AdminUser = Depends(require_admin)):
    filename = payload.filename
    if Path(filename).name != filename or not filename.startswith("yagodka-ota-") or not filename.endswith(".tar"):
        raise HTTPException(status_code=422, detail="Invalid backup archive name")
    archive = BACKUP_DIR / filename
    try:
        if archive.is_symlink() or not archive.is_file() or archive.resolve().parent != BACKUP_DIR.resolve():
            raise HTTPException(status_code=404, detail="Backup archive not found")
        result = verify_backup(archive)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Backup archive verification failed") from exc
    return {"filename": filename, "verified": True, **result}



@app.post("/api/v1/backups/preflight")
def preflight_backup_restore(payload: BackupVerifyRequest, _: AdminUser = Depends(require_admin)):
    filename = payload.filename
    if Path(filename).name != filename or not filename.startswith("yagodka-ota-") or not filename.endswith(".tar"):
        raise HTTPException(status_code=422, detail="Invalid backup archive name")
    archive = BACKUP_DIR / filename
    try:
        if archive.is_symlink() or not archive.is_file() or archive.resolve().parent != BACKUP_DIR.resolve():
            raise HTTPException(status_code=404, detail="Backup archive not found")
        return {"filename": filename, **preflight_restore(archive)}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Restore preflight could not inspect the selected archive") from exc


@app.get("/api/v1/system/integrity")
def get_system_integrity(_: AdminUser = Depends(current_admin)):
    return verify_restored_system()


@app.get("/api/v1/backups/status")
def get_backup_status(_: AdminUser = Depends(current_admin)):
    return backup_status()



@app.post("/api/v1/integrations/github/import", response_model=BuildSummary, status_code=201)
def import_github_release_asset(
    asset_id: int = Form(..., gt=0),
    variant: Variant = Form(default="windows-x64"),
    channel_id: str | None = Form(default=None, max_length=64),
    user: AdminUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Build:
    target_channel = db.get(ChannelRecord, channel_id) if channel_id else None
    if channel_id and target_channel is None:
        raise HTTPException(status_code=404, detail="Target release channel not found")
    if target_channel is not None and target_channel.variant != variant:
        raise HTTPException(status_code=422, detail="Selected channel does not match Windows x64")
    if MAX_UPLOAD_BYTES < 1:
        raise HTTPException(status_code=503, detail="Windows EXE upload size limit is not configured")
    fd, temp_path = create_upload_temp()
    os.close(fd)
    stored_path = None
    try:
        try:
            original_name, size, sha256 = download_release_asset(asset_id, temp_path, MAX_UPLOAD_BYTES)
        except GitHubIntegrationError as exc:
            message = str(exc)
            status = 413 if "size limit" in message or "exceeded its declared size" in message else 422 if "not a Windows EXE" in message else 502
            raise HTTPException(status_code=status, detail=message) from exc
        try:
            metadata = inspect_windows_exe(temp_path)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Windows EXE validation failed: {exc}") from exc
        if db.query(Build).filter(Build.sha256 == sha256).first() is not None:
            raise HTTPException(status_code=409, detail="This Windows EXE artifact is already registered")

        build_id = str(uuid.uuid4())
        stored_path = commit_upload(temp_path, f"{build_id}.exe")
        build = Build(
            id=build_id, version_name=metadata.version_name, version_code=metadata.version_code,
            variant=variant, package_id=metadata.product_name, file_name=original_name[:255],
            storage_key=stored_path, size_bytes=size, sha256=sha256,
            signing_certificate_sha256=metadata.publisher_certificate_sha256,
            artifact_kind="windows-exe", publisher_thumbprint=metadata.publisher_thumbprint,
        )
        db.add(build)
        db.add(AuditEvent(
            id=str(uuid.uuid4()), actor=user.username, action="artifact.imported_from_github",
            target_type="build", target_id=build_id,
            details=f"github_asset_id={asset_id}; artifact_kind=windows-exe; architecture=x64; target_channel={channel_id or 'not_selected'}; publisher_thumbprint={metadata.publisher_thumbprint}; sha256={sha256}; size_bytes={size}",
        ))
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            delete_file(stored_path)
            raise HTTPException(status_code=409, detail="Artifact conflicts with an existing registry entry") from exc
        db.refresh(build)
        return build
    finally:
        delete_file(temp_path)

