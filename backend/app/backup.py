"""Consistent, streaming backup archive for the OTA registry and immutable Windows artifacts."""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

from sqlalchemy import func, or_, select, text

from app.database import DATABASE_URL, SessionLocal, engine
from app.models import (AdminSession, AdminUser, AuditEvent, Build, ChannelRecord, Publication, RolloutState, RolloutTelemetry)
from app.upload_storage import _decode_storage_key, _s3_client, open_artifact, verify_artifact

BACKUP_DIR = Path(os.getenv("OTA_BACKUP_DIR", "/var/lib/yagodka-ota/backups")).resolve()
CHUNK = 1024 * 1024


RESTORE_ADVISORY_LOCK_KEY = 0x5941474F444B41


def _postgres_conninfo() -> str:
    value = DATABASE_URL
    if value.startswith("postgresql+psycopg://"):
        return value.replace("postgresql+psycopg://", "postgresql://", 1)
    if value.startswith("postgres://"):
        return value.replace("postgres://", "postgresql://", 1)
    if not value.startswith("postgresql://"):
        raise RuntimeError("Restore maintenance locking requires PostgreSQL")
    return value


def acquire_shared_restore_lock(timeout_ms: int | None = None):
    """Hold a transaction-scoped shared lock while API traffic or backup work runs."""
    import psycopg
    connection = psycopg.connect(_postgres_conninfo(), connect_timeout=15)
    try:
        if timeout_ms is not None:
            connection.execute("SELECT set_config('statement_timeout', %s, true)", (f"{max(1, timeout_ms)}ms",))
        connection.execute("SELECT pg_advisory_xact_lock_shared(%s)", (RESTORE_ADVISORY_LOCK_KEY,))
        if timeout_ms is not None:
            connection.execute("SELECT set_config('statement_timeout', '0', true)")
        return connection
    except Exception:
        connection.close()
        raise


@contextmanager
def shared_restore_lock():
    if not DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://", "postgres://")):
        yield
        return
    connection = acquire_shared_restore_lock()
    try:
        yield
    finally:
        connection.close()


@contextmanager
def exclusive_restore_lock():
    """Serialize a restore against API writes and scheduled backup snapshots."""
    import psycopg
    connection = psycopg.connect(_postgres_conninfo(), connect_timeout=15, autocommit=True)
    acquired = False
    try:
        connection.execute("SET statement_timeout = '5min'")
        connection.execute("SELECT pg_advisory_lock(%s)", (RESTORE_ADVISORY_LOCK_KEY,))
        acquired = True
        connection.execute("SET statement_timeout = 0")
        yield
    finally:
        if acquired:
            try:
                connection.execute("SELECT pg_advisory_unlock(%s)", (RESTORE_ADVISORY_LOCK_KEY,))
            except Exception:
                pass
        connection.close()


def _sha_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _database_dump(destination: Path, snapshot_id: str | None = None) -> dict:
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
            *(["--snapshot", snapshot_id] if snapshot_id else []),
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
        artifact_entries = []
        snapshot = []
        if DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://", "postgres://")):
            # Export one MVCC snapshot and use it for both pg_dump and the registry read.
            # The transaction remains open until pg_dump has finished importing the snapshot.
            from sqlalchemy import text
            with SessionLocal() as session:
                connection = session.connection()
                connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                snapshot_id = connection.execute(text("SELECT pg_export_snapshot()")).scalar_one()
                db_info = _database_dump(db_path, snapshot_id=snapshot_id)
                builds = session.scalars(select(Build).order_by(Build.created_at, Build.id)).all()
                snapshot = [
                    {
                        "id": b.id, "version_name": b.version_name, "version_code": b.version_code,
                        "variant": b.variant, "package_id": b.package_id, "file_name": b.file_name,
                        "storage_key": b.storage_key, "size_bytes": b.size_bytes, "sha256": b.sha256,
                        "signing_certificate_sha256": b.signing_certificate_sha256,
                        "artifact_kind": b.artifact_kind, "publisher_thumbprint": b.publisher_thumbprint,
                        "created_at": b.created_at.isoformat(),
                    } for b in builds
                ]
        else:
            db_info = _database_dump(db_path)
            with SessionLocal() as session:
                builds = session.scalars(select(Build).order_by(Build.created_at, Build.id)).all()
                snapshot = [
                    {
                        "id": b.id, "version_name": b.version_name, "version_code": b.version_code,
                        "variant": b.variant, "package_id": b.package_id, "file_name": b.file_name,
                        "storage_key": b.storage_key, "size_bytes": b.size_bytes, "sha256": b.sha256,
                        "signing_certificate_sha256": b.signing_certificate_sha256,
                        "artifact_kind": b.artifact_kind, "publisher_thumbprint": b.publisher_thumbprint,
                        "created_at": b.created_at.isoformat(),
                    } for b in builds
                ]
        db_hash, db_size = _sha_file(db_path)
        artifacts_dir = temp / "artifacts"
        artifacts_dir.mkdir()
        for build in snapshot:
            provider, source, source_size = open_artifact(build["storage_key"])
            artifact_extension = "exe" if build.get("artifact_kind") == "windows-exe" else "apk"
            target = artifacts_dir / f'{build["id"]}.{artifact_extension}'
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
            artifact_entries.append({"build_id": build["id"], "path": f'artifacts/{build["id"]}.{artifact_extension}', "size_bytes": written, "sha256": actual_hash})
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


