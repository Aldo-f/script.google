"""Login page, Google OAuth start/callback and logout."""
import time
import urllib.parse

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import auth as auth_module
from ..auth import (SESSION_COOKIE, SESSION_TTL_HOURS, google_auth_url,
                    read_state, sanitize_next, sign_state)
from ..config import settings
from ..deps import templates
from ..google_tokens import google_token_store
from ..users import user_store

router = APIRouter()


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = ""):
    """Show the Dutch login screen instead of a bare 401."""
    return templates.TemplateResponse(
        request, "login.html",
        {"next_path": urllib.parse.quote(sanitize_next(next), safe="")},
    )


@router.get("/auth/google/start")
def google_start(next: str = ""):
    """Send the browser to Google with a signed, relative next-path in state."""
    state = sign_state(next)
    return RedirectResponse(google_auth_url(state=state), status_code=302)


@router.get("/auth/google/callback")
def auth_google_callback(code: str | None = None, state: str | None = None,
                         error: str | None = None):
    """Exchange the code, persist the refresh token, create the session."""
    if error:
        raise HTTPException(400, f"Google login geannuleerd: {error}")
    if not code:
        raise HTTPException(400, "missing code")
    try:
        user_info = auth_module.exchange_google_code(code)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    email = user_info["email"]
    try:
        user_store.add_user(email)
    except ValueError:
        pass  # already known: keep the existing Apps Script token

    # Google only returns this on offline+consent authorisations. When it is
    # absent keep the previously stored token instead of dropping Gmail access.
    google_token_store.save(email, user_info.get("refresh_token"))

    exp = int(time.time()) + SESSION_TTL_HOURS * 3600
    cookie = auth_module.sign_session(email, exp)
    resp = RedirectResponse(read_state(state), status_code=302)
    resp.set_cookie(
        SESSION_COOKIE,
        cookie,
        httponly=True,
        secure=settings.PUBLIC_BASE_URL.startswith("https://"),
        samesite="lax",
        max_age=SESSION_TTL_HOURS * 3600,
    )
    return resp


@router.get("/logout")
def logout():
    """Clear the session cookie and send the user back to the login screen."""
    resp = RedirectResponse("/login", status_code=302)
    resp.delete_cookie(SESSION_COOKIE)
    return resp
