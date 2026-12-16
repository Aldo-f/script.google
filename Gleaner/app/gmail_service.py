"""Thin Gmail REST client using the user's encrypted refresh token.

httpx only, no SDK. Error mapping lives here, once: 401 -> GmailAuthError
(428), 403 -> GmailForbidden with a concrete Dutch next step, 429 ->
GmailRateLimited. Raw Google response bodies are never echoed to users or
logs (they can contain account metadata).
"""
import base64
import re

import httpx

from .config import PROCESSED_LABEL, settings
from .google_tokens import google_token_store

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"


class GmailError(Exception):
    """Generic Gmail API failure (message is safe to show)."""


class GmailAuthError(Exception):
    """Refresh token missing or revoked: the user must re-authorise."""


class GmailForbidden(Exception):
    """Gmail API returned 403 (API disabled, scope, test-user allowlist)."""


class GmailRateLimited(Exception):
    """Gmail quota/rate limit: retry later with backoff."""


def _forbidden_message(body: str) -> str:
    if "SERVICE_DISABLED" in body or "accessNotConfigured" in body:
        match = re.search(r"projects?[/:\s]+(\d{6,})", body)
        link = "https://console.developers.google.com/apis/api/gmail.googleapis.com/overview"
        if match:
            link += f"?project={match.group(1)}"
        return ("De Gmail API staat uit in het Google Cloud-project van deze "
                f"app. Schakel ze in via {link} (knop Enable), wacht enkele "
                "minuten en synchroniseer opnieuw. Opnieuw inloggen is niet nodig.")
    if "insufficientPermissions" in body or "insufficient" in body.lower():
        return ("Gmail weigert de toegang (403): de gmail.modify-scope ontbreekt "
                "of het account staat niet op de test user-lijst. Log opnieuw "
                "in met Google en keur de toegang goed.")
    return ("Gmail weigert de toegang (403 Forbidden). Controleer de "
            "gmail.modify-scope (her-login met Google), dat de Gmail API "
            "aanstaat en dat het account een toegestane test user is.")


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
            with httpx.Client(timeout=20.0, trust_env=False) as client:
                resp = client.post(GOOGLE_TOKEN_ENDPOINT, data={
                    "client_id": settings.GOOGLE_CLIENT_ID,
                    "client_secret": settings.GOOGLE_CLIENT_SECRET,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                })
        except httpx.HTTPError as exc:
            raise RuntimeError("Google token refresh mislukt (netwerk)") from exc
        if resp.status_code >= 400:
            error = ""
            try:
                error = resp.json().get("error", "")
            except ValueError:
                pass
            if error in ("invalid_grant", "invalid_client") or resp.status_code == 401:
                raise GmailAuthError(
                    "Gmail-autorisatie verlopen (Testing-tokens vervallen na "
                    "7 dagen); log opnieuw in met Google")
            raise RuntimeError(f"Google token refresh mislukt: HTTP {resp.status_code}")
        token = resp.json().get("access_token")
        if not token:
            raise RuntimeError("Google gaf geen access token terug")
        self._access_token = token
        return token

    def _request(self, method: str, path: str, **kwargs):
        token = self.access_token()
        with httpx.Client(timeout=60.0, trust_env=False) as client:
            resp = client.request(
                method, f"{GMAIL_API}{path}",
                headers={"Authorization": f"Bearer {token}"},
                **kwargs,
            )
        if resp.status_code == 401:
            raise GmailAuthError("Gmail-autorisatie verlopen; log opnieuw in met Google")
        if resp.status_code == 403:
            raise GmailForbidden(_forbidden_message(resp.text))
        if resp.status_code == 429:
            raise GmailRateLimited(
                "Gmail-limiet bereikt (429). Wacht enkele minuten en "
                "synchroniseer daarna opnieuw; er is niets verloren.")
        if resp.status_code >= 400:
            raise GmailError(f"Gmail API fout: HTTP {resp.status_code} bij {method} {path}")
        return resp.json() if resp.content else {}

    def search(self, query: str, cap: int = 50) -> list[str]:
        ids: list[str] = []
        page_token = None
        while len(ids) < cap:
            params = {"q": query, "maxResults": min(cap - len(ids), 500)}
            if page_token:
                params["pageToken"] = page_token
            data = self._request("GET", "/messages", params=params)
            for m in data.get("messages", []):
                if m["id"] not in ids:
                    ids.append(m["id"])
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return ids[:cap]

    def search_estimate(self, query: str) -> int:
        data = self._request("GET", "/messages",
                             params={"q": query, "maxResults": 1})
        return int(data.get("resultSizeEstimate") or 0)

    def get_message(self, message_id: str) -> dict:
        data = self._request("GET", f"/messages/{message_id}", params={"format": "raw"})
        raw = data.get("raw")
        if not raw:
            raise RuntimeError("Gmail message has no raw content")
        return {
            "raw": base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)),
            "thread_id": data.get("threadId") or message_id,
            "label_ids": data.get("labelIds") or [],
            "internal_date": int(data.get("internalDate") or 0),
        }

    def get_metadata(self, message_id: str) -> dict:
        data = self._request("GET", f"/messages/{message_id}", params={
            "format": "metadata",
            "metadataHeaders": ["Subject", "From", "To", "Date", "Message-ID"],
        })
        headers = {h["name"].lower(): h["value"]
                   for h in data.get("payload", {}).get("headers", [])}
        return {
            "id": message_id,
            "thread_id": data.get("threadId") or "",
            "label_ids": data.get("labelIds") or [],
            "size": int(data.get("sizeEstimate") or 0),
            "internal_date": int(data.get("internalDate") or 0),
            "subject": headers.get("subject", ""),
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "date": headers.get("date", ""),
            "rfc822_message_id": headers.get("message-id", ""),
        }

    def profile(self) -> dict:
        data = self._request("GET", "/profile")
        return {"email": data.get("emailAddress", ""),
                "messages_total": int(data.get("messagesTotal") or 0),
                "threads_total": int(data.get("threadsTotal") or 0)}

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

    def label_id_for(self, name: str) -> str | None:
        data = self._request("GET", "/labels")
        for label in data.get("labels", []):
            if label.get("name") == name:
                return label["id"]
        return None

    def insert_rewritten(self, raw: bytes, label_ids: list[str] | None = None,
                         thread_id: str | None = None) -> dict:
        """Insert a copy keeping the original Date header as Gmail's date.

        internalDateSource=dateHeader is the fix for rewritten mail showing
        the processing date (and looking freshly sent) in Gmail.
        """
        body = {"raw": base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")}
        if label_ids:
            body["labelIds"] = label_ids
        if thread_id:
            body["threadId"] = thread_id
        try:
            return self._request("POST", "/messages", json=body,
                                 params={"internalDateSource": "dateHeader"})
        except GmailError as exc:
            # Stale threadId (original trashed) -> 404; retry without it.
            if "404" in str(exc) and body.pop("threadId", None):
                return self._request(
                    "POST", "/messages", json=body,
                    params={"internalDateSource": "dateHeader"})
            raise

    def trash(self, message_id: str) -> dict:
        return self._request("POST", f"/messages/{message_id}/trash")

    def untrash(self, message_id: str) -> dict:
        return self._request("POST", f"/messages/{message_id}/untrash")

    def modify_labels(self, message_id: str, add: list[str] | None = None,
                      remove: list[str] | None = None) -> dict:
        return self._request("POST", f"/messages/{message_id}/modify", json={
            "addLabelIds": add or [], "removeLabelIds": remove or []})


def build_query(min_age_days: int, min_attachment_mb: int,
                label: str = PROCESSED_LABEL,
                exclude_labels: list[str] | None = None,
                exclude_senders: list[str] | None = None,
                date_from: str = "", date_to: str = "") -> str:
    """Candidate query. Protected mail (starred/important) is never touched."""
    parts = [f"has:attachment larger:{int(min_attachment_mb)}M",
             "-is:starred", "-is:important", f"-label:{label}"]
    if date_from or date_to:
        if date_from:
            parts.append(f"after:{date_from}")
        if date_to:
            parts.append(f"before:{date_to}")
    else:
        parts.append(f"older_than:{int(min_age_days)}d")
    for name in exclude_labels or []:
        clean = re.sub(r"[^A-Za-z0-9/_-]", "", name)
        if clean:
            parts.append(f"-label:{clean}")
    for sender in exclude_senders or []:
        clean = re.sub(r"[^A-Za-z0-9@._-]", "", sender)
        if clean:
            parts.append(f"-from:{clean}")
    return " ".join(parts)
