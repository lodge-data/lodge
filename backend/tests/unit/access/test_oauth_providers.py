"""Tests for the OAuthProviderSpec registry and resolution helpers."""

from __future__ import annotations

import pytest

from backend.core.connectors.oauth.providers import (
    GMAIL_OAUTH,
    GOOGLE_DRIVE_OAUTH,
    NOTION_OAUTH,
    OAUTH_PROVIDERS,
    ONEDRIVE_OAUTH,
    OAuthConfigError,
    OAuthProviderSpec,
    OAuthTokenResponseError,
    credentials_from_token_response,
    get_provider,
    resolve_client_credentials,
    resolve_endpoints,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_saved_platform_app(monkeypatch):
    monkeypatch.setattr(
        "backend.core.connectors.oauth.platform_apps.platform_app_credentials", lambda _: None
    )


class TestRegistry:
    def test_google_drive_registered(self):
        assert "google_drive" in OAUTH_PROVIDERS
        assert get_provider("google_drive") is GOOGLE_DRIVE_OAUTH

    def test_onedrive_registered(self):
        assert "onedrive" in OAUTH_PROVIDERS
        assert get_provider("onedrive") is ONEDRIVE_OAUTH

    def test_gmail_registered(self):
        assert "gmail" in OAUTH_PROVIDERS
        assert get_provider("gmail") is GMAIL_OAUTH

    def test_notion_registered(self):
        assert "notion" in OAUTH_PROVIDERS
        assert get_provider("notion") is NOTION_OAUTH

    def test_unknown_provider_raises_keyerror(self):
        with pytest.raises(KeyError) as exc_info:
            get_provider("nonexistent_provider")
        assert "nonexistent_provider" in str(exc_info.value)

    def test_provider_key_matches_registry_key(self):
        """The spec's `key` field must match the dict key it's
        registered under — otherwise `connector_type` lookups would
        return specs with a mismatched key, breaking the generic
        router's URL → spec resolution."""
        for k, spec in OAUTH_PROVIDERS.items():
            assert spec.key == k


class TestResolveClientCredentials:
    def test_raises_when_both_missing(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "")
        monkeypatch.setattr(settings, "google_drive_client_secret", "")
        monkeypatch.setattr(settings, "oidc_provider_url", "")
        monkeypatch.setattr(settings, "oidc_client_id", "")
        monkeypatch.setattr(settings, "oidc_client_secret", "")
        with pytest.raises(OAuthConfigError) as exc_info:
            resolve_client_credentials(GOOGLE_DRIVE_OAUTH)
        # Error message should tell the operator which env vars to set.
        msg = str(exc_info.value)
        assert "LODGE_GOOGLE_DRIVE_CLIENT_ID" in msg
        assert "LODGE_GOOGLE_DRIVE_CLIENT_SECRET" in msg

    def test_raises_when_only_id_missing(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "")
        monkeypatch.setattr(settings, "google_drive_client_secret", "some-secret")
        monkeypatch.setattr(settings, "oidc_provider_url", "")
        monkeypatch.setattr(settings, "oidc_client_id", "")
        monkeypatch.setattr(settings, "oidc_client_secret", "")
        with pytest.raises(OAuthConfigError):
            resolve_client_credentials(GOOGLE_DRIVE_OAUTH)

    def test_raises_when_only_secret_missing(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "client.apps.example")
        monkeypatch.setattr(settings, "google_drive_client_secret", "")
        monkeypatch.setattr(settings, "oidc_provider_url", "")
        monkeypatch.setattr(settings, "oidc_client_id", "")
        monkeypatch.setattr(settings, "oidc_client_secret", "")
        with pytest.raises(OAuthConfigError):
            resolve_client_credentials(GOOGLE_DRIVE_OAUTH)

    def test_returns_both_when_configured(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "my-id")
        monkeypatch.setattr(settings, "google_drive_client_secret", "my-secret")
        client_id, client_secret = resolve_client_credentials(GOOGLE_DRIVE_OAUTH)
        assert client_id == "my-id"
        assert client_secret == "my-secret"

    def test_google_connectors_can_reuse_google_oidc_credentials(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "")
        monkeypatch.setattr(settings, "google_drive_client_secret", "")
        monkeypatch.setattr(settings, "oidc_provider_url", "https://accounts.google.com")
        monkeypatch.setattr(settings, "oidc_client_id", "oidc-google-id")
        monkeypatch.setattr(settings, "oidc_client_secret", "oidc-google-secret")

        client_id, client_secret = resolve_client_credentials(GMAIL_OAUTH)
        assert client_id == "oidc-google-id"
        assert client_secret == "oidc-google-secret"

    def test_google_fallback_requires_google_oidc_provider(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "")
        monkeypatch.setattr(settings, "google_drive_client_secret", "")
        monkeypatch.setattr(settings, "oidc_provider_url", "https://example.okta.com")
        monkeypatch.setattr(settings, "oidc_client_id", "oidc-id")
        monkeypatch.setattr(settings, "oidc_client_secret", "oidc-secret")

        with pytest.raises(OAuthConfigError):
            resolve_client_credentials(GMAIL_OAUTH)

    def test_resolves_notion_credentials(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "notion_client_id", "notion-id")
        monkeypatch.setattr(settings, "notion_client_secret", "notion-secret")
        client_id, client_secret = resolve_client_credentials(NOTION_OAUTH)
        assert client_id == "notion-id"
        assert client_secret == "notion-secret"

    def test_uses_credentials_help_override_when_provided(self, monkeypatch: pytest.MonkeyPatch):
        """Providers that share their OAuth client app with another
        connector (e.g. Gmail reusing Drive's client) override the
        default error tail so operators see the right env-var names
        instead of misleading per-connector ones."""
        from backend.config import settings
        from backend.core.connectors.oauth.providers import GMAIL_OAUTH

        monkeypatch.setattr(settings, "google_drive_client_id", "")
        monkeypatch.setattr(settings, "google_drive_client_secret", "")
        monkeypatch.setattr(settings, "oidc_provider_url", "")
        monkeypatch.setattr(settings, "oidc_client_id", "")
        monkeypatch.setattr(settings, "oidc_client_secret", "")
        with pytest.raises(OAuthConfigError) as exc_info:
            resolve_client_credentials(GMAIL_OAUTH)
        msg = str(exc_info.value)
        # Error names the actual env var that needs setting (the
        # shared Drive one), not a misleading LODGE_GMAIL_* name.
        assert "LODGE_GOOGLE_DRIVE_CLIENT_ID" in msg
        assert "LODGE_GOOGLE_DRIVE_CLIENT_SECRET" in msg
        assert "LODGE_GMAIL_CLIENT_ID" not in msg
        # Operator guidance includes the shared-client context.
        assert "Drive" in msg


class TestResolveEndpoints:
    def test_google_no_tenant_substitution(self):
        authorize, token = resolve_endpoints(GOOGLE_DRIVE_OAUTH)
        # Google endpoints are static — no placeholder substitution.
        assert authorize == "https://accounts.google.com/o/oauth2/v2/auth"
        assert token == "https://oauth2.googleapis.com/token"

    def test_onedrive_uses_default_tenant(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "microsoft_tenant_id", "common")
        authorize, token = resolve_endpoints(ONEDRIVE_OAUTH)
        assert "/common/" in authorize
        assert "/common/" in token
        assert "{tenant}" not in authorize
        assert "{tenant}" not in token

    def test_onedrive_single_tenant_override(self, monkeypatch: pytest.MonkeyPatch):
        from backend.config import settings

        monkeypatch.setattr(
            settings,
            "microsoft_tenant_id",
            "contoso.onmicrosoft.com",
        )
        authorize, token = resolve_endpoints(ONEDRIVE_OAUTH)
        assert "/contoso.onmicrosoft.com/" in authorize
        assert "/contoso.onmicrosoft.com/" in token

    def test_empty_tenant_setting_falls_back_to_default(self, monkeypatch: pytest.MonkeyPatch):
        """When the tenant setting is empty string, use tenant_default."""
        from backend.config import settings

        monkeypatch.setattr(settings, "microsoft_tenant_id", "")
        authorize, _ = resolve_endpoints(ONEDRIVE_OAUTH)
        assert "/common/" in authorize


class TestCredentialsFromTokenResponse:
    def test_google_drive_stores_refresh_token(self):
        credentials = credentials_from_token_response(
            GOOGLE_DRIVE_OAUTH,
            {"access_token": "short-lived", "refresh_token": "long-lived"},
        )
        assert credentials == {"refresh_token": "long-lived"}

    def test_notion_stores_access_token(self):
        credentials = credentials_from_token_response(
            NOTION_OAUTH,
            {"access_token": "workspace-token"},
        )
        assert credentials == {"access_token": "workspace-token"}

    def test_missing_required_token_field_raises(self):
        with pytest.raises(OAuthTokenResponseError):
            credentials_from_token_response(GOOGLE_DRIVE_OAUTH, {"access_token": "short-lived"})


class TestOAuthProviderSpecFrozen:
    def test_spec_is_frozen(self):
        """OAuthProviderSpec should be immutable so provider specs
        cannot be mutated at runtime (e.g. a malicious source trying
        to redirect the token URL somewhere else)."""
        with pytest.raises((AttributeError, Exception)):
            GOOGLE_DRIVE_OAUTH.token_url = "https://evil.example.com/token"  # type: ignore[misc]

    def test_scopes_tuple_cannot_be_mutated(self):
        """`scopes` is a tuple, not a list — .append() must raise so
        a buggy caller can't silently poison the process-wide spec."""
        assert isinstance(GOOGLE_DRIVE_OAUTH.scopes, tuple)
        with pytest.raises(AttributeError):
            GOOGLE_DRIVE_OAUTH.scopes.append("malicious_scope")  # type: ignore[attr-defined]

    def test_extra_authorize_params_cannot_be_mutated(self):
        """`extra_authorize_params` is a MappingProxyType — item
        assignment must raise so no caller can add a rogue parameter."""
        with pytest.raises(TypeError):
            GOOGLE_DRIVE_OAUTH.extra_authorize_params["redirect_uri"] = "https://evil.test"  # type: ignore[index]

    def test_can_instantiate_new_spec(self):
        """New specs can still be created — only existing ones are frozen."""
        custom = OAuthProviderSpec(
            key="test",
            display_name="Test",
            authorize_url="https://example.com/authorize",
            token_url="https://example.com/token",
            scopes=("read",),
            client_id_setting="test_client_id",
            client_secret_setting="test_client_secret",
        )
        assert custom.key == "test"
        assert custom.extra_authorize_params == {}
