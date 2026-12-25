"""Tests for the arXiv connector source."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

import backend.core.connectors.sources.arxiv.storage as arxiv_storage
from backend.core.connectors.sources import SourceRegistry, SyncMode
from backend.core.connectors.sources.arxiv import (
    ARXIV_API_URL,
    ArxivConfigError,
    ArxivSource,
)
from backend.core.connectors.sources.arxiv.models import ArxivPaper
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    async_traced_peak,
    bomb_response,
)

pytestmark = pytest.mark.unit


def _feed() -> bytes:
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2401.01234v2</id>
    <updated>2024-01-03T04:05:06Z</updated>
    <published>2024-01-02T03:04:05Z</published>
    <title> Retrieval-Augmented Language Models for Research </title>
    <summary>
      This paper evaluates retrieval augmented generation for research workflows.
    </summary>
    <author><name>Ada Researcher</name></author>
    <author><name>Ben Analyst</name></author>
    <category term="cs.CL" />
    <category term="cs.IR" />
  </entry>
</feed>
"""


def _config(**overrides):
    return {
        "query": "retrieval augmented generation",
        "category": "cs.CL",
        "from_year": 2020,
        "to_year": 2026,
        "max_results": 1,
        "sort_by": "submittedDate",
        "sort_order": "descending",
        "estimated_pdf_bytes": 123456,
        **overrides,
    }


class TestArxivSource:
    def test_registered(self):
        assert SourceRegistry.get("arxiv") is ArxivSource

    def test_invalid_year_range_raises(self):
        with pytest.raises(ArxivConfigError, match="from_year"):
            ArxivSource({}, _config(from_year=2026, to_year=2020))

    def test_invalid_category_raises(self):
        with pytest.raises(ArxivConfigError, match="category"):
            ArxivSource({}, _config(category="https://example.com"))

    @pytest.mark.asyncio
    async def test_stream_lists_arxiv_pdfs_without_downloading(self, mock_httpx):
        route = mock_httpx.get(ARXIV_API_URL).mock(
            return_value=httpx.Response(200, content=_feed())
        )
        source = ArxivSource({}, _config())
        stream = source.streams()[0]

        records = [
            record async for record in stream.read_records(SyncMode.FULL_REFRESH, stream_state={})
        ]

        assert route.called
        assert len(records) == 1
        file_info = records[0].file_info
        assert file_info is not None
        assert file_info.path == "arxiv:2401.01234v2.pdf"
        assert file_info.name == (
            "2401.01234v2 - Retrieval-Augmented Language Models for Research.pdf"
        )
        assert file_info.mime_type == "application/pdf"
        assert file_info.size == 123456
        assert file_info.modified_at == datetime(2024, 1, 3, 4, 5, 6, tzinfo=timezone.utc)

    @pytest.mark.asyncio
    async def test_provider_downloads_pdf_bytes_for_listed_paper(self, mock_httpx):
        mock_httpx.get(ARXIV_API_URL).mock(return_value=httpx.Response(200, content=_feed()))
        mock_httpx.get("https://arxiv.org/pdf/2401.01234v2.pdf").mock(
            return_value=httpx.Response(
                200,
                content=b"%PDF-1.7\npaper bytes",
                headers={"content-type": "application/pdf"},
            )
        )
        source = ArxivSource({}, _config())
        files = await source.provider.list_files()

        data = await source.provider.read_file(files[0].path)

        assert data.startswith(b"%PDF-1.7")

    @pytest.mark.asyncio
    async def test_provider_rejects_non_pdf_download(self, mock_httpx):
        mock_httpx.get(ARXIV_API_URL).mock(return_value=httpx.Response(200, content=_feed()))
        mock_httpx.get("https://arxiv.org/pdf/2401.01234v2.pdf").mock(
            return_value=httpx.Response(
                200,
                content=b"<html>not a pdf</html>",
                headers={"content-type": "text/html"},
            )
        )
        source = ArxivSource({}, _config())
        files = await source.provider.list_files()

        with pytest.raises(ArxivConfigError, match="content-type"):
            await source.provider.read_file(files[0].path)


def _bomb_paper() -> ArxivPaper:
    return ArxivPaper(
        arxiv_id="2401.01234v2",
        title="Bomb",
        summary="",
        authors=(),
        categories=(),
        published=datetime(2024, 1, 2, tzinfo=timezone.utc),
        updated=datetime(2024, 1, 3, tzinfo=timezone.utc),
        pdf_url="https://arxiv.org/pdf/2401.01234v2.pdf",
        source_url="https://arxiv.org/abs/2401.01234v2",
        estimated_size=1,
    )


def _serve_pdf_requests(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    """Answer the download's network requests with ``handler``, under its own transport."""
    monkeypatch.setattr(
        arxiv_storage.httpx, "AsyncHTTPTransport", lambda *_a, **_k: httpx.MockTransport(handler)
    )


@pytest.mark.asyncio
async def test_pdf_download_refuses_a_gzip_bomb_without_decoding_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accept_encodings: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        accept_encodings.append(request.headers.get("accept-encoding"))
        return bomb_response(
            request, asynchronous=True, headers={"content-type": "application/pdf"}
        )

    cap = 1024 * 1024
    _serve_pdf_requests(monkeypatch, handler)
    monkeypatch.setattr(arxiv_storage.settings, "max_upload_bytes", cap)
    provider = ArxivSource({}, _config()).provider

    outcome, peak = await async_traced_peak(lambda: provider._download_pdf(_bomb_paper()))

    assert isinstance(outcome, ArxivConfigError)
    assert f"{cap}-byte limit" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES
    assert accept_encodings == ["gzip, deflate"]


@pytest.mark.asyncio
async def test_pdf_download_refuses_a_gzip_bomb_in_a_redirect_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".pdf"):
            return bomb_response(
                request,
                asynchronous=True,
                status_code=302,
                headers={"location": "https://arxiv.org/pdf/moved.bin"},
            )
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")

    cap = 1024 * 1024
    _serve_pdf_requests(monkeypatch, handler)
    monkeypatch.setattr(arxiv_storage.settings, "max_upload_bytes", cap)
    provider = ArxivSource({}, _config()).provider

    outcome, peak = await async_traced_peak(lambda: provider._download_pdf(_bomb_paper()))

    assert isinstance(outcome, ArxivConfigError)
    assert f"{cap}-byte limit" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES
