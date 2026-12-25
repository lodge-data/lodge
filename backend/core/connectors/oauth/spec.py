"""Immutable OAuth provider and app registration contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping, Optional


@dataclass(frozen=True)
class OAuthAppRegistration:
    """One OAuth app registration a tenant can make with a provider.

    Connectors that share an app (Gmail and Google Drive both use one Google
    app) point at the same registration, so they share its tenant secrets
    ``<namespace>.client_id`` / ``<namespace>.client_secret`` and its setup
    steps. The setup walkthrough renders the steps as the provider checklist,
    so keep each one a plain-language instruction for the provider console.
    """

    namespace: str
    # Provider name as admins know it: "Google", "Microsoft", "Notion".
    app_name: str
    # Where the admin creates the app and finds the client ID and secret.
    console_url: str
    steps: tuple[str, ...]


@dataclass(frozen=True)
class OAuthProviderSpec:
    """Static description of an OAuth2 provider's endpoints and scopes.

    All collection fields use immutable types (`tuple`, `MappingProxyType`)
    because these specs are module-level singletons shared across every
    request — mutating `.scopes` or `.extra_authorize_params` on a live
    spec would silently corrupt all future OAuth flows in the same
    process. `frozen=True` on the dataclass prevents field reassignment
    but not container mutation, so the types themselves do the work.
    """

    # Identity — referenced by ConfigSpec.oauth_provider_key for sources
    # that go through this OAuth flow.
    key: str

    # Human-readable name used as the default ConnectorConfig.display_name
    # when a new connector is created via this flow.
    display_name: str

    # OAuth2 endpoints. Multi-tenant providers may include a {tenant}
    # placeholder that `resolve_endpoints` substitutes from settings.
    authorize_url: str
    token_url: str

    # Space-separated at request time. Tuple (not list) so a caller
    # cannot `.append()` to the process-wide spec.
    scopes: tuple[str, ...]

    # Settings field names (not values) that hold the client credentials.
    # The flow module reads them from `backend.config.settings` at
    # request time, not at import time, so settings can be updated
    # without restarting the app.
    client_id_setting: str
    client_secret_setting: str

    # Optional fallback settings used when the provider-specific OAuth
    # app fields are both blank. Google connectors intentionally support
    # reusing the Google Workspace OIDC client for connector OAuth, which
    # keeps self-hosted setup to one Google client when the same app has
    # the connector callback URLs and scopes registered.
    fallback_client_id_setting: Optional[str] = None
    fallback_client_secret_setting: Optional[str] = None
    fallback_oidc_provider_url: Optional[str] = None

    # Provider-specific parameters to append to the authorize URL.
    # Google wants `access_type=offline` + `prompt=consent` to force a
    # refresh token on every consent. Microsoft wants `response_mode=
    # query` to receive the code via query string instead of form post.
    # MappingProxyType wraps a read-only view over the underlying dict.
    extra_authorize_params: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    # Optional settings key for a tenant override. Only used when the
    # authorize_url / token_url contain a {tenant} placeholder.
    # Defaults resolve to "common" for Microsoft multi-tenant.
    tenant_setting: Optional[str] = None
    tenant_default: str = "common"

    # Custom error-message tail used when client credentials are
    # missing. Defaults to "Set LODGE_<id_var> and LODGE_<secret_var>"
    # which is correct for providers whose env-var names match the
    # connector type. Override when a provider shares its OAuth
    # client app with another connector (e.g. Gmail reuses the
    # Google-Cloud client configured for Drive) so the error message
    # points operators at the right env vars.
    client_credentials_help: Optional[str] = None

    # How to persist the token response into ConnectorConfig.credentials.
    # Google/Microsoft providers issue long-lived refresh tokens, while
    # providers such as Notion issue a workspace-scoped bearer access
    # token with no refresh token. Keep this explicit per provider so
    # the generic callback can stay registry-driven.
    token_response_credential_key: str = "refresh_token"
    stored_credential_key: str = "refresh_token"

    # The tenant OAuth app registration this provider signs in through, and
    # the provider APIs this connector needs enabled on it.
    app: Optional[OAuthAppRegistration] = None
    required_apis: tuple[str, ...] = ()
    token_auth_basic: bool = False
    supports_pkce: bool = True
    persist_rotating_tokens: bool = False
    # Dropbox Sign wants the authorize request's ``state`` repeated in the
    # code exchange.
    token_request_includes_state: bool = False
    # Where refresh-token grants go when not the token URL (Dropbox Sign
    # refreshes at ``/oauth/token?refresh``).
    refresh_url: Optional[str] = None
    # How to tell the provider which account a reconnect expects, so its
    # account chooser preselects it: the authorize parameter that carries the
    # stored login, and the ``prompt`` that makes the chooser appear even when
    # the browser is signed in to one account only. None where the provider
    # has no such parameter.
    login_hint_param: Optional[str] = None
    choose_account_prompt: Optional[str] = None

    @property
    def tenant_secret_namespace(self) -> Optional[str]:
        return self.app.namespace if self.app else None
