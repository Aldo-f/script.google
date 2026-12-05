"""Orchestrate one manual Gmail sync for a logged-in user."""
import base64
import logging
import re

from .config import PROCESSED_LABEL, settings
from .crypto import tenant_hash
from .deps import download_url
from .emailer import send_download_email
from .gmail_service import GmailAuthError, GmailService, build_query
from .google_tokens import google_token_store
from .mime import parse_message, rewrite_without_attachments
from .settings_store import user_settings_store
from .storage import cleanup_expired, message_already_saved, save_email

log = logging.getLogger(__name__)


def _recipient(from_header: str) -> str:
    match = re.search(r"<(.+?)>", from_header)
    return match.group(1) if match else from_header


def has_gmail_connection(user_id: str) -> bool:
    return google_token_store.has_token(user_id)


def sync_user(user_id: str, max_messages: int | None = None) -> dict:
    """Process at most max_messages messages; isolate errors per message.

    GmailAuthError propagates so the API can answer 428 (re-authorise).
    """
    cap = max_messages if max_messages is not None else settings.SYNC_MAX_MESSAGES
    cleanup_expired(user_id)
    prefs = user_settings_store.get(user_id)
    query = build_query(prefs["min_age_days"], prefs["min_attachment_mb"])
    service = GmailService(user_id)
    label_id = service.get_or_create_label(PROCESSED_LABEL)
    message_ids = service.search(query, cap)

    result = {"processed": 0, "skipped": 0, "errors": [], "query": query}
    for message_id in message_ids:
        try:
            if message_already_saved(user_id, message_id):
                result["skipped"] += 1
                continue

            message = service.get_message(message_id)
            parsed = parse_message(
                message["raw"],
                message_id=message_id,
                thread_id=message["thread_id"],
                min_attachment_bytes=prefs["min_attachment_mb"] * 1024 * 1024,
            )
            if parsed is None:
                result["skipped"] += 1
                continue

            parsed.payload.emlBase64 = base64.b64encode(message["raw"]).decode("ascii")
            saved = save_email(user_id, parsed.payload)
            url = download_url(tenant_hash(user_id), saved.download_id)
            rewritten = rewrite_without_attachments(parsed, url)
            service.insert_rewritten(rewritten, [label_id],
                                     thread_id=message["thread_id"])
            service.trash(message_id)

            try:
                send_download_email(
                    _recipient(parsed.payload.from_),
                    parsed.payload.subject,
                    url,
                    saved.zip_size,
                    saved.attachment_count,
                )
            except Exception:
                # A mail failure must not fail an otherwise successful sync.
                log.debug("notification mail failed for %s", message_id, exc_info=True)

            result["processed"] += 1
        except GmailAuthError:
            raise
        except Exception as exc:  # keep going: one bad message must not stop the run
            log.warning("sync skipped message %s: %s", message_id, exc)
            result["errors"].append(f"{message_id}: {exc}")
    return result
