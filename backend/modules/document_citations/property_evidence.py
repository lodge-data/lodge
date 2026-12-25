"""Check a cited document passage before it backs an entity property value.

A value asserted from a document names the document, the page and the exact
quote. The quote must occur on that page (see
:mod:`backend.modules.document_citations.verification` for the matching rules);
otherwise nothing is written. A verified quote is pinned to the parsed elements
it matched and to the chunk that holds them, so the value's provenance and its
citation name the document, page, chunk, passage offsets and the stored
verification result.

Callers own access control: pass a document the caller may read the content of.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from lodge_verbatim import QuoteSearcher
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document, DocumentChunk
from backend.modules.assets import AssetKind
from backend.modules.document_citations.verification import (
    DocumentQuoteVerifier,
    QuoteVerification,
)

#: Version of the stored verification record, so a reader can tell how it was made.
EVIDENCE_VERIFICATION_SCHEMA = "lodge.property-quote-verification.v1"


class EvidenceRejected(ValueError):
    """The cited passage does not back the value: the quote is not on the page,
    or the named chunk does not hold it."""

    def __init__(self, message: str, verification: QuoteVerification) -> None:
        super().__init__(message)
        self.verification = verification


@dataclass(frozen=True)
class PropertyDocumentEvidence:
    """A verified passage, ready to be stored as a value's provenance and citation."""

    document_id: uuid.UUID
    document_title: str
    page_number: int
    chunk_id: uuid.UUID | None
    quote: str
    verification: dict[str, Any]
    source_locator: dict[str, Any]

    def citation_text(self) -> str:
        """The citation in words, for history rows that keep evidence as text."""

        return f'Page {self.page_number} of "{self.document_title}": "{self.quote}"'

    def provenance_source(self) -> dict[str, Any]:
        """The value's provenance source fields: the document, at the passage."""

        return {
            "source_kind": AssetKind.DOCUMENT,
            "source_id": self.document_id,
            "source_locator": self.source_locator,
            "document_id": self.document_id,
            "document_chunk_id": self.chunk_id,
            "quote": self.quote,
            "quote_verification": self.verification,
        }

    def as_citation(self) -> dict[str, Any]:
        """The citation as the write returns it, the shape provenance reads use."""

        return {
            "document_id": str(self.document_id),
            "document_title": self.document_title,
            "page_number": self.page_number,
            "chunk_id": str(self.chunk_id) if self.chunk_id else None,
            "quote": self.quote,
            "verification": self.verification,
        }


def verify_property_evidence(
    session: Session,
    *,
    document: Document,
    page_number: int,
    quote: str,
    chunk_id: uuid.UUID | None = None,
) -> PropertyDocumentEvidence:
    """Verify ``quote`` on ``page_number`` of ``document`` and pin it to a chunk.

    Raises :class:`EvidenceRejected` when the quote is not on the page or the
    named chunk does not hold it, and
    :class:`~backend.modules.document_citations.verification.CitationInputError`
    for an empty or overlong quote.
    """

    verifier = DocumentQuoteVerifier(session, document)
    verification = verifier.verify(quote=quote, page_number=page_number)
    if not verification.verified or verification.match is None:
        raise EvidenceRejected(
            verification.detail or "the quote does not occur on the cited page",
            verification,
        )
    match = verification.match
    element_ids = [str(element_id) for element_id in match.get("element_ids") or []]
    if chunk_id is None:
        chunk = _first_chunk_holding(session, document, element_ids)
    else:
        chunk = session.get(DocumentChunk, chunk_id)
        if chunk is None or chunk.document_id != document.id:
            raise EvidenceRejected("the document has no such chunk", verification)
        if not _chunk_holds(chunk, element_ids, quote):
            raise EvidenceRejected("the named chunk does not hold the quoted passage", verification)
    locator: dict[str, Any] = {
        "page_number": page_number,
        "start_offset": match["start_offset"],
        "end_offset": match["end_offset"],
    }
    if match.get("element_id"):
        locator["element_id"] = str(match["element_id"])
    if chunk is not None:
        locator["chunk_id"] = str(chunk.id)
        locator["chunk_index"] = chunk.chunk_index
    # Where the passage is lives in the locator; this records the check itself.
    stored = {
        "schema": EVIDENCE_VERIFICATION_SCHEMA,
        "status": verification.status,
        "verified_at": datetime.now(UTC).isoformat(),
        "element_ids": element_ids,
        "hyphenation": match.get("hyphenation"),
    }
    return PropertyDocumentEvidence(
        document_id=document.id,
        document_title=document.title,
        page_number=page_number,
        chunk_id=chunk.id if chunk is not None else None,
        quote=quote,
        verification=stored,
        source_locator=locator,
    )


def _chunk_holds(chunk: DocumentChunk, element_ids: list[str], quote: str) -> bool:
    """Whether a named chunk holds the matched passage: one of its elements, or
    the quote itself in its text."""

    held = {str(item) for item in (chunk.metadata_json or {}).get("element_ids") or []}
    return bool(held.intersection(element_ids)) or (
        QuoteSearcher(chunk.content or "").find(quote) is not None
    )


def _first_chunk_holding(
    session: Session, document: Document, element_ids: list[str]
) -> DocumentChunk | None:
    """The first chunk (by index) holding the first matched element. A document
    whose chunks record no element ids has no such chunk, and None says so."""

    if not element_ids:
        return None
    return session.exec(
        select(DocumentChunk)
        .where(col(DocumentChunk.document_id) == document.id)
        .where(col(DocumentChunk.metadata_json).contains({"element_ids": [element_ids[0]]}))
        .order_by(col(DocumentChunk.chunk_index))
        .limit(1)
    ).first()


__all__ = [
    "EVIDENCE_VERIFICATION_SCHEMA",
    "EvidenceRejected",
    "PropertyDocumentEvidence",
    "verify_property_evidence",
]
