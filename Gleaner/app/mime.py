"""Parse RFC 822 messages and rebuild them without archived attachments.

Fidelity rule (2026-12-16): the rewritten copy is the original message with
only the archived attachment parts removed. Every other part — all text and
HTML parts, inline images, calendar invites, nested multiparts and small
attachments that were not archived — stays exactly where it was. The download
note is appended at the end of the text and HTML bodies, never prepended.
Rewriting breaks DKIM signatures of received mail; that is inherent.
"""
import base64
import copy
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html import escape as html_escape

from .storage import AttachmentIn, WebhookPayload

_HEADERS = ("Message-ID", "In-Reply-To", "References", "From", "To",
            "Cc", "Reply-To", "Subject", "Date")

NOTE_TEXT = "— Bijlagen uit deze mail zijn verplaatst naar Gleaner."


def download_note(count: int, total_bytes: int, url: str) -> str:
    mb = total_bytes / (1024 * 1024)
    return (f"{NOTE_TEXT} Download ze hier: {url}\n"
            f"({count} bijlage{'n' if count != 1 else ''}, {mb:.2f} MB)")


@dataclass
class ParsedMessage:
    payload: WebhookPayload
    body_text: str
    body_html: str | None
    headers: dict[str, str]
    raw: bytes = b""
    archived_part_indexes: list[int] = field(default_factory=list)
    already_processed: bool = False


def _header(msg, name: str, fallback: str = "") -> str:
    value = msg.get(name)
    return str(value).strip() if value else fallback


def _iso_date(msg) -> str:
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
    return "attachment" in disposition or not disposition


def parse_message(raw: bytes, message_id: str, thread_id: str,
                  min_attachment_bytes: int = 0) -> ParsedMessage | None:
    """Return a payload for a message with at least one qualifying attachment."""
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    attachments: list[AttachmentIn] = []
    archived_indexes: list[int] = []
    text_parts: list[str] = []
    html_parts: list[str] = []
    leaf_index = -1
    for part in msg.walk():
        if part.is_multipart():
            continue
        leaf_index += 1
        if _is_attachment(part):
            data = part.get_payload(decode=True) or b""
            if len(data) < min_attachment_bytes:
                continue
            attachments.append(AttachmentIn(
                filename=str(part.get_filename()) or "bijlage",
                mimeType=part.get_content_type(),
                base64Data=base64.b64encode(data).decode("ascii"),
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            ))
            archived_indexes.append(leaf_index)
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain":
            text_parts.append(_part_text(part))
        elif ctype == "text/html":
            html_parts.append(_part_text(part))
    if not attachments:
        return None
    body_text = "\n".join(text_parts)
    body_html = "\n".join(html_parts) or None
    already = NOTE_TEXT in body_text or "staan veilig in Gleaner" in body_text
    payload = WebhookPayload(
        threadId=thread_id,
        messageId=message_id,
        subject=_header(msg, "Subject") or "geen-onderwerp",
        **{"from": _header(msg, "From", "unknown@example.com")},
        to=_header(msg, "To"),
        cc=_header(msg, "Cc"),
        rfc822MessageId=_header(msg, "Message-ID"),
        date=_iso_date(msg),
        attachments=attachments,
    )
    headers = {name: _header(msg, name) for name in _HEADERS}
    return ParsedMessage(payload=payload, body_text=body_text,
                         body_html=body_html, headers=headers, raw=raw,
                         archived_part_indexes=archived_indexes,
                         already_processed=already)


def _append_note(part, note_text: str, note_html: str) -> bool:
    ctype = part.get_content_type()
    if ctype == "text/plain":
        current = _part_text(part)
        if NOTE_TEXT in current:
            return True
        part.set_content(current.rstrip("\n") + "\n\n-- \n" + note_text + "\n",
                         charset="utf-8")
        return True
    if ctype == "text/html":
        current = _part_text(part)
        if NOTE_TEXT in current:
            return True
        block = f"<hr><p>{note_html}</p>"
        idx = current.lower().rfind("</body>")
        new_html = current[:idx] + block + current[idx:] if idx >= 0 else current + block
        part.set_content(new_html, subtype="html", charset="utf-8")
        return True
    return False


def _strip_parts(container, archived: set[int], counter: list[int],
                 note_text: str, note_html: str, note_state: dict) -> None:
    if not container.is_multipart():
        return
    kept = []
    for part in list(container.get_payload()):
        if part.is_multipart():
            _strip_parts(part, archived, counter, note_text, note_html, note_state)
            if part.get_payload():
                kept.append(part)
            continue
        counter[0] += 1
        if counter[0] in archived:
            continue
        if note_text and not note_state.get(part.get_content_type()):
            if _append_note(part, note_text, note_html):
                note_state[part.get_content_type()] = True
        kept.append(part)
    container.set_payload(kept)


def rewrite_without_attachments(parsed: ParsedMessage,
                                download_url: str | None = None) -> bytes:
    """Original message minus archived attachments, note appended at the end."""
    count = len(parsed.payload.attachments)
    total = sum(a.size or 0 for a in parsed.payload.attachments)
    note_text = download_note(count, total, download_url) if download_url else ""
    note_html = ""
    if download_url:
        mb = total / (1024 * 1024)
        note_html = (f"{html_escape(NOTE_TEXT)} "
                     f'<a href="{html_escape(download_url, quote=True)}">'
                     f"Download ze hier</a>. "
                     f"({count} bijlage{'n' if count != 1 else ''}, {mb:.2f} MB)")
    if parsed.raw:
        msg = copy.deepcopy(BytesParser(policy=policy.default).parsebytes(parsed.raw))
        for header in ("DKIM-Signature", "ARC-Seal", "ARC-Message-Signature",
                       "ARC-Authentication-Results"):
            if header in msg:
                del msg[header]
        if msg.is_multipart():
            _strip_parts(msg, set(parsed.archived_part_indexes), [-1],
                         note_text, note_html, {})
            if not msg.get_payload():
                body = EmailMessage()
                body.set_content((parsed.body_text.rstrip("\n") + "\n\n-- \n" + note_text + "\n")
                                 if parsed.body_text else note_text or "(bijlagen verwijderd)")
                msg.attach(body)
            elif note_text and not any(
                    NOTE_TEXT in _part_text(p) for p in msg.walk()
                    if not p.is_multipart() and p.get_content_type() == "text/plain"):
                extra = EmailMessage()
                extra.set_content("-- \n" + note_text + "\n")
                msg.attach(extra)
        else:
            current = _part_text(msg)
            msg.set_content(current.rstrip("\n") + "\n\n-- \n" + note_text + "\n"
                            if note_text else current)
        return msg.as_bytes(policy=policy.SMTP)
    new = EmailMessage()
    for name in _HEADERS:
        value = parsed.headers.get(name)
        if value:
            new[name] = value
    text = parsed.body_text.rstrip("\n")
    if note_text:
        text = (text + "\n\n-- \n" + note_text + "\n") if text else note_text
    new.set_content(text or "(bijlagen verwijderd)")
    if parsed.body_html:
        html = parsed.body_html
        if note_html:
            html = html + f"<hr><p>{note_html}</p>"
        new.add_alternative(html, subtype="html")
    return new.as_bytes(policy=policy.SMTP)
