"""The chunk list the ``entities`` asset hands its document resolver."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import col, select

from backend.core.ontology.table_prose_filter import (
    document_has_web_table,
    filter_table_like_chunks,
)
from backend.models.documents.documents import Document, DocumentChunk


@dataclass(frozen=True)
class ResolverChunks:
    """What the extractor reads for one document, and what was filtered out."""

    safe_title: str
    raw_chunks: list[dict]
    chunks: list[dict]
    table_like_chunks: list[dict]
    table_backed_source: bool


def document_chunks_for_resolver(
    session: Any,
    document_id: uuid.UUID,
    document_title: str,
) -> list[dict]:
    """Build the chunks list shape ``resolve_single_pass_document``
    expects: ``[{"chunk_id", "chunk_index", "content", "document_title",
    "document_id", "metadata_json"}, ...]``. Sorted by chunk_index so the
    extractor reads content in document order; the id, index and
    ``metadata_json.page_numbers`` let extracted evidence cite its chunk and
    page."""
    stmt = (
        select(DocumentChunk)
        .where(col(DocumentChunk.document_id) == document_id)
        .order_by(col(DocumentChunk.chunk_index).asc())
    )
    rows = list(session.execute(stmt).scalars().all())
    return [
        {
            "chunk_id": chunk.id,
            "chunk_index": chunk.chunk_index,
            "content": chunk.content,
            "document_id": str(document_id),
            "document_title": document_title,
            "metadata_json": chunk.metadata_json or {},
        }
        for chunk in rows
    ]


def resolver_chunks_for_document(session: Any, document: Document) -> ResolverChunks:
    """The prose chunks the extractor reads for ``document``.

    Shared by extraction and by accepting a held extraction, so evidence is
    cited against exactly the text the extractor was given. The title is
    CR/LF-stripped (it lands in the LLM prompt and in lineage log lines), and
    table-like chunks of a table-backed source are filtered out."""

    raw_title = document.title or document.source_path or f"document-{document.id}"
    safe_title = raw_title.replace("\n", " ").replace("\r", " ")
    table_backed_source = document_has_web_table(
        session,
        document_id=document.id,
        project_id=document.project_id,
        source_url=(document.extra_metadata or {}).get("source_url"),
    )
    raw_chunks = document_chunks_for_resolver(session, document.id, safe_title)
    chunks, table_like_chunks = filter_table_like_chunks(
        raw_chunks,
        table_backed_source=table_backed_source,
        source_title=safe_title,
    )
    return ResolverChunks(
        safe_title=safe_title,
        raw_chunks=raw_chunks,
        chunks=chunks,
        table_like_chunks=table_like_chunks,
        table_backed_source=table_backed_source,
    )


__all__ = ["ResolverChunks", "document_chunks_for_resolver", "resolver_chunks_for_document"]
