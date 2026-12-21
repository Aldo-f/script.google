"""Shared FastAPI dependencies, link helpers and Jinja2 templates."""
import hashlib
import hmac
from pathlib import Path

from fastapi import Header, HTTPException, Request
from fastapi.templating import Jinja2Templates

from .config import settings
from .users import user_store

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def sign_download(tenant: str, download_id: str) -> str:
    msg = f"{tenant}:{download_id}".encode()
    return hmac.new(settings.SIGNING_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:32]


def verify_download(tenant: str, download_id: str, sig: str) -> bool:
    return hmac.compare_digest(sign_download(tenant, download_id), sig)


def download_url(tenant: str, download_id: str) -> str:
    sig = sign_download(tenant, download_id)
    return f"{settings.PUBLIC_BASE_URL}/download/{tenant}/{download_id}?sig={sig}"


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
