"""Public landing, demo, waitlist, support FAB backend, terms, status.

Route A (closed beta) -> B (self-hosted). No trackers, no external
fonts/CDN: Material Web is vendored under /static/vendor/.
Support: mail to SUPPORT_EMAIL is source of truth; Telegram gets only
ticket id + category, never content or email address.
"""
import logging
import re
import threading
import time
import uuid

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, field_validator

from ..auth import current_session_user
from ..config import APP_VERSION, BUILD_ID, settings
from ..deps import templates
from ..emailer import send_support_email
from ..public_store import add_waitlist, audit_support, funnel

router = APIRouter()
log = logging.getLogger(__name__)
_rate: dict[str, list[float]] = {}
_lock = threading.Lock()
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _limited(key: str, limit: int = 5) -> bool:
    now = time.time()
    with _lock:
        hits = [t for t in _rate.get(key, []) if now - t < 3600]
        hits.append(now)
        _rate[key] = hits
        return len(hits) > limit


def _lang(request: Request) -> str:
    lang = request.query_params.get("lang", "")
    if lang in ("nl", "en"):
        return lang
    return "en" if "en" in request.headers.get("accept-language", "")[:2] else "nl"


def _ctx(request: Request, **extra):
    return {"lang": _lang(request), "version": APP_VERSION,
            "build": BUILD_ID, **extra}


@router.get("/landing", response_class=HTMLResponse)
def landing(request: Request):
    funnel("landing")
    return templates.TemplateResponse(request, "landing.html", _ctx(request))


@router.get("/demo", response_class=HTMLResponse)
def demo(request: Request):
    funnel("demo")
    return templates.TemplateResponse(request, "demo.html", _ctx(request))


@router.get("/terms", response_class=HTMLResponse)
def terms(request: Request):
    return templates.TemplateResponse(request, "terms.html", _ctx(request))


@router.get("/status", response_class=HTMLResponse)
def status_page(request: Request):
    return templates.TemplateResponse(
        request, "status.html",
        _ctx(request, beta=True))


class WaitlistIn(BaseModel):
    email: str
    gmail_full: str = ""
    lang: str = "nl"
    website: str = ""  # honeypot

    @field_validator("email")
    @classmethod
    def _email_ok(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL.match(v) or len(v) > 254:
            raise ValueError("ongeldig e-mailadres")
        return v


@router.post("/api/waitlist")
def waitlist(body: WaitlistIn, request: Request):
    if body.website:
        return {"ok": True}  # honeypot: silently accept
    client = request.client.host if request.client else "unknown"
    if _limited(f"waitlist:{client}"):
        raise HTTPException(429, "te veel aanvragen; probeer later opnieuw")
    wid = add_waitlist(body.email, body.gmail_full,
                       body.lang if body.lang in ("nl", "en") else "nl")
    funnel("waitlist")
    return {"ok": True, "id": wid,
            "message": "Je staat op de wachtlijst. We nodigen in golven uit."}


class SupportIn(BaseModel):
    category: str = "vraag"
    message: str
    email: str = ""
    tech_info: bool = False
    website: str = ""
    started_at: int = 0

    @field_validator("message")
    @classmethod
    def _msg_ok(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 5 or len(v) > 4000:
            raise ValueError("bericht moet 5-4000 tekens zijn")
        return v

    @field_validator("category")
    @classmethod
    def _cat_ok(cls, v: str) -> str:
        return v if v in ("bug", "vraag", "toegang", "privacy") else "vraag"


def _telegram_notify(ticket_id: str, category: str) -> None:
    token, chat = settings.TELEGRAM_BOT_TOKEN, settings.TELEGRAM_CHAT_ID
    if not token or not chat:
        return
    try:
        httpx.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat,
                  "text": f"Nieuw Gleaner supportticket #{ticket_id} "
                          f"({category}) — zie mail."},
            timeout=10)
    except Exception:
        log.warning("telegram notify failed (ticket %s)", ticket_id)


@router.post("/api/support")
def support(body: SupportIn, request: Request):
    if body.website:
        return {"ok": True, "ticket_id": "ok"}
    if body.started_at and time.time() * 1000 - body.started_at < 2000:
        raise HTTPException(429, "te snel verzonden; probeer opnieuw")
    client = request.client.host if request.client else "unknown"
    if _limited(f"support:{client}"):
        raise HTTPException(429, "te veel berichten; probeer later opnieuw")
    email = body.email.strip().lower()
    if not email:
        try:
            email = current_session_user(request)
        except HTTPException:
            email = ""
    if email and not _EMAIL.match(email):
        raise HTTPException(422, "ongeldig e-mailadres")
    ticket_id = uuid.uuid4().hex[:8]
    tech = ""
    if body.tech_info:
        tech = (f"\n\nTechnische info (opt-in): versie {APP_VERSION} "
                f"build {BUILD_ID}, browser: "
                f"{request.headers.get('user-agent', '')[:160]}")
    sent = send_support_email(ticket_id, body.category, email,
                              body.message + tech)
    audit_support(ticket_id, body.category)
    funnel("support")
    threading.Thread(target=_telegram_notify,
                     args=(ticket_id, body.category), daemon=True).start()
    if not sent:
        raise HTTPException(
            502, f"Mail versturen mislukte. Mail rechtstreeks naar "
                 f"{settings.SUPPORT_EMAIL} (ticket #{ticket_id}).")
    return {"ok": True, "ticket_id": ticket_id,
            "message": "Bedankt! Antwoord meestal binnen enkele dagen "
                       "(hobbyproject, best effort)."}
