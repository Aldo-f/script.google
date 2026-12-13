"""Gleaner — multi-tenant Gmail attachment webhook + web UI."""
import hashlib
import hmac
import secrets
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from .config import settings
from .crypto import tenant_hash
from .emailer import send_download_email
from .storage import (
    WebhookPayload,
    claim_notification,
    delete_item,
    enqueue_notification,
    list_items,
    pending_notifications,
    purge_expired,
    read_meta_by_hash,
    read_zip_by_hash,
    record_notification_attempt,
    remove_notification,
    save_email,
    validate_download_id,
)
from .users import is_valid_email, normalize_user_id, user_store

settings.validate()
user_store.load()


# ─── background maintenance: retention purge + notification outbox ─────────
# Runs once at startup and then periodically for the life of the process
# (previously the retention purge only ran at import, so a long-lived
# process never purged again, and a failed notification email was lost).

_MAX_NOTIFICATION_ATTEMPTS = 100
_maintenance_stop = threading.Event()
_retry_lock = threading.Lock()
_last_purge_at = 0.0


def _retry_pending_notifications() -> int:
    """Serialize retry passes, then re-send due queued notifications.

    A second concurrent pass (maintenance loop vs duplicate webhook) returns
    immediately; claim_notification additionally guards across processes.
    """
    if not _retry_lock.acquire(blocking=False):
        return 0
    try:
        return _retry_pending_notifications_locked()
    finally:
        _retry_lock.release()


def _retry_pending_notifications_locked() -> int:
    """Re-send queued notification emails whose backoff has elapsed.

    Entries store only (tenant, download_id); recipient/subject/sizes are
    rebuilt from the item's encrypted metadata and a fresh signed URL is
    generated, so no bearer credential is ever persisted. Returns how many
    notifications were delivered.
    """
    sent = 0
    now = datetime.now()
    for entry in pending_notifications():
        tenant, download_id = entry["tenant"], entry["download_id"]
        try:
            next_attempt = datetime.fromisoformat(entry.get("next_attempt_at", ""))
        except ValueError:
            next_attempt = now
        if next_attempt > now:
            continue
        user_id = user_store.user_id_for_tenant(tenant)
        if not user_id or user_store.is_download_revoked(tenant, download_id):
            remove_notification(tenant, download_id)
            continue
        try:
            meta = read_meta_by_hash(tenant, download_id)
        except (FileNotFoundError, ValueError, UnicodeDecodeError):
            # Archive deleted/purged or unreadable: nothing left to notify.
            remove_notification(tenant, download_id)
            continue
        recipient = meta.get("notifyEmail") or user_id
        if not claim_notification(tenant, download_id):
            continue  # another pass/process is already sending this one
        try:
            delivered = send_download_email(
                recipient,
                meta.get("subject", ""),
                download_url(tenant, download_id),
                meta.get("zipSize", 0),
                meta.get("attachmentCount", 0),
            )
        except Exception as exc:  # emailer normally returns False instead
            print(f"[EMAIL ERROR] {exc}")
            delivered = False
        if delivered:
            remove_notification(tenant, download_id)
            sent += 1
        else:
            attempts = int(entry.get("attempts", 0)) + 1
            delay = min(3600, 60 * 2 ** min(attempts, 6))
            recorded = record_notification_attempt(tenant, download_id, delay)
            if recorded >= _MAX_NOTIFICATION_ATTEMPTS:
                print(f"[EMAIL ERROR] giving up on notification for {download_id} "
                      f"after {recorded} attempts")
                remove_notification(tenant, download_id)
    return sent


def _run_maintenance() -> None:
    global _last_purge_at
    try:
        _retry_pending_notifications()
    except Exception as exc:  # pragma: no cover - background best effort
        print(f"[OUTBOX] retry failed: {exc}")
    # Purge at most hourly, however often the outbox is retried.
    if settings.RETENTION_DAYS > 0 and time.monotonic() - _last_purge_at >= 3600:
        _last_purge_at = time.monotonic()
        try:
            purge_expired(settings.RETENTION_DAYS)
        except Exception as exc:  # pragma: no cover - background best effort
            print(f"[RETENTION] purge failed: {exc}")


