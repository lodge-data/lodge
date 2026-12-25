"""Check that a cited quote appears verbatim on the cited document page.

Matching uses :func:`lodge_verbatim.find_quote`, whose
package documents the normalisation (whitespace, quote marks, dashes,
ligatures, soft hyphens and line-break hyphenation). Case, digits, words and
word order must match exactly.

A citation names a page (``page_number``) or a chunk (``chunk_id`` or
``chunk_index``). A page is checked against its assembled element text (see
:mod:`backend.modules.document_citations.page_text`); a chunk against the chunk
content. On a mismatch the result lists the other pages where the quote does
occur, so a citation to the wrong page is distinguishable from a quote the
document never contains.

Callers own access control: pass a document the caller may read.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from lodge_verbatim import (
    PreparedQuote,
    QuoteSearcher,
    normalize_quote_text,
    prepare_quote,
)
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document, DocumentChunk
from backend.modules.document_citations.page_text import (
    PageText,
    iter_document_pages,
    load_page_text,
)

#: Longest quote accepted, in characters. A citation quotes a passage, not a
#: document; longer input is refused rather than cut.
MAX_QUOTE_CHARS = 4000
#: Characters of page text the "where else does it occur" search reads per
#: verification. Past it the search stops and says so (``search_truncated``).
FOUND_ON_PAGES_CHAR_BUDGET = 2_000_000

VerificationStatus = Literal[
    "verified",
    "mismatch",
    "page_not_found",
    "chunk_not_found",
    "invalid_citation",
]


class CitationInputError(ValueError):
    """The citation itself is malformed (empty or overlong quote, no locator)."""


@dataclass
class QuoteVerification:
    status: VerificationStatus
    document_id: uuid.UUID
    page_number: int | None = None
    chunk_id: uuid.UUID | None = None
    chunk_index: int | None = None
    match: dict[str, Any] | None = None
    found_on_pages: list[int] = field(default_factory=list)
    #: True when the other-pages search hit its budget before the last page,
    #: so ``found_on_pages`` may be incomplete.
    search_truncated: bool = False
    detail: str | None = None

    @property
    def verified(self) -> bool:
        return self.status == "verified"

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "verified": self.verified,
            "document_id": str(self.document_id),
            "page_number": self.page_number,
            "chunk_id": str(self.chunk_id) if self.chunk_id is not None else None,
            "chunk_index": self.chunk_index,
            "match": self.match,
            "found_on_pages": list(self.found_on_pages),
            "search_truncated": self.search_truncated,
            "detail": self.detail,
        }


def validate_quote(quote: Any) -> str:
    """The quote as a string, refusing empty and overlong input."""

    if not isinstance(quote, str):
        raise CitationInputError("quote must be a string")
    if len(quote) > MAX_QUOTE_CHARS:
        raise CitationInputError(
            f"quote is {len(quote)} characters; the maximum is {MAX_QUOTE_CHARS}"
        )
    if not normalize_quote_text(quote).text:
        raise CitationInputError("quote is empty")
    return quote


def _page_match(
    page: PageText, searcher: QuoteSearcher, quote: PreparedQuote
) -> dict[str, Any] | None:
    found = searcher.find(quote)
    if found is None:
        return None
    overlapping = page.elements_overlapping(found.start, found.end)
    match: dict[str, Any] = {
        "source": "page",
        "start_offset": found.start,
        "end_offset": found.end,
        "matched_text": page.text[found.start : found.end],
        "hyphenation": found.hyphenation,
        "element_ids": [span.element_id for span in overlapping],
        "element_id": None,
        "element_start_offset": None,
        "element_end_offset": None,
    }
    if len(overlapping) == 1:
        span = overlapping[0]
        match["element_id"] = span.element_id
        match["element_start_offset"] = max(found.start, span.start) - span.start
        match["element_end_offset"] = min(found.end, span.end) - span.start
    return match


class DocumentQuoteVerifier:
    """Verifies quotes against one document, loading each page at most once.

    One instance per document per batch: a run with many citations into the
    same document reads each cited page once, not once per citation.
    ``chars_loaded`` counts the page and chunk text read, for callers that
    budget a batch.
    """

    def __init__(self, session: Session, document: Document) -> None:
        self._session = session
        self._document = document
        self._pages: dict[int, PageText | None] = {}
        self._searchers: dict[int, QuoteSearcher] = {}
        self.chars_loaded = 0

    def _searcher(self, page: PageText) -> QuoteSearcher:
        searcher = self._searchers.get(page.page_number)
        if searcher is None:
            searcher = QuoteSearcher(page.text)
            self._searchers[page.page_number] = searcher
        return searcher

    def _page(self, page_number: int) -> PageText | None:
        if page_number not in self._pages:
            page = load_page_text(
                self._session, document_id=self._document.id, page_number=page_number
            )
            self._pages[page_number] = page
            self.chars_loaded += len(page.text) if page is not None else 0
        return self._pages[page_number]

    def _pages_containing(
        self, quote: PreparedQuote, *, exclude: int | None
    ) -> tuple[list[int], bool]:
        """Pages (other than ``exclude``) where the quote occurs, reading at
        most ``FOUND_ON_PAGES_CHAR_BUDGET`` characters; the flag says whether
        the budget stopped the search early."""

        found: list[int] = []
        read = 0
        for page in iter_document_pages(self._session, document_id=self._document.id):
            if read >= FOUND_ON_PAGES_CHAR_BUDGET:
                return found, True
            read += len(page.text)
            if page.page_number == exclude:
                continue
            searcher = self._searchers.get(page.page_number) or QuoteSearcher(page.text)
            if searcher.find(quote) is not None:
                found.append(page.page_number)
        return found, False

    def _chunk(self, chunk_id: uuid.UUID | None, chunk_index: int | None) -> DocumentChunk | None:
        statement = select(DocumentChunk).where(col(DocumentChunk.document_id) == self._document.id)
        if chunk_id is not None:
            statement = statement.where(col(DocumentChunk.id) == chunk_id)
        else:
            statement = statement.where(col(DocumentChunk.chunk_index) == chunk_index)
        chunk = self._session.exec(statement).first()
        self.chars_loaded += len(chunk.content or "") if chunk is not None else 0
        return chunk

    def verify(
        self,
        *,
        quote: str,
        page_number: int | None = None,
        chunk_id: uuid.UUID | None = None,
        chunk_index: int | None = None,
        search_other_pages: bool = True,
    ) -> QuoteVerification:
        """Check one citation. ``search_other_pages=False`` skips the
        where-else search on a miss (batch callers budget their work)."""

        prepared = prepare_quote(validate_quote(quote))
        if page_number is None and chunk_id is None and chunk_index is None:
            raise CitationInputError("a citation needs page_number, chunk_id or chunk_index")
        result = QuoteVerification(
            status="mismatch",
            document_id=self._document.id,
            page_number=page_number,
            chunk_id=chunk_id,
            chunk_index=chunk_index,
        )
        if page_number is not None:
            page = self._page(page_number)
            if page is None:
                result.status = "page_not_found"
                result.detail = f"the document has no parsed text on page {page_number}"
            else:
                result.match = _page_match(page, self._searcher(page), prepared)
        else:
            chunk = self._chunk(chunk_id, chunk_index)
            if chunk is None:
                result.status = "chunk_not_found"
                result.detail = "the document has no such chunk"
            else:
                result.chunk_id = chunk.id
                result.chunk_index = chunk.chunk_index
                content = chunk.content or ""
                found = QuoteSearcher(content).find(prepared)
                if found is not None:
                    result.match = {
                        "source": "chunk",
                        "start_offset": found.start,
                        "end_offset": found.end,
                        "matched_text": content[found.start : found.end],
                        "hyphenation": found.hyphenation,
                    }
        if result.match is not None:
            result.status = "verified"
            return result
        if search_other_pages:
            result.found_on_pages, result.search_truncated = self._pages_containing(
                prepared, exclude=page_number
            )
        if result.status == "mismatch":
            result.detail = (
                "the quote occurs on page(s) "
                + ", ".join(str(page) for page in result.found_on_pages)
                + " instead"
                if result.found_on_pages
                else "the quote does not occur at the cited location"
            )
        return result


def verify_document_quote(
    session: Session,
    *,
    document: Document,
    quote: str,
    page_number: int | None = None,
    chunk_id: uuid.UUID | None = None,
    chunk_index: int | None = None,
) -> QuoteVerification:
    """Verify one quote against one page or chunk of ``document``."""

    return DocumentQuoteVerifier(session, document).verify(
        quote=quote, page_number=page_number, chunk_id=chunk_id, chunk_index=chunk_index
    )


__all__ = [
    "FOUND_ON_PAGES_CHAR_BUDGET",
    "MAX_QUOTE_CHARS",
    "CitationInputError",
    "DocumentQuoteVerifier",
    "QuoteVerification",
    "validate_quote",
    "verify_document_quote",
]
