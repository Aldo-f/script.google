"""Tests for Google OAuth authentication and session management."""
import hashlib
import hmac
from datetime import datetime, timedelta


def _sign_session_cookie(user_id: str, secret: bytes, ttl_hours: int = 24) -> str:
    exp = int((datetime.now() + timedelta(hours=ttl_hours)).timestamp())
    body = f"{user_id}|{exp}"
    mac = hmac.new(secret, body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}|{mac}"


# ─── login → Google redirect ────────────────────────────────────────────────

def test_google_start_redirects_to_google(client):
    r = client.get("/auth/google/start", follow_redirects=False)
    assert r.status_code == 302
    assert "accounts.google.com" in r.headers["location"]
    assert "redirect_uri" in r.headers["location"]


# ─── callback (GET with ?code=) ─────────────────────────────────────────────

def _user_info():
    return {
        "email": "test@example.com", "name": "Test User", "sub": "g1",
        "refresh_token": "refresh-123", "scope": "gmail.modify", "expires_in": 3600,
    }


def test_callback_valid_code_sets_session(client, monkeypatch):
    import secrets

    from app.auth import OAUTH_NONCE_COOKIE, sign_state

    def fake_exchange(code):
        assert code == "valid-code-123"
        return _user_info()

    monkeypatch.setattr("app.auth.exchange_google_code", fake_exchange)

    nonce = secrets.token_urlsafe(8)
    r = client.get("/auth/google/callback", params={
        "code": "valid-code-123", "state": sign_state("/", nonce)},
        cookies={OAUTH_NONCE_COOKIE: nonce},
        follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/"
    cookie = r.headers.get("set-cookie", "")
    assert cookie.startswith("gleaner_session=")
    from app.google_tokens import google_token_store
    assert google_token_store.get("test@example.com") == "refresh-123"


def test_callback_rejects_state_without_matching_nonce(client, monkeypatch):
    from app.auth import sign_state

    monkeypatch.setattr("app.auth.exchange_google_code", lambda code: _user_info())
    r = client.get("/auth/google/callback", params={
        "code": "valid-code-123", "state": sign_state("/", "nonce-a")},
        follow_redirects=False)
    assert r.status_code == 400


def test_callback_rejects_expired_state(client, monkeypatch):
    import secrets

    from app.auth import OAUTH_NONCE_COOKIE, sign_state

    monkeypatch.setattr("app.auth.exchange_google_code", lambda code: _user_info())
    nonce = secrets.token_urlsafe(8)
    old = int(__import__("time").time()) - 3600
    r = client.get("/auth/google/callback", params={
        "code": "valid-code-123", "state": sign_state("/", nonce, old)},
        cookies={OAUTH_NONCE_COOKIE: nonce},
        follow_redirects=False)
    assert r.status_code == 400


def test_callback_invalid_code_returns_400(client, monkeypatch):
    def fake_exchange(code):
        raise ValueError("invalid code")

    monkeypatch.setattr("app.auth.exchange_google_code", fake_exchange)

    r = client.get("/auth/google/callback",
                   params={"code": "bad-code"},
                   follow_redirects=False)
    assert r.status_code == 400


# ─── dashboard ──────────────────────────────────────────────────────────────

def test_dashboard_requires_login(client):
    # Anonymous root is the public landing; dashboard still requires login.
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200 and "Gmail vol?" in r.text
    r = client.get("/dashboard/", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith("/login?next=")


def test_dashboard_shows_user(client):
    cookie = _sign_session_cookie("test@example.com", b"test-signing-secret")
    r = client.get("/", cookies={"gleaner_session": cookie})
    assert r.status_code == 200
    assert "test@example.com" in r.text
    assert "Gmail-synchronisatie" in r.text
    assert "5 weken" in r.text


def test_logout_clears_session(client):
    cookie = _sign_session_cookie("test@example.com", b"test-signing-secret")
    r = client.get("/logout", cookies={"gleaner_session": cookie},
                   follow_redirects=False)
    assert r.status_code in (302, 303)
    assert r.headers["location"] == "/login"
    assert "gleaner_session" in r.headers.get("set-cookie", "")


# ─── existing API still needs auth ──────────────────────────────────────────

def test_api_downloads_requires_login(client):
    r = client.get("/api/downloads")
    assert r.status_code == 401


def test_generate_token_requires_login(client):
    r = client.post("/api/user/token")
    assert r.status_code == 401


def test_generate_token_returns_token_and_rotates(client):
    from app.users import user_store

    user = "test@example.com"
    try:
        user_store.add_user(user)
    except ValueError:
        pass
    old_token = user_store.rotate_token(user)

    cookie = _sign_session_cookie(user, b"test-signing-secret")
    r = client.post("/api/user/token", cookies={"gleaner_session": cookie})
    assert r.status_code == 200
    new_token = r.json()["token"]
    assert new_token and new_token != old_token
    assert user_store.user_id_for_token(old_token) is None
    assert user_store.user_id_for_token(new_token) == user
