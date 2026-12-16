"""Legacy webhook, admin API, signed download, health and privacy."""
import re
import threading
import time
import urllib.parse
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from ..auth import SESSION_COOKIE, read_session
from ..config import APP_VERSION, BUILD_ID, settings
from ..crypto import tenant_hash
from ..deps import download_url, require_admin, require_user, verify_download
from ..emailer import send_download_email
from ..storage import (WebhookPayload, get_meta_by_hash,
                       increment_downloads_by_hash, read_eml,
                       read_zip_by_hash, save_email)
from ..users import user_store

router = APIRouter()
_rate: dict[str, list[float]] = {}
_rate_lock = threading.Lock()


def _rate_limited(key: str) -> bool:
    limit = settings.DOWNLOAD_RATE_LIMIT_PER_MINUTE
    if limit <= 0:
        return False
    now = time.time()
    with _rate_lock:
        hits = [t for t in _rate.get(key, []) if now - t < 60]
        hits.append(now)
        _rate[key] = hits
        return len(hits) > limit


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
    # Notification only to the owner, never to the original sender.
    try:
        send_download_email(user_id, payload.subject, url, saved.zip_size,
                            saved.attachment_count)
    except Exception:
        pass
    return {
        "downloadUrl": url,
        "zipSize": saved.zip_size,
        "attachmentCount": saved.attachment_count,
        "downloadId": saved.download_id,
    }


@router.get("/download/{tenant}/{download_id}")
def download(request: Request, tenant: str, download_id: str,
             sig: str = Query(...), exp: int | None = Query(None),
             dl: int = Query(0)):
    client = request.client.host if request.client else "unknown"
    if _rate_limited(f"{client}:{tenant}:{download_id}"):
        raise HTTPException(429, "te veel downloads; probeer later opnieuw",
                            headers={"Retry-After": "60"})
    try:
        meta = get_meta_by_hash(tenant, download_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "niet gevonden")
    if meta.get("linkStatus") == "revoked":
        raise HTTPException(410, "deze downloadlink is ingetrokken door de eigenaar")
    version = int(meta.get("linkVersion", 0))
    if not verify_download(tenant, download_id, sig, exp, version):
        raise HTTPException(403, "ongeldige of verlopen downloadlink")
    if meta.get("loginRequired"):
        session_user = read_session(request.cookies.get(SESSION_COOKIE))
        if not session_user or tenant_hash(session_user) != tenant:
            return RedirectResponse(
                "/login?next=" + urllib.parse.quote(
                    str(request.url.path) + "?" + str(request.url.query), safe=""),
                status_code=302)
    accept = request.headers.get("accept", "")
    if not dl and "text/html" in accept:
        names = "".join(
            f"<li>{escape(a.get('filename',''))} "
            f"({a.get('size',0)/1024/1024:.2f} MB)</li>"
            for a in meta.get("attachments", []))
        href = escape(str(request.url) + "&dl=1", quote=True)
        return HTMLResponse(
            "<!doctype html><html lang='nl'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Bijlagen downloaden — Gleaner</title></head>"
            "<body style='font-family:system-ui;margin:24px;max-width:640px'>"
            "<h1>Bijlagen uit een e-mail</h1>"
            f"<p>Onderwerp: <strong>{escape(str(meta.get('subject','')))}</strong><br>"
            f"Oorspronkelijke datum: {escape(str(meta.get('date',''))[:10])}</p>"
            f"<ul>{names}</ul>"
            f"<p><a href='{href}' style='display:inline-block;padding:14px 22px;"
            "background:#1a73e8;color:#fff;border-radius:8px;text-decoration:none'>"
            "Download alle bijlagen (zip)</a></p>"
            "<p>Beheer van deze bijlagen kan alleen na inloggen als eigenaar.</p>"
            "</body></html>")
    try:
        blob = read_zip_by_hash(tenant, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "niet gevonden")
    increment_downloads_by_hash(tenant, download_id)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", download_id)
    return Response(
        content=blob, media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe}-attachments.zip"'})


@router.get("/health")
def health():
    return {
        "status": "ok",
        "version": APP_VERSION,
        "build": BUILD_ID,
        "users": len(user_store.list_users()),
        "auth": "google-oauth+session",
        "encryption": "fernet/hkdf",
        "gmail": "oauth-refresh-token+manual-sync",
    }


@router.get("/privacy", response_class=HTMLResponse)
def privacy():
    return HTMLResponse(
        "<!doctype html><html lang='nl'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Privacy — Gleaner</title></head>"
        "<body style='font-family:system-ui;margin:24px;max-width:760px;line-height:1.6'>"
        "<h1>Privacyverklaring Gleaner</h1>"
        "<p>Gleaner archiveert grote bijlagen uit je eigen Gmail naar "
        "versleutelde opslag op de server van de eigenaar en vervangt de mail "
        "door een kopie met downloadlink. Er wordt niets verstuurd naar de "
        "oorspronkelijke afzenders of ontvangers.</p>"
        "<h2>Welke gegevens</h2><p>Alleen wat nodig is: bijlagen, de originele "
        "mail (.eml), onderwerp/afzender/ontvangers/datum en download-audit. "
        "Alles versleuteld per gebruiker; geen analytics, geen "
        "inhoudsindexering, geen externe diensten behalve Google (Gmail/OAuth) "
        "en de mailserver voor de samenvatting aan jezelf.</p>"
        "<h2>Bewaring en rechten</h2><p>Bijlagen blijven tot je ze verwijdert "
        "of je account sluit. In de app kun je exporteren, links intrekken, "
        "Gmail-toegang intrekken en je account volledig verwijderen. "
        "Auditlogs worden maximaal 90 dagen bewaard.</p>"
        "<h2>Downloadlinks</h2><p>Een link werkt zonder inloggen voor wie hem "
        "heeft; beheer kan alleen na inloggen. Links zijn intrekbaar en "
        "optioneel alleen voor de ingelogde eigenaar.</p>"
        "<p><a href='/login'>Naar inloggen</a></p></body></html>")


@router.get("/api/eml/{download_id}")
def get_eml_backup(download_id: str, user_id: str = Depends(require_user)):
    try:
        eml = read_eml(user_id, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "EML backup not found")
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", download_id)
    return Response(
        content=eml, media_type="message/rfc822",
        headers={"Content-Disposition": f'attachment; filename="{safe}.eml"'})
