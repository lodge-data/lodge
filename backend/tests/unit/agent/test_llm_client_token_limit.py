"""The shared chat client sends the token limit parameter each provider accepts."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from backend.core.llm.client import make_async_chat_client, make_sync_chat_client

pytestmark = pytest.mark.unit


class _SdkCompletions:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> str:
        self.calls.append(kwargs)
        return "ok"


class _AsyncSdkCompletions(_SdkCompletions):
    async def create(self, **kwargs: Any) -> str:  # type: ignore[override]
        self.calls.append(kwargs)
        return "ok"


def _agent(provider: str, supports_reasoning: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        provider=provider,
        model="gpt-5.1",
        api_key="k",
        base_url=None,
        supports_reasoning=supports_reasoning,
    )


def _install_sdk(monkeypatch: pytest.MonkeyPatch, completions: _SdkCompletions) -> None:
    def sdk_client(**_: Any) -> SimpleNamespace:
        return SimpleNamespace(chat=SimpleNamespace(completions=completions))

    monkeypatch.setattr("openai.OpenAI", sdk_client)
    monkeypatch.setattr("openai.AsyncOpenAI", sdk_client)


def _sync_request(
    monkeypatch: pytest.MonkeyPatch, provider: str, reasoning: bool = False, **extra: Any
) -> dict[str, Any]:
    completions = _SdkCompletions()
    _install_sdk(monkeypatch, completions)
    client = make_sync_chat_client(_agent(provider, reasoning), funded=False)
    assert client.chat.completions.create(model="m", messages=[], **extra) == "ok"
    return completions.calls[0]


@pytest.mark.parametrize("provider", ["openai", "azure_openai"])
def test_openai_providers_translate_max_tokens(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _sync_request(monkeypatch, provider, max_tokens=700, temperature=0.2)
    assert request["max_completion_tokens"] == 700
    assert "max_tokens" not in request
    assert request["temperature"] == 0.2


@pytest.mark.parametrize("provider", ["openai", "azure_openai"])
def test_explicit_max_completion_tokens_is_kept(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _sync_request(monkeypatch, provider, max_completion_tokens=900)
    assert request["max_completion_tokens"] == 900
    assert "max_tokens" not in request


def test_caller_max_completion_tokens_wins_over_max_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _sync_request(monkeypatch, "openai", max_tokens=700, max_completion_tokens=900)
    assert request["max_completion_tokens"] == 900
    assert "max_tokens" not in request


def test_openai_without_limit_sends_neither(monkeypatch: pytest.MonkeyPatch) -> None:
    request = _sync_request(monkeypatch, "openai")
    assert "max_tokens" not in request and "max_completion_tokens" not in request


@pytest.mark.parametrize("provider", ["openrouter", "minimax", "google_ai_studio", "custom"])
def test_other_providers_keep_max_tokens(provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _sync_request(monkeypatch, provider, max_tokens=700)
    assert request["max_tokens"] == 700
    assert "max_completion_tokens" not in request


def test_async_openai_client_translates_max_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    completions = _AsyncSdkCompletions()
    _install_sdk(monkeypatch, completions)
    client = make_async_chat_client(_agent("openai"), funded=False)
    result = asyncio.run(client.chat.completions.create(model="m", messages=[], max_tokens=64))
    assert result == "ok"
    assert completions.calls[0]["max_completion_tokens"] == 64
    assert "max_tokens" not in completions.calls[0]


@pytest.mark.parametrize("provider", ["openai", "azure_openai"])
def test_reasoning_agent_drops_sampling_and_translates_limit(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _sync_request(
        monkeypatch, provider, reasoning=True, max_tokens=700, temperature=0.2, top_p=0.9
    )
    assert request["max_completion_tokens"] == 700
    assert "max_tokens" not in request
    assert "temperature" not in request and "top_p" not in request


def test_non_reasoning_openai_agent_keeps_sampling(monkeypatch: pytest.MonkeyPatch) -> None:
    request = _sync_request(monkeypatch, "openai", max_tokens=700, temperature=0.2, top_p=0.9)
    assert request["max_completion_tokens"] == 700
    assert request["temperature"] == 0.2 and request["top_p"] == 0.9


@pytest.mark.parametrize("provider", ["openrouter", "minimax", "google_ai_studio", "custom"])
def test_other_providers_keep_sampling_and_max_tokens_even_if_reasoning(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _sync_request(
        monkeypatch, provider, reasoning=True, max_tokens=700, temperature=0.2, top_p=0.9
    )
    assert request["max_tokens"] == 700
    assert request["temperature"] == 0.2 and request["top_p"] == 0.9
    assert "max_completion_tokens" not in request


def test_async_reasoning_agent_drops_temperature(monkeypatch: pytest.MonkeyPatch) -> None:
    completions = _AsyncSdkCompletions()
    _install_sdk(monkeypatch, completions)
    client = make_async_chat_client(_agent("openai", True), funded=False)
    asyncio.run(client.chat.completions.create(model="m", messages=[], temperature=0.2))
    assert "temperature" not in completions.calls[0]
