"""Start the API only after obtaining the shared restore-maintenance lock for migrations."""
import os
import subprocess

from app.backup import shared_restore_lock


def main() -> None:
    with shared_restore_lock():
        subprocess.run(["alembic", "upgrade", "head"], check=True)
    os.execvp("uvicorn", ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"])


if __name__ == "__main__":
    main()
