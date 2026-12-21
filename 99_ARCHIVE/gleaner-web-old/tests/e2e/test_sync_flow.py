import pytest
from playwright.sync_api import sync_playwright, Page
import os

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
    monkeypatch.setenv("SERVICE_ACCOUNT_FILE", "service-account.json")
    monkeypatch.setenv("SMTP_USER", "test@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "test-pass")
    monkeypatch.setenv("SMTP_FROM", "noreply@example.com")
    monkeypatch.setenv("SMTP_FROM_NAME", "Gleaner")
    
    from app.config import settings
    settings.validate()
    from app.users import user_store
    user_store.load()
    from app.main import app
    return app

@pytest.fixture
def client(app_env):
    from fastapi.testclient import TestClient
    return TestClient(app_env)

def test_sync_flow_happy_path(client):
    """Test that clicking sync button shows proper result when API returns JSON"""
    from app.routers import sync
    from fastapi import Request
    
    # Mock the sync endpoint to return canned JSON response
    async def mock_sync(request: Request):
        return {
            "processed": 2,
            "skipped": 1,
            "errors": [],
            "query": "test query"
        }
    sync.api_sync = mock_sync
    
    # Create test user
    user_id = "testuser@example.com"
    client.post("/api/user/token", params={"user_id": user_id})  # This should set session
    
    # Test the dashboard page and sync flow
    import subprocess
    import time
    
    # Start the app
    uvicorn_cmd = [
        "uvicorn", 
        "app.main:app", 
        "--host", "127.0.0.1", 
        "--port", "8000",
        "--reload"
    ]
    
    app_process = subprocess.Popen(uvicorn_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(2)  # Give app time to start
    
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            
            # Navigate to dashboard
            page.goto("http://127.0.0.1:8000/")
            
            # Wait for dashboard to load (wait for items to appear)
            page.wait_for_selector("#items-table", timeout=5000)
            
            # Click sync button
            page.click("#syncBtn")
            
            # Wait for sync result to appear
            page.wait_for_selector("#syncResult", timeout=5000)
            
            # Verify result is displayed
            result_text = page.locator("#syncResult").text_content()
            assert "2 mail(s) verwerkt" in result_text or "1 mail(s) genegeerd" in result_text
            
            browser.close()
            
    finally:
        app_process.terminate()
        app_process.wait()

if __name__ == "__main__":
    pytest.main([__file__, "-v"])