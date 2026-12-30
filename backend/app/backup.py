"""Consistent, streaming backup archive for the OTA registry and immutable APKs."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

from sqlalchemy import select

from app.database import DATABASE_URL, SessionLocal
from app.models import Build
from app.upload_storage import open_artifact

BACKUP_DIR = Path(os.getenv("OTA_BACKUP_DIR", "/var/lib/yagodka-ota/backups")).resolve()
CHUNK = 1024 * 1024


def _sha_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _database_dump(destination: Path) -> dict:
    parsed = urlparse(DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1))
    if parsed.scheme.startswith("postgres"):
        env = os.environ.copy()
        if parsed.password:
            env["PGPASSWORD"] = unquote(parsed.password)
        command = [
            os.getenv("OTA_PG_DUMP_PATH", "pg_dump"),
            "--format=custom", "--compress=6", "--no-owner", "--no-acl",
            "--host", parsed.hostname or "localhost",
            "--port", str(parsed.port or 5432),
            "--username", unquote(parsed.username or ""),
            "--dbname", (parsed.path or "/").lstrip("/"),
            "--file", str(destination),
        ]
        subprocess.run(command, env=env, check=True, stdout=subprocess.DEVNULL)
        return {"engine": "postgresql", "format": "pg_dump-custom"}
    if parsed.scheme == "sqlite":
        import sqlite3
        source = Path(DATABASE_URL.removeprefix("sqlite:///")).resolve()
        if not source.is_file():
            raise FileNotFoundError("SQLite database file not found")
        src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        dst = sqlite3.connect(str(destination))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return {"engine": "sqlite", "format": "sqlite-snapshot"}
    raise RuntimeError("Unsupported database engine for backup")


def create_backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(BACKUP_DIR, 0o700)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    final_path = BACKUP_DIR / f"yagodka-ota-{timestamp}.tar"
    if final_path.exists():
        raise FileExistsError("Backup archive already exists")
    with tempfile.TemporaryDirectory(prefix="ota-backup-") as temp_name:
        temp = Path(temp_name)
        db_path = temp / "database.dump"
        db_info = _database_dump(db_path)
        db_hash, db_size = _sha_file(db_path)
        artifact_entries = []
        with SessionLocal() as session:
            builds = session.scalars(select(Build).order_by(Build.created_at, Build.id)).all()
            snapshot = [
                {
                    "id": b.id, "version_name": b.version_name, "version_code": b.version_code,
                    "variant": b.variant, "package_id": b.package_id, "file_name": b.file_name,
                    "storage_key": b.storage_key, "size_bytes": b.size_bytes, "sha256": b.sha256,
                    "signing_certificate_sha256": b.signing_certificate_sha256,
                    "created_at": b.created_at.isoformat(),
                } for b in builds
            ]
        artifacts_dir = temp / "artifacts"
        artifacts_dir.mkdir()
        for build in snapshot:
            provider, source, source_size = open_artifact(build["storage_key"])
            target = artifacts_dir / f'{build["id"]}.apk'
            digest = hashlib.sha256()
            written = 0
            try:
                with target.open("xb") as output:
                    if provider == "local":
                        source_stream = source.open("rb")
                    else:
                        source_stream = source
                    try:
                        while chunk := source_stream.read(CHUNK):
                            output.write(chunk)
                            digest.update(chunk)
                            written += len(chunk)
                    finally:
                        source_stream.close()
            except Exception:
                target.unlink(missing_ok=True)
                raise
            actual_hash = digest.hexdigest()
            if written != build["size_bytes"] or actual_hash != build["sha256"]:
                raise RuntimeError(f'Artifact integrity mismatch: {build["id"]}')
            artifact_entries.append({"build_id": build["id"], "path": f'artifacts/{build["id"]}.apk', "size_bytes": written, "sha256": actual_hash})
        manifest = {
            "format": "yagodka-ota-backup-v1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database": {**db_info, "path": "database.dump", "size_bytes": db_size, "sha256": db_hash},
            "build_count": len(snapshot),
            "artifacts": artifact_entries,
            "build_registry": snapshot,
        }
        manifest_path = temp / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
        partial = final_path.with_suffix(".tar.partial")
        with tarfile.open(partial, "w") as archive:
            archive.add(db_path, arcname="database.dump")
            archive.add(manifest_path, arcname="manifest.json")
            for entry in artifact_entries:
                archive.add(temp / entry["path"], arcname=entry["path"])
        os.chmod(partial, 0o600)
        os.replace(partial, final_path)
    return final_path


def verify_backup(path: Path) -> dict:
    path = path.resolve()
    with tarfile.open(path, "r:") as archive:
        members = archive.getmembers()
        names = {m.name for m in members}
        if len(names) != len(members) or any(m.issym() or m.islnk() or m.name.startswith("/") or ".." in Path(m.name).parts for m in members):
            raise RuntimeError("Unsafe or duplicate archive entries")
        if "manifest.json" not in names or "database.dump" not in names:
            raise RuntimeError("Backup is missing required files")
        manifest_stream = archive.extractfile("manifest.json")
        manifest = json.load(manifest_stream)
        if manifest.get("format") != "yagodka-ota-backup-v1":
            raise RuntimeError("Unsupported backup format")
        checks = []
        for entry in [{"path": "database.dump", **manifest["database"]}, *manifest["artifacts"]]:
            stream = archive.extractfile(entry["path"])
            if stream is None:
                raise RuntimeError(f'Missing backup entry: {entry["path"]}')
            digest = hashlib.sha256()
            size = 0
            while chunk := stream.read(CHUNK):
                digest.update(chunk)
                size += len(chunk)
            if size != entry["size_bytes"] or digest.hexdigest() != entry["sha256"]:
                raise RuntimeError(f'Backup checksum mismatch: {entry["path"]}')
            checks.append(entry["path"])
        if len(manifest["artifacts"]) != manifest["build_count"]:
            raise RuntimeError("Artifact count does not match manifest")
        return {"valid": True, "created_at": manifest["created_at"], "build_count": manifest["build_count"], "verified_files": len(checks)}
