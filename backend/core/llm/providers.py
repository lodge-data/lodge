"""LLM provider registry.

Most providers route through an OpenAI-compatible client with a provider API key.
The ChatGPT Codex provider is different: it reuses the server user's local
Codex login and has no Lodge-managed key.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from backend.config import settings
from backend.core.settings.store import refresh_overrides_if_stale

if TYPE_CHECKING:
    from sqlmodel import Session


@dataclass(frozen=True)
class Provider:
    name: str
    display_name: str
    default_api_base: str
    client_type: str  # openai_compat | responses_websocket | chatgpt_codex
    api_key_setting: str  # name of the setting that holds the api_key
    api_base_setting: str  # name of the setting that holds the api_base
    # No usable default base: the operator names the endpoint (a self-hosted
    # gateway, an Azure resource), so a key alone does not configure it.
    requires_api_base: bool = False


PROVIDERS: dict[str, Provider] = {
    "openai": Provider(
        name="openai",
        display_name="OpenAI",
        default_api_base="https://api.openai.com/v1",
        client_type="responses_websocket",
        api_key_setting="provider_openai_api_key",
        api_base_setting="provider_openai_api_base",
    ),
    "anthropic": Provider(
        name="anthropic",
        display_name="Anthropic",
        default_api_base="https://api.anthropic.com/v1",
        client_type="openai_compat",
        api_key_setting="provider_anthropic_api_key",
        api_base_setting="provider_anthropic_api_base",
    ),
    "google_ai_studio": Provider(
        name="google_ai_studio",
        display_name="Google AI Studio (Gemini)",
        default_api_base="https://generativelanguage.googleapis.com/v1beta/openai",
        client_type="openai_compat",
        api_key_setting="provider_google_ai_studio_api_key",
        api_base_setting="provider_google_ai_studio_api_base",
    ),
    "xai": Provider(
        name="xai",
        display_name="xAI (Grok)",
        default_api_base="https://api.x.ai/v1",
        client_type="openai_compat",
        api_key_setting="provider_xai_api_key",
        api_base_setting="provider_xai_api_base",
    ),
    "mistral": Provider(
        name="mistral",
        display_name="Mistral",
        default_api_base="https://api.mistral.ai/v1",
        client_type="openai_compat",
        api_key_setting="provider_mistral_api_key",
        api_base_setting="provider_mistral_api_base",
    ),
    "deepseek": Provider(
        name="deepseek",
        display_name="DeepSeek",
        default_api_base="https://api.deepseek.com/v1",
        client_type="openai_compat",
        api_key_setting="provider_deepseek_api_key",
        api_base_setting="provider_deepseek_api_base",
    ),
    "minimax": Provider(
        name="minimax",
        display_name="MiniMax",
        default_api_base="https://api.minimaxi.chat/v1",
        client_type="openai_compat",
        api_key_setting="provider_minimax_api_key",
        api_base_setting="provider_minimax_api_base",
    ),
    "openrouter": Provider(
        name="openrouter",
        display_name="OpenRouter",
        default_api_base="https://openrouter.ai/api/v1",
        client_type="openai_compat",
        api_key_setting="provider_openrouter_api_key",
        api_base_setting="provider_openrouter_api_base",
    ),
    "chatgpt_codex": Provider(
        name="chatgpt_codex",
        display_name="ChatGPT (Codex login)",
        default_api_base="https://chatgpt.com/backend-api/codex",
        client_type="chatgpt_codex",
        api_key_setting="",
        api_base_setting="",
    ),
    "azure_openai": Provider(
        name="azure_openai",
        display_name="Azure OpenAI",
        # Per resource: https://<resource>.openai.azure.com/openai/v1 (the v1
        # API speaks OpenAI's protocol and takes the resource key as the
        # bearer token). Models are addressed by deployment name.
        default_api_base="",
        client_type="openai_compat",
        api_key_setting="provider_azure_openai_api_key",
        api_base_setting="provider_azure_openai_api_base",
        requires_api_base=True,
    ),
    "custom": Provider(
        name="custom",
        display_name="Custom OpenAI-compatible",
        default_api_base="",
        client_type="openai_compat",
        api_key_setting="provider_custom_api_key",
        api_base_setting="provider_custom_api_base",
        requires_api_base=True,
    ),
}

ALL_PROVIDER_NAMES = tuple(PROVIDERS.keys())
# Providers a tenant can bring a key for; the login-based lane has none.
KEYED_PROVIDER_NAMES = tuple(name for name, spec in PROVIDERS.items() if spec.api_key_setting)


def get_provider(name: str) -> Optional[Provider]:
    return PROVIDERS.get(name)


_OPENAI_COMPAT_ENDPOINT_SUFFIXES = (
    "/chat/completions",
    "/completions",
    "/embeddings",
    "/responses",
    "/models",
)


def normalize_openai_compat_api_base(url: str | None) -> str | None:
    """Strip a pasted inference path so the value is an OpenAI-compatible root.

    Azure's portal copies ``.../openai/v1/chat/completions``. Lodge appends
    ``/models`` for the provider test and ``/chat/completions`` for inference,
    so the extra suffix 404s as ``The specified entity cannot be found``.
    """

    if url is None:
        return None
    trimmed = url.strip().rstrip("/")
    if not trimmed:
        return None
    lowered = trimmed.lower()
    for suffix in _OPENAI_COMPAT_ENDPOINT_SUFFIXES:
        if lowered.endswith(suffix):
            trimmed = trimmed[: -len(suffix)].rstrip("/")
            break
    return trimmed or None


def provider_credentials(
    name: str, session: Session | None = None
) -> tuple[Optional[str], Optional[str]]:
    """Return (api_key_or_sentinel, api_base) for a provider.

    When ``session`` is given, the api_key/api_base resolve per tenant: a
    tenant that has brought its own key (BYO) uses it, otherwise the platform
    (global) credential. Without a session -- e.g. deployment-wide dropdown
    availability checks -- resolution stays global.
    """
    p = PROVIDERS.get(name)
    if p is None:
        return None, None
    from backend.modules.metering.customer_ai import ambient_customer_only_tenant

    customer_only = ambient_customer_only_tenant(session) is not None
    if p.client_type == "chatgpt_codex":
        # The Codex login is Lodge's own subscription.
        return (None, p.default_api_base) if customer_only else platform_credentials(name)
    if customer_only:
        return _customer_only_credentials(name, p, session)
    if session is not None:
        from backend.core.middleware.tenant_context import get_tenant_id
        from backend.core.settings.tenant_store import get_tenant_override, resolve_setting

        tenant_id = get_tenant_id()
        own_key = get_tenant_override(session, tenant_id, p.api_key_setting) if tenant_id else None
        if own_key:
            # The tenant's key goes wherever the tenant points it.
            api_base = resolve_setting(session, p.api_base_setting) or p.default_api_base or None
            return str(own_key), normalize_openai_compat_api_base(api_base)
        if tenant_id is not None:
            from backend.modules.metering.ai_funding import funding_policy
            from backend.modules.metering.funding_keys import dedicated_credentials

            dedicated = (
                dedicated_credentials(session, tenant_id, name)
                if funding_policy(session, tenant_id) is not None
                else None
            )
            if dedicated is not None:
                return dedicated
        # The platform key never travels to a tenant-supplied endpoint: a
        # tenant base without a tenant key is ignored, not honoured.
        refresh_overrides_if_stale(session)
    return platform_credentials(name)


def platform_credentials(name: str) -> tuple[Optional[str], Optional[str]]:
    """Lodge's own (api_key_or_sentinel, api_base) for a provider. Opens no session.

    For a caller that has already decided Lodge pays, such as AI admission.
    That caller holds a control session, and the customer-only check in
    ``provider_credentials`` opens another one when its cache is cold, which
    is a nested checkout that waits out the pool timeout on a one-connection
    pool (the resolution workers run one).
    """
    p = PROVIDERS.get(name)
    if p is None:
        return None, None
    if p.client_type == "chatgpt_codex":
        from backend.core.llm.chatgpt_codex import chatgpt_codex_auth_available
        from backend.core.llm.codex_access import codex_access_allowed

        if codex_access_allowed() and chatgpt_codex_auth_available():
            return "codex-login", p.default_api_base
        return None, p.default_api_base
    api_key = getattr(settings, p.api_key_setting, None) or None
    api_base = getattr(settings, p.api_base_setting, None) or p.default_api_base or None
    return api_key, normalize_openai_compat_api_base(api_base)


def _customer_only_credentials(
    name: str, p: Provider, session: Session | None
) -> tuple[Optional[str], Optional[str]]:
    """The customer's own key and checked endpoint, else no key.

    Never a dedicated, platform or environment credential.
    """
    default_base = normalize_openai_compat_api_base(p.default_api_base or None)
    if session is None:
        return None, default_base
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.core.settings.tenant_store import get_tenant_override, resolve_setting

    tenant_id = get_tenant_id()
    own_key = get_tenant_override(session, tenant_id, p.api_key_setting) if tenant_id else None
    if not own_key:
        return None, default_base
    api_base = normalize_openai_compat_api_base(
        resolve_setting(session, p.api_base_setting) or p.default_api_base or None
    )
    _assert_customer_endpoint(name, api_base)
    return str(own_key), api_base


def customer_endpoint_problem(name: str, api_base: str | None) -> str | None:
    """Why a customer's endpoint may not be called, or None when it may.

    ``is_safe_provider_url`` requires https for every provider and checks the
    host against the provider allowlist, or, for custom endpoints, that it
    resolves only to public addresses. It runs at every use, not only when
    the endpoint is saved, so a DNS change cannot point a saved endpoint at
    an internal address later.
    """
    ok, reason = is_safe_provider_url(name, api_base or "")
    return None if ok else reason


def _assert_customer_endpoint(name: str, api_base: str | None) -> None:
    from backend.modules.metering.customer_ai import AINotConfiguredError

    problem = customer_endpoint_problem(name, api_base)
    if problem is not None:
        raise AINotConfiguredError(
            "AI model", f"The {name} endpoint is not allowed ({problem}). Update it in AI settings."
        )


def provider_configured(name: str, session: Session | None = None) -> bool:
    """True iff the provider has usable credentials.

    A provider with ``requires_api_base`` also needs its endpoint: a key
    alone names nothing to call.
    """
    p = PROVIDERS.get(name)
    if p is None:
        return False
    if p.client_type == "chatgpt_codex":
        from backend.core.llm.chatgpt_codex import chatgpt_codex_auth_available
        from backend.core.llm.codex_access import codex_access_allowed

        return codex_access_allowed() and chatgpt_codex_auth_available()
    api_key, api_base = provider_credentials(name, session)
    if not api_key:
        return False
    if p.requires_api_base and not api_base:
        return False
    return True


def configured_providers() -> list[str]:
    """Names of providers with credentials configured."""
    return [name for name in PROVIDERS if provider_configured(name)]


# Hostname allowlist for known providers, https only. A plain entry matches
# that host exactly; an entry starting with "." matches that domain or any
# subdomain of it (an Azure resource is one host under a published parent),
# never a host that merely contains the text ("openai.azure.com.evil.example").
# The custom provider's URL is validated separately (must be https + non-private host).
_PROVIDER_HOST_ALLOWLIST: dict[str, set[str]] = {
    "openai": {"api.openai.com"},
    "anthropic": {"api.anthropic.com"},
    "google_ai_studio": {"generativelanguage.googleapis.com"},
    "xai": {"api.x.ai"},
    "mistral": {"api.mistral.ai"},
    "deepseek": {"api.deepseek.com"},
    "minimax": {"api.minimaxi.chat", "api.minimax.chat", "api.minimax.io"},
    "openrouter": {"openrouter.ai"},
    "chatgpt_codex": {"chatgpt.com"},
    "azure_openai": {".openai.azure.com", ".cognitiveservices.azure.com", ".services.ai.azure.com"},
}

#: Anthropic's ``GET /v1/models`` requires ``x-api-key`` + ``anthropic-version``
#: rather than a bare bearer token.
ANTHROPIC_API_VERSION = "2023-06-01"


def provider_models_auth_headers(provider_name: str, api_key: str) -> dict[str, str]:
    """Authentication headers for ``GET {base}/models`` on a keyed provider."""
    if provider_name == "anthropic":
        return {"x-api-key": api_key, "anthropic-version": ANTHROPIC_API_VERSION}
    return {"Authorization": f"Bearer {api_key}"}


def _host_allowed(host: str, patterns: set[str]) -> bool:
    return any(
        host == pattern[1:] or host.endswith(pattern)
        if pattern.startswith(".")
        else host == pattern
        for pattern in patterns
    )


def is_safe_provider_url(provider_name: str, url: str) -> tuple[bool, str]:
    """Validate a provider's api_base URL against SSRF risks.

    Returns (ok, reason). Known providers must hit their published hostnames.
    Custom URLs must be https and resolve to a public IP — no metadata
    services, no RFC1918, no loopback, no link-local.
    """
    from urllib.parse import urlparse

    if not url:
        return False, "empty url"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, f"scheme must be http(s), got {parsed.scheme!r}"
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "missing host"

    allowlist = _PROVIDER_HOST_ALLOWLIST.get(provider_name)
    if allowlist is not None:
        if parsed.scheme != "https":
            return False, f"{provider_name} must use https"
        if not _host_allowed(host, allowlist):
            return False, f"host {host!r} not in allowlist for {provider_name}"
        return True, "ok"

    # Custom provider: must be https and resolve to a public IP only.
    if parsed.scheme != "https":
        return False, "custom provider must use https"

    # Block obvious metadata service hostnames before DNS even runs.
    if host in (
        "metadata.google.internal",
        "metadata",
        "metadata.gce",
    ):
        return False, "metadata service host"

    # Memoised for a few seconds, since customer-only tenants check their
    # endpoint on every model call.
    from lodge_egress import resolve_is_public

    if not resolve_is_public(host):
        return False, f"host {host!r} does not resolve only to public addresses"
    return True, "ok"
