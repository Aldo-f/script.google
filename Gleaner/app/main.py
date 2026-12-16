"""Gleaner — multi-tenant Gmail attachments with Google login and direct sync.

Composition only; routes live in app/routers/*. Cross-cutting privacy and
security (headers, log redaction, CSRF origin check) is wired here once.
"""
import logging
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from .config import APP_VERSION, settings
from .routers import api, auth, core, dashboard, public
from .routers import sync as sync_router
from .users import user_store

settings.validate()
user_store.load()

app = FastAPI(title="Gleaner", version=APP_VERSION)


class _RedactFilter(logging.Filter):
    """Never log OAuth codes, download signatures or bearer tokens."""
    _patterns = [
        re.compile(r"(code|sig|exp|token|state)=[^&\s\"']+"),
        re.compile(r"Bearer\s+[A-Za-z0-9._-]+"),
        re.compile(r"/download/[a-f0-9]{32}/[^\s\"']+"),
    ]

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            redacted = message
            for pattern in self._patterns:
                redacted = pattern.sub(r"\1=<redacted>" if pattern.groups else "<redacted>",
                                       redacted)
            if redacted != message:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


for _handler in logging.getLogger().handlers:
    _handler.addFilter(_RedactFilter())
logging.getLogger("uvicorn.access").addFilter(_RedactFilter())


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # CSRF defence in depth: session cookies are SameSite=Lax; additionally
    # reject cross-origin mutations when an Origin header is present.
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin and not origin.startswith(settings.PUBLIC_BASE_URL):
            return JSONResponse({"detail": "cross-origin verzoek geweigerd"},
                                status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
        "base-uri 'self'; form-action 'self'")
    if settings.PUBLIC_BASE_URL.startswith("https://"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")
app.include_router(public.router)
app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(api.router)
app.include_router(sync_router.router)
app.include_router(core.router)
