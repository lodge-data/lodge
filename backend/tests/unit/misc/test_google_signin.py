"""Sign in with Google: ID token checks and the authorize/callback round trip.

Google itself is replaced by ``FakeGoogle``: real RS256 tokens, a real JWKS
document and a token endpoint served through respx, so discovery, the code
exchange and signature checks all run as they do in production.
"""

from __future__ import annotations

import time
from contextlib import nullcontext
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from backend.api.auth import external_signin
from backend.api.auth import google as routes
from backend.api.auth.external_signin import SignedIn
from backend.core.auth.base import AuthToken
from backend.core.auth.google import signin
from backend.core.auth.google.accounts import GoogleAccountRefused
from backend.core.auth.google.signin import GoogleIdentity, GoogleSignInError, validate_id_token
from backend.modules.tenants.self_serve import SelfServeSignupError
from backend.modules.tenants.self_serve_plan_entry import PlanChoice
from backend.tests.support.google_oidc import (
    AUTHORIZE_URL,
    CLIENT_ID,
    CLIENT_SECRET,
    JWKS_URL,
    install_fake_google,
)

pytestmark = pytest.mark.unit

ORIGIN = "https://lodge.example"
IDEA = "Track every inbound shipment against the purchase order it fills."
OFFERED_USE_CASE = "inbound-receiving"
CHECKOUT_URL = "https://checkout.stripe.com/c/pay/cs_test_signup"


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch, mock_httpx):
    fake = install_fake_google(monkeypatch, mock_httpx)
    yield fake
    signin.reset_caches()


def _validate(google, token: str, nonce: str = "nonce-1") -> GoogleIdentity:
    return validate_id_token(token, client_id=CLIENT_ID, nonce=nonce, jwks_uri=JWKS_URL)


# ---------------------------------------------------------------------------
# ID token checks
# ---------------------------------------------------------------------------


def test_valid_token_names_the_verified_person(google) -> None:
    identity = _validate(google, google.id_token("nonce-1", email="Dana@Gmail.com"))
    assert identity == GoogleIdentity(
        subject="google-subject-1", email="dana@gmail.com", display_name="Dana Ruiz"
    )
    assert identity.verified_email == "dana@gmail.com"


def test_google_owns_its_own_addresses_and_a_workspace_domain_only(google) -> None:
    gmail = _validate(google, google.id_token("nonce-1", email="dana@gmail.com"))
    workspace = _validate(
        google, google.id_token("nonce-1", email="dana@plant.example", hd="Plant.Example")
    )
    consumer_on_work_address = _validate(
        google, google.id_token("nonce-1", email="dana@plant.example")
    )
    other_workspace = _validate(
        google, google.id_token("nonce-1", email="dana@plant.example", hd="elsewhere.example")
    )

    assert gmail.owns_email and gmail.hosted_domain is None
    assert workspace.owns_email and workspace.hosted_domain == "plant.example"
    assert not consumer_on_work_address.owns_email
    assert not other_workspace.owns_email


def test_short_issuer_form_is_accepted(google) -> None:
    identity = _validate(google, google.id_token("nonce-1", iss="accounts.google.com"))
    assert identity.subject == "google-subject-1"


def test_missing_name_falls_back_to_the_email_name(google) -> None:
    identity = _validate(google, google.id_token("nonce-1", name=None))
    assert identity.display_name == "dana"


@pytest.mark.parametrize(
    ("overrides", "nonce"),
    [
        ({}, "another-nonce"),
        ({"nonce": None}, "nonce-1"),
        ({"aud": "someone-else.apps.googleusercontent.com"}, "nonce-1"),
        ({"azp": "someone-else.apps.googleusercontent.com"}, "nonce-1"),
        ({"iss": "https://evil.example"}, "nonce-1"),
        ({"exp": int(time.time()) - 3600}, "nonce-1"),
        ({"email": None}, "nonce-1"),
    ],
    ids=[
        "bad-nonce",
        "no-nonce",
        "wrong-audience",
        "wrong-azp",
        "wrong-issuer",
        "expired",
        "no-email",
    ],
)
def test_untrustworthy_tokens_are_refused(google, overrides: dict, nonce: str) -> None:
    with pytest.raises(GoogleSignInError) as refused:
        _validate(google, google.id_token("nonce-1", **overrides), nonce)
    assert refused.value.code == "unverifiable"


