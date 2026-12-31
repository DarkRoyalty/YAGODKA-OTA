"""Operational status for private local and S3-compatible artifact storage."""
import os
import shutil
import tempfile
from pathlib import Path

from app.upload_storage import _provider, s3_status, storage_root


def _local_write_probe(root: Path) -> bool:
    """Prove that the API process can create and remove a private temporary file."""
    fd, name = tempfile.mkstemp(prefix=".ota-storage-probe-", dir=root)
    probe = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(b"ok")
            stream.flush()
            os.fsync(stream.fileno())
        return True
    finally:
        probe.unlink(missing_ok=True)


def status() -> dict:
    try:
        provider = _provider()
    except RuntimeError:
        return {
            "provider": "invalid",
            "status": "unavailable",
            "configured": False,
            "connected": False,
            "writable": False,
            "message": "Unsupported artifact storage provider configuration",
            "available_bytes": None,
            "total_bytes": None,
            "artifact_count": None,
            "stored_bytes": None,
            "capacity_percent": None,
        }

    if provider == "s3":
        try:
            result = s3_status()
            result.update({
                "status": "connected",
                "message": "Bucket endpoint is reachable; write permission is not probed.",
                "writable": None,
                "write_capability": "unknown",
            })
            return result
        except Exception:
            return {
                "provider": "s3",
                "status": "unavailable",
                "configured": bool(os.getenv("OTA_S3_BUCKET", "").strip()),
                "connected": False,
                "writable": None,
                "write_capability": "unknown",
                "available_bytes": None,
                "total_bytes": None,
                "artifact_count": None,
                "stored_bytes": None,
                "capacity_percent": None,
                "bucket_label": "Private S3-compatible bucket",
                "endpoint_configured": bool(os.getenv("OTA_S3_ENDPOINT_URL", "").strip()),
                "region": os.getenv("OTA_S3_REGION", "us-east-1"),
                "message": "Bucket is unreachable or storage configuration is incomplete.",
            }

    try:
        root = storage_root()
        if not root.is_dir():
            raise OSError("Storage root is not a directory")
        usage = shutil.disk_usage(root)
        writable = _local_write_probe(root)
        artifacts = [
            path for path in root.glob("*.exe")
            if path.is_file() and not path.is_symlink()
        ]
        stored_bytes = 0
        for artifact in artifacts:
            try:
                stored_bytes += artifact.stat(follow_symlinks=False).st_size
            except OSError:
                continue
        capacity_percent = round((usage.used / usage.total) * 100, 1) if usage.total else 0
        status_value = "healthy" if writable and usage.free > 0 else "degraded"
        message = "Local artifact storage is reachable and writable." if writable else "Local artifact storage is reachable but not writable."
        if usage.free == 0:
            status_value = "degraded"
            message = "Local storage volume has no free space."
        return {
            "provider": "local",
            "status": status_value,
            "configured": True,
            "connected": True,
            "writable": writable,
            "write_capability": "verified" if writable else "failed",
            "available_bytes": usage.free,
            "total_bytes": usage.total,
            "artifact_count": len(artifacts),
            "stored_bytes": stored_bytes,
            "capacity_percent": capacity_percent,
            "path_label": "Private server storage",
            "message": message,
        }
    except (OSError, RuntimeError):
        return {
            "provider": "local",
            "status": "unavailable",
            "configured": False,
            "connected": False,
            "writable": False,
            "write_capability": "failed",
            "available_bytes": None,
            "total_bytes": None,
            "artifact_count": None,
            "stored_bytes": None,
            "capacity_percent": None,
            "path_label": "Private artifact storage",
            "message": "Local artifact storage is unavailable or cannot be inspected.",
        }
