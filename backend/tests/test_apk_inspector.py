from pathlib import Path
from types import SimpleNamespace

import pytest

from app import apk_inspector


def test_apksigner_verification_returns_normalized_sha256(monkeypatch):
    digest = "AB" * 32
    output = "Verifies\nSigner #1 certificate SHA-256 digest: " + ":".join(
        digest[index:index + 2] for index in range(0, len(digest), 2)
    ) + "\n"
    monkeypatch.setattr(
        apk_inspector.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=output, stderr=""),
    )
    assert apk_inspector.verify_apk_signature(Path("sample.apk")) == digest


def test_apksigner_rejects_invalid_signature(monkeypatch):
    monkeypatch.setattr(
        apk_inspector.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="DOES NOT VERIFY", stderr=""),
    )
    with pytest.raises(ValueError, match="signature verification failed"):
        apk_inspector.verify_apk_signature(Path("sample.apk"))


def test_apksigner_fails_closed_when_tool_is_missing(monkeypatch):
    def missing_tool(*args, **kwargs):
        raise FileNotFoundError("apksigner")
    monkeypatch.setattr(apk_inspector.subprocess, "run", missing_tool)
    with pytest.raises(RuntimeError, match="unavailable"):
        apk_inspector.verify_apk_signature(Path("sample.apk"))


def test_apksigner_rejects_ambiguous_signers(monkeypatch):
    output = "Verifies\nSigner #1 certificate SHA-256 digest: " + "AA" * 32 + "\n"
    output += "Signer #2 certificate SHA-256 digest: " + "BB" * 32 + "\n"
    monkeypatch.setattr(
        apk_inspector.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=output, stderr=""),
    )
    with pytest.raises(ValueError, match="missing or ambiguous"):
        apk_inspector.verify_apk_signature(Path("sample.apk"))
