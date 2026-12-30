"""Secure HTTP-first retrieval with a Firecrawl fallback."""

from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

import httpx

from backend.core.connectors.sources.http_retry import (
    DEFAULT_TRANSIENT_HTTP_STATUS_CODES,
    DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS,
    async_httpx_request_with_retries,
)
from backend.core.connectors.sources.web_pages.config import public_url
from backend.core.io.http_body import (
    BodyTooLargeError,
    aiter_bounded_body,
    bounded_request_headers,
)
from backend.modules.web_corpus.extract import extract_html

_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_FALLBACK_STATUSES = frozenset({401, 403, 407, 429})


@dataclass(frozen=True)
class NativePage:
    requested_url: str
    final_url: str
    status_code: int
    content_type: str
    body: bytes
    etag: str | None
    last_modified: str | None
    duration_ms: int


class NativeFetchError(RuntimeError):
    def __init__(self, message: str, *, fallback_reason: str | None = None) -> None:
        super().__init__(message)
        self.fallback_reason = fallback_reason


async def fetch_native(source: Any, client: httpx.AsyncClient, url: str) -> NativePage:
    started = time.monotonic()
    current_url = public_url(url)
    for redirect_count in range(6):
        for attempt in range(3):
            response: httpx.Response | None = None
            try:
                request = client.build_request(
                    "GET", current_url, headers=bounded_request_headers()
                )
                response = await client.send(request, stream=True)
                if response.status_code in DEFAULT_TRANSIENT_HTTP_STATUS_CODES and attempt < 2:
                    await response.aclose()
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                if response.status_code in _REDIRECTS:
                    location = response.headers.get("location")
                    if not location:
                        raise NativeFetchError("redirect omitted Location")
                    if redirect_count == 5:
                        raise NativeFetchError("page exceeded five redirects")
                    current_url = public_url(urljoin(current_url, location))
                    break
                if response.status_code >= 400:
                    reason = (
                        f"http_{response.status_code}_blocked"
                        if response.status_code in _FALLBACK_STATUSES
                        else None
                    )
                    raise NativeFetchError(
                        f"native HTTP returned {response.status_code}",
                        fallback_reason=reason,
                    )
                declared = response.headers.get("content-length")
                if declared:
                    try:
                        if int(declared) > source._max_page_bytes:
                            raise NativeFetchError(
                                "page Content-Length exceeds max_page_bytes "
                                f"({source._max_page_bytes})"
                            )
                    except ValueError:
                        pass
                chunks: list[bytes] = []
                size = 0
                async for chunk in aiter_bounded_body(response, source._max_page_bytes):
                    size += len(chunk)
                    if size > source._max_page_bytes:
                        raise NativeFetchError(
                            f"page exceeds max_page_bytes ({source._max_page_bytes})"
                        )
                    chunks.append(chunk)
                body = b"".join(chunks)
                return NativePage(
                    requested_url=url,
                    final_url=current_url,
                    status_code=response.status_code,
                    content_type=response.headers.get("content-type", "application/octet-stream"),
                    body=body,
                    etag=response.headers.get("etag"),
                    last_modified=response.headers.get("last-modified"),
                    duration_ms=round((time.monotonic() - started) * 1000),
                )
            except DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS as exc:
                if attempt < 2:
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                raise NativeFetchError(
                    f"native HTTP request failed: {type(exc).__name__}: {exc}",
                    fallback_reason="native_request_failed",
                ) from exc
            finally:
                if response is not None:
                    await response.aclose()
        else:
            raise NativeFetchError("native HTTP retry budget exhausted")
        continue
    raise NativeFetchError("page did not produce a response")


