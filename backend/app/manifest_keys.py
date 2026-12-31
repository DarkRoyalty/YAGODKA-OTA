import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def main() -> None:
    key = Ed25519PrivateKey.generate()
    private_bytes = key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_bytes = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    print("Store this value as OTA_MANIFEST_PRIVATE_KEY_B64 in your secret manager:")
    print(base64.b64encode(private_bytes).decode("ascii"))
    print()
    print("Pin this public key in the Windows Desktop updater:")
    print(base64.b64encode(public_bytes).decode("ascii"))
    print()
    print("Do not commit the private key or paste it into source control, issues, or chat.")


if __name__ == "__main__":
    main()
