"""Persist extracted web-page representations for crawl fetches."""

from __future__ import annotations

import json
from dataclasses import dataclass

from backend.models.web_corpus import WebCorpus, WebCrawlFetch
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.web_corpus.extract import ExtractedPage, structured_page_payload
from backend.modules.web_corpus.fetch_content import extract_response_text, fetch_blob_key
from backend.modules.web_corpus.quality import QualityScore, score_extracted_page


@dataclass(frozen=True)
class StoredExtraction:
    page: ExtractedPage
    quality: QualityScore


def persist_extraction(
    *,
    storage: ObjectStorageBackend,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    content: bytes,
    content_type: str | None,
    source_url: str,
    focus_terms: tuple[str, ...],
) -> StoredExtraction | None:
    """Extract and persist text, markdown, structured JSON, and quality metadata."""

    page = extract_response_text(content=content, content_type=content_type)
    if page is None or not page.text:
        return None

    text_bytes = page.text.encode("utf-8")
    text_key = fetch_blob_key(corpus, fetch, "text.txt")
    storage.put(text_key, text_bytes, content_type="text/plain; charset=utf-8")
    fetch.text_blob_key = text_key
    fetch.title = page.title
    fetch.extracted_text_chars = len(page.text)

    markdown = page.markdown or page.text
    markdown_key = fetch_blob_key(corpus, fetch, "content.md")
    storage.put(
        markdown_key,
        markdown.encode("utf-8"),
        content_type="text/markdown; charset=utf-8",
    )
    fetch.markdown_blob_key = markdown_key

    structured_key = fetch_blob_key(corpus, fetch, "structured.json")
    storage.put(
        structured_key,
        json.dumps(
            structured_page_payload(page, source_url=source_url),
            ensure_ascii=True,
            sort_keys=True,
        ).encode("utf-8"),
        content_type="application/json",
    )
    fetch.structured_blob_key = structured_key

    quality = score_extracted_page(
        url=source_url,
        page=page,
        content_type=content_type,
        content_length=len(content),
        status_code=fetch.status_code,
        focus_terms=focus_terms,
    )
    fetch.quality_score = quality.score
    metadata = dict(fetch.metadata_json or {})
    metadata["quality"] = {
        "score": quality.score,
        "signals": quality.signals,
        "reasons": list(quality.reasons),
    }
    metadata["extraction"] = {
        "schema": "lodge.web_corpus.extracted_page.v1",
        "markdown_blob_key": markdown_key,
        "structured_blob_key": structured_key,
    }
    if page.full_title and page.full_title != page.title:
        metadata["full_title"] = page.full_title
        metadata["title_truncated"] = True
    if page.full_description and page.full_description != page.description:
        metadata["full_description"] = page.full_description
        metadata["description_truncated"] = True
    if page.full_canonical_url and page.full_canonical_url != page.canonical_url:
        metadata["full_canonical_url"] = page.full_canonical_url
        metadata["canonical_url_truncated"] = True
    fetch.metadata_json = metadata
    return StoredExtraction(page=page, quality=quality)


__all__ = ["StoredExtraction", "persist_extraction"]
