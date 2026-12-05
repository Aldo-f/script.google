"""Session-gated settings/token APIs and bearer-gated download APIs."""
import hashlib

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel

from ..auth import current_session_user
from ..config import settings
from ..crypto import tenant_hash
from ..deps import download_url, require_user
from ..mime import parse_message
from ..settings_store import user_settings_store
from ..storage import delete_item, list_items, save_email
from ..users import user_store

router = APIRouter()


class SettingsIn(BaseModel):
    min_age_days: int
    min_attachment_mb: int


@router.get("/api/downloads")
def api_downloads(user_id: str = Depends(require_user)):
    return [
        {"download_id": i.download_id, "subject": i.subject, "sender": i.sender,
         "date": i.date, "zip_size": i.zip_size, "attachment_count": i.attachment_count,
         "created_at": i.created_at}
        for i in list_items(user_id)
    ]


@router.get("/api/downloads/{download_id}")
def api_download_item(download_id: str, user_id: str = Depends(require_user)):
    for item in list_items(user_id):
        if item.download_id == download_id:
            return {
                "download_id": item.download_id, "subject": item.subject,
                "sender": item.sender, "date": item.date, "zip_size": item.zip_size,
                "attachment_count": item.attachment_count, "created_at": item.created_at,
                "download_url": download_url(tenant_hash(user_id), item.download_id),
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
async def upload_eml(eml: UploadFile = File(...), user_id: str = Depends(require_user)):
    """Upload an .eml and store its real attachments (previously discarded)."""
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
    saved = save_email(user_id, parsed.payload)
    return {
        "downloadUrl": download_url(tenant_hash(user_id), saved.download_id),
        "downloadId": saved.download_id,
        "attachmentCount": len(parsed.payload.attachments),
    }


@router.post("/api/user/token")
def generate_user_token(request: Request):
    """Generate/rotate the logged-in user's personal Apps Script API token."""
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
        current_session_user(request), body.min_age_days, body.min_attachment_mb
    )
