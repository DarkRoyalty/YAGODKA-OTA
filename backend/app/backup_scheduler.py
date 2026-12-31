"""Scheduled backups, generation retention and operational alerting."""
from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from app.backup import BACKUP_DIR, _backup_s3_client, _sha_file, create_backup, replicate_backup, shared_restore_lock, verify_backup


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _status_path() -> Path:
    return BACKUP_DIR / "scheduler-status.json"


def _write_status(state: dict) -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = _status_path()
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, sort_keys=True, indent=2), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def _send_alert(message: str) -> bool:
    url = os.getenv("OTA_BACKUP_ALERT_WEBHOOK_URL", "").strip()
    if not url:
        return False
    if not url.startswith("https://"):
        raise RuntimeError("Backup alert webhook must use HTTPS")
    payload = json.dumps({"text": message, "service": "YAGODKA OTA backup"}).encode("utf-8")
    request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=8) as response:
        return 200 <= response.status < 300


def _remote_copy_verified(path: Path) -> bool:
    if not os.getenv("OTA_BACKUP_S3_BUCKET", "").strip():
        return True
    client, bucket = _backup_s3_client()
    prefix = os.getenv("OTA_BACKUP_S3_PREFIX", "yagodka-ota/disaster-recovery").strip().strip("/")
    key = f"{prefix}/{path.name}" if prefix else path.name
    digest, size = _sha_file(path)
    head = client.head_object(Bucket=bucket, Key=key)
    return int(head.get("ContentLength", -1)) == size and head.get("Metadata", {}).get("sha256") == digest


def _prune_generations() -> dict:
    keep_daily = max(1, int(os.getenv("OTA_BACKUP_KEEP_DAILY", "7")))
    keep_weekly = max(0, int(os.getenv("OTA_BACKUP_KEEP_WEEKLY", "4")))
    keep_monthly = max(0, int(os.getenv("OTA_BACKUP_KEEP_MONTHLY", "12")))
    archives = sorted(BACKUP_DIR.glob("yagodka-ota-*.tar"), key=lambda p: p.stat().st_mtime, reverse=True)
    keep: set[Path] = set()
    daily: set[str] = set()
    weekly: set[tuple[int, int]] = set()
    monthly: set[tuple[int, int]] = set()
    for path in archives:
        stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        day = stamp.date().isoformat()
        week = (stamp.isocalendar().year, stamp.isocalendar().week)
        month = (stamp.year, stamp.month)
        if day not in daily and len(daily) < keep_daily:
            daily.add(day)
            keep.add(path)
        if week not in weekly and len(weekly) < keep_weekly:
            weekly.add(week)
            keep.add(path)
        if month not in monthly and len(monthly) < keep_monthly:
            monthly.add(month)
            keep.add(path)
    deleted = []
    skipped_remote = []
    for path in archives:
        if path in keep:
            continue
        try:
            if not _remote_copy_verified(path):
                skipped_remote.append(path.name)
                continue
            path.unlink()
            deleted.append(path.name)
        except Exception:
            skipped_remote.append(path.name)
    return {"kept": len(keep), "deleted": deleted, "skipped_without_verified_remote": skipped_remote}


def main() -> None:
    interval = max(3600, int(os.getenv("OTA_BACKUP_INTERVAL_SECONDS", "86400")))
    retry = max(60, int(os.getenv("OTA_BACKUP_RETRY_SECONDS", "900")))
    alert_cooldown = max(3600, int(os.getenv("OTA_BACKUP_ALERT_COOLDOWN_SECONDS", "21600")))
    retention = {"mode": "generations", "daily": max(1, int(os.getenv("OTA_BACKUP_KEEP_DAILY", "7"))), "weekly": max(0, int(os.getenv("OTA_BACKUP_KEEP_WEEKLY", "4"))), "monthly": max(0, int(os.getenv("OTA_BACKUP_KEEP_MONTHLY", "12")))}
    try:
        state = json.loads(_status_path().read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    while True:
        attempted_at = _now()
        state.update({"last_attempt_at": attempted_at, "next_attempt_at": None, "retention": retention})
        _write_status(state)
        try:
            with shared_restore_lock():
                path = create_backup()
                report = verify_backup(path)
                remote_report = None
                if os.getenv("OTA_BACKUP_S3_BUCKET", "").strip():
                    remote_report = replicate_backup(path)
                pruning = _prune_generations()
                state.update({
                    "last_success_at": _now(), "last_archive": path.name, "last_error": None,
                    "consecutive_failures": 0, "last_verified_files": report["verified_files"],
                    "remote_replicated": bool(remote_report), "retention_result": pruning,
                    "alert_state": "healthy" if os.getenv("OTA_BACKUP_ALERT_WEBHOOK_URL", "").strip() else "not_configured",
                })
                print(f"Scheduled backup complete: {path.name}; verified={report['verified_files']}; remote={bool(remote_report)}; pruned={len(pruning['deleted'])}", flush=True)
            delay = interval
        except Exception as exc:
            failures = int(state.get("consecutive_failures", 0)) + 1
            state.update({"last_error": type(exc).__name__, "consecutive_failures": failures, "alert_state": "failing"})
            print(f"Scheduled backup failed: {type(exc).__name__}", flush=True)
            last_alert = state.get("last_alert_epoch", 0)
            now_epoch = time.time()
            if failures == 1 or now_epoch - float(last_alert or 0) >= alert_cooldown:
                try:
                    sent = _send_alert(f"YAGODKA OTA backup failed ({failures} consecutive failure(s)); last error type: {type(exc).__name__}. Check backup worker logs.")
                    state["last_alert_epoch"] = now_epoch
                    state["alert_state"] = "alert_sent" if sent else "webhook_not_configured"
                except Exception:
                    state["alert_state"] = "alert_delivery_failed"
            delay = retry
        state["next_attempt_at"] = datetime.fromtimestamp(time.time() + delay, timezone.utc).isoformat()
        _write_status(state)
        time.sleep(delay)


if __name__ == "__main__":
    main()
