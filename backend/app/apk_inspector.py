import hashlib
import re
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path

from androguard.core.apk import APK


@dataclass(frozen=True)
class ApkMetadata:
    package_id: str
    version_name: str
    version_code: int
    certificate_sha256: str


def inspect_apk(path: Path) -> ApkMetadata:
    """Extract APK metadata; this alone does not verify its signature."""
    if not zipfile.is_zipfile(path):
        raise ValueError("Uploaded file is not a valid APK/ZIP archive")
    with zipfile.ZipFile(path) as archive:
        bad_entry = archive.testzip()
        if bad_entry is not None:
            raise ValueError("APK archive contains a corrupted entry")
        names = set(archive.namelist())
        if "AndroidManifest.xml" not in names or not any(name.startswith("classes") and name.endswith(".dex") for name in names):
            raise ValueError("Archive does not contain a valid Android application structure")
    apk = APK(str(path), skip_analysis=True)
    package_id = apk.get_package()
    version_name = apk.get_androidversion_name()
    version_code_raw = apk.get_androidversion_code()
    if not package_id or not version_name or not version_code_raw:
        raise ValueError("APK manifest is missing package or version metadata")
    try:
        version_code = int(version_code_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("APK versionCode is invalid") from exc
    if not apk.is_signed():
        raise ValueError("Unsigned APK files are not accepted")
    fingerprints = {hashlib.sha256(cert.dump()).hexdigest().upper() for cert in apk.get_certificates()}
    if len(fingerprints) != 1:
        raise ValueError("APK must contain exactly one distinct signing certificate")
    return ApkMetadata(package_id, str(version_name), version_code, next(iter(fingerprints)))


def verify_apk_signature(path: Path, apksigner_path: str = "apksigner") -> str:
    """Use Android SDK Build Tools for cryptographic APK signature verification."""
    try:
        result = subprocess.run(
            [apksigner_path, "verify", "--verbose", "--print-certs", str(path)],
            capture_output=True, text=True, timeout=45, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Android apksigner is unavailable or timed out") from exc
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    if result.returncode != 0 or not re.search(r"(?im)^Verifies\\s*$", output):
        raise ValueError("Android APK signature verification failed")
    raw = re.findall(r"(?im)^Signer #\\d+ certificate SHA-256 digest:\\s*([0-9a-f:]+)\\s*$", output)
    digests = {re.sub(r"[^0-9A-F]", "", value.upper()) for value in raw}
    if len(digests) != 1 or len(next(iter(digests), "")) != 64:
        raise ValueError("APK signer certificate output is missing or ambiguous")
    return next(iter(digests))