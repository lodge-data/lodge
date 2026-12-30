"""Provider-capability model sessions for the agent loop.

The loop owns one session per run.  A Responses-capable provider keeps a
persistent socket and sends only the new items after each tool round trip.
Chat-Completions-only providers retain the append-only message path so their
implicit prompt cache sees a stable prefix.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

from backend.core.agent.loop.responses_session import (
    ResponsesHostCompactionRequired,
    ResponsesWebSocketSession,
    ResponsesWebSocketUnavailable,
)
from backend.core.agent.loop.vision import chat_messages

CHAT_COMPLETIONS = "openai_compat"
RESPONSES_WEBSOCKET = "responses_websocket"
CHATGPT_CODEX = "chatgpt_codex"

logger = logging.getLogger(__name__)


class ModelSession(Protocol):
    @property
    def manages_context(self) -> bool: ...

    async def create_stream(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> AsyncIterator[Any]: ...

    async def close(self) -> None: ...

    async def reset_context(self) -> None: ...

    def checkpoint_state(self) -> dict[str, Any] | None: ...


class ChatCompletionsSession:
    """Full-history fallback for OpenAI-compatible chat endpoints."""

    manages_context = False

    def __init__(self, client: Callable[[], Any], model: str) -> None:
        self._client = client
        self._model = model

    async def create_stream(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> AsyncIterator[Any]:
        return await self._client().chat.completions.create(
            model=self._model,
            messages=chat_messages(messages),
            tools=tools or None,
            max_tokens=max_output_tokens,
            stream=True,
            stream_options={"include_usage": True},
        )

    async def close(self) -> None:
        return None

    async def reset_context(self) -> None:
        return None

    def checkpoint_state(self) -> dict[str, Any] | None:
        return None


class NativeResponsesSession:
    """Prefer a persistent Responses socket and safely degrade before output."""

    def __init__(
        self,
        native: ResponsesWebSocketSession,
        fallback: ChatCompletionsSession,
    ) -> None:
        self._native = native
        self._fallback = fallback
        self._using_fallback = False

    @property
    def manages_context(self) -> bool:
        return not self._using_fallback

    async def create_stream(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> AsyncIterator[Any]:
        if self._using_fallback:
            return await self._fallback.create_stream(
                messages=messages,
                tools=tools,
                max_output_tokens=max_output_tokens,
            )
        native_stream = await self._native.create_stream(
            messages=messages,
            tools=tools,
            max_output_tokens=max_output_tokens,
        )
        return self._stream_with_setup_fallback(
            native_stream=native_stream,
            messages=messages,
            tools=tools,
            max_output_tokens=max_output_tokens,
        )

    async def _stream_with_setup_fallback(
        self,
        *,
        native_stream: AsyncIterator[Any],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> AsyncIterator[Any]:
        try:
            async for chunk in native_stream:
                yield chunk
            return
        except ResponsesWebSocketUnavailable:
            self._using_fallback = True
            await self._native.close()
            logger.warning(
                "Responses WebSocket unavailable; using Chat Completions for this agent run"
            )
        fallback_stream = await self._fallback.create_stream(
            messages=messages,
            tools=tools,
            max_output_tokens=max_output_tokens,
        )
        async for chunk in fallback_stream:
            yield chunk

    async def close(self) -> None:
        await self._native.close()
        await self._fallback.close()

    async def reset_context(self) -> None:
        self._using_fallback = False
        await self._native.reset_context()

    def checkpoint_state(self) -> dict[str, Any] | None:
        if self._using_fallback:
            return None
        return self._native.checkpoint_state()


def create_model_session(
    *,
    client_type: str,
    client: Callable[[], Any],
    api_key: str,
    base_url: str | None,
    provider: str,
    model: str,
    instructions: str,
    prompt_cache_key: str,
    compact_threshold: int,
    supports_reasoning: bool,
    checkpoint_state: dict[str, Any] | None = None,
    funded: bool = True,
    supports_vision: bool = False,
    user_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> ModelSession:
    from backend.core.middleware.tenant_context import get_tenant_id

    if funded and get_tenant_id() is not None:
        from backend.core.agent.loop.funded_session import FundedModelSession
        from backend.core.llm.funded_client import FundedClient

        def original_client():
            sdk = client()
            return sdk.original if isinstance(sdk, FundedClient) else sdk

        options: dict[str, Any] = {
            "client_type": client_type,
            "client": original_client,
            "api_key": api_key,
            "base_url": base_url,
            "provider": provider,
            "model": model,
            "instructions": instructions,
            "prompt_cache_key": prompt_cache_key,
            "compact_threshold": compact_threshold,
            "supports_reasoning": supports_reasoning,
            "supports_vision": supports_vision,
            "user_id": user_id,
            "conversation_id": conversation_id,
            "checkpoint_state": checkpoint_state,
        }
        return FundedModelSession(create_model_session(**options, funded=False), options)
    if client_type in {RESPONSES_WEBSOCKET, CHATGPT_CODEX, "native"}:
        return NativeResponsesSession(
            ResponsesWebSocketSession(
                api_key=api_key,
                base_url=base_url,
                provider=provider,
                model=model,
                instructions=instructions,
                prompt_cache_key=prompt_cache_key,
                compact_threshold=compact_threshold,
                supports_reasoning=supports_reasoning,
                checkpoint_state=checkpoint_state,
            ),
            ChatCompletionsSession(client, model),
        )
    return ChatCompletionsSession(client, model)


__all__ = [
    "CHATGPT_CODEX",
    "CHAT_COMPLETIONS",
    "RESPONSES_WEBSOCKET",
    "ChatCompletionsSession",
    "ModelSession",
    "NativeResponsesSession",
    "ResponsesHostCompactionRequired",
    "create_model_session",
]
