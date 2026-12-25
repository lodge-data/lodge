"""Chunk-and-merge document extraction (program doc 7E).

Token-count first: documents under budget take the existing single-call
path unchanged. Over budget, the document is chunked and each chunk
after the first carries the entity roster discovered so far into its
prompt — "these entities already exist, reuse them, only add new ones" —
so cross-chunk coreference survives. A final merge pass folds any
duplicates the chunks minted independently. The roster prefix is the
same shape every chunk, so prompt caching makes continuation chunks
mostly cache reads.
"""

from __future__ import annotations

from typing import Any, Callable

from backend.modules.ontology.foundry.chunking import (
    DEFAULT_MAX_CHUNK_TOKENS,
    TokenCounter,
    chunk_document,
)
from backend.modules.ontology.foundry.extractor import extract_document
from backend.modules.ontology.foundry.merge import merge_chunk_extractions
from backend.modules.ontology.foundry.records import (
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
    EntityRecord,
)
from backend.modules.ontology.foundry.records_schema import roster_record_id


def _roster_note(records: list[EntityRecord]) -> str:
    if not records:
        return ""
    lines = [
        f"- {roster_record_id(record.canonical_name)}: {record.canonical_name} "
        f"(aliases: {', '.join(record.aliases) or 'none'})"
        for record in records[:200]
    ]
    return (
        "\n\nEntities already identified earlier in this document — reuse "
        "them (do not duplicate); only add entities not listed. To relate one, "
        "cite the id shown before its name:\n" + "\n".join(lines)
    )


def extract_document_chunked(
    client: Any,
    count_tokens: TokenCounter,
    *,
    model: str,
    document_id: str,
    text: str,
    provider: str,
    use_response_schema: bool = False,
    max_chunk_tokens: int = DEFAULT_MAX_CHUNK_TOKENS,
    source_header: str = "",
    on_progress: Callable[[int, int, int], None] | None = None,
    type_scope: dict[str, list[dict[str, Any]]] | None = None,
) -> DocumentExtraction:
    """Extract a document, chunking and merging only when it exceeds budget."""

    chunks = chunk_document(text, count_tokens, max_chunk_tokens=max_chunk_tokens)
    if on_progress is not None:
        on_progress(0, len(chunks), 0)
    if len(chunks) == 1:
        extraction = extract_document(
            client,
            model=model,
            document_id=document_id,
            text=text,
            provider=provider,
            use_response_schema=use_response_schema,
            max_document_chars=len(text) + 1,  # already within token budget
            source_header=source_header,
            type_scope=type_scope,
        )
        if on_progress is not None:
            on_progress(1, 1, len(extraction.records))
        return extraction

    extractor = {
        "provider": provider,
        "model": model,
        "prompt_version": ENTITY_RECORD_PROMPT_VERSION + (".scoped-v1" if type_scope else ""),
        "chunks": str(len(chunks)),
    }
    chunk_extractions: list[DocumentExtraction] = []
    roster: list[EntityRecord] = []
    for chunk in chunks:
        chunk_text = chunk.text + _roster_note(roster)
        extraction = extract_document(
            client,
            model=model,
            document_id=f"{document_id}#chunk{chunk.index}",
            text=chunk_text,
            provider=provider,
            use_response_schema=use_response_schema,
            max_document_chars=len(chunk_text) + 1,
            source_header=source_header,
            type_scope=type_scope,
            roster_record_ids=frozenset(
                roster_record_id(record.canonical_name) for record in roster
            ),
        )
        chunk_extractions.append(extraction)
        # Grow the roster with newly named entities for the next chunk.
        known = {record.canonical_name.lower() for record in roster}
        for record in extraction.records:
            if record.canonical_name.lower() not in known:
                known.add(record.canonical_name.lower())
                roster.append(record)
        if on_progress is not None:
            on_progress(len(chunk_extractions), len(chunks), len(roster))
    return merge_chunk_extractions(document_id, chunk_extractions, extractor=extractor)


__all__ = ["extract_document_chunked"]
