"""Simple single-process scheduled backup loop for the dedicated Compose service."""
import os
import time
from pathlib import Path

from app.backup import BACKUP_DIR, create_backup, replicate_backup, verify_backup


def main() -> None:
    interval = max(3600, int(os.getenv("OTA_BACKUP_INTERVAL_SECONDS", "86400")))
    retention = max(1, int(os.getenv("OTA_BACKUP_RETENTION_DAYS", "30")))
    while True:
        try:
            path = create_backup()
            report = verify_backup(path)
            remote_report = None
            if os.getenv("OTA_BACKUP_S3_BUCKET", "").strip():
                remote_report = replicate_backup(path)
            print(f"Scheduled backup complete: {path.name}; verified={report['verified_files']}; remote={bool(remote_report)}", flush=True)
            cutoff = time.time() - retention * 86400
            for old in BACKUP_DIR.glob("yagodka-ota-*.tar"):
                if old != path and old.stat().st_mtime < cutoff:
                    old.unlink(missing_ok=True)
        except Exception as exc:
            print(f"Scheduled backup failed: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(interval)


if __name__ == "__main__":
    main()
