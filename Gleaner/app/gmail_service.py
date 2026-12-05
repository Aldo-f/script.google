"""Thin Gmail REST client using the user's encrypted refresh token.

No extra dependency: httpx is already used by the OAuth flow.
"""
import base64

import httpx

from .config import PROCESSED_LABEL, settings
from .google_tokens import google_token_store

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"


class GmailAuthError(Exception):
    """Refresh token missing or revoked: the user must re-authorise."""


class GmailForbidden(Exception):
    """Gmail API returned 403 Forbidden (e.g. missing gmail.modify, API disabled, not a test user)."""


class GmailService:
    def __init__(self, user_id: str):
        self.user_id = user_id
        self._access_token: str | None = None

    def access_token(self) -> str:
        if self._access_token:
            return self._access_token
        refresh_token = google_token_store.get(self.user_id)
        if not refresh_token:
            raise GmailAuthError("geen Gmail-refreshtoken; log opnieuw in met Google")
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(GOOGLE_TOKEN_ENDPOINT, data={
                    "client_id": settings.GOOGLE_CLIENT_ID,
                    "client_secret": settings.GOOGLE_CLIENT_SECRET,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                })
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Google token refresh failed: {exc}") from exc
        if resp.status_code >= 400:
            error = ""
            try:
                error = resp.json().get("error", "")
            except ValueError:
                pass
            if error in ("invalid_grant", "invalid_client") or resp.status_code == 401:
                raise GmailAuthError("Gmail-autorisatie verlopen; log opnieuw in met Google")
            raise RuntimeError(f"Google token refresh failed: {resp.status_code} {error}")
        token = resp.json().get("access_token")
        if not token:
            raise RuntimeError("Google returned no access token")
        self._access_token = token
        return token

    def _request(self, method: str, path: str, **kwargs):
        token = self.access_token()
        with httpx.Client(timeout=30.0) as client:
            resp = client.request(
                method, f"{GMAIL_API}{path}",
                headers={"Authorization": f"Bearer {token}"},
                **kwargs,
            )
        if resp.status_code == 401:
            raise GmailAuthError("Gmail-autorisatie verlopen; log opnieuw in met Google")
        if resp.status_code == 403:
            raise GmailForbidden(
                "Gmail 403 Forbidden voor " + method + " " + path +
                ": controleer de gmail.modify-scope (her-login met Google, "
                "prompt=consent, access_type=offline), dat de Gmail API aanstaat "
                "en dat het account een toegestane test user is. " + resp.text
            )
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    def search(self, query: str, cap: int = 50) -> list[str]:
        ids: list[str] = []
        page_token = None
        while len(ids) < cap:
            params = {"q": query, "maxResults": min(cap - len(ids), 100)}
            if page_token:
                params["pageToken"] = page_token
            data = self._request("GET", "/messages", params=params)
            ids.extend(m["id"] for m in data.get("messages", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return ids[:cap]

    def get_message(self, message_id: str) -> dict:
        """Return ``{raw, thread_id}`` for a message.

        ``threadId`` is required to insert the rewritten copy into the same
        conversation; using the message id as a stand-in splits the thread.
        """
        data = self._request("GET", f"/messages/{message_id}", params={"format": "raw"})
        raw = data.get("raw")
        if not raw:
            raise RuntimeError("Gmail message has no raw content")
        return {
            "raw": base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)),
            "thread_id": data.get("threadId") or message_id,
        }

    def get_raw(self, message_id: str) -> bytes:
        return self.get_message(message_id)["raw"]

    def get_or_create_label(self, name: str = PROCESSED_LABEL) -> str:
        data = self._request("GET", "/labels")
        for label in data.get("labels", []):
            if label.get("name") == name:
                return label["id"]
        created = self._request("POST", "/labels", json={
            "name": name,
            "labelListVisibility": "labelHide",
            "messageListVisibility": "hide",
        })
        return created["id"]

    def insert_rewritten(self, raw: bytes, label_ids: list[str] | None = None,
                         thread_id: str | None = None) -> dict:
        body = {"raw": base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")}
        if label_ids:
            body["labelIds"] = label_ids
        if thread_id:
            body["threadId"] = thread_id
        return self._request("POST", "/messages", json=body)

    def trash(self, message_id: str) -> dict:
        return self._request("POST", f"/messages/{message_id}/trash")


def build_query(min_age_days: int, min_attachment_mb: int,
                label: str = PROCESSED_LABEL) -> str:
    """Build the Gmail search query; values are clamped ints from the settings store."""
    return (f"has:attachment larger:{int(min_attachment_mb)}M "
            f"older_than:{int(min_age_days)}d -label:{label}")
