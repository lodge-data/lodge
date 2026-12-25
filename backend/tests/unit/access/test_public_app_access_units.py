"""Shape rules for public app access settings, provider presets and end-user tokens."""

from __future__ import annotations

import pytest

from backend.modules.public_apps.access import (
    ALLOWED_ALGORITHMS,
    SHARED_SECRET_ALGORITHMS,
    allowed_algorithms,
    validate_access,
)
from backend.modules.public_apps.access_values import InvalidPublicAppAccess, embed_origin
from backend.modules.public_apps.end_user_auth import bearer_token
from backend.modules.public_apps.external_apps import allowed_origin, is_external_app_id, new_app_id
from backend.modules.public_apps.providers import (
    FIREBASE_JWKS_URL,
    derive_settings,
    validate_provider_input,
)
from backend.modules.public_apps.signing_keys import _ttl
from backend.tests.support import public_app_tokens as idp


def test_no_algorithm_list_accepts_none_and_only_secret_mode_accepts_hmac() -> None:
    assert "none" not in ALLOWED_ALGORITHMS + SHARED_SECRET_ALGORITHMS
    assert not any(alg.startswith("HS") for alg in ALLOWED_ALGORITHMS)
    assert allowed_algorithms("jwks_url") == allowed_algorithms("jwks") == ALLOWED_ALGORITHMS
    assert allowed_algorithms("shared_secret") == SHARED_SECRET_ALGORITHMS


@pytest.mark.parametrize(
    ("provider", "provider_input", "issuer", "jwks_url", "audiences"),
    [
        (
            "supabase",
            {"project_url": "https://abcdefghijklmnopqrst.supabase.co/"},
            "https://abcdefghijklmnopqrst.supabase.co/auth/v1",
            "https://abcdefghijklmnopqrst.supabase.co/auth/v1/.well-known/jwks.json",
            ("authenticated",),
        ),
        (
            "auth0",
            {"domain": "fans.us.auth0.com"},
            "https://fans.us.auth0.com/",
            "https://fans.us.auth0.com/.well-known/jwks.json",
            (),
        ),
        (
            "clerk",
            {"frontend_api_url": "https://clerk.fans.example.com"},
            "https://clerk.fans.example.com",
            "https://clerk.fans.example.com/.well-known/jwks.json",
            (),
        ),
        (
            "firebase",
            {"project_id": "fans-prod"},
            "https://securetoken.google.com/fans-prod",
            FIREBASE_JWKS_URL,
            ("fans-prod",),
        ),
        (
            "cognito",
            {"region": "us-east-1", "user_pool_id": "us-east-1_AbC123dEf"},
            "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_AbC123dEf",
            "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_AbC123dEf/.well-known/jwks.json",
            (),
        ),
    ],
)
def test_provider_presets_derive_issuer_keys_and_audience(
    provider: str, provider_input: dict, issuer: str, jwks_url: str, audiences: tuple
) -> None:
    derived = derive_settings(provider, validate_provider_input(provider, provider_input))

    assert (derived.issuer, derived.jwks_url, derived.audiences) == (issuer, jwks_url, audiences)


def test_openid_connect_derives_its_discovery_document() -> None:
    derived = derive_settings(
        "oidc", validate_provider_input("oidc", {"issuer": "https://login.example.com/realm/"})
    )

    assert (
        derived.discovery_url == "https://login.example.com/realm/.well-known/openid-configuration"
    )
    assert derived.jwks_url is None


@pytest.mark.parametrize(
    ("provider", "provider_input"),
    [
        ("supabase", {"project_url": "http://abc.supabase.co"}),
        ("supabase", {"project_url": "https://abc.supabase.co/auth/v1"}),
        ("auth0", {"domain": "fans.auth0.com/evil"}),
        ("firebase", {"project_id": "Fans_Prod"}),
        ("cognito", {"region": "us-east-1", "user_pool_id": "eu-west-1_AbC123"}),
        ("cognito", {"region": "us-east-1"}),
        ("oidc", {"issuer": "http://login.example.com"}),
        ("custom", {"issuer": "x"}),
        ("okta", {}),
    ],
)
def test_provider_inputs_are_checked(provider: str, provider_input: dict) -> None:
    with pytest.raises(InvalidPublicAppAccess):
        validate_provider_input(provider, provider_input)


@pytest.mark.parametrize(
    ("raw", "origin"),
    [
        ("https://App.Example.com", "https://app.example.com"),
        ("https://app.example.com:443/", "https://app.example.com"),
        ("https://app.example.com:8443", "https://app.example.com:8443"),
    ],
)
def test_embed_origins_are_normalized(raw: str, origin: str) -> None:
    assert embed_origin(raw) == origin


