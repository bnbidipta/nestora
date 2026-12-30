"""With COGNITO_DOMAIN set, a bearer token belongs to its verified, lower-cased email (owners carry over from Supabase by email)."""
import httpx
import pytest
from fastapi import HTTPException

from backend.app.services import access


class _R:
    def __init__(self, code, body=None):
        self.status_code, self._b = code, body or {}

    def json(self):
        return self._b


@pytest.fixture()
def cognito(monkeypatch):
    monkeypatch.setenv("COGNITO_DOMAIN", "nestora.auth.ap-south-1.amazoncognito.com")
    seen = {}

    def answer(resp):
        def get(url, headers=None, timeout=None):
            seen["url"], seen["auth"] = url, headers["Authorization"]
            return resp
        monkeypatch.setattr(httpx, "get", get)
    answer.seen = seen
    return answer


def test_verified_email(cognito):
    cognito(_R(200, {"sub": "x", "email": "A@B.c", "email_verified": "true"}))
    assert access.user_id_from_token("Bearer tok") == "a@b.c"
    assert cognito.seen == {"url": "https://nestora.auth.ap-south-1.amazoncognito.com/oauth2/userInfo", "auth": "Bearer tok"}


@pytest.mark.parametrize("body", [{"email": "a@b.c", "email_verified": "false"}, {"email": "a@b.c"}, {"email_verified": "true"}])
def test_unverified_email(cognito, body):
    cognito(_R(200, body))
    assert access.user_id_from_token("Bearer tok") is None


def test_bad_token(cognito):
    cognito(_R(401))
    assert access.user_id_from_token("Bearer tok") is None
    assert access.user_id_from_token(None) is None


def test_owner_only(cognito, monkeypatch):
    cognito(_R(200, {"email": "c@d.e", "email_verified": True}))
    monkeypatch.setattr(access.HouseTwinRepository, "get_access", staticmethod(lambda hid: {"owner_id": "a@b.c", "edit_token_hash": None}))
    with pytest.raises(HTTPException) as e:
        access.require_edit("h1", authorization="Bearer tok", x_edit_token=None)
    assert e.value.status_code == 403
    cognito(_R(200, {"email": "A@b.c", "email_verified": True}))
    assert access.require_edit("h1", authorization="Bearer tok", x_edit_token=None) == "a@b.c"
