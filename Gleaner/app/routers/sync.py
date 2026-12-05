"""Manual Gmail sync endpoint (session required)."""
import logging
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from ..auth import current_session_user
from ..config import settings
from ..gmail_service import GmailAuthError, GmailForbidden
from ..sync import has_gmail_connection, sync_user

router = APIRouter()
log = logging.getLogger(__name__)

_last_sync: dict[str, float] = {}
_lock = threading.Lock()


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
                429,
                f"Sync al gestart — probeer opnieuw over {retry}s",
                headers={"Retry-After": str(retry)},
            )
        _last_sync[user_id] = now


@router.post("/api/gmail/sync")
def gmail_sync(request: Request):
    user_id = current_session_user(request)
    if not has_gmail_connection(user_id):
        raise HTTPException(
            428,
            "Gmail niet verbonden — log uit en opnieuw in met Google om toegang te geven",
        )
    _check_cooldown(user_id)
    try:
        result = sync_user(user_id)
        log.info(
            "gmail sync user=%s processed=%s skipped=%s errors=%s",
            user_id, result["processed"], result["skipped"], len(result["errors"]),
        )
        return result
    except GmailAuthError as exc:
        log.warning("gmail sync auth failed user=%s: %s", user_id, exc)
        raise HTTPException(428, str(exc))
    except GmailForbidden as exc:
        log.warning("gmail sync forbidden user=%s: %s", user_id, exc)
        raise HTTPException(403, str(exc))
    except Exception as exc:
        log.exception("gmail sync failed user=%s", user_id)
        raise HTTPException(500, f"Sync mislukt: {exc}")
