"""Declarative OAuth provider specs.

An `OAuthProviderSpec` captures everything the generic handshake in
`flow.py` needs to run an OAuth2 Authorization Code + PKCE flow
against a specific provider: authorize URL, token URL, scopes,
extra authorize-time parameters, and pointers to the settings keys
where the client credentials live. Multi-tenant providers (e.g.
Microsoft Graph) use a `{tenant}` placeholder in their URLs that
the flow module resolves from a separate settings key.

Adding a new OAuth-gated connector is a matter of declaring one
`OAuthProviderSpec` here, adding it to `OAUTH_PROVIDERS`, and pointing
the connector source's `ConfigSpec.oauth_provider_key` at it. The
generic router resolves the URL's connector type through
`SourceRegistry` first; provider keys no longer have to equal connector
types.
"""

from __future__ import annotations

import uuid
from types import MappingProxyType
from typing import Literal, Mapping

from backend.core.connectors.oauth.catalog_apps import (
    AIRTABLE_OAUTH,
    ASANA_OAUTH,
    DOCUSIGN_OAUTH,
    DROPBOX_SIGN_OAUTH,
    GITHUB_OAUTH,
    HUBSPOT_OAUTH,
    JIRA_OAUTH,
    SALESLOFT_OAUTH,
    SLACK_OAUTH,
)
from backend.core.connectors.oauth.google import (
    GMAIL_OAUTH,
    GOOGLE_CALENDAR_OAUTH,
    GOOGLE_DIRECTORY_OAUTH,
    GOOGLE_DRIVE_OAUTH,
)
from backend.core.connectors.oauth.spec import OAuthAppRegistration, OAuthProviderSpec


class OAuthConfigError(RuntimeError):
    """Raised when required client credentials are missing from settings."""


class OAuthTokenResponseError(RuntimeError):
    """Raised when a provider's token response lacks the credential we need."""


MICROSOFT_OAUTH_APP = OAuthAppRegistration(
    namespace="oauth.microsoft",
    app_name="Microsoft",
    console_url=(
        "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"
    ),
    steps=(
        "In the Microsoft Entra admin center, open App registrations and choose New registration.",
        "For supported account types, choose a multitenant option: Lodge signs in through "
        "Microsoft's common endpoint, which single-tenant apps do not accept.",
        "Add a Web platform redirect URI for every URI listed below, exactly as shown.",
        "Under API permissions, add the Microsoft Graph delegated permissions listed below "
        "as scopes.",
        "Under Certificates & secrets, create a client secret and copy its Value "
        "(not the Secret ID).",
        "Copy the Application (client) ID from the Overview page.",
    ),
)

NOTION_OAUTH_APP = OAuthAppRegistration(
    namespace="oauth.notion",
    app_name="Notion",
    console_url="https://www.notion.so/profile/integrations",
    steps=(
        "On Notion's integrations page, create a new integration and make it Public.",
        "Under Capabilities, allow Read content. Enable Insert content for page creation.",
        "Add every redirect URI listed below under OAuth redirect URIs, exactly as shown.",
        "Copy the OAuth client ID and client secret, then save them in Lodge.",
    ),
)


ONEDRIVE_OAUTH = OAuthProviderSpec(
    key="onedrive",
    app=MICROSOFT_OAUTH_APP,
    display_name="OneDrive",
    # Microsoft endpoints are tenant-scoped. "common" supports both
    # personal and work/school accounts; single-tenant deployments
    # can override via LODGE_MICROSOFT_TENANT_ID.
    authorize_url="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
    token_url="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
    # `offline_access` is what gets us a refresh_token back from MS.
    # `Files.Read` covers reading the user's OneDrive. `User.Read` is
    # included so downstream calls to /me work for display-name lookup.
    scopes=("offline_access", "Files.Read", "User.Read", "Files.ReadWrite"),
    client_id_setting="microsoft_client_id",
    client_secret_setting="microsoft_client_secret",
    extra_authorize_params=MappingProxyType({"response_mode": "query"}),
    tenant_setting="microsoft_tenant_id",
    tenant_default="common",
    login_hint_param="login_hint",
    choose_account_prompt="select_account",
)


