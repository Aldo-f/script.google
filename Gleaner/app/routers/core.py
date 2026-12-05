"""Legacy webhook, admin API, signed download and health endpoints."""
import re

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from ..config import settings
from ..crypto import tenant_hash
from ..deps import download_url, require_admin, require_user, verify_download
from ..emailer import send_download_email
from ..storage import WebhookPayload, read_eml, read_zip_by_hash, save_email
from ..users import user_store

router = APIRouter()


class AddUserIn(BaseModel):
    user_id: str


@router.post("/admin/users", dependencies=[Depends(require_admin)])
def add_user(body: AddUserIn):
    try:
        token = user_store.add_user(body.user_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"user_id": body.user_id, "token": token}


@router.get("/admin/users", dependencies=[Depends(require_admin)])
def list_users():
    return user_store.list_users()


@router.post("/webhook/gmail-attachments")
def receive_attachments(payload: WebhookPayload, user_id: str = Depends(require_user)):
    saved = save_email(user_id, payload)
    tenant = tenant_hash(user_id)
    url = download_url(tenant, saved.download_id)

    match = re.search(r"<(.+?)>", payload.from_)
    recipient = match.group(1) if match else payload.from_
    send_download_email(recipient, payload.subject, url, saved.zip_size, saved.attachment_count)

    return {
        "downloadUrl": url,
        "zipSize": saved.zip_size,
        "attachmentCount": saved.attachment_count,
        "downloadId": saved.download_id,
    }


@router.get("/download/{tenant}/{download_id}")
def download(tenant: str, download_id: str, sig: str = Query(...),
             exp: int | None = Query(None)):
    if not verify_download(tenant, download_id, sig, exp):
        raise HTTPException(403, "invalid or expired signature")
    try:
        blob = read_zip_by_hash(tenant, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "not found")
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{download_id}-attachments.zip"'},
    )


@router.get("/health")
def health():
    return {
        "status": "ok",
        "storage": str(settings.STORAGE_ROOT),
        "users": len(user_store.list_users()),
        "auth": "google-oauth+session",
        "encryption": "fernet/hkdf",
        "gmail": "oauth-refresh-token+manual-sync",
    }

@router.get("/api/eml/{download_id}")
def get_eml_backup(download_id: str, user_id: str = Depends(require_user)):
    """Return the stored original .eml for rollback (per-user)."""
    try:
        eml = read_eml(user_id, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "EML backup not found")
    return Response(
        content=eml,
        media_type="message/rfc822",
        headers={"Content-Disposition": f"attachment; filename=\"{download_id}.eml\""},
    )
