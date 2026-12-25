"""Document materialization helpers for web corpus sync."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.models.web_corpus import WebCorpus, WebCrawlFetch
from backend.modules.object_storage.base import (
    ObjectNotFoundError,
    ObjectStorageBackend,
    ObjectStorageError,
)
from backend.modules.web_corpus.extract import (
    ExtractedElement,
    ExtractedPage,
    structured_page_payload,
)
from backend.modules.web_corpus.extraction_store import persist_extraction
from backend.modules.web_corpus.quality import score_extracted_page
from backend.modules.web_corpus.text_cleaning import strip_nul_json, strip_nul_text

DOCUMENT_MIME_TYPE = "text/markdown"
DEFAULT_CHUNK_CHARS = 6_000


@dataclass(frozen=True)
class LoadedWebPage:
    markdown: str
    structured: dict[str, Any]
    quality_score: float


def load_or_extract_page(
    *,
    storage: ObjectStorageBackend,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    focus_terms: tuple[str, ...],
    force_refresh: bool = False,
) -> LoadedWebPage | None:
    if (
        not force_refresh
        and fetch.markdown_blob_key
        and fetch.structured_blob_key
        and fetch.quality_score is not None
    ):
        return LoadedWebPage(
            markdown=strip_nul_text(
                storage.get(fetch.markdown_blob_key).decode("utf-8", errors="replace")
            ),
            structured=strip_nul_json(
                json.loads(storage.get(fetch.structured_blob_key).decode("utf-8"))
            ),
            quality_score=fetch.quality_score,
        )

    content = _read_fetch_content(storage, fetch)
    if content is None:
        return None
    stored = persist_extraction(
        storage=storage,
        corpus=corpus,
        fetch=fetch,
        content=content,
        content_type=fetch.content_type,
        source_url=fetch.final_url or fetch.requested_url,
        focus_terms=focus_terms,
    )
    if stored is not None:
        return LoadedWebPage(
            markdown=strip_nul_text(stored.page.markdown or stored.page.text),
            structured=strip_nul_json(
                structured_page_payload(stored.page, source_url=fetch.final_url)
            ),
            quality_score=stored.quality.score,
        )

    text = strip_nul_text(content.decode("utf-8", errors="replace"))
    if not text.strip():
        return None
    page = ExtractedPage(
        title=fetch.title,
        text=text,
        links=(),
        markdown=text,
        structured_elements=(
            ExtractedElement(
                element_id="web-0",
                element_index=0,
                element_type="NarrativeText",
                text=text,
            ),
        ),
    )
    quality = score_extracted_page(
        url=fetch.final_url or fetch.requested_url,
        page=page,
        content_type=fetch.content_type,
        content_length=len(content),
        status_code=fetch.status_code,
        focus_terms=focus_terms,
    )
    fetch.quality_score = quality.score
    return LoadedWebPage(
        markdown=text,
        structured=structured_page_payload(page, source_url=fetch.final_url),
        quality_score=quality.score,
    )


def create_document_asset(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    page: LoadedWebPage,
    chunk_chars: int,
) -> Document:
    markdown = strip_nul_text(page.markdown)
    structured = strip_nul_json(page.structured)
    title = _document_title(fetch, structured)
    document = Document(
        tenant_id=corpus.tenant_id,
        project_id=corpus.project_id,
        title=title,
        source_path=(fetch.final_url or fetch.requested_url)[:2048],
        mime_type=DOCUMENT_MIME_TYPE,
        kind="text",
        content_hash=fetch.content_hash,
        processing_status="processed",
        extra_metadata={
            "source": "web_corpus",
            "web_corpus_id": str(corpus.id),
            "web_crawl_fetch_id": str(fetch.id),
            "web_crawl_url_id": str(fetch.url_id),
            "source_url": fetch.requested_url,
            "final_url": fetch.final_url,
            "raw_blob_key": fetch.raw_blob_key,
            "text_blob_key": fetch.text_blob_key,
            "markdown_blob_key": fetch.markdown_blob_key,
            "structured_blob_key": fetch.structured_blob_key,
            "quality_score": page.quality_score,
            "extraction_schema": structured.get("schema"),
        },
    )
    document.original_blob_key = f"documents/{corpus.project_id}/{document.id}.bin"
    storage.put(
        document.original_blob_key,
        markdown.encode("utf-8"),
        content_type="text/markdown; charset=utf-8",
    )
    session.add(document)
    session.flush()

    _write_elements(session, corpus=corpus, document=document, structured=structured)
    chunks = _chunk_markdown(markdown, chunk_chars=chunk_chars)
    for index, chunk in enumerate(chunks):
        session.add(
            DocumentChunk(
                tenant_id=corpus.tenant_id,
                document_id=document.id,
                chunk_index=index,
                content=chunk,
                token_count=_estimate_tokens(chunk),
                metadata_json={
                    "source": "web_corpus",
                    "web_crawl_fetch_id": str(fetch.id),
                    "quality_score": page.quality_score,
                },
            )
        )
    document.chunk_count = len(chunks)
    session.add(document)
    session.flush()
    return document


def _read_fetch_content(storage: ObjectStorageBackend, fetch: WebCrawlFetch) -> bytes | None:
    key = fetch.raw_blob_key or fetch.text_blob_key
    if not key:
        return None
    try:
        return storage.get(key)
    except (ObjectNotFoundError, ObjectStorageError):
        return None


def _write_elements(
    session: Session,
    *,
    corpus: WebCorpus,
    document: Document,
    structured: dict[str, Any],
) -> None:
    elements = structured.get("elements")
    if not isinstance(elements, list):
        return
    for index, element in enumerate(elements[:5_000]):
        if not isinstance(element, dict):
            continue
        text = strip_nul_text(str(element.get("text") or "")).strip()
        if not text:
            continue
        raw_metadata = element.get("metadata")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        raw_text_as_html = element.get("text_as_html")
        text_as_html = (
            strip_nul_text(raw_text_as_html) if isinstance(raw_text_as_html, str) else None
        )
        session.add(
            DocumentElement(
                tenant_id=corpus.tenant_id,
                document_id=document.id,
                element_index=index,
                element_id=str(element.get("element_id") or f"web-{index}")[:256],
                element_type=str(element.get("element_type") or "NarrativeText")[:128],
                text=text,
                text_as_html=text_as_html,
                section_path=_string_list(element.get("section_path")),
                metadata_json={**metadata, "source": "web_corpus"},
            )
        )


def _chunk_markdown(markdown: str, *, chunk_chars: int) -> list[str]:
    paragraphs = [part.strip() for part in markdown.split("\n\n") if part.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for paragraph in paragraphs:
        if len(paragraph) > chunk_chars:
            if current:
                chunks.append("\n\n".join(current))
                current = []
                current_len = 0
            for start in range(0, len(paragraph), chunk_chars):
                chunk = paragraph[start : start + chunk_chars].strip()
                if chunk:
                    chunks.append(chunk)
            continue
        next_len = current_len + len(paragraph) + (2 if current else 0)
        if current and next_len > chunk_chars:
            chunks.append("\n\n".join(current))
            current = [paragraph]
            current_len = len(paragraph)
        else:
            current.append(paragraph)
            current_len = next_len
    if current:
        chunks.append("\n\n".join(current))
    return chunks or ([markdown.strip()] if markdown.strip() else [])


def _document_title(fetch: WebCrawlFetch, structured: dict[str, Any]) -> str:
    title = fetch.title or structured.get("title") or fetch.final_url or fetch.requested_url
    return strip_nul_text(" ".join(str(title).split()))[:1024] or "Untitled web page"


def _estimate_tokens(text: str) -> int:
    return max(1, len(text.split()))


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [strip_nul_text(str(item))[:256] for item in value if str(item).strip()]


__all__ = [
    "DEFAULT_CHUNK_CHARS",
    "DOCUMENT_MIME_TYPE",
    "LoadedWebPage",
    "create_document_asset",
    "load_or_extract_page",
]