@pytest.mark.parametrize("verified", [False, "false", None])
def test_unverified_email_is_refused(google, verified) -> None:
    with pytest.raises(GoogleSignInError) as refused:
        _validate(google, google.id_token("nonce-1", email_verified=verified))
    assert refused.value.code == "email_unverified"


def test_string_true_email_verified_is_accepted(google) -> None:
    assert _validate(google, google.id_token("nonce-1", email_verified="true")).email


def test_token_signed_by_another_key_is_refused(google) -> None:
    from backend.tests.support.google_oidc import FakeGoogle

    impostor = FakeGoogle(router=google.router)
    with pytest.raises(GoogleSignInError) as refused:
        _validate(google, impostor.id_token("nonce-1"))
    assert refused.value.code == "unverifiable"


def test_rotated_key_is_fetched_once_and_then_cached(google) -> None:
    _validate(google, google.id_token("nonce-1"))
    assert google.jwks_fetches == 1
    _validate(google, google.id_token("nonce-1"))
    assert google.jwks_fetches == 1

    google.kid = "google-key-2"
    _validate(google, google.id_token("nonce-1"))
    assert google.jwks_fetches == 2


def test_unknown_key_after_refetch_is_refused(google) -> None:
    token = google.id_token("nonce-1")
    google.kid = "google-key-2"
    with pytest.raises(GoogleSignInError) as refused:
        _validate(google, token)
    assert refused.value.code == "unverifiable"
    assert google.jwks_fetches == 2


def test_disabled_when_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(signin.settings, "google_signin_client_id", CLIENT_ID)
    monkeypatch.setattr(signin.settings, "google_signin_client_secret", "")
    assert signin.google_signin_enabled() is False
    monkeypatch.setattr(signin.settings, "google_signin_client_secret", CLIENT_SECRET)
    assert signin.google_signin_enabled() is True


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@pytest.fixture
def lodge(google, monkeypatch: pytest.MonkeyPatch, redis_client):
    monkeypatch.setattr(routes, "public_origin", lambda: ORIGIN)
    monkeypatch.setattr(external_signin, "public_origin", lambda: ORIGIN)
    host = SimpleNamespace(tenant=None)

    async def _host_tenant(request):
        return host.tenant

    def _offered(_session, key):
        if key != OFFERED_USE_CASE:
            raise SelfServeSignupError("Choose one of the starting use cases Lodge offers.")
        return key

    # The offered use cases come from the database; this deployment offers one.
    monkeypatch.setattr(external_signin, "get_session", nullcontext)
    monkeypatch.setattr(external_signin, "validate_use_case_choice", _offered)

    monkeypatch.setattr(routes, "resolve_request_host_tenant_async", _host_tenant)
    outcome = SimpleNamespace(refusal=None, landing_path=None, checkout_url=None)
    signed_in: list[tuple[GoogleIdentity, object]] = []

    def _sign_in(identity, context, request):
        if outcome.refusal is not None:
            raise outcome.refusal
        signed_in.append((identity, context))
        return SignedIn(
            token=AuthToken(access_token="access", refresh_token="refresh", expires_in=900),
            landing_path=outcome.landing_path or context.next_path,
            checkout_url=outcome.checkout_url,
        )

    monkeypatch.setattr(routes, "_sign_in", _sign_in)
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-session-only")
    app.include_router(routes.router)
    with TestClient(app) as http:
        yield SimpleNamespace(
            http=http,
            host=host,
            google=google,
            outcome=outcome,
            signed_in=signed_in,
            redis=redis_client,
        )


def _authorize(lodge, **params: str) -> dict[str, list[str]]:
    params.setdefault("next", "/projects/p1/workspace")
    response = lodge.http.get("/auth/google/authorize", params=params, follow_redirects=False)
    assert response.status_code == 302, response.text
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == AUTHORIZE_URL
    query = parse_qs(location.query)
    lodge.google.pending_nonce = query["nonce"][0]
    return query


