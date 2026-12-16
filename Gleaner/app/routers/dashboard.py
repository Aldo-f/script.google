"""The session-protected Dutch dashboard."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ..auth import current_session_user
from ..config import APP_VERSION, BUILD_ID
from ..crypto import tenant_hash
from ..deps import download_url, templates
from ..google_tokens import google_token_store
from ..settings_store import user_settings_store
from ..storage import list_items

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard/", response_class=HTMLResponse)
def dashboard(request: Request):
    try:
        user_id = current_session_user(request)
    except HTTPException:
        # Anonymous visitors get the public landing (what + how + demo +
        # waitlist) instead of a login wall; /api/* stays 401 JSON.
        if request.url.path == "/":
            from ..public_store import funnel
            funnel("landing")
            lang = "en" if request.query_params.get("lang") == "en" else "nl"
            return templates.TemplateResponse(
                request, "landing.html",
                {"lang": lang, "version": APP_VERSION, "build": BUILD_ID})
        return RedirectResponse("/login?next=%2F", status_code=302)

    items = list_items(user_id)
    tenant = tenant_hash(user_id)
    items_template = [{
        "downloadId": item.download_id,
        "subject": item.subject,
        "sender": item.sender,
        "createdAt": item.created_at,
        "attachmentCount": item.attachment_count,
        "zipSize": item.zip_size,
        "downloadUrl": download_url(tenant, item.download_id, version=int(item.meta.get("linkVersion", 0))),
    } for item in items]

    prefs = user_settings_store.get(user_id)
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user_email": user_id,
            "items": items_template,
            "total_count": len(items),
            "total_size_mb": sum(i.zip_size for i in items) / 1024 / 1024 if items else 0,
            "total_attachments": sum(i.attachment_count for i in items),
            "min_age_days": prefs["min_age_days"],
            "min_attachment_mb": prefs["min_attachment_mb"],
                        "has_google_token": google_token_store.has_token(user_id),
            "token_age_days": google_token_store.token_age_days(user_id),
            "version": APP_VERSION,
            "build": BUILD_ID,
            "sort_order": prefs.get("sort_order", "oldest"),
            "exclude_labels": prefs.get("exclude_labels", ""),
            "exclude_senders": prefs.get("exclude_senders", ""),
        },
    )
