"""Signed download links: expiry and legacy compatibility."""
import time
import urllib.parse


def _payload():
    return {
        "threadId": "t1",
        "messageId": "m-download-test",
        "subject": "Hallo",
        "from": "Alice <alice@example.com>",
        "date": "2026-01-02T10:00:00Z",
        "attachments": [{"filename": "a.txt", "mimeType": "text/plain",
                         "base64Data": "aGVsbG8="}],
    }


def test_download_url_carries_expiry(client):
    from app.crypto import tenant_hash
    from app.deps import download_url, verify_download

    tenant = tenant_hash("alice@example.com")
    url = download_url(tenant, "some-id")
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert "sig" in query and "exp" in query
    assert verify_download(tenant, "some-id", query["sig"][0], int(query["exp"][0]))
    assert int(query["exp"][0]) > time.time()


def test_expired_signature_is_rejected(client):
    from app.crypto import tenant_hash
    from app.deps import sign_download, verify_download

    tenant = tenant_hash("alice@example.com")
    past = int(time.time()) - 60
    assert not verify_download(tenant, "some-id", sign_download(tenant, "some-id", past), past)


def test_legacy_links_without_exp_still_verify(client):
    import hashlib
    import hmac

    from app.config import settings
    from app.crypto import tenant_hash
    from app.deps import verify_download

    tenant = tenant_hash("alice@example.com")
    legacy = hmac.new(settings.SIGNING_SECRET.encode(), f"{tenant}:some-id".encode(),
                      hashlib.sha256).hexdigest()[:32]
    assert verify_download(tenant, "some-id", legacy)
    assert not verify_download(tenant, "some-id", "deadbeef")


def test_expired_download_route_returns_403(client):
    from app.crypto import tenant_hash
    from app.deps import sign_download

    r = client.post("/admin/users", json={"user_id": "alice@example.com"},
                    headers={"Authorization": "Bearer admin-secret"})
    token = r.json()["token"]
    saved = client.post("/webhook/gmail-attachments", json=_payload(),
                        headers={"Authorization": f"Bearer {token}"}).json()
    tenant = tenant_hash("alice@example.com")
    past = int(time.time()) - 60
    sig = sign_download(tenant, saved["downloadId"], past)
    path = f"/download/{tenant}/{saved['downloadId']}?sig={sig}&exp={past}"
    assert client.get(path).status_code == 403
