"""original .eml backup + GET /api/eml/{download_id} rollback."""
import base64

from app.storage import WebhookPayload, read_eml, save_email


def _token(client, email):
    r = client.post("/admin/users", json={"user_id": email},
                    headers={"Authorization": "Bearer admin-secret"})
    return r.json()["token"]


def _payload(eml=None):
    p = {
        "threadId": "t1", "messageId": "m1234567890", "subject": "Hallo",
        "from": "Alice <alice@example.com>", "date": "2026-01-02T10:00:00Z",
        "attachments": [{"filename": "a.txt", "mimeType": "text/plain", "base64Data": "aGVsbG8="}],
    }
    if eml is not None:
        p["emlBase64"] = eml
    return p


def test_eml_base64_stores_original_and_marks_eml_stored(client):
    token = _token(client, "alice@example.com")
    raw = b"From: a@x\r\nSubject: hi\r\n\r\nbody"
    eml = base64.b64encode(raw).decode("ascii")
    r = client.post("/webhook/gmail-attachments", json=_payload(eml),
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    dl = r.json()["downloadId"]
    # rollback endpoint returns the original .eml
    g = client.get(f"/api/eml/{dl}", headers={"Authorization": f"Bearer {token}"})
    assert g.status_code == 200, g.text
    assert g.content == raw
    assert g.headers["content-type"].startswith("message/rfc822")


def test_eml_rollback_requires_auth(client):
    assert client.get("/api/eml/x").status_code == 401


def test_eml_rollback_404_without_eml(client):
    token = _token(client, "alice@example.com")
    r = client.post("/webhook/gmail-attachments", json=_payload(),
                    headers={"Authorization": f"Bearer {token}"})
    dl = r.json()["downloadId"]
    g = client.get(f"/api/eml/{dl}", headers={"Authorization": f"Bearer {token}"})
    assert g.status_code == 404
