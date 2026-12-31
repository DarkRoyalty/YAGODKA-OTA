import base64
import hashlib

from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.database import SessionLocal, engine, initialize_database
from app import main as main_module
from app.main import app
from app.manifest_signing import canonical_manifest, verify_manifest_signature
from app.models import Base, Build, ChannelRecord, Publication, RolloutState

Base.metadata.create_all(bind=engine)
initialize_database()


def _verified_artifact(*args, **kwargs):
    return {
        "available": True, "size_matches": True, "sha256_matches": True,
        "authenticode_valid": True, "publisher_matches": True,
        "product_matches": True, "version_matches": True,
        "actual_size_bytes": len(b"immutable-test-exe"),
    }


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
    monkeypatch.setenv("OTA_ARTIFACT_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(main_module, "verify_artifact", _verified_artifact)
    artifact_bytes = b"immutable-test-exe"
    (tmp_path / "manifest-test.exe").write_bytes(artifact_bytes)
    with SessionLocal() as db:
        db.query(Publication).delete()
        db.query(RolloutState).delete()
        for channel in db.query(ChannelRecord).all():
            channel.current_build_id = None
        db.commit()
        db.query(Build).delete()
        build = Build(
            id="00000000-0000-0000-0000-000000000001", version_name="2.4.0.0", version_code=2040000,
            variant="windows-x64", package_id="YAGODKA OTA",
            file_name="YAGODKA-OTA-2.4.0.exe", storage_key="local:manifest-test.exe",
            size_bytes=len(artifact_bytes),
            sha256=hashlib.sha256(artifact_bytes).hexdigest(),
            signing_certificate_sha256="b" * 64,
            artifact_kind="windows-exe", publisher_thumbprint="a" * 40,
        )
        db.add(build)
        db.add(Build(
            id="00000000-0000-0000-0000-000000000002", version_name="2.3.0.0", version_code=2030000,
            variant="windows-x64", package_id="YAGODKA OTA",
            file_name="YAGODKA-OTA-unpublished.exe", storage_key="local:unpublished.exe",
            size_bytes=1, sha256="c" * 64, signing_certificate_sha256="d" * 64,
            artifact_kind="windows-exe", publisher_thumbprint="a" * 40,
        ))
        db.flush()
        channel = db.get(ChannelRecord, "stable-windows-x64")
        channel.current_build_id = build.id
        db.commit()

    with TestClient(app) as client:
        response = client.get("/api/v1/manifest/stable-windows-x64")
        assert response.status_code == 200
        envelope = response.json()
        assert envelope["key_id"] == "test-key-1"
        assert envelope["payload"]["artifact_type"] == "windows-exe"
        assert envelope["payload"]["architecture"] == "x64"
        assert envelope["payload"]["version_code"] == 2040000
        assert envelope["payload"]["channel_id"] == "stable-windows-x64"
        assert envelope["payload"]["variant"] == "windows-x64"
        assert envelope["payload"]["package_id"] == "YAGODKA OTA"
        assert envelope["payload"]["publisher_thumbprint"] == "a" * 40
        assert envelope["payload"]["size_bytes"] == len(artifact_bytes)
        assert envelope["payload"]["sha256"] == hashlib.sha256(artifact_bytes).hexdigest()
        assert envelope["payload"]["generated_at"]
        assert envelope["payload"]["download_path"] == "/api/v1/artifacts/00000000-0000-0000-0000-000000000001/download"
        assert base64.b64decode(envelope["signed_payload_b64"]) == canonical_manifest(envelope["payload"])
        assert verify_manifest_signature(
            envelope["payload"], envelope["signature"],
            base64.b64encode(public_raw).decode("ascii"),
        )
        download = client.get(envelope["payload"]["download_path"])
        assert download.status_code == 200
        assert download.content == artifact_bytes
        assert "immutable" in download.headers["cache-control"]

        with SessionLocal() as db:
            db.add(RolloutState(
                channel_id="stable-windows-x64",
                build_id="00000000-0000-0000-0000-000000000001",
                stage="internal", percent=0, status="active",
                updated_by="test", cohort_salt="test-cohort",
            ))
            db.commit()
        staged_download = client.get(envelope["payload"]["download_path"])
        assert staged_download.status_code == 409

        unpublished = client.get("/api/v1/artifacts/00000000-0000-0000-0000-000000000002/download")
        assert unpublished.status_code == 404


def test_manifest_fails_closed_without_signing_key(monkeypatch):
    monkeypatch.delenv("OTA_MANIFEST_PRIVATE_KEY_B64", raising=False)
    with TestClient(app) as client:
        response = client.get("/api/v1/manifest/stable-windows-x64")
    assert response.status_code in {404, 503}
