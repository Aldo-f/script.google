"""TDD: Gmail 403 on GET /gmail/v1/users/me/labels -> GmailForbidden -> HTTP 403, clear message."""
import httpx
import pytest

import app.gmail_service as gmail_service_mod





def _service_with_transport(monkeypatch, resp):
    svc = gmail_service_mod.GmailService("usful.web@gmail.com")
    svc._access_token = "x"
    def _request_mock(self, method, url, **kwargs):
        return resp
    monkeypatch.setattr(httpx.Client, "request", _request_mock)
    return svc


def test_403_labels_list_raises_gmail_forbidden(monkeypatch):
    resp = httpx.Response(403, json={"error": {"message": "insufficientPermissions"}},
                          request=httpx.Request("GET", "https://gmail.googleapis.com/gmail/v1/users/me/labels"))
    svc = _service_with_transport(monkeypatch, resp)
    with pytest.raises(gmail_service_mod.GmailForbidden):
        svc.get_or_create_label("bijlagen-verwerkt")


def test_401_labels_list_raises_gmail_auth_error(monkeypatch):
    resp = httpx.Response(401, json={"error": {"message": "unauthorized"}},
                          request=httpx.Request("GET", "https://gmail.googleapis.com/gmail/v1/users/me/labels"))
    svc = _service_with_transport(monkeypatch, resp)
    with pytest.raises(gmail_service_mod.GmailAuthError):
        svc.get_or_create_label("bijlagen-verwerkt")


def test_gmail_forbidden_message_mentions_gmail_modify(monkeypatch):
    resp = httpx.Response(403, text="insufficientPermissions",
                          request=httpx.Request("GET", "https://gmail.googleapis.com/gmail/v1/users/me/labels"))
    svc = _service_with_transport(monkeypatch, resp)
    with pytest.raises(gmail_service_mod.GmailForbidden) as exc:
        svc.get_or_create_label("bijlagen-verwerkt")
    msg = str(exc.value)
    assert "gmail.modify" in msg
    assert "test user" in msg