NOTION_OAUTH = OAuthProviderSpec(
    key="notion",
    app=NOTION_OAUTH_APP,
    display_name="Notion",
    authorize_url="https://api.notion.com/v1/oauth/authorize",
    token_url="https://api.notion.com/v1/oauth/token",
    # Notion's OAuth grants a workspace-scoped access token covering
    # everything the integration is allowed to read; there are no
    # finer-grained scope strings to request beyond the OAuth
    # response_type. The empty tuple is a deliberate signal to
    # flow.py: skip the `scope` query param entirely.
    scopes=(),
    client_id_setting="notion_client_id",
    client_secret_setting="notion_client_secret",
    # ``owner=user`` requests a user-context token (the integration
    # acts as the consenting user, reading the pages they can see).
    # The alternative ``owner=workspace`` returns a bot token that
    # only sees pages explicitly shared with the integration — too
    # narrow for a research-pull connector.
    extra_authorize_params=MappingProxyType({"owner": "user"}),
    token_response_credential_key="access_token",
    stored_credential_key="access_token",
)


QUICKBOOKS_OAUTH = OAuthProviderSpec(
    key="quickbooks",
    display_name="QuickBooks Online",
    authorize_url="https://appcenter.intuit.com/connect/oauth2",
    token_url="https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer",
    scopes=("com.intuit.quickbooks.accounting",),
    client_id_setting="quickbooks_client_id",
    client_secret_setting="quickbooks_client_secret",
    token_auth_basic=True,
    supports_pkce=False,
    app=OAuthAppRegistration(
        namespace="oauth.quickbooks",
        app_name="Intuit QuickBooks",
        console_url="https://developer.intuit.com/workspaces",
        steps=(
            (
                "In Intuit Developer, open your workspace, select its apps, then open your app. "
                "If you have not created one, create an app with QuickBooks Online Accounting "
                "access."
            ),
            (
                "Inside the app, open Settings > Redirect URIs and choose Production (or "
                "Development if connecting an Intuit Developer Sandbox company). In the older "
                "portal layout, open Production or Development > Keys & OAuth and find Redirect "
                "URIs. This is an app setting, not a signup question."
            ),
            (
                "Add the redirect URI shown below exactly as written and save it in Intuit. Do "
                "not enter it as a homepage URL or webhook URL."
            ),
            (
                "Open Keys & credentials (Keys & OAuth in the older layout) and choose the "
                "matching Production or Development/Sandbox credentials. Development keys "
                "connect only Sandbox companies; Production keys connect live companies."
            ),
            (
                "Choose Production or Sandbox below to match those keys, enter the Client ID "
                "and Client secret, then save in Lodge. Return to account sign-in to choose your "
                "QuickBooks company and approve access."
            ),
        ),
    ),
)


OAUTH_PROVIDERS: dict[str, OAuthProviderSpec] = {
    AIRTABLE_OAUTH.key: AIRTABLE_OAUTH,
    GITHUB_OAUTH.key: GITHUB_OAUTH,
    GOOGLE_DRIVE_OAUTH.key: GOOGLE_DRIVE_OAUTH,
    GOOGLE_DIRECTORY_OAUTH.key: GOOGLE_DIRECTORY_OAUTH,
    ONEDRIVE_OAUTH.key: ONEDRIVE_OAUTH,
    NOTION_OAUTH.key: NOTION_OAUTH,
    GMAIL_OAUTH.key: GMAIL_OAUTH,
    QUICKBOOKS_OAUTH.key: QUICKBOOKS_OAUTH,
    HUBSPOT_OAUTH.key: HUBSPOT_OAUTH,
    SALESLOFT_OAUTH.key: SALESLOFT_OAUTH,
    GOOGLE_CALENDAR_OAUTH.key: GOOGLE_CALENDAR_OAUTH,
    DOCUSIGN_OAUTH.key: DOCUSIGN_OAUTH,
    SLACK_OAUTH.key: SLACK_OAUTH,
    ASANA_OAUTH.key: ASANA_OAUTH,
    JIRA_OAUTH.key: JIRA_OAUTH,
    DROPBOX_SIGN_OAUTH.key: DROPBOX_SIGN_OAUTH,
}


