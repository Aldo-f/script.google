"""Manual Gmail sync endpoint (session required)."""
from fastapi import APIRouter, HTTPException, Request

from ..auth import current_session_user
from ..gmail_service import GmailAuthError
from ..sync import has_gmail_connection, sync_user

router = APIRouter()


@router.post("/api/gmail/sync")
def gmail_sync(request: Request):
    user_id = current_session_user(request)
    if not has_gmail_connection(user_id):
        raise HTTPException(
            428,
            "Gmail niet verbonden — log uit en opnieuw in met Google om toegang te geven",
        )
    try:
        return sync_user(user_id)
    except GmailAuthError as exc:
        raise HTTPException(428, str(exc))
    except Exception as exc:
        raise HTTPException(500, f"Sync mislukt: {exc}")