def native_row(page: NativePage, *, input_metadata: str | None) -> dict[str, Any]:
    content_type = page.content_type.lower()
    # Text and data files need no crawler and no reshaping.
    if any(kind in content_type for kind in ("text/plain", "text/csv", "json")):
        text = page.body.decode("utf-8", errors="replace")
        return _base_row(
            requested_url=page.requested_url,
            final_url=page.final_url,
            input_metadata=input_metadata,
            status="ok",
            status_code=page.status_code,
            retrieval_method="http",
            content_type=page.content_type,
            duration_ms=page.duration_ms,
            content_hash=hashlib.sha256(page.body).hexdigest(),
            etag=page.etag,
            last_modified=page.last_modified,
            text=text,
            markdown=text,
        )
    looks_like_markup = page.body.lstrip().startswith(b"<")
    if "html" not in content_type and "xml" not in content_type and not looks_like_markup:
        raise NativeFetchError(
            f"unsupported page content type {page.content_type}",
            fallback_reason="unsupported_native_content_type",
        )
    extracted = extract_html(page.body)
    if _looks_like_javascript_shell(page.body, extracted.text):
        raise NativeFetchError(
            "native response contained a JavaScript shell without meaningful content",
            fallback_reason="javascript_shell",
        )
    html = page.body.decode("utf-8", errors="replace")
    return _base_row(
        requested_url=page.requested_url,
        final_url=page.final_url,
        input_metadata=input_metadata,
        status="ok",
        status_code=page.status_code,
        retrieval_method="http",
        content_type=page.content_type,
        duration_ms=page.duration_ms,
        content_hash=hashlib.sha256(page.body).hexdigest(),
        etag=page.etag,
        last_modified=page.last_modified,
        title=extracted.title,
        description=extracted.description,
        text=extracted.text,
        markdown=extracted.markdown,
        html=html,
        links="\n".join(urljoin(page.final_url, link.href) for link in extracted.links),
    )


