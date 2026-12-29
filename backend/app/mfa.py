import os

import pyotp
from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    key = os.getenv("OTA_TOTP_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("OTA_TOTP_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("OTA_TOTP_ENCRYPTION_KEY is invalid") from exc


def encrypt_totp_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_totp_secret(encrypted: str) -> str:
    try:
        return _fernet().decrypt(encrypted.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("Stored MFA secret cannot be decrypted") from exc


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def make_totp_uri(secret: str, username: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="YAGODKA OTA")


def verify_totp(secret: str, code: str) -> bool:
    normalized = "".join(character for character in code if character.isdigit())
    return len(normalized) == 6 and pyotp.TOTP(secret).verify(normalized, valid_window=1)
