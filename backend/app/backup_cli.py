"""Create, verify, list, preflight and preview YAGODKA OTA backups."""
import argparse
import os
import tarfile
from pathlib import Path

from app.backup import BACKUP_DIR, create_backup, download_remote_backup, preflight_restore, replicate_backup, restore_backup, shared_restore_lock, verify_backup, verify_restored_system


def main() -> None:
    parser = argparse.ArgumentParser(description="YAGODKA OTA backup manager")
    parser.add_argument("--create", action="store_true", help="create a complete backup")
    parser.add_argument("--verify", metavar="ARCHIVE", help="verify archive contents and SHA-256")
    parser.add_argument("--list", action="store_true", help="list available backup archives")
    parser.add_argument("--replicate", metavar="ARCHIVE", help="verify and copy an archive to the remote S3 vault")
    parser.add_argument("--download-remote", metavar="FILENAME", help="download and verify an archive from the remote S3 vault")
    parser.add_argument("--destination", default="", help="local path for a downloaded remote archive")
    parser.add_argument("--preflight", metavar="ARCHIVE", help="run read-only restore readiness checks")
    parser.add_argument("--verify-system", action="store_true", help="audit restored channels, releases, rollout, audit and admin state")
    parser.add_argument("--restore", metavar="ARCHIVE", help="preview a database restore")
    parser.add_argument("--apply", action="store_true", help="perform the requested destructive restore")
    parser.add_argument("--confirm-restore", action="store_true", help="explicitly confirm database replacement")
    args = parser.parse_args()
    if args.create:
        with shared_restore_lock():
            path = create_backup()
        print(f"Backup created: {path.name} ({path.stat().st_size} bytes)")
    elif args.verify:
        print(verify_backup(Path(args.verify)))
    elif args.replicate:
        with shared_restore_lock():
            result = replicate_backup(Path(args.replicate))
        print(result)
    elif args.list:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        for item in sorted(BACKUP_DIR.glob("yagodka-ota-*.tar")):
            print(f"{item.name}\t{item.stat().st_size} bytes")
    elif args.preflight:
        with shared_restore_lock():
            readiness = preflight_restore(Path(args.preflight))
        print(readiness)
    elif args.verify_system:
        with shared_restore_lock():
            print(verify_restored_system())
    elif args.restore:
        archive_path = Path(args.restore).resolve()
        if args.apply:
            if not args.confirm_restore:
                raise SystemExit("Refusing destructive restore without --confirm-restore")
            if os.getenv("OTA_RESTORE_ACK") != "I_UNDERSTAND_DATABASE_REPLACEMENT":
                raise SystemExit("Set OTA_RESTORE_ACK=I_UNDERSTAND_DATABASE_REPLACEMENT for the restore process")
            print(restore_backup(archive_path))
            return
        with shared_restore_lock():
            result = verify_backup(archive_path)
            readiness = preflight_restore(archive_path)
            with tarfile.open(archive_path, "r:") as archive:
                manifest = __import__("json").load(archive.extractfile("manifest.json"))
        print(f"DRY RUN: archive valid; database engine={manifest['database']['engine']}; APKs={result['build_count']}. No data changed.")
        print(f"Restore readiness: {readiness['status'].upper()}")
        for item in readiness["blockers"]:
            print(f"BLOCKER: {item}")
        for item in readiness["warnings"]:
            print(f"WARNING: {item}")
        print("To apply: use the maintenance-profile restore service with --apply --confirm-restore and the explicit OTA_RESTORE_ACK environment value.")
    elif args.download_remote:
        if not args.destination:
            raise SystemExit("--destination is required with --download-remote")
        with shared_restore_lock():
            result = download_remote_backup(args.download_remote, Path(args.destination))
        print(result)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
