"""Strict Windows PE/Authenticode inspection for OTA EXE artifacts."""
from __future__ import annotations

import hashlib
import os
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pefile
from cryptography.hazmat.primitives.serialization import pkcs7


@dataclass(frozen=True)
class WindowsExeMetadata:
    product_name: str
    version_name: str
    version_code: int
    architecture: str
    publisher_thumbprint: str
    publisher_certificate_sha256: str


def _run(command: list[str], timeout: int = 45) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Windows Authenticode verification tools are unavailable or timed out") from exc


def _authenticode_signer(path: Path) -> tuple[str, str]:
    pe = pefile.PE(str(path), fast_load=True)
    try:
        directory = pe.OPTIONAL_HEADER.DATA_DIRECTORY[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]]
        offset, size = int(directory.VirtualAddress), int(directory.Size)
    finally:
        pe.close()
    if offset <= 0 or size < 8 or offset + size > path.stat().st_size:
        raise ValueError("Windows executable has no valid Authenticode signature")
    with path.open("rb") as stream:
        stream.seek(offset)
        header = stream.read(8)
        if len(header) != 8:
            raise ValueError("Windows executable signature directory is truncated")
        length, revision, certificate_type = struct.unpack("<IHH", header)
        if length < 8 or length > size or revision not in {0x0100, 0x0200} or certificate_type != 0x0002:
            raise ValueError("Windows executable signature directory is invalid")
        signature = stream.read(length - 8)
    try:
        certificates = pkcs7.load_der_pkcs7_certificates(signature)
    except ValueError as exc:
        raise ValueError("Windows Authenticode signer certificate could not be decoded") from exc
    if not certificates:
        raise ValueError("Windows Authenticode signature contains no signer certificate")

    with tempfile.TemporaryDirectory(prefix="ota-authenticode-") as temp_dir:
        signature_path = Path(temp_dir) / "signature.p7"
        signer_path = Path(temp_dir) / "signer.pem"
        signature_path.write_bytes(signature)
        extracted = _run([
            os.getenv("OTA_OPENSSL_PATH", "openssl"), "cms", "-verify", "-inform", "DER",
            "-in", str(signature_path), "-noverify", "-signer", str(signer_path),
            "-out", os.devnull,
        ])
        if extracted.returncode != 0 or not signer_path.is_file():
            raise ValueError("Windows Authenticode CMS signer signature is invalid")
        fingerprint = _run([
            os.getenv("OTA_OPENSSL_PATH", "openssl"), "x509", "-in", str(signer_path),
            "-noout", "-fingerprint", "-sha1",
        ])
        fingerprint256 = _run([
            os.getenv("OTA_OPENSSL_PATH", "openssl"), "x509", "-in", str(signer_path),
            "-noout", "-fingerprint", "-sha256",
        ])
        if fingerprint.returncode != 0 or fingerprint256.returncode != 0:
            raise ValueError("Windows Authenticode signer fingerprint could not be read")
        import re
        sha1_match = re.search(r"=([0-9A-Fa-f:]{40,})", fingerprint.stdout)
        sha256_match = re.search(r"=([0-9A-Fa-f:]{64,})", fingerprint256.stdout)
        if not sha1_match or not sha256_match:
            raise ValueError("Windows Authenticode signer fingerprint is malformed")
        thumbprint = sha1_match.group(1).replace(":", "").upper()
        cert_sha256 = sha256_match.group(1).replace(":", "").lower()
        return thumbprint, cert_sha256


def inspect_windows_exe(path: Path) -> WindowsExeMetadata:
    """Require a valid x64 PE, version resources and a trusted Authenticode signature."""
    path = Path(path)
    if path.suffix.lower() != ".exe" or not path.is_file() or path.is_symlink():
        raise ValueError("Only regular Windows .exe files are accepted")
    try:
        pe = pefile.PE(str(path), fast_load=False)
    except pefile.PEFormatError as exc:
        raise ValueError("Uploaded file is not a valid Windows PE executable") from exc
    try:
        if pe.FILE_HEADER.Machine != 0x8664 or not pe.is_exe():
            raise ValueError("Only Windows x64 executable files are accepted")
        if not hasattr(pe, "FileInfo"):
            raise ValueError("Windows executable has no version resource")
        values: dict[str, str] = {}
        for file_info in pe.FileInfo:
            for entry in file_info:
                if hasattr(entry, "StringTable"):
                    for table in entry.StringTable:
                        values.update({str(k): str(v) for k, v in table.entries.items()})
        product_name = values.get("ProductName", "").strip()
        version_raw = values.get("FileVersion") or values.get("ProductVersion") or ""
        version_parts = []
        for part in version_raw.replace(",", ".").split("."):
            digits = "".join(ch for ch in part if ch.isdigit())
            if not digits:
                break
            version_parts.append(int(digits))
        if not product_name or not version_parts:
            raise ValueError("Windows executable is missing ProductName or FileVersion metadata")
        version_parts = (version_parts + [0, 0, 0, 0])[:4]
        if any(part < 0 or part > 999 for part in version_parts):
            raise ValueError("Windows executable version components are outside the supported range")
        version_name = ".".join(str(part) for part in version_parts)
        version_code = version_parts[0] * 1_000_000 + version_parts[1] * 10_000 + version_parts[2] * 100 + version_parts[3]
        if version_code < 1:
            raise ValueError("Windows executable version must be greater than zero")
    finally:
        pe.close()

    result = _run([os.getenv("OTA_OSSLSIGNCODE_PATH", "osslsigncode"), "verify", "-in", str(path)], timeout=90)
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    if result.returncode != 0 or "Signature verification: ok" not in output:
        raise ValueError("Windows Authenticode signature or certificate chain verification failed")
    thumbprint, cert_sha256 = _authenticode_signer(path)
    expected_thumbprint = "".join(ch for ch in os.getenv("OTA_WINDOWS_PUBLISHER_THUMBPRINT", "").upper() if ch in "0123456789ABCDEF")
    if len(expected_thumbprint) != 40:
        raise RuntimeError("OTA_WINDOWS_PUBLISHER_THUMBPRINT must pin the trusted 40-character publisher certificate thumbprint")
    if thumbprint != expected_thumbprint:
        raise ValueError("Windows Authenticode publisher does not match the pinned certificate")
    expected_product = os.getenv("OTA_WINDOWS_PRODUCT_NAME", "YAGODKA OTA").strip()
    if product_name != expected_product:
        raise ValueError("Windows executable ProductName does not match the configured product")
    return WindowsExeMetadata(
        product_name=product_name,
        version_name=version_name,
        version_code=version_code,
        architecture="x64",
        publisher_thumbprint=thumbprint,
        publisher_certificate_sha256=cert_sha256,
    )
