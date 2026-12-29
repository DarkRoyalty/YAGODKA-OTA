"""Safe, audited migration of immutable APK artifacts between storage providers.

By default this command is a dry run. Use --apply to copy and verify objects,
then atomically update registry pointers. Source objects are deliberately kept.
"""
import argparse
import hashlib
import os
import uuid
from pathlib import Path

from app.database import SessionLocal
from app.models import AuditEvent, Build
from app.upload_storage import (
    _decode_storage_key,
    commit_upload,
    create_upload_temp,
    delete_file,
    open_artifact,
    artifact_info,
)


def _open_stream(storage_key: str):
    provider, source, size = open_artifact(storage_key)
    if provider == "local":
        return provider, source.open("rb"), size
    return provider, source, size


def _target_key(provider: str, build_id: str) -> str:
    name = f"{build_id}.apk"
    if provider == "local":
        return f"local:{name}"
    prefix = os.getenv("OTA_S3_PREFIX", "yagodka-ota/artifacts").strip().strip("/")
    return f"s3:{prefix + '/' if prefix else ''}{name}"


def _verify_artifact(storage_key: str, expected_hash: str, expected_size: int) -> bool:
    present, actual_size = artifact_info(storage_key)
    if not present or actual_size != expected_size:
        return False
    _, stream, _ = _open_stream(storage_key)
    try:
        actual_hash, streamed_size = _digest_stream(stream)
        return streamed_size == expected_size and actual_hash.lower() == expected_hash.lower()
    finally:
        stream.close()


def _digest_stream(source, destination=None) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = source.read(1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
        size += len(chunk)
        if destination is not None:
            destination.write(chunk)
    return digest.hexdigest(), size


def migrate_build(db, build: Build, target_provider: str, apply: bool) -> str:
    source_provider, _ = _decode_storage_key(build.storage_key)
    if source_provider == target_provider:
        return "already-on-target"

    if not apply:
        return "would-migrate"

    temp_fd, temp_path = create_upload_temp()
    target_key = None
    target_created = False
    source = None
    temp_fd_open = True
    try:
        provider, source, _ = _open_stream(build.storage_key)
        if provider != source_provider:
            raise RuntimeError("Source provider changed while preparing migration")
        with os.fdopen(temp_fd, "wb") as temp_file:
            temp_fd_open = False
            source_hash, source_size = _digest_stream(source, temp_file)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        source.close()
        source = None

        if source_size != build.size_bytes or source_hash.lower() != build.sha256.lower():
            raise RuntimeError("Source artifact does not match the registry SHA-256 or size")

        target_key = _target_key(target_provider, build.id)
        already_copied, existing_size = artifact_info(target_key)
        if already_copied:
            if existing_size != build.size_bytes or not _verify_artifact(target_key, build.sha256, build.size_bytes):
                raise RuntimeError("Target key already exists but does not match this registered artifact")
        else:
            target_key = commit_upload(temp_path, f"{build.id}.apk", provider=target_provider)
            target_created = True
            if not _verify_artifact(target_key, build.sha256, build.size_bytes):
                delete_file(target_key)
                target_key = None
                target_created = False
                raise RuntimeError("Copied artifact failed destination SHA-256 or size verification")

        old_key = build.storage_key
        build.storage_key = target_key
        db.add(AuditEvent(
            id=str(uuid.uuid4()),
            actor="storage-migration-cli",
            action="artifact.storage_migrated",
            target_type="build",
            target_id=build.id,
            details=(
                f"from={source_provider}; to={target_provider}; "
                f"sha256={build.sha256}; size_bytes={build.size_bytes}; "
                "source_retained=true"
            ),
        ))
        try:
            db.commit()
        except Exception:
            db.rollback()
            if target_created:
                delete_file(target_key)
                target_key = None
            raise
        return f"migrated:{old_key}->{build.storage_key}"
    finally:
        if source is not None:
            try:
                source.close()
            except Exception:
                pass
        if temp_fd_open:
            try:
                os.close(temp_fd)
            except OSError:
                pass
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migrate registered YAGODKA OTA APK artifacts between local and S3 storage."
    )
    parser.add_argument("--target-provider", required=True, choices=("local", "s3"))
    parser.add_argument("--apply", action="store_true", help="Perform migration; without this flag only print a dry run.")
    parser.add_argument("--build-id", help="Migrate only this registered build ID.")
    parser.add_argument("--variant", help="Migrate only this APK variant.")
    parser.add_argument("--limit", type=int, default=0, help="Maximum number of matching builds; 0 means no limit.")
    args = parser.parse_args()
    if args.limit < 0:
        raise SystemExit("--limit cannot be negative")

    with SessionLocal() as db:
        query = db.query(Build).order_by(Build.created_at.asc(), Build.id.asc())
        if args.build_id:
            query = query.filter(Build.id == args.build_id)
        if args.variant:
            query = query.filter(Build.variant == args.variant)
        if args.limit:
            query = query.limit(args.limit)
        builds = query.all()

        if not builds:
            print("No matching registered artifacts.")
            return

        print(f"Mode: {'APPLY' if args.apply else 'DRY RUN'} | target: {args.target_provider} | artifacts: {len(builds)}")
        migrated = 0
        skipped = 0
        failed = 0
        for build in builds:
            try:
                result = migrate_build(db, build, args.target_provider, args.apply)
                print(f"{build.id}  {build.variant}  {build.version_name} ({build.version_code})  {result}")
                if result.startswith("migrated:"):
                    migrated += 1
                else:
                    skipped += 1
            except Exception as exc:
                db.rollback()
                failed += 1
                print(f"{build.id}  ERROR  {type(exc).__name__}: {exc}")
        print(f"Summary: migrated={migrated}, skipped={skipped}, failed={failed}")
        if failed:
            raise SystemExit(2)
        if not args.apply:
            print("Dry run only. Add --apply to copy, verify and switch registry pointers.")


if __name__ == "__main__":
    main()
