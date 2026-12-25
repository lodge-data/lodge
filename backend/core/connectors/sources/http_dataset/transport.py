"""Bounded transport helpers for public datasets that require browser TLS semantics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urljoin

from curl_cffi import CurlOpt
from curl_cffi import requests as curl_requests

from backend.core.io.http_body import ACCEPT_ENCODING, BoundedDecoder

if TYPE_CHECKING:
    from backend.core.connectors.sources.http_dataset.auth import DatasetAuth


class BrowserCompatibleTransportError(RuntimeError):
    """The browser-compatible HTTP transport could not retrieve a dataset."""


@dataclass(frozen=True)
class BrowserCompatibleResponse:
    body: bytes
    content_type: str


def fetch_browser_compatible(
    url: str,
    *,
    timeout: float,
    max_download_bytes: int,
    validate_url: Callable[[str], str],
    should_cancel: Callable[[], bool] | None = None,
    collect_body: bool = True,
    auth: "DatasetAuth | None" = None,
) -> BrowserCompatibleResponse:
    """Fetch a public URL with a browser TLS profile and validated redirects.

    When ``auth`` is provided its credential is attached per hop against the
    current host, so a redirect off the dataset host drops it (the credential
    never leaves the host it was configured for).

    libcurl's own decoding is off: it would decode each chunk in full on the
    transfer thread into curl_cffi's unbounded stream queue, so a small gzip
    bomb fills memory while this thread waits. The raw bytes are decoded here
    instead, never past the room left under ``max_download_bytes``."""

    try:
        with curl_requests.Session(
            impersonate="chrome",
            curl_options={CurlOpt.HTTP_CONTENT_DECODING: 0},
        ) as client:
            current_url = url
            for redirect_count in range(6):
                request_url = auth.url_for(current_url) if auth else current_url
                auth_headers = auth.headers_for(current_url) if auth else {}
                headers = {
                    **{k: v for k, v in auth_headers.items() if k.lower() != "accept-encoding"},
                    "Accept-Encoding": ACCEPT_ENCODING,
                }
                response = client.get(
                    request_url,
                    headers=headers,
                    accept_encoding=ACCEPT_ENCODING,
                    allow_redirects=False,
                    stream=True,
                    timeout=timeout,
                )
                try:
                    if 300 <= response.status_code < 400:
                        location = response.headers.get("location")
                        if not location:
                            raise BrowserCompatibleTransportError(
                                "redirect response omitted Location"
                            )
                        if redirect_count == 5:
                            raise BrowserCompatibleTransportError(
                                "dataset URL exceeded five redirects"
                            )
                        current_url = validate_url(urljoin(current_url, location))
                        continue
                    if response.status_code >= 400:
                        raise BrowserCompatibleTransportError(
                            f"dataset request returned HTTP {response.status_code}"
                        )
                    declared_size = response.headers.get("content-length")
                    if declared_size and int(declared_size) > max_download_bytes:
                        raise BrowserCompatibleTransportError(
                            "download Content-Length exceeds max_download_bytes "
                            f"({max_download_bytes})"
                        )
                    if not collect_body:
                        return BrowserCompatibleResponse(
                            body=b"",
                            content_type=response.headers.get(
                                "content-type", "application/octet-stream"
                            ),
                        )
                    decoder = BoundedDecoder(
                        response.headers.get("content-encoding"), max_download_bytes
                    )
                    chunks: list[bytes] = []
                    for raw in response.iter_content():
                        if should_cancel and should_cancel():
                            return BrowserCompatibleResponse(
                                body=b"",
                                content_type=response.headers.get(
                                    "content-type", "application/octet-stream"
                                ),
                            )
                        chunk = decoder.feed(raw)
                        if decoder.over:
                            raise BrowserCompatibleTransportError(
                                f"download exceeds max_download_bytes ({max_download_bytes})"
                            )
                        chunks.append(chunk)
                    return BrowserCompatibleResponse(
                        body=b"".join(chunks),
                        content_type=response.headers.get(
                            "content-type", "application/octet-stream"
                        ),
                    )
                finally:
                    response.close()
    except BrowserCompatibleTransportError:
        raise
    except (curl_requests.RequestsError, OSError, ValueError) as exc:
        raise BrowserCompatibleTransportError(str(exc)) from exc
    raise BrowserCompatibleTransportError("dataset download did not produce a response")
