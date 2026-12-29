"""Fetch each provider's official model list with Lodge's platform credentials.

Every request goes through ``lodge_egress.fetch``: the provider host
allowlist (``is_safe_provider_url``) authorizes every hop, the connected
peer must be a public address, the body is capped, and the whole fetch has
a deadline. Credentials stay with the origin they were meant for.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Optional
from urllib.parse import urlencode, urlsplit

from lodge_egress import fetch

from backend.core.llm.provider_listing_parse import (
    ListedModel,
    parse_anthropic_models_page,
    parse_azure_deployments,
    parse_chatgpt_codex,
    parse_google_models_page,
    parse_openai_compatible,
    parse_openrouter,
)
from backend.core.llm.providers import (
    PROVIDERS,
    is_safe_provider_url,
    platform_credentials,
    provider_models_auth_headers,
)

#: Bounds one network wait and one whole provider fetch, so a provider that
#: stalls cannot hold the sync past a minute.
_TIMEOUT_SECONDS = 15.0
_DEADLINE_SECONDS = 60.0
#: OpenRouter's full list is about 1 MB; this leaves room without letting a
#: misbehaving upstream fill memory.
_MAX_LIST_BYTES = 16 * 1024 * 1024
#: Gemini and Anthropic page their lists; this caps a provider that never stops paging.
_GOOGLE_MAX_PAGES = 20
_ANTHROPIC_MAX_PAGES = 20
#: The Codex backend withholds models whose ``minimal_client_version`` is
#: above the version a client reports. Lodge calls the Responses protocol
#: directly rather than through the CLI, so it asks as a client newer than
#: any CLI release to see every model the account may call.
_CODEX_MODELS_CLIENT_VERSION = "1.0.0"
#: The data-plane deployment list keyed by the resource key. Newer API
#: versions moved deployment listing to Azure Resource Manager, which needs
#: an Azure AD identity Lodge's provider settings do not hold.
_AZURE_DEPLOYMENTS_API_VERSION = "2022-12-01"

#: (url, headers, provider) -> decoded JSON. Injected by tests.
JsonFetcher = Callable[[str, dict[str, str], str], Any]


class ProviderListingError(RuntimeError):
    """The provider's model list could not be read."""

    def __init__(self, message: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def provider_listable(provider: str) -> bool:
    """True when Lodge can read this provider's official model list.

    OpenRouter publishes its full catalog publicly at ``GET /api/v1/models``
    with prices, context windows, and capabilities, so it is always listable
    even when only customer-owned keys call it.
    """
    spec = PROVIDERS.get(provider)
    if spec is None:
        return False
    if provider == "openrouter":
        return True
    if provider == "chatgpt_codex":
        # The sync runs as the system principal, which the Codex inference
        # gate refuses; listing reads the deployment's login directly.
        from backend.core.llm.chatgpt_codex import (
            ChatGPTCodexAuthError,
            chatgpt_codex_model_list_headers,
        )

        try:
            chatgpt_codex_model_list_headers()
        except ChatGPTCodexAuthError:
            return False
        return True
    api_key, api_base = platform_credentials(provider)
    if not api_key:
        return False
    return bool(api_base) or not spec.requires_api_base


def egress_get_json(url: str, headers: dict[str, str], provider: str) -> Any:
    """GET ``url`` through the egress guard, authorized by the provider allowlist."""

    def authorize(candidate: str) -> bool:
        return is_safe_provider_url(provider, candidate)[0]

    result = fetch(
        url,
        authorizer=authorize,
        headers={"accept": "application/json", **headers},
        timeout_seconds=_TIMEOUT_SECONDS,
        deadline_seconds=_DEADLINE_SECONDS,
        max_bytes=_MAX_LIST_BYTES,
    )
    if result.status != 200:
        raise ProviderListingError(
            f"model list returned HTTP {result.status}", status_code=result.status
        )
    if result.truncated:
        raise ProviderListingError(f"model list exceeded {_MAX_LIST_BYTES} bytes")
    try:
        return json.loads(result.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProviderListingError("model list was not valid JSON") from exc


def _origin(api_base: str) -> str:
    parts = urlsplit(api_base)
    return f"{parts.scheme}://{parts.netloc}"


def _list_google(api_key: str, api_base: str, get_json: JsonFetcher) -> list[ListedModel]:
    models: list[ListedModel] = []
    page_token: Optional[str] = None
    for _ in range(_GOOGLE_MAX_PAGES):
        query = {"pageSize": "1000", **({"pageToken": page_token} if page_token else {})}
        url = f"{_origin(api_base)}/v1beta/models?{urlencode(query)}"
        page, page_token = parse_google_models_page(
            get_json(url, {"x-goog-api-key": api_key}, "google_ai_studio")
        )
        models.extend(page)
        if page_token is None:
            return models
    raise ProviderListingError(f"model list did not end within {_GOOGLE_MAX_PAGES} pages")


def _list_anthropic(api_key: str, api_base: str, get_json: JsonFetcher) -> list[ListedModel]:
    models: list[ListedModel] = []
    after_id: Optional[str] = None
    headers = provider_models_auth_headers("anthropic", api_key)
    for _ in range(_ANTHROPIC_MAX_PAGES):
        query = {"limit": "1000", **({"after_id": after_id} if after_id else {})}
        url = f"{api_base}/models?{urlencode(query)}"
        page, after_id = parse_anthropic_models_page(get_json(url, headers, "anthropic"))
        models.extend(page)
        if after_id is None:
            return models
    raise ProviderListingError(f"model list did not end within {_ANTHROPIC_MAX_PAGES} pages")


def _list_azure(api_key: str, api_base: str, get_json: JsonFetcher) -> list[ListedModel]:
    query = urlencode({"api-version": _AZURE_DEPLOYMENTS_API_VERSION})
    deployments_url = f"{_origin(api_base)}/openai/deployments?{query}"
    return parse_azure_deployments(get_json(deployments_url, {"api-key": api_key}, "azure_openai"))


def _list_codex(get_json: JsonFetcher) -> list[ListedModel]:
    from backend.core.llm.chatgpt_codex import chatgpt_codex_model_list_headers

    base = PROVIDERS["chatgpt_codex"].default_api_base
    query = urlencode({"client_version": _CODEX_MODELS_CLIENT_VERSION})
    return parse_chatgpt_codex(
        get_json(f"{base}/models?{query}", chatgpt_codex_model_list_headers(), "chatgpt_codex")
    )


def list_provider_models(
    provider: str, *, get_json: JsonFetcher = egress_get_json
) -> list[ListedModel]:
    """Every model ``provider`` lists for Lodge's platform credentials.

    Raises ``ProviderListingError`` when the provider is not configured or
    its list cannot be read; the caller records that and moves on.
    """
    if not provider_listable(provider):
        raise ProviderListingError("Lodge has no platform credentials for this provider")
    if provider == "chatgpt_codex":
        return _list_codex(get_json)
    api_key, api_base = platform_credentials(provider)
    base = (api_base or PROVIDERS[provider].default_api_base).rstrip("/")
    if provider == "openrouter":
        headers = {"authorization": f"Bearer {api_key}"} if api_key else {}
        return parse_openrouter(get_json(f"{base}/models", headers, provider))
    key = str(api_key)
    if provider == "google_ai_studio":
        return _list_google(key, base, get_json)
    if provider == "anthropic":
        return _list_anthropic(key, base, get_json)
    if provider == "azure_openai":
        return _list_azure(key, base, get_json)
    payload = get_json(f"{base}/models", {"authorization": f"Bearer {key}"}, provider)
    return parse_openai_compatible(payload)


__all__ = [
    "JsonFetcher",
    "ProviderListingError",
    "egress_get_json",
    "list_provider_models",
    "provider_listable",
]