def _callback(lodge, query: dict[str, list[str]], **overrides: str):
    params = {"code": "auth-code", "state": query["state"][0], **overrides}
    return lodge.http.get("/auth/google/callback", params=params, follow_redirects=False)


def test_round_trip_signs_in_and_returns_to_the_requested_page(lodge) -> None:
    query = _authorize(lodge)
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [f"{ORIGIN}/api/auth/google/callback"]
    assert query["scope"] == ["openid email profile"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["response_type"] == ["code"]

    response = _callback(lodge, query)

    assert response.status_code == 302
    assert response.headers["location"] == f"{ORIGIN}/projects/p1/workspace"
    cookies = response.headers.get_list("set-cookie")
    assert any(cookie.startswith("access_token=access") for cookie in cookies)
    assert any(cookie.startswith("refresh_token=refresh") for cookie in cookies)
    [exchange] = lodge.google.token_requests
    assert exchange["code"] == "auth-code"
    assert exchange["client_secret"] == CLIENT_SECRET
    assert exchange["grant_type"] == "authorization_code"
    assert exchange["code_verifier"]
    [(identity, context)] = lodge.signed_in
    assert identity.email == "dana@gmail.com"
    assert context.intent == "signin"


def test_signup_context_survives_the_round_trip(lodge) -> None:
    lodge.outcome.landing_path = "/projects/new/research?conversation=c1"
    query = _authorize(
        lodge,
        next="/",
        intent="signup",
        idea=IDEA,
        use_case=OFFERED_USE_CASE,
        plan="growth",
        interval="year",
        ref="hn",
        utm_source="newsletter",
        posthog_distinct_id="a0000106-0000-4000-9000-000000000106",
    )
    # The idea waits in Redis, not in the session cookie.
    assert len(lodge.redis.keys("lodge:signin-idea:*")) == 1

    response = _callback(lodge, query)

    assert response.headers["location"] == f"{ORIGIN}/projects/new/research?conversation=c1"
    [(_, context)] = lodge.signed_in
    assert context.intent == "signup"
    assert context.signup.idea == IDEA
    assert context.signup.starting_use_case == OFFERED_USE_CASE
    assert context.signup.plan == PlanChoice(plan="growth", interval="year")
    assert context.signup.posthog_distinct_id == "a0000106-0000-4000-9000-000000000106"
    assert context.signup.attribution is not None
    assert context.signup.attribution.ref == "hn"
    assert context.signup.attribution.utm_source == "newsletter"
    # Read once, then gone.
    assert lodge.redis.keys("lodge:signin-idea:*") == []


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, PlanChoice(plan="growth", interval="month")),
        ({"plan": "free", "interval": "year"}, PlanChoice(plan="free", interval=None)),
        ({"plan": "enterprise"}, PlanChoice(plan="growth", interval="month")),
        ({"plan": "Starter"}, PlanChoice(plan="starter", interval="month")),
        ({"plan": "starter", "interval": "weekly"}, PlanChoice(plan="starter", interval="month")),
        ({"plan": "starter", "interval": "year"}, PlanChoice(plan="starter", interval="year")),
    ],
)
def test_the_chosen_plan_rides_the_round_trip_and_no_plan_means_the_growth_trial(
    lodge, params: dict[str, str], expected: PlanChoice
) -> None:
    query = _authorize(lodge, intent="signup", **params)
    _callback(lodge, query)
    [(_, context)] = lodge.signed_in
    assert context.signup.plan == expected


def test_a_new_starter_organization_goes_to_checkout_signed_in(lodge) -> None:
    lodge.outcome.landing_path = "/projects/new/start"
    lodge.outcome.checkout_url = CHECKOUT_URL
    query = _authorize(lodge, intent="signup", plan="starter", interval="month")

    response = _callback(lodge, query)

    assert response.headers["location"] == CHECKOUT_URL
    cookies = response.headers.get_list("set-cookie")
    assert any(cookie.startswith("access_token=access") for cookie in cookies)


def test_a_use_case_lodge_does_not_offer_is_refused_before_google(lodge) -> None:
    response = lodge.http.get(
        "/auth/google/authorize",
        params={"intent": "signup", "use_case": "not-offered"},
        follow_redirects=False,
    )
    assert response.status_code == 400
    assert lodge.google.token_requests == []


