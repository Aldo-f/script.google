"""Regressions for the 2026-12-15 incidents and the improvement plan."""
import base64
import time
import urllib.parse
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

import httpx
import pytest


def _raw_with_inline_and_small():
    msg = EmailMessage()
    msg["Subject"] = "Foto en bijlage"
    msg["From"] = "Alice <alice@example.com>"
    msg["To"] = "bob@example.com"
    msg["Date"] = "Tue, 20 Jan 2026 10:00:00 +0100"
    msg["Message-ID"] = "<keep@example.com>"
    msg.set_content("Volledige oorspronkelijke tekst.")
    msg.add_alternative("<html><body><p>HTML tekst</p>"
                        "<img src='cid:foto1'></body></html>", subtype="html")
    msg.get_payload()[1].add_related(b"\x89PNG-inline", maintype="image",
                                     subtype="png", cid="<foto1>",
                                     filename="foto.png")
    msg.add_attachment(b"klein", maintype="text", subtype="plain",
                       filename="klein.txt")
    msg.add_attachment(b"x" * 4096, maintype="application",
                       subtype="octet-stream", filename="groot.zip")
    return msg.as_bytes()


def test_note_at_bottom_full_text_inline_and_small_kept():
    from app.mime import parse_message, rewrite_without_attachments
    parsed = parse_message(_raw_with_inline_and_small(), "m1", "t1",
                           min_attachment_bytes=1024)
    assert parsed is not None
    assert [a.filename for a in parsed.payload.attachments] == ["groot.zip"]
    rewritten = rewrite_without_attachments(parsed, "https://example.test/dl")
    msg = BytesParser(policy=policy.default).parsebytes(rewritten)
    filenames = [p.get_filename() for p in msg.walk() if p.get_filename()]
    assert "groot.zip" not in filenames
    assert "foto.png" in filenames       # inline kept
    assert "klein.txt" in filenames      # unarchived small attachment kept
    text = next(p.get_content() for p in msg.walk()
                if p.get_content_type() == "text/plain")
    assert text.index("Volledige oorspronkelijke tekst.") < text.index("Gleaner")
    assert "Download ze hier: https://example.test/dl" in text
    html = next(p.get_content() for p in msg.walk()
                if p.get_content_type() == "text/html")
    assert html.index("HTML tekst") < html.index("Gleaner")


def test_insert_uses_date_header(client, monkeypatch):
    import app.gmail_service as gs
    from app.google_tokens import google_token_store
    google_token_store.save("alice@example.com", "r")
    calls = []

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, data=None, **k):
            return httpx.Response(200, json={"access_token": "a"},
                                  request=httpx.Request("POST", url))

        def request(self, method, url, **k):
            calls.append((method, url, k))
            return httpx.Response(200, json={"id": "new"},
                                  request=httpx.Request(method, url))

    monkeypatch.setattr(gs.httpx, "Client", FakeClient)
    gs.GmailService("alice@example.com").insert_rewritten(b"raw", ["L"], "t")
    assert calls[-1][2]["params"] == {"internalDateSource": "dateHeader"}


def test_forbidden_service_disabled_message(client, monkeypatch):
    import app.gmail_service as gs
    svc = gs.GmailService("alice@example.com")
    svc._access_token = "a"
    body = '{"error":{"status":"PERMISSION_DENIED","details":[{"reason":"SERVICE_DISABLED","metadata":{"consumer":"projects/1097131489283"}}]}}'
    resp = httpx.Response(403, text=body,
                          request=httpx.Request("GET", "https://gmail.googleapis.com/x"))
    monkeypatch.setattr(httpx.Client, "request", lambda self, *a, **k: resp)
    with pytest.raises(gs.GmailForbidden) as exc:
        svc.get_or_create_label()
    assert "Gmail API staat uit" in str(exc.value)
    assert "1097131489283" in str(exc.value)


def test_rate_limited(client, monkeypatch):
    import app.gmail_service as gs
    svc = gs.GmailService("alice@example.com")
    svc._access_token = "a"
    resp = httpx.Response(429, text="quota",
                          request=httpx.Request("GET", "https://gmail.googleapis.com/x"))
    monkeypatch.setattr(httpx.Client, "request", lambda self, *a, **k: resp)
    with pytest.raises(gs.GmailRateLimited):
        svc.search("q", 1)


def _session_cookie(user="alice@example.com"):
    from app.auth import SESSION_COOKIE, sign_session
    return {SESSION_COOKIE: sign_session(user, int(time.time()) + 3600)}


