"""Tests for the generic OAuth2 flow primitives.

Covers PKCE generation, state tokens, authorize URL building, and
token exchange via a mocked httpx transport. No real HTTP is made.
"""

from __future__ import annotations

import base64
import hashlib
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from backend.core.connectors.oauth.flow import (
    OAuthFlowError,
    build_authorize_url,
    exchange_code_for_credentials,
    generate_pkce_pair,
    generate_state,
    refresh_access_token,
)
from backend.core.connectors.oauth.providers import (
    GOOGLE_DRIVE_OAUTH,
    ONEDRIVE_OAUTH,
    OAuthConfigError,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_saved_platform_app(monkeypatch):
    monkeypatch.setattr(
        "backend.core.connectors.oauth.platform_apps.platform_app_credentials", lambda _: None
    )


@pytest.fixture(autouse=True)
def _configure_test_credentials(monkeypatch: pytest.MonkeyPatch):
    """Stub both providers with known client credentials for each test."""
    from backend.config import settings

    monkeypatch.setattr(settings, "google_drive_client_id", "google-client-id")
    monkeypatch.setattr(settings, "google_drive_client_secret", "google-secret")
    monkeypatch.setattr(settings, "oidc_provider_url", "")
    monkeypatch.setattr(settings, "oidc_client_id", "")
    monkeypatch.setattr(settings, "oidc_client_secret", "")
    monkeypatch.setattr(settings, "microsoft_client_id", "ms-client-id")
    monkeypatch.setattr(settings, "microsoft_client_secret", "ms-secret")
    monkeypatch.setattr(settings, "microsoft_tenant_id", "common")
    yield


class TestPkce:
    def test_verifier_length_is_valid(self):
        """RFC 7636 requires 43-128 chars of unreserved URL-safe."""
        verifier, _ = generate_pkce_pair()
        assert 43 <= len(verifier) <= 128

    def test_challenge_is_base64url_sha256_of_verifier(self):
        verifier, challenge = generate_pkce_pair()
        expected_digest = hashlib.sha256(verifier.encode("ascii")).digest()
        expected_challenge = base64.urlsafe_b64encode(expected_digest).rstrip(b"=").decode("ascii")
        assert challenge == expected_challenge

    def test_each_call_is_unique(self):
        pairs = {generate_pkce_pair() for _ in range(10)}
        assert len(pairs) == 10

    def test_challenge_has_no_padding(self):
        _, challenge = generate_pkce_pair()
        assert "=" not in challenge


class TestState:
    def test_state_is_nonempty(self):
        assert generate_state()

    def test_state_is_unique(self):
        states = {generate_state() for _ in range(10)}
        assert len(states) == 10

    def test_state_is_url_safe(self):
        state = generate_state()
        # base64url alphabet
        allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        assert all(c in allowed for c in state)


class TestBuildAuthorizeUrl:
    def test_google_authorize_url_structure(self):
        url = build_authorize_url(
            GOOGLE_DRIVE_OAUTH,
            redirect_uri="https://example.test/callback",
            state="STATE",
            code_challenge="CHALLENGE",
        )
        parsed = urlparse(url)
        assert parsed.netloc == "accounts.google.com"
        assert parsed.path == "/o/oauth2/v2/auth"
        params = parse_qs(parsed.query)
        assert params["response_type"] == ["code"]
        assert params["client_id"] == ["google-client-id"]
        assert params["redirect_uri"] == ["https://example.test/callback"]
        assert params["state"] == ["STATE"]
        assert params["code_challenge"] == ["CHALLENGE"]
        assert params["code_challenge_method"] == ["S256"]
        assert params["access_type"] == ["offline"]
        assert params["prompt"] == ["consent"]

    def test_google_scopes_are_space_separated(self):
        url = build_authorize_url(
            GOOGLE_DRIVE_OAUTH,
            redirect_uri="https://example.test/cb",
            state="s",
            code_challenge="c",
        )
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        assert params["scope"] == [
            "https://www.googleapis.com/auth/drive.readonly "
            "https://www.googleapis.com/auth/spreadsheets openid email"
        ]

    def test_onedrive_tenant_substitution(self):
        url = build_authorize_url(
            ONEDRIVE_OAUTH,
            redirect_uri="https://example.test/cb",
            state="s",
            code_challenge="c",
        )
        assert "login.microsoftonline.com/common/oauth2/v2.0/authorize" in url
        # Scope list uses space separation — MS accepts space-delimited
        # scopes in the query.
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        scopes = params["scope"][0].split(" ")
        assert "offline_access" in scopes
        assert "Files.Read" in scopes
        assert "User.Read" in scopes

    def test_missing_client_id_raises_oauth_config_error(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "")
        with pytest.raises(OAuthConfigError):
            build_authorize_url(
                GOOGLE_DRIVE_OAUTH,
                redirect_uri="https://example.test/cb",
                state="s",
                code_challenge="c",
            )


class TestExchangeCodeForCredentials:
    def _stub_httpx(self, monkeypatch, transport: httpx.MockTransport) -> None:
        """Replace httpx.Client to route through the given MockTransport."""
        original_client = httpx.Client

        def _factory(*args, **kwargs):
            kwargs["transport"] = transport
            return original_client(*args, **kwargs)

        monkeypatch.setattr("backend.core.connectors.oauth.flow.httpx.Client", _factory)

    def test_happy_path_returns_token_response(self, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            # Assert the POST body contains the expected grant fields.
            body = dict(parse_qs(request.content.decode()))
            assert body["grant_type"] == ["authorization_code"]
            assert body["code"] == ["test-code"]
            assert body["code_verifier"] == ["test-verifier"]
            assert body["client_id"] == ["google-client-id"]
            assert body["client_secret"] == ["google-secret"]
            return httpx.Response(
                200,
                json={
                    "access_token": "at-token",
                    "refresh_token": "rt-token",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                },
            )

        self._stub_httpx(monkeypatch, httpx.MockTransport(handler))
        result = exchange_code_for_credentials(
            GOOGLE_DRIVE_OAUTH,
            code="test-code",
            code_verifier="test-verifier",
            redirect_uri="https://example.test/cb",
        )
        assert result["access_token"] == "at-token"
        assert result["refresh_token"] == "rt-token"

    def test_provider_error_response_raises(self, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400,
                json={
                    "error": "invalid_grant",
                    "error_description": "Code expired",
                },
            )

        self._stub_httpx(monkeypatch, httpx.MockTransport(handler))
        with pytest.raises(OAuthFlowError) as exc_info:
            exchange_code_for_credentials(
                GOOGLE_DRIVE_OAUTH,
                code="bad",
                code_verifier="v",
                redirect_uri="https://example.test/cb",
            )
        assert "invalid_grant" in str(exc_info.value)
        assert "Code expired" in str(exc_info.value)

    def test_network_error_raises_oauth_flow_error(self, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        self._stub_httpx(monkeypatch, httpx.MockTransport(handler))
        with pytest.raises(OAuthFlowError) as exc_info:
            exchange_code_for_credentials(
                GOOGLE_DRIVE_OAUTH,
                code="x",
                code_verifier="v",
                redirect_uri="https://example.test/cb",
            )
        assert "unreachable" in str(exc_info.value).lower()


class TestRefreshAccessToken:
    def test_refresh_happy_path(self, monkeypatch):
        original_client = httpx.Client

        def handler(request: httpx.Request) -> httpx.Response:
            body = dict(parse_qs(request.content.decode()))
            assert body["grant_type"] == ["refresh_token"]
            assert body["refresh_token"] == ["stored-rt"]
            return httpx.Response(
                200,
                json={"access_token": "new-at", "expires_in": 3600},
            )

        transport = httpx.MockTransport(handler)

        def _factory(*args, **kwargs):
            kwargs["transport"] = transport
            return original_client(*args, **kwargs)

        monkeypatch.setattr("backend.core.connectors.oauth.flow.httpx.Client", _factory)

        result = refresh_access_token(ONEDRIVE_OAUTH, "stored-rt")
        assert result["access_token"] == "new-at"


def test_a_refresh_uses_the_client_that_issued_the_token(monkeypatch) -> None:
    """Google binds a refresh token to its client; the tenant's must be reused."""
    import uuid

    from backend.core.connectors.oauth import flow, providers

    tenant_id = uuid.uuid4()
    looked_up: list[object] = []

    def _tenant_client(spec, tenant):
        looked_up.append(tenant)
        return ("tenant-id", "tenant-secret") if tenant else None

    sent: list[dict] = []
    monkeypatch.setattr(providers, "tenant_client_credentials", _tenant_client)
    monkeypatch.setattr(
        flow,
        "_post_token",
        lambda url, data, **kwargs: sent.append(data) or {"access_token": "fresh"},
    )

    token = flow.access_token_from_credentials(
        providers.GMAIL_OAUTH,
        {"refresh_token": "r", "oauth_client_tenant_id": str(tenant_id)},
    )

    assert token == "fresh"
    assert looked_up == [str(tenant_id)]
    assert sent[0]["client_id"] == "tenant-id"
    assert sent[0]["client_secret"] == "tenant-secret"
