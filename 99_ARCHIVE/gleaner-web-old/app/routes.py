from typing import Optional
from fastapi import APIRouter, Request, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import structlog

from app.db_session import async_session_maker
from app.database import User, JobConfig, JobLog, Token
from app.auth import (
    get_google_auth_url,
    exchange_code_for_tokens,
    get_user_info,
    create_or_update_user,
    get_user_tokens,
    refresh_access_token,
)
from app.gmail_service import list_messages_with_attachments
from app.scheduler import add_user_job, remove_user_job
from app.config import settings

logger = structlog.get_logger()

router = APIRouter()

# Dependency to get current user from session
async def get_current_user(request: Request) -> Optional[User]:
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    async with async_session_maker() as db:
        result = await db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()


async def require_user(request: Request) -> User:
    user = await get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def get_templates(request: Request):
    return request.app.state.templates


@router.get("/health", response_class=JSONResponse)
async def health():
    """Health check endpoint for k8s probes."""
    return {"status": "ok"}


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, user: Optional[User] = Depends(get_current_user)):
    templates = get_templates(request)

    if not user:
        return templates.TemplateResponse("login.html", {"request": request})

    # Get user's job config and recent logs
    async with async_session_maker() as db:
        # Job config
        result = await db.execute(
            select(JobConfig).where(
                JobConfig.user_id == user.id,
                JobConfig.job_type == "cleanup"
            )
        )
        job_config = result.scalar_one_or_none()

        # Recent job logs
        result = await db.execute(
            select(JobLog)
            .where(JobLog.user_id == user.id)
            .order_by(JobLog.started_at.desc())
            .limit(10)
        )
        job_logs = result.scalars().all()

        # Token status
        result = await db.execute(
            select(Token).where(Token.user_id == user.id, Token.provider == "google")
        )
        token = result.scalar_one_or_none()

    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "user": user,
        "job_config": job_config,
        "job_logs": job_logs,
        "token": token,
    })


@router.get("/login")
async def login(request: Request):
    """Initiate Google OAuth flow."""
    import secrets
    state = secrets.token_urlsafe(32)
    request.session["oauth_state"] = state
    auth_url = get_google_auth_url(state)
    return RedirectResponse(url=auth_url)


@router.get("/auth/callback")
async def auth_callback(request: Request, code: str, state: str):
    """Handle Google OAuth callback."""
    # Verify state
    if request.session.get("oauth_state") != state:
        raise HTTPException(status_code=400, detail="Invalid OAuth state")

    # Exchange code for tokens
    tokens = await exchange_code_for_tokens(code)

    # Get user info from Google
    user_info = await get_user_info(tokens["access_token"])

    # Create or update user
    async with async_session_maker() as db:
        user = await create_or_update_user(db, user_info, tokens)
        await db.commit()

    # Set session
    request.session["user_id"] = user.id

    # Add user's scheduled job
    await add_user_job(user.id)

    return RedirectResponse(url="/", status_code=302)


@router.get("/logout")
async def logout(request: Request):
    """Log out user."""
    user_id = request.session.get("user_id")
    if user_id:
        await remove_user_job(user_id)
    request.session.clear()
    return RedirectResponse(url="/", status_code=302)


@router.post("/settings")
async def update_settings(
    request: Request,
    user: User = Depends(require_user),
    min_size_mb: int = Form(10),
    older_than_days: int = Form(30),
    schedule_cron: str = Form("0 * * * *"),
    is_enabled: bool = Form(False),
):
    """Update user's cleanup job settings."""
    async with async_session_maker() as db:
        result = await db.execute(
            select(JobConfig).where(
                JobConfig.user_id == user.id,
                JobConfig.job_type == "cleanup"
            )
        )
        config = result.scalar_one_or_none()

        if not config:
            config = JobConfig(
                user_id=user.id,
                job_type="cleanup",
                is_enabled=is_enabled,
                schedule_cron=schedule_cron,
                config_json={"min_size_mb": min_size_mb, "older_than_days": older_than_days}
            )
            db.add(config)
        else:
            config.is_enabled = is_enabled
            config.schedule_cron = schedule_cron
            config.config_json = {"min_size_mb": min_size_mb, "older_than_days": older_than_days}

        await db.commit()

    # Update scheduled job
    if is_enabled:
        await add_user_job(user.id)
    else:
        await remove_user_job(user.id)

    return RedirectResponse(url="/", status_code=302)


@router.post("/trigger")
async def manual_trigger(request: Request, user: User = Depends(require_user)):
    """Manually trigger cleanup job for current user."""
    from app.scheduler import cleanup_job

    # Run cleanup job in background
    import asyncio
    asyncio.create_task(cleanup_job(user.id))

    return RedirectResponse(url="/", status_code=302)


@router.get("/logs", response_class=HTMLResponse)
async def view_logs(request: Request, user: User = Depends(require_user)):
    """View all job logs for user."""
    templates = get_templates(request)

    async with async_session_maker() as db:
        result = await db.execute(
            select(JobLog)
            .where(JobLog.user_id == user.id)
            .order_by(JobLog.started_at.desc())
        )
        job_logs = result.scalars().all()

    return templates.TemplateResponse("logs.html", {
        "request": request,
        "user": user,
        "job_logs": job_logs,
    })