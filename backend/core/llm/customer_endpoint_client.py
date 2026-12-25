"""HTTP clients for model calls to an endpoint a customer named.

A customer-only tenant runs every model call on its own key and endpoint.
The endpoint passes the SSRF check (https, public addresses only) when it is
saved and again at every use, but the HTTP client resolves the name a second
time when it dials. A name that answers public to the check and private to the
client (DNS rebinding) would otherwise point Lodge's model call at its own
network and hand the answer back in a chat reply or an error message.

These clients dial through lodge_egress's guarded transport, which resolves the
name itself at connect time and refuses to dial a private address, so neither
the prompt nor the key ever reaches one. Each response's peer is checked again
before the body is read, and every body is decoded within a cap, so a
compressed bomb from a hostile endpoint fails instead of decoding into
gigabytes. Lodge's own deployment endpoints are not wrapped: an operator may
run them on a private network.
"""

from __future__ import annotations

import re
from typing import Any, Final

import httpx
import openai
from lodge_egress import AsyncGuardedTransport, GuardedTransport, require_public_peer

from backend.core.io.http_body import AsyncBoundedBodyTransport, BoundedBodyTransport

# Chat, Responses, and embedding answers, including a whole streamed (SSE)
# completion, since the cap covers the total body. A 128k-token completion at
# about 500 bytes of SSE framing per token is about 64 MB, and 2,048 base64
# embeddings of 3,072 dimensions are about 34 MB; 256 MiB covers both.
MODEL_RESPONSE_MAX_BYTES = 256 * 1024 * 1024
# Batch output files (``files.content``): up to 50,000 embedding results, each
# a JSONL line of up to 3,072 float-text values (at most 24 bytes each) plus a
# 1 KiB envelope of ids and usage.
FILE_CONTENT_MAX_BYTES = 50_000 * (3_072 * 24 + 1_024)
_FILE_CONTENT_PATH: Final = re.compile(r"/files/[^/]+/content$")


def _body_limit(request: httpx.Request) -> int:
    """The decoded-body cap for one SDK request, by the endpoint it calls."""
    if _FILE_CONTENT_PATH.search(request.url.path):
        return FILE_CONTENT_MAX_BYTES
    return MODEL_RESPONSE_MAX_BYTES


async def _check_async(response: httpx.Response) -> None:
    require_public_peer(response)


def customer_endpoint_in_scope() -> bool:
    """True when the ambient tenant runs only on endpoints it supplied."""
    from backend.modules.metering.customer_ai import ambient_customer_only_tenant

    return ambient_customer_only_tenant() is not None


def async_openai_http_client(
    *, timeout: float | httpx.Timeout | None = None
) -> openai.DefaultAsyncHttpxClient | None:
    """An OpenAI SDK client that dials only public addresses and bounds bodies, or ``None``.

    ``None`` means the SDK's default client. The SDK's default connection
    limits go on the guarded transport, which a client given ``transport=``
    uses in place of its own.
    """
    if not customer_endpoint_in_scope():
        return None
    options: dict[str, Any] = {"timeout": timeout} if timeout is not None else {}
    return openai.DefaultAsyncHttpxClient(
        event_hooks={"response": [_check_async]},
        transport=AsyncBoundedBodyTransport(
            _body_limit, AsyncGuardedTransport(limits=openai.DEFAULT_CONNECTION_LIMITS)
        ),
        **options,
    )


def sync_openai_http_client(
    *, timeout: float | httpx.Timeout | None = None
) -> openai.DefaultHttpxClient | None:
    """The synchronous form of ``async_openai_http_client``."""
    if not customer_endpoint_in_scope():
        return None
    options: dict[str, Any] = {"timeout": timeout} if timeout is not None else {}
    return openai.DefaultHttpxClient(
        event_hooks={"response": [require_public_peer]},
        transport=BoundedBodyTransport(
            _body_limit, GuardedTransport(limits=openai.DEFAULT_CONNECTION_LIMITS)
        ),
        **options,
    )


def async_openai(
    *, api_key: str | None, base_url: str | None, timeout: float | httpx.Timeout | None = None
) -> openai.AsyncOpenAI:
    """``AsyncOpenAI`` with the peer check when the endpoint is a customer's."""
    options: dict[str, Any] = {"timeout": timeout} if timeout is not None else {}
    http_client = async_openai_http_client(timeout=timeout)
    if http_client is not None:
        options["http_client"] = http_client
    return openai.AsyncOpenAI(api_key=api_key, base_url=base_url, **options)


def sync_openai(
    *, api_key: str | None, base_url: str | None, timeout: float | httpx.Timeout | None = None
) -> openai.OpenAI:
    """``OpenAI`` with the peer check when the endpoint is a customer's."""
    options: dict[str, Any] = {"timeout": timeout} if timeout is not None else {}
    http_client = sync_openai_http_client(timeout=timeout)
    if http_client is not None:
        options["http_client"] = http_client
    return openai.OpenAI(api_key=api_key, base_url=base_url, **options)
