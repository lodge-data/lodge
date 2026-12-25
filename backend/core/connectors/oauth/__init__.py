"""Generic OAuth2 handshake for connector authorization.

Provider-agnostic: each connector type that needs OAuth declares
`supports_oauth` plus an `oauth_provider_key` in its registered
`ConfigSpec`; the provider spec supplies endpoints, scopes, setting
keys, and token-storage shape. The `flow` module handles PKCE, state,
code exchange, and refresh uniformly.

Before this package, Google Drive had its own hand-written flow
using `google_auth_oauthlib.flow.Flow`. Adding a second OAuth
provider (OneDrive) would have meant a second parallel
implementation. Instead this package centralizes the dance so
every new OAuth-gated connector plugs in by declaring endpoints
rather than writing handshake logic.
"""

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
    OAUTH_PROVIDERS,
    ONEDRIVE_OAUTH,
    TENANT_CLIENT_CREDENTIAL_KEY,
    OAuthConfigError,
    OAuthProviderSpec,
    OAuthTokenResponseError,
    credentials_from_token_response,
    get_provider,
    resolve_client_credentials,
    resolve_endpoints,
)

__all__ = [
    "GOOGLE_DRIVE_OAUTH",
    "OAUTH_PROVIDERS",
    "ONEDRIVE_OAUTH",
    "TENANT_CLIENT_CREDENTIAL_KEY",
    "OAuthConfigError",
    "OAuthFlowError",
    "OAuthProviderSpec",
    "OAuthTokenResponseError",
    "build_authorize_url",
    "credentials_from_token_response",
    "exchange_code_for_credentials",
    "generate_pkce_pair",
    "generate_state",
    "get_provider",
    "refresh_access_token",
    "resolve_client_credentials",
    "resolve_endpoints",
]
