"""ChatGPT-backed Codex transport for Lodge model calls.

This mirrors OpenProof's local workflow: reuse an existing Codex CLI
ChatGPT login from ``~/.codex/auth.json`` and call the ChatGPT Codex
Responses endpoint. The adapter intentionally exposes the tiny subset of
the OpenAI chat-completions client shape Lodge currently uses, so existing
ontology/chat/transform code can route through the active model provider
without special-case prompt logic.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator

import httpx

from backend.core.llm.chatgpt_codex_protocol import (
    build_payload,
    events_to_result,
    parse_sse_events,
    stream_event_to_chunk,
)
from backend.core.llm.codex_access import codex_access_allowed, require_codex_access
from backend.core.ops._text_redact import redact_text

CHATGPT_CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex"
CHATGPT_CODEX_ORIGINATOR = "codex_cli_rs"
DEFAULT_CHATGPT_CODEX_TIMEOUT_SECONDS = 600.0
DEFAULT_CHATGPT_CODEX_CONNECT_TIMEOUT_SECONDS = 10.0
CHATGPT_CODEX_MAX_ATTEMPTS = 6
# Base 0.5s summed to only 31.5s across the ladder - still inside a quota
# window. 2.0s reaches ~126s total, so a provider that sends no Retry-After
# is still outlasted, with fewer requests than a shorter-but-longer ladder.
CHATGPT_CODEX_RETRY_BASE_SECONDS = 2.0
# A quota window is minutes, not seconds. A ceiling of a few seconds would
# clamp the provider's own Retry-After, so every attempt would fire back inside
# the window the provider had told us to sit out, the budget would be spent in
# seconds, and the caller would fail.
CHATGPT_CODEX_RETRY_MAX_SECONDS = 120.0
# Honor a longer Retry-After than our own backoff ceiling, up to a sanity cap:
# retrying earlier than the provider asked is guaranteed to fail. Beyond the
# cap we stop retrying rather than park a worker indefinitely.
CHATGPT_CODEX_MAX_RETRY_AFTER_SECONDS = 300.0
# Retry-After is provider-controlled input. Capping a single wait is not enough:
# repeated near-cap values would park a worker (and its shared extraction slot)
# for ~25 minutes. Bound the cumulative wait so a misbehaving or compromised
# provider cannot starve unrelated work, while still outlasting a real window.
CHATGPT_CODEX_TOTAL_RETRY_BUDGET_SECONDS = 420.0
_RETRYABLE_STATUS_CODES = frozenset({408, 409, 425, 429})

logger = logging.getLogger(__name__)


class ChatGPTCodexAuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class ChatGPTCodexAuth:
    access_token: str
    refresh_token: str
    account_id: str | None
    email: str | None = None
    plan: str | None = None
    access_exp: int | None = None


def codex_auth_path() -> Path:
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "auth.json"


def chatgpt_codex_auth_available() -> bool:
    if not codex_access_allowed():
        return False
    try:
        load_chatgpt_codex_auth()
        return True
    except ChatGPTCodexAuthError:
        return False


def load_chatgpt_codex_auth() -> ChatGPTCodexAuth:
    require_codex_access()
    return _read_chatgpt_codex_auth()


def chatgpt_codex_model_list_headers() -> dict[str, str]:
    """Headers for reading the Codex model list in the platform catalog sync.

    ``require_codex_access`` keeps Lodge's ChatGPT subscription for system
    administrators' inference. The catalog sync runs as the system principal
    and only lists models: the request spends nothing, goes only to the Codex
    host through the egress allowlist, and returns no credential. Never use
    these headers for inference.
    """
    auth = _read_chatgpt_codex_auth()
    headers = {
        "authorization": f"Bearer {auth.access_token}",
        "originator": CHATGPT_CODEX_ORIGINATOR,
    }
    if auth.account_id:
        headers["chatgpt-account-id"] = auth.account_id
    return headers


def _read_chatgpt_codex_auth() -> ChatGPTCodexAuth:
    path = codex_auth_path()
    if not path.exists():
        raise ChatGPTCodexAuthError(f"Codex auth file not found at {path}")
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ChatGPTCodexAuthError(f"Could not read Codex auth file at {path}") from exc

    if payload.get("auth_mode") != "chatgpt":
        raise ChatGPTCodexAuthError("Codex auth is not using ChatGPT login")
    tokens = payload.get("tokens")
    if not isinstance(tokens, dict):
        raise ChatGPTCodexAuthError("Codex auth file has no token payload")
    access_token = _nonempty_str(tokens.get("access_token"))
    refresh_token = _nonempty_str(tokens.get("refresh_token"))
    if access_token is None or refresh_token is None:
        raise ChatGPTCodexAuthError("Codex auth file is missing ChatGPT access tokens")

    id_payload = _jwt_payload(_nonempty_str(tokens.get("id_token")) or "")
    auth_claims = id_payload.get("https://api.openai.com/auth")
    if not isinstance(auth_claims, dict):
        auth_claims = {}
    profile_claims = id_payload.get("https://api.openai.com/profile")
    if not isinstance(profile_claims, dict):
        profile_claims = {}
    account_id = _nonempty_str(tokens.get("account_id")) or _nonempty_str(
        auth_claims.get("chatgpt_account_id")
    )
    return ChatGPTCodexAuth(
        access_token=access_token,
        refresh_token=refresh_token,
        account_id=account_id,
        email=_nonempty_str(id_payload.get("email")) or _nonempty_str(profile_claims.get("email")),
        plan=_nonempty_str(auth_claims.get("chatgpt_plan_type")),
        access_exp=_jwt_exp(access_token),
    )


def _nonempty_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _jwt_payload(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    payload = parts[1].replace("-", "+").replace("_", "/")
    payload = payload + ("=" * ((4 - len(payload) % 4) % 4))
    try:
        decoded = base64.b64decode(payload.encode("utf-8"))
        parsed = json.loads(decoded)
    except (ValueError, OSError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _jwt_exp(token: str) -> int | None:
    exp = _jwt_payload(token).get("exp")
    return exp if isinstance(exp, int) else None


def _token_looks_expired(auth: ChatGPTCodexAuth) -> bool:
    return auth.access_exp is not None and auth.access_exp <= int(time.time()) + 30


def _request_timeout(timeout: float | None = None) -> httpx.Timeout:
    total_timeout = float(timeout) if timeout is not None else DEFAULT_CHATGPT_CODEX_TIMEOUT_SECONDS
    connect_timeout = min(DEFAULT_CHATGPT_CODEX_CONNECT_TIMEOUT_SECONDS, total_timeout)
    return httpx.Timeout(total_timeout, connect=connect_timeout)


def _headers(auth: ChatGPTCodexAuth, session_id: str | None = None) -> dict[str, str]:
    headers = {
        "authorization": f"Bearer {auth.access_token}",
        "content-type": "application/json",
        "accept": "text/event-stream",
        "originator": CHATGPT_CODEX_ORIGINATOR,
    }
    if auth.account_id:
        headers["chatgpt-account-id"] = auth.account_id
    if session_id:
        headers["session_id"] = session_id
    return headers


def chatgpt_codex_headers(session_id: str | None = None) -> dict[str, str]:
    """Return current auth headers for native HTTP or WebSocket transports."""
    return _headers(load_chatgpt_codex_auth(), session_id=session_id)


class AsyncChatGPTCodexCompletions:
    async def create(self, **kwargs: Any) -> Any:
        model = str(kwargs["model"])
        payload = build_payload(
            model=model,
            messages=list(kwargs.get("messages") or []),
            tools=kwargs.get("tools"),
            max_tokens=kwargs.get("max_tokens"),
            stream=bool(kwargs.get("stream")),
            response_format=kwargs.get("response_format"),
        )
        if payload["stream"]:
            return self._stream(payload=payload, model=model)
        return await self._complete(payload=payload, model=model)

    async def _complete(self, *, payload: dict[str, Any], model: str) -> Any:
        payload = {**payload, "stream": True}
        async with httpx.AsyncClient(timeout=_request_timeout(), trust_env=False) as client:
            response = await _async_post_with_current_auth(client, payload)
            events = parse_sse_events(response.text)
            return events_to_result(events, model)

    async def _stream(self, *, payload: dict[str, Any], model: str) -> AsyncIterator[Any]:
        auth = load_chatgpt_codex_auth()
        if _token_looks_expired(auth):
            auth = load_chatgpt_codex_auth()
        async with httpx.AsyncClient(timeout=_request_timeout(), trust_env=False) as client:
            async with client.stream(
                "POST",
                f"{CHATGPT_CODEX_BASE_URL}/responses",
                headers=_headers(auth),
                json=payload,
            ) as response:
                if response.status_code == 401:
                    raise ChatGPTCodexAuthError(
                        "ChatGPT Codex token was rejected. Run `codex login` again."
                    )
                await _raise_for_status_with_detail(response)
                buffer = ""
                async for raw in response.aiter_text():
                    buffer += raw
                    normalized = buffer.replace("\r\n", "\n")
                    parts = normalized.split("\n\n")
                    buffer = parts.pop() or ""
                    for part in parts:
                        for event in parse_sse_events(part):
                            chunk = stream_event_to_chunk(event, model)
                            if chunk is not None:
                                yield chunk


async def _raise_for_status_with_detail(response: httpx.Response) -> None:
    if not response.is_error:
        return
    body = await response.aread()
    detail = _response_error_detail(body)
    message = f"ChatGPT Codex returned HTTP {response.status_code}" + (
        f": {detail}" if detail else ""
    )
    raise httpx.HTTPStatusError(
        message,
        request=response.request,
        response=response,
    )


def _response_error_detail(body: bytes) -> str:
    if not body:
        return ""
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, ValueError):
        payload = body.decode("utf-8", errors="replace")
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            fields = [
                str(error.get(key)).strip()
                for key in ("message", "type", "code", "param")
                if error.get(key)
            ]
            detail = " | ".join(fields)
        else:
            detail = str(error or payload)
    else:
        detail = str(payload)
    return redact_text(" ".join(detail.split()), max_bytes=1000)


async def _async_post_with_current_auth(
    client: httpx.AsyncClient,
    payload: dict[str, Any],
) -> httpx.Response:
    slept = 0.0
    for attempt in range(1, CHATGPT_CODEX_MAX_ATTEMPTS + 1):
        response: httpx.Response | None = None
        try:
            auth = load_chatgpt_codex_auth()
            response = await client.post(
                f"{CHATGPT_CODEX_BASE_URL}/responses",
                headers=_headers(auth),
                json=payload,
            )
            if response.status_code == 401:
                auth = load_chatgpt_codex_auth()
                response = await client.post(
                    f"{CHATGPT_CODEX_BASE_URL}/responses",
                    headers=_headers(auth),
                    json=payload,
                )
            response.raise_for_status()
            return response
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if not _should_retry(exc, attempt=attempt):
                raise
            delay = _retry_delay_seconds(response, attempt=attempt)
            if slept + delay > CHATGPT_CODEX_TOTAL_RETRY_BUDGET_SECONDS:
                raise
            slept += delay
            logger.warning(
                "ChatGPT Codex request failed transiently; retrying attempt %d/%d in %.1fs",
                attempt + 1,
                CHATGPT_CODEX_MAX_ATTEMPTS,
                delay,
            )
            await asyncio.sleep(delay)
    raise RuntimeError("unreachable ChatGPT Codex retry state")


def _should_retry(exc: Exception, *, attempt: int) -> bool:
    if attempt >= CHATGPT_CODEX_MAX_ATTEMPTS:
        return False
    if isinstance(exc, httpx.TransportError):
        return True
    if not isinstance(exc, httpx.HTTPStatusError):
        return False
    if exc.response.status_code >= 500:
        return True
    if exc.response.status_code not in _RETRYABLE_STATUS_CODES:
        return False
    # A Retry-After longer than we are willing to wait is a definitive "not
    # soon". Retrying earlier than asked just burns the budget inside the
    # window, so stop and let the caller resume later from its checkpoints.
    return not _retry_after_exceeds_cap(exc.response)


def _retry_after_seconds(response: httpx.Response | None) -> float | None:
    """``Retry-After`` in seconds, or ``None`` when absent or unusable."""

    if response is None:
        return None
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _retry_after_exceeds_cap(response: httpx.Response | None) -> bool:
    value = _retry_after_seconds(response)
    return value is not None and value > CHATGPT_CODEX_MAX_RETRY_AFTER_SECONDS


def _retry_delay_seconds(response: httpx.Response | None, *, attempt: int) -> float:
    retry_after = _retry_after_seconds(response)
    if retry_after is not None:
        # Honor the provider verbatim, even past our own backoff ceiling.
        # Callers only reach here when _should_retry accepted the wait.
        return retry_after
    return min(
        CHATGPT_CODEX_RETRY_BASE_SECONDS * (2 ** (attempt - 1)),
        CHATGPT_CODEX_RETRY_MAX_SECONDS,
    )


class AsyncChatGPTCodexClient:
    def __init__(self) -> None:
        self.api_key = None
        self.base_url = None
        self.chat = SimpleNamespace(completions=AsyncChatGPTCodexCompletions())


class ChatGPTCodexCompletions:
    def __init__(self, *, timeout: float | None = None) -> None:
        self._timeout = timeout

    def create(self, **kwargs: Any) -> Any:
        model = str(kwargs["model"])
        payload = build_payload(
            model=model,
            messages=list(kwargs.get("messages") or []),
            tools=kwargs.get("tools"),
            max_tokens=kwargs.get("max_tokens"),
            stream=True,
            response_format=kwargs.get("response_format"),
        )
        with httpx.Client(timeout=_request_timeout(self._timeout)) as client:
            response = _post_with_current_auth(client, payload)
            events = parse_sse_events(response.text)
            return events_to_result(events, model)


def _post_with_current_auth(client: httpx.Client, payload: dict[str, Any]) -> httpx.Response:
    slept = 0.0
    for attempt in range(1, CHATGPT_CODEX_MAX_ATTEMPTS + 1):
        response: httpx.Response | None = None
        try:
            auth = load_chatgpt_codex_auth()
            response = client.post(
                f"{CHATGPT_CODEX_BASE_URL}/responses",
                headers=_headers(auth),
                json=payload,
            )
            if response.status_code == 401:
                auth = load_chatgpt_codex_auth()
                response = client.post(
                    f"{CHATGPT_CODEX_BASE_URL}/responses",
                    headers=_headers(auth),
                    json=payload,
                )
            response.raise_for_status()
            return response
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if not _should_retry(exc, attempt=attempt):
                raise
            delay = _retry_delay_seconds(response, attempt=attempt)
            if slept + delay > CHATGPT_CODEX_TOTAL_RETRY_BUDGET_SECONDS:
                raise
            slept += delay
            logger.warning(
                "ChatGPT Codex request failed transiently; retrying attempt %d/%d in %.1fs",
                attempt + 1,
                CHATGPT_CODEX_MAX_ATTEMPTS,
                delay,
            )
            time.sleep(delay)
    raise RuntimeError("unreachable ChatGPT Codex retry state")


class ChatGPTCodexClient:
    def __init__(self, *, timeout: float | None = None) -> None:
        self.api_key = None
        self.base_url = None
        self.chat = SimpleNamespace(completions=ChatGPTCodexCompletions(timeout=timeout))


def make_chatgpt_codex_sync_client(*, timeout: float | None = None) -> ChatGPTCodexClient:
    return ChatGPTCodexClient(timeout=timeout)


def make_chatgpt_codex_async_client() -> AsyncChatGPTCodexClient:
    return AsyncChatGPTCodexClient()


def run_async_safely(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    raise RuntimeError("Cannot run synchronous ChatGPT Codex call inside an active event loop")
