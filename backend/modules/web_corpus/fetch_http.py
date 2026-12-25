"""HTTP fetch helpers for web-corpus crawls."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from backend.core.io.http_body import (
    bounded_request_headers,
    iter_bounded_body,
    stream_following_redirects,
)
from backend.modules.web_corpus.config import CrawlConfig, request_headers


@dataclass(frozen=True)
class ResponseTooLarge:
    bytes_seen: int
    status_code: int
    headers: httpx.Headers


@dataclass(frozen=True)
class FetchResponse:
    response: httpx.Response
    content: bytes
    too_large: ResponseTooLarge | None = None


def fetch_with_size_limit(
    *,
    client: httpx.Client,
    url: str,
    config: CrawlConfig,
) -> FetchResponse:
    chunks: list[bytes] = []
    bytes_seen = 0
    with stream_following_redirects(
        client,
        "GET",
        url,
        headers=bounded_request_headers(request_headers(config)),
        timeout=config.request_timeout_seconds,
    ) as response:
        content_length = _parse_content_length(response.headers.get("content-length"))
        if content_length is not None and content_length > config.max_response_bytes:
            return FetchResponse(
                response=response,
                content=b"",
                too_large=ResponseTooLarge(
                    bytes_seen=content_length,
                    status_code=response.status_code,
                    headers=response.headers,
                ),
            )
        for chunk in iter_bounded_body(response, config.max_response_bytes):
            if not chunk:
                continue
            bytes_seen += len(chunk)
            if bytes_seen > config.max_response_bytes:
                return FetchResponse(
                    response=response,
                    content=b"",
                    too_large=ResponseTooLarge(
                        bytes_seen=bytes_seen,
                        status_code=response.status_code,
                        headers=response.headers,
                    ),
                )
            chunks.append(chunk)
    return FetchResponse(response=response, content=b"".join(chunks))


def _parse_content_length(raw_value: str | None) -> int | None:
    if raw_value is None:
        return None
    try:
        value = int(raw_value)
    except ValueError:
        return None
    return value if value >= 0 else None
