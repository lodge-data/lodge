"""Runtime LLM client factory."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx

# OpenAI's current chat models (reasoning and GPT-5 families) reject
# ``max_tokens`` with a 400 and require ``max_completion_tokens``. Azure OpenAI
# speaks the same protocol. Other OpenAI-compatible providers keep ``max_tokens``.
_OPENAI_PROTOCOL_PROVIDERS = frozenset({"openai", "azure_openai"})
# OpenAI reasoning models accept only the default sampling values and reject
# any other ``temperature`` / ``top_p`` with a 400.
_REASONING_UNSUPPORTED_PARAMS = ("temperature", "top_p")


def _adapt_request(kwargs: dict[str, Any], *, drop_sampling: bool) -> dict[str, Any]:
    """Return kwargs OpenAI accepts.

    ``max_tokens`` is renamed (never both, a caller's ``max_completion_tokens``
    wins) and, for reasoning models, sampling parameters are removed.
    """
    adapted = dict(kwargs)
    if "max_tokens" in adapted:
        limit = adapted.pop("max_tokens")
        adapted.setdefault("max_completion_tokens", limit)
    if drop_sampling:
        for name in _REASONING_UNSUPPORTED_PARAMS:
            adapted.pop(name, None)
    return adapted


class _OpenAICompatCompletions:
    def __init__(self, completions: Any, *, drop_sampling: bool) -> None:
        self._completions = completions
        self._drop_sampling = drop_sampling

    def create(self, **kwargs: Any) -> Any:
        return self._completions.create(**_adapt_request(kwargs, drop_sampling=self._drop_sampling))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._completions, name)


class _AsyncOpenAICompatCompletions(_OpenAICompatCompletions):
    async def create(self, **kwargs: Any) -> Any:  # type: ignore[override]
        return await self._completions.create(
            **_adapt_request(kwargs, drop_sampling=self._drop_sampling)
        )


class _OpenAICompatClient:
    """SDK client proxy that sends only request parameters OpenAI accepts."""

    def __init__(self, client: Any, completions: Any) -> None:
        self._client = client
        self.chat = SimpleNamespace(completions=completions)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


def _with_openai_request_compat(client: Any, agent: Any, *, is_async: bool) -> Any:
    if getattr(agent, "provider", None) not in _OPENAI_PROTOCOL_PROVIDERS:
        return client
    wrapper = _AsyncOpenAICompatCompletions if is_async else _OpenAICompatCompletions
    drop_sampling = bool(getattr(agent, "supports_reasoning", False))
    return _OpenAICompatClient(
        client, wrapper(client.chat.completions, drop_sampling=drop_sampling)
    )


def make_async_chat_client(
    agent: Any, *, funded: bool = True, timeout: float | httpx.Timeout | None = None
) -> Any:
    client: Any
    if getattr(agent, "provider", None) == "chatgpt_codex":
        from backend.core.llm.chatgpt_codex import make_chatgpt_codex_async_client

        client = make_chatgpt_codex_async_client()
    else:
        from backend.core.llm.customer_endpoint_client import async_openai

        client = _with_openai_request_compat(
            async_openai(api_key=agent.api_key, base_url=agent.base_url, timeout=timeout),
            agent,
            is_async=True,
        )
    if not funded:
        return client
    from backend.core.llm.funded_client import FundedAsyncCompletions, FundedClient

    return FundedClient(client, FundedAsyncCompletions(agent, client, timeout=timeout))


def make_sync_chat_client(agent: Any, *, timeout: float | None = None, funded: bool = True) -> Any:
    client: Any
    if getattr(agent, "provider", None) == "chatgpt_codex":
        from backend.core.llm.chatgpt_codex import make_chatgpt_codex_sync_client

        client = make_chatgpt_codex_sync_client(timeout=timeout)
    else:
        from backend.core.llm.customer_endpoint_client import sync_openai

        client = _with_openai_request_compat(
            sync_openai(api_key=agent.api_key, base_url=agent.base_url, timeout=timeout),
            agent,
            is_async=False,
        )
    if not funded:
        return client
    from backend.core.llm.funded_client import FundedClient, FundedSyncCompletions

    return FundedClient(client, FundedSyncCompletions(agent, client, timeout))
