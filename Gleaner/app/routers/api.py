"""Session-gated library/settings APIs and bearer-gated download APIs.

Library management always requires the owner's session; a download link
alone never grants management (Q3). Every object lookup is tenant-scoped.
"""
import hashlib
import re
import urllib.parse
from collections import Counter

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel

from ..auth import current_session_user
from ..config import settings
from ..crypto import tenant_hash
from ..deps import download_url, require_user
from ..gmail_service import GmailAuthError, GmailForbidden, GmailRateLimited
from ..google_tokens import google_token_store
from ..mime import parse_message
from ..settings_store import delete_settings, user_settings_store
from ..storage import (audit, audit_events, delete_item, delete_tenant_data,
                       export_tenant, get_meta, list_items, orphan_dirs,
                       read_attachment, read_eml, read_zip, save_email,
                       update_meta)
from ..sync import undo_item
from ..users import user_store

router = APIRouter()


class SettingsIn(BaseModel):
    min_age_days: int
    min_attachment_mb: int
    sort_order: str = "oldest"
    exclude_labels: str = ""
    exclude_senders: str = ""


class BulkIn(BaseModel):
    download_ids: list[str]
    action: str  # delete | revoke


def _item_json(user_id: str, item, thread_counts: Counter | None = None) -> dict:
    meta = item.meta
    thread_count = (thread_counts or {}).get(meta.get("threadId"), 1)
    return {
        "download_id": item.download_id,
        "subject": item.subject,
        "sender": item.sender,
        "to": meta.get("to", ""),
        "date": item.date,
        "zip_size": item.zip_size,
        "total_bytes": meta.get("totalBytes", item.zip_size),
        "attachment_count": item.attachment_count,
        "attachments": meta.get("attachments", []),
        "created_at": item.created_at,
        "status": meta.get("status", "archived"),
        "link_status": meta.get("linkStatus", "active"),
        "login_required": bool(meta.get("loginRequired")),
        "downloads": meta.get("downloads", 0),
        "thread_count": thread_count,
        "gmail_url": ("https://mail.google.com/mail/u/0/#search/"
                      + urllib.parse.quote(
                          f"rfc822msgid:{meta.get('rfc822MessageId','')}", safe="")
                      if meta.get("rfc822MessageId") else ""),
        "download_url": download_url(tenant_hash(user_id), item.download_id,
                                     version=int(meta.get("linkVersion", 0))),
    }


def _library(user_id: str, q: str = "", type_filter: str = "",
             year: str = "", status: str = "", sort: str = "size") -> list[dict]:
    items = list_items(user_id)
    thread_counts = Counter(i.meta.get("threadId") for i in items)
    rows = [_item_json(user_id, i, thread_counts) for i in items]
    if q:
        needle = q.lower()
        rows = [r for r in rows if needle in r["subject"].lower()
                or needle in r["sender"].lower()
                or any(needle in a.get("filename", "").lower()
                       for a in r["attachments"])]
    if type_filter:
        def matches(row):
            for a in row["attachments"]:
                mime = a.get("mimeType", "")
                kind = ("image" if mime.startswith("image/")
                        else "pdf" if mime == "application/pdf"
                        else "video" if mime.startswith("video/")
                        else "document" if mime.startswith(("text/", "application/vnd",
                                                            "application/msword"))
                        else "other")
                if kind == type_filter:
                    return True
            return False
        rows = [r for r in rows if matches(r)]
    if year:
        rows = [r for r in rows if str(r["date"]).startswith(year)]
    if status:
        rows = [r for r in rows if r["status"] == status
                or r["link_status"] == status]
    if sort == "date":
        rows.sort(key=lambda r: r["date"], reverse=True)
    elif sort == "name":
        rows.sort(key=lambda r: r["subject"].lower())
    else:
        rows.sort(key=lambda r: -r["total_bytes"])
    return rows


@router.get("/api/library")
def api_library(request: Request, q: str = "", type: str = "",
                year: str = "", status: str = "", sort: str = "size"):
    user_id = current_session_user(request)
    rows = _library(user_id, q, type, year, status, sort)
    return {
        "items": rows,
        "orphans": orphan_dirs(user_id),
        "totals": {
            "mails": len(rows),
            "attachments": sum(r["attachment_count"] for r in rows),
            "bytes": sum(r["total_bytes"] for r in rows),
        },
    }


