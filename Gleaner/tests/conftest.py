"""Shared isolated test environment for the FastAPI app."""
import importlib

import pytest
from fastapi.testclient import TestClient

# Reload order matters: settings globals are bound to settings.STORAGE_ROOT
# at import time, so every module depending on it must be reloaded per test.
MODULES = (
    "app.config", "app.crypto", "app.users", "app.storage", "app.emailer",
    "app.auth", "app.google_tokens", "app.settings_store", "app.mime",
    "app.gmail_service", "app.deps", "app.sync",
    "app.public_store", "app.routers.public",
    "app.routers.auth", "app.routers.dashboard", "app.routers.api",
    "app.routers.sync", "app.routers.core", "app.main",
)


@pytest.fixture
def app_env(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("USER_MASTER_KEY", "ab" * 32)
    monkeypatch.setenv("USER_KEY_SALT", "s")
    monkeypatch.setenv("SIGNING_SECRET", "test-signing-secret")
    monkeypatch.setenv("ADMIN_TOKEN", "admin-secret")
    monkeypatch.setenv("SMTP_HOST", "localhost")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://testserver")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "http://testserver/auth/google/callback")

    for name in MODULES:
        importlib.reload(importlib.import_module(name))

    from app.config import settings
    settings.ensure_dirs()
    from app.users import user_store
    user_store.load()
    from app.main import app
    return app


@pytest.fixture
def client(app_env):
    return TestClient(app_env)
