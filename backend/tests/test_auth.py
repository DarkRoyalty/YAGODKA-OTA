from fastapi.testclient import TestClient

from app.auth import hash_password
from app.database import SessionLocal, engine
from app.main import app
from app.models import AdminSession, AdminUser, Base

Base.metadata.create_all(bind=engine)


def _create_admin(username: str, role: str = "owner") -> None:
    with SessionLocal() as db:
        db.add(AdminUser(id=f"test-{username}", username=username, password_hash=hash_password("correct horse battery staple"), role=role, disabled=False))
        db.commit()


def test_password_hash_is_not_plaintext_and_verifies():
    hashed = hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    from app.auth import verify_password
    assert verify_password(hashed, "correct horse battery staple")
    assert not verify_password(hashed, "wrong password")


def test_login_cookie_session_csrf_and_logout():
    username = "auth-cookie-test"
    _create_admin(username)
    with TestClient(app) as client:
        response = client.post("/api/v1/auth/login", json={"username": username, "password": "correct horse battery staple"})
        assert response.status_code == 200
        assert response.json()["role"] == "owner"
        cookie = response.cookies.get("yagodka_ota_session")
        assert cookie and "httponly" in response.headers["set-cookie"].lower()
        with SessionLocal() as db:
            session = db.query(AdminSession).filter(AdminSession.admin_user_id == f"test-{username}").one()
            assert session.token_hash != cookie and len(session.token_hash) == 64
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        csrf = client.post("/api/v1/auth/csrf")
        assert csrf.status_code == 200
        logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf.json()["csrf_token"]})
        assert logout.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401



def test_authenticated_audit_history_lists_and_filters_events():
    username = "auth-audit-history-test"
    _create_admin(username)
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": username, "password": "correct horse battery staple"})
        assert login.status_code == 200
        denied = TestClient(app).get("/api/v1/audit")
        assert denied.get("/api/v1/audit").status_code == 401
        response = client.get("/api/v1/audit?limit=10")
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] >= 1
        assert any(item["action"] == "auth.login_succeeded" for item in payload["items"])
        filtered = client.get(f"/api/v1/audit?actor={username}&action=auth.login_succeeded")
        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["actor"] == username


def test_invalid_login_is_rejected():
    with TestClient(app) as client:
        response = client.post("/api/v1/auth/login", json={"username": "not-a-user", "password": "incorrect password"})
    assert response.status_code == 401


def test_upload_requires_authenticated_admin_and_csrf():
    with TestClient(app) as client:
        response = client.post("/api/v1/builds", data={"variant": "akane"}, files={"file": ("sample.apk", b"nope", "application/vnd.android.package-archive")})
    assert response.status_code == 401


def test_viewer_cannot_upload():
    username = "auth-viewer-test"
    _create_admin(username, "viewer")
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": username, "password": "correct horse battery staple"})
        assert login.status_code == 200
        response = client.post("/api/v1/builds", headers={"X-CSRF-Token": login.json()["csrf_token"]},
                               data={"variant": "akane"}, files={"file": ("sample.apk", b"nope", "application/vnd.android.package-archive")})
    assert response.status_code == 403


def test_owner_can_change_role_and_audit_it():
    from app.models import AuditEvent
    owner = "auth-role-owner"
    target = "auth-role-target"
    _create_admin(owner, "owner")
    _create_admin(target, "viewer")
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": owner, "password": "correct horse battery staple"})
        assert login.status_code == 200
        response = client.post(f"/api/v1/admins/test-{target}/role",
                               headers={"X-CSRF-Token": login.json()["csrf_token"]},
                               json={"role": "admin"})
        assert response.status_code == 200
        assert response.json()["role"] == "admin"
    with SessionLocal() as db:
        event = db.query(AuditEvent).filter(AuditEvent.action == "admin.role_changed",
                                             AuditEvent.target_id == f"test-{target}").one()
        assert "from=viewer; to=admin" in event.details


def test_last_owner_cannot_be_demoted():
    username = "auth-last-owner"
    with SessionLocal() as db:
        db.query(AdminSession).delete()
        db.query(AdminUser).delete()
        db.commit()
    _create_admin(username, "owner")
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": username, "password": "correct horse battery staple"})
        response = client.post(f"/api/v1/admins/test-{username}/role",
                               headers={"X-CSRF-Token": login.json()["csrf_token"]},
                               json={"role": "viewer"})
    assert response.status_code == 409


