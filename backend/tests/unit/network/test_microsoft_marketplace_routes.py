"""Microsoft Marketplace routes: the landing sign-in round trip, its guards, and the webhook."""

from __future__ import annotations

import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from backend.api.marketplace import microsoft as routes
from backend.core.auth.microsoft import signin
from backend.core.auth.microsoft.entra_tokens import EntraTokenError, MicrosoftIdentity
from backend.modules.billing.marketplace import client
from backend.modules.billing.marketplace.operations import Applied
from backend.modules.billing.marketplace.subscriptions import MarketplaceRefused
from backend.tests.support.fake_microsoft_marketplace import BUYER_TENANT, install_fake_marketplace

pytestmark = pytest.mark.unit

IDENTITY = MicrosoftIdentity(
    tenant_id=BUYER_TENANT,
    object_id="buyer-1",
    display_name="Dana Ruiz",
    email="dana@plant.example",
    verified_email="dana@plant.example",
)


@pytest.fixture
def lodge(monkeypatch: pytest.MonkeyPatch):
    fake = install_fake_marketplace(monkeypatch)
    monkeypatch.setattr(signin.settings, "microsoft_signin_client_id", "signin-app")
    monkeypatch.setattr(signin.settings, "microsoft_signin_client_secret", "signin-secret")
    monkeypatch.setattr(routes, "public_origin", lambda: "https://lodge.example")
    host = SimpleNamespace(tenant=None)

    async def _host_tenant(request):
        return host.tenant

    monkeypatch.setattr(routes, "resolve_request_host_tenant_async", _host_tenant)

    async def _exchange(code: str, *, redirect_uri: str, verifier: str) -> str:
        return "id-token"

    monkeypatch.setattr(signin, "_exchange_code", _exchange)
    monkeypatch.setattr(signin, "validate_signin_id_token", lambda token, **_: IDENTITY)
    state = SimpleNamespace(
        refusal=None,
        needs_activation=True,
        landing_path="/projects/p-1/start",
        configured=[],
        recorded=[],
    )

    def _configure(subscription, identity, request):
        if state.refusal is not None:
            raise state.refusal
        state.configured.append((subscription.id, identity.subject))
        return routes._SignedIn(
            token=SimpleNamespace(access_token="access", refresh_token="refresh"),
            needs_activation=state.needs_activation,
            landing_path=state.landing_path,
        )

    monkeypatch.setattr(routes, "_configure", _configure)
    monkeypatch.setattr(routes, "_record_activation", state.recorded.append)
    monkeypatch.setattr(routes, "_set_auth_cookies", lambda response, token, request: None)
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-session-only")
    app.include_router(routes.router, prefix="/api")
    with TestClient(app) as http:
        yield SimpleNamespace(http=http, host=host, fake=fake, state=state)


def _landing_error(response) -> str:
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert (location.netloc, location.path) == ("lodge.example", "/marketplace/microsoft")
    return parse_qs(location.query)["error"][0]


def _start(lodge, token: str):
    return lodge.http.get(
        "/api/marketplace/microsoft/start", params={"token": token}, follow_redirects=False
    )


def _round_trip(lodge, token: str):
    started = _start(lodge, token)
    assert started.status_code == 302
    query = parse_qs(urlsplit(started.headers["location"]).query)
    return lodge.http.get(
        "/api/marketplace/microsoft/callback",
        params={"code": "auth-code", "state": query["state"][0]},
        follow_redirects=False,
    )


def test_start_resolves_the_token_then_sends_the_buyer_to_microsoft(lodge):
    _purchase, token = lodge.fake.add_subscription()

    response = _start(lodge, token)

    location = urlsplit(response.headers["location"])
    assert location.netloc == "login.microsoftonline.com"
    query = parse_qs(location.query)
    assert query["client_id"] == ["signin-app"]
    assert query["redirect_uri"] == ["https://lodge.example/api/marketplace/microsoft/callback"]
    assert query["code_challenge_method"] == ["S256"]


@pytest.mark.parametrize(("token", "code"), [("", "missing_token"), ("forged", "invalid_token")])
def test_start_refuses_a_missing_or_unknown_token(lodge, token, code):
    assert _landing_error(_start(lodge, token)) == code


def test_start_refuses_a_canceled_purchase(lodge):
    _purchase, token = lodge.fake.add_subscription(status="Unsubscribed")

    assert _landing_error(_start(lodge, token)) == "unsubscribed"


def test_start_reports_microsoft_unreachable(lodge, monkeypatch):
    def _down(token):
        raise client.MarketplaceApiError("down", status=500)

    monkeypatch.setattr(client, "resolve", _down)

    assert _landing_error(_start(lodge, "anything")) == "unavailable"


def test_the_round_trip_configures_activates_and_lands_in_the_app(lodge):
    purchase, token = lodge.fake.add_subscription()

    response = _round_trip(lodge, token)

    assert response.status_code == 302
    assert response.headers["location"] == "https://lodge.example/projects/p-1/start"
    assert lodge.state.configured == [(purchase.id, IDENTITY.subject)]
    assert lodge.fake.activated == [purchase.id]
    assert lodge.state.recorded == [purchase.id]


def test_a_failed_activation_still_signs_the_buyer_in(lodge):
    _purchase, token = lodge.fake.add_subscription()
    lodge.fake.activate_fails = True

    response = _round_trip(lodge, token)

    assert response.headers["location"] == "https://lodge.example/projects/p-1/start"
    assert lodge.state.recorded == []


