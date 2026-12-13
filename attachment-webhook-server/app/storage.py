"""Tenant-scoped, encrypted attachment storage."""
import base64
import io
import json
import os
import re
import shutil
import threading
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, Field

from .config import settings
from .crypto import decrypt_bytes, encrypt_bytes, tenant_hash

_TENANT_RE = re.compile(r"^[0-9a-f]{32}$")
_DOWNLOAD_ID_RE = re.compile(r"^[A-Za-z0-9 _.-]+$")
_DOT_RUN_RE = re.compile(r"\.{2,}")


class AttachmentIn(BaseModel):
    filename: str
    mimeType: str
    base64Data: str


class WebhookPayload(BaseModel):
    threadId: str
    messageId: str
    subject: str
    date: str
    attachments: list[AttachmentIn]
    from_: str = Field(alias="from")
    notifyEmail: str | None = None

    class Config:
        populate_by_name = True


@dataclass
class SavedDownload:
    download_id: str
    zip_size: int
    attachment_count: int
    # Sum of the original (uncompressed) attachment sizes.
    attachment_bytes: int = 0
    # True when an archive for this messageId already existed and was reused
    # instead of creating a duplicate (webhook retry).
    duplicate: bool = False


@dataclass
class DownloadItem:
    download_id: str
    subject: str
    sender: str
    date: str
    zip_size: int
    attachment_count: int
    created_at: str
    # Sum of the original (uncompressed) attachment sizes (meta
    # "attachmentBytes"); 0 for archives saved before that field existed
    # unless it can be derived from the per-attachment sizes.
    attachment_bytes: int = 0


def validate_tenant(tenant: str) -> str:
    """Tenant ids are exactly 32 lowercase hex characters (sha256 truncation)."""
    if not isinstance(tenant, str) or not _TENANT_RE.fullmatch(tenant):
        raise ValueError("invalid tenant identifier")
    return tenant


def validate_download_id(download_id: str) -> str:
    """Download ids are flat names: letters, digits, space, '_', '-' and '.'."""
    if not isinstance(download_id, str) or not download_id:
        raise ValueError("invalid download id")
    if ".." in download_id or download_id in {".", ".."}:
        raise ValueError("invalid download id")
    if not _DOWNLOAD_ID_RE.fullmatch(download_id):
        raise ValueError("invalid download id")
    if download_id.strip() != download_id or os.path.isabs(download_id):
        raise ValueError("invalid download id")
    return download_id


def _users_root() -> Path:
    return (settings.STORAGE_ROOT / "users").resolve()


def tenant_root(tenant: str) -> Path:
    """Resolve a tenant directory and ensure it stays under STORAGE_ROOT/users."""
    validate_tenant(tenant)
    base = _users_root()
    root = (base / tenant).resolve()
    if root == base or not root.is_relative_to(base):
        raise ValueError("tenant path escapes the storage root")
    return root


def _item_dir(tenant: str, download_id: str) -> Path:
    root = tenant_root(tenant)
    validate_download_id(download_id)
    item = (root / download_id).resolve()
    if item == root or not item.is_relative_to(root):
        raise ValueError("item path escapes the tenant directory")
    return item