def test_owner_can_list_and_disable_admin_and_revoke_sessions():
    owner = "auth-account-owner"
    target = "auth-account-target"
    _create_admin(owner, "owner")
    _create_admin(target, "admin")
    target_client = TestClient(app)
    target_login = target_client.post("/api/v1/auth/login", json={"username": target, "password": "correct horse battery staple"})
    assert target_login.status_code == 200
    with TestClient(app) as owner_client:
        owner_login = owner_client.post("/api/v1/auth/login", json={"username": owner, "password": "correct horse battery staple"})
        assert owner_login.status_code == 200
        listed = owner_client.get("/api/v1/admins")
        assert listed.status_code == 200
        assert {item["username"] for item in listed.json()} >= {owner, target}
        disabled = owner_client.patch(
            f"/api/v1/admins/test-{target}",
            headers={"X-CSRF-Token": owner_login.json()["csrf_token"]},
            json={"disabled": True},
        )
        assert disabled.status_code == 200
        assert disabled.json()["disabled"] is True
    with SessionLocal() as db:
        target_user = db.get(AdminUser, f"test-{target}")
        assert target_user.disabled is True
        assert db.query(AdminSession).filter(
            AdminSession.admin_user_id == target_user.id,
            AdminSession.revoked_at.is_not(None),
        ).count() == 1
    assert target_client.get("/api/v1/auth/me").status_code == 401
    target_client.close()


def test_non_owner_cannot_manage_admin_accounts():
    username = "auth-account-admin"
    _create_admin(username, "admin")
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": username, "password": "correct horse battery staple"})
        response = client.get("/api/v1/admins")
    assert response.status_code == 403


def test_mfa_encryption_and_totp_verification(monkeypatch):
    from cryptography.fernet import Fernet
    import pyotp
    from app.mfa import decrypt_totp_secret, encrypt_totp_secret, verify_totp
    monkeypatch.setenv("OTA_TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    secret = pyotp.random_base32()
    encrypted = encrypt_totp_secret(secret)
    assert encrypted != secret
    assert decrypt_totp_secret(encrypted) == secret
    assert verify_totp(secret, pyotp.TOTP(secret).now())
    assert not verify_totp(secret, "123")


def test_login_requires_totp_when_enabled(monkeypatch):
    from cryptography.fernet import Fernet
    import pyotp
    from app.mfa import encrypt_totp_secret
    monkeypatch.setenv("OTA_TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    username = "auth-mfa-login-test"
    secret = pyotp.random_base32()
    with SessionLocal() as db:
        db.add(AdminUser(id=f"test-{username}", username=username, password_hash=hash_password("correct horse battery staple"), role="owner", disabled=False, totp_secret_encrypted=encrypt_totp_secret(secret)))
        db.commit()
    with TestClient(app) as client:
        missing = client.post("/api/v1/auth/login", json={"username": username, "password": "correct horse battery staple"})
        assert missing.status_code == 401
        accepted = client.post("/api/v1/auth/login", json={"username": username, "password": "correct horse battery staple", "totp_code": pyotp.TOTP(secret).now()})
        assert accepted.status_code == 200
        assert accepted.json()["mfa_enabled"] is True


def test_mfa_enrollment_confirmation_and_disable(monkeypatch):
    from cryptography.fernet import Fernet
    import pyotp
    from app.mfa import decrypt_totp_secret
    monkeypatch.setenv("OTA_TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    username = "auth-mfa-flow-test"
    _create_admin(username)
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": username, "password": "correct horse battery staple"})
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}
        started = client.post("/api/v1/auth/mfa/enroll", headers=headers)
        assert started.status_code == 200
        secret = started.json()["secret"]
        with SessionLocal() as db:
            user = db.get(AdminUser, f"test-{username}")
            assert user.totp_pending_secret_encrypted != secret
            assert decrypt_totp_secret(user.totp_pending_secret_encrypted) == secret
        confirmed = client.post("/api/v1/auth/mfa/confirm", headers=headers, json={"code": pyotp.TOTP(secret).now()})
        assert confirmed.status_code == 200
        disabled = client.post("/api/v1/auth/mfa/disable", headers=headers, json={"code": pyotp.TOTP(secret).now()})
        assert disabled.status_code == 200
