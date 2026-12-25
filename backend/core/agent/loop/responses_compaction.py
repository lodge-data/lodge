"""Provider-native compaction helpers for persistent Responses sessions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from websockets.exceptions import ConnectionClosed

from backend.core.agent.loop.model_payload import approx_tokens_from_bytes
from backend.core.agent.loop.responses_socket import ResponsesStreamStalled, next_event
from backend.core.io.http_body import AsyncBoundedBodyTransport
from backend.core.llm.chatgpt_codex import chatgpt_codex_headers
from backend.core.llm.chatgpt_codex_protocol import default_reasoning_effort

_RETAINED_MESSAGE_TOKEN_BUDGET = 64_000
_RETAINED_ROLES = frozenset({"system", "developer", "user", "assistant"})
# A compaction answer is the retained messages plus one opaque snapshot. Even
# echoing a full 1M-token context (about 4 MB of text, more with JSON escaping
# and encrypted reasoning) stays far below 64 MiB, and the cap stops a
# compressed bomb from a provider endpoint decoding into gigabytes.
COMPACTION_RESPONSE_MAX_BYTES = 64 * 1024 * 1024


def websocket_url(base_url: str | None, provider: str) -> str:
    base = base_url or (
        "https://chatgpt.com/backend-api/codex"
        if provider == "chatgpt_codex"
        else "https://api.openai.com/v1"
    )
    parsed = urlparse(base.rstrip("/"))
    scheme = "wss" if parsed.scheme == "https" else "ws"
    path = parsed.path.rstrip("/") + "/responses"
    return urlunparse((scheme, parsed.netloc, path, "", "", ""))


def compact_url(base_url: str | None, provider: str) -> str:
    base = base_url or (
        "https://chatgpt.com/backend-api/codex"
        if provider == "chatgpt_codex"
        else "https://api.openai.com/v1"
    )
    return base.rstrip("/") + "/responses/compact"


def response_headers(*, api_key: str, provider: str, prompt_cache_key: str) -> dict[str, str]:
    if provider == "chatgpt_codex":
        return chatgpt_codex_headers(session_id=prompt_cache_key)
    return {"Authorization": f"Bearer {api_key}"}


class ResponsesCompactionError(RuntimeError):
    """A provider compaction request did not produce a valid snapshot."""


@dataclass(frozen=True)
class CompactionResult:
    output: list[dict[str, Any]]
    usage: dict[str, Any] | None = None


def request_signature(
    *,
    model: str,
    instructions: str,
    tools: list[dict[str, Any]],
    supports_reasoning: bool,
) -> str:
    """Fingerprint request-affecting configuration without persisting schemas."""

    encoded = json.dumps(
        [model, instructions, tools, supports_reasoning],
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def native_compaction_payload(
    *,
    model: str,
    instructions: str,
    input_items: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    prompt_cache_key: str,
    supports_reasoning: bool,
) -> dict[str, Any]:
    """Build the Codex v2 compaction request used on the active socket."""

    payload: dict[str, Any] = {
        "type": "response.create",
        "model": model,
        "store": False,
        "stream": True,
        "instructions": instructions,
        "input": [*input_items, {"type": "compaction_trigger"}],
        "tools": tools,
        "tool_choice": "auto" if tools else "none",
        "parallel_tool_calls": True,
        "include": ["reasoning.encrypted_content"],
        "prompt_cache_key": prompt_cache_key,
    }
    if supports_reasoning:
        payload["reasoning"] = {"effort": default_reasoning_effort(model)}
    return payload


async def compact_on_socket(socket: Any, payload: dict[str, Any]) -> CompactionResult:
    """Run a Codex v2 compaction turn and install its opaque output."""

    await socket.send(json.dumps(payload))
    compactions: dict[int, dict[str, Any]] = {}
    while True:
        try:
            event = await next_event(socket)
        except (ResponsesStreamStalled, ConnectionClosed) as exc:
            raise ResponsesCompactionError(
                "Responses socket stalled or closed during compaction"
            ) from exc
        event_type = event.get("type")
        if event_type == "error":
            detail = event.get("error")
            code = detail.get("code") if isinstance(detail, dict) else None
            raise ResponsesCompactionError(f"Responses compaction error: {code or 'unknown'}")
        if event_type in {"response.output_item.added", "response.output_item.done"}:
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "compaction":
                compactions[int(event.get("output_index") or 0)] = item
        if event_type not in {"response.completed", "response.done"}:
            continue
        response = event.get("response")
        if not isinstance(response, dict):
            raise ResponsesCompactionError("Responses compaction omitted its response")
        terminal = response.get("output")
        if isinstance(terminal, list):
            for index, item in enumerate(terminal):
                if isinstance(item, dict) and item.get("type") == "compaction":
                    compactions[index] = item
        if len(compactions) != 1:
            raise ResponsesCompactionError(
                "Responses compaction expected exactly one opaque compaction item"
            )
        return CompactionResult(
            output=[*_retained_messages(payload.get("input")), next(iter(compactions.values()))],
            usage=response.get("usage"),
        )


async def compact_over_http(
    *,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> CompactionResult:
    """Run the public Responses compact endpoint for compatible providers."""

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(600.0, connect=10.0),
        trust_env=False,
        transport=AsyncBoundedBodyTransport(
            COMPACTION_RESPONSE_MAX_BYTES, httpx.AsyncHTTPTransport(trust_env=False)
        ),
    ) as client:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        body = response.json()
    output = body.get("output") if isinstance(body, dict) else None
    if not isinstance(output, list):
        raise ResponsesCompactionError("Responses compaction omitted output")
    typed = [item for item in output if isinstance(item, dict)]
    if not typed or not any(
        item.get("type") in {"compaction", "compaction_summary"} for item in typed
    ):
        raise ResponsesCompactionError("Responses compaction omitted its snapshot")
    return CompactionResult(output=typed, usage=body.get("usage"))


async def compact_context(**kwargs: Any) -> CompactionResult:
    from backend.core.llm.funded_client import funded_continuation

    return await funded_continuation(
        lambda: _compact_context(**kwargs), purpose="native_compaction"
    )


async def _compact_context(
    *,
    provider: str,
    socket: Any,
    url: str,
    headers: dict[str, str],
    model: str,
    instructions: str,
    input_items: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    prompt_cache_key: str,
    supports_reasoning: bool,
) -> CompactionResult:
    """Dispatch to the compaction protocol supported by the provider."""

    if provider == "chatgpt_codex":
        return await compact_on_socket(
            socket,
            native_compaction_payload(
                model=model,
                instructions=instructions,
                input_items=input_items,
                tools=tools,
                prompt_cache_key=prompt_cache_key,
                supports_reasoning=supports_reasoning,
            ),
        )
    payload: dict[str, Any] = {
        "model": model,
        "input": input_items,
        "instructions": instructions,
        "tools": tools,
        "parallel_tool_calls": True,
        "prompt_cache_key": prompt_cache_key,
    }
    if supports_reasoning:
        payload["reasoning"] = {"effort": default_reasoning_effort(model)}
    try:
        return await compact_over_http(url=url, headers=headers, payload=payload)
    except httpx.HTTPError as exc:
        raise ResponsesCompactionError("Responses compaction request failed") from exc


def _retained_messages(raw_items: Any) -> list[dict[str, Any]]:
    """Mirror Codex's newest-first 64k retained-message window."""

    if not isinstance(raw_items, list):
        return []
    remaining = _RETAINED_MESSAGE_TOKEN_BUDGET
    retained: list[dict[str, Any]] = []
    for item in reversed(raw_items):
        if not isinstance(item, dict) or item.get("role") not in _RETAINED_ROLES:
            continue
        token_count = max(approx_tokens_from_bytes(len(json.dumps(item, default=str).encode())), 1)
        if token_count > remaining:
            continue
        retained.append(item)
        remaining -= token_count
    retained.reverse()
    return retained


__all__ = [
    "CompactionResult",
    "ResponsesCompactionError",
    "compact_url",
    "compact_context",
    "compact_on_socket",
    "compact_over_http",
    "native_compaction_payload",
    "request_signature",
    "response_headers",
    "websocket_url",
]