def _validated_manifest(archive: tarfile.TarFile) -> tuple[dict, dict[str, tarfile.TarInfo]]:
    members = archive.getmembers()
    by_name = {}
    for member in members:
        name = member.name
        if name in by_name or member.issym() or member.islnk() or not member.isfile() or name.startswith("/") or "\\" in name or ".." in Path(name).parts:
            raise RuntimeError("Unsafe, non-regular or duplicate archive entry")
        by_name[name] = member
    manifest_member = by_name.get("manifest.json")
    if manifest_member is None or manifest_member.size > 32 * 1024 * 1024:
        raise RuntimeError("Backup manifest is missing or too large")
    stream = archive.extractfile(manifest_member)
    if stream is None:
        raise RuntimeError("Cannot read backup manifest")
    manifest = json.load(stream)
    if not isinstance(manifest, dict) or manifest.get("format") != "yagodka-ota-backup-v1":
        raise RuntimeError("Unsupported backup format")
    database = manifest.get("database")
    artifacts = manifest.get("artifacts")
    registry = manifest.get("build_registry")
    if not isinstance(database, dict) or not isinstance(artifacts, list) or not isinstance(registry, list):
        raise RuntimeError("Backup manifest structure is invalid")
    if database.get("path") != "database.dump" or database.get("engine") not in {"postgresql", "sqlite"}:
        raise RuntimeError("Backup database descriptor is invalid")
    if not isinstance(manifest.get("build_count"), int) or manifest["build_count"] != len(registry) or len(artifacts) != len(registry):
        raise RuntimeError("Backup registry and artifact counts do not match")
    registry_by_id = {}
    for item in registry:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item["id"] in registry_by_id:
            raise RuntimeError("Backup registry contains an invalid or duplicate build ID")
        artifact_kind = item.get("artifact_kind", "android-apk")
        if artifact_kind not in {"android-apk", "windows-exe"}:
            raise RuntimeError("Backup registry contains an unsupported artifact type")
        if artifact_kind == "windows-exe":
            thumbprint = item.get("publisher_thumbprint")
            if not isinstance(thumbprint, str) or len(thumbprint) != 40 or any(ch not in "0123456789abcdefABCDEF" for ch in thumbprint):
                raise RuntimeError("Windows EXE registry publisher thumbprint is invalid")
        registry_by_id[item["id"]] = item
    expected = {"manifest.json", "database.dump"}
    seen_ids = set()
    for entry in artifacts:
        if not isinstance(entry, dict):
            raise RuntimeError("Backup artifact descriptor is invalid")
        build_id = entry.get("build_id")
        item = registry_by_id.get(build_id)
        artifact_extension = "exe" if isinstance(item, dict) and item.get("artifact_kind") == "windows-exe" else "apk"
        expected_path = f"artifacts/{build_id}.{artifact_extension}" if isinstance(build_id, str) else ""
        if item is None or build_id in seen_ids or entry.get("path") != expected_path:
            raise RuntimeError("Backup artifact does not match registry")
        if entry.get("sha256") != item.get("sha256") or entry.get("size_bytes") != item.get("size_bytes"):
            raise RuntimeError("Backup artifact metadata differs from registry")
        if not isinstance(entry.get("size_bytes"), int) or entry["size_bytes"] < 0 or not isinstance(entry.get("sha256"), str) or len(entry["sha256"]) != 64:
            raise RuntimeError("Backup artifact checksum descriptor is invalid")
        seen_ids.add(build_id)
        expected.add(expected_path)
    if seen_ids != set(registry_by_id) or set(by_name) != expected:
        raise RuntimeError("Backup archive entries do not exactly match its manifest")
    for descriptor in [database, *artifacts]:
        if not isinstance(descriptor.get("size_bytes"), int) or descriptor["size_bytes"] < 0 or not isinstance(descriptor.get("sha256"), str) or len(descriptor["sha256"]) != 64:
            raise RuntimeError("Backup file checksum descriptor is invalid")
        member = by_name.get(descriptor["path"])
        if member is None or member.size != descriptor["size_bytes"]:
            raise RuntimeError("Backup file size differs from its manifest")
    return manifest, by_name


def verify_backup(path: Path) -> dict:
    path = path.resolve()
    with tarfile.open(path, "r:") as archive:
        manifest, members = _validated_manifest(archive)
        checks = []
        for entry in [{"path": "database.dump", **manifest["database"]}, *manifest["artifacts"]]:
            stream = archive.extractfile(members[entry["path"]])
            if stream is None:
                raise RuntimeError(f'Missing backup entry: {entry["path"]}')
            digest = hashlib.sha256()
            size = 0
            with stream:
                while chunk := stream.read(CHUNK):
                    digest.update(chunk)
                    size += len(chunk)
            if size != entry["size_bytes"] or digest.hexdigest() != entry["sha256"]:
                raise RuntimeError(f'Backup checksum mismatch: {entry["path"]}')
            checks.append(entry["path"])
        return {"valid": True, "created_at": manifest["created_at"], "build_count": manifest["build_count"], "verified_files": len(checks)}