def _maintenance_loop() -> None:
    _run_maintenance()
    interval = settings.MAINTENANCE_INTERVAL_SECONDS
    if interval <= 0:
        return
    while not _maintenance_stop.wait(interval):
        _run_maintenance()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _maintenance_stop.clear()
    thread = threading.Thread(target=_maintenance_loop, name="gleaner-maintenance",
                              daemon=True)
    thread.start()
    try:
        yield
    finally:
        _maintenance_stop.set()
        thread.join(timeout=5)


app = FastAPI(title="Gleaner Webhook", version="3.0.0", lifespan=_lifespan)

_BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(_BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(_BASE_DIR / "static")), name="static")


# Material Web Components and the Material Symbols font are self-hosted under
# /static/vendor/, so the CSP needs no third-party origins.
_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    # Inline onsubmit confirm() handlers on destructive fallback forms must
    # keep working if app.js itself fails to load; script blocks stay blocked.
    "script-src-attr 'unsafe-inline'; "
    "style-src 'self'; "
    "font-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", _CONTENT_SECURITY_POLICY)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    # Signed download URLs are bearer credentials; never leak them via Referer.
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    if settings.PUBLIC_BASE_URL.startswith("https://"):
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


# ─── helpers ────────────────────────────────────────────────────────────────

def _digest_eq(a: str, b: str) -> bool:
    """Constant-time string comparison that tolerates non-ASCII input
    (hmac.compare_digest raises TypeError for non-ASCII str operands)."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def sign_download(tenant: str, download_id: str, exp: int = 0) -> str:
    msg = f"{tenant}:{download_id}:{exp}".encode()
    return hmac.new(settings.SIGNING_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:32]


def verify_download(tenant: str, download_id: str, sig: str,
                    exp: int | str | None = None) -> bool:
    if exp is None or not sig:
        return False
    try:
        exp_i = int(exp)
    except (TypeError, ValueError):
        return False
    if settings.DOWNLOAD_TTL_HOURS > 0 and exp_i < int(datetime.now().timestamp()):
        return False
    return _digest_eq(sign_download(tenant, download_id, exp_i), sig)


def download_url(tenant: str, download_id: str) -> str:
    ttl = settings.DOWNLOAD_TTL_HOURS
    exp = int((datetime.now() + timedelta(hours=ttl)).timestamp()) if ttl > 0 else 0
    sig = sign_download(tenant, download_id, exp)
    return (
        f"{settings.PUBLIC_BASE_URL}/download/{quote(tenant, safe='')}/{quote(download_id, safe='')}"
        f"?exp={exp}&sig={sig}"
    )


def bearer_token(authorization: str | None) -> str | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    return authorization[7:]


def require_user(request: Request, authorization: str | None = Header(default=None)) -> str:
    """Accept either a bearer token (Apps Script) or an owner session (browser)."""
    token = bearer_token(authorization)
    if token:
        user_id = user_store.user_id_for_token(token)
        if not user_id:
            raise HTTPException(401, "invalid token")
        return user_id
    session = _session(request)
    if session:
        return session["user_id"]
    raise HTTPException(401, "missing bearer token or session")


def require_admin(authorization: str | None = Header(default=None)) -> None:
    token = bearer_token(authorization)
    if not token:
        raise HTTPException(401, "missing admin token")
    if not settings.ADMIN_TOKEN or not _digest_eq(token, settings.ADMIN_TOKEN):
        raise HTTPException(403, "invalid admin token")


def _html_error(request: Request, status: int, message: str, code: str):
    """Friendly HTML for browsers; plain JSON for API clients."""
    if "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(
            request=request, name="error.html",
            context={"page_title": "Gleaner — Error", "message": message, "code": code},
            status_code=status,
        )
    return JSONResponse(status_code=status, content={"detail": message})


# ─── admin API ──────────────────────────────────────────────────────────────

class AddUserIn(BaseModel):
    user_id: str


@app.post("/admin/users", dependencies=[Depends(require_admin)])
def add_user(body: AddUserIn):
    try:
        # User ids are email addresses; reject anything else (including ids
        # containing the "|" session delimiter) before it reaches the store.
        user_id = normalize_user_id(body.user_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    try:
        token = user_store.add_user(user_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"user_id": user_id, "token": token}


@app.get("/admin/users", dependencies=[Depends(require_admin)])
def list_users():
    return user_store.list_users()


@app.post("/admin/users/{user_id}/revoke", dependencies=[Depends(require_admin)])
def admin_revoke_user(user_id: str):
    try:
        user_store.revoke_user(user_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    return {"revoked": user_id}


@app.post("/admin/users/{user_id}/rotate-token", dependencies=[Depends(require_admin)])
def admin_rotate_token(user_id: str):
    try:
        token = user_store.rotate_token(user_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    return {"user_id": user_id, "token": token}


# ─── webhook ────────────────────────────────────────────────────────────────

@app.post("/webhook/gmail-attachments")
def receive_attachments(payload: WebhookPayload, user_id: str = Depends(require_user)):
    if payload.notifyEmail and not is_valid_email(payload.notifyEmail):
        raise HTTPException(400, "notifyEmail must be a valid email address")
    try:
        saved = save_email(user_id, payload)
    except ValueError as exc:
        # e.g. an attachment whose base64Data is not strict base64.
        raise HTTPException(400, str(exc))
    tenant = tenant_hash(user_id)
    url = download_url(tenant, saved.download_id)

    # The registered owner is the default recipient. The payload's "from"
    # address is never trusted; an explicit notifyEmail may override it.
    # A duplicate (retried) webhook reuses the archive and does not email
    # again; if its notification is still queued, the outbox retry below
    # gives it another chance. A failed send is queued durably in the
    # outbox and retried by the maintenance loop instead of being lost.
    queued = False
    if saved.duplicate:
        _retry_pending_notifications()
        queued = any(
            e["tenant"] == tenant and e["download_id"] == saved.download_id
            for e in pending_notifications()
        )
    else:
        recipient = payload.notifyEmail or user_id
        try:
            delivered = send_download_email(
                recipient, payload.subject, url, saved.zip_size, saved.attachment_count
            )
        except Exception as exc:  # emailer normally returns False instead
            print(f"[EMAIL ERROR] {exc}")
            delivered = False
        if not delivered:
            enqueue_notification(tenant, saved.download_id)
            queued = True

    return {
        "downloadUrl": url,
        "zipSize": saved.zip_size,
        "attachmentCount": saved.attachment_count,
        "attachmentBytes": saved.attachment_bytes,
        "downloadId": saved.download_id,
        "duplicate": saved.duplicate,
        "notificationQueued": queued,
    }


# ─── downloads (signed, no login) ───────────────────────────────────────────

@app.get("/download/{tenant}/{download_id}")
def download(request: Request, tenant: str, download_id: str,
             sig: str = Query(...), exp: int = Query(...)):
    if not verify_download(tenant, download_id, sig, exp):
        return _html_error(request, 403,
                           "This download link is invalid or has expired. "
                           "Ask the owner for a new link, or log in to your Gleaner dashboard.",
                           "expired-link")
    if user_store.is_download_revoked(tenant, download_id):
        return _html_error(request, 403, "The owner has revoked this download link.",
                           "revoked-link")
    try:
        validate_download_id(download_id)
        blob = read_zip_by_hash(tenant, download_id)
    except FileNotFoundError:
        return _html_error(request, 404, "That archive was not found. It may have been deleted.",
                           "not-found")
    except ValueError:
        return _html_error(request, 400, "Invalid download link.", "invalid-link")
    safe_name = quote(download_id, safe="")
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{safe_name}-attachments.zip"},
    )


# ─── user API (bearer, unchanged) ───────────────────────────────────────────

@app.get("/api/downloads")
def api_downloads(user_id: str = Depends(require_user)):
    return [
        {"download_id": i.download_id, "subject": i.subject, "sender": i.sender,
         "date": i.date, "zip_size": i.zip_size, "attachment_count": i.attachment_count,
         "attachment_bytes": i.attachment_bytes, "created_at": i.created_at}
        for i in list_items(user_id)
    ]


@app.get("/api/downloads/{download_id}")
def api_download_item(download_id: str, user_id: str = Depends(require_user)):
    for item in list_items(user_id):
        if item.download_id == download_id:
            return {
                "download_id": item.download_id, "subject": item.subject,
                "sender": item.sender, "date": item.date, "zip_size": item.zip_size,
                "attachment_count": item.attachment_count,
                "attachment_bytes": item.attachment_bytes, "created_at": item.created_at,
                "download_url": download_url(tenant_hash(user_id), item.download_id),
            }
    raise HTTPException(404, "not found")


@app.post("/api/downloads/{download_id}/revoke")
def api_revoke_download(download_id: str, user_id: str = Depends(require_user)):
    if not any(i.download_id == download_id for i in list_items(user_id)):
        raise HTTPException(404, "not found")
    user_store.revoke_download(user_id, download_id)
    return {"revoked": download_id}


@app.delete("/api/downloads/{download_id}")
def api_delete_item(download_id: str, user_id: str = Depends(require_user)):
    try:
        delete_item(user_id, download_id)
    except FileNotFoundError:
        raise HTTPException(404, "not found")
    except ValueError:
        raise HTTPException(400, "invalid download id")
    return {"deleted": download_id}


# ─── sessions & CSRF ────────────────────────────────────────────────────────

SESSION_COOKIE = "gleaner_session"
ADMIN_SESSION_COOKIE = "gleaner_admin_session"
LOGIN_CSRF_COOKIE = "gleaner_login_csrf"
SESSION_TTL_HOURS = 24


def _sign_value(body: str) -> str:
    mac = hmac.new(settings.SIGNING_SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}|{mac}"


def _verify_value(value: str | None) -> list[str] | None:
    if not value:
        return None
    body, _, mac = value.rpartition("|")
    if not body:
        return None
    expected = hmac.new(settings.SIGNING_SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]
    if not _digest_eq(mac, expected):
        return None
    return body.split("|")


def sign_session(user_id: str, exp: int, csrf: str) -> str:
    return _sign_value(f"{user_id}|{exp}|{csrf}")


def read_session(cookie: str | None) -> dict | None:
    parts = _verify_value(cookie)
    if not parts or len(parts) != 3:
        return None
    user_id, exp, csrf = parts
    try:
        exp_i = int(exp)
    except ValueError:
        return None
    if exp_i < int(datetime.now().timestamp()):
        return None
    if user_store.is_user_revoked(user_id):
        return None
    return {"user_id": user_id, "csrf": csrf}


def read_admin_session(cookie: str | None) -> dict | None:
    parts = _verify_value(cookie)
    if not parts or len(parts) != 3 or parts[0] != "admin":
        return None
    try:
        exp_i = int(parts[1])
    except ValueError:
        return None
    if exp_i < int(datetime.now().timestamp()):
        return None
    return {"csrf": parts[2]}


def _session(request: Request) -> dict | None:
    return read_session(request.cookies.get(SESSION_COOKIE))


def _admin_session(request: Request) -> dict | None:
    return read_admin_session(request.cookies.get(ADMIN_SESSION_COOKIE))


def _csrf_ok(session: dict, token: str | None) -> bool:
    return bool(token and _digest_eq(session["csrf"], token))


def _new_login_csrf() -> str:
    return secrets.token_urlsafe(24)


def _set_login_cookie(response: Response, token: str) -> None:
    response.set_cookie(LOGIN_CSRF_COOKIE, token, httponly=False,
                        secure=settings.SECURE_COOKIES, samesite="lax", max_age=600)


def _require_owner(request: Request, authorization: str | None = Header(default=None)) -> str:
    session = _session(request)
    if session:
        return session["user_id"]
    return require_user(request, authorization)


# ─── login / logout (HTML) ──────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    csrf = _new_login_csrf()
    response = templates.TemplateResponse(
        request=request, name="login.html",
        context={"page_title": "Gleaner — Sign in", "csrf_token": csrf, "error": None},
    )
    _set_login_cookie(response, csrf)
    return response


@app.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, token: str = Form(""), csrf_token: str = Form("")):
    cookie_csrf = request.cookies.get(LOGIN_CSRF_COOKIE)
    # Browser POSTs must present the login CSRF cookie and matching hidden
    # field; omitting the field is not a bypass. The only non-browser path
    # is presenting the same token as an Authorization: Bearer header, which
    # a cross-site form cannot do.
    bearer = bearer_token(request.headers.get("authorization"))
    token_only_api = bool(bearer and token and _digest_eq(bearer, token))
    if not token_only_api and (
        not cookie_csrf or not csrf_token or not _digest_eq(cookie_csrf, csrf_token)
    ):
        csrf = _new_login_csrf()
        response = templates.TemplateResponse(
            request=request, name="login.html",
            context={"page_title": "Gleaner — Sign in", "csrf_token": csrf,
                     "error": "Your session expired. Please try again."},
            status_code=403,
        )
        _set_login_cookie(response, csrf)
        return response

    user_id = user_store.user_id_for_token(token)
    if not user_id:
        csrf = _new_login_csrf()
        response = templates.TemplateResponse(
            request=request, name="login.html",
            context={"page_title": "Gleaner — Sign in", "csrf_token": csrf,
                     "error": "That token is not valid. Ask your Gleaner administrator for a new one."},
            status_code=403,
        )
        _set_login_cookie(response, csrf)
        return response

    exp = int((datetime.now() + timedelta(hours=SESSION_TTL_HOURS)).timestamp())
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(SESSION_COOKIE, sign_session(user_id, exp, _new_login_csrf()),
                        httponly=True, secure=settings.SECURE_COOKIES, samesite="lax",
                        max_age=SESSION_TTL_HOURS * 3600)
    response.delete_cookie(LOGIN_CSRF_COOKIE)
    return response


@app.get("/logout")
def logout():
    return RedirectResponse("/login", status_code=303)


@app.post("/ui/logout")
def ui_logout(request: Request, csrf_token: str = Form("")):
    session = _session(request)
    if not session or not _csrf_ok(session, csrf_token):
        return _html_error(request, 403, "Your session expired. Please log in again.", "csrf")
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    return response


# ─── dashboard (HTML) ───────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, notice: str | None = None):
    session = _session(request)
    if not session:
        return RedirectResponse("/login", status_code=303)
    user_id = session["user_id"]
    tenant = tenant_hash(user_id)
    items = [
        {
            "download_id": i.download_id,
            "subject": i.subject,
            "sender": i.sender,
            "date": i.date[:10],
            "zip_size": i.zip_size,
            "attachment_bytes": i.attachment_bytes,
            "size_mb": f"{i.zip_size / 1024 / 1024:.1f}",
            "attachment_mb": f"{i.attachment_bytes / 1024 / 1024:.1f}",
            "attachment_count": i.attachment_count,
            "url": download_url(tenant, i.download_id),
        }
        for i in list_items(user_id)
    ]
    return templates.TemplateResponse(
        request=request, name="dashboard.html",
        context={
            "page_title": "Gleaner — My archives",
            "items": items,
            "total_mb": f"{sum(i['zip_size'] for i in items) / 1024 / 1024:.1f}",
            "total_attachment_mb": f"{sum(i['attachment_bytes'] for i in items) / 1024 / 1024:.1f}",
            "user_email": user_id,
            "csrf_token": session["csrf"],
            "notice": notice,
        },
    )



def _confirm_page(request: Request, *, message: str, action: str,
                  csrf_token: str, confirm_label: str, cancel_url: str):
    """Server-side confirmation for destructive UI actions.

    The JS layers set confirmed=1 after their dialog; a POST without it
    (JavaScript disabled or app.js failed) gets this page instead of
    acting immediately.
    """
    return templates.TemplateResponse(
        request=request, name="confirm.html",
        context={"page_title": "Gleaner — Please confirm", "message": message,
                 "action": action, "csrf_token": csrf_token,
                 "confirm_label": confirm_label, "cancel_url": cancel_url},
    )

@app.post("/ui/downloads/{download_id}/revoke")
def ui_revoke_download(request: Request, download_id: str, csrf_token: str = Form(""), confirmed: str = Form("")):
    session = _session(request)
    if not session:
        return RedirectResponse("/login", status_code=303)
    if not _csrf_ok(session, csrf_token):
        return _html_error(request, 403, "Your session expired. Please log in again.", "csrf")
    user_id = session["user_id"]
    item = next((i for i in list_items(user_id) if i.download_id == download_id), None)
    if item is None:
        return _html_error(request, 404, "That archive was not found.", "not-found")
    if confirmed != "1":
        return _confirm_page(
            request,
            message=f'Revoke the download link for "{item.subject}"? The archive itself stays.',
            action=f"/ui/downloads/{quote(download_id, safe='')}/revoke", csrf_token=csrf_token,
            confirm_label="Revoke link", cancel_url="/")
    user_store.revoke_download(user_id, download_id)
    return RedirectResponse("/?notice=link-revoked", status_code=303)


@app.post("/ui/downloads/{download_id}/delete")
def ui_delete_download(request: Request, download_id: str, csrf_token: str = Form(""), confirmed: str = Form("")):
    session = _session(request)
    if not session:
        return RedirectResponse("/login", status_code=303)
    if not _csrf_ok(session, csrf_token):
        return _html_error(request, 403, "Your session expired. Please log in again.", "csrf")
    if confirmed != "1":
        item = next((i for i in list_items(session["user_id"])
                     if i.download_id == download_id), None)
        if item is None:
            return _html_error(request, 404, "That archive was not found.", "not-found")
        return _confirm_page(
            request,
            message=f'Permanently delete "{item.subject}"? This cannot be undone.',
            action=f"/ui/downloads/{quote(download_id, safe='')}/delete", csrf_token=csrf_token,
            confirm_label="Delete", cancel_url="/")
    try:
        delete_item(session["user_id"], download_id)
    except FileNotFoundError:
        return _html_error(request, 404, "That archive was not found.", "not-found")
    except ValueError:
        return _html_error(request, 400, "Invalid archive id.", "invalid-link")
    return RedirectResponse("/?notice=deleted", status_code=303)


# ─── admin UI ───────────────────────────────────────────────────────────────

def _admin_page(request: Request, **extra):
    session = _admin_session(request)
    context = {
        "page_title": "Gleaner — Admin",
        "users": user_store.list_users(),
        "csrf_token": session["csrf"] if session else "",
        "notice": request.query_params.get("notice"),
        "new_token": None,
    }
    context.update(extra)
    return templates.TemplateResponse(request=request, name="admin.html", context=context)


def _admin_login_page(request: Request, error: str | None = None):
    csrf = _new_login_csrf()
    response = templates.TemplateResponse(
        request=request, name="admin_login.html",
        context={"page_title": "Gleaner — Admin sign in", "csrf_token": csrf, "error": error},
        status_code=403 if error else 200,
    )
    _set_login_cookie(response, csrf)
    return response


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    if not _admin_session(request):
        return _admin_login_page(request)
    return _admin_page(request)


@app.post("/admin/ui/login", response_class=HTMLResponse)
def admin_ui_login(request: Request, token: str = Form(""), csrf_token: str = Form("")):
    cookie_csrf = request.cookies.get(LOGIN_CSRF_COOKIE)
    if not cookie_csrf or not _digest_eq(cookie_csrf, csrf_token):
        return _admin_login_page(request, "Your session expired. Please try again.")
    if not settings.ADMIN_TOKEN or not _digest_eq(token, settings.ADMIN_TOKEN):
        return _admin_login_page(request, "That admin token is not valid.")

    exp = int((datetime.now() + timedelta(hours=SESSION_TTL_HOURS)).timestamp())
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie(ADMIN_SESSION_COOKIE, _sign_value(f"admin|{exp}|{_new_login_csrf()}"),
                        httponly=True, secure=settings.SECURE_COOKIES, samesite="lax",
                        max_age=SESSION_TTL_HOURS * 3600)
    response.delete_cookie(LOGIN_CSRF_COOKIE)
    return response


@app.post("/admin/ui/logout")
def admin_ui_logout(request: Request, csrf_token: str = Form("")):
    session = _admin_session(request)
    if not session or not _csrf_ok(session, csrf_token):
        return _html_error(request, 403, "Your session expired. Please sign in again.", "csrf")
    response = RedirectResponse("/admin", status_code=303)
    response.delete_cookie(ADMIN_SESSION_COOKIE)
    return response


def _admin_guard(request: Request, csrf_token: str):
    session = _admin_session(request)
    if not session:
        return None, RedirectResponse("/admin", status_code=303)
    if not _csrf_ok(session, csrf_token):
        return None, _html_error(request, 403, "Your session expired. Please sign in again.", "csrf")
    return session, None


@app.post("/admin/ui/users", response_class=HTMLResponse)
def admin_ui_add_user(request: Request, user_id: str = Form(""), csrf_token: str = Form("")):
    session, error = _admin_guard(request, csrf_token)
    if error:
        return error
    try:
        token = user_store.add_user(user_id.strip())
    except ValueError as exc:
        return _admin_page(request, error=str(exc))
    return _admin_page(request, new_token=token, notice="user-created")


@app.post("/admin/ui/users/{user_id}/revoke")
def admin_ui_revoke_user(request: Request, user_id: str, csrf_token: str = Form(""), confirmed: str = Form("")):
    session, error = _admin_guard(request, csrf_token)
    if error:
        return error
    if confirmed != "1":
        return _confirm_page(
            request, message=f"Revoke all access for {user_id}? This cannot be undone.",
            action=f"/admin/ui/users/{quote(user_id, safe='')}/revoke", csrf_token=csrf_token,
            confirm_label="Revoke user", cancel_url="/admin")
    try:
        user_store.revoke_user(user_id)
    except ValueError as exc:
        return _admin_page(request, error=str(exc))
    return RedirectResponse("/admin?notice=user-revoked", status_code=303)


@app.post("/admin/ui/users/{user_id}/rotate-token")
def admin_ui_rotate_token(request: Request, user_id: str, csrf_token: str = Form(""), confirmed: str = Form("")):
    session, error = _admin_guard(request, csrf_token)
    if error:
        return error
    if confirmed != "1":
        return _confirm_page(
            request,
            message=f"Rotate the token for {user_id}? The current token will stop working immediately.",
            action=f"/admin/ui/users/{quote(user_id, safe='')}/rotate-token", csrf_token=csrf_token,
            confirm_label="Rotate token", cancel_url="/admin")
    try:
        token = user_store.rotate_token(user_id)
    except ValueError as exc:
        return _admin_page(request, error=str(exc))
    return _admin_page(request, new_token=token, notice="token-rotated")


# ─── health ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {
        "status": "ok",
        "storage": str(settings.STORAGE_ROOT),
        "users": len(user_store.list_users()),
        "auth": "bearer+session",
        "encryption": "fernet/hkdf",
    }
