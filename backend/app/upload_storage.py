import os
import tempfile
from pathlib import Path
from typing import BinaryIO


def storage_root() -> Path:
    root = Path(os.getenv("APK_STORAGE_DIR", "./private-apk-storage")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def create_upload_temp() -> tuple[int, Path]:
    root = storage_root()
    fd, name = tempfile.mkstemp(prefix=".upload-", suffix=".part", dir=root)
    return fd, Path(name)


def commit_upload(temp_path: Path, storage_name: str) -> Path:
    destination = storage_root() / storage_name
    os.replace(temp_path, destination)
    return destination


def delete_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