def preflight_restore(path: Path) -> dict:
    """Read-only restore readiness report; never writes to the target database or artifact store."""
    path = path.resolve()
    archive_report = verify_backup(path)
    with tarfile.open(path, "r:") as archive:
        manifest, members = _validated_manifest(archive)
        database = manifest["database"]
        blockers: list[str] = []
        warnings: list[str] = []
        if database.get("engine") != "postgresql" or database.get("format") != "pg_dump-custom":
            blockers.append("The archive database format is not supported by automated restore.")
        parsed_target = urlparse(DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1))
        if not parsed_target.scheme.startswith("postgres"):
            blockers.append("The configured target database is not PostgreSQL.")

        tool_version = None
        dump_version = None
        target_version = None
        tool_path = os.getenv("OTA_PG_RESTORE_PATH", "pg_restore")
        if database.get("engine") == "postgresql" and database.get("format") == "pg_dump-custom":
            try:
                version_result = subprocess.run(
                    [tool_path, "--version"], check=True, capture_output=True, text=True, timeout=15,
                )
                tool_version = version_result.stdout.strip()[:160]
                version_match = re.search(r"\b(\d+)\.(\d+)", tool_version)
                tool_major = int(version_match.group(1)) if version_match else None
                with tempfile.TemporaryDirectory(prefix="ota-restore-preflight-") as temp_name:
                    dump_path = Path(temp_name) / "database.dump"
                    source = archive.extractfile(members["database.dump"])
                    if source is None:
                        raise RuntimeError("Database dump entry is unavailable")
                    with dump_path.open("xb") as output:
                        shutil.copyfileobj(source, output, CHUNK)
                    listing = subprocess.run(
                        [tool_path, "--list", str(dump_path)],
                        check=True, capture_output=True, text=True, timeout=60,
                    )
                    header = listing.stdout + "\n" + listing.stderr
                    dump_match = re.search(r"Dumped from database version:? (\d+)\.(\d+)", header) or re.search(r"Dumped by pg_dump version:? (\d+)\.(\d+)", header)
                    if dump_match:
                        dump_version = f"{dump_match.group(1)}.{dump_match.group(2)}"
                        dump_major = int(dump_match.group(1))
                    else:
                        dump_major = None
                    if tool_major is not None and dump_major is not None and tool_major < dump_major:
                        blockers.append("The installed pg_restore is older than the archive's pg_dump version.")
            except FileNotFoundError:
                blockers.append("pg_restore is not installed or its configured path is unavailable.")
            except subprocess.TimeoutExpired:
                blockers.append("pg_restore preflight exceeded its time limit.")
            except subprocess.CalledProcessError:
                blockers.append("pg_restore could not read the database dump.")
            except Exception:
                blockers.append("The database dump could not be inspected safely.")

        target_database_status = "unavailable"
        if parsed_target.scheme.startswith("postgres"):
            try:
                with engine.connect() as connection:
                    target_version = str(connection.execute(text("SHOW server_version")).scalar_one())
                    target_database_status = "reachable"
                target_match = re.match(r"\s*(\d+)", target_version)
                dump_match = re.match(r"(\d+)", dump_version or "")
                if target_match and dump_match and int(target_match.group(1)) < int(dump_match.group(1)):
                    blockers.append("The target PostgreSQL server is older than the database dump.")
            except Exception:
                blockers.append("The configured target PostgreSQL database is not reachable.")
        else:
            blockers.append("The configured target database engine does not match PostgreSQL restore support.")

        artifact_counts = {"present_verified": 0, "missing_will_be_restored": 0}
        storage_providers: set[str] = set()
        s3_client = None
        s3_bucket = None
        local_storage_checked = False
        for item in manifest["build_registry"]:
            try:
                provider, key = _decode_storage_key(item["storage_key"])
                storage_providers.add(provider)
                if provider == "local":
                    root = Path(os.getenv("OTA_ARTIFACT_STORAGE_DIR", os.getenv("APK_STORAGE_DIR", "./private-artifact-storage"))).resolve()
                    if not local_storage_checked:
                        ancestor = root
                        while not ancestor.exists() and ancestor.parent != ancestor:
                            ancestor = ancestor.parent
                        if not ancestor.is_dir() or not os.access(ancestor, os.W_OK):
                            blockers.append("The local artifact storage location is not writable.")
                        local_storage_checked = True
                    raw_target = root / key
                    if raw_target.is_symlink():
                        blockers.append("An existing local artifact path is a symbolic link.")
                        continue
                    target = raw_target.resolve()
                    target.relative_to(root)
                    if not target.exists():
                        artifact_counts["missing_will_be_restored"] += 1
                        continue
                    if not target.is_file():
                        blockers.append("An existing local artifact path is not a regular file.")
                        continue
                    digest, size = _sha_file(target)
                else:
                    if s3_client is None:
                        s3_client, s3_bucket = _s3_client()
                        s3_client.head_bucket(Bucket=s3_bucket)
                    try:
                        head = s3_client.head_object(Bucket=s3_bucket, Key=key)
                    except Exception as exc:
                        code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
                        if code in {"404", "NoSuchKey", "NotFound"}:
                            artifact_counts["missing_will_be_restored"] += 1
                            continue
                        raise
                    if int(head.get("ContentLength", -1)) != int(item["size_bytes"]):
                        blockers.append("An existing remote artifact has a conflicting size.")
                        continue
                    existing = s3_client.get_object(Bucket=s3_bucket, Key=key)
                    digest_builder = hashlib.sha256()
                    size = 0
                    try:
                        while chunk := existing["Body"].read(CHUNK):
                            digest_builder.update(chunk)
                            size += len(chunk)
                    finally:
                        existing["Body"].close()
                    digest = digest_builder.hexdigest()
                if size != int(item["size_bytes"]) or digest != item["sha256"]:
                    blockers.append("An existing artifact conflicts with the archive registry checksum.")
                else:
                    artifact_counts["present_verified"] += 1
            except Exception:
                blockers.append("Artifact storage could not be inspected or is unavailable.")
                break

        if artifact_counts["missing_will_be_restored"]:
            warnings.append("Some immutable release artifacts are missing and would need to be restored before database replacement.")
            if "s3" in storage_providers:
                warnings.append("S3 read access was inspected, but write permission cannot be confirmed without modifying the remote bucket.")
        if target_database_status != "reachable":
            blockers.append("Target database readiness could not be confirmed.")
        status = "blocked" if blockers else "warning" if warnings else "ready"
        return {
            "status": status,
            "read_only": True,
            "archive": {
                "created_at": archive_report["created_at"],
                "format": manifest["format"],
                "database_engine": database["engine"],
                "database_format": database["format"],
                "build_count": archive_report["build_count"],
                "verified_files": archive_report["verified_files"],
            },
            "compatibility": {
                "pg_restore": tool_version or "unavailable",
                "dump_server_version": dump_version or "not detected",
                "target_server_version": target_version or "unavailable",
                "target_database": target_database_status,
            },
            "artifact_storage": {
                "providers": sorted(storage_providers),
                **artifact_counts,
            },
            "blockers": sorted(set(blockers)),
            "warnings": sorted(set(warnings)),
            "performed_changes": False,
        }

