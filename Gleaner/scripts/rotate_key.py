#!/usr/bin/env python3
"""Re-encrypt every stored secret under a new USER_MASTER_KEY.

Rotation is *not* automatic: attachment zips, meta, original .eml files,
Google refresh tokens and per-user settings are all encrypted with a key
derived from USER_MASTER_KEY + USER_KEY_SALT. Changing the env var without
re-encrypting leaves existing files unreadable.

Usage (stop the deployment first):

  OLD_USER_MASTER_KEY=<old> \
  NEW_USER_MASTER_KEY=<new> \
  USER_KEY_SALT=<unchanged salt> \
  STORAGE_ROOT=/data/gmail-attachments \
  python3 scripts/rotate_key.py --dry-run

Then repeat without --dry-run, update the Secret and restart.

USER_KEY_SALT MUST stay the same: the tenant hash derives only from the user
id, but the Fernet key is HKDF(master_key, salt, tenant). Changing the salt
changes every key as well.
"""
import argparse
import base64
import hashlib
import json
import os
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ENV_OLD = "OLD_USER_MASTER_KEY"
ENV_NEW = "NEW_USER_MASTER_KEY"
ENV_SALT = "USER_KEY_SALT"
ENV_ROOT = "STORAGE_ROOT"


def tenant_hash(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:32]


def key_bytes(raw: str) -> bytes:
    raw = raw.strip()
    if not raw:
        raise SystemExit("empty master key")
    try:
        key = bytes.fromhex(raw)
    except ValueError:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    if len(key) < 16:
        raise SystemExit("master key must be at least 16 bytes")
    return key


def fernet(master: bytes, salt: str, tenant: str) -> Fernet:
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt.encode("utf-8"),
        info=tenant.encode("utf-8"),
    )
    return Fernet(base64.urlsafe_b64encode(hkdf.derive(master)))


def load_users(root: Path) -> list[str]:
    path = root / "users.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    return [entry["user_id"] for entry in data.get("users", [])]


def _reencrypt(raw: bytes, old: Fernet, new: Fernet) -> bytes:
    return new.encrypt(old.decrypt(raw))


def rotate_file(path: Path, old: Fernet, new: Fernet, *, wrapped: bool,
                dry_run: bool) -> bool:
    raw = path.read_bytes()
    token = base64.b64decode(raw) if wrapped else raw
    try:
        plaintext = old.decrypt(token)
    except InvalidToken:
        return False
    encrypted = new.encrypt(plaintext)
    if dry_run:
        return True
    tmp = path.with_suffix(path.suffix + ".rotatetmp")
    tmp.write_bytes(base64.b64encode(encrypted) if wrapped else encrypted)
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                        help="verify decryption/re-encryption without writing")
    args = parser.parse_args()

    old_raw = os.environ.get(ENV_OLD, "")
    new_raw = os.environ.get(ENV_NEW, "") or os.environ.get("USER_MASTER_KEY", "")
    salt = os.environ.get(ENV_SALT, "gleaner-v1")
    root = Path(os.environ.get(ENV_ROOT, "/data/gmail-attachments")).resolve()

    if not old_raw or not new_raw:
        raise SystemExit(f"set {ENV_OLD} and {ENV_NEW} (the new key may also be USER_MASTER_KEY)")
    if old_raw.strip() == new_raw.strip():
        raise SystemExit("old and new master keys are identical")

    old_master = key_bytes(old_raw)
    new_master = key_bytes(new_raw)
    users = load_users(root)
    if not users:
        print(f"no users found in {root / 'users.json'} — nothing to rotate")
        return 0

    changed = failed = 0
    for user_id in users:
        tenant = tenant_hash(user_id)
        old = fernet(old_master, salt, tenant)
        new = fernet(new_master, salt, tenant)

        targets: list[tuple[Path, bool]] = []
        user_dir = root / "users" / tenant
        if user_dir.is_dir():
            for email_dir in user_dir.iterdir():
                if email_dir.is_dir():
                    targets.extend((p, False) for p in email_dir.glob("*.enc"))
        targets.append((root / "google_tokens" / f"{tenant}.enc", True))
        targets.append((root / "settings" / f"{tenant}.enc", True))

        for path, wrapped in targets:
            if not path.exists():
                continue
            if rotate_file(path, old, new, wrapped=wrapped, dry_run=args.dry_run):
                changed += 1
            else:
                failed += 1
                print(f"  ! could not decrypt {path}")

    verb = "would rotate" if args.dry_run else "rotated"
    print(f"{verb} {changed} file(s) for {len(users)} user(s)")
    if failed:
        print(f"{failed} file(s) could not be decrypted with {ENV_OLD}; "
              f"Fix those before updating the Secret.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
