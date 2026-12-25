"""Process-local runner for private web-corpus crawls."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import httpx
from sqlmodel import Session

from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.web_corpus.config import CrawlConfig, CrawlResult
from backend.modules.web_corpus.crawler import WebCrawler


def run_crawl(
    *,
    session_factory: Callable[[], AbstractContextManager[Session]],
    corpus_id: uuid.UUID,
    seed_urls: list[str | dict[str, Any]] | None = None,
    config: CrawlConfig | None = None,
    storage: ObjectStorageBackend | None = None,
    client: httpx.Client | None = None,
) -> CrawlResult:
    """Run a bounded crawl using the process-local session/storage stack."""

    owns_client = client is None
    http_client = client or httpx.Client()
    try:
        with session_factory() as session:
            crawler = WebCrawler(
                session=session,
                storage=storage or get_object_storage(),
                client=http_client,
                config=config or CrawlConfig(),
            )
            return crawler.run(corpus_id=corpus_id, seed_urls=seed_urls)
    finally:
        if owns_client:
            http_client.close()
