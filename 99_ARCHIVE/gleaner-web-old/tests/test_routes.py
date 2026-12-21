from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app


client = TestClient(app)


def test_dashboard_without_login_renders_login_page():
    """Unauthenticated user hits / and gets the login page (200)."""
    response = client.get("/")
    assert response.status_code == 200
    assert b"Login" in response.content


def test_login_redirects_to_google():
    """GET /login redirects to the Google OAuth authorization URL."""
    response = client.get("/login", follow_redirects=False)
    assert response.status_code in (302, 307)
    location = response.headers.get("location", "")
    assert "accounts.google.com/o/oauth2/v2/auth" in location


def test_logout_redirects_home():
    """GET /logout redirects to home."""
    response = client.get("/logout", follow_redirects=False)
    assert response.status_code in (302, 307)


def test_settings_requires_authentication():
    """POST /settings without auth returns 401."""
    response = client.post("/settings", data={"min_size_mb": 20, "older_than_days": 45})
    assert response.status_code == 401


def test_trigger_requires_authentication():
    """POST /trigger without auth returns 401."""
    response = client.post("/trigger")
    assert response.status_code == 401


def test_logs_requires_authentication():
    """GET /logs without auth returns 401."""
    response = client.get("/logs")
    assert response.status_code == 401


def test_auth_callback_rejects_invalid_state():
    """OAuth callback with mismatched state returns 400."""
    response = client.get("/auth/callback?code=test_code&state=wrong_state")
    assert response.status_code == 400


def test_health_endpoint():
    """GET /health returns ok for k8s probes."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
