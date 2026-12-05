"""Login screen and safe post-login redirect (no open redirects)."""


def test_login_page_renders(client):
    r = client.get("/login")
    assert r.status_code == 200
    assert "Inloggen met Google" in r.text
    assert "accounts.google.com" not in r.text


def test_login_page_passes_next_to_start(client):
    r = client.get("/login", params={"next": "/api/downloads"})
    assert r.status_code == 200
    assert "/auth/google/start?next=%2Fapi%2Fdownloads" in r.text


def test_google_start_redirects_with_gmail_scope(client):
    r = client.get("/auth/google/start", params={"next": "/api/downloads"},
                   follow_redirects=False)
    assert r.status_code == 302
    location = r.headers["location"]
    assert "accounts.google.com" in location
    assert "gmail.modify" in location
    assert "access_type=offline" in location
    assert "prompt=consent" in location
    assert "state=" in location


def test_callback_uses_signed_next_and_stores_refresh_token(client, monkeypatch):
    import secrets

    from app.auth import OAUTH_NONCE_COOKIE, sign_state

    def fake_exchange(code):
        return {"email": "test@example.com", "name": "Test", "sub": "g1",
                "refresh_token": "refresh-abc", "scope": "gmail", "expires_in": 3600}

    monkeypatch.setattr("app.auth.exchange_google_code", fake_exchange)

    nonce = secrets.token_urlsafe(8)
    r = client.get("/auth/google/callback", params={
        "code": "ok", "state": sign_state("/api/downloads", nonce)},
        cookies={OAUTH_NONCE_COOKIE: nonce},
        follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/api/downloads"

    from app.google_tokens import google_token_store
    assert google_token_store.get("test@example.com") == "refresh-abc"


def test_tampered_state_is_rejected(client, monkeypatch):
    monkeypatch.setattr("app.auth.exchange_google_code", lambda code: {
        "email": "test@example.com", "refresh_token": None,
    })
    r = client.get("/auth/google/callback", params={
        "code": "ok", "state": "https://evil.example|deadbeef"},
        follow_redirects=False)
    assert r.status_code == 400


def test_dashboard_redirects_to_login_page(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/login?next=%2F"


def test_api_still_returns_json_401(client):
    r = client.get("/api/downloads")
    assert r.status_code == 401
    assert r.json()["detail"] == "login required" or "token" in r.json()["detail"]


def test_sanitize_next_rejects_external_targets():
    from app.auth import sanitize_next

    assert sanitize_next("https://evil.example") == "/"
    assert sanitize_next("//evil.example") == "/"
    assert sanitize_next("/\\evil") == "/"
    assert sanitize_next("/login") == "/"
    assert sanitize_next("/dashboard") == "/dashboard"
