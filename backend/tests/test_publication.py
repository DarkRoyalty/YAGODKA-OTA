from fastapi.testclient import TestClient

from app.auth import hash_password
from app.database import SessionLocal, engine, initialize_database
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
        for build_id, variant, code in (
            ("artifact-akane-1", "akane", 10),
            ("artifact-akane-2", "akane", 11),
            ("artifact-vk-1", "vk-stock", 12),
        ):
            db.add(Build(
                id=build_id, version_name=f"1.{code}", version_code=code,
                variant=variant, package_id=f"com.example.{variant}",
                file_name=f"{build_id}.apk", storage_key=f"{build_id}.apk",
                size_bytes=12345, sha256=f"{code:064x}",
                signing_certificate_sha256="a" * 64,
            ))
        db.commit()


def test_publish_and_rollback_preserve_artifacts_and_audit():
    _seed_release_data()
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={
            "username": "publication-owner", "password": "correct horse battery staple",
        })
        assert login.status_code == 200
        csrf = login.json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        first = client.post("/api/v1/channels/stable-akane/publish",
                            headers=headers, json={"build_id": "artifact-akane-1"})
        assert first.status_code == 200
        second = client.post("/api/v1/channels/stable-akane/publish",
                             headers=headers, json={"build_id": "artifact-akane-2"})
        assert second.status_code == 200
        assert second.json()["previous_build"] == "artifact-akane-1"
        channels = client.get("/api/v1/channels").json()
        stable = next(item for item in channels if item["id"] == "stable-akane")
        assert stable["current_build"] == "artifact-akane-2"
        rollback = client.post("/api/v1/channels/stable-akane/rollback", headers=headers)
        assert rollback.status_code == 200
        assert rollback.json()["current_build"] == "artifact-akane-1"
        mismatch = client.post("/api/v1/channels/stable-akane/publish",
                               headers=headers, json={"build_id": "artifact-vk-1"})
        assert mismatch.status_code == 422
    with SessionLocal() as db:
        assert db.query(Build).count() == 3
        assert db.query(Publication).filter(Publication.channel_id == "stable-akane").count() == 3
        assert db.query(AuditEvent).filter(AuditEvent.action == "channel.published").count() == 2
        assert db.query(AuditEvent).filter(AuditEvent.action == "channel.rolled_back").count() == 1


def test_publish_requires_csrf_and_admin_role():
    _seed_release_data()
    with TestClient(app) as client:
        response = client.post("/api/v1/channels/stable-akane/publish",
                               json={"build_id": "artifact-akane-1"})
    assert response.status_code == 401
