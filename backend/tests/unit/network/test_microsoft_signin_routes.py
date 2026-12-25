"""Sign in with Microsoft routes: the round trip, its guards, and where it lands."""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from backend.api.auth import external_signin
from backend.api.auth import microsoft as routes
from backend.api.auth.external_signin import SignedIn
from backend.core.auth.base import AuthToken
from backend.core.auth.microsoft import signin
from backend.core.auth.microsoft.accounts import MicrosoftAccountRefused
from backend.core.auth.microsoft.entra_tokens import MicrosoftIdentity
from backend.modules.tenants.self_serve_plan_entry import PlanChoice

pytestmark = pytest.mark.unit

IDENTITY = MicrosoftIdentity(
    tenant_id="22222222-2222-2222-2222-222222222222",
    object_id="object-1",
    display_name="Dana Ruiz",
    email="dana@plant.example",
    verified_email="dana@plant.example",
)


@pytest.fixture
def lodge(monkeypatch: pytest.MonkeyPatch, redis_client):
    monkeypatch.setattr(signin.settings, "microsoft_signin_client_id", "client-id")
    monkeypatch.setattr(signin.settings, "microsoft_signin_client_secret", "client-secret")
    monkeypatch.setattr(routes, "public_origin", lambda: "https://lodge.example")
    monkeypatch.setattr(external_signin, "public_origin", lambda: "https://lodge.example")
    host = SimpleNamespace(tenant=None)

    async def _host_tenant(request):
        return host.tenant

    monkeypatch.setattr(routes, "resolve_request_host_tenant_async", _host_tenant)
    exchanged: list[dict[str, str]] = []

    async def _exchange(code: str, *, redirect_uri: str, verifier: str) -> str:
        exchanged.append({"code": code, "redirect_uri": redirect_uri, "verifier": verifier})
        return "id-token"

    monkeypatch.setattr(signin, "_exchange_code", _exchange)
    nonces: list[str] = []

    def _validate(token: str, *, client_id: str, nonce: str) -> MicrosoftIdentity:
        nonces.append(nonce)
        return IDENTITY

    monkeypatch.setattr(signin, "validate_signin_id_token", _validate)
    outcome = SimpleNamespace(refusal=None, landing_path=None)
    signed_in: list[MicrosoftIdentity] = []
    contexts: list[external_signin.SignInContext] = []

    def _sign_in(identity, context, request):
        if outcome.refusal is not None:
            raise outcome.refusal
        signed_in.append(identity)
        contexts.append(context)
        return SignedIn(
            token=AuthToken(access_token="access", refresh_token="refresh", expires_in=900),
            landing_path=outcome.landing_path or context.next_path,
        )

    monkeypatch.setattr(routes, "_sign_in", _sign_in)
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-session-only")
    app.include_router(routes.router)
    with TestClient(app) as http:
        yield SimpleNamespace(
            http=http,
            host=host,
            exchanged=exchanged,
            nonces=nonces,
            outcome=outcome,
            signed_in=signed_in,
            contexts=contexts,
        )


def _authorize(lodge, next_path: str = "/projects/p1/workspace") -> dict[str, list[str]]:
    response = lodge.http.get(
        "/auth/microsoft/authorize", params={"next": next_path}, follow_redirects=False
    )
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert location.netloc == "login.microsoftonline.com"
    assert location.path == "/common/oauth2/v2.0/authorize"
    return parse_qs(location.query)


def test_round_trip_signs_in_and_returns_to_the_requested_page(lodge) -> None:
    query = _authorize(lodge)
    assert query["redirect_uri"] == ["https://lodge.example/api/auth/microsoft/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["openid profile email"]

    response = lodge.http.get(
        "/auth/microsoft/callback",
        params={"code": "auth-code", "state": query["state"][0]},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://lodge.example/projects/p1/workspace"
    assert "access_token=" in response.headers["set-cookie"]
    assert lodge.exchanged[0]["code"] == "auth-code"
    assert lodge.nonces == query["nonce"]
    assert lodge.signed_in == [IDENTITY]


def test_callback_with_another_state_is_refused(lodge) -> None:
    _authorize(lodge)
    response = lodge.http.get(
        "/auth/microsoft/callback",
        params={"code": "auth-code", "state": "forged"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == (
        "https://lodge.example/login?signin_error=microsoft_state_mismatch"
    )
    assert (
        "set-cookie" not in response.headers
        or "access_token=" not in response.headers["set-cookie"]
    )
    assert lodge.exchanged == []


def test_callback_cannot_be_replayed(lodge) -> None:
    query = _authorize(lodge)
    params = {"code": "auth-code", "state": query["state"][0]}
    lodge.http.get("/auth/microsoft/callback", params=params, follow_redirects=False)
    replay = lodge.http.get("/auth/microsoft/callback", params=params, follow_redirects=False)
    assert replay.headers["location"].startswith("https://lodge.example/login?signin_error=")
    assert len(lodge.exchanged) == 1


def test_refused_account_returns_to_login_with_the_reason(lodge) -> None:
    lodge.outcome.refusal = MicrosoftAccountRefused("two_step_enabled", "Uses two-step.")
    query = _authorize(lodge)
    response = lodge.http.get(
        "/auth/microsoft/callback",
        params={"code": "auth-code", "state": query["state"][0]},
        follow_redirects=False,
    )
    assert response.headers["location"] == (
        "https://lodge.example/login?signin_error=microsoft_two_step_enabled"
    )
    assert lodge.signed_in == []


def test_signup_from_microsoft_lands_on_the_new_organization(lodge, redis_client) -> None:
    idea = "Track every inbound shipment against the purchase order it fills."
    lodge.outcome.landing_path = "/projects/p9/research?conversation=c9"
    response = lodge.http.get(
        "/auth/microsoft/authorize",
        params={
            "next": "/",
            "intent": "signup",
            "idea": idea,
            "ref": "hn",
            "plan": "starter",
            "interval": "year",
        },
        follow_redirects=False,
    )
    query = parse_qs(urlsplit(response.headers["location"]).query)

    response = lodge.http.get(
        "/auth/microsoft/callback",
        params={"code": "auth-code", "state": query["state"][0]},
        follow_redirects=False,
    )

    assert response.headers["location"] == (
        "https://lodge.example/projects/p9/research?conversation=c9"
    )
    [context] = lodge.contexts
    assert context.intent == "signup"
    assert context.signup.idea == idea
    assert context.signup.attribution is not None
    assert context.signup.attribution.ref == "hn"
    assert context.signup.plan == PlanChoice(plan="starter", interval="year")


@pytest.mark.parametrize("next_path", ["https://evil.example", "//evil.example"])
def test_external_return_paths_are_refused(lodge, next_path: str) -> None:
    response = lodge.http.get(
        "/auth/microsoft/authorize", params={"next": next_path}, follow_redirects=False
    )
    assert response.status_code == 400


def test_custom_domains_do_not_offer_microsoft_sign_in(lodge) -> None:
    lodge.host.tenant = SimpleNamespace(tenant_id="tenant", origin="https://ops.plant.example")
    assert lodge.http.get("/auth/microsoft/authorize", follow_redirects=False).status_code == 404
    assert lodge.http.get("/auth/microsoft/callback", follow_redirects=False).status_code == 404


def test_unconfigured_lodge_does_not_offer_microsoft_sign_in(lodge, monkeypatch) -> None:
    monkeypatch.setattr(signin.settings, "microsoft_signin_client_secret", "")
    assert lodge.http.get("/auth/microsoft/authorize", follow_redirects=False).status_code == 404
