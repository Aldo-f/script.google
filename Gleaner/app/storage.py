"""Tenant-scoped, encrypted attachment storage.

One encrypted metadata record per processed mail is the single source for
the library UI, notifications, undo and retroactive repair. All paths are
derived from tenant_hash(user_id); request-supplied ids are validated and
must resolve to an existing directory inside the tenant folder.
"""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .config import settings
from .crypto import (decrypt_bytes, decrypt_bytes_for_hash, encrypt_bytes,
                     encrypt_bytes_for_hash, tenant_hash)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,180}$")
_TENANT_RE = re.compile(r"^[a-f0-9]{32}$")


class AttachmentIn(BaseModel):
    filename: str
    mimeType: str
    base64Data: str
    size: int | None = None
    sha256: str | None = None


class WebhookPayload(BaseModel):
    threadId: str
    messageId: str
    subject: str
    date: str
    attachments: list[AttachmentIn]
    from_: str = Field(alias="from")
    to: str = ""
    cc: str = ""
    rfc822MessageId: str = ""
    gmailLabelIds: list[str] = []
    emlBase64: str | None = None
    model_config = ConfigDict(populate_by_name=True)


@dataclass
class SavedDownload:
    download_id: str
    zip_size: int
    attachment_count: int
    total_bytes: int = 0


@dataclass
class DownloadItem:
    download_id: str
    subject: str
    sender: str
    date: str
    zip_size: int
    attachment_count: int
    created_at: str
    meta: dict = field(default_factory=dict)


def sanitize_filename(name: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "._- " else "_" for c in name).strip()
    return cleaned or "attachment"


def tenant_dir(user_id: str) -> Path:
    return settings.STORAGE_ROOT / "users" / tenant_hash(user_id)


def _safe_item_dir(base: Path, download_id: str) -> Path:
    if not download_id or not _ID_RE.match(download_id) or ".." in download_id:
        raise FileNotFoundError(download_id)
    candidate = (base / download_id).resolve()
    if candidate.parent != base.resolve():
        raise FileNotFoundError(download_id)
    return candidate


def _folder_name(message_id: str, subject: str, date_str: str) -> str:
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        day = dt.strftime("%Y-%m-%d")
    except ValueError:
        day = datetime.now().strftime("%Y-%m-%d")
    safe = sanitize_filename(subject or "geen-onderwerp")[:100]
    return f"{day} - {safe} - {message_id[:8]}"


