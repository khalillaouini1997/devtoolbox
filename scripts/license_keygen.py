#!/usr/bin/env python3
"""Generate an Ed25519 keypair for DevToolbox licensing.

PRIVATE key -> ~/.local/share/devtoolbox/license_private.pem (chmod 600,
never commit it). PUBLIC key is printed: put it in devtoolbox/license_config.json
as {"enabled": true, "public_key_pem": "<PEM>"} in your *release* build.
Run from the project root: python3 scripts/license_keygen.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding, NoEncryption, PrivateFormat, PublicFormat,
)

PRIVATE_PATH = Path.home() / ".local" / "share" / "devtoolbox" / "license_private.pem"


def main():
    if PRIVATE_PATH.exists():
        print(f"Refusing to overwrite existing key: {PRIVATE_PATH}", file=sys.stderr)
        return 1
    key = Ed25519PrivateKey.generate()
    priv_pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
    pub_pem = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    PRIVATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    PRIVATE_PATH.write_text(priv_pem, encoding="utf-8")
    PRIVATE_PATH.chmod(0o600)
    print(f"Private key written to {PRIVATE_PATH} (keep it secret, never commit it)")
    print("\nPublic key (embed in license_config.json):\n")
    print(pub_pem)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
