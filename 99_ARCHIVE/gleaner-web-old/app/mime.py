"""Parse RFC 822 messages into webhook payloads and rebuild them without attachments.

Uses only the Python standard library. The rebuilding logic mirrors
AttachmentCleaner's stripAttachmentsFromRaw_: text parts survive, attachments
are dropped, a download note is inserted and threading headers are preserved.
"""
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html import escape as html_escape

from .storage import AttachmentIn, WebhookPayload

_HEADERS = ("Message-ID", "In-Reply-To", "References", "From", "To",
            "Cc", "Reply-To", "Subject", "Date")


@dataclass
class ParsedMessage:
    payload: WebhookPayload
    body_text: str
    body_html: str | None
    headers: dict[str, str]


def _header(msg, name: str, fallback: str = "") -> str:
    value = msg.get(name)
    return str(value).strip() if value else fallback


def _iso_date(msg) -> str:
    """Convert a mail Date header to ISO-8601 (what storage._folder_name expects)."""
    raw = msg.get("Date")
    if raw:
        try:
            dt = parsedate_to_datetime(str(raw))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except (TypeError, ValueError, IndexError):
            pass
    return datetime.now(timezone.utc).isoformat()


def _part_text(part) -> str:
    data = part.get_payload(decode=True)
    if data is None:
        content = part.get_payload()
        return content if isinstance(content, str) else ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _is_attachment(part) -> bool:
    if part.is_multipart() or not part.get_filename():
        return False
    disposition = (part.get("Content-Disposition") or "").lower()
    # Inline images with a filename belong to the HTML body: leave them alone.
    return "attachment" in disposition or not disposition


def parse_message(raw: bytes, message_id: str, thread_id: str,
                  min_attachment_bytes: int = 0) -> ParsedMessage | None:
    """Return a payload for a message with at least one qualifying attachment.

    Returns None when the message has no attachments meeting the size floor.
    """
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    attachments: list[AttachmentIn] = []
    body_text, body_html = "", None

    if msg.is_multipart():
        for part in msg.walk():
            if _is_attachment(part):
                data = part.get_payload(decode=True) or b""
                if len(data) < min_attachment_bytes:
                    continue
                attachments.append(AttachmentIn(
                    filename=str(part.get_filename()) or "bijlage",
                    mimeType=part.get_content_type(),
                    base64Data=base64.b64encode(data).decode("ascii"),
                ))
                continue
            if part.is_multipart():
                continue
            ctype = part.get_content_type()
            if ctype == "text/plain" and not body_text:
                body_text = _part_text(part)
            elif ctype == "text/html" and not body_html:
                body_html = _part_text(part)
    elif not msg.get_filename():
        body_text = _part_text(msg)

    if not attachments:
        return None

    payload = WebhookPayload(
        threadId=thread_id,
        messageId=message_id,
        subject=_header(msg, "Subject") or "geen-onderwerp",
        **{"from": _header(msg, "From", "unknown@example.com")},
        date=_iso_date(msg),
        attachments=attachments,
    )
    headers = {name: _header(msg, name) for name in _HEADERS}
    return ParsedMessage(payload=payload, body_text=body_text,
                         body_html=body_html, headers=headers)


def rewrite_without_attachments(parsed: ParsedMessage,
                                download_url: str | None = None) -> bytes:
    """Build a new RFC 822 message with the same headers but no attachments."""
    new = EmailMessage()
    for name in _HEADERS:
        value = parsed.headers.get(name)
        if value:
            new[name] = value

    note = ""
    if download_url:
        note = ("De bijlagen zijn uit deze mail gehaald en staan veilig in Gleaner.\n"
                f"Download ze hier: {download_url}\n")

    text = f"{note}\n{parsed.body_text}" if note and parsed.body_text else (note or parsed.body_text)
    new.set_content(text or "(bijlagen verwijderd)")

    if parsed.body_html:
        html = parsed.body_html
        if download_url:
            html = ('<p>De bijlagen zijn uit deze mail gehaald en staan veilig in '
                    f'Gleaner. <a href="{html_escape(download_url, quote=True)}">'
                    'Download ze hier</a>.</p>') + html
        new.add_alternative(html, subtype="html")

    return new.as_bytes(policy=policy.SMTP)
