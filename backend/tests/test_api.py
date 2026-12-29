from fastapi.testclient import TestClient

from app.database import engine
from app.main import app
from app.models import Base

# CI uses an isolated SQLite database. Production schema is managed by Alembic.
Base.metadata.create_all(bind=engine)


def test_health_endpoint():
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_four_release_channels_are_configured():
    with TestClient(app) as client:
        response = client.get("/api/v1/channels")
    assert response.status_code == 200
    channels = response.json()
    assert [channel["id"] for channel in channels] == [
        "beta-akane",
        "beta-vk-stock",
        "stable-akane",
        "stable-vk-stock",
    ]
    assert all(channel["status"] == "empty" for channel in channels)
    assert all(channel["current_build"] is None for channel in channels)


def test_build_registry_starts_empty():
    with TestClient(app) as client:
        response = client.get("/api/v1/builds")
    assert response.status_code == 200
    assert response.json() == []


def test_upload_is_disabled_without_server_secret(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "UPLOAD_TOKEN", "")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/builds",
            data={"variant": "akane"},
            files={"file": ("sample.apk", b"not-an-apk", "application/vnd.android.package-archive")},
        )
    assert response.status_code == 503


def test_upload_rejects_invalid_token(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "UPLOAD_TOKEN", "test-only-secret")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/builds",
            headers={"X-OTA-Upload-Token": "wrong-secret"},
            data={"variant": "akane"},
            files={"file": ("sample.apk", b"not-an-apk", "application/vnd.android.package-archive")},
        )
    assert response.status_code == 401
