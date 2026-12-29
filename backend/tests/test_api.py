from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_four_release_channels_are_configured():
    response = client.get("/api/v1/channels")
    assert response.status_code == 200
    channels = response.json()
    assert [channel["id"] for channel in channels] == [
        "stable-akane",
        "stable-vk-stock",
        "beta-akane",
        "beta-vk-stock",
    ]
    assert all(channel["status"] == "empty" for channel in channels)
