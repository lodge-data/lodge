"""Drive ingestion refreshes with the same OAuth app as connector sign-in."""

from unittest.mock import MagicMock
from urllib.parse import parse_qs

import pytest
import responses
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from backend.config import settings
from backend.core.connectors.oauth import platform_apps, providers
from backend.core.connectors.providers.google_drive import auth


@pytest.fixture
def google_auth(monkeypatch):
    for name in (
        "google_drive_client_id",
        "google_drive_client_secret",
        "oidc_client_id",
        "oidc_client_secret",
        "oidc_provider_url",
    ):
        monkeypatch.setattr(settings, name, "")
    monkeypatch.setattr(platform_apps, "platform_app_credentials", lambda namespace: None)
    monkeypatch.setattr(providers, "tenant_client_credentials", lambda *args: None)
    credentials = MagicMock()
    credentials.return_value.valid = False
    monkeypatch.setattr(auth, "Credentials", credentials)
    monkeypatch.setattr(auth, "Request", MagicMock())
    monkeypatch.setattr(auth, "build", MagicMock())
    return credentials


def assert_client(google_auth, client_id, client_secret):
    auth.build_drive_service({"refresh_token": "test-refresh"})
    assert google_auth.call_args.kwargs["client_id"] == client_id
    assert google_auth.call_args.kwargs["client_secret"] == client_secret
    google_auth.return_value.refresh.assert_called_once()
    auth.build.assert_called_once_with(
        "drive", "v3", credentials=google_auth.return_value, cache_discovery=False
    )


def test_shared_registration_is_used_before_environment(google_auth, monkeypatch):
    monkeypatch.setattr(
        platform_apps,
        "platform_app_credentials",
        lambda namespace: {"client_id": "shared-id", "client_secret": "shared-secret"},
    )
    monkeypatch.setattr(settings, "google_drive_client_id", "environment-id")
    monkeypatch.setattr(settings, "google_drive_client_secret", "environment-secret")
    assert_client(google_auth, "shared-id", "shared-secret")


@responses.activate
def test_real_refresh_request_uses_shared_registration(google_auth, monkeypatch):
    monkeypatch.setattr(auth, "Credentials", Credentials)
    monkeypatch.setattr(auth, "Request", Request)
    monkeypatch.setattr(
        platform_apps,
        "platform_app_credentials",
        lambda namespace: {"client_id": "shared-id", "client_secret": "shared-secret"},
    )
    responses.post(
        "https://oauth2.googleapis.com/token",
        json={"access_token": "test-access", "expires_in": 3600, "token_type": "Bearer"},
    )
    auth.build_drive_service({"refresh_token": "test-refresh"})
    body = responses.calls[0].request.body
    payload = parse_qs(body.decode() if isinstance(body, bytes) else body)
    assert payload["client_id"] == ["shared-id"]
    assert payload["client_secret"] == ["shared-secret"]
    assert payload["refresh_token"] == ["test-refresh"]
    assert auth.build.call_args.kwargs["credentials"].token == "test-access"


def test_environment_client_still_works(google_auth, monkeypatch):
    monkeypatch.setattr(settings, "google_drive_client_id", "environment-id")
    monkeypatch.setattr(settings, "google_drive_client_secret", "environment-secret")
    assert_client(google_auth, "environment-id", "environment-secret")


def test_google_oidc_fallback_still_works(google_auth, monkeypatch):
    monkeypatch.setattr(settings, "oidc_provider_url", "https://accounts.google.com")
    monkeypatch.setattr(settings, "oidc_client_id", "oidc-id")
    monkeypatch.setattr(settings, "oidc_client_secret", "oidc-secret")
    assert_client(google_auth, "oidc-id", "oidc-secret")


def test_token_issuing_tenant_wins_over_explicit_credentials(google_auth, monkeypatch):
    tenant_id = "test-tenant"

    def tenant_client(spec, issuing_tenant):
        assert spec is providers.GOOGLE_DRIVE_OAUTH
        assert issuing_tenant == tenant_id
        return "tenant-id", "tenant-secret"

    monkeypatch.setattr(providers, "tenant_client_credentials", tenant_client)
    auth.build_drive_service(
        {
            "refresh_token": "test-refresh",
            providers.TENANT_CLIENT_CREDENTIAL_KEY: tenant_id,
            "client_id": "explicit-id",
            "client_secret": "explicit-secret",
        }
    )
    assert google_auth.call_args.kwargs["client_id"] == "tenant-id"
    assert google_auth.call_args.kwargs["client_secret"] == "tenant-secret"


def test_explicit_client_pair_is_preserved(google_auth):
    auth.build_drive_service(
        {
            "refresh_token": "test-refresh",
            "client_id": "explicit-id",
            "client_secret": "explicit-secret",
        }
    )
    assert google_auth.call_args.kwargs["client_id"] == "explicit-id"
    assert google_auth.call_args.kwargs["client_secret"] == "explicit-secret"


def test_incomplete_tenant_override_does_not_use_another_app(google_auth, monkeypatch):
    def incomplete_override(*args):
        raise providers.OAuthConfigError("Tenant OAuth is half configured")

    monkeypatch.setattr(providers, "tenant_client_credentials", incomplete_override)
    with pytest.raises(providers.OAuthConfigError, match="half configured"):
        auth.build_drive_service(
            {
                "refresh_token": "test-refresh",
                providers.TENANT_CLIENT_CREDENTIAL_KEY: "test-tenant",
            }
        )
    google_auth.assert_not_called()


@pytest.mark.parametrize("field", ["client_id", "client_secret"])
def test_partial_explicit_client_is_refused_before_refresh(google_auth, field):
    with pytest.raises(providers.OAuthConfigError, match="both explicit"):
        auth.build_drive_service({"refresh_token": "test-refresh", field: "incomplete"})
    google_auth.assert_not_called()


@pytest.mark.parametrize("field", ["client_id", "client_secret"])
def test_non_text_explicit_client_is_refused_before_refresh(google_auth, field):
    credentials = {
        "refresh_token": "test-refresh",
        "client_id": "explicit-id",
        "client_secret": "explicit-secret",
    }
    credentials[field] = 42
    with pytest.raises(providers.OAuthConfigError, match="both explicit"):
        auth.build_drive_service(credentials)
    google_auth.assert_not_called()


def test_missing_configuration_is_refused_before_refresh(google_auth):
    with pytest.raises(providers.OAuthConfigError):
        auth.build_drive_service({"refresh_token": "test-refresh"})
    google_auth.assert_not_called()


def test_non_google_oidc_credentials_are_not_used(google_auth, monkeypatch):
    monkeypatch.setattr(settings, "oidc_provider_url", "https://login.example.org")
    monkeypatch.setattr(settings, "oidc_client_id", "other-id")
    monkeypatch.setattr(settings, "oidc_client_secret", "other-secret")
    with pytest.raises(providers.OAuthConfigError):
        auth.build_drive_service({"refresh_token": "test-refresh"})
    google_auth.assert_not_called()
