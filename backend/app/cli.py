import argparse
import getpass
import uuid

from app.auth import hash_password
from app.database import SessionLocal
from app.models import AdminUser, AuditEvent


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a YAGODKA OTA administrator.")
    parser.add_argument("--username", required=True)
    parser.add_argument("--role", choices=("owner", "admin", "viewer"), default="owner")
    args = parser.parse_args()
    username = args.username.strip().lower()
    if not username or len(username) > 128:
        raise SystemExit("Username must contain 1 to 128 characters.")
    password = getpass.getpass("New administrator password (12+ characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    try:
        password_hash = hash_password(password)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    with SessionLocal() as db:
        if db.query(AdminUser).filter(AdminUser.username == username).first():
            raise SystemExit("Administrator already exists.")
        user_id = str(uuid.uuid4())
        db.add(AdminUser(id=user_id, username=username, password_hash=password_hash, role=args.role))
        db.add(AuditEvent(id=str(uuid.uuid4()), actor="bootstrap-cli", action="admin.created",
                          target_type="admin", target_id=user_id, details=f"username={username}; role={args.role}"))
        db.commit()
    print(f"Created {args.role} account: {username}")


if __name__ == "__main__":
    main()
