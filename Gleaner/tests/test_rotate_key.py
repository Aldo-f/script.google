"""Key-rotation script re-encrypts every stored secret."""
import base64
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

GLEANER = Path(__file__).resolve().parent.parent


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "rotate_key", GLEANER / "scripts" / "rotate_key.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_corpus(root: Path, rot):
    user = "alice@example.com"
    tenant = rot.tenant_hash(user)
    old = rot.fernet(rot.key_bytes("ab" * 32), "test-salt", tenant)

    (root / "users.json").write_text(json.dumps({"users": [{"user_id": user}]}))
    email_dir = root / "users" / tenant / "2026-01-01 - Test - abc"
    email_dir.mkdir(parents=True)
    (email_dir / "meta.json.enc").write_bytes(old.encrypt(b'{"subject":"x"}'))
    (email_dir / "original.eml.enc").write_bytes(old.encrypt(b"raw eml"))

    tokens = root / "google_tokens"
    tokens.mkdir()
    (tokens / f"{tenant}.enc").write_bytes(
        base64.b64encode(old.encrypt(b'{"refresh_token":"r"}')))
    settings = root / "settings"
    settings.mkdir()
    (settings / f"{tenant}.enc").write_bytes(
        base64.b64encode(old.encrypt(b'{"min_age_days":7}')))
    return user, tenant


def _run(root: Path, *args):
    env = {
        **os.environ,
        "OLD_USER_MASTER_KEY": "ab" * 32,
        "NEW_USER_MASTER_KEY": "cd" * 32,
        "USER_KEY_SALT": "test-salt",
        "STORAGE_ROOT": str(root),
    }
    return subprocess.run(
        [sys.executable, str(GLEANER / "scripts" / "rotate_key.py"), *args],
        env=env, capture_output=True, text=True)


def test_dry_run_does_not_modify_files(tmp_path):
    rot = _load_script()
    _, tenant = _write_corpus(tmp_path, rot)
    meta = tmp_path / "users" / tenant / "2026-01-01 - Test - abc" / "meta.json.enc"
    before = meta.read_bytes()

    run = _run(tmp_path, "--dry-run")
    assert run.returncode == 0, run.stderr
    assert meta.read_bytes() == before


def test_rotation_switches_every_file_to_new_key(tmp_path):
    rot = _load_script()
    _, tenant = _write_corpus(tmp_path, rot)
    run = _run(tmp_path)
    assert run.returncode == 0, run.stderr

    new = rot.fernet(rot.key_bytes("cd" * 32), "test-salt", tenant)
    old = rot.fernet(rot.key_bytes("ab" * 32), "test-salt", tenant)

    email_dir = tmp_path / "users" / tenant / "2026-01-01 - Test - abc"
    assert new.decrypt((email_dir / "meta.json.enc").read_bytes()) == b'{"subject":"x"}'
    assert new.decrypt((email_dir / "original.eml.enc").read_bytes()) == b"raw eml"
    token_blob = base64.b64decode(
        (tmp_path / "google_tokens" / f"{tenant}.enc").read_bytes())
    assert new.decrypt(token_blob) == b'{"refresh_token":"r"}'
    settings_blob = base64.b64decode(
        (tmp_path / "settings" / f"{tenant}.enc").read_bytes())
    assert new.decrypt(settings_blob) == b'{"min_age_days":7}'

    try:
        old.decrypt((email_dir / "meta.json.enc").read_bytes())
    except Exception:
        pass
    else:
        raise AssertionError("old key still decrypts rotated data")
