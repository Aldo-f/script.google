"""Shared FastAPI dependencies, link helpers and Jinja2 templates."""
import hashlib
import hmac
import time
import urllib.parse
from pathlib import Path

from fastapi import Header, HTTPException, Request
from fastapi.templating import Jinja2Templates

from .config import settings
from .users import user_store

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _sign(tenant: str, download_id: str, expires_at: int) -> str:
    msg = f"{tenant}:{download_id}:{int(expires_at)}".encode()
    return hmac.new(settings.SIGNING_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:32]


def _sign_legacy(tenant: str, download_id: str) -> str:
    msg = f"{tenant}:{download_id}".encode()
    return hmac.new(settings.SIGNING_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:32]


def _expiry(ttl_days: int | None = None) -> int | None:
    days = settings.DOWNLOAD_LINK_TTL_DAYS if ttl_days is None else ttl_days
    if days <= 0:
        return None
    return int(time.time()) + days * 86400


def sign_download(tenant: str, download_id: str, expires_at: int | None = None) -> str:
    if expires_at is None:
        expires_at = _expiry()
        if expires_at is None:
            return _sign_legacy(tenant, download_id)
    return _sign(tenant, download_id, expires_at)


def verify_download(tenant: str, download_id: str, sig: str,
                    expires_at: int | None = None) -> bool:
    """Verify a signed download link.

    Links generated before expiry support existed have no ``exp`` and are
    still accepted under the legacy signature so already-sent mail keeps
    working. New links always carry ``exp`` and are rejected once expired.
    """
    if not sig:
        return False
    if expires_at is None:
        return hmac.compare_digest(_sign_legacy(tenant, download_id), sig)
    try:
        exp = int(expires_at)
    except (TypeError, ValueError):
        return False
    if exp < int(time.time()):
        return False
    return hmac.compare_digest(_sign(tenant, download_id, exp), sig)


def download_url(tenant: str, download_id: str) -> str:
    expires_at = _expiry()
    sig = sign_download(tenant, download_id, expires_at)
    quoted = urllib.parse.quote(download_id, safe="")
    url = f"{settings.PUBLIC_BASE_URL}/download/{tenant}/{quoted}?sig={sig}"
    if expires_at is not None:
        url += f"&exp={expires_at}"
    return url


def bearer_token(authorization: str | None) -> str | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    return authorization[7:]


def require_user(authorization: str | None = Header(default=None)) -> str:
    token = bearer_token(authorization)
    if not token:
        raise HTTPException(401, "missing bearer token")
    user_id = user_store.user_id_for_token(token)
    if not user_id:
        raise HTTPException(401, "invalid token")
    return user_id


def require_admin(authorization: str | None = Header(default=None)) -> None:
    token = bearer_token(authorization)
    if not token:
        raise HTTPException(401, "missing admin token")
    if not settings.ADMIN_TOKEN or not hmac.compare_digest(token, settings.ADMIN_TOKEN):
        raise HTTPException(403, "invalid admin token")
