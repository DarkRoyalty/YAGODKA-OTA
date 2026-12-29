"""Operational status for private local and S3-compatible artifact storage."""
import os
import shutil

from app.upload_storage import _provider, s3_status, storage_root


def status() -> dict:
    try:
        provider = _provider()
        if provider == "s3":
            try:
                return s3_status()
            except Exception:
                return {
                    "provider": "s3", "configured": bool(os.getenv("OTA_S3_BUCKET", "").strip()),
                    "connected": False, "writable": None, "available_bytes": None,
                    "total_bytes": None, "artifact_count": None, "stored_bytes": None,
                    "capacity_percent": None, "bucket_label": "Private S3-compatible bucket",
                    "endpoint_configured": bool(os.getenv("OTA_S3_ENDPOINT_URL", "").strip()),
                    "region": os.getenv("OTA_S3_REGION", "us-east-1"),
                }
        root = storage_root()
        usage = shutil.disk_usage(root)
        writable = os.access(root, os.W_OK)
        artifacts = [path for path in root.glob("*.apk") if path.is_file()]
        used_bytes = sum(path.stat().st_size for path in artifacts)
        return {
            "provider": "local", "configured": True, "connected": True,
            "writable": writable, "available_bytes": usage.free, "total_bytes": usage.total,
            "artifact_count": len(artifacts), "stored_bytes": used_bytes,
            "capacity_percent": round((usage.used / usage.total) * 100, 1) if usage.total else 0,
            "path_label": "Private server storage",
        }
    except (OSError, RuntimeError):
        return {
            "provider": os.getenv("OTA_STORAGE_PROVIDER", "local"),
            "configured": False, "connected": False, "writable": False,
            "available_bytes": None, "total_bytes": None, "artifact_count": None,
            "stored_bytes": None, "capacity_percent": None,
            "path_label": "Private artifact storage",
        }
