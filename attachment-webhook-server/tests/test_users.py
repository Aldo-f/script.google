import importlib
import json

import pytest


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("USER_MASTER_KEY", "ab" * 32)
    monkeypatch.setenv("USER_KEY_SALT", "s")
    monkeypatch.setenv("SIGNING_SECRET", "test-signing-secret")
    monkeypatch.setenv("ADMIN_TOKEN", "admin-secret")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("SMTP_HOST", "")  # explicit mock mode
    import app.config as cfg
    importlib.reload(cfg)
    cfg.settings.ensure_dirs()
    import app.users as users_mod
    importlib.reload(users_mod)
    return users_mod.UserStore()


def test_add_user_returns_token_and_persists_hash_only(store, tmp_path):
    token = store.add_user("alice@example.com")
    assert len(token) >= 32
    on_disk = json.loads((tmp_path / "users.json").read_text())
    assert on_disk["users"][0]["user_id"] == "alice@example.com"
    assert "token" not in on_disk["users"][0]
    assert on_disk["users"][0]["token_sha256"]
    assert on_disk["users"][0]["revoked"] is False
    assert on_disk["users"][0]["revoked_downloads"] == []


def test_token_resolves_to_user(store):
    token = store.add_user("bob@example.com")
    assert store.user_id_for_token(token) == "bob@example.com"
    assert store.user_id_for_token("nope") is None


def test_reload_from_disk(store, tmp_path):
    token = store.add_user("carol@example.com")
    import app.users as users_mod
    fresh = users_mod.UserStore()
    fresh.load()
    assert fresh.user_id_for_token(token) == "carol@example.com"


def test_duplicate_user_rejected(store):
    store.add_user("dave@example.com")
    with pytest.raises(ValueError):
        store.add_user("dave@example.com")


def test_revoked_user_cannot_authenticate(store):
    token = store.add_user("alice@example.com")
    assert store.user_id_for_token(token) == "alice@example.com"
    store.revoke_user("alice@example.com")
    assert store.user_id_for_token(token) is None
    assert store.is_user_revoked("alice@example.com")
    on_disk = json.loads(store.path.read_text())
    assert on_disk["users"][0]["revoked"] is True
    assert on_disk["users"][0]["token_sha256"]  # still hashed, never plaintext


def test_rotate_token_invalidates_old_token(store):
    old_token = store.add_user("bob@example.com")
    new_token = store.rotate_token("bob@example.com")
    assert new_token != old_token
    assert store.user_id_for_token(old_token) is None
    assert store.user_id_for_token(new_token) == "bob@example.com"
    import app.users as users_mod
    fresh = users_mod.UserStore()
    fresh.load()
    assert fresh.user_id_for_token(old_token) is None
    assert fresh.user_id_for_token(new_token) == "bob@example.com"
    with pytest.raises(ValueError):
        store.rotate_token("unknown@example.com")


def test_revoked_downloads_are_tracked_by_tenant(store):
    from app.crypto import tenant_hash

    store.add_user("carol@example.com")
    tenant = tenant_hash("carol@example.com")
    assert store.user_id_for_tenant(tenant) == "carol@example.com"
    assert store.user_id_for_tenant("0" * 32) is None
    assert not store.is_download_revoked(tenant, "dl-1")

    store.revoke_download("carol@example.com", "dl-1")
    assert store.is_download_revoked(tenant, "dl-1")
    assert not store.is_download_revoked("0" * 32, "dl-1")
    assert not store.is_download_revoked(tenant, "dl-2")

    import app.users as users_mod
    fresh = users_mod.UserStore()
    fresh.load()
    assert fresh.is_download_revoked(tenant, "dl-1")


@pytest.mark.parametrize("bad", [
    "not-an-email", "alice@nodot", "a|b@example.com", "alice @example.com",
    "", "   ", "@example.com", "alice@", "alice@@example.com",
])
def test_add_user_rejects_non_email_ids(store, bad):
    with pytest.raises(ValueError):
        store.add_user(bad)
    assert store.list_users() == []


def test_add_user_normalizes_email(store):
    token = store.add_user("  Alice@Example.COM ")
    assert store.list_users()[0]["user_id"] == "alice@example.com"
    assert store.user_id_for_token(token) == "alice@example.com"
    with pytest.raises(ValueError):
        store.add_user("ALICE@example.com")


def _fail_persist(store, monkeypatch):
    def boom():
        raise OSError("disk full")
    monkeypatch.setattr(store, "_persist", boom)


def test_add_user_rolls_back_when_persist_fails(store, monkeypatch):
    _fail_persist(store, monkeypatch)
    with pytest.raises(OSError):
        store.add_user("alice@example.com")
    # No half-created user in memory; a retry after fixing the disk works
    # instead of failing with "user already exists".
    assert store.list_users() == []
    del store._persist  # restore the real persist
    token = store.add_user("alice@example.com")
    assert store.user_id_for_token(token) == "alice@example.com"


def test_rotate_and_revoke_roll_back_when_persist_fails(store, monkeypatch):
    token = store.add_user("alice@example.com")
    _fail_persist(store, monkeypatch)
    with pytest.raises(OSError):
        store.rotate_token("alice@example.com")
    assert store.user_id_for_token(token) == "alice@example.com"
    with pytest.raises(OSError):
        store.revoke_user("alice@example.com")
    assert store.user_id_for_token(token) == "alice@example.com"
    assert store.is_user_revoked("alice@example.com") is False
    with pytest.raises(OSError):
        store.revoke_download("alice@example.com", "dl-1")
    from app.crypto import tenant_hash
    assert not store.is_download_revoked(tenant_hash("alice@example.com"), "dl-1")


def test_grandfathered_mixed_case_id_blocks_case_variant_duplicate(store, tmp_path):
    """A pre-normalization record "Alice@Example.com" must reject
    add_user("alice@example.com") instead of creating a second tenant."""
    import app.users as users_mod

    (tmp_path / "users.json").write_text(json.dumps({"users": [{
        "user_id": "Alice@Example.com",
        "token_sha256": users_mod.token_hash("legacy-token"),
        "created": 1, "revoked": False, "revoked_downloads": [],
    }]}))
    store.load()
    with pytest.raises(ValueError):
        store.add_user("alice@example.com")
    assert len(store._users) == 1


def test_case_variant_rotation_keeps_canonical_tenant(store, tmp_path):
    """Rotating grandfathered "Alice@Example.com" via the lowercase
    spelling must map the new token to the stored id, so the tenant
    hash (and existing archives) do not change."""
    import app.users as users_mod
    from app.crypto import tenant_hash

    (tmp_path / "users.json").write_text(json.dumps({"users": [{
        "user_id": "Alice@Example.com",
        "token_sha256": users_mod.token_hash("legacy-token"),
        "created": 1, "revoked": False, "revoked_downloads": [],
    }]}))
    store.load()
    new_token = store.rotate_token("alice@example.com")
    assert store.user_id_for_token(new_token) == "Alice@Example.com"
    assert tenant_hash(store.user_id_for_token(new_token)) == tenant_hash("Alice@Example.com")
    assert store.user_id_for_token("legacy-token") is None