async def fetch_firecrawl(
    source: Any,
    client: httpx.AsyncClient,
    *,
    url: str,
    input_metadata: str | None,
    fallback_reason: str | None,
) -> dict[str, Any]:
    started = time.monotonic()
    try:
        response = await async_httpx_request_with_retries(
            client,
            "POST",
            f"{source._firecrawl_base_url}/v1/scrape",
            json={"url": url, "formats": ["markdown", "html", "links"]},
            retry_status_codes=DEFAULT_TRANSIENT_HTTP_STATUS_CODES,
            retry_exceptions=DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS,
        )
    except DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS as exc:
        return error_row(
            url,
            input_metadata=input_metadata,
            error=f"Firecrawl request failed: {type(exc).__name__}: {exc}",
            fallback_reason=fallback_reason,
        )
    except BodyTooLargeError as exc:
        return error_row(
            url,
            input_metadata=input_metadata,
            error=f"Firecrawl response refused: {exc}",
            fallback_reason=fallback_reason,
        )
    if response.status_code >= 400:
        return error_row(
            url,
            input_metadata=input_metadata,
            error=f"Firecrawl returned HTTP {response.status_code}: {response.text}",
            status_code=response.status_code,
            fallback_reason=fallback_reason,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        return error_row(
            url,
            input_metadata=input_metadata,
            error=f"Firecrawl returned invalid JSON: {exc}",
            fallback_reason=fallback_reason,
        )
    if not payload.get("success"):
        return error_row(
            url,
            input_metadata=input_metadata,
            error=str(payload.get("error") or "Firecrawl returned success=false"),
            fallback_reason=fallback_reason,
        )
    data = payload.get("data") or {}
    metadata = data.get("metadata") or {}
    html = data.get("html")
    markdown = data.get("markdown")
    content = html if isinstance(html, str) else markdown if isinstance(markdown, str) else ""
    links = data.get("links")
    return _base_row(
        requested_url=url,
        final_url=str(metadata.get("sourceURL") or metadata.get("url") or url),
        input_metadata=input_metadata,
        status="ok",
        status_code=(
            metadata.get("statusCode") if isinstance(metadata.get("statusCode"), int) else 200
        ),
        retrieval_method="firecrawl",
        fallback_reason=fallback_reason,
        content_type="text/html" if isinstance(html, str) else "text/markdown",
        duration_ms=round((time.monotonic() - started) * 1000),
        content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        title=metadata.get("title"),
        description=metadata.get("description"),
        text=markdown,
        markdown=markdown,
        html=html,
        links=(
            "\n".join(str(link) for link in links if isinstance(link, str))
            if isinstance(links, list)
            else None
        ),
    )


def error_row(
    url: str,
    *,
    input_metadata: str | None,
    error: str,
    status_code: int | None = None,
    fallback_reason: str | None = None,
) -> dict[str, Any]:
    return _base_row(
        requested_url=url,
        final_url=url,
        input_metadata=input_metadata,
        status="error",
        status_code=status_code,
        retrieval_method="firecrawl" if fallback_reason else "http",
        fallback_reason=fallback_reason,
        error=error,
    )


def _base_row(
    *,
    requested_url: str,
    final_url: str,
    input_metadata: str | None,
    status: str,
    status_code: int | None,
    retrieval_method: str,
    fallback_reason: str | None = None,
    error: str | None = None,
    content_type: str | None = None,
    duration_ms: int | None = None,
    content_hash: str | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
    title: str | None = None,
    description: str | None = None,
    text: str | None = None,
    markdown: str | None = None,
    html: str | None = None,
    links: str | None = None,
) -> dict[str, Any]:
    return {
        "url": requested_url,
        "requested_url": requested_url,
        "final_url": final_url,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "status_code": status_code,
        "error": error,
        "retrieval_method": retrieval_method,
        "fallback_reason": fallback_reason,
        "content_type": content_type,
        "duration_ms": duration_ms,
        "content_hash": content_hash,
        # Set by the stream when this exact body was already returned for a
        # DIFFERENT requested URL in the same run. Always present so the column
        # exists whether or not any duplicate was seen.
        "duplicate_of_url": None,
        "etag": etag,
        "last_modified": last_modified,
        "title": title,
        "description": description,
        "text": text,
        "markdown": markdown,
        "html": html,
        "links": links,
        "input_metadata": input_metadata,
    }


# A page whose extracted text clears this is real content by any measure; it
# short-circuits before the ratio test so ordinary pages never cost a render.
_SHELL_TEXT_CERTAIN_OK = 3_000
# Below this much markup there is nothing for a framework to hide behind: a
# genuinely short page (a stub, a redirect notice) has small HTML too, and must
# not be mistaken for a shell.
_SHELL_MIN_MARKUP_BYTES = 50_000
# Extracted text as a fraction of markup. On a sample of roster
# pages unrendered shells sit at p90 = 0.0035 while server-rendered pages sit
# at p10 = 0.0101, so 0.006 splits them with room on both sides.
_SHELL_MAX_TEXT_RATIO = 0.006
# Text at or below this is 'no content', whatever the page weighs.
_SHELL_EMPTY_TEXT = 200

_SHELL_FRAMEWORK_MARKERS = (
    b"enable javascript",
    b"__next_data__",
    b'id="__next"',
    b'id="root"',
    b"__nuxt__",
    b'id="app"',
    b"data-reactroot",
    b"__sveltekit",
    b"ng-app",
)


def _looks_like_javascript_shell(body: bytes, text: str) -> bool:
    """Did this 200 OK actually contain the page, or just the app that loads it?

    The old rule was an absolute floor: text >= 200 characters meant "real".
    That is the wrong axis. A client-rendered roster page returns ~600 KB of
    framework and script with a few hundred characters of nav text -- 248 in the
    case that exposed this -- so it cleared the floor and was stored as a
    successful fetch. Nothing downstream could tell the difference between "this
    school has no roster" and "we never waited for the roster to render", and
    45% of one corpus came back as content-free pages recorded as ``ok``.

    Judge the RATIO instead. Markup dwarfing text is the actual signature of an
    unrendered shell, and it holds whether the shell ships 200 characters of nav
    or 2,000. Guard rails on both ends keep this from sending healthy pages off
    to a renderer: substantial text short-circuits immediately, and a small
    document cannot qualify at all.
    """
    stripped = len(text.strip())
    if stripped >= _SHELL_TEXT_CERTAIN_OK:
        return False

    # A body with essentially no text that mounts a framework root is a shell at
    # ANY size. This check comes first and is deliberately not size-gated: a
    # hand-written SPA index can be a few dozen bytes, and gating it on markup
    # weight would silently stop treating those as shells.
    if stripped < _SHELL_EMPTY_TEXT:
        lowered = body[:250_000].lower()
        if lowered.count(b"<script") >= 3 or any(
            marker in lowered for marker in _SHELL_FRAMEWORK_MARKERS
        ):
            return True

    # Otherwise the giveaway is proportion: markup dwarfing text. Only meaningful
    # once there is real markup to dwarf it -- a genuinely short page has small
    # HTML too and must not be re-fetched through a renderer for nothing.
    markup = len(body)
    if markup < _SHELL_MIN_MARKUP_BYTES:
        return False
    return stripped / markup < _SHELL_MAX_TEXT_RATIO