def atomic_write(path: Path, data: bytes) -> None:
    """Write a file atomically with owner-only permissions.

    Shared by storage and the user registry. The temp file is unique per
    process/thread and is removed on failure, so a failed write leaves
    neither a partial target nor a stray ``.tmp`` behind.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink()


# Backwards-compatible private alias.
_atomic_write = atomic_write


def sanitize_filename(name: str) -> str:
    cleaned = "".join(
        c if c.isascii() and (c.isalnum() or c in "._- ") else "_" for c in name
    ).strip()
    return cleaned or "attachment"


def _slug_part(value: str, limit: int) -> str:
    """Sanitize one folder-name part.

    Runs of dots are collapsed to a single dot: validate_download_id rejects
    "..", so a subject like "Wait... what" must not make the whole save fail.
    """
    cleaned = _DOT_RUN_RE.sub(".", sanitize_filename(value)[:limit]).strip(" .")
    return cleaned


def tenant_dir(user_id: str) -> Path:
    return tenant_root(tenant_hash(user_id))


def _folder_name(message_id: str, subject: str, date_str: str) -> str:
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        day = dt.strftime("%Y-%m-%d")
    except ValueError:
        day = datetime.now().strftime("%Y-%m-%d")
    safe = _slug_part(subject or "geen-onderwerp", 100) or "geen-onderwerp"
    safe_id = _slug_part(message_id, 8) or "msg"
    return f"{day} - {safe} - {safe_id}"


def _read_meta(email_dir: Path, user_id: str) -> dict:
    return json.loads(decrypt_bytes((email_dir / "meta.json.enc").read_bytes(), user_id))


def read_meta_by_hash(tenant: str, download_id: str) -> dict:
    """Read an item's decrypted metadata given only its tenant hash."""
    from .crypto import decrypt_bytes_for_hash

    meta_path = _item_dir(tenant, download_id) / "meta.json.enc"
    if not meta_path.exists():
        raise FileNotFoundError(download_id)
    return json.loads(decrypt_bytes_for_hash(meta_path.read_bytes(), tenant))


def _attachment_bytes(meta: dict) -> int:
    if isinstance(meta.get("attachmentBytes"), int):
        return meta["attachmentBytes"]
    return sum(
        a.get("size", 0) for a in meta.get("attachments", []) if isinstance(a, dict)
    )


def _find_by_message_id(base: Path, user_id: str, message_id: str) -> SavedDownload | None:
    """Return the existing archive for this Gmail messageId, if any."""
    if not message_id or not base.is_dir():
        return None
    for email_dir in sorted(base.iterdir()):
        if not email_dir.is_dir() or not (email_dir / "meta.json.enc").exists():
            continue
        if not (email_dir / f"{email_dir.name}-attachments.zip.enc").exists():
            continue
        try:
            validate_download_id(email_dir.name)
            meta = _read_meta(email_dir, user_id)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if meta.get("messageId") == message_id:
            return SavedDownload(
                download_id=email_dir.name,
                zip_size=meta.get("zipSize", 0),
                attachment_count=meta.get("attachmentCount", 0),
                attachment_bytes=_attachment_bytes(meta),
                duplicate=True,
            )
    return None


# One lock per tenant so concurrent webhook retries for the same message
# cannot both pass the messageId lookup and create duplicates, without
# serializing unrelated tenants against each other.
_tenant_locks: dict[str, threading.Lock] = {}
_tenant_locks_guard = threading.Lock()


def _tenant_lock(tenant: str) -> threading.Lock:
    with _tenant_locks_guard:
        return _tenant_locks.setdefault(tenant, threading.Lock())


def save_email(user_id: str, payload: WebhookPayload) -> SavedDownload:
    """Archive one email's attachments. Idempotent per (tenant, messageId):
    a webhook retry reuses the existing archive instead of duplicating it.
    """
    tenant = tenant_hash(user_id)
    with _tenant_lock(tenant):
        return _save_email_locked(user_id, payload)


