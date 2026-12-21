"""MIME parsing, size filtering and attachment stripping."""
import base64
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

from app.mime import parse_message, rewrite_without_attachments


def _email(attachment=b"x" * 2048, filename="groot.zip", subject="Test onderwerp"):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = "Alice <alice@example.com>"
    msg["To"] = "bob@example.com"
    msg["Date"] = "Tue, 20 Jan 2026 10:00:00 +0100"
    msg["Message-ID"] = "<abc123@example.com>"
    msg["In-Reply-To"] = "<previous@example.com>"
    msg["References"] = "<previous@example.com>"
    msg.set_content("Hallo, hier is de mailtekst.")
    msg.add_attachment(attachment, maintype="application",
                       subtype="octet-stream", filename=filename)
    return msg.as_bytes()


def test_parse_message_extracts_payload():
    raw = _email()
    parsed = parse_message(raw, message_id="gid123", thread_id="tid123")
    assert parsed is not None
    assert parsed.payload.subject == "Test onderwerp"
    assert parsed.payload.from_ == "Alice <alice@example.com>"
    assert parsed.payload.messageId == "gid123"
    assert parsed.payload.threadId == "tid123"
    assert parsed.payload.date.startswith("2026-01-20T10:00:00")
    assert len(parsed.payload.attachments) == 1
    assert parsed.payload.attachments[0].filename == "groot.zip"
    assert base64.b64decode(parsed.payload.attachments[0].base64Data) == b"x" * 2048
    assert "Hallo, hier is de mailtekst." in parsed.body_text
    assert parsed.headers["In-Reply-To"] == "<previous@example.com>"


def test_parse_message_applies_size_floor():
    raw = _email(attachment=b"klein")
    assert parse_message(raw, "m", "t", min_attachment_bytes=100) is None
    assert parse_message(raw, "m", "t", min_attachment_bytes=1) is not None


def test_rewrite_removes_attachments_and_keeps_thread_headers():
    parsed = parse_message(_email(), message_id="gid", thread_id="tid")
    rewritten = rewrite_without_attachments(parsed, "https://example.test/download/1")
    msg = BytesParser(policy=policy.default).parsebytes(rewritten)
    assert msg["Message-ID"] == "<abc123@example.com>"
    assert msg["In-Reply-To"] == "<previous@example.com>"
    assert msg["References"] == "<previous@example.com>"
    assert msg["Subject"] == "Test onderwerp"
    assert b"groot.zip" not in rewritten
    assert b"https://example.test/download/1" in rewritten
    assert b"Hallo, hier is de mailtekst." in rewritten
    parts = list(msg.walk())
    assert all(p.get_filename() is None for p in parts)


def test_rewrite_handles_unicode_subject():
    raw = _email(subject="Factuur € 100 — ümlaut")
    parsed = parse_message(raw, "m", "t")
    rewritten = rewrite_without_attachments(parsed)
    msg = BytesParser(policy=policy.default).parsebytes(rewritten)
    assert str(msg["Subject"]) == "Factuur € 100 — ümlaut"


def test_plain_non_multipart_without_attachment_is_skipped():
    msg = EmailMessage()
    msg["Subject"] = "Geen bijlage"
    msg.set_content("Alleen tekst")
    assert parse_message(msg.as_bytes(), "m", "t") is None
