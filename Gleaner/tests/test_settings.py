"""Per-user sync settings: defaults, clamping, encryption, isolation."""
import base64

USER = "alice@example.com"
OTHER = "bob@example.com"


def test_defaults(client):
    from app.settings_store import user_settings_store
    got = user_settings_store.get(USER)
    assert got["min_age_days"] == 30 and got["min_attachment_mb"] == 10
    assert got["sort_order"] == "oldest"


def test_save_and_get(client):
    from app.settings_store import user_settings_store
    saved = user_settings_store.save(USER, 365, 25)
    assert saved["min_age_days"] == 365 and saved["min_attachment_mb"] == 25
    got = user_settings_store.get(USER)
    assert got["min_age_days"] == 365 and got["min_attachment_mb"] == 25


def test_values_are_clamped(client):
    from app.settings_store import user_settings_store
    saved = user_settings_store.save(USER, -5, 999999)
    assert saved["min_age_days"] == 1 and saved["min_attachment_mb"] == 1024
    fallback = user_settings_store.save(USER, "abc", None)
    assert fallback["min_age_days"] == 30 and fallback["min_attachment_mb"] == 10


def test_per_user_isolation(client):
    from app.settings_store import user_settings_store
    user_settings_store.save(USER, 60, 5)
    assert user_settings_store.get(OTHER)["min_age_days"] == 30
    assert user_settings_store.get(USER)["min_age_days"] == 60


def test_encrypted_at_rest(client):
    from app.config import settings
    from app.crypto import tenant_hash
    from app.settings_store import user_settings_store

    user_settings_store.save(USER, 730, 100)
    path = settings.STORAGE_ROOT / "settings" / f"{tenant_hash(USER)}.enc"
    raw = path.read_bytes()
    assert b"730" not in raw and b"100" not in raw
    base64.b64decode(raw)  # valid base64 container
