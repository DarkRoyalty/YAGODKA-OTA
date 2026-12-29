import hashlib
import hmac
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AdminSession, AdminUser, AuditEvent, LoginRateLimit

_password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2, hash_len=32, salt_len=16)
SESSION_COOKIE = "yagodka_ota_session"
SESSION_TTL_HOURS = int(os.getenv("OTA_SESSION_TTL_HOURS", "12"))
COOKIE_SECURE = os.getenv("APP_ENV", "development").lower() == "production"
ALLOWED_ORIGINS = {
    value.strip().rstrip("/")
    for value in os.getenv("OTA_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if value.strip()
}


def hash_password(password: str) -> str:
    if len(password) < 12 or len(password) > 256:
        raise ValueError("Password must contain 12 to 256 characters")
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerificationError, VerifyMismatchError):
        return False


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _audit(db: Session, actor: str, action: str, target_id: str, details: str | None = None) -> None:
    db.add(AuditEvent(
        id=str(uuid.uuid4()), actor=actor, action=action,
        target_type="admin", target_id=target_id, details=details,
    ))


def _client_key(request: Request) -> str:
    # Do not trust X-Forwarded-For here; ingress must enforce its own limits.
    return request.client.host if request.client else "unknown"


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _check_login_limit(db: Session, key: str) -> LoginRateLimit:
    now = datetime.now(timezone.utc)
    row = db.get(LoginRateLimit, key)
    if row is None:
        row = LoginRateLimit(key=key, window_started_at=now, attempts=0, blocked_until=None)
        db.add(row)
        db.flush()
    if _as_utc(row.window_started_at) < now - timedelta(minutes=15):
        row.window_started_at = now
        row.attempts = 0
        row.blocked_until = None
    if row.blocked_until and _as_utc(row.blocked_until) > now:
        raise HTTPException(status_code=429, detail="Too many login attempts")
    return row


def login_admin(db: Session, request: Request, response: Response, username: str, password: str, totp_code: str | None = None) -> dict:
    key = _client_key(request)
    limit = _check_login_limit(db, key)
    user = db.query(AdminUser).filter(AdminUser.username == username.strip().lower()).first()
    valid = user is not None and not user.disabled and verify_password(user.password_hash, password)
    if not valid:
        limit.attempts += 1
        if limit.attempts >= 8:
            limit.blocked_until = datetime.now(timezone.utc) + timedelta(minutes=15)
        _audit(db, username.strip().lower()[:128] or "unknown", "auth.login_failed", key, "invalid credentials")
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid username or password")
    if user.totp_secret_encrypted:
        from app.mfa import decrypt_totp_secret, verify_totp
        try:
            secret = decrypt_totp_secret(user.totp_secret_encrypted)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail="MFA verification is temporarily unavailable") from exc
        if not totp_code or not verify_totp(secret, totp_code):
            limit.attempts += 1
            if limit.attempts >= 8:
                limit.blocked_until = datetime.now(timezone.utc) + timedelta(minutes=15)
            _audit(db, user.username, "auth.mfa_failed", user.id)
            db.commit()
            raise HTTPException(status_code=401, detail="MFA code required or invalid")
    limit.attempts = 0
    limit.blocked_until = None
    raw_session = secrets.token_urlsafe(48)
    raw_csrf = secrets.token_urlsafe(32)
    session = AdminSession(
        id=str(uuid.uuid4()), admin_user_id=user.id, token_hash=_digest(raw_session),
        csrf_hash=_digest(raw_csrf),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS),
    )
    user.last_login_at = datetime.now(timezone.utc)
    db.add(session)
    _audit(db, user.username, "auth.login_succeeded", user.id)
    db.commit()
    response.set_cookie(
        SESSION_COOKIE, raw_session, httponly=True, secure=COOKIE_SECURE,
        samesite="lax", max_age=SESSION_TTL_HOURS * 3600, path="/",
    )
    return {"id": user.id, "username": user.username, "role": user.role, "csrf_token": raw_csrf, "mfa_enabled": bool(user.totp_secret_encrypted)}


def require_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin:
        if origin.rstrip("/") not in ALLOWED_ORIGINS:
            raise HTTPException(status_code=403, detail="Origin is not allowed")
        return
    referer = request.headers.get("referer")
    if referer:
        from urllib.parse import urlsplit
        parsed = urlsplit(referer)
        candidate = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if candidate not in ALLOWED_ORIGINS:
            raise HTTPException(status_code=403, detail="Origin is not allowed")
        return
    if COOKIE_SECURE:
        raise HTTPException(status_code=403, detail="Origin header is required")


def current_admin(request: Request, db: Session = Depends(get_db)) -> AdminUser:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        raise HTTPException(status_code=401, detail="Authentication required")
    session = db.query(AdminSession).filter(AdminSession.token_hash == _digest(raw)).first()
    now = datetime.now(timezone.utc)
    if session is None or session.revoked_at is not None or session.expires_at.replace(tzinfo=timezone.utc) <= now:
        raise HTTPException(status_code=401, detail="Session expired")
    user = db.get(AdminUser, session.admin_user_id)
    if user is None or user.disabled:
        raise HTTPException(status_code=401, detail="Account disabled")
    request.state.admin_session = session
    return user


def require_csrf(request: Request, user: AdminUser = Depends(current_admin), db: Session = Depends(get_db)) -> AdminUser:
    require_origin(request)
    session = getattr(request.state, "admin_session", None)
    supplied = request.headers.get("X-CSRF-Token", "")
    if session is None or not supplied or not hmac.compare_digest(session.csrf_hash, _digest(supplied)):
        raise HTTPException(status_code=403, detail="CSRF validation failed")
    return user


def require_admin(user: AdminUser = Depends(require_csrf)) -> AdminUser:
    if user.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Insufficient role")
    return user


def logout_admin(request: Request, response: Response, user: AdminUser, db: Session) -> None:
    session = getattr(request.state, "admin_session", None)
    if session is not None:
        session.revoked_at = datetime.now(timezone.utc)
        _audit(db, user.username, "auth.logout", user.id)
        db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
