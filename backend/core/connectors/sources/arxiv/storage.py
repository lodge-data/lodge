"""StorageProvider facade for arXiv search results and PDFs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

import httpx

from backend.config import settings
from backend.core.connectors.sources.arxiv.config import (
    ARXIV_API_URL,
    MAX_FEED_BYTES,
    PDF_MIME_TYPE,
    ArxivConfigError,
    _api_params,
    _normalize_config,
    _user_agent,
)
from backend.core.connectors.sources.arxiv.feed import _parse_feed
from backend.core.connectors.sources.arxiv.models import ArxivPaper
from backend.core.connectors.sources.http_retry import (
    async_httpx_request_with_retries,
    async_httpx_stream_request_with_retries,
)
from backend.core.io.http_body import (
    AsyncBoundedBodyTransport,
    BodyTooLargeError,
    aread_bounded_body,
    bounded_request_headers,
)
from backend.core.storage.base import FileInfo, StorageProvider


class ArxivStorageProvider(StorageProvider):
    """StorageProvider facade over arXiv search results and PDFs."""

    def __init__(self, *, config: dict[str, Any]) -> None:
        self._config = _normalize_config(config)
        self._papers_by_path: dict[str, ArxivPaper] = {}

    async def list_files(
        self,
        prefix: str = "",
        extensions: Optional[list[str]] = None,
    ) -> list[FileInfo]:
        del prefix
        if extensions and ".pdf" not in {ext.lower() for ext in extensions}:
            return []

        papers = await self._search()
        self._papers_by_path = {paper.path: paper for paper in papers}
        return [
            FileInfo(
                path=paper.path,
                name=paper.filename,
                size=paper.estimated_size,
                modified_at=paper.updated,
                mime_type=PDF_MIME_TYPE,
                content_hash=None,
            )
            for paper in papers
        ]

    async def read_file(self, path: str) -> bytes:
        paper = self._papers_by_path.get(path)
        if paper is None:
            papers = await self._search()
            self._papers_by_path = {p.path: p for p in papers}
            paper = self._papers_by_path.get(path)
        if paper is None:
            raise FileNotFoundError(f"arXiv paper not found for path {path!r}")
        return await self._download_pdf(paper)

    async def write_file(self, path: str, data: bytes) -> FileInfo:
        del path, data
        raise NotImplementedError("arXiv connector is read-only")

    async def delete_file(self, path: str) -> bool:
        del path
        raise NotImplementedError("arXiv connector is read-only")

    async def list_changes_since(
        self,
        since: datetime,
        prefix: str = "",
    ) -> list[FileInfo]:
        del since
        return await self.list_files(prefix=prefix)

    async def _search(self) -> list[ArxivPaper]:
        headers = {"User-Agent": _user_agent(self._config)}
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
            response = await async_httpx_request_with_retries(
                client,
                "GET",
                ARXIV_API_URL,
                params=_api_params(self._config),
            )
            response.raise_for_status()
            if len(response.content) > MAX_FEED_BYTES:
                raise ArxivConfigError("arXiv API response exceeded preview size limit")
            return _parse_feed(response.content, estimated_size=self._config["estimated_pdf_bytes"])

    async def _download_pdf(self, paper: ArxivPaper) -> bytes:
        headers = {"User-Agent": _user_agent(self._config)}
        max_bytes = settings.max_upload_bytes
        # The bounded transport caps every hop, not only the last: following a
        # redirect, httpx reads the 3xx body in full before this code sees it.
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(90.0, connect=20.0),
                headers=headers,
                follow_redirects=True,
                transport=AsyncBoundedBodyTransport(max_bytes),
            ) as client:
                response = await async_httpx_stream_request_with_retries(
                    client, "GET", paper.pdf_url, headers=bounded_request_headers()
                )
                try:
                    _check_pdf_headers(response, max_bytes)
                    data = await aread_bounded_body(response, max_bytes)
                finally:
                    await response.aclose()
        except BodyTooLargeError as exc:
            raise ArxivConfigError(
                f"arXiv PDF is too large (over the {max_bytes}-byte limit)"
            ) from exc
        if not data.startswith(b"%PDF"):
            raise ArxivConfigError("arXiv PDF response did not start with a PDF header")
        return data


def _check_pdf_headers(response: httpx.Response, max_bytes: int) -> None:
    """Refuse a PDF response by its status, type, or declared length before reading it."""
    response.raise_for_status()
    content_type = response.headers.get("content-type", "")
    if "pdf" not in content_type.lower():
        raise ArxivConfigError(
            f"arXiv PDF endpoint returned unexpected content-type {content_type!r}"
        )
    content_length = response.headers.get("content-length")
    if not content_length:
        return
    try:
        declared_length = int(content_length)
    except ValueError:
        return
    if declared_length > max_bytes:
        raise ArxivConfigError(
            f"arXiv PDF is too large ({declared_length} bytes, limit {max_bytes})"
        )