def _save_email_locked(user_id: str, payload: WebhookPayload) -> SavedDownload:
    base = tenant_dir(user_id)

    existing = _find_by_message_id(base, user_id, payload.messageId)
    if existing is not None:
        return existing

    # Build and encrypt everything before creating the item directory, so a
    # bad payload or encryption failure cannot leave an orphan directory
    # that list/purge would silently skip forever.
    buf = io.BytesIO()
    names: list[dict] = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        used: set[str] = set()
        for att in payload.attachments:
            name = sanitize_filename(att.filename)
            stem, ext = os.path.splitext(name)
            final, i = name, 1
            while final in used:
                final = f"{stem}_{i}{ext}"
                i += 1
            used.add(final)
            # Strict decoding: invalid characters are rejected instead of
            # being silently discarded (which would corrupt the archive).
            # Surrounding/internal whitespace from MIME-style wrapping is
            # not meaningful and is removed first.
            compact = "".join(att.base64Data.split())
            try:
                data = base64.b64decode(compact, validate=True)
            except ValueError as exc:
                raise ValueError(
                    f"attachment {att.filename!r} has invalid base64 data"
                ) from exc
            zf.writestr(final, data)
            names.append({"filename": final, "size": len(data)})

    zip_bytes = buf.getvalue()
    attachment_bytes = sum(n["size"] for n in names)

    folder = _folder_name(payload.messageId, payload.subject, payload.date)
    download_id, counter = folder, 1
    while (base / download_id).exists():
        download_id = f"{folder}_{counter}"
        counter += 1
    validate_download_id(download_id)

    meta = {
        "threadId": payload.threadId,
        "messageId": payload.messageId,
        "subject": payload.subject,
        "sender": payload.from_,
        "date": payload.date,
        "attachmentCount": len(names),
        "attachmentBytes": attachment_bytes,
        "zipSize": len(zip_bytes),
        "createdAt": datetime.now().isoformat(),
        "attachments": names,
    }
    if payload.notifyEmail:
        # Kept so a queued notification retry can still reach the intended
        # recipient without storing the signed URL anywhere.
        meta["notifyEmail"] = payload.notifyEmail

    encrypted_zip = encrypt_bytes(zip_bytes, user_id)
    encrypted_meta = encrypt_bytes(json.dumps(meta).encode(), user_id)

    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    email_dir = base / download_id
    try:
        email_dir.mkdir(parents=True, mode=0o700)
        os.chmod(email_dir, 0o700)
        atomic_write(email_dir / f"{download_id}-attachments.zip.enc", encrypted_zip)
        atomic_write(email_dir / "meta.json.enc", encrypted_meta)
    except BaseException:
        # Never leave a half-written item behind.
        shutil.rmtree(email_dir, ignore_errors=True)
        raise

    return SavedDownload(download_id, len(zip_bytes), len(names), attachment_bytes)


def read_zip(user_id: str, download_id: str) -> bytes:
    from .crypto import decrypt_bytes_for_hash

    tenant = tenant_hash(user_id)
    zip_path = _item_dir(tenant, download_id) / f"{download_id}-attachments.zip.enc"
    if not zip_path.exists():
        raise FileNotFoundError(download_id)
    return decrypt_bytes_for_hash(zip_path.read_bytes(), tenant)


def read_zip_by_hash(tenant: str, download_id: str) -> bytes:
    """Used by the anonymised download route (no user_id available)."""
    from .crypto import decrypt_bytes_for_hash

    zip_path = _item_dir(tenant, download_id) / f"{download_id}-attachments.zip.enc"
    if not zip_path.exists():
        raise FileNotFoundError(download_id)
    return decrypt_bytes_for_hash(zip_path.read_bytes(), tenant)


def list_items(user_id: str) -> list[DownloadItem]:
    base = tenant_dir(user_id)
    if not base.is_dir():
        return []
    out: list[DownloadItem] = []
    for email_dir in sorted(base.iterdir(), reverse=True):
        if not email_dir.is_dir() or not (email_dir / "meta.json.enc").exists():
            continue
        try:
            validate_download_id(email_dir.name)
            meta = _read_meta(email_dir, user_id)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        out.append(
            DownloadItem(
                download_id=email_dir.name,
                subject=meta.get("subject", ""),
                sender=meta.get("sender", ""),
                date=meta.get("date", ""),
                zip_size=meta.get("zipSize", 0),
                attachment_count=meta.get("attachmentCount", 0),
                created_at=meta.get("createdAt", ""),
                attachment_bytes=_attachment_bytes(meta),
            )
        )
    return out


def delete_item(user_id: str, download_id: str) -> None:
    email_dir = _item_dir(tenant_hash(user_id), download_id)
    if not email_dir.exists():
        raise FileNotFoundError(download_id)
    shutil.rmtree(email_dir)


