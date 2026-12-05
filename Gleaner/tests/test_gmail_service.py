"""Gmail REST client and sync orchestration, with all network calls faked."""
import base64
from email.message import EmailMessage

import httpx
import pytest

USER = "alice@example.com"


def test_build_query():
    from app.config import PROCESSED_LABEL
    from app.gmail_service import build_query
    assert build_query(30, 10) == (
        "has:attachment larger:10M older_than:30d -label:bijlagen-verwerkt"
    )
    assert PROCESSED_LABEL == "bijlagen-verwerkt"


class FakeResponse:
    def __init__(self, data=None, status_code=200):
        self._data = data or {}
        self.status_code = status_code

    def json(self):
        return self._data

    @property
    def content(self):
        return b"{}" if self._data else b""

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("boom", request=None, response=None)


class FakeClient:
    """Records calls and returns queued responses."""
    responses = []
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, data=None, **kwargs):
        self.calls.append(("POST", url, data, kwargs))
        return self.responses.pop(0)

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, None, kwargs))
        return self.responses.pop(0)


@pytest.fixture
def fake_http(monkeypatch):
    FakeClient.responses = []
    FakeClient.calls = []
    monkeypatch.setattr("app.gmail_service.httpx.Client", FakeClient)
    return FakeClient


def test_access_token_refreshes(client, fake_http):
    from app.gmail_service import GmailService
    from app.google_tokens import google_token_store
    google_token_store.save(USER, "refresh-abc")
    fake_http.responses = [FakeResponse({"access_token": "access-xyz"})]
    assert GmailService(USER).access_token() == "access-xyz"
    assert fake_http.calls[0][2]["grant_type"] == "refresh_token"


def test_missing_refresh_token_raises_auth_error(client, fake_http):
    from app.gmail_service import GmailAuthError, GmailService
    with pytest.raises(GmailAuthError):
        GmailService(USER).access_token()


def test_invalid_grant_raises_auth_error(client, fake_http):
    from app.gmail_service import GmailAuthError, GmailService
    from app.google_tokens import google_token_store
    google_token_store.save(USER, "expired")
    fake_http.responses = [FakeResponse({"error": "invalid_grant"}, status_code=400)]
    with pytest.raises(GmailAuthError):
        GmailService(USER).access_token()


def test_search_paginates_and_caps(client, fake_http):
    from app.gmail_service import GmailService
    from app.google_tokens import google_token_store
    google_token_store.save(USER, "r")
    fake_http.responses = [
        FakeResponse({"access_token": "a"}),
        FakeResponse({"messages": [{"id": "1"}, {"id": "2"}], "nextPageToken": "p2"}),
        FakeResponse({"messages": [{"id": "3"}]}),
    ]
    assert GmailService(USER).search("q", cap=3) == ["1", "2", "3"]


def test_get_raw_decodes_base64url(client, fake_http):
    from app.gmail_service import GmailService
    from app.google_tokens import google_token_store
    google_token_store.save(USER, "r")
    raw = b"hello raw"
    encoded = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    fake_http.responses = [
        FakeResponse({"access_token": "a"}),
        FakeResponse({"raw": encoded}),
    ]
    assert GmailService(USER).get_raw("m1") == raw


def test_get_message_returns_thread_id(client, fake_http):
    from app.gmail_service import GmailService
    from app.google_tokens import google_token_store
    google_token_store.save(USER, "r")
    encoded = base64.urlsafe_b64encode(b"raw").decode().rstrip("=")
    fake_http.responses = [
        FakeResponse({"access_token": "a"}),
        FakeResponse({"raw": encoded, "threadId": "thread-42"}),
    ]
    msg = GmailService(USER).get_message("m1")
    assert msg == {"raw": b"raw", "thread_id": "thread-42"}


def test_get_or_create_label_reuses_existing(client, fake_http):
    from app.config import PROCESSED_LABEL
    from app.gmail_service import GmailService
    from app.google_tokens import google_token_store
    google_token_store.save(USER, "r")
    fake_http.responses = [
        FakeResponse({"access_token": "a"}),
        FakeResponse({"labels": [{"id": "Label_1", "name": PROCESSED_LABEL}]}),
    ]
    assert GmailService(USER).get_or_create_label() == "Label_1"


