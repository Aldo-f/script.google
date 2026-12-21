"""Production beta: landing, demo, waitlist, support FAB, terms/status."""


def test_anonymous_root_is_landing_nl_en(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Gmail vol?" in r.text and "maak 5 GB vrij" in r.text
    assert "supportFab" in r.text and "/demo" in r.text
    r = client.get("/?lang=en")
    assert "Gmail full?" in r.text


def test_demo_and_terms_status(client):
    assert "verzonnen mailbox" in client.get("/demo").text
    assert "pretend mailbox" in client.get("/demo?lang=en").text
    assert "as-is" in client.get("/terms").text
    assert "online" in client.get("/status").text


def test_waitlist_encrypted_and_validated(client):
    r = client.post("/api/waitlist",
                    json={"email": "Test@Example.com", "gmail_full": "95-100%"})
    assert r.status_code == 200 and r.json()["ok"]
    from app.public_store import list_waitlist
    rows = list_waitlist()
    assert rows[0]["email"] == "test@example.com"
    # plaintext email must not sit in the stored file
    from app.config import settings
    raw = (settings.STORAGE_ROOT / "public" / "waitlist.enc").read_bytes()
    assert b"test@example.com" not in raw
    assert client.post("/api/waitlist",
                       json={"email": "nope"}).status_code == 422


def test_support_mail_and_audit_no_content(client, monkeypatch):
    sent = {}
    import app.routers.public as pub

    def fake(ticket, cat, email, msg):
        sent.update(ticket=ticket, cat=cat, email=email, msg=msg)
        return True
    monkeypatch.setattr(pub, "send_support_email", fake)
    r = client.post("/api/support", json={
        "category": "bug", "email": "a@example.com",
        "message": "Sync knop doet niets op mijn telefoon"})
    assert r.status_code == 200
    tid = r.json()["ticket_id"]
    assert sent["ticket"] == tid and "Sync knop" in sent["msg"]
    from app.config import settings
    audit = (settings.STORAGE_ROOT / "public" /
             "support-audit.json").read_text()
    assert tid in audit and "Sync knop" not in audit
    assert "a@example.com" not in audit


def test_support_honeypot_and_validation(client):
    r = client.post("/api/support", json={
        "message": "spam spam spam", "website": "http://x"})
    assert r.status_code == 200
    assert client.post("/api/support",
                       json={"message": "hi"}).status_code == 422


def test_login_explains_before_google(client):
    r = client.get("/login")
    assert "gmail.modify" in r.text and "unverified app" in r.text
    assert "supportFab" in r.text


def test_static_material_vendored(client):
    r = client.get("/static/vendor/material-web.js")
    assert r.status_code == 200 and len(r.content) > 10000