def _backup_s3_client():
    import boto3
    from botocore.config import Config
    bucket = os.getenv("OTA_BACKUP_S3_BUCKET", "").strip()
    if not bucket:
        raise RuntimeError("OTA_BACKUP_S3_BUCKET is not configured")
    client = boto3.client(
        "s3",
        endpoint_url=os.getenv("OTA_BACKUP_S3_ENDPOINT_URL", "").strip() or None,
        region_name=os.getenv("OTA_BACKUP_S3_REGION", "us-east-1").strip(),
        aws_access_key_id=os.getenv("OTA_BACKUP_S3_ACCESS_KEY_ID", "").strip() or None,
        aws_secret_access_key=os.getenv("OTA_BACKUP_S3_SECRET_ACCESS_KEY", "").strip() or None,
        config=Config(retries={"max_attempts": 5, "mode": "standard"}, s3={"addressing_style": "path"} if os.getenv("OTA_BACKUP_S3_FORCE_PATH_STYLE", "false").lower() in {"1", "true", "yes"} else None),
    )
    return client, bucket


def replicate_backup(path: Path) -> dict:
    """Copy a locally verified archive to a separate private S3 backup vault."""
    path = path.resolve()
    local_report = verify_backup(path)
    client, bucket = _backup_s3_client()
    prefix = os.getenv("OTA_BACKUP_S3_PREFIX", "yagodka-ota/disaster-recovery").strip().strip("/")
    key = f"{prefix}/{path.name}" if prefix else path.name
    digest, size = _sha_file(path)
    try:
        client.head_object(Bucket=bucket, Key=key)
    except Exception as exc:
        response = getattr(exc, "response", {})
        code = str(response.get("Error", {}).get("Code", "")) if isinstance(response, dict) else ""
        if code not in {"404", "NoSuchKey", "NotFound"}:
            raise
    else:
        existing = client.head_object(Bucket=bucket, Key=key)
        if int(existing.get("ContentLength", -1)) != size or existing.get("Metadata", {}).get("sha256") != digest:
            raise RuntimeError("Remote backup key exists with different content")
        return {"replicated": True, "key": key, "size_bytes": size, "sha256": digest, "already_present": True}
    client.upload_file(
        str(path), bucket, key,
        ExtraArgs={"ContentType": "application/x-tar", "Metadata": {"sha256": digest, "verified": "true"}},
    )
    remote = client.head_object(Bucket=bucket, Key=key)
    if int(remote.get("ContentLength", -1)) != size or remote.get("Metadata", {}).get("sha256") != digest:
        raise RuntimeError("Remote backup verification failed")
    return {"replicated": True, "key": key, "size_bytes": size, "sha256": digest, "already_present": False, "local_verified_files": local_report["verified_files"]}


