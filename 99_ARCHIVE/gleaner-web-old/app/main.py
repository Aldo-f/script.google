"""Gleaner — multi-tenant Gmail attachments with Google login and direct sync.

This module is composition only; all routes live in app/routers/*.
"""
from fastapi import FastAPI

from .config import settings
from .routers import api, auth, core, dashboard
from .routers import sync as sync_router
from .users import user_store

settings.validate()
user_store.load()

app = FastAPI(title="Gleaner", version="3.0.0")

app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(api.router)
app.include_router(sync_router.router)
app.include_router(core.router)
