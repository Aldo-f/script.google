"""Google OAuth authentication and signed session management."""
import hashlib
import hmac
import json
import time
import urllib.parse

import httpx
from fastapi import HTTPException, Request

from .config import settings


SESSION_COOKIE = "gleaner_session"
SESSION_TTL_HOURS = 24
OAUTH_NONCE_COOKIE = "gleaner_oauth_nonce"
STATE_TTL_SECONDS = 600

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_TOKENINFO_ENDPOINT = "https://oauth2.googleapis.com/tokeninfo"

# gmail.modify is needed to read messages, insert the rewritten copy and trash
# the original. It is a restricted scope: with publishing status "Testing" a
# refresh token expires after 7 days and only allow-listed test users can
# grant it. See the OAuth app state overview in Google's docs.
GOOGLE_SCOPES = " ".join([
    "openid",
    "email",
    "profile",
    "https://www.googleapis.com/auth/gmail.modify",
])


# ─── Google OAuth flow ───────────────────────────────────────────────────────

def google_auth_url(state: str | None = None) -> str:
    """Build the Google consent-screen URL the user is redirected to."""
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": GOOGLE_SCOPES,
        # offline + consent is required for Google to return a refresh token.
        "access_type": "offline",
        "prompt": "consent",
    }
    if state:
        params["state"] = state
    query = urllib.parse.urlencode(params)
    return f"{GOOGLE_AUTH_ENDPOINT}?{query}"


def exchange_google_code(code: str) -> dict:
    """Exchange an OAuth code for user info and tokens.

    Returns {email, name, sub, refresh_token, scope, expires_in}. The id_token
    is verified through Google's tokeninfo endpoint so a forged token is
    rejected. Raises ValueError on any failure.
    """
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise RuntimeError("Google OAuth is not configured "
                           "(GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)")

    data = {
        "code": code,
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "grant_type": "authorization_code",
    }
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(GOOGLE_TOKEN_ENDPOINT, data=data)
            resp.raise_for_status()
            tokens = resp.json()
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        raise ValueError(f"token exchange failed: {exc}") from exc

    id_token = tokens.get("id_token")
    if not id_token:
        raise ValueError("no id_token in Google response")

    # Verify the id_token via Google's tokeninfo endpoint.
    try:
        with httpx.Client(timeout=15.0) as client:
            info = client.get(
                GOOGLE_TOKENINFO_ENDPOINT,
                params={"id_token": id_token},
            )
            info.raise_for_status()
            claims = info.json()
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        raise ValueError(f"id_token verification failed: {exc}") from exc

    # Ensure the token was issued for our client (prevents token swapping).
    aud = claims.get("aud")
    if aud and aud != settings.GOOGLE_CLIENT_ID:
        raise ValueError("id_token audience mismatch")

    email = claims.get("email")
    if not email:
        raise ValueError("Google account has no email")
    if not claims.get("email_verified", True):
        raise ValueError("Google email not verified")

    return {
        "email": email,
        "name": claims.get("name") or email.split("@")[0],
        "sub": claims.get("sub", ""),
        "refresh_token": tokens.get("refresh_token"),
        "scope": tokens.get("scope", ""),
        "expires_in": tokens.get("expires_in"),
    }


# ─── signed state (protects the post-login redirect target) ─────────────────

def _secret_bytes() -> bytes:
    return settings.SIGNING_SECRET.encode()


def sanitize_next(path: str | None) -> str:
    """Only relative, in-app paths are allowed as a post-login destination."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    if path == "/login" or path.startswith("/auth/google"):
        return "/"
    return path


def sign_state(next_path: str, nonce: str = "", issued_at: int | None = None) -> str:
    """Sign a relative next-path plus a nonce/timestamp.

    The nonce is also stored in a short-lived cookie by the start route; the
    callback only accepts a state whose nonce matches that cookie. Together
    with the timestamp this prevents login CSRF and stale-state replay.
    """
    body = sanitize_next(next_path)
    ts = int(time.time()) if issued_at is None else int(issued_at)
    payload = f"{body}|{nonce}|{ts}"
    mac = hmac.new(_secret_bytes(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{payload}|{mac}"


def read_state_full(state: str | None) -> tuple[str, str, int] | None:
    """Verify a signed state and return (next_path, nonce, issued_at)."""
    if not state:
        return None
    try:
        payload, mac = state.rsplit("|", 1)
        body, nonce, ts_raw = payload.rsplit("|", 2)
        ts = int(ts_raw)
    except ValueError:
        return None
    expected = hmac.new(_secret_bytes(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(mac, expected):
        return None
    if ts + STATE_TTL_SECONDS < int(time.time()):
        return None
    return sanitize_next(body), nonce, ts


def read_state(state: str | None) -> str:
    """Verify a signed state and return the safe next-path."""
    parsed = read_state_full(state)
    return parsed[0] if parsed else "/"


# ─── signed session cookie (HMAC over "user_id|exp") ─────────────────────────

def sign_session(user_id: str, exp: int) -> str:
    body = f"{user_id}|{exp}"
    mac = hmac.new(_secret_bytes(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}|{mac}"


def read_session(cookie: str | None) -> str | None:
    if not cookie:
        return None
    parts = cookie.rsplit("|", 1)
    if len(parts) != 2:
        return None
    body, mac = parts
    expected = hmac.new(_secret_bytes(), body.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(mac, expected):
        return None
    try:
        user_id, exp = body.rsplit("|", 1)
        if int(exp) < int(time.time()):
            return None
        return user_id
    except ValueError:
        return None


def current_session_user(request: Request) -> str:
    user_id = read_session(request.cookies.get(SESSION_COOKIE))
    if not user_id:
        raise HTTPException(401, "login required")
    return user_id