@router.get("/api/library/{download_id}")
def api_library_item(download_id: str, request: Request):
    user_id = current_session_user(request)
    rows = _library(user_id)
    for row in rows:
        if row["download_id"] == download_id:
            return row
    raise HTTPException(404, "niet gevonden")


@router.get("/api/library/{download_id}/mail")
def api_library_mail(download_id: str, request: Request):
    """In-app view of the original mail from the encrypted .eml."""
    user_id = current_session_user(request)
    try:
        eml = read_eml(user_id, download_id)
        meta = get_meta(user_id, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "niet gevonden")
    parsed = parse_message(eml, message_id=meta.get("messageId", ""),
                           thread_id=meta.get("threadId", ""))
    # parse_message returns None without qualifying attachments; fall back to
    # a plain header/body extraction for the view.
    if parsed is None:
        from email import policy
        from email.parser import BytesParser
        msg = BytesParser(policy=policy.default).parsebytes(eml)
        body = ""
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and not part.is_multipart():
                payload = part.get_payload(decode=True) or b""
                body = payload.decode(part.get_content_charset() or "utf-8",
                                      errors="replace")
                break
        return {"subject": str(msg.get("Subject", "")), "from": str(msg.get("From", "")),
                "to": str(msg.get("To", "")), "date": str(msg.get("Date", "")),
                "body_text": body}
    return {"subject": parsed.payload.subject, "from": parsed.payload.from_,
            "to": parsed.payload.to, "date": parsed.payload.date,
            "body_text": parsed.body_text}


@router.get("/api/library/{download_id}/zip")
def api_library_zip(download_id: str, request: Request):
    user_id = current_session_user(request)
    try:
        blob = read_zip(user_id, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "niet gevonden")
    audit(user_id, "download-owner", download_id)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", download_id)
    return Response(content=blob, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{safe}-attachments.zip"'})


@router.get("/api/library/{download_id}/attachment/{filename}")
def api_library_attachment(download_id: str, filename: str, request: Request):
    user_id = current_session_user(request)
    try:
        data, mime = read_attachment(user_id, download_id, filename)
    except (FileNotFoundError, KeyError):
        raise HTTPException(404, "niet gevonden")
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename)
    return Response(content=data, media_type=mime, headers={
        "Content-Disposition": f'attachment; filename="{safe}"'})


@router.post("/api/library/{download_id}/revoke")
def api_revoke(download_id: str, request: Request):
    user_id = current_session_user(request)
    try:
        update_meta(user_id, download_id, linkStatus="revoked")
    except FileNotFoundError:
        raise HTTPException(404, "niet gevonden")
    audit(user_id, "link-revoked", download_id)
    return {"revoked": download_id}


@router.post("/api/library/{download_id}/rotate-link")
def api_rotate_link(download_id: str, request: Request):
    user_id = current_session_user(request)
    try:
        meta = get_meta(user_id, download_id)
        version = int(meta.get("linkVersion", 0)) + 1
        update_meta(user_id, download_id, linkVersion=version, linkStatus="active")
    except FileNotFoundError:
        raise HTTPException(404, "niet gevonden")
    audit(user_id, "link-rotated", download_id)
    return {"download_url": download_url(tenant_hash(user_id), download_id,
                                         version=version)}


@router.post("/api/library/{download_id}/login-required")
def api_login_required(download_id: str, request: Request, enabled: bool = True):
    user_id = current_session_user(request)
    try:
        update_meta(user_id, download_id, loginRequired=bool(enabled))
    except FileNotFoundError:
        raise HTTPException(404, "niet gevonden")
    audit(user_id, "link-login-required", download_id)
    return {"login_required": bool(enabled)}


@router.post("/api/library/{download_id}/undo")
def api_undo(download_id: str, request: Request):
    user_id = current_session_user(request)
    try:
        return undo_item(user_id, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "niet gevonden")
    except GmailAuthError as exc:
        raise HTTPException(428, str(exc))
    except GmailForbidden as exc:
        raise HTTPException(403, str(exc))
    except GmailRateLimited as exc:
        raise HTTPException(429, str(exc))


@router.delete("/api/library/{download_id}")
def api_library_delete(download_id: str, request: Request):
    user_id = current_session_user(request)
    try:
        delete_item(user_id, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "niet gevonden")
    return {"deleted": download_id}


