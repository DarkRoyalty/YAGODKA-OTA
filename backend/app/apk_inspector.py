import hashlib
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
    """Parse APK metadata and extract its signing certificate fingerprint.

    This extracts certificate identity; it is not a substitute for Android's
    full APK signature verification. Release approval must compare this value
    with the configured trusted certificate fingerprint.
    """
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

    certificates = apk.get_certificates()
    fingerprints = {
        hashlib.sha256(cert.dump()).hexdigest().upper()
        for cert in certificates
    }
    if len(fingerprints) != 1:
        raise ValueError("APK must contain exactly one distinct signing certificate")

    return ApkMetadata(
        package_id=package_id,
        version_name=str(version_name),
        version_code=version_code,
        certificate_sha256=next(iter(fingerprints)),
    )