def test_an_activated_subscription_is_not_activated_again(lodge):
    _purchase, token = lodge.fake.add_subscription()
    lodge.state.needs_activation = False

    _round_trip(lodge, token)

    assert lodge.fake.activated == []


def test_a_refused_purchase_returns_to_the_landing_page_with_its_code(lodge):
    _purchase, token = lodge.fake.add_subscription()
    lodge.state.refusal = MarketplaceRefused("account_exists", "taken")

    assert _landing_error(_round_trip(lodge, token)) == "account_exists"


def test_a_callback_without_a_started_purchase_has_expired(lodge):
    response = lodge.http.get(
        "/api/marketplace/microsoft/callback",
        params={"code": "c", "state": "s"},
        follow_redirects=False,
    )

    assert _landing_error(response) == "expired"


def test_a_stale_purchase_has_expired(lodge, monkeypatch):
    _purchase, token = lodge.fake.add_subscription()
    started = _start(lodge, token)
    query = parse_qs(urlsplit(started.headers["location"]).query)
    real_time = time.time
    monkeypatch.setattr(routes.time, "time", lambda: real_time() + 16 * 60)

    response = lodge.http.get(
        "/api/marketplace/microsoft/callback",
        params={"code": "c", "state": query["state"][0]},
        follow_redirects=False,
    )

    assert _landing_error(response) == "expired"


def test_routes_are_off_on_an_organization_domain(lodge):
    lodge.host.tenant = object()
    _purchase, token = lodge.fake.add_subscription()

    assert _start(lodge, token).status_code == 404


def test_routes_are_off_without_the_fulfillment_app(lodge, monkeypatch):
    monkeypatch.setattr(client.settings, "microsoft_marketplace_client_secret", "")

    assert _start(lodge, "token").status_code == 404
    response = lodge.http.post("/api/marketplace/microsoft/webhook", json={})
    assert response.status_code == 503


# ---------------------------------------------------------------- webhook


@pytest.fixture
def webhook(lodge, monkeypatch):
    calls = SimpleNamespace(tokens=[], applied=[], answer=None)

    def _validate(token, *, audience, tenant_id, caller_app_id):
        calls.tokens.append((token, audience, tenant_id, caller_app_id))
        if token != "good":
            raise EntraTokenError("bad")
        return {}

    def _apply(operation):
        calls.applied.append(operation)
        return Applied(outcome="applied", answer=calls.answer)

    monkeypatch.setattr(routes, "validate_service_token", _validate)
    monkeypatch.setattr(routes, "_apply", _apply)
    purchase, _token = lodge.fake.add_subscription()
    return SimpleNamespace(lodge=lodge, calls=calls, purchase=purchase)


def _post(webhook, body, token: str | None = "good"):
    headers = {"authorization": f"Bearer {token}"} if token else {}
    return webhook.lodge.http.post("/api/marketplace/microsoft/webhook", json=body, headers=headers)


def _body(operation):
    return {
        "id": operation.id,
        "subscriptionId": operation.subscription_id,
        "action": operation.action,
    }


def test_the_webhook_checks_microsofts_token_for_lodges_fulfillment_app(webhook):
    operation = webhook.lodge.fake.add_operation(webhook.purchase.id, "Suspend")

    response = _post(webhook, _body(operation))

    assert response.status_code == 200 and response.json() == {"outcome": "applied"}
    assert webhook.calls.tokens == [
        ("good", "fulfillment-app", "lodge-tenant", client.MARKETPLACE_API_APP_ID)
    ]
    assert webhook.calls.applied == [operation]
    assert webhook.lodge.fake.reports == []


@pytest.mark.parametrize("token", [None, "forged"])
def test_the_webhook_refuses_a_call_without_a_valid_token(webhook, token):
    operation = webhook.lodge.fake.add_operation(webhook.purchase.id, "Unsubscribe")

    response = _post(webhook, _body(operation), token=token)

    assert response.status_code == 401
    assert webhook.calls.applied == []


def test_the_webhook_applies_microsofts_record_not_the_body(webhook):
    operation = webhook.lodge.fake.add_operation(webhook.purchase.id, "Suspend")

    mismatched = _post(webhook, {**_body(operation), "action": "Reinstate"})
    unknown = _post(webhook, {**_body(operation), "id": "made-up"})
    not_json = webhook.lodge.http.post(
        "/api/marketplace/microsoft/webhook",
        content=b"nope",
        headers={"authorization": "Bearer good"},
    )

    assert (mismatched.status_code, unknown.status_code, not_json.status_code) == (400, 400, 400)
    assert webhook.calls.applied == []


def test_the_webhook_answers_microsoft_for_a_plan_change(webhook):
    operation = webhook.lodge.fake.add_operation(
        webhook.purchase.id, "ChangePlan", plan_id="growth"
    )
    webhook.calls.answer = True

    response = _post(webhook, _body(operation))

    assert response.status_code == 200
    assert webhook.lodge.fake.reports == [(webhook.purchase.id, operation.id, True)]


def test_a_failed_answer_asks_microsoft_to_redeliver(webhook):
    operation = webhook.lodge.fake.add_operation(
        webhook.purchase.id, "ChangePlan", plan_id="growth"
    )
    webhook.calls.answer = True
    webhook.lodge.fake.report_fails = True

    assert _post(webhook, _body(operation)).status_code == 502
