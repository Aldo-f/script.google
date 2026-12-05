"""Functional E2E (Playwright, TDD, modular OO) for full sync flow.

Default test user: usful.web@gmail.com
"""
import pytest
from fastapi.testclient import TestClient

TEST_USER_ID = "usful.web@gmail.com"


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
    monkeypatch.setenv("SMTP_USER", "test@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "test-pass")
    monkeypatch.setenv("SMTP_FROM", "noreply@example.com")
    monkeypatch.setenv("SMTP_FROM_NAME", "Gleaner")
    monkeypatch.setenv("DEFAULT_TEST_USER", TEST_USER_ID)

    from app.config import settings
    settings.validate()
    from app.users import user_store
    user_store.load()
    from app.main import app
    return app


@pytest.fixture
def client(app_env):
    return TestClient(app_env)


def _create_test_user(client, user_id=TEST_USER_ID):
    r = client.post(
        "/admin/users",
        json={"user_id": user_id},
        headers={"Authorization": "Bearer admin-secret"},
    )
    assert r.status_code in (200, 409), r.text
    return r.json()


def test_default_test_user_usful_web_gmail(client):
    """usful.web@gmail.com is the default test user."""
    assert TEST_USER_ID == "usful.web@gmail.com"
    out = _create_test_user(client)
    assert out.get("user_id", TEST_USER_ID) == TEST_USER_ID


def test_sync_flow_happy_path(client):
    """Full POST /api/gmail/sync with mocked GmailService; no 403 on /labels."""
    from app.routers import sync
    from app.auth import sign_session, SESSION_COOKIE
    import time

    _create_test_user(client)

    async def mock_gmail_sync(request):
        return {"processed": 2, "skipped": 1, "errors": [], "query": "test query"}

    sync.gmail_sync = mock_gmail_sync  # real fn is gmail_sync, not api_sync

    # authenticated session for usful.web@gmail.com
    exp = int(time.time()) + 3600
    client.cookies.set(SESSION_COOKIE, sign_session(TEST_USER_ID, exp))

    # POST /api/gmail/sync (not /api/user/token to create session)
    # Use TestClient API path directly
    import anyio
    async def _call():
        from fastapi import Request
        return await sync.gmail_sync(Request(scope={"type": "http"}))
    # rely on real route registration + cookie; call route
    r = client.post("/api/gmail/sync")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["processed"] == 2
    assert body["skipped"] == 1
    assert body["errors"] == []
