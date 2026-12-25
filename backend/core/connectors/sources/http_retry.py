"""Shared HTTP retry helpers for connector sources."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import requests

from backend.core.connectors.sources.errors import parse_retry_after

DEFAULT_RATE_LIMIT_MAX_ATTEMPTS = 4
DEFAULT_RATE_LIMIT_BASE_DELAY_SECONDS = 2.0
DEFAULT_RATE_LIMIT_MAX_DELAY_SECONDS = 60.0
DEFAULT_TRANSIENT_HTTP_STATUS_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})
DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS: tuple[type[httpx.HTTPError], ...] = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)

AsyncSleep = Callable[[float], Awaitable[None]]
SyncSleep = Callable[[float], None]
RequestsCallable = Callable[..., requests.Response]
HttpxExceptionTypes = tuple[type[httpx.HTTPError], ...]
HttpxRateLimitObserver = Callable[[httpx.Response, int, int, float | None], None]


def _rate_limit_delay(
    response: httpx.Response | requests.Response,
    *,
    attempt_index: int,
    base_delay_seconds: float,
    max_delay_seconds: float,
) -> float | None:
    retry_after = parse_retry_after(response.headers)
    if retry_after is not None:
        if retry_after > max_delay_seconds:
            return None
        return retry_after
    return min(base_delay_seconds * (2**attempt_index), max_delay_seconds)


async def async_httpx_request_with_retries(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_attempts: int = DEFAULT_RATE_LIMIT_MAX_ATTEMPTS,
    base_delay_seconds: float = DEFAULT_RATE_LIMIT_BASE_DELAY_SECONDS,
    max_delay_seconds: float = DEFAULT_RATE_LIMIT_MAX_DELAY_SECONDS,
    retry_status_codes: set[int] | frozenset[int] | None = None,
    retry_exceptions: HttpxExceptionTypes = (),
    on_rate_limit: HttpxRateLimitObserver | None = None,
    sleep: AsyncSleep = asyncio.sleep,
    **kwargs: Any,
) -> httpx.Response:
    """Run an async httpx request with bounded retry/backoff.

    The default remains HTTP 429 only. Provider clients can opt into
    transient status and transport retries without forcing every
    connector onto the same policy.

    ``on_rate_limit`` is called for every HTTP 429 before the helper sleeps or
    returns the response.
    """

    attempts = max(1, max_attempts)
    retry_codes = retry_status_codes or {429}
    response: httpx.Response | None = None
    for attempt_index in range(attempts):
        try:
            response = await client.request(method, url, **kwargs)
        except retry_exceptions:
            if attempt_index == attempts - 1:
                raise
            await sleep(min(base_delay_seconds * (2**attempt_index), max_delay_seconds))
            continue
        if response.status_code not in retry_codes:
            return response
        delay = _rate_limit_delay(
            response,
            attempt_index=attempt_index,
            base_delay_seconds=base_delay_seconds,
            max_delay_seconds=max_delay_seconds,
        )
        if on_rate_limit is not None and response.status_code == 429:
            on_rate_limit(response, attempt_index + 1, attempts, delay)
        if attempt_index == attempts - 1 or delay is None:
            return response
        await sleep(delay)
    raise RuntimeError("HTTP retry loop exited without a response")


async def async_httpx_stream_request_with_retries(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_attempts: int = DEFAULT_RATE_LIMIT_MAX_ATTEMPTS,
    base_delay_seconds: float = DEFAULT_RATE_LIMIT_BASE_DELAY_SECONDS,
    max_delay_seconds: float = DEFAULT_RATE_LIMIT_MAX_DELAY_SECONDS,
    sleep: AsyncSleep = asyncio.sleep,
    **kwargs: Any,
) -> httpx.Response:
    """Send a streaming httpx request and retry short 429 responses inline.

    The returned response still owns an open stream; callers must close it
    with ``await response.aclose()`` after reading or raising.
    """

    attempts = max(1, max_attempts)
    response: httpx.Response | None = None
    for attempt_index in range(attempts):
        request = client.build_request(method, url, **kwargs)
        response = await client.send(request, stream=True)
        if response.status_code != 429:
            return response
        delay = _rate_limit_delay(
            response,
            attempt_index=attempt_index,
            base_delay_seconds=base_delay_seconds,
            max_delay_seconds=max_delay_seconds,
        )
        if attempt_index >= attempts - 1 or delay is None:
            return response
        await response.aclose()
        await sleep(delay)
    raise RuntimeError("HTTP streaming retry loop exited without a response")


def httpx_request_with_retries(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_attempts: int = DEFAULT_RATE_LIMIT_MAX_ATTEMPTS,
    base_delay_seconds: float = DEFAULT_RATE_LIMIT_BASE_DELAY_SECONDS,
    max_delay_seconds: float = DEFAULT_RATE_LIMIT_MAX_DELAY_SECONDS,
    retry_status_codes: set[int] | frozenset[int] | None = None,
    retry_exceptions: HttpxExceptionTypes = (),
    sleep: SyncSleep = time.sleep,
    **kwargs: Any,
) -> httpx.Response:
    """Run a sync httpx request with bounded retry/backoff.

    By default this preserves the historical contract: retry HTTP
    429 only. Callers with provider APIs that intermittently time out
    or return 5xx can opt into exception/status retries without
    changing every connector at once.
    """

    attempts = max(1, max_attempts)
    retry_codes = retry_status_codes or {429}
    response: httpx.Response | None = None
    for attempt_index in range(attempts):
        try:
            response = client.request(method, url, **kwargs)
        except retry_exceptions:
            if attempt_index == attempts - 1:
                raise
            sleep(min(base_delay_seconds * (2**attempt_index), max_delay_seconds))
            continue
        if response.status_code not in retry_codes or attempt_index == attempts - 1:
            return response
        delay = _rate_limit_delay(
            response,
            attempt_index=attempt_index,
            base_delay_seconds=base_delay_seconds,
            max_delay_seconds=max_delay_seconds,
        )
        if delay is None:
            return response
        sleep(delay)
    raise RuntimeError("HTTP retry loop exited without a response")


def requests_request_with_retries(
    method: str,
    url: str,
    *,
    max_attempts: int = DEFAULT_RATE_LIMIT_MAX_ATTEMPTS,
    base_delay_seconds: float = DEFAULT_RATE_LIMIT_BASE_DELAY_SECONDS,
    max_delay_seconds: float = DEFAULT_RATE_LIMIT_MAX_DELAY_SECONDS,
    sleep: SyncSleep = time.sleep,
    request: RequestsCallable = requests.request,
    **kwargs: Any,
) -> requests.Response:
    """Run a requests request, retrying HTTP 429 with backoff."""

    attempts = max(1, max_attempts)
    response: requests.Response | None = None
    for attempt_index in range(attempts):
        response = request(method, url, **kwargs)
        if response.status_code != 429 or attempt_index == attempts - 1:
            return response
        delay = _rate_limit_delay(
            response,
            attempt_index=attempt_index,
            base_delay_seconds=base_delay_seconds,
            max_delay_seconds=max_delay_seconds,
        )
        if delay is None:
            return response
        sleep(delay)
    raise RuntimeError("HTTP retry loop exited without a response")


__all__ = [
    "DEFAULT_RATE_LIMIT_BASE_DELAY_SECONDS",
    "DEFAULT_RATE_LIMIT_MAX_ATTEMPTS",
    "DEFAULT_RATE_LIMIT_MAX_DELAY_SECONDS",
    "DEFAULT_TRANSIENT_HTTP_STATUS_CODES",
    "DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS",
    "async_httpx_request_with_retries",
    "async_httpx_stream_request_with_retries",
    "httpx_request_with_retries",
    "requests_request_with_retries",
]
