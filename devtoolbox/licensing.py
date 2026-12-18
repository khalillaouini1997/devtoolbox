"""Optional offline licensing for DevToolbox (Ed25519-signed license keys).

Disabled by default: without a `license_config.json` next to this package
(or DEVTOOLBOX_LICENSE_CONFIG pointing at one), every tool is available.
To enable monetization-style gating:
  1. Run scripts/license_keygen.py once; keep the PRIVATE key off the repo.
  2. Put {"enabled": true, "public_key_pem": "<PEM>"} in license_config.json.
     Tools outside FREE_TOOLS then require an activated license in the
     CLI (`devtoolbox activate`), the web GUI (License dialog), or MCP.
License token format: base64url(payload_json) "." base64url(signature),
payload = {"licensee": str, "exp": unix_seconds_or_null, "iat": unix}.
"""
import base64
import json
import os
import time
from pathlib import Path

FREE_TOOLS = frozenset({
    "timestamp", "date-calculator", "cron-parser", "chmod-calculator",
    "uuid", "uuid-validate", "json-to-xml",
})

STORE_PATH = Path.home() / ".local" / "share" / "devtoolbox" / "license.json"


def _b64e(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def load_config(path=None):
    cfg_path = path or os.environ.get("DEVTOOLBOX_LICENSE_CONFIG")
    if not cfg_path:
        candidate = Path(__file__).resolve().parent / "license_config.json"
        cfg_path = str(candidate) if candidate.is_file() else None
    if not cfg_path or not Path(cfg_path).is_file():
        return {"enabled": False}
    try:
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        return cfg if isinstance(cfg, dict) else {"enabled": False}
    except Exception:
        return {"enabled": False}


def load_stored_token():
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        return data.get("token") or None
    except Exception:
        return None


def save_stored_token(token):
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STORE_PATH.write_text(json.dumps({"token": token}), encoding="utf-8")


def make_license(payload, private_key_pem):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    key = load_pem_private_key(private_key_pem.encode(), password=None)
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    sig = key.sign(body)
    return f"{_b64e(body)}.{_b64e(sig)}"


def verify_license(token, public_key_pem):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    try:
        body_b64, sig_b64 = token.strip().split(".", 1)
        body, sig = _b64d(body_b64), _b64d(sig_b64)
    except Exception:
        raise ValueError("Malformed license key")
    key = load_pem_public_key(public_key_pem.encode())
    try:
        key.verify(sig, body)
    except InvalidSignature:
        raise ValueError("Invalid license signature")
    try:
        payload = json.loads(body)
    except Exception:
        raise ValueError("Malformed license payload")
    exp = payload.get("exp")
    if exp is not None and float(exp) < time.time():
        raise ValueError("License expired")
    return payload


def evaluate(config=None, stored_token=None):
    cfg = config if config is not None else load_config()
    if not cfg.get("enabled"):
        return {"enabled": False, "active": True, "payload": None, "error": None}
    pub = cfg.get("public_key_pem") or ""
    token = stored_token if stored_token is not None else load_stored_token()
    if not token:
        return {"enabled": True, "active": False, "payload": None, "error": "No license activated"}
    if not pub:
        return {"enabled": True, "active": False, "payload": None, "error": "No public key configured"}
    try:
        payload = verify_license(token, pub)
        return {"enabled": True, "active": True, "payload": payload, "error": None}
    except Exception as e:
        return {"enabled": True, "active": False, "payload": None, "error": str(e)}


def is_allowed(tool_id, status):
    return (not status.get("enabled")) or status.get("active") or tool_id in FREE_TOOLS


LICENSE_REQUIRED_MSG = ("This tool requires a DevToolbox Pro license. "
                        "Activate one in the app (License dialog) or run: devtoolbox activate <key>")
