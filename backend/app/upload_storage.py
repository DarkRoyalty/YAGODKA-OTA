"""Private immutable artifact storage with local and S3-compatible providers."""
import hashlib
import os
import tempfile
from pathlib import Path
from typing import BinaryIO, Iterator

_LOCAL_PREFIX = "local:"
_S3_PREFIX = "s3:"


def storage_root() -> Path:
    root = Path(os.getenv("OTA_ARTIFACT_STORAGE_DIR", os.getenv("APK_STORAGE_DIR", "./private-artifact-storage"))).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def create_upload_temp() -> tuple[int, Path]:
    root = storage_root()
    fd, name = tempfile.mkstemp(prefix=".upload-", suffix=".part", dir=root)
    return fd, Path(name)


def _provider() -> str:
    value = os.getenv("OTA_STORAGE_PROVIDER", "local").strip().lower()
    if value not in {"local", "s3"}:
        raise RuntimeError("OTA_STORAGE_PROVIDER must be either 'local' or 's3'")
    return value


def _s3_config() -> dict:
    bucket = os.getenv("OTA_S3_BUCKET", "").strip()
    if not bucket:
        raise RuntimeError("OTA_S3_BUCKET is required when S3 storage is enabled")
    return {
        "bucket": bucket,
        "endpoint_url": os.getenv("OTA_S3_ENDPOINT_URL", "").strip() or None,
        "region_name": os.getenv("OTA_S3_REGION", "us-east-1").strip(),
        "aws_access_key_id": os.getenv("OTA_S3_ACCESS_KEY_ID", "").strip() or None,
        "aws_secret_access_key": os.getenv("OTA_S3_SECRET_ACCESS_KEY", "").strip() or None,
    }


def _s3_client():
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise RuntimeError("S3 storage requires the boto3 dependency") from exc
    config = _s3_config()
    return boto3.client(
        "s3",
        endpoint_url=config["endpoint_url"],
        region_name=config["region_name"],
        aws_access_key_id=config["aws_access_key_id"],
        aws_secret_access_key=config["aws_secret_access_key"],
        config=Config(
            s3={"addressing_style": "path" if os.getenv("OTA_S3_FORCE_PATH_STYLE", "false").lower() in {"1", "true", "yes"} else "auto"},
            retries={"max_attempts": 4, "mode": "standard"},
        ),
    ), config["bucket"]


def _safe_object_key(value: str) -> str:
    key = value.strip().lstrip("/")
    if not key or "\\" in key or any(part in {"", ".", ".."} for part in key.split("/")):
        raise ValueError("Invalid artifact storage key")
    if not key.lower().endswith((".exe", ".apk")):
        raise ValueError("Artifact storage key must end with an approved immutable artifact extension")
    return key


def commit_upload(temp_path: Path, storage_name: str, provider: str | None = None) -> str:
    name = _safe_object_key(storage_name)
    provider = provider or _provider()
    if provider not in {"local", "s3"}:
        raise ValueError("Unsupported artifact storage provider")
    if provider == "local":
        destination = storage_root() / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Hard-link creation is atomic and refuses to overwrite an existing immutable artifact.
        os.link(temp_path, destination)
        Path(temp_path).unlink(missing_ok=True)
        return _LOCAL_PREFIX + name

    client, bucket = _s3_client()
    prefix = os.getenv("OTA_S3_PREFIX", "yagodka-ota/artifacts").strip().strip("/")
    object_key = f"{prefix}/{name}" if prefix else name
    object_key = _safe_object_key(object_key)
    try:
        client.head_object(Bucket=bucket, Key=object_key)
    except Exception as exc:
        response = getattr(exc, "response", {})
        error = response.get("Error", {}) if isinstance(response, dict) else {}
        code = str(error.get("Code", ""))
        if code not in {"404", "NoSuchKey", "NotFound"}:
            raise
    else:
        raise FileExistsError("Immutable S3 artifact already exists")
    content_type = "application/vnd.microsoft.portable-executable" if name.lower().endswith(".exe") else "application/vnd.android.package-archive"
    client.upload_file(
        str(temp_path), bucket, object_key,
        ExtraArgs={"ContentType": content_type, "Metadata": {"immutable": "true"}},
    )
    return _S3_PREFIX + object_key


def _decode_storage_key(storage_key: str) -> tuple[str, str]:
    if storage_key.startswith(_S3_PREFIX):
        return "s3", _safe_object_key(storage_key[len(_S3_PREFIX):])
    if storage_key.startswith(_LOCAL_PREFIX):
        return "local", _safe_object_key(storage_key[len(_LOCAL_PREFIX):])
    # Backward compatibility for artifacts created before provider tags existed.
    return "local", _safe_object_key(storage_key)


def delete_file(storage_key: str | Path | None) -> None:
    if storage_key is None:
        return
    try:
        value = str(storage_key)
        if value.endswith(".part") or value.startswith("/"):
            Path(value).unlink(missing_ok=True)
            return
        provider, key = _decode_storage_key(value)
        if provider == "local":
            root = storage_root().resolve()
            target = (root / key).resolve()
            target.relative_to(root)
            target.unlink(missing_ok=True)
        else:
            client, bucket = _s3_client()
            client.delete_object(Bucket=bucket, Key=key)
    except Exception:
        # Cleanup must never mask the original registry or upload failure.
        pass


