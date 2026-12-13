import importlib

import pytest


def _set_required_env(monkeypatch, tmp_path, **overrides):
    values = {
        "STORAGE_ROOT": str(tmp_path),
        "USER_MASTER_KEY": "00" * 32,
        "USER_KEY_SALT": "test-salt",
        "SIGNING_SECRET": "test-signing-secret",
        "ADMIN_TOKEN": "admin-secret",
        "PUBLIC_BASE_URL": "http://localhost:8000",
        "SMTP_HOST": "",  # explicit mock mode
    }
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def _reload():
    import app.config as cfg
    importlib.reload(cfg)
    return cfg


def test_settings_reads_env(monkeypatch, tmp_path):
    _set_required_env(monkeypatch, tmp_path)
    cfg = _reload()
    assert cfg.settings.STORAGE_ROOT == tmp_path.resolve()
    assert cfg.settings.SIGNING_SECRET == "test-signing-secret"
    cfg.settings.ensure_dirs()
    assert (tmp_path / "users").is_dir()


def test_settings_defaults(monkeypatch, tmp_path):
    _set_required_env(monkeypatch, tmp_path)
    monkeypatch.delenv("DOWNLOAD_TTL_HOURS", raising=False)
    monkeypatch.delenv("SECURE_COOKIES", raising=False)
    cfg = _reload()
    assert cfg.settings.DOWNLOAD_TTL_HOURS == 168
    assert cfg.settings.SECURE_COOKIES is True
    assert cfg.settings.USER_KEY_SALT == "test-salt"


def test_validate_requires_admin_token(monkeypatch, tmp_path):
    _set_required_env(monkeypatch, tmp_path, ADMIN_TOKEN="")
    cfg = _reload()
    with pytest.raises(RuntimeError, match="ADMIN_TOKEN"):
        cfg.settings.validate()


@pytest.mark.parametrize("placeholder", ["change-me", "changeme", "change-me-in-production"])
def test_validate_rejects_placeholder_admin_token(monkeypatch, tmp_path, placeholder):
    _set_required_env(monkeypatch, tmp_path, ADMIN_TOKEN=placeholder)
    cfg = _reload()
    with pytest.raises(RuntimeError, match="ADMIN_TOKEN"):
        cfg.settings.validate()


def test_validate_accepts_complete_config(monkeypatch, tmp_path):
    _set_required_env(monkeypatch, tmp_path)
    cfg = _reload()
    cfg.settings.validate()
    assert (tmp_path / "users").is_dir()


def test_validate_requires_public_base_url(monkeypatch, tmp_path):
    _set_required_env(monkeypatch, tmp_path)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    cfg = _reload()
    assert cfg.settings.PUBLIC_BASE_URL == ""
    with pytest.raises(RuntimeError, match="PUBLIC_BASE_URL"):
        cfg.settings.validate()


def test_admin_token_is_stripped_on_read(monkeypatch, tmp_path):
    _set_required_env(monkeypatch, tmp_path, ADMIN_TOKEN="  admin-secret\n")
    cfg = _reload()
    assert cfg.settings.ADMIN_TOKEN == "admin-secret"
    cfg.settings.validate()


def test_signing_secret_minimum_length(monkeypatch, tmp_path):
    _set_required_env(monkeypatch, tmp_path, SIGNING_SECRET="x" * 15)
    cfg = _reload()
    with pytest.raises(RuntimeError, match="SIGNING_SECRET"):
        cfg.settings.validate()
    _set_required_env(monkeypatch, tmp_path, SIGNING_SECRET="x" * 16)
    cfg = _reload()
    cfg.settings.validate()


def test_smtp_host_must_be_set_explicitly(monkeypatch, tmp_path):
    # Omitting SMTP_HOST is a misconfiguration, not silent mock mode.
    _set_required_env(monkeypatch, tmp_path)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    cfg = _reload()
    assert cfg.settings.SMTP_HOST is None
    with pytest.raises(RuntimeError, match="SMTP_HOST"):
        cfg.settings.validate()
    # Explicitly empty is the mock/no-mail opt-in and needs no SMTP_FROM.
    _set_required_env(monkeypatch, tmp_path, SMTP_HOST="")
    monkeypatch.delenv("SMTP_FROM", raising=False)
    cfg = _reload()
    cfg.settings.validate()


def test_smtp_real_host_requires_from(monkeypatch, tmp_path):
    # "localhost" is a real relay attempt now, so it needs a sender too.
    _set_required_env(monkeypatch, tmp_path, SMTP_HOST="localhost")
    monkeypatch.delenv("SMTP_FROM", raising=False)
    cfg = _reload()
    with pytest.raises(RuntimeError, match="SMTP_FROM"):
        cfg.settings.validate()
    _set_required_env(monkeypatch, tmp_path, SMTP_HOST="localhost",
                      SMTP_FROM="gleaner@example.org")
    cfg = _reload()
    cfg.settings.validate()


@pytest.mark.parametrize("value", ["1", "yes", "on", "TRUE", " true "])
def test_smtp_tls_accepts_common_truthy_values(monkeypatch, tmp_path, value):
    _set_required_env(monkeypatch, tmp_path, SMTP_TLS=value)
    cfg = _reload()
    assert cfg.settings.SMTP_TLS is True


@pytest.mark.parametrize("value", ["0", "no", "off", "false"])
def test_smtp_tls_accepts_common_falsy_values(monkeypatch, tmp_path, value):
    _set_required_env(monkeypatch, tmp_path, SMTP_TLS=value)
    cfg = _reload()
    assert cfg.settings.SMTP_TLS is False


def test_master_key_with_invalid_base64_characters_rejected(monkeypatch, tmp_path):
    # Long enough, but "!" is outside the base64 alphabet: previously the
    # invalid characters were silently discarded during decoding.
    _set_required_env(monkeypatch, tmp_path,
                      USER_MASTER_KEY="ab" * 20 + "!!!!")
    cfg = _reload()
    with pytest.raises(RuntimeError, match="USER_MASTER_KEY"):
        cfg.settings.validate()
