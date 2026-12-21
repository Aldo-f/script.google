"""Refresh tokens must be encrypted and tenant-scoped at rest."""
import base64

USER = "alice@example.com"
OTHER = "bob@example.com"


def test_save_and_read_roundtrip(client):
    from app.config import settings
    from app.crypto import tenant_hash
    from app.google_tokens import google_token_store

    assert google_token_store.get(USER) is None
    assert google_token_store.save(USER, "refresh-secret") is True
    assert google_token_store.get(USER) == "refresh-secret"
    assert google_token_store.has_token(USER) is True

    path = settings.STORAGE_ROOT / "google_tokens" / f"{tenant_hash(USER)}.enc"
    raw = path.read_bytes()
    assert b"refresh-secret" not in raw
    base64.b64decode(raw)  # valid base64 container, encrypted content


def test_other_tenant_cannot_decrypt(client):
    from app.config import settings
    from app.crypto import tenant_hash
    from app.google_tokens import google_token_store

    google_token_store.save(USER, "refresh-secret")
    google_token_store.save(OTHER, "other-refresh")
    assert google_token_store.get(OTHER) == "other-refresh"
    # Force cross-tenant read by copying Alice's file onto Bob's name.
    src = settings.STORAGE_ROOT / "google_tokens" / f"{tenant_hash(USER)}.enc"
    dst = settings.STORAGE_ROOT / "google_tokens" / f"{tenant_hash(OTHER)}.enc"
    dst.write_bytes(src.read_bytes())
    assert google_token_store.get(OTHER) is None


def test_tampered_file_is_ignored(client):
    from app.config import settings
    from app.crypto import tenant_hash
    from app.google_tokens import google_token_store

    google_token_store.save(USER, "refresh-secret")
    path = settings.STORAGE_ROOT / "google_tokens" / f"{tenant_hash(USER)}.enc"
    path.write_bytes(base64.b64encode(b"garbage-ciphertext"))
    assert google_token_store.get(USER) is None


def test_empty_token_is_not_stored(client):
    from app.google_tokens import google_token_store

    assert google_token_store.save(USER, None) is False
    assert google_token_store.save(USER, "") is False
    assert google_token_store.has_token(USER) is False


def test_overwrite_rotates_token(client):
    from app.google_tokens import google_token_store

    google_token_store.save(USER, "old")
    google_token_store.save(USER, "new")
    assert google_token_store.get(USER) == "new"