def test_insert_rewritten_sets_base64_and_label(client, fake_http):
    from app.gmail_service import GmailService
    from app.google_tokens import google_token_store
    google_token_store.save(USER, "r")
    fake_http.responses = [
        FakeResponse({"access_token": "a"}),
        FakeResponse({"id": "new"}),
    ]
    GmailService(USER).insert_rewritten(b"raw bytes", ["Label_1"], thread_id="thread-42")
    payload = fake_http.calls[-1][3]["json"]
    assert payload["labelIds"] == ["Label_1"]
    assert payload["threadId"] == "thread-42"
    assert base64.urlsafe_b64decode(payload["raw"] + "==") == b"raw bytes"


def _sample_raw():
    msg = EmailMessage()
    msg["Subject"] = "Grote bijlage"
    msg["From"] = "Alice <alice@example.com>"
    msg["Date"] = "Tue, 20 Jan 2026 10:00:00 +0100"
    msg.set_content("tekst")
    msg.add_attachment(b"y" * (1024 * 1024 + 100), maintype="application",
                       subtype="octet-stream", filename="big.bin")
    return msg.as_bytes()


def test_sync_user_processes_and_trashes(client, monkeypatch):
    from app import sync as sync_module
    from app.settings_store import user_settings_store
    from app.storage import list_items

    calls = []

    class FakeGmail:
        def __init__(self, user_id):
            assert user_id == USER

        def get_or_create_label(self, name):
            calls.append("label")
            return "Label_1"

        def search(self, query, cap):
            calls.append(("search", query, cap))
            return ["m1"]

        def get_message(self, message_id):
            return {"raw": _sample_raw(), "thread_id": "thread-m1"}

        def insert_rewritten(self, raw, label_ids, thread_id=None):
            calls.append(("insert", label_ids, thread_id))
            assert b"big.bin" not in raw

        def trash(self, message_id):
            calls.append(("trash", message_id))

    monkeypatch.setattr(sync_module, "GmailService", FakeGmail)
    monkeypatch.setattr(sync_module, "send_download_email",
                        lambda *args, **kwargs: calls.append("mail"))
    user_settings_store.save(USER, 30, 1)

    result = sync_module.sync_user(USER, max_messages=5)
    assert result["processed"] == 1
    assert result["skipped"] == 0
    assert result["errors"] == []
    assert ("insert", ["Label_1"], "thread-m1") in calls
    assert ("trash", "m1") in calls
    assert "mail" in calls
    assert len(list_items(USER)) == 1


def test_sync_user_is_idempotent(client, monkeypatch):
    from app import sync as sync_module
    from app.settings_store import user_settings_store
    from app.storage import list_items

    trashes = []

    class FakeGmail:
        def __init__(self, user_id):
            pass

        def get_or_create_label(self, name):
            return "Label_1"

        def search(self, query, cap):
            return ["m1"]

        def get_message(self, message_id):
            return {"raw": _sample_raw(), "thread_id": "thread-m1"}

        def insert_rewritten(self, raw, label_ids, thread_id=None):
            pass

        def trash(self, message_id):
            trashes.append(message_id)

    monkeypatch.setattr(sync_module, "GmailService", FakeGmail)
    monkeypatch.setattr(sync_module, "send_download_email", lambda *a, **k: None)
    user_settings_store.save(USER, 30, 1)

    first = sync_module.sync_user(USER, max_messages=5)
    second = sync_module.sync_user(USER, max_messages=5)
    assert first["processed"] == 1
    assert second["processed"] == 0
    assert second["skipped"] == 1
    assert trashes == ["m1"]
    assert len(list_items(USER)) == 1


def test_sync_user_isolates_per_message_errors(client, monkeypatch):
    from app import sync as sync_module
    from app.settings_store import user_settings_store

    user_settings_store.save(USER, 30, 1)

    class FakeGmail:
        def __init__(self, user_id):
            pass

        def get_or_create_label(self, name):
            return "Label_1"

        def search(self, query, cap):
            return ["bad", "good"]

        def get_message(self, message_id):
            if message_id == "bad":
                raise RuntimeError("kapot")
            return {"raw": _sample_raw(), "thread_id": "thread-good"}

        def insert_rewritten(self, raw, label_ids, thread_id=None):
            pass

        def trash(self, message_id):
            pass

    monkeypatch.setattr(sync_module, "GmailService", FakeGmail)
    monkeypatch.setattr(sync_module, "send_download_email", lambda *a, **k: None)
    result = sync_module.sync_user(USER, max_messages=5)
    assert result["processed"] == 1
    assert result["errors"] and "kapot" in result["errors"][0]
