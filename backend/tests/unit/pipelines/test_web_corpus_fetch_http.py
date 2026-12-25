"""The web-corpus fetch caps the decoded body, not the compressed one."""

from __future__ import annotations

import httpx
import pytest

from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.fetch_http import fetch_with_size_limit
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit


def test_crawl_fetch_reports_a_gzip_bomb_as_too_large_without_decoding_it() -> None:
    accept_encodings: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        accept_encodings.append(request.headers.get("accept-encoding"))
        return bomb_response(request, asynchronous=False, headers={"content-type": "text/html"})

    cap = 1024 * 1024
    config = CrawlConfig(max_response_bytes=cap, extra_headers={"accept-encoding": "br"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        fetched, peak = traced_peak(
            lambda: fetch_with_size_limit(
                client=client, url="https://example.com/page", config=config
            )
        )

    assert fetched.too_large is not None
    assert fetched.too_large.bytes_seen > cap
    assert fetched.content == b""
    assert peak < PEAK_BUDGET_BYTES
    assert accept_encodings == ["gzip, deflate"]


def test_crawl_fetch_follows_a_redirect_without_decoding_its_bomb_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/page":
            return bomb_response(
                request,
                asynchronous=False,
                status_code=301,
                headers={"location": "https://example.com/moved"},
            )
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<p>moved</p>")

    config = CrawlConfig(max_response_bytes=1024 * 1024)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        fetched, peak = traced_peak(
            lambda: fetch_with_size_limit(
                client=client, url="https://example.com/page", config=config
            )
        )

    assert fetched.too_large is None
    assert fetched.content == b"<p>moved</p>"
    assert str(fetched.response.url) == "https://example.com/moved"
    assert [hop.status_code for hop in fetched.response.history] == [301]
    assert peak < PEAK_BUDGET_BYTES


def test_crawl_fetch_stops_at_the_client_redirect_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        hop = int(request.url.params.get("hop", "0"))
        return httpx.Response(302, headers={"location": f"https://example.com/loop?hop={hop + 1}"})

    with httpx.Client(transport=httpx.MockTransport(handler), max_redirects=3) as client:
        with pytest.raises(httpx.TooManyRedirects):
            fetch_with_size_limit(
                client=client, url="https://example.com/loop", config=CrawlConfig()
            )