def get_provider(key: str) -> OAuthProviderSpec:
    """Look up a provider spec by its OAuth provider key."""
    try:
        return OAUTH_PROVIDERS[key]
    except KeyError as exc:
        known = sorted(OAUTH_PROVIDERS.keys())
        raise KeyError(f"No OAuth provider registered for {key!r}. Known: {known}") from exc


def credentials_from_token_response(
    spec: OAuthProviderSpec,
    token_response: Mapping[str, object],
) -> dict[str, str]:
    """Project a provider token response into stored connector credentials."""
    raw_value = token_response.get(spec.token_response_credential_key)
    value = raw_value if isinstance(raw_value, str) else ""
    if not value:
        raise OAuthTokenResponseError(
            f"{spec.display_name} did not return {spec.token_response_credential_key!r}. "
            "Check that the OAuth app and requested scopes are configured for connector access."
        )
    return {spec.stored_credential_key: value}


#: The scopes the provider actually granted at sign-in, stored beside the token
#: so a step can tell, before calling the provider, that a connection made
#: before a scope was added must sign in again.
GRANTED_SCOPES_CREDENTIAL_KEY = "granted_scopes"

#: Set on credentials a provider sign-in produced, for connectors that also
#: accept a pasted key (``ConfigSpec.api_key_alternative``), so every check can
#: tell the two apart.
PROVIDER_SIGN_IN_CREDENTIAL_KEY = "__lodge_provider_sign_in"


def is_provider_sign_in_credentials(credentials: Mapping[str, object] | None) -> bool:
    """Whether stored credentials came from OAuth sign-in rather than a pasted key."""
    return bool(
        credentials
        and (
            credentials.get(PROVIDER_SIGN_IN_CREDENTIAL_KEY) is True
            or bool(credentials.get("refresh_token"))
        )
    )


def granted_scopes(token_response: Mapping[str, object]) -> list[str]:
    """Read RFC 6749's ``scope`` string or HubSpot v3's ``scopes`` array."""
    raw = token_response.get("scope")
    if isinstance(raw, str):
        return raw.split()
    listed = token_response.get("scopes")
    if isinstance(listed, list):
        return [scope for scope in listed if isinstance(scope, str) and scope]
    return []


#: Stored beside a connector's token when a tenant's own client issued it.
#: Refresh tokens are bound to the client that issued them, so a refresh must
#: use that same client even if the deployment has one configured too.
TENANT_CLIENT_CREDENTIAL_KEY = "oauth_client_tenant_id"


def tenant_client_credentials(
    spec: OAuthProviderSpec, tenant_id: uuid.UUID | str | None
) -> tuple[str, str] | None:
    """The tenant's own (client_id, client_secret) for this provider, if set.

    Raises `OAuthConfigError` when only one half is stored: silently using
    the deployment client instead would send the tenant's users through an
    app registration the tenant never approved.
    """
    if tenant_id is None or not spec.tenant_secret_namespace:
        return None
    from backend.core.db.session import get_session
    from backend.modules.tenants.secrets import get_secret

    tenant_uuid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
    namespace = spec.tenant_secret_namespace
    with get_session() as session:
        client_id = get_secret(session, tenant_id=tenant_uuid, key=f"{namespace}.client_id")
        client_secret = get_secret(session, tenant_id=tenant_uuid, key=f"{namespace}.client_secret")
    if client_id and client_secret:
        return client_id, client_secret
    if client_id or client_secret:
        raise OAuthConfigError(
            f"{spec.display_name} OAuth is half configured for this tenant. Store both "
            f"{namespace}.client_id and {namespace}.client_secret in the tenant's secrets."
        )
    return None


