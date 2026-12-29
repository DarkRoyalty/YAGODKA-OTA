import base64
import json
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


def canonical_manifest(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_manifest(payload: dict[str, Any], private_key_b64: str, key_id: str) -> dict[str, Any]:
    try:
        private_bytes = base64.b64decode(private_key_b64, validate=True)
        if len(private_bytes) != 32:
            raise ValueError("Ed25519 private key must be 32 bytes")
        private_key = Ed25519PrivateKey.from_private_bytes(private_bytes)
    except Exception as exc:
        raise ValueError("OTA manifest signing key is invalid") from exc
    signed_payload = canonical_manifest(payload)
    signature = private_key.sign(signed_payload)
    return {
        "key_id": key_id,
        "payload": payload,
        "signed_payload_b64": base64.b64encode(signed_payload).decode("ascii"),
        "signature": base64.b64encode(signature).decode("ascii"),
    }


def verify_manifest_signature(payload: dict[str, Any], signature_b64: str, public_key_b64: str) -> bool:
    try:
        public_bytes = base64.b64decode(public_key_b64, validate=True)
        public_key = Ed25519PublicKey.from_public_bytes(public_bytes)
        signature = base64.b64decode(signature_b64, validate=True)
        public_key.verify(signature, canonical_manifest(payload))
        return True
    except (ValueError, InvalidSignature):
        return False