def _created_at(meta: dict) -> datetime:
    """Parse metadata createdAt into a naive local datetime for comparisons."""
    value = str(meta.get("createdAt", "")).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def purge_expired(max_age_days: int | None = None) -> list[str]:
    """Delete item directories older than the retention window.

    Returns the relative names of removed items. A value of 0 disables purging;
    the current settings value is used when no argument is supplied. Metadata
    is encrypted, so the owning user is resolved from the tenant directory.
    Orphan directories without metadata (left by a crash before this cleanup
    existed) are removed once their mtime is older than the window; the mtime
    check keeps an in-progress save safe.
    """
    days = settings.RETENTION_DAYS if max_age_days is None else int(max_age_days)
    if days <= 0:
        return []

    from .users import user_store

    base = _users_root()
    if not base.is_dir():
        return []
    cutoff = datetime.now() - timedelta(days=days)
    removed: list[str] = []
    for tenant_path in sorted(base.iterdir()):
        if not tenant_path.is_dir():
            continue
        try:
            tenant = validate_tenant(tenant_path.name)
        except ValueError:
            continue
        user_id = user_store.user_id_for_tenant(tenant)
        if not user_id:
            # Without the owner we cannot decrypt metadata; leave it untouched.
            continue
        for item in sorted(tenant_path.iterdir()):
            if not item.is_dir():
                continue
            if not (item / "meta.json.enc").exists():
                if datetime.fromtimestamp(item.stat().st_mtime) <= cutoff:
                    shutil.rmtree(item)
                    removed.append(f"{tenant}/{item.name}")
                continue
            try:
                created = _created_at(_read_meta(item, user_id))
            except (ValueError, TypeError, KeyError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if created > cutoff:
                continue
            shutil.rmtree(item)
            removed.append(f"{tenant}/{item.name}")
    return removed


# ─── notification outbox ────────────────────────────────────────────────────
# Durable queue of download-notification emails that failed to send. Entries
# hold only (tenant, download_id) plus retry bookkeeping — never the signed
# URL or other plaintext metadata; everything needed to re-send is rebuilt
# from the item's encrypted metadata at retry time.

_OUTBOX_NAME = "notification-outbox.json"
_outbox_lock = threading.Lock()


def _outbox_path() -> Path:
    return settings.STORAGE_ROOT / _OUTBOX_NAME


def _load_outbox() -> list[dict]:
    path = _outbox_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
    except (ValueError, UnicodeDecodeError):
        return []
    entries = data.get("pending", []) if isinstance(data, dict) else []
    return [e for e in entries if isinstance(e, dict) and e.get("tenant") and e.get("download_id")]


def _store_outbox(entries: list[dict]) -> None:
    atomic_write(_outbox_path(), json.dumps({"pending": entries}, indent=2).encode())


def enqueue_notification(tenant: str, download_id: str) -> None:
    """Queue a failed notification for retry (deduplicated per item)."""
    validate_tenant(tenant)
    validate_download_id(download_id)
    with _outbox_lock:
        entries = _load_outbox()
        if any(e["tenant"] == tenant and e["download_id"] == download_id for e in entries):
            return
        entries.append(
            {
                "tenant": tenant,
                "download_id": download_id,
                "attempts": 0,
                "created_at": datetime.now().isoformat(),
                "next_attempt_at": datetime.now().isoformat(),
            }
        )
        _store_outbox(entries)


def pending_notifications() -> list[dict]:
    with _outbox_lock:
        return [dict(e) for e in _load_outbox()]


def remove_notification(tenant: str, download_id: str) -> None:
    with _outbox_lock:
        entries = [
            e for e in _load_outbox()
            if not (e["tenant"] == tenant and e["download_id"] == download_id)
        ]
        _store_outbox(entries)


def record_notification_attempt(tenant: str, download_id: str, delay_seconds: int) -> int:
    """Bump the attempt counter and schedule the next retry; returns attempts."""
    with _outbox_lock:
        entries = _load_outbox()
        attempts = 0
        for entry in entries:
            if entry["tenant"] == tenant and entry["download_id"] == download_id:
                entry["attempts"] = int(entry.get("attempts", 0)) + 1
                attempts = entry["attempts"]
                entry["next_attempt_at"] = (
                    datetime.now() + timedelta(seconds=delay_seconds)
                ).isoformat()
        _store_outbox(entries)
        return attempts
