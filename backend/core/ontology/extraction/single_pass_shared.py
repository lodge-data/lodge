"""Shared types + leaf helpers for the single-pass extractor.

Split out of ``single_pass.py`` so the entity-binding, relationship, and
orchestration submodules can depend on these without importing the facade
module itself (avoids a circular import).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity

# Provenance stamped on the raw observations + projection runs this extractor writes.
SINGLE_PASS_EXTRACTOR_KIND = "single_pass_open_vocab"


@dataclass
class _BoundEntity:
    """An extracted record that bound to a defined type and was persisted."""

    entity: Entity
    entity_type: str


@dataclass
class DocumentEntityResult:
    """Outcome of persisting one document's extracted entities."""

    # record_id (the extractor's per-document id, e.g. "r1") -> persisted entity.
    bound_by_record_id: dict[str, _BoundEntity] = field(default_factory=dict)
    entities_created: int = 0
    # Bound to an EXISTING entity: same-document exact-name reuse, a replayed
    # contribution, or a hard-identifier merge target.
    entities_merged: int = 0
    entities_unresolved: int = 0
    # Records that bound to a defined type outside the source contract's
    # allowed entity types, verbatim, parked as raw observations by the caller.
    out_of_scope: list[dict[str, Any]] = field(default_factory=list)

    @property
    def entities_bound(self) -> int:
        return self.entities_created + self.entities_merged


def normalized_type_scope(types: tuple[str, ...] | None) -> frozenset[str]:
    """A contract's allowed type names, lowercased; empty means unrestricted
    (as does the ``*`` wildcard)."""

    scope = frozenset(value for item in types or () if (value := str(item or "").strip().lower()))
    return frozenset() if "*" in scope else scope


def _entity_context(record: Any) -> str:
    """A short evidence string for an extracted record: its salient context cues
    plus the verbatim windows of its mentions."""

    parts: list[str] = [str(c) for c in (getattr(record, "salient_context", None) or [])]
    for mention in getattr(record, "mentions", None) or []:
        text = getattr(mention, "context", None)
        if text:
            parts.append(str(text))
    return " | ".join(p for p in parts if p.strip())[:2000]


def _document_source_header(session: Session, document_id: uuid.UUID) -> str:
    """Source identity lines fed to the extractor above the document body.

    The title and source URL anchor extraction (which diocese a parish page
    belongs to, same-name disambiguation) and feed salient_context - cues the
    body text often never repeats. CR/LF-stripped: these lines land in the
    LLM prompt verbatim."""

    from backend.models.documents.documents import Document
    from backend.modules.ontology.foundry.records import format_source_header

    document = session.get(Document, document_id)
    if document is None:
        return ""
    source_url = str((document.extra_metadata or {}).get("source_url") or "").strip()
    if not source_url and str(document.source_path or "").startswith(("http://", "https://")):
        source_url = str(document.source_path).strip()
    return format_source_header(document.title, source_url)


#: Separator between chunk contents in the assembled document text.
CHUNK_SEPARATOR = "\n\n"


@dataclass(frozen=True)
class AssembledChunk:
    """One chunk's place in the assembled document text.

    ``start`` is the chunk's offset in :attr:`AssembledDocument.text`;
    ``page_numbers`` comes from the chunk's ``metadata_json.page_numbers``
    (empty when the source has no pages, e.g. plain text)."""

    chunk_id: uuid.UUID | None
    chunk_index: int | None
    start: int
    content: str
    page_numbers: tuple[int, ...]

    @property
    def end(self) -> int:
        return self.start + len(self.content)


@dataclass(frozen=True)
class AssembledDocument:
    """The text the extractor reads plus where each chunk sits in it."""

    text: str
    chunks: tuple[AssembledChunk, ...]


def _optional_uuid(value: Any) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _chunk_page_numbers(chunk: dict[str, Any]) -> tuple[int, ...]:
    metadata = chunk.get("metadata_json")
    raw = metadata.get("page_numbers") if isinstance(metadata, dict) else None
    if not isinstance(raw, list):
        return ()
    pages: list[int] = []
    for value in raw:
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            if value not in pages:
                pages.append(value)
    return tuple(pages)


def assemble_document_text(chunks: list[dict[str, Any]]) -> AssembledDocument:
    """Concatenate ordered chunk contents into the document text the extractor
    reads (foundry consolidates within-document coreference, so it sees the whole
    document, not isolated chunks), keeping each chunk's id, index, pages and
    offset so extracted evidence can be cited back to its chunk and page."""

    parts: list[str] = []
    placed: list[AssembledChunk] = []
    cursor = 0
    for position, chunk in enumerate(chunks):
        if position:
            parts.append(CHUNK_SEPARATOR)
            cursor += len(CHUNK_SEPARATOR)
        content = str(chunk.get("content") or "")
        raw_index = chunk.get("chunk_index")
        placed.append(
            AssembledChunk(
                chunk_id=_optional_uuid(chunk.get("chunk_id")),
                chunk_index=(
                    raw_index
                    if isinstance(raw_index, int) and not isinstance(raw_index, bool)
                    else None
                ),
                start=cursor,
                content=content,
                page_numbers=_chunk_page_numbers(chunk),
            )
        )
        parts.append(content)
        cursor += len(content)
    return AssembledDocument(text="".join(parts), chunks=tuple(placed))


__all__ = [
    "CHUNK_SEPARATOR",
    "SINGLE_PASS_EXTRACTOR_KIND",
    "AssembledChunk",
    "AssembledDocument",
    "_BoundEntity",
    "DocumentEntityResult",
    "_entity_context",
    "normalized_type_scope",
    "_document_source_header",
    "assemble_document_text",
]
