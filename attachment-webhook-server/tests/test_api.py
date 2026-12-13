import importlib
from datetime import datetime
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("USER_MASTER_KEY", "ab" * 32)
    monkeypatch.setenv("USER_KEY_SALT", "s")
    monkeypatch.setenv("SIGNING_SECRET", "test-signing-secret")
    monkeypatch.setenv("ADMIN_TOKEN", "admin-secret")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("DOWNLOAD_TTL_HOURS", "168")
    monkeypatch.setenv("SECURE_COOKIES", "false")  # TestClient uses http://testserver
    monkeypatch.setenv("SMTP_HOST", "")  # explicit mock mode

    for mod in ("app.config", "app.crypto", "app.users", "app.storage", "app.emailer", "app.main"):
        importlib.reload(importlib.import_module(mod))

    from app.config import settings
    settings.ensure_dirs()
    from app.users import user_store
    user_store.load()

    from app.main import app
    return TestClient(app)


def _token(client, email):
    r = client.post("/admin/users", json={"user_id": email},
                    headers={"Authorization": "Bearer admin-secret"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _payload():
    return {
        "threadId": "t1",
        "messageId": "m1234567890",
        "subject": "Hallo",
        "from": "Alice <alice@example.com>",
        "date": "2026-01-02T10:00:00Z",
        "attachments": [{"filename": "a.txt", "mimeType": "text/plain",
                         "base64Data": "aGVsbG8="}],
    }


def _url_path(url: str) -> str:
    return url.replace("http://localhost:8000", "")


def test_admin_requires_token(client):
    assert client.post("/admin/users", json={"user_id": "x@y.z"}).status_code == 401
    assert client.post("/admin/users", json={"user_id": "x@y.z"},
                       headers={"Authorization": "Bearer wrong"}).status_code == 403


def test_admin_creates_user(client):
    token = _token(client, "alice@example.com")
    assert len(token) > 20


def test_webhook_requires_bearer(client):
    assert client.post("/webhook/gmail-attachments", json=_payload()).status_code == 401


def test_webhook_stores_and_returns_signed_url(client):
    token = _token(client, "alice@example.com")
    r = client.post("/webhook/gmail-attachments", json=_payload(),
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["attachmentCount"] == 1
    assert "/download/" in body["downloadUrl"]
    assert "exp=" in body["downloadUrl"] and "sig=" in body["downloadUrl"]


def test_cross_tenant_isolation(client):
    ta = _token(client, "alice@example.com")
    tb = _token(client, "bob@example.com")
    r = client.post("/webhook/gmail-attachments", json=_payload(),
                    headers={"Authorization": f"Bearer {ta}"})
    url = r.json()["downloadUrl"]
    dl_id = r.json()["downloadId"]

    # Bob's token cannot list Alice's items over the API.
    rb = client.get("/api/downloads", headers={"Authorization": f"Bearer {tb}"})
    assert rb.status_code == 200
    assert rb.json() == []

    # Bob's token cannot fetch Alice's item even if he guesses the id.
    ra = client.get("/api/downloads", headers={"Authorization": f"Bearer {ta}"})
    assert len(ra.json()) == 1
    rb2 = client.get(f"/api/downloads/{quote(dl_id, safe='')}",
                     headers={"Authorization": f"Bearer {tb}"})
    assert rb2.status_code == 404

    # Bob cannot delete or revoke Alice's item either.
    assert client.delete(f"/api/downloads/{quote(dl_id, safe='')}",
                         headers={"Authorization": f"Bearer {tb}"}).status_code == 404
    assert client.post(f"/api/downloads/{quote(dl_id, safe='')}/revoke",
                       headers={"Authorization": f"Bearer {tb}"}).status_code == 404
    assert client.get(_url_path(url)).status_code == 200


def test_signed_download_works_and_rejects_bad_sig(client):
    token = _token(client, "alice@example.com")
    url = client.post("/webhook/gmail-attachments", json=_payload(),
                      headers={"Authorization": f"Bearer {token}"}).json()["downloadUrl"]
    path = _url_path(url)
    r = client.get(path)
    assert r.status_code == 200
    assert r.content[:2] == b"PK"
    assert client.get(path.split("?")[0] + "?exp=9999999999&sig=deadbeef").status_code == 403


def test_expired_signature_is_rejected(client):
    import app.main as main_mod
    from app.crypto import tenant_hash

    token = _token(client, "alice@example.com")
    result = client.post("/webhook/gmail-attachments", json=_payload(),
                         headers={"Authorization": f"Bearer {token}"}).json()
    tenant = tenant_hash("alice@example.com")
    dl_id = result["downloadId"]

    past = int(datetime.now().timestamp()) - 60
    sig = main_mod.sign_download(tenant, dl_id, past)
    url = f"/download/{tenant}/{quote(dl_id, safe='')}?exp={past}&sig={sig}"
    assert client.get(url).status_code == 403

    # Reusing the stale signature with a fresh exp must also fail.
    fresh = int(datetime.now().timestamp()) + 3600
    assert client.get(
        f"/download/{tenant}/{quote(dl_id, safe='')}?exp={fresh}&sig={sig}"
    ).status_code == 403


def test_revoked_link_is_denied_but_files_are_kept(client, tmp_path):
    from app.crypto import tenant_hash

    token = _token(client, "alice@example.com")
    result = client.post("/webhook/gmail-attachments", json=_payload(),
                         headers={"Authorization": f"Bearer {token}"}).json()
    path = _url_path(result["downloadUrl"])
    dl_id = result["downloadId"]

    assert client.get(path).status_code == 200
    rev = client.post(f"/api/downloads/{quote(dl_id, safe='')}/revoke",
                      headers={"Authorization": f"Bearer {token}"})
    assert rev.status_code == 200, rev.text
    assert rev.json() == {"revoked": dl_id}
    assert client.get(path).status_code == 403

    tenant = tenant_hash("alice@example.com")
    assert (tmp_path / "users" / tenant / dl_id).is_dir()


def test_owner_can_revoke_via_session(client):
    token = _token(client, "alice@example.com")
    dl_id = client.post("/webhook/gmail-attachments", json=_payload(),
                        headers={"Authorization": f"Bearer {token}"}).json()["downloadId"]
    # Browser path: GET /login sets the CSRF cookie, the form posts it back.
    import re

    page = client.get("/login")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    login = client.post("/login", data={"token": token, "csrf_token": csrf},
                        follow_redirects=False)
    assert login.status_code == 303
    rev = client.post(f"/api/downloads/{quote(dl_id, safe='')}/revoke")
    assert rev.status_code == 200, rev.text


def test_owner_notification_recipient(client, monkeypatch):
    import app.main as main_mod

    sent = []
    monkeypatch.setattr(main_mod, "send_download_email", lambda *args, **kwargs: sent.append(args) or True)
    token = _token(client, "registered-owner@example.com")
    payload = _payload()
    payload["from"] = "Spoof <attacker@evil.example>"
    r = client.post("/webhook/gmail-attachments", json=payload,
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    assert len(sent) == 1
    assert sent[0][0] == "registered-owner@example.com"
    assert sent[0][1] == payload["subject"]
    assert sent[0][3] == r.json()["zipSize"]
    assert sent[0][4] == r.json()["attachmentCount"]


def test_notify_email_override_and_owner_fallback(client, monkeypatch):
    import app.main as main_mod

    sent = []
    monkeypatch.setattr(main_mod, "send_download_email", lambda *args, **kwargs: sent.append(args) or True)
    token = _token(client, "owner@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    explicit = _payload()
    explicit["notifyEmail"] = "notify@other.example"
    assert client.post("/webhook/gmail-attachments", json=explicit,
                       headers=headers).status_code == 200
    assert sent[-1][0] == "notify@other.example"

    fallback = _payload()
    fallback["messageId"] = "m0987654321"
    assert client.post("/webhook/gmail-attachments", json=fallback,
                       headers=headers).status_code == 200
    assert sent[-1][0] == "owner@example.com"


def test_revoked_user_cannot_use_token(client):
    import app.users as users_mod

    token = _token(client, "alice@example.com")
    users_mod.user_store.revoke_user("alice@example.com")
    r = client.post("/webhook/gmail-attachments", json=_payload(),
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_bad_token_rejected(client):
    assert client.post("/webhook/gmail-attachments", json=_payload(),
                       headers={"Authorization": "Bearer nope"}).status_code == 401


def test_admin_revoke_user_blocks_all_access(client):
    token = _token(client, "alice@example.com")
    admin = {"Authorization": "Bearer admin-secret"}

    r = client.post("/admin/users/alice@example.com/revoke", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json() == {"revoked": "alice@example.com"}

    assert client.post("/webhook/gmail-attachments", json=_payload(),
                       headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get("/api/downloads",
                      headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.post("/login", data={"token": token},
                       headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert any(u["revoked"] for u in client.get("/admin/users", headers=admin).json())


def test_admin_rotate_token_invalidates_old_token(client):
    old = _token(client, "alice@example.com")
    admin = {"Authorization": "Bearer admin-secret"}

    r = client.post("/admin/users/alice@example.com/rotate-token", headers=admin)
    assert r.status_code == 200, r.text
    new = r.json()["token"]
    assert new and new != old

    assert client.post("/webhook/gmail-attachments", json=_payload(),
                       headers={"Authorization": f"Bearer {old}"}).status_code == 401
    assert client.post("/webhook/gmail-attachments", json=_payload(),
                       headers={"Authorization": f"Bearer {new}"}).status_code == 200


def test_admin_revoke_unknown_user_is_404(client):
    admin = {"Authorization": "Bearer admin-secret"}
    assert client.post("/admin/users/nobody@example.com/revoke",
                       headers=admin).status_code == 404
    assert client.post("/admin/users/nobody@example.com/rotate-token",
                       headers=admin).status_code == 404


def test_admin_rejects_non_email_user_ids(client):
    admin = {"Authorization": "Bearer admin-secret"}
    for bad in ("not-an-email", "a|b@example.com", "alice@nodot", ""):
        r = client.post("/admin/users", json={"user_id": bad}, headers=admin)
        assert r.status_code == 422, (bad, r.text)
    r = client.post("/admin/users", json={"user_id": " Alice@Example.COM "},
                    headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["user_id"] == "alice@example.com"


def test_admin_non_ascii_bearer_is_403_not_500(client):
    r = client.post("/admin/users", json={"user_id": "alice@example.com"},
                    headers={"Authorization": b"Bearer caf\xc3\xa9-token"})
    assert r.status_code == 403


def test_webhook_retry_is_idempotent_and_emails_once(client, monkeypatch):
    import app.main as main_mod

    sent = []
    monkeypatch.setattr(main_mod, "send_download_email",
                        lambda *args, **kwargs: sent.append(args) or True)
    token = _token(client, "alice@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    first = client.post("/webhook/gmail-attachments", json=_payload(), headers=headers)
    second = client.post("/webhook/gmail-attachments", json=_payload(), headers=headers)
    assert first.status_code == second.status_code == 200
    assert second.json()["downloadId"] == first.json()["downloadId"]
    assert second.json()["duplicate"] is True
    assert first.json()["attachmentBytes"] == len(b"hello")
    assert len(sent) == 1
    downloads = client.get("/api/downloads", headers=headers).json()
    assert len(downloads) == 1
    assert downloads[0]["attachment_bytes"] == len(b"hello")


def test_failed_notification_is_queued_and_retried(client, monkeypatch, tmp_path):
    import app.main as main_mod
    from app.storage import pending_notifications

    monkeypatch.setattr(main_mod, "send_download_email", lambda *a, **k: False)
    token = _token(client, "alice@example.com")
    r = client.post("/webhook/gmail-attachments", json=_payload(),
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    assert r.json()["notificationQueued"] is True
    pending = pending_notifications()
    assert len(pending) == 1
    assert pending[0]["download_id"] == r.json()["downloadId"]
    # The signed URL (a bearer credential) is not persisted in the outbox.
    # Outbox is encrypted: download_id (embeds subject) not plaintext.
    assert not (tmp_path / "notification-outbox.json").exists()
    outbox_raw = (tmp_path / "notification-outbox.json.enc").read_bytes()
    assert outbox_raw.startswith(b"GLEANER-v1:")
    assert b"sig=" not in outbox_raw and b"/download/" not in outbox_raw
    assert r.json()["downloadId"].encode() not in outbox_raw

    sent = []
    monkeypatch.setattr(main_mod, "send_download_email",
                        lambda *args, **kwargs: sent.append(args) or True)
    assert main_mod._retry_pending_notifications() == 1
    assert sent[0][0] == "alice@example.com"
    assert pending_notifications() == []


def test_webhook_rejects_invalid_base64(client):
    token = _token(client, "alice@example.com")
    payload = _payload()
    payload["attachments"][0]["base64Data"] = "aGVsbG8*invalid*"
    r = client.post("/webhook/gmail-attachments", json=payload,
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 400
    assert client.get("/api/downloads",
                      headers={"Authorization": f"Bearer {token}"}).json() == []


def test_login_csrf_cannot_be_bypassed_by_omitting_field(client):
    import re

    token = _token(client, "alice@example.com")
    # No CSRF cookie/field and no Authorization header: rejected even with a
    # valid token (this is the login-CSRF shape).
    assert client.post("/login", data={"token": token},
                       follow_redirects=False).status_code == 403
    # Browser flow: GET sets the cookie, the hidden field must match it.
    page = client.get("/login")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    # Missing field: rejected.
    assert client.post("/login", data={"token": token},
                       follow_redirects=False).status_code == 403
    # Mismatched field value with the valid cookie: also rejected, so the
    # cookie-to-field comparison itself is exercised.
    page = client.get("/login")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    assert csrf
    assert client.post(
        "/login", data={"token": token, "csrf_token": "wrong-" + csrf},
        follow_redirects=False,
    ).status_code == 403
    # That 403 rotated the login CSRF cookie; fetch a fresh pair.
    page = client.get("/login")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    r = client.post("/login", data={"token": token, "csrf_token": csrf},
                    follow_redirects=False)
    assert r.status_code == 303
    # Non-browser token-only path via the Authorization header still works.
    r = client.post("/login", data={"token": token},
                    headers={"Authorization": f"Bearer {token}"},
                    follow_redirects=False)
    assert r.status_code == 303


def test_security_headers_present(client):
    r = client.get("/login")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    # Material Web + icon font are self-hosted: no third-party origins.
    assert "script-src 'self';" in csp
    assert "esm.sh" not in csp
    assert "googleapis.com" not in csp and "gstatic.com" not in csp
    assert "frame-ancestors 'none'" in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["x-frame-options"] == "DENY"


def test_emailer_mock_mode_never_logs_signed_url(client, monkeypatch, capsys):
    import app.emailer as emailer

    monkeypatch.setattr(emailer.settings, "SMTP_HOST", "")
    url = "http://localhost:8000/download/abc/item?exp=1&sig=secret"
    assert emailer.send_download_email("alice@example.com", "Hi", url, 10, 1) is True
    out = capsys.readouterr().out
    assert "alice@example.com" in out
    assert url not in out and "sig=secret" not in out


def test_emailer_unset_host_and_plaintext_credentials_fail(client, monkeypatch):
    import app.emailer as emailer

    monkeypatch.setattr(emailer.settings, "SMTP_HOST", None)
    assert emailer.send_download_email("a@example.com", "Hi", "http://x", 1, 1) is False

    # Credentials must never go over a plaintext connection.
    monkeypatch.setattr(emailer.settings, "SMTP_HOST", "localhost")
    monkeypatch.setattr(emailer.settings, "SMTP_FROM", "gleaner@example.org")
    monkeypatch.setattr(emailer.settings, "SMTP_USER", "user")
    monkeypatch.setattr(emailer.settings, "SMTP_PASSWORD", "pass")
    monkeypatch.setattr(emailer.settings, "SMTP_TLS", False)

    def forbidden(*args, **kwargs):
        raise AssertionError("SMTP must not be contacted")

    monkeypatch.setattr(emailer.smtplib, "SMTP", forbidden)
    assert emailer.send_download_email("a@example.com", "Hi", "http://x", 1, 1) is False


def test_emailer_starttls_uses_verifying_context(client, monkeypatch):
    import ssl

    import app.emailer as emailer

    calls = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            calls["host"] = host

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context=None):
            calls["context"] = context

        def login(self, user, password):
            calls["login"] = (user, password)

        def send_message(self, msg):
            calls["sent"] = msg["To"]

    monkeypatch.setattr(emailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(emailer.settings, "SMTP_HOST", "localhost")
    monkeypatch.setattr(emailer.settings, "SMTP_FROM", "gleaner@example.org")
    monkeypatch.setattr(emailer.settings, "SMTP_USER", "user")
    monkeypatch.setattr(emailer.settings, "SMTP_PASSWORD", "pass")
    monkeypatch.setattr(emailer.settings, "SMTP_TLS", True)
    assert emailer.send_download_email("a@example.com", "Hi", "http://x", 1, 1) is True
    assert calls["host"] == "localhost"  # localhost is a real relay attempt
    assert isinstance(calls["context"], ssl.SSLContext)
    assert calls["context"].verify_mode == ssl.CERT_REQUIRED
    assert calls["login"] == ("user", "pass")
    assert calls["sent"] == "a@example.com"


def test_vendored_frontend_assets_served(client):
    # Self-hosted Material Web bundle + icon font (Cubic #10): served from
    # /static/vendor/, and pages reference no CDN origins.
    bundle = client.get("/static/vendor/material-web.js")
    assert bundle.status_code == 200
    assert len(bundle.content) > 50_000
    assert b"esm.sh" not in bundle.content
    font = client.get("/static/vendor/material-symbols-outlined.woff2")
    assert font.status_code == 200
    assert font.content[:4] == b"wOF2"
    page = client.get("/login")
    assert "esm.sh" not in page.text
    assert "fonts.googleapis.com" not in page.text
    assert "fonts.gstatic.com" not in page.text


def test_concurrent_retry_passes_send_notification_once(client, monkeypatch):
    import threading

    import app.main as main_mod
    from app.storage import pending_notifications

    monkeypatch.setattr(main_mod, "send_download_email", lambda *a, **k: False)
    token = _token(client, "alice@example.com")
    r = client.post("/webhook/gmail-attachments", json=_payload(),
                    headers={"Authorization": f"Bearer {token}"})
    assert r.json()["notificationQueued"] is True
    assert len(pending_notifications()) == 1

    sent = []
    started = threading.Event()
    release = threading.Event()

    def slow_send(*args, **kwargs):
        sent.append(args)
        started.set()
        release.wait(timeout=5)
        return True

    monkeypatch.setattr(main_mod, "send_download_email", slow_send)
    first = threading.Thread(target=main_mod._retry_pending_notifications)
    first.start()
    assert started.wait(timeout=5)
    # Second pass while the first is mid-send must not send again.
    assert main_mod._retry_pending_notifications() == 0
    release.set()
    first.join(timeout=5)
    assert len(sent) == 1
    assert pending_notifications() == []