@pytest.mark.parametrize(
    "raw",
    [
        "http://app.example.com",
        "https://*.example.com",
        "https://app.example.com/path",
        "https://user@app.example.com",
        "https://app.example.com 'unsafe-inline'",
        "https://localhost",
    ],
)
def test_embed_origins_refuse_anything_but_an_exact_https_origin(raw: str) -> None:
    with pytest.raises(InvalidPublicAppAccess):
        embed_origin(raw)


def test_external_apps_accept_localhost_http_only_as_written() -> None:
    assert allowed_origin("http://localhost:5173") == "http://localhost:5173"
    assert allowed_origin("http://127.0.0.1:3000/") == "http://127.0.0.1:3000"
    with pytest.raises(InvalidPublicAppAccess):
        allowed_origin("http://fans.example.com")
    with pytest.raises(InvalidPublicAppAccess):
        allowed_origin("http://localhost:99999")


def test_app_ids_are_public_shaped_and_distinct_from_links() -> None:
    first, second = new_app_id(), new_app_id()

    assert first != second and is_external_app_id(first)
    assert not is_external_app_id("exapp_" + "0" * 48)


def test_a_shared_secret_is_encrypted_and_never_in_the_policy_repr() -> None:
    secret = "a-shared-secret-" + "x" * 32
    settings = validate_access(
        "signed_in",
        idp.sign_in_settings(
            key_source="shared_secret", jwks=None, shared_secret=secret, algorithms=["HS256"]
        ),
    )

    assert settings.sign_in is not None
    assert settings.sign_in.shared_secret_encrypted
    assert secret not in settings.sign_in.shared_secret_encrypted
    assert secret not in repr(settings)


def test_a_short_shared_secret_is_refused() -> None:
    with pytest.raises(InvalidPublicAppAccess):
        validate_access(
            "signed_in",
            idp.sign_in_settings(
                key_source="shared_secret", jwks=None, shared_secret="short", algorithms=["HS256"]
            ),
        )


@pytest.mark.parametrize(
    ("header", "token"),
    [(None, None), ("", None), ("Bearer abc", "abc"), ("bearer  abc ", "abc"), ("Basic abc", "")],
)
def test_bearer_tokens_are_read_from_the_authorization_header(header, token) -> None:
    assert bearer_token(header) == token


@pytest.mark.parametrize(
    ("cache_control", "ttl"),
    [
        (None, 600.0),
        ("max-age=5", 60.0),
        ("public, max-age=1800", 1800.0),
        ("max-age=999999", 3600.0),
        ("no-store", 60.0),
    ],
)
def test_key_sets_are_cached_as_long_as_the_provider_says_within_bounds(
    cache_control: str | None, ttl: float
) -> None:
    assert _ttl(cache_control) == ttl


def test_the_public_app_cors_layer_runs_outside_the_deployment_cors_layer() -> None:
    from fastapi.middleware.cors import CORSMiddleware

    from backend.api.public_apps.cors import PublicAppCorsMiddleware
    from backend.main import app

    order = [entry.cls for entry in app.user_middleware]
    assert order.index(PublicAppCorsMiddleware) < order.index(CORSMiddleware)


def test_no_public_route_can_read_a_lodge_credential() -> None:
    from fastapi import APIRouter, Depends

    from backend.api.auth import get_current_user
    from backend.api.public_apps import assert_no_lodge_credentials, public_router

    assert_no_lodge_credentials(public_router)

    def nested(user=Depends(get_current_user)) -> None:  # noqa: B008
        return None

    unsafe = APIRouter()

    @unsafe.get("/public-apps/{token}/leak")
    def leak(_: None = Depends(nested)) -> None:  # noqa: B008
        return None

    with pytest.raises(RuntimeError, match="depends on a Lodge credential"):
        assert_no_lodge_credentials(unsafe)


def test_a_key_fetch_is_held_to_the_documented_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Key fetches run under the deadline, read timeout, and size cap the docs promise.

    The guard itself (``lodge_egress``) is tested in its own package. What is
    Lodge's own is that a key fetch asks it for these limits.
    """

    import lodge_egress

    from backend.modules.public_apps import signing_keys

    seen: dict[str, object] = {}

    def fake_fetch(url: str, **kwargs: object) -> lodge_egress.FetchResult:
        seen.update(kwargs)
        return lodge_egress.FetchResult(
            status=200, headers={}, body=b"{}", truncated=False, url=url
        )

    monkeypatch.setattr(lodge_egress, "fetch", fake_fetch)

    signing_keys.fetch_json("https://keys.example.com/jwks.json")

    assert seen["deadline_seconds"] == signing_keys.FETCH_TIMEOUT_SECONDS == 5
    assert seen["max_bytes"] == signing_keys.MAX_DOCUMENT_BYTES == 256 * 1024
    assert seen["authorizer"] is signing_keys._https_public
