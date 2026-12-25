"""HubSpot sign-in and refresh run against the OAuth v3 token endpoint.

HubSpot retires OAuth v1 on Feb 16 2027. v3 takes every parameter in the
form body (never the query string) and reports granted scopes as a
``scopes`` array rather than a space-separated ``scope`` string.
"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from backend.core.connectors.oauth.account_tokens import rotating_credentials
from backend.core.connectors.oauth.catalog_apps import HUBSPOT_OAUTH
from backend.core.connectors.oauth.flow import (
    OAuthReconnectRequired,
    exchange_code_for_credentials,
    refresh_access_token,
)
from backend.core.connectors.oauth.providers import granted_scopes

pytestmark = pytest.mark.unit

V3_TOKEN_URL = "https://api.hubspot.com/oauth/v3/token"

V3_TOKEN_RESPONSE = {
    "token_type": "bearer",
    "refresh_token": "rt-v3",
    "access_token": "at-v3",
    "hub_id": 123456,
    "scopes": ["oauth", "crm.objects.contacts.read"],
    "expires_in": 1800,
}


@pytest.fixture(autouse=True)
def _hubspot_client(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(
        "backend.core.connectors.oauth.platform_apps.platform_app_credentials", lambda _: None
    )
    monkeypatch.setattr(settings, "hubspot_client_id", "hs-client-id")
    monkeypatch.setattr(settings, "hubspot_client_secret", "hs-secret")


def _route(monkeypatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []
    original_client = httpx.Client

    def _recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def _factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(_recording)
        return original_client(*args, **kwargs)

    monkeypatch.setattr("backend.core.connectors.oauth.flow.httpx.Client", _factory)
    return seen


def _form(request: httpx.Request) -> dict[str, list[str]]:
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    return parse_qs(request.content.decode())


def test_code_exchange_posts_every_parameter_in_the_v3_body(monkeypatch) -> None:
    seen = _route(monkeypatch, lambda _: httpx.Response(200, json=V3_TOKEN_RESPONSE))

    result = exchange_code_for_credentials(
        HUBSPOT_OAUTH,
        code="auth-code",
        code_verifier="unused",
        redirect_uri="https://lodge.test/cb",
    )

    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == V3_TOKEN_URL
    assert "authorization" not in request.headers
    assert _form(request) == {
        "grant_type": ["authorization_code"],
        "code": ["auth-code"],
        "redirect_uri": ["https://lodge.test/cb"],
        "client_id": ["hs-client-id"],
        "client_secret": ["hs-secret"],
    }
    assert result["access_token"] == "at-v3"


def test_refresh_posts_to_v3_and_rotates_the_stored_tokens(monkeypatch) -> None:
    seen = _route(monkeypatch, lambda _: httpx.Response(200, json=V3_TOKEN_RESPONSE))

    response = refresh_access_token(HUBSPOT_OAUTH, "stored-rt")

    request = seen[0]
    assert str(request.url) == V3_TOKEN_URL
    assert _form(request) == {
        "grant_type": ["refresh_token"],
        "refresh_token": ["stored-rt"],
        "client_id": ["hs-client-id"],
        "client_secret": ["hs-secret"],
    }
    stored = rotating_credentials(HUBSPOT_OAUTH, response)
    assert stored["access_token"] == "at-v3"
    assert stored["refresh_token"] == "rt-v3"
    assert stored["expires_at"] > 0


def test_a_revoked_refresh_token_asks_for_reconnect(monkeypatch) -> None:
    _route(
        monkeypatch,
        lambda _: httpx.Response(
            400,
            json={
                "error": "invalid_grant",
                "error_description": "refresh token is invalid, expired or revoked",
                "status": "BAD_REFRESH_TOKEN",
                "message": "refresh token is invalid, expired or revoked",
            },
        ),
    )

    with pytest.raises(OAuthReconnectRequired):
        refresh_access_token(HUBSPOT_OAUTH, "revoked-rt")


def test_granted_scopes_reads_the_v3_scopes_array() -> None:
    assert granted_scopes(V3_TOKEN_RESPONSE) == ["oauth", "crm.objects.contacts.read"]
    assert granted_scopes({"scope": "a b"}) == ["a", "b"]
    assert granted_scopes({"scopes": "not-a-list"}) == []