def _save_one(client):
    from app.storage import WebhookPayload, save_email
    payload = WebhookPayload(
        threadId="t1", messageId="m-lib", subject="Factuur <script>",
        **{"from": "Alice <alice@example.com>"}, to="bob@example.com",
        rfc822MessageId="<lib@example.com>", date="2026-01-02T10:00:00Z",
        attachments=[{"filename": "factuur.pdf", "mimeType": "application/pdf",
                      "base64Data": base64.b64encode(b"%PDF-x").decode()}],
        emlBase64=base64.b64encode(
            b"Subject: Factuur\r\nFrom: Alice <alice@example.com>\r\n"
            b"To: bob@example.com\r\nDate: Fri, 2 Jan 2026 10:00:00 +0100\r\n"
            b"Message-ID: <lib@example.com>\r\n\r\nTekst\r\n").decode())
    return save_email("alice@example.com", payload)


def test_library_search_revoke_rotate_delete(client):
    saved = _save_one(client)
    cookies = _session_cookie()
    r = client.get("/api/library?q=factuur", cookies=cookies)
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["gmail_url"].endswith("rfc822msgid%3A%3Clib%40example.com%3E")
    # other tenant sees nothing (IDOR)
    r2 = client.get("/api/library", cookies=_session_cookie("bob@example.com"))
    assert r2.json()["items"] == []
    # revoke -> 410 on signed link
    url = item["download_url"]
    path = urllib.parse.urlparse(url).path + "?" + urllib.parse.urlparse(url).query
    assert client.get(path).status_code == 200
    client.post(f"/api/library/{saved.download_id}/revoke", cookies=cookies)
    assert client.get(path).status_code == 410
    # rotate -> new link works, old stays dead
    rotated = client.post(f"/api/library/{saved.download_id}/rotate-link",
                          cookies=cookies).json()["download_url"]
    new_path = urllib.parse.urlparse(rotated).path + "?" + urllib.parse.urlparse(rotated).query
    assert client.get(new_path).status_code == 200
    assert client.get(path).status_code == 403
    # mail view + export + delete
    mail = client.get(f"/api/library/{saved.download_id}/mail", cookies=cookies)
    assert mail.json()["body_text"].strip() == "Tekst"
    assert client.get("/api/export", cookies=cookies).json()["items"]
    assert client.delete(f"/api/library/{saved.download_id}",
                         cookies=cookies).status_code == 200
    assert client.get(new_path).status_code == 404


def test_health_version_and_headers(client):
    r = client.get("/health")
    assert r.json()["version"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "no-referrer" in r.headers["referrer-policy"]
    assert client.get("/privacy").status_code == 200


def test_candidate_selection_goal_and_sort():
    from app.sync import _select, candidate_summary
    cands = [
        {"id": "a", "size": 100, "internal_date": 3000, "from": "x@y"},
        {"id": "b", "size": 500, "internal_date": 1000, "from": "x@y"},
        {"id": "c", "size": 200, "internal_date": 2000, "from": "z@y"},
    ]
    assert [c["id"] for c in _select(cands, "oldest", 2)] == ["b", "c"]
    assert [c["id"] for c in _select(cands, "largest", 2)] == ["b", "c"]
    assert [c["id"] for c in _select(cands, "oldest", 50, goal_bytes=550)] == ["b", "c"]
    summary = candidate_summary(cands)
    assert summary["count"] == 3 and summary["total_bytes"] == 800


def test_summary_only_to_owner_no_link():
    from app import emailer
    sent = {}
    orig = emailer._send
    emailer._send = lambda to, subject, text, html: sent.update(
        to=to, subject=subject, text=text) or True
    try:
        emailer.send_run_summary("owner@example.com", 2, 1, 0, 1024)
    finally:
        emailer._send = orig
    assert sent["to"] == "owner@example.com"
    assert "alleen naar jou" in sent["text"]
    assert "http" not in sent["text"]


def test_backup_restore_roundtrip(tmp_path):
    import importlib.util
    import pathlib
    spec = importlib.util.spec_from_file_location(
        "backup_storage", pathlib.Path("scripts/backup_storage.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src = tmp_path / "src"; (src / "users" / "abc").mkdir(parents=True)
    (src / "users" / "abc" / "meta.json.enc").write_bytes(b"ciphertext")
    archive = tmp_path / "backup.tgz"
    assert mod.backup(src, archive)["files"] == 1
    dest = tmp_path / "dst"
    assert mod.restore(archive, dest)["restored"] == 1
    assert (dest / "users" / "abc" / "meta.json.enc").read_bytes() == b"ciphertext"