@router.post("/api/library/bulk")
def api_bulk(body: BulkIn, request: Request):
    user_id = current_session_user(request)
    if body.action not in ("delete", "revoke"):
        raise HTTPException(400, "onbekende actie")
    done, missing = [], []
    for download_id in body.download_ids[:200]:
        try:
            if body.action == "delete":
                delete_item(user_id, download_id)
            else:
                update_meta(user_id, download_id, linkStatus="revoked")
                audit(user_id, "link-revoked", download_id)
            done.append(download_id)
        except FileNotFoundError:
            missing.append(download_id)
    return {"done": done, "missing": missing}


@router.get("/api/export")
def api_export(request: Request):
    user_id = current_session_user(request)
    audit(user_id, "export", "")
    return export_tenant(user_id)


@router.get("/api/audit")
def api_audit(request: Request):
    return {"events": audit_events(current_session_user(request))}


@router.post("/api/consent/revoke")
def api_revoke_consent(request: Request):
    user_id = current_session_user(request)
    google_token_store.delete(user_id)
    audit(user_id, "consent-revoked", "")
    return {"revoked": True}


@router.delete("/api/account")
def api_delete_account(request: Request, confirm: str = ""):
    user_id = current_session_user(request)
    if confirm != "VERWIJDER":
        raise HTTPException(400, "bevestig met confirm=VERWIJDER")
    google_token_store.delete(user_id)
    delete_settings(user_id)
    delete_tenant_data(user_id)
    user_store.delete_user(user_id)
    return {"deleted": True}


# ─── legacy bearer APIs (Apps Script) ───────────────────────────────────────

@router.get("/api/downloads")
def api_downloads(user_id: str = Depends(require_user)):
    return [
        {"download_id": i.download_id, "subject": i.subject, "sender": i.sender,
         "date": i.date, "zip_size": i.zip_size,
         "attachment_count": i.attachment_count, "created_at": i.created_at}
        for i in list_items(user_id)
    ]


@router.get("/api/downloads/{download_id}")
def api_download_item(download_id: str, user_id: str = Depends(require_user)):
    for item in list_items(user_id):
        if item.download_id == download_id:
            return {
                "download_id": item.download_id, "subject": item.subject,
                "sender": item.sender, "date": item.date,
                "zip_size": item.zip_size,
                "attachment_count": item.attachment_count,
                "created_at": item.created_at,
                "download_url": download_url(
                    tenant_hash(user_id), item.download_id,
                    version=int(item.meta.get("linkVersion", 0))),
            }
    raise HTTPException(404, "not found")


@router.delete("/api/downloads/{download_id}")
def api_delete_item(download_id: str, user_id: str = Depends(require_user)):
    try:
        delete_item(user_id, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "not found")
    return {"deleted": download_id}


@router.post("/api/upload-eml")
async def upload_eml(request: Request, eml: UploadFile = File(...),
                     authorization: str | None = None):
    # Dashboard session or legacy bearer token.
    try:
        user_id = current_session_user(request)
    except HTTPException:
        from ..deps import bearer_token
        token = bearer_token(request.headers.get("authorization"))
        user_id = user_store.user_id_for_token(token) if token else None
        if not user_id:
            raise HTTPException(401, "login required")
    if not eml.filename or not eml.filename.lower().endswith(".eml"):
        raise HTTPException(400, "only .eml files are supported")
    limit = settings.MAX_EML_UPLOAD_MB * 1024 * 1024
    content = await eml.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(413, f".eml file exceeds {settings.MAX_EML_UPLOAD_MB} MB")
    message_id = hashlib.sha256(content).hexdigest()[:16]
    parsed = parse_message(content, message_id=message_id,
                           thread_id="upload-" + message_id)
    if parsed is None:
        raise HTTPException(400, "geen bijlagen gevonden in dit .eml-bestand")
    import base64
    parsed.payload.emlBase64 = base64.b64encode(content).decode("ascii")
    saved = save_email(user_id, parsed.payload)
    return {
        "downloadUrl": download_url(tenant_hash(user_id), saved.download_id),
        "downloadId": saved.download_id,
        "attachmentCount": len(parsed.payload.attachments),
    }


@router.post("/api/user/token")
def generate_user_token(request: Request):
    user_id = current_session_user(request)
    try:
        token = user_store.rotate_token(user_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    return {"token": token}


@router.get("/api/settings")
def get_sync_settings(request: Request):
    return user_settings_store.get(current_session_user(request))


@router.post("/api/settings")
def save_sync_settings(body: SettingsIn, request: Request):
    return user_settings_store.save(
        current_session_user(request), body.min_age_days, body.min_attachment_mb,
        sort_order=body.sort_order, exclude_labels=body.exclude_labels,
        exclude_senders=body.exclude_senders)
