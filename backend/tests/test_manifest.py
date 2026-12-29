import base64

from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.database import SessionLocal, engine, initialize_database
from app.main import app
from app.manifest_signing import canonical_manifest, verify_manifest_signature
from app.models import Base, Build, ChannelRecord, Publication

Base.metadata.create_all(bind=engine)
initialize_database()


def test_signed_manifest_and_immutable_download(tmp_path, monkeypatch):
    private_key = Ed25519PrivateKey.generate()
    private_raw = private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_raw = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    monkeypatch.setenv("OTA_MANIFEST_PRIVATE_KEY_B64", base64.b64encode(private_raw).decode("ascii"))
    monkeypatch.setenv("OTA_MANIFEST_KEY_ID", "test-key-1")
    monkeypatch.setenv("APK_STORAGE_DIR", str(tmp_path))
    artifact_bytes = b"immutable-test-apk"
    (tmp_path / "manifest-test.apk").write_bytes(artifact_bytes)
    with SessionLocal() as db:
        db.query(Publication).delete()
        for channel in db.query(ChannelRecord).all():
            channel.current_build_id = None
        db.commit()
        db.query(Build).delete()
        build = Build(
            id="manifest-build", version_name="2.4.0", version_code=204,
            variant="akane", package_id="com.example.akane",
            file_name="yagodka-2.4.0.apk", storage_key="manifest-test.apk",
            size_bytes=len(artifact_bytes),
            sha256=__import__("hashlib").sha256(artifact_bytes).hexdigest(),
            signing_certificate_sha256="b" * 64,
        )
        db.add(build)
        db.flush()
        channel = db.get(ChannelRecord, "stable-akane")
        channel.current_build_id = build.id
        db.commit()

    with TestClient(app) as client:
        response = client.get("/api/v1/manifest/stable-akane")
        assert response.status_code == 200
        envelope = response.json()
        assert envelope["key_id"] == "test-key-1"
        assert envelope["payload"]["version_code"] == 204
        assert envelope["payload"]["download_path"] == "/api/v1/artifacts/manifest-build/download"
        assert base64.b64decode(envelope["signed_payload_b64"]) == canonical_manifest(envelope["payload"])
        assert verify_manifest_signature(
            envelope["payload"], envelope["signature"],
            base64.b64encode(public_raw).decode("ascii"),
        )
        download = client.get(envelope["payload"]["download_path"])
        assert download.status_code == 200
        assert download.content == artifact_bytes
        assert "immutable" in download.headers["cache-control"]


def test_manifest_fails_closed_without_signing_key(monkeypatch):
    monkeypatch.delenv("OTA_MANIFEST_PRIVATE_KEY_B64", raising=False)
    with TestClient(app) as client:
        response = client.get("/api/v1/manifest/stable-akane")
    assert response.status_code in {404, 503}
