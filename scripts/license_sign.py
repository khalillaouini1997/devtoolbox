#!/usr/bin/env python3
"""Issue a DevToolbox license key signed with your private key.

Usage: python3 scripts/license_sign.py --licensee "Jane Doe" [--days 365]
Private key is read from DEVTOOLBOX_PRIVATE_KEY or
~/.local/share/devtoolbox/license_private.pem (see license_keygen.py).
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from devtoolbox.licensing import make_license  # noqa: E402

DEFAULT_KEY = Path.home() / ".local" / "share" / "devtoolbox" / "license_private.pem"


def main():
    ap = argparse.ArgumentParser(description="Issue a DevToolbox license key")
    ap.add_argument("--licensee", required=True, help="Name embedded in the license")
    ap.add_argument("--days", type=int, default=0, help="Validity in days (0 = perpetual)")
    ap.add_argument("--key", default=None, help="Path to private key PEM (default: env or ~/.local/share/devtoolbox/)")
    args = ap.parse_args()

    import os
    key_path = args.key or os.environ.get("DEVTOOLBOX_PRIVATE_KEY") or str(DEFAULT_KEY)
    if not Path(key_path).is_file():
        print(f"Private key not found: {key_path}\nRun scripts/license_keygen.py first.", file=sys.stderr)
        return 1
    payload = {"licensee": args.licensee, "iat": int(time.time()),
               "exp": int(time.time() + args.days * 86400) if args.days > 0 else None}
    print(make_license(payload, Path(key_path).read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
