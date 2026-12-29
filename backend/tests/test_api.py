from fastapi.testclient import TestClient

from app.main import app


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
