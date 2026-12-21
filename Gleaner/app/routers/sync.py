"""Manual Gmail sync endpoints (session required).

Dry-run candidates first, then a background job with progress + cancel.
The synchronous POST /api/gmail/sync stays for compatibility.
"""
import logging
import threading
import time
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..auth import current_session_user
from ..config import settings
from ..gmail_service import (GmailAuthError, GmailForbidden, GmailRateLimited,
                             GmailService)
from ..sync import (SyncAlreadyRunning, candidate_summary, fetch_candidates,
                    has_gmail_connection, retro_inventory, retro_repair,
                    sync_user)

router = APIRouter()
log = logging.getLogger(__name__)

_last_sync: dict[str, float] = {}
_lock = threading.Lock()
_jobs: dict[str, dict] = {}


class SyncIn(BaseModel):
    date_from: str = ""
    date_to: str = ""
    sort_order: str | None = None
    goal_gb: float = 0
    selected_ids: list[str] | None = None
    max_messages: int | None = None


def _check_cooldown(user_id: str) -> None:
    cooldown = settings.SYNC_COOLDOWN_SECONDS
    if cooldown <= 0:
        return
    now = time.monotonic()
    with _lock:
        last = _last_sync.get(user_id, 0.0)
        if now - last < cooldown:
            retry = max(1, int(cooldown - (now - last)))
            raise HTTPException(
                429, f"Sync al gestart — probeer opnieuw over {retry}s",
                headers={"Retry-After": str(retry)})
        _last_sync[user_id] = now


def _check_quota(user_id: str) -> None:
    if settings.TENANT_QUOTA_GB <= 0:
        return
    from ..storage import list_items
    used = sum(i.zip_size for i in list_items(user_id))
    if used >= settings.TENANT_QUOTA_GB * 1024 ** 3:
        raise HTTPException(
            403, f"Opslagquota bereikt ({settings.TENANT_QUOTA_GB:.0f} GB). "
                 "Verwijder oude bijlagen of vraag via Hulp meer ruimte.")


def _require_connection(user_id: str) -> None:
    if not has_gmail_connection(user_id):
        raise HTTPException(
            428, "Gmail niet verbonden — log uit en opnieuw in met Google "
                 "om toegang te geven")


def _translate(exc: Exception) -> HTTPException:
    if isinstance(exc, GmailAuthError):
        return HTTPException(428, str(exc))
    if isinstance(exc, GmailForbidden):
        return HTTPException(403, str(exc))
    if isinstance(exc, GmailRateLimited):
        return HTTPException(429, str(exc), headers={"Retry-After": "120"})
    if isinstance(exc, SyncAlreadyRunning):
        return HTTPException(409, str(exc))
    log.exception("gmail sync failed")
    return HTTPException(500, "Sync mislukt door een interne fout; "
                              "er is niets verwijderd. Probeer opnieuw.")


@router.get("/api/gmail/candidates")
def gmail_candidates(request: Request, date_from: str = "", date_to: str = ""):
    user_id = current_session_user(request)
    _require_connection(user_id)
    try:
        candidates = fetch_candidates(user_id, date_from, date_to)
        profile = {}
        try:
            profile = GmailService(user_id).profile()
        except Exception:
            profile = {}
    except Exception as exc:
        raise _translate(exc)
    from ..public_store import funnel
    funnel("dry_run")
    summary = candidate_summary(candidates)
    preview = sorted(candidates, key=lambda c: c["internal_date"] or 0)[:100]
    return {**summary, "profile": profile, "preview": preview,
            "protected_excluded": True}


@router.get("/api/gmail/retro")
def gmail_retro(request: Request):
    user_id = current_session_user(request)
    _require_connection(user_id)
    try:
        rows = retro_inventory(user_id)
    except Exception as exc:
        raise _translate(exc)
    return {"count": len(rows), "items": rows}


@router.post("/api/gmail/retro/repair")
def gmail_retro_repair(request: Request, dry_run: bool = False):
    user_id = current_session_user(request)
    _require_connection(user_id)
    try:
        return retro_repair(user_id, dry_run=dry_run)
    except Exception as exc:
        raise _translate(exc)


@router.post("/api/gmail/sync")
def gmail_sync(request: Request, body: SyncIn | None = None):
    user_id = current_session_user(request)
    _require_connection(user_id)
    _check_quota(user_id)
    _check_cooldown(user_id)
    body = body or SyncIn()
    try:
        result = sync_user(user_id, max_messages=body.max_messages,
                           date_from=body.date_from, date_to=body.date_to,
                           sort_order=body.sort_order, goal_gb=body.goal_gb,
                           selected_ids=body.selected_ids)
        log.info("gmail sync processed=%s skipped=%s errors=%s",
                 result["processed"], result["skipped"], len(result["errors"]))
        return result
    except Exception as exc:
        raise _translate(exc)


@router.post("/api/gmail/sync/start")
def gmail_sync_start(request: Request, body: SyncIn | None = None):
    user_id = current_session_user(request)
    _require_connection(user_id)
    _check_quota(user_id)
    _check_cooldown(user_id)
    body = body or SyncIn()
    job_id = uuid.uuid4().hex[:16]
    cancel = threading.Event()
    job = {"id": job_id, "user": user_id, "state": "running", "done": 0,
           "total": 0, "processed": 0, "result": None, "error": "",
           "cancel": cancel}
    _jobs[job_id] = job

    def run():
        try:
            def progress(done, total, processed):
                job.update(done=done, total=total, processed=processed)
            result = sync_user(user_id, max_messages=body.max_messages,
                               date_from=body.date_from, date_to=body.date_to,
                               sort_order=body.sort_order, goal_gb=body.goal_gb,
                               selected_ids=body.selected_ids,
                               progress=progress, cancel_event=cancel)
            job.update(state="cancelled" if result["cancelled"] else "done",
                       result=result)
        except Exception as exc:
            job.update(state="failed", error=str(_translate(exc).detail))

    threading.Thread(target=run, daemon=True, name=f"gleaner-sync-{job_id}").start()
    return {"job_id": job_id}


@router.get("/api/gmail/sync/status/{job_id}")
def gmail_sync_status(job_id: str, request: Request):
    user_id = current_session_user(request)
    job = _jobs.get(job_id)
    if not job or job["user"] != user_id:
        raise HTTPException(404, "job niet gevonden")
    return {k: job[k] for k in ("id", "state", "done", "total", "processed",
                                "result", "error")}


@router.post("/api/gmail/sync/cancel/{job_id}")
def gmail_sync_cancel(job_id: str, request: Request):
    user_id = current_session_user(request)
    job = _jobs.get(job_id)
    if not job or job["user"] != user_id:
        raise HTTPException(404, "job niet gevonden")
    job["cancel"].set()
    return {"cancelling": job_id}