def backup_status() -> dict:
    """Return sanitized local integrity, scheduler freshness and remote replication status."""
    archives = []
    directory_error = False
    try:
        if BACKUP_DIR.is_dir():
            archives = sorted(
                (
                    item for item in BACKUP_DIR.glob("yagodka-ota-*.tar")
                    if item.is_file() and not item.is_symlink()
                ),
                key=lambda item: item.stat(follow_symlinks=False).st_mtime,
                reverse=True,
            )
    except OSError:
        directory_error = True

    latest = None
    local_integrity = {"status": "unavailable" if directory_error else "no_archives", "verified": False}
    latest_hash = None
    latest_size = None
    if archives:
        item = archives[0]
        try:
            stat = item.stat(follow_symlinks=False)
            latest = {
                "file_name": item.name,
                "size_bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            }
            latest_hash, latest_size = _sha_file(item)
            report = verify_backup(item)
            local_integrity = {
                "status": "verified",
                "verified": True,
                "verified_at": datetime.now(timezone.utc).isoformat(),
                "verified_files": report["verified_files"],
                "build_count": report["build_count"],
            }
        except Exception:
            local_integrity = {"status": "invalid", "verified": False}

    remote = {
        "configured": bool(os.getenv("OTA_BACKUP_S3_BUCKET", "").strip()),
        "connected": False,
        "latest_present": None,
        "replication_status": "not_configured",
    }
    if remote["configured"]:
        remote["replication_status"] = "unavailable"
        try:
            client, bucket = _backup_s3_client()
            client.head_bucket(Bucket=bucket)
            remote["connected"] = True
            if latest:
                prefix = os.getenv("OTA_BACKUP_S3_PREFIX", "yagodka-ota/disaster-recovery").strip().strip("/")
                key = f"{prefix}/{latest['file_name']}" if prefix else latest["file_name"]
                try:
                    head = client.head_object(Bucket=bucket, Key=key)
                    matches = (
                        latest_hash is not None
                        and int(head.get("ContentLength", -1)) == latest_size
                        and head.get("Metadata", {}).get("sha256") == latest_hash
                    )
                    remote["latest_present"] = bool(matches)
                    remote["replication_status"] = "metadata_verified" if matches else "mismatch"
                except Exception as exc:
                    response = getattr(exc, "response", {})
                    code = str(response.get("Error", {}).get("Code", "")) if isinstance(response, dict) else ""
                    if code in {"404", "NoSuchKey", "NotFound"}:
                        remote["latest_present"] = False
                        remote["replication_status"] = "missing"
                    else:
                        remote["replication_status"] = "unavailable"
            else:
                remote["replication_status"] = "no_local_archive"
        except Exception:
            remote["connected"] = False
            remote["replication_status"] = "unavailable"

    scheduler = {}
    state_path_error = False
    status_path = BACKUP_DIR / "scheduler-status.json"
    try:
        if status_path.is_file() and not status_path.is_symlink():
            scheduler = json.loads(status_path.read_text(encoding="utf-8"))
            if not isinstance(scheduler, dict):
                scheduler = {}
                state_path_error = True
    except (OSError, ValueError):
        scheduler = {}
        state_path_error = True

    try:
        interval = max(3600, int(os.getenv("OTA_BACKUP_INTERVAL_SECONDS", "86400")))
        grace = max(0, int(os.getenv("OTA_BACKUP_OVERDUE_GRACE_SECONDS", "7200")))
    except ValueError:
        interval, grace = 86400, 7200

    last_success = scheduler.get("last_success_at")
    age_seconds = None
    overdue = True
    if last_success:
        try:
            last_success_time = datetime.fromisoformat(last_success)
            if last_success_time.tzinfo is None:
                last_success_time = last_success_time.replace(tzinfo=timezone.utc)
            age_seconds = max(0, (datetime.now(timezone.utc) - last_success_time.astimezone(timezone.utc)).total_seconds())
            overdue = age_seconds > interval + grace
        except (TypeError, ValueError):
            overdue = True

    consecutive_failures = scheduler.get("consecutive_failures", 0)
    try:
        consecutive_failures = max(0, int(consecutive_failures or 0))
    except (TypeError, ValueError):
        consecutive_failures = 0

    if directory_error:
        local_status = "unavailable"
    elif not archives:
        local_status = "missing"
    elif local_integrity["status"] != "verified":
        local_status = "integrity_error"
    elif overdue or consecutive_failures:
        local_status = "stale"
    else:
        local_status = "healthy"

    def _retention_count(name: str, default: int) -> int:
        try:
            return max(0, int(os.getenv(name, str(default))))
        except ValueError:
            return default

    return {
        "overall_status": (
            "unavailable" if directory_error or remote["replication_status"] == "unavailable"
            else "degraded" if local_status != "healthy" or remote["replication_status"] in {"missing", "mismatch", "no_local_archive"}
            else "healthy"
        ),
        "local": {
            "configured": not directory_error,
            "archive_count": len(archives),
            "latest": latest,
            "integrity": local_integrity,
            "status": local_status,
        },
        "remote": remote,
        "scheduler": {
            "last_attempt_at": scheduler.get("last_attempt_at"),
            "last_success_at": last_success,
            "last_error_present": bool(scheduler.get("last_error")),
            "consecutive_failures": consecutive_failures,
            "next_attempt_at": scheduler.get("next_attempt_at"),
            "overdue": overdue,
            "age_seconds": int(age_seconds) if age_seconds is not None else None,
            "state_file_error": state_path_error,
            "alert_state": scheduler.get("alert_state", "not_configured"),
            "retention": {
                "mode": "generations",
                "daily": _retention_count("OTA_BACKUP_KEEP_DAILY", 7),
                "weekly": _retention_count("OTA_BACKUP_KEEP_WEEKLY", 4),
                "monthly": _retention_count("OTA_BACKUP_KEEP_MONTHLY", 12),
            },
        },
    }


def download_remote_backup(file_name: str, destination: Path) -> Path:
    if Path(file_name).name != file_name or not file_name.startswith("yagodka-ota-") or not file_name.endswith(".tar"):
        raise ValueError("Invalid remote backup file name")
    client, bucket = _backup_s3_client()
    prefix = os.getenv("OTA_BACKUP_S3_PREFIX", "yagodka-ota/disaster-recovery").strip().strip("/")
    key = f"{prefix}/{file_name}" if prefix else file_name
    head = client.head_object(Bucket=bucket, Key=key)
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    partial = destination.with_suffix(destination.suffix + ".partial")
    digest = hashlib.sha256()
    size = 0
    response = client.get_object(Bucket=bucket, Key=key)
    try:
        with partial.open("xb") as output:
            while chunk := response["Body"].read(CHUNK):
                output.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        expected_hash = str(head.get("Metadata", {}).get("sha256", ""))
        if size != int(head.get("ContentLength", -1)) or not expected_hash or digest.hexdigest() != expected_hash:
            raise RuntimeError("Downloaded remote backup failed size or SHA-256 verification")
        verify_backup(partial)
        os.chmod(partial, 0o600)
        os.replace(partial, destination)
        return destination
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    finally:
        response["Body"].close()



def verify_restored_system() -> dict:
    """Read-only consistency audit for release operations and administrative access."""
    from app.mfa import decrypt_totp_secret

    blockers: list[str] = []
    warnings: list[str] = []
    checks: dict[str, dict] = {}
    now = datetime.now(timezone.utc)

    with SessionLocal() as session:
        builds = {item.id: item for item in session.scalars(select(Build)).all()}
        channels = {item.id: item for item in session.scalars(select(ChannelRecord)).all()}
        publications = session.scalars(select(Publication)).all()
        rollouts = session.scalars(select(RolloutState)).all()
        users = session.scalars(select(AdminUser)).all()

        required_channels = {
            "stable-windows-x64": ("stable", "windows-x64"),
            "beta-windows-x64": ("beta", "windows-x64"),
        }
        missing_channels = sorted(set(required_channels) - set(channels))
        invalid_channels = [
            channel_id for channel_id, (track, variant) in required_channels.items()
            if channel_id in channels and (
                channels[channel_id].track != track or channels[channel_id].variant != variant
            )
        ]
        if missing_channels:
            blockers.append("One or more required release channels are missing.")
        if invalid_channels:
            blockers.append("One or more required release channels have an unexpected track or variant.")
        windows_channels = {key: value for key, value in channels.items() if value.variant == "windows-x64"}
        channel_pointer_errors = [
            item.id for item in windows_channels.values()
            if item.current_build_id is not None and (
                item.current_build_id not in builds or builds[item.current_build_id].variant != item.variant
                or builds[item.current_build_id].artifact_kind != "windows-exe"
            )
        ]
        if channel_pointer_errors:
            blockers.append("One or more channel publication pointers reference a missing or wrong-variant build.")
        checks["channels"] = {
            "count": len(windows_channels), "required": len(required_channels),
            "missing_required": len(missing_channels), "invalid_definitions": len(invalid_channels),
            "invalid_current_build_pointers": len(channel_pointer_errors),
        }

        artifact_missing = 0
        artifact_size_mismatches = 0
        artifact_hash_mismatches = 0
        artifact_signature_errors = 0
        artifact_metadata_errors = 0
        artifact_verified = 0
        windows_builds = {key: value for key, value in builds.items() if value.artifact_kind == "windows-exe"}
        legacy_artifact_count = len(builds) - len(windows_builds)
        for build in windows_builds.values():
            artifact = verify_artifact(build.storage_key, build.sha256, build.size_bytes, build.publisher_thumbprint, build.package_id, build.version_name, build.version_code)
            if not artifact["available"]:
                artifact_missing += 1
            else:
                if not artifact["size_matches"]:
                    artifact_size_mismatches += 1
                if not artifact["sha256_matches"]:
                    artifact_hash_mismatches += 1
                if artifact["authenticode_valid"] is not True or artifact["publisher_matches"] is not True:
                    artifact_signature_errors += 1
                if artifact["product_matches"] is not True or artifact["version_matches"] is not True:
                    artifact_metadata_errors += 1
                if (artifact["size_matches"] and artifact["sha256_matches"]
                        and artifact["authenticode_valid"] is True and artifact["publisher_matches"] is True
                        and artifact["product_matches"] is True and artifact["version_matches"] is True):
                    artifact_verified += 1
        if artifact_missing:
            blockers.append("One or more registered Windows EXE artifacts are unavailable in storage.")
        if artifact_size_mismatches:
            blockers.append("One or more stored Windows EXE artifacts have an unexpected size.")
        if artifact_hash_mismatches:
            blockers.append("One or more stored Windows EXE artifacts do not match their registered SHA-256.")
        if artifact_signature_errors:
            blockers.append("One or more stored Windows EXE artifacts fail Authenticode or pinned-publisher verification.")
        if artifact_metadata_errors:
            blockers.append("One or more stored Windows EXE version resources do not match their registry metadata.")
        checks["artifact_storage"] = {
            "registered": len(windows_builds),
            "verified": artifact_verified,
            "legacy_artifacts_ignored": legacy_artifact_count,
            "missing_or_unavailable": artifact_missing,
            "size_mismatches": artifact_size_mismatches,
            "sha256_mismatches": artifact_hash_mismatches,
            "authenticode_or_publisher_errors": artifact_signature_errors,
            "product_or_version_metadata_errors": artifact_metadata_errors,
        }

        windows_publications = [item for item in publications if channels.get(item.channel_id) and channels[item.channel_id].variant == "windows-x64"]
        publication_errors = 0
        for item in windows_publications:
            channel = channels.get(item.channel_id)
            if channel is None or channel.variant != "windows-x64":
                continue
            build = builds.get(item.build_id)
            previous_exists = item.previous_build_id is None or item.previous_build_id in builds
            if channel is None or build is None or not previous_exists:
                publication_errors += 1
            elif build.variant != channel.variant or build.artifact_kind != "windows-exe":
                publication_errors += 1
        if publication_errors:
            blockers.append("Publication history contains missing or cross-variant references.")
        checks["publication_history"] = {
            "count": len(windows_publications), "invalid_references": publication_errors,
        }

        windows_rollouts = [item for item in rollouts if channels.get(item.channel_id) and channels[item.channel_id].variant == "windows-x64"]
        rollout_errors = 0
        rollout_current_mismatches = 0
        valid_stages = {"internal": 0, "5": 5, "25": 25, "50": 50, "100": 100}
        for item in windows_rollouts:
            channel = channels.get(item.channel_id)
            build = builds.get(item.build_id)
            if (channel is None or build is None or channel.variant != build.variant
                    or build.artifact_kind != "windows-exe"
                    or item.stage not in valid_stages or item.percent != valid_stages.get(item.stage)
                    or item.status not in {"active", "paused", "completed", "rolled_back"}):
                rollout_errors += 1
            elif item.status != "rolled_back" and channel.current_build_id != item.build_id:
                rollout_current_mismatches += 1
        if rollout_errors:
            blockers.append("Rollout state contains invalid or dangling channel/build references.")
        if rollout_current_mismatches:
            warnings.append("Some non-rolled-back rollout states do not match the channel's current publication.")
        checks["rollouts"] = {
            "count": len(windows_rollouts), "invalid_references_or_state": rollout_errors,
            "publication_mismatches": rollout_current_mismatches,
        }

        telemetry_count = session.scalar(
            select(func.count()).select_from(RolloutTelemetry)
            .join(ChannelRecord, RolloutTelemetry.channel_id == ChannelRecord.id)
            .where(ChannelRecord.variant == "windows-x64")
        ) or 0
        telemetry_errors = session.scalar(
            select(func.count()).select_from(RolloutTelemetry)
            .join(ChannelRecord, RolloutTelemetry.channel_id == ChannelRecord.id)
            .outerjoin(Build, RolloutTelemetry.artifact_id == Build.id)
            .where(ChannelRecord.variant == "windows-x64", or_(
                Build.id.is_(None), ChannelRecord.variant != Build.variant,
                Build.artifact_kind != "windows-exe",
                RolloutTelemetry.event.notin_(("downloaded", "installed", "failed")),
            ))
        ) or 0
        if telemetry_errors:
            warnings.append("Rollout telemetry contains invalid or dangling references.")
        checks["rollout_telemetry"] = {"count": telemetry_count, "invalid_references_or_events": telemetry_errors}

        enabled_owners = sum(1 for item in users if item.role == "owner" and not item.disabled)
        invalid_users = sum(1 for item in users if item.role not in {"owner", "admin", "viewer"} or not item.password_hash)
        if enabled_owners == 0:
            blockers.append("No enabled owner account is present after restoration.")
        if invalid_users:
            blockers.append("One or more administrator accounts have invalid role or credential metadata.")
        mfa_enabled = [item for item in users if item.totp_secret_encrypted]
        mfa_pending = sum(1 for item in users if item.totp_pending_secret_encrypted)
        mfa_unreadable = 0
        for item in mfa_enabled:
            try:
                decrypt_totp_secret(item.totp_secret_encrypted)
            except Exception:
                mfa_unreadable += 1
        if mfa_unreadable:
            blockers.append("One or more enabled MFA secrets cannot be decrypted with the configured server key.")
        elif mfa_enabled and not os.getenv("OTA_TOTP_ENCRYPTION_KEY", "").strip():
            blockers.append("MFA is enabled but the server encryption key is not configured.")
        if mfa_pending:
            warnings.append("Some administrator accounts have unfinished MFA enrollment.")
        checks["administrators"] = {
            "count": len(users), "enabled_owners": enabled_owners, "disabled": sum(1 for item in users if item.disabled),
            "invalid_accounts": invalid_users, "mfa_enabled": len(mfa_enabled),
            "mfa_pending": mfa_pending, "mfa_secrets_unreadable": mfa_unreadable,
        }

        active_session_filter = (AdminSession.revoked_at.is_(None), AdminSession.expires_at > now)
        session_count = session.scalar(select(func.count()).select_from(AdminSession)) or 0
        active_sessions = session.scalar(
            select(func.count()).select_from(AdminSession).where(*active_session_filter)
        ) or 0
        invalid_sessions = session.scalar(
            select(func.count()).select_from(AdminSession)
            .outerjoin(AdminUser, AdminSession.admin_user_id == AdminUser.id)
            .where(*active_session_filter, AdminUser.id.is_(None))
        ) or 0
        sessions_for_disabled_users = session.scalar(
            select(func.count()).select_from(AdminSession)
            .join(AdminUser, AdminSession.admin_user_id == AdminUser.id)
            .where(*active_session_filter, AdminUser.disabled.is_(True))
        ) or 0
        if invalid_sessions:
            blockers.append("Active administrator sessions reference missing accounts.")
        if sessions_for_disabled_users:
            warnings.append("Active sessions exist for disabled administrator accounts; review session revocation.")
        checks["sessions"] = {
            "count": session_count, "active": active_sessions,
            "invalid_active_references": invalid_sessions,
            "active_for_disabled_users": sessions_for_disabled_users,
        }

        audit_count = session.scalar(select(func.count()).select_from(AuditEvent)) or 0
        malformed_audit = session.scalar(
            select(func.count()).select_from(AuditEvent).where(or_(
                AuditEvent.actor == "", AuditEvent.action == "",
                AuditEvent.target_type == "", AuditEvent.target_id == "",
            ))
        ) or 0
        latest_audit = session.scalar(select(func.max(AuditEvent.created_at)))
        if malformed_audit:
            warnings.append("Audit history contains entries with incomplete identifying fields.")
        checks["audit_history"] = {
            "count": audit_count, "incomplete_entries": malformed_audit,
            "latest_event_at": latest_audit.isoformat() if latest_audit else None,
        }

    status = "blocked" if blockers else "warning" if warnings else "healthy"
    return {
        "status": status,
        "checked_at": now.isoformat(),
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "read_only": True,
    }


def restore_backup(path: Path) -> dict:
    """Restore immutable release artifacts and PostgreSQL while excluding concurrent API writes."""
    path = path.resolve()
    with exclusive_restore_lock():
        report = verify_backup(path)
        readiness = preflight_restore(path)
        if readiness["status"] == "blocked":
            raise RuntimeError("Restore preflight blocked: " + "; ".join(readiness["blockers"]))
        safety_backup = create_backup()
        with tarfile.open(path, "r:") as archive:
            manifest, members = _validated_manifest(archive)
            if manifest["database"]["engine"] != "postgresql":
                raise RuntimeError("Automated restore currently supports PostgreSQL backups only")
            from app.upload_storage import _decode_storage_key, _s3_client, storage_root
            artifact_map = {entry["build_id"]: entry for entry in manifest["artifacts"]}
            for item in manifest["build_registry"]:
                entry = artifact_map.get(item["id"])
                if entry is None:
                    raise RuntimeError(f'Missing artifact manifest entry for {item["id"]}')
                source = archive.extractfile(members[entry["path"]])
                provider, key = _decode_storage_key(item["storage_key"])
                if source is None:
                    raise RuntimeError(f'Missing artifact bytes for {item["id"]}')
                digest = hashlib.sha256()
                size = 0
                if provider == "local":
                    root = storage_root().resolve()
                    target = (root / key).resolve()
                    target.relative_to(root)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    fd, temp_name = tempfile.mkstemp(prefix=".restore-", suffix=".part", dir=target.parent)
                    try:
                        with os.fdopen(fd, "wb") as output:
                            while chunk := source.read(CHUNK):
                                output.write(chunk)
                                digest.update(chunk)
                                size += len(chunk)
                        if digest.hexdigest() != item["sha256"] or size != item["size_bytes"]:
                            raise RuntimeError(f'Artifact checksum mismatch during restore: {item["id"]}')
                        if target.exists():
                            existing_hash, existing_size = _sha_file(target)
                            if existing_hash != item["sha256"] or existing_size != item["size_bytes"]:
                                raise RuntimeError(f'Existing local artifact conflicts with restore: {item["id"]}')
                        else:
                            os.link(temp_name, target)
                    finally:
                        Path(temp_name).unlink(missing_ok=True)
                        source.close()
                else:
                    client, bucket = _s3_client()
                    try:
                        head = client.head_object(Bucket=bucket, Key=key)
                    except Exception as exc:
                        code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
                        if code not in {"404", "NoSuchKey", "NotFound"}:
                            source.close()
                            raise
                        fd, temp_name = tempfile.mkstemp(prefix="ota-restore-", suffix=".exe" if item.get("artifact_kind") == "windows-exe" else ".apk")
                        try:
                            with os.fdopen(fd, "wb") as output:
                                while chunk := source.read(CHUNK):
                                    output.write(chunk)
                                    digest.update(chunk)
                                    size += len(chunk)
                            if digest.hexdigest() != item["sha256"] or size != item["size_bytes"]:
                                raise RuntimeError(f'Artifact checksum mismatch during restore: {item["id"]}')
                            try:
                                with open(temp_name, "rb") as artifact_stream:
                                    client.put_object(
                                        Bucket=bucket, Key=key, Body=artifact_stream, ContentLength=size,
                                        ContentType="application/vnd.microsoft.portable-executable" if item.get("artifact_kind") == "windows-exe" else "application/vnd.android.package-archive",
                                        Metadata={"sha256": item["sha256"], "immutable": "true"},
                                        IfNoneMatch="*",
                                    )
                            except Exception as upload_error:
                                code = str(getattr(upload_error, "response", {}).get("Error", {}).get("Code", ""))
                                if code not in {"409", "412", "PreconditionFailed", "ConditionalRequestConflict"}:
                                    raise
                                existing = client.get_object(Bucket=bucket, Key=key)
                                existing_digest = hashlib.sha256()
                                existing_size = 0
                                try:
                                    while chunk := existing["Body"].read(CHUNK):
                                        existing_digest.update(chunk)
                                        existing_size += len(chunk)
                                finally:
                                    existing["Body"].close()
                                if existing_size != item["size_bytes"] or existing_digest.hexdigest() != item["sha256"]:
                                    raise RuntimeError(f'Existing S3 artifact conflicts with restore: {item["id"]}')
                        finally:
                            Path(temp_name).unlink(missing_ok=True)
                            source.close()
                    else:
                        source.close()
                        if int(head.get("ContentLength", -1)) != item["size_bytes"]:
                            raise RuntimeError(f'Existing S3 artifact conflicts with restore: {item["id"]}')
                        existing = client.get_object(Bucket=bucket, Key=key)
                        existing_digest = hashlib.sha256()
                        existing_size = 0
                        try:
                            while chunk := existing["Body"].read(CHUNK):
                                existing_digest.update(chunk)
                                existing_size += len(chunk)
                        finally:
                            existing["Body"].close()
                        if existing_size != item["size_bytes"] or existing_digest.hexdigest() != item["sha256"]:
                            raise RuntimeError(f'Existing S3 artifact conflicts with restore: {item["id"]}')
            with tempfile.TemporaryDirectory(prefix="ota-db-restore-") as temp_name:
                dump_path = Path(temp_name) / "database.dump"
                stream = archive.extractfile(members["database.dump"])
                with dump_path.open("xb") as output:
                    shutil.copyfileobj(stream, output, CHUNK)
                parsed = urlparse(DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1))
                env = os.environ.copy()
                if parsed.password:
                    env["PGPASSWORD"] = unquote(parsed.password)
                command = [
                    os.getenv("OTA_PG_RESTORE_PATH", "pg_restore"),
                    "--clean", "--if-exists", "--no-owner", "--no-acl", "--exit-on-error", "--single-transaction",
                    "--host", parsed.hostname or "localhost", "--port", str(parsed.port or 5432),
                    "--username", unquote(parsed.username or ""), "--dbname", (parsed.path or "/").lstrip("/"),
                    str(dump_path),
                ]
                subprocess.run(command, env=env, check=True, stdout=subprocess.DEVNULL)
                # Re-apply the current schema after restoring archives created by older releases.
                subprocess.run(
                    [os.getenv("OTA_ALEMBIC_PATH", "alembic"), "upgrade", "head"],
                    env=env, check=True, stdout=subprocess.DEVNULL,
                )

        with SessionLocal() as session:
            restored_builds = {item.id: item for item in session.scalars(select(Build)).all()}
            expected_builds = {item["id"]: item for item in manifest["build_registry"]}
            if set(restored_builds) != set(expected_builds):
                raise RuntimeError("Restored database build registry does not match the selected archive")
            for build_id, expected in expected_builds.items():
                actual = restored_builds[build_id]
                if (actual.storage_key != expected["storage_key"]
                    or actual.size_bytes != expected["size_bytes"]
                    or actual.sha256 != expected["sha256"]
                    or actual.package_id != expected["package_id"]
                    or actual.version_name != expected["version_name"]
                    or actual.version_code != expected["version_code"]
                    or actual.artifact_kind != expected.get("artifact_kind", "android-apk")
                    or actual.publisher_thumbprint != expected.get("publisher_thumbprint")):
                    raise RuntimeError("Restored database artifact metadata failed post-restore verification")
        system_integrity = verify_restored_system()
    return {
        "restored": True,
        "release_operations_allowed": system_integrity["status"] != "blocked",
        "build_count": report["build_count"],
        "safety_backup": safety_backup.name,
        "system_integrity": system_integrity,
    }
