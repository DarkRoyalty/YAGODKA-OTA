"""Operational status for the private local APK storage provider."""
import os
import shutil
from pathlib import Path

from app.upload_storage import storage_root


def status() -> dict:
    root = storage_root()
    try:
        usage = shutil.disk_usage(root)
        writable = os.access(root, os.W_OK)
        artifacts = [path for path in root.glob("*.apk") if path.is_file()]
        used_bytes = sum(path.stat().st_size for path in artifacts)
        return {
            "provider": "local",
            "configured": True,
            "writable": writable,
            "available_bytes": usage.free,
            "total_bytes": usage.total,
            "artifact_count": len(artifacts),
            "stored_bytes": used_bytes,
            "capacity_percent": round((usage.used / usage.total) * 100, 1) if usage.total else 0,
            "path_label": "Private server storage",
        }
    except OSError:
        return {
            "provider": "local",
            "configured": True,
            "writable": False,
            "available_bytes": None,
            "total_bytes": None,
            "artifact_count": None,
            "stored_bytes": None,
            "capacity_percent": None,
            "path_label": "Private server storage",
        }
