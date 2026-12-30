"""Persistent Responses WebSocket session for agent tool loops."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from backend.core.agent.compact import estimate_tokens
from backend.core.agent.loop.interrupted import ResponsesInterrupted, is_provider_fault
from backend.core.agent.loop.responses_checkpoint import (
    build_checkpoint_state,
    has_prefix,
    is_compaction_item,
    latest_compaction_suffix,
    restore_checkpoint_state,
    restored_delta,
)
from backend.core.agent.loop.responses_compaction import (
    ResponsesCompactionError,
    compact_context,
    compact_url,
    request_signature,
    response_headers,
    websocket_url,
)
from backend.core.agent.loop.responses_items import (
    build_create_payload,
    flat_input,
    merge_streamed_items,
    pair_tool_outputs,
    recoverable_socket_error,
    response_input_tokens,
    safe_error_detail,
    visible_response_items,
)
from backend.core.agent.loop.responses_socket import (
    ResponsesStreamStalled,
    connection_expired,
    next_event,
)
from backend.core.agent.loop.vision import newest_output_images
from backend.core.llm.chatgpt_codex import ChatGPTCodexAuthError
from backend.core.llm.chatgpt_codex_protocol import (
    responses_tools,
    stream_event_to_chunk,
)
from backend.core.llm.responses_event_trace import ResponsesEventTrace

logger = logging.getLogger(__name__)
_flat_input = flat_input
_safe_error_detail = safe_error_detail
_recoverable_socket_error = recoverable_socket_error
_MAX_WEBSOCKET_MESSAGE_BYTES = 16 * 1024 * 1024
_AUTH_REJECTED_STATUSES = frozenset({401, 403})
# The ChatGPT Codex transport can reject chains before the registry's public API
# model window. This ceiling also leaves room for Lodge's 32k output allowance.
_CHATGPT_CODEX_COMPACT_THRESHOLD_CAP = 200_000


# A model that resumes from a provider's opaque summary sees no tool calls in its
# context and tends to conclude it has no tools, ending the turn half done.
_AFTER_COMPACTION_NOTE = (
    "The earlier steps of this chat were just summarized to make room. Nothing else changed: "
    "every tool you had is still available and works the same way, and files, branches, tables "
    "and running work are exactly as you left them. If the latest request is not finished, "
    "carry on with it now, and re-read anything you need that the summary leaves out."
)


def _after_compaction_item() -> dict[str, Any]:
    return {
        "type": "message",
        "role": "developer",
        "content": [{"type": "input_text", "text": _AFTER_COMPACTION_NOTE}],
    }


# Token limits refill by the minute, so these waits (about two and a half
# minutes together) outlast one window.
_RATE_LIMIT_WAITS_S = (5.0, 15.0, 30.0, 45.0, 60.0)
_RATE_LIMIT_CODES = frozenset({"rate_limit_exceeded", "too_many_requests"})


class ResponsesRateLimited(RuntimeError):
    """The provider refused a request for now; the same request can succeed later."""


class ResponsesWebSocketUnavailable(RuntimeError):
    """The socket could not be established before a response began."""


class ResponsesHostCompactionRequired(RuntimeError):
    """Provider compaction failed before output; the host must compact and reseed."""


class ResponsesWebSocketSession:
    """One append-only, structured model context per agent run."""

    manages_context = True

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None,
        provider: str,
        model: str,
        instructions: str,
        prompt_cache_key: str,
        compact_threshold: int,
        supports_reasoning: bool,
        checkpoint_state: dict[str, Any] | None = None,
    ) -> None:
        self._url = websocket_url(base_url, provider)
        self._compact_url = compact_url(base_url, provider)
        self._api_key = api_key
        self._provider = provider
        self._model = model
        self._instructions = instructions
        self._prompt_cache_key = prompt_cache_key
        self._compact_threshold = (
            min(compact_threshold, _CHATGPT_CODEX_COMPACT_THRESHOLD_CAP)
            if provider == "chatgpt_codex"
            else compact_threshold
        )
        self._supports_reasoning = supports_reasoning
        self._socket: ClientConnection | None = None
        self._socket_opened_at: float | None = None
        self._previous_response_id: str | None = None
        self._last_flat_input: list[dict[str, Any]] | None = None
        self._last_visible_output: list[dict[str, Any]] = []
        # The input of a response that broke off is asked again as it was.
        self._unanswered = False
        self._canonical_items: list[dict[str, Any]] = []
        self._canonical_is_standalone_compaction = False
        self._last_standalone_compactions: list[dict[str, Any]] = []
        self._compaction_due = False
        self._active_context_tokens: int | None = None
        self._request_signature: str | None = None
        self._last_tool_payload: list[dict[str, Any]] = []
        self._restored_consumed_flat_count: int | None = None
        self._restored_prefix_digest: str | None = None
        self._restored_normalized_prefix_digest: str | None = None
        self._restore_checkpoint_state(checkpoint_state)

    @property
    def effective_compact_threshold(self) -> int:
        return self._compact_threshold

    async def _connect(self) -> ClientConnection:
        if self._socket is not None:
            return self._socket
        headers = response_headers(
            api_key=self._api_key,
            provider=self._provider,
            prompt_cache_key=self._prompt_cache_key,
        )
        try:
            self._socket = await connect(
                self._url,
                additional_headers=headers,
                open_timeout=10,
                close_timeout=5,
                max_size=_MAX_WEBSOCKET_MESSAGE_BYTES,
            )
        except InvalidStatus as exc:
            # A rejected Codex login is an operator action, not a transport
            # fault: retrying the socket or falling back to HTTP only repeats
            # the rejection. Raise the same error the HTTP path raises so the
            # operator sees "run codex login" instead of a bare handshake error.
            status = exc.response.status_code
            if self._provider == "chatgpt_codex" and status in _AUTH_REJECTED_STATUSES:
                raise ChatGPTCodexAuthError(
                    f"ChatGPT Codex token was rejected (HTTP {status}). Run `codex login` again."
                ) from exc
            raise
        self._socket_opened_at = time.monotonic()
        return self._socket

    async def _retire_expired_socket(self) -> bool:
        """Close a connection near the provider's age cap before reusing it.

        A chained ``previous_response_id`` lives on its connection, so the
        caller replays the canonical context after this returns True.
        """

        if self._socket is None or not connection_expired(self._socket_opened_at):
            return False
        await self.close()
        self._previous_response_id = None
        return True

    def _replay_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        replay = dict(payload)
        replay.pop("previous_response_id", None)
        replay["input"] = pair_tool_outputs(self._replayable_context())
        return replay

    def _request_input(
        self,
        messages: list[dict[str, Any]],
        signature: str,
    ) -> tuple[list[dict[str, Any]], str | None]:
        current = flat_input(messages)
        if self._restored_consumed_flat_count is not None:
            delta = restored_delta(
                current,
                consumed_count=self._restored_consumed_flat_count,
                prefix_digest=self._restored_prefix_digest or "",
                normalized_prefix_digest=self._restored_normalized_prefix_digest or "",
            )
            self._restored_consumed_flat_count = None
            self._restored_prefix_digest = None
            self._restored_normalized_prefix_digest = None
            if delta is not None:
                can_continue = (
                    self._previous_response_id is not None and self._request_signature == signature
                )
                if self._canonical_items:
                    self._canonical_items.extend(delta)
                else:
                    # Rebuild a chain-only checkpoint's retry context from the
                    # durable transcript already supplied by the host.
                    self._canonical_items = list(current)
                self._last_flat_input = list(current)
                self._last_visible_output = []
                self._request_signature = signature
                return (
                    delta if can_continue else self._replayable_context(),
                    self._previous_response_id if can_continue else None,
                )
            # The durable chat transcript changed since this state was saved.
            # Discard the stale provider snapshot and replay complete history.
            self._previous_response_id = None
            self._canonical_items = []
            self._canonical_is_standalone_compaction = False
        if (
            self._unanswered
            and self._last_flat_input == current
            and self._request_signature == signature
        ):
            return self._replayable_context(), None
        expected = (self._last_flat_input or []) + self._last_visible_output
        extends_prior_turn = self._last_flat_input is not None and has_prefix(current, expected)
        if extends_prior_turn:
            delta = current[len(expected) :]
            self._canonical_items.extend(delta)
        else:
            delta = current
            self._canonical_items = list(current)
            self._canonical_is_standalone_compaction = False
        can_continue = (
            self._previous_response_id is not None
            and self._request_signature == signature
            and extends_prior_turn
        )
        if can_continue:
            request_input = delta
            previous_response_id = self._previous_response_id
        else:
            request_input = self._replayable_context()
            previous_response_id = None
        self._last_flat_input = list(current)
        self._request_signature = signature
        return request_input, previous_response_id

    def _replayable_context(self) -> list[dict[str, Any]]:
        if self._canonical_is_standalone_compaction:
            return newest_output_images(self._canonical_items)
        return newest_output_images(latest_compaction_suffix(self._canonical_items))

    def _payload(
        self,
        *,
        request_input: list[dict[str, Any]],
        previous_response_id: str | None,
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> dict[str, Any]:
        return build_create_payload(
            model=self._model,
            provider=self._provider,
            instructions=self._instructions,
            prompt_cache_key=self._prompt_cache_key,
            compact_threshold=self._compact_threshold,
            supports_reasoning=self._supports_reasoning,
            request_input=request_input,
            previous_response_id=previous_response_id,
            tools=tools,
            max_output_tokens=max_output_tokens,
        )

    async def create_stream(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> AsyncIterator[Any]:
        self._last_standalone_compactions = []
        tool_payload = responses_tools(tools)
        signature = request_signature(
            model=self._model,
            instructions=self._instructions,
            tools=tool_payload,
            supports_reasoning=self._supports_reasoning,
        )
        self._last_tool_payload = tool_payload
        request_input, previous_response_id = self._request_input(messages, signature)
        replay_tokens = estimate_tokens(self._replayable_context())
        # Count what this request adds, so the host compacts before the provider
        # does it mid-response, where no note can follow the summary.
        added_tokens = estimate_tokens(request_input) if previous_response_id else 0
        if (
            self._compaction_due
            or (self._active_context_tokens or 0) + added_tokens >= self._compact_threshold
            or replay_tokens >= self._compact_threshold
        ):
            self._compaction_due = False
            if await self._compact_canonical_context():
                request_input = self._replayable_context()
                previous_response_id = None
        payload = self._payload(
            request_input=request_input,
            previous_response_id=previous_response_id,
            tools=tools,
            max_output_tokens=max_output_tokens,
        )
        self._unanswered = True
        return self._stream(payload)

    async def _stream(self, payload: dict[str, Any]) -> AsyncIterator[Any]:
        """Stream one response, waiting out a rate limit that came before any output.

        A long run would otherwise end, with its work half done, because one
        request landed in a busy minute.
        """
        for wait in (*_RATE_LIMIT_WAITS_S, None):
            yielded_output = False
            try:
                async for chunk in self._stream_once(payload):
                    yielded_output = True
                    yield chunk
                return
            except ResponsesRateLimited:
                if yielded_output or wait is None:
                    raise
                logger.info("Model rate limit reached; trying again in %.0f s", wait)
                await asyncio.sleep(wait)

    async def _stream_once(self, payload: dict[str, Any]) -> AsyncIterator[Any]:
        for attempt in range(2):
            # Retry only before handing any text or tool-call output to the caller.
            yielded_output = False
            event_trace = ResponsesEventTrace()
            last_event_type: str | None = None
            try:
                if await self._retire_expired_socket() or attempt:
                    payload = self._replay_payload(payload)
                socket = await self._connect()
                await socket.send(json.dumps(payload))
                while True:
                    event = await next_event(socket)
                    event_trace.observe(event)
                    event_type = event.get("type")
                    last_event_type = str(event_type or "")
                    if event_type == "error":
                        detail = event.get("error") or event
                        recoverable_error = _recoverable_socket_error(detail)
                        if recoverable_error is not None and not yielded_output and attempt == 0:
                            logger.info(
                                "Reconnecting Responses socket after %s",
                                recoverable_error,
                            )
                            await self.close()
                            self._previous_response_id = None
                            break
                        message = f"Responses WebSocket error: {safe_error_detail(detail)}"
                        if isinstance(detail, dict) and (
                            {detail.get("code"), detail.get("type")} & _RATE_LIMIT_CODES
                        ):
                            raise ResponsesRateLimited(message)
                        if is_provider_fault(detail):
                            await self.close()
                            self._previous_response_id = None
                            raise ResponsesInterrupted(message)
                        raise RuntimeError(message)
                    chunk = stream_event_to_chunk(event, self._model)
                    if chunk is not None:
                        yielded_output = True
                        yield chunk
                    if event_type in {"response.completed", "response.done"}:
                        response = event.get("response")
                        if not isinstance(response, dict):
                            raise RuntimeError("Responses completion omitted the response object")
                        response_id = str(response.get("id") or "")
                        output = response.get("output")
                        if not response_id or not isinstance(output, list):
                            raise RuntimeError(
                                "Responses completion omitted its id or output items"
                            )
                        typed_output = merge_streamed_items(
                            [item for item in output if isinstance(item, dict)], event_trace
                        )
                        self._unanswered = False
                        self._previous_response_id = response_id
                        self._active_context_tokens = response_input_tokens(response)
                        self._last_visible_output = visible_response_items(typed_output)
                        self._canonical_items.extend(typed_output)
                        if any(is_compaction_item(item) for item in typed_output):
                            self._canonical_items = latest_compaction_suffix(self._canonical_items)
                            self._canonical_is_standalone_compaction = False
                        elif self._should_compact(response):
                            # Compact only after the host appends tool outputs on
                            # the next call. Compacting a bare function_call can
                            # orphan its subsequent function_call_output.
                            self._compaction_due = True
                        return
            except ResponsesStreamStalled as exc:
                await self.close()
                self._previous_response_id = None
                logger.warning(
                    "Responses stream stalled (attempt %d, last event %s, output yielded %s)",
                    attempt + 1,
                    last_event_type or "none",
                    yielded_output,
                )
                if yielded_output:
                    raise ResponsesStreamStalled(
                        "The model stopped sending output in the middle of a response"
                    ) from exc
                if attempt:
                    raise ResponsesWebSocketUnavailable(
                        "Responses WebSocket stalled twice before any output"
                    ) from exc
            except (ConnectionClosed, OSError, TimeoutError, WebSocketException) as exc:
                await self.close()
                self._previous_response_id = None
                if yielded_output:
                    raise ResponsesInterrupted(
                        "Responses WebSocket disconnected mid-response"
                    ) from exc
                if attempt:
                    raise ResponsesWebSocketUnavailable(
                        "Responses WebSocket could not be established"
                    ) from exc
                logger.warning("Responses WebSocket connect failed; retrying once: %s", exc)

    def _should_compact(self, response: dict[str, Any]) -> bool:
        input_tokens = response_input_tokens(response)
        return input_tokens is not None and input_tokens >= self._compact_threshold

    async def _compact_canonical_context(self) -> bool:
        headers = response_headers(
            api_key=self._api_key,
            provider=self._provider,
            prompt_cache_key=self._prompt_cache_key,
        )
        headers["accept"] = "application/json"
        headers["content-type"] = "application/json"
        # Compaction replaces the chain anyway, so a retired socket costs nothing.
        await self._retire_expired_socket()
        try:
            result = await compact_context(
                provider=self._provider,
                socket=await self._connect(),
                url=self._compact_url,
                headers=headers,
                model=self._model,
                instructions=self._instructions,
                input_items=newest_output_images(self._canonical_items),
                tools=self._last_tool_payload,
                prompt_cache_key=self._prompt_cache_key,
                supports_reasoning=self._supports_reasoning,
            )
        except ResponsesCompactionError as exc:
            logger.warning(
                "Standalone Responses compaction failed; requesting host fallback: %s",
                type(exc).__name__,
            )
            raise ResponsesHostCompactionRequired(
                "Provider-native context compaction failed; host compaction is required"
            ) from exc
        note = _after_compaction_item()
        # A later compaction can hand an earlier note back among its messages.
        self._canonical_items = [item for item in result.output if item != note] + [note]
        self._canonical_is_standalone_compaction = True
        self._last_standalone_compactions = [
            item for item in result.output if is_compaction_item(item)
        ]
        self._previous_response_id = None
        self._active_context_tokens = estimate_tokens(self._canonical_items)
        return True

    def completed_standalone_compactions(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(item) for item in self._last_standalone_compactions)

    def checkpoint_state(self) -> dict[str, Any] | None:
        """Return a native continuation snapshot for a successor process.

        Full pre-compaction context remains canonical in ``full_messages``.
        Before compaction, persist only the provider response id and transcript
        digest. After compaction, also persist the opaque compacted context.
        Neither path duplicates the complete transcript in message metadata.
        """

        replayable = self._replayable_context()
        consumed_items = (self._last_flat_input or []) + self._last_visible_output
        return build_checkpoint_state(
            provider=self._provider,
            model=self._model,
            canonical_items=replayable,
            canonical_is_standalone_compaction=self._canonical_is_standalone_compaction,
            previous_response_id=self._previous_response_id,
            request_signature=self._request_signature,
            consumed_items=consumed_items,
            active_context_tokens=self._active_context_tokens,
        )

    def _restore_checkpoint_state(self, state: dict[str, Any] | None) -> None:
        restored = restore_checkpoint_state(
            state,
            provider=self._provider,
            model=self._model,
        )
        if restored is None:
            return
        self._canonical_items = restored["canonical_items"]
        self._canonical_is_standalone_compaction = restored["canonical_is_standalone_compaction"]
        self._previous_response_id = restored["previous_response_id"]
        self._request_signature = restored["request_signature"]
        self._restored_consumed_flat_count = restored["consumed_flat_count"]
        self._restored_prefix_digest = restored["consumed_prefix_digest"]
        self._restored_normalized_prefix_digest = restored["consumed_normalized_prefix_digest"]
        self._active_context_tokens = restored["active_context_tokens"]

    async def close(self) -> None:
        socket, self._socket = self._socket, None
        self._socket_opened_at = None
        if socket is not None:
            await socket.close()

    async def reset_context(self) -> None:
        """Discard provider chain state before reseeding host-compacted history."""

        await self.close()
        self._previous_response_id = None
        self._last_flat_input = None
        self._last_visible_output = []
        self._canonical_items = []
        self._canonical_is_standalone_compaction = False
        self._last_standalone_compactions = []
        self._compaction_due = False
        self._active_context_tokens = None
        self._request_signature = None
        self._last_tool_payload = []
        self._restored_consumed_flat_count = None
        self._restored_prefix_digest = None
        self._restored_normalized_prefix_digest = None


__all__ = [
    "ResponsesHostCompactionRequired",
    "ResponsesWebSocketSession",
    "ResponsesWebSocketUnavailable",
]
