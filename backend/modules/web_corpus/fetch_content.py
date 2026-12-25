"""Response content helpers for private web-corpus fetches."""

from __future__ import annotations

import httpx

from backend.models.web_corpus import WebCorpus, WebCrawlFetch
from backend.modules.web_corpus.extract import (
    ExtractedElement,
    ExtractedPage,
    extract_html,
    looks_extractable_text,
    looks_html,
)
from backend.modules.web_corpus.feeds import extract_feed
from backend.modules.web_corpus.sitemaps import extract_sitemap


def extract_response_text(content: bytes, content_type: str | None) -> ExtractedPage | None:
    feed = extract_feed(content, content_type)
    if feed is not None:
        return feed
    sitemap = extract_sitemap(content, content_type)
    if sitemap is not None:
        return sitemap
    if not looks_extractable_text(content_type):
        return None
    if looks_html(content_type):
        return extract_html(content)
    text = content.decode("utf-8", errors="replace")
    return ExtractedPage(
        title=None,
        text=text,
        links=(),
        markdown=text,
        structured_elements=(
            ExtractedElement(
                element_id="web-0",
                element_index=0,
                element_type="NarrativeText",
                text=text[:2_000_000],
            ),
        )
        if text.strip()
        else (),
    )


def safe_headers(headers: httpx.Headers) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in headers.items():
        lowered = key.lower()
        if lowered in {"set-cookie", "authorization", "proxy-authorization"}:
            continue
        out[key[:128]] = value[:2048]
    return out


def fetch_blob_key(corpus: WebCorpus, fetch: WebCrawlFetch, filename: str) -> str:
    return f"web-corpus/{corpus.project_id}/{corpus.id}/fetches/{fetch.id}/{filename}"