OAuthClientStatus = Literal[
    "ready_tenant_client",
    "ready_deployment_client",
    "needs_client",
    "half_configured",
]


def client_credentials_status(
    spec: OAuthProviderSpec, tenant_id: uuid.UUID | str | None
) -> OAuthClientStatus:
    """Which client sign-in would use for this tenant, by the same rules."""
    try:
        if tenant_client_credentials(spec, tenant_id) is not None:
            return "ready_tenant_client"
    except OAuthConfigError:
        return "half_configured"
    try:
        resolve_client_credentials(spec)
    except OAuthConfigError:
        return "needs_client"
    return "ready_deployment_client"


def resolve_client_credentials(
    spec: OAuthProviderSpec, *, tenant_id: uuid.UUID | str | None = None
) -> tuple[str, str]:
    """Return (client_id, client_secret) for this provider.

    The tenant's own client wins when ``tenant_id`` is given and the tenant
    stored one; otherwise the deployment client from settings. Raises
    `OAuthConfigError` when neither is configured so the caller can surface a
    503 with a useful message instead of a cryptic token-exchange failure.
    """
    tenant_client = tenant_client_credentials(spec, tenant_id)
    if tenant_client is not None:
        return tenant_client

    from backend.core.connectors.oauth.platform_apps import platform_app_credentials

    platform_client = platform_app_credentials(spec.tenant_secret_namespace)
    if platform_client is not None:
        return platform_client["client_id"], platform_client["client_secret"]

    from backend.config import settings

    client_id = getattr(settings, spec.client_id_setting, "") or ""
    client_secret = getattr(settings, spec.client_secret_setting, "") or ""
    if client_id and client_secret:
        return client_id, client_secret

    if not client_id and not client_secret:
        fallback = _resolve_fallback_client_credentials(spec)
        if fallback is not None:
            return fallback

    if not client_id or not client_secret:
        if spec.client_credentials_help is not None:
            tail = spec.client_credentials_help
        else:
            env_id = f"LODGE_{spec.client_id_setting.upper()}"
            env_secret = f"LODGE_{spec.client_secret_setting.upper()}"
            tail = f"Set {env_id} and {env_secret} in the environment."
        if spec.tenant_secret_namespace:
            tail += (
                f" A tenant can instead use its own client by storing "
                f"{spec.tenant_secret_namespace}.client_id and "
                f"{spec.tenant_secret_namespace}.client_secret in its secrets."
            )
        raise OAuthConfigError(f"{spec.display_name} OAuth not configured. {tail}")
    return client_id, client_secret


def _resolve_fallback_client_credentials(spec: OAuthProviderSpec) -> tuple[str, str] | None:
    if not (spec.fallback_client_id_setting and spec.fallback_client_secret_setting):
        return None

    from backend.config import settings

    if spec.fallback_oidc_provider_url:
        configured_issuer = (settings.oidc_provider_url or "").rstrip("/")
        required_issuer = spec.fallback_oidc_provider_url.rstrip("/")
        if configured_issuer != required_issuer:
            return None

    client_id = getattr(settings, spec.fallback_client_id_setting, "") or ""
    client_secret = getattr(settings, spec.fallback_client_secret_setting, "") or ""
    if client_id and client_secret:
        return client_id, client_secret
    return None


def resolve_endpoints(spec: OAuthProviderSpec) -> tuple[str, str]:
    """Substitute `{tenant}` placeholders in authorize/token URLs.

    For providers without a tenant_setting, returns the URLs unchanged.
    """
    if not spec.tenant_setting:
        return spec.authorize_url, spec.token_url

    from backend.config import settings

    tenant = getattr(settings, spec.tenant_setting, "") or spec.tenant_default
    # Only call .format when the placeholder exists — providers may
    # declare a tenant_setting without using it in both URLs.
    authorize = (
        spec.authorize_url.format(tenant=tenant)
        if "{tenant}" in spec.authorize_url
        else spec.authorize_url
    )
    token = spec.token_url.format(tenant=tenant) if "{tenant}" in spec.token_url else spec.token_url
    return authorize, token