def test_callback_with_another_state_is_refused(lodge) -> None:
    query = _authorize(lodge)
    response = _callback(lodge, query, state="forged")
    assert response.headers["location"] == f"{ORIGIN}/login?signin_error=google_state_mismatch"
    assert not any(
        cookie.startswith("access_token=") for cookie in response.headers.get_list("set-cookie")
    )
    assert lodge.google.token_requests == []
    assert lodge.signed_in == []


def test_token_for_another_nonce_is_refused(lodge) -> None:
    query = _authorize(lodge)
    lodge.google.pending_nonce = "not-the-one-lodge-sent"
    response = _callback(lodge, query)
    assert response.headers["location"] == f"{ORIGIN}/login?signin_error=google_unverifiable"
    assert lodge.signed_in == []


def test_unverified_google_email_is_refused(lodge) -> None:
    lodge.google.claims["email_verified"] = False
    query = _authorize(lodge)
    response = _callback(lodge, query)
    assert response.headers["location"] == f"{ORIGIN}/login?signin_error=google_email_unverified"
    assert lodge.signed_in == []


def test_callback_cannot_be_replayed(lodge) -> None:
    query = _authorize(lodge)
    _callback(lodge, query)
    replay = _callback(lodge, query)
    assert replay.headers["location"] == f"{ORIGIN}/login?signin_error=google_expired"
    assert len(lodge.google.token_requests) == 1


def test_person_canceling_at_google_is_refused(lodge) -> None:
    query = _authorize(lodge)
    response = _callback(lodge, query, error="access_denied")
    assert response.headers["location"] == f"{ORIGIN}/login?signin_error=google_canceled"
    assert lodge.google.token_requests == []


@pytest.mark.parametrize("code", ["two_step_enabled", "organization_sso", "no_account"])
def test_refused_account_returns_to_login_with_the_reason(lodge, code: str) -> None:
    lodge.outcome.refusal = GoogleAccountRefused(code, "Refused.")
    query = _authorize(lodge)
    response = _callback(lodge, query)
    assert response.headers["location"] == f"{ORIGIN}/login?signin_error=google_{code}"


def test_unreachable_google_returns_to_login(lodge) -> None:
    import httpx

    signin.reset_caches()
    lodge.google.router.get(signin.DISCOVERY_URL).mock(return_value=httpx.Response(503))
    response = lodge.http.get("/auth/google/authorize", follow_redirects=False)
    assert response.headers["location"] == f"{ORIGIN}/login?signin_error=google_unreachable"


@pytest.mark.parametrize(
    "params",
    [
        {"next": "https://evil.example"},
        {"next": "//evil.example"},
        {"intent": "admin"},
        {"idea": "too short"},
        {"use_case": "x" * 65},
    ],
)
def test_invalid_authorize_requests_are_refused(lodge, params: dict[str, str]) -> None:
    response = lodge.http.get("/auth/google/authorize", params=params, follow_redirects=False)
    assert response.status_code == 400


def test_starting_sign_in_is_limited_per_ip(lodge, monkeypatch) -> None:
    monkeypatch.setattr(
        external_signin.settings, "self_serve_external_authorize_requests_per_hour_ip", 2
    )
    statuses = [
        lodge.http.get("/auth/google/authorize", follow_redirects=False).status_code
        for _ in range(3)
    ]
    assert statuses == [302, 302, 429]


def test_custom_domains_do_not_offer_google_sign_in(lodge) -> None:
    lodge.host.tenant = SimpleNamespace(tenant_id="tenant", origin="https://ops.plant.example")
    assert lodge.http.get("/auth/google/authorize", follow_redirects=False).status_code == 404
    assert lodge.http.get("/auth/google/callback", follow_redirects=False).status_code == 404


def test_unconfigured_lodge_does_not_offer_google_sign_in(lodge, monkeypatch) -> None:
    monkeypatch.setattr(signin.settings, "google_signin_client_secret", "")
    assert lodge.http.get("/auth/google/authorize", follow_redirects=False).status_code == 404
    assert lodge.http.get("/auth/google/callback", follow_redirects=False).status_code == 404
