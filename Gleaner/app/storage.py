"""Tenant-scoped, encrypted attachment storage."""
import base64
import hashlib
import io
import json
import os
import shutil
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .config import settings
from .crypto import decrypt_bytes, encrypt_bytes, tenant_hash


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
    emlBase64: str | None = None

    model_config = ConfigDict(populate_by_name=True)


@dataclass
class SavedDownload:
    download_id: str
    zip_size: int
    attachment_count: int


@dataclass
class DownloadItem:
    download_id: str
    subject: str
    sender: str
    date: str
    zip_size: int
    attachment_count: int
    created_at: str


def sanitize_filename(name: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "._- " else "_" for c in name).strip()
    return cleaned or "attachment"


def tenant_dir(user_id: str) -> Path:
    return settings.STORAGE_ROOT / "users" / tenant_hash(user_id)


def _folder_name(message_id: str, subject: str, date_str: str) -> str:
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        day = dt.strftime("%Y-%m-%d")
    except ValueError:
        day = datetime.now().strftime("%Y-%m-%d")
    safe = sanitize_filename(subject or "geen-onderwerp")[:100]
    return f"{day} - {safe} - {message_id[:8]}"


def save_email(user_id: str, payload: WebhookPayload) -> SavedDownload:
    base = tenant_dir(user_id)
    base.mkdir(parents=True, exist_ok=True)
    folder = _folder_name(payload.messageId, payload.subject, payload.date)

    download_id, counter = folder, 1
    while (base / download_id).exists():
        download_id = f"{folder}_{counter}"
        counter += 1
    email_dir = base / download_id
    email_dir.mkdir(parents=True, mode=0o700)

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
            data = base64.b64decode(att.base64Data)
            zf.writestr(final, data)
            names.append({"filename": final, "size": len(data)})

    zip_bytes = buf.getvalue()
    zip_path = email_dir / f"{download_id}-attachments.zip.enc"
    zip_path.write_bytes(encrypt_bytes(zip_bytes, user_id))
    os.chmod(zip_path, 0o600)

    # optional original .eml backup for rollback
    eml_stored = False
    if payload.emlBase64:
        eml_bytes = base64.b64decode(payload.emlBase64)
        eml_path = email_dir / "original.eml.enc"
        eml_path.write_bytes(encrypt_bytes(eml_bytes, user_id))
        os.chmod(eml_path, 0o600)
        eml_stored = True

    meta = {
        "threadId": payload.threadId,
        "messageId": payload.messageId,
        "subject": payload.subject,
        "sender": payload.from_,
        "date": payload.date,
        "attachmentCount": len(names),
        "zipSize": len(zip_bytes),
        "createdAt": datetime.now().isoformat(),
        "attachments": names,
        "eml_stored": eml_stored,
    }
    meta_path = email_dir / "meta.json.enc"
    meta_path.write_bytes(encrypt_bytes(json.dumps(meta).encode(), user_id))
    os.chmod(meta_path, 0o600)

    return SavedDownload(download_id, len(zip_bytes), len(names))


def _read_meta(email_dir: Path, user_id: str) -> dict:
    return json.loads(decrypt_bytes((email_dir / "meta.json.enc").read_bytes(), user_id))


def read_zip(user_id: str, download_id: str) -> bytes:
    email_dir = tenant_dir(user_id) / download_id
    zip_path = email_dir / f"{download_id}-attachments.zip.enc"
    if not zip_path.exists():
        raise FileNotFoundError(download_id)
    return decrypt_bytes(zip_path.read_bytes(), user_id)


def read_zip_by_hash(tenant: str, download_id: str) -> bytes:
    """Used by the anonymised download route (no user_id available)."""
    from .crypto import decrypt_bytes_for_hash

    email_dir = settings.STORAGE_ROOT / "users" / tenant / download_id
    zip_path = email_dir / f"{download_id}-attachments.zip.enc"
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
            meta = _read_meta(email_dir, user_id)
        except ValueError:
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
            )
        )
    return out


def delete_item(user_id: str, download_id: str) -> None:
    email_dir = tenant_dir(user_id) / download_id
    if not email_dir.exists():
        raise FileNotFoundError(download_id)
    shutil.rmtree(email_dir)


def message_already_saved(user_id: str, message_id: str) -> bool:
    """True when this Gmail message id already has an encrypted backup.

    Used by sync for idempotency: if storing succeeded but trashing the
    original failed, a later run must not create a duplicate.
    """
    base = tenant_dir(user_id)
    if not base.is_dir():
        return False
    for email_dir in base.iterdir():
        if not email_dir.is_dir() or not (email_dir / "meta.json.enc").exists():
            continue
        try:
            meta = _read_meta(email_dir, user_id)
        except (ValueError, OSError):
            continue
        if meta.get("messageId") == message_id:
            return True
    return False


def cleanup_expired(user_id: str, now: datetime | None = None) -> int:
    """Delete this tenant's backups older than ``settings.RETENTION_DAYS``.

    ``RETENTION_DAYS=0`` (the default) keeps everything. Returns the number
    of removed backup folders.
    """
    days = settings.RETENTION_DAYS
    if days <= 0:
        return 0
    base = tenant_dir(user_id)
    if not base.is_dir():
        return 0
    cutoff = (now or datetime.now()) - timedelta(days=days)
    removed = 0
    for email_dir in base.iterdir():
        if not email_dir.is_dir() or not (email_dir / "meta.json.enc").exists():
            continue
        try:
            meta = _read_meta(email_dir, user_id)
            created = datetime.fromisoformat(str(meta.get("createdAt")))
        except (ValueError, OSError, TypeError):
            continue
        if created.tzinfo is not None:
            created = created.replace(tzinfo=None)
        if created < cutoff:
            shutil.rmtree(email_dir)
            removed += 1
    return removed


def read_eml(user_id: str, download_id: str) -> bytes:
    """Return the stored original .eml backup for a download, or raise."""
    eml_path = tenant_dir(user_id) / download_id / "original.eml.enc"
    if not eml_path.exists():
        raise FileNotFoundError(download_id)
    return decrypt_bytes(eml_path.read_bytes(), user_id)