def _write_encrypted(path: Path, data: bytes, user_id: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(encrypt_bytes(data, user_id))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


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
    total = 0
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
            digest = hashlib.sha256(data).hexdigest()
            if att.sha256 and att.sha256 != digest:
                raise ValueError("bijlage-hash klopt niet; archiveren afgebroken")
            zf.writestr(final, data)
            total += len(data)
            names.append({"filename": final, "size": len(data),
                          "mimeType": att.mimeType, "sha256": digest})
    zip_bytes = buf.getvalue()
    _write_encrypted(email_dir / f"{download_id}-attachments.zip.enc", zip_bytes, user_id)

    eml_stored = False
    eml_sha = ""
    if payload.emlBase64:
        eml_bytes = base64.b64decode(payload.emlBase64)
        eml_sha = hashlib.sha256(eml_bytes).hexdigest()
        _write_encrypted(email_dir / "original.eml.enc", eml_bytes, user_id)
        eml_stored = True

    meta = {
        "threadId": payload.threadId,
        "messageId": payload.messageId,
        "rfc822MessageId": payload.rfc822MessageId,
        "subject": payload.subject,
        "sender": payload.from_,
        "to": payload.to,
        "cc": payload.cc,
        "date": payload.date,
        "gmailLabelIds": payload.gmailLabelIds,
        "attachmentCount": len(names),
        "totalBytes": total,
        "zipSize": len(zip_bytes),
        "zipSha256": hashlib.sha256(zip_bytes).hexdigest(),
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "attachments": names,
        "eml_stored": eml_stored,
        "emlSha256": eml_sha,
        "linkStatus": "active",
        "linkVersion": 0,
        "loginRequired": False,
        "status": "archived",
        "rewrittenMessageId": "",
        "downloads": 0,
    }
    _write_encrypted(email_dir / "meta.json.enc",
                     json.dumps(meta).encode(), user_id)
    audit(user_id, "archived", download_id)
    return SavedDownload(download_id, len(zip_bytes), len(names), total)


def _read_meta(email_dir: Path, user_id: str) -> dict:
    return json.loads(decrypt_bytes((email_dir / "meta.json.enc").read_bytes(), user_id))


def _read_meta_by_hash(email_dir: Path, tenant: str) -> dict:
    return json.loads(decrypt_bytes_for_hash(
        (email_dir / "meta.json.enc").read_bytes(), tenant))


def get_meta(user_id: str, download_id: str) -> dict:
    email_dir = _safe_item_dir(tenant_dir(user_id), download_id)
    if not (email_dir / "meta.json.enc").exists():
        raise FileNotFoundError(download_id)
    return _read_meta(email_dir, user_id)


def get_meta_by_hash(tenant: str, download_id: str) -> dict:
    if not _TENANT_RE.match(tenant or ""):
        raise FileNotFoundError(download_id)
    email_dir = _safe_item_dir(settings.STORAGE_ROOT / "users" / tenant, download_id)
    if not (email_dir / "meta.json.enc").exists():
        raise FileNotFoundError(download_id)
    return _read_meta_by_hash(email_dir, tenant)


def update_meta(user_id: str, download_id: str, **changes) -> dict:
    email_dir = _safe_item_dir(tenant_dir(user_id), download_id)
    meta = _read_meta(email_dir, user_id)
    meta.update(changes)
    _write_encrypted(email_dir / "meta.json.enc",
                     json.dumps(meta).encode(), user_id)
    return meta


def verify_archived(user_id: str, download_id: str) -> bool:
    """Decrypt and hash-check the archive before the original is trashed."""
    meta = get_meta(user_id, download_id)
    zip_bytes = read_zip(user_id, download_id)
    if hashlib.sha256(zip_bytes).hexdigest() != meta.get("zipSha256"):
        return False
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for att in meta.get("attachments", []):
            data = zf.read(att["filename"])
            if hashlib.sha256(data).hexdigest() != att.get("sha256"):
                return False
    if meta.get("eml_stored"):
        eml = read_eml(user_id, download_id)
        if hashlib.sha256(eml).hexdigest() != meta.get("emlSha256"):
            return False
    return True


def read_zip(user_id: str, download_id: str) -> bytes:
    email_dir = _safe_item_dir(tenant_dir(user_id), download_id)
    zip_path = email_dir / f"{download_id}-attachments.zip.enc"
    if not zip_path.exists():
        raise FileNotFoundError(download_id)
    return decrypt_bytes(zip_path.read_bytes(), user_id)


def read_zip_by_hash(tenant: str, download_id: str) -> bytes:
    if not _TENANT_RE.match(tenant or ""):
        raise FileNotFoundError(download_id)
    email_dir = _safe_item_dir(settings.STORAGE_ROOT / "users" / tenant, download_id)
    zip_path = email_dir / f"{download_id}-attachments.zip.enc"
    if not zip_path.exists():
        raise FileNotFoundError(download_id)
    return decrypt_bytes_for_hash(zip_path.read_bytes(), tenant)


def read_attachment(user_id: str, download_id: str, filename: str) -> tuple[bytes, str]:
    meta = get_meta(user_id, download_id)
    match = next((a for a in meta.get("attachments", [])
                  if a.get("filename") == filename), None)
    if match is None:
        raise FileNotFoundError(filename)
    with zipfile.ZipFile(io.BytesIO(read_zip(user_id, download_id))) as zf:
        return zf.read(filename), match.get("mimeType") or "application/octet-stream"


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
        except (ValueError, OSError):
            continue
        out.append(DownloadItem(
            download_id=email_dir.name,
            subject=meta.get("subject", ""),
            sender=meta.get("sender", ""),
            date=meta.get("date", ""),
            zip_size=meta.get("zipSize", 0),
            attachment_count=meta.get("attachmentCount", 0),
            created_at=meta.get("createdAt", ""),
            meta=meta,
        ))
    return out


def orphan_dirs(user_id: str) -> list[str]:
    base = tenant_dir(user_id)
    if not base.is_dir():
        return []
    return [d.name for d in base.iterdir()
            if d.is_dir() and not (d / "meta.json.enc").exists()]


def _tombstone_path(user_id: str) -> Path:
    return tenant_dir(user_id) / "tombstones.json.enc"


def tombstones(user_id: str) -> list[dict]:
    path = _tombstone_path(user_id)
    if not path.exists():
        return []
    try:
        return json.loads(decrypt_bytes(path.read_bytes(), user_id))
    except (ValueError, OSError):
        return []


def delete_item(user_id: str, download_id: str) -> None:
    email_dir = _safe_item_dir(tenant_dir(user_id), download_id)
    if not email_dir.exists():
        raise FileNotFoundError(download_id)
    # Tombstone first: a later restore must not resurrect deleted data.
    try:
        meta = _read_meta(email_dir, user_id)
        record = {"downloadId": download_id,
                  "messageId": meta.get("messageId", ""),
                  "deletedAt": datetime.now(timezone.utc).isoformat()}
    except (ValueError, OSError):
        record = {"downloadId": download_id, "messageId": "",
                  "deletedAt": datetime.now(timezone.utc).isoformat()}
    records = tombstones(user_id) + [record]
    tenant_dir(user_id).mkdir(parents=True, exist_ok=True)
    _write_encrypted(_tombstone_path(user_id),
                     json.dumps(records).encode(), user_id)
    shutil.rmtree(email_dir)
    audit(user_id, "deleted", download_id)


def message_already_saved(user_id: str, message_id: str,
                          rfc822_message_id: str = "") -> bool:
    for item in list_items(user_id):
        if item.meta.get("messageId") == message_id:
            return True
        if rfc822_message_id and item.meta.get("rfc822MessageId") == rfc822_message_id:
            return True
    return False


def cleanup_expired(user_id: str, now: datetime | None = None) -> int:
    days = settings.RETENTION_DAYS
    if days <= 0:
        return 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    removed = 0
    for item in list_items(user_id):
        try:
            created = datetime.fromisoformat(str(item.created_at))
        except ValueError:
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created < cutoff:
            delete_item(user_id, item.download_id)
            removed += 1
    return removed


def read_eml(user_id: str, download_id: str) -> bytes:
    email_dir = _safe_item_dir(tenant_dir(user_id), download_id)
    eml_path = email_dir / "original.eml.enc"
    if not eml_path.exists():
        raise FileNotFoundError(download_id)
    return decrypt_bytes(eml_path.read_bytes(), user_id)


# ─── audit (no content, owner-only, bounded retention) ──────────────────────

def _audit_path(user_id: str) -> Path:
    return tenant_dir(user_id) / "audit.json.enc"


def audit(user_id: str, event: str, download_id: str = "") -> None:
    try:
        tenant_dir(user_id).mkdir(parents=True, exist_ok=True)
        events = audit_events(user_id)
        events.append({"event": event, "downloadId": download_id,
                       "at": datetime.now(timezone.utc).isoformat()})
        cutoff = datetime.now(timezone.utc) - timedelta(
            days=settings.AUDIT_RETENTION_DAYS)
        events = [e for e in events
                  if datetime.fromisoformat(e["at"]) >= cutoff][-1000:]
        _write_encrypted(_audit_path(user_id),
                         json.dumps(events).encode(), user_id)
    except (ValueError, OSError):
        pass  # audit must never break the main flow


def audit_events(user_id: str) -> list[dict]:
    path = _audit_path(user_id)
    if not path.exists():
        return []
    try:
        return json.loads(decrypt_bytes(path.read_bytes(), user_id))
    except (ValueError, OSError):
        return []


def export_tenant(user_id: str) -> dict:
    return {
        "exportedAt": datetime.now(timezone.utc).isoformat(),
        "items": [{**item.meta, "downloadId": item.download_id}
                  for item in list_items(user_id)],
        "audit": audit_events(user_id),
    }


def delete_tenant_data(user_id: str) -> None:
    base = tenant_dir(user_id)
    if base.exists():
        shutil.rmtree(base)


def increment_downloads_by_hash(tenant: str, download_id: str) -> None:
    try:
        email_dir = _safe_item_dir(settings.STORAGE_ROOT / "users" / tenant,
                                   download_id)
        meta = _read_meta_by_hash(email_dir, tenant)
        meta["downloads"] = int(meta.get("downloads", 0)) + 1
        path = email_dir / "meta.json.enc"
        tmp = path.with_suffix(".enc.tmp")
        tmp.write_bytes(encrypt_bytes_for_hash(json.dumps(meta).encode(), tenant))
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    except (ValueError, OSError):
        pass