def artifact_info(storage_key: str) -> tuple[bool, int | None]:
    try:
        provider, key = _decode_storage_key(storage_key)
        if provider == "local":
            root = storage_root().resolve()
            raw_target = root / key
            if raw_target.is_symlink():
                return False, None
            target = raw_target.resolve()
            target.relative_to(root)
            if not target.is_file():
                return False, None
            return True, target.stat().st_size
        client, bucket = _s3_client()
        result = client.head_object(Bucket=bucket, Key=key)
        return True, int(result.get("ContentLength", 0))
    except Exception:
        return False, None


def open_artifact(storage_key: str):
    provider, key = _decode_storage_key(storage_key)
    if provider == "local":
        root = storage_root().resolve()
        raw_target = root / key
        if raw_target.is_symlink():
            raise FileNotFoundError("Artifact file not found")
        target = raw_target.resolve()
        target.relative_to(root)
        if not target.is_file():
            raise FileNotFoundError("Artifact file not found")
        return "local", target, target.stat().st_size
    client, bucket = _s3_client()
    try:
        result = client.get_object(Bucket=bucket, Key=key)
    except Exception as exc:
        response = getattr(exc, "response", {})
        error = response.get("Error", {}) if isinstance(response, dict) else {}
        if str(error.get("Code", "")) in {"NoSuchKey", "NotFound", "404"}:
            raise FileNotFoundError("Artifact object not found") from exc
        raise
    return "s3", result["Body"], int(result.get("ContentLength", 0))



def verify_artifact(
    storage_key: str,
    expected_sha256: str,
    expected_size: int,
    expected_publisher_thumbprint: str | None = None,
    expected_product_name: str | None = None,
    expected_version_name: str | None = None,
    expected_version_code: int | None = None,
) -> dict:
    """Stream-check immutable bytes and verify Authenticode against the exact hashed EXE copy."""
    digest = hashlib.sha256()
    size = 0
    temp_path = None
    output = None
    stream = None
    try:
        provider, source, reported_size = open_artifact(storage_key)
        is_exe = storage_key.lower().endswith(".exe")
        if provider == "local":
            stream = source.open("rb")
        else:
            stream = source
        if is_exe:
            fd, name = tempfile.mkstemp(prefix="ota-exe-verify-", suffix=".exe")
            temp_path = Path(name)
            output = os.fdopen(fd, "wb")
        try:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
                if output is not None:
                    output.write(chunk)
            if output is not None:
                output.flush()
                os.fsync(output.fileno())
        finally:
            stream.close()
            stream = None
            if output is not None:
                output.close()
                output = None
        hash_matches = digest.hexdigest() == expected_sha256
        size_matches = size == expected_size and reported_size == expected_size
        authenticode_valid = None
        publisher_matches = None
        product_matches = None
        version_matches = None
        if is_exe and size_matches and hash_matches:
            try:
                from app.windows_exe_inspector import inspect_windows_exe
                metadata = inspect_windows_exe(temp_path)
                authenticode_valid = True
                publisher_matches = (
                    expected_publisher_thumbprint is not None
                    and metadata.publisher_thumbprint == expected_publisher_thumbprint
                )
                product_matches = expected_product_name is not None and metadata.product_name == expected_product_name
                version_matches = (
                    expected_version_name is not None and metadata.version_name == expected_version_name
                    and expected_version_code is not None and metadata.version_code == expected_version_code
                )
            except Exception:
                authenticode_valid = False
                publisher_matches = False
                product_matches = False
                version_matches = False
        return {
            "available": True,
            "size_matches": size_matches,
            "sha256_matches": hash_matches,
            "authenticode_valid": authenticode_valid,
            "publisher_matches": publisher_matches,
            "product_matches": product_matches,
            "version_matches": version_matches,
            "actual_size_bytes": size,
        }
    except FileNotFoundError:
        return {
            "available": False, "size_matches": False, "sha256_matches": False,
            "authenticode_valid": False, "publisher_matches": False, "product_matches": False, "version_matches": False, "actual_size_bytes": None,
        }
    except Exception:
        return {
            "available": False, "size_matches": False, "sha256_matches": False,
            "authenticode_valid": False, "publisher_matches": False, "product_matches": False, "version_matches": False, "actual_size_bytes": None,
        }
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
        if output is not None:
            try:
                output.close()
            except Exception:
                pass
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def s3_status() -> dict:
    config = _s3_config()
    client, bucket = _s3_client()
    client.head_bucket(Bucket=bucket)
    return {
        "provider": "s3",
        "configured": True,
        "connected": True,
        "writable": None,
        "available_bytes": None,
        "total_bytes": None,
        "artifact_count": None,
        "stored_bytes": None,
        "capacity_percent": None,
        "bucket_label": "Private S3-compatible bucket",
        "endpoint_configured": bool(config["endpoint_url"]),
        "region": config["region_name"],
    }
