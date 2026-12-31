from fastapi.testclient import TestClient

from app.auth import hash_password
from app.database import SessionLocal, engine, initialize_database
from app import main as main_module
from app.main import app
from app.models import AdminSession, AdminUser, AuditEvent, Base, Build, ChannelRecord, Publication

Base.metadata.create_all(bind=engine)
initialize_database()


def _seed_release_data():
    with SessionLocal() as db:
        for channel in db.query(ChannelRecord).all():
            channel.current_build_id = None
        db.commit()
        db.query(Publication).delete()
        db.query(AdminSession).delete()
        db.query(AuditEvent).delete()
        db.query(Build).delete()
        db.query(AdminUser).delete()
        db.add(AdminUser(
            id="publication-owner", username="publication-owner",
            password_hash=hash_password("correct horse battery staple"),
            role="owner", disabled=False,
        ))
        for build_id, variant, code, version in (
            ("artifact-windows-1", "windows-x64", 1000000, "1.0.0.0"),
            ("artifact-windows-2", "windows-x64", 1000100, "1.0.1.0"),
            ("artifact-other-arch", "windows-arm64", 1000200, "1.0.2.0"),
        ):
            db.add(Build(
                id=build_id, version_name=version, version_code=code,
                variant=variant, package_id="YAGODKA OTA",
                file_name=f"{build_id}.exe", storage_key=f"local:{build_id}.exe",
                size_bytes=12345, sha256=f"{code:064x}",
                signing_certificate_sha256="b" * 64,
                artifact_kind="windows-exe", publisher_thumbprint="a" * 40,
            ))
        db.commit()


def _verified_artifact(*args, **kwargs):
    return {
        "available": True, "size_matches": True, "sha256_matches": True,
        "authenticode_valid": True, "publisher_matches": True,
        "product_matches": True, "version_matches": True,
        "actual_size_bytes": 12345,
    }


def _healthy_registry():
    return {"status": "healthy", "blockers": [], "warnings": [], "read_only": True}


def test_publish_and_rollback_preserve_artifacts_and_audit(monkeypatch):
    _seed_release_data()
    monkeypatch.setenv("OTA_WINDOWS_PRODUCT_NAME", "YAGODKA OTA")
    monkeypatch.setenv("OTA_WINDOWS_PUBLISHER_THUMBPRINT", "a" * 40)
    monkeypatch.setattr(main_module, "verify_artifact", _verified_artifact)
    monkeypatch.setattr(main_module, "verify_restored_system", _healthy_registry)
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={
            "username": "publication-owner", "password": "correct horse battery staple",
        })
        assert login.status_code == 200
        csrf = login.json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        first = client.post("/api/v1/channels/stable-windows-x64/publish",
                            headers=headers, json={"build_id": "artifact-windows-1"})
        assert first.status_code == 200
        second = client.post("/api/v1/channels/stable-windows-x64/publish",
                             headers=headers, json={"build_id": "artifact-windows-2"})
        assert second.status_code == 200
        assert second.json()["previous_build"] == "artifact-windows-1"
        channels = client.get("/api/v1/channels").json()
        stable = next(item for item in channels if item["id"] == "stable-windows-x64")
        assert stable["current_build"] == "artifact-windows-2"
        rollback = client.post("/api/v1/channels/stable-windows-x64/rollback", headers=headers)
        assert rollback.status_code == 200
        assert rollback.json()["current_build"] == "artifact-windows-1"
        mismatch = client.post("/api/v1/channels/stable-windows-x64/publish",
                               headers=headers, json={"build_id": "artifact-other-arch"})
        assert mismatch.status_code == 422
    with SessionLocal() as db:
        assert db.query(Build).count() == 3
        assert db.query(Publication).filter(Publication.channel_id == "stable-windows-x64").count() == 3
        assert db.query(AuditEvent).filter(AuditEvent.action == "channel.published").count() == 2
        assert db.query(AuditEvent).filter(AuditEvent.action == "channel.rolled_back").count() == 1


def test_publish_requires_csrf_and_admin_role():
    _seed_release_data()
    with TestClient(app) as client:
        response = client.post("/api/v1/channels/stable-windows-x64/publish",
                               json={"build_id": "artifact-windows-1"})
    assert response.status_code == 401
