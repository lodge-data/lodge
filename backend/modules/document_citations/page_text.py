"""Page text assembled from a document's parsed elements.

A page's text is its elements (``DocumentElement`` rows with that
``page_number``) in ``element_index`` order, joined by a blank line. Offsets
reported for a page (quote verification, the page read route) are offsets into
exactly this string, and each element's span in it is recorded so a match can
be pinned to the element it came from.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from sqlmodel import Session, col, select

from backend.models.documents.documents import DocumentElement

#: Separator between element texts in an assembled page.
ELEMENT_SEPARATOR = "\n\n"
#: Largest page the page read route returns. A parsed page is a few thousand
#: characters; anything past this is a parser fault, and the route refuses it
#: (pointing at the full element listing) instead of truncating.
MAX_PAGE_TEXT_CHARS = 500_000


@dataclass(frozen=True)
class ElementSpan:
    """Where one element's text sits in the assembled page text."""

    element_id: str
    element_index: int
    element_type: str
    start: int
    end: int


@dataclass(frozen=True)
class PageText:
    page_number: int
    text: str
    elements: tuple[ElementSpan, ...]

    def elements_overlapping(self, start: int, end: int) -> list[ElementSpan]:
        return [span for span in self.elements if span.start < end and start < span.end]


def _assemble(page_number: int, rows: list[DocumentElement]) -> PageText:
    parts: list[str] = []
    spans: list[ElementSpan] = []
    cursor = 0
    for row in rows:
        if parts:
            parts.append(ELEMENT_SEPARATOR)
            cursor += len(ELEMENT_SEPARATOR)
        text = row.text or ""
        spans.append(
            ElementSpan(
                element_id=row.element_id,
                element_index=row.element_index,
                element_type=row.element_type,
                start=cursor,
                end=cursor + len(text),
            )
        )
        parts.append(text)
        cursor += len(text)
    return PageText(page_number=page_number, text="".join(parts), elements=tuple(spans))


def load_page_text(
    session: Session, *, document_id: uuid.UUID, page_number: int
) -> PageText | None:
    """The assembled text of one page, or None when no element is on it."""

    rows = list(
        session.exec(
            select(DocumentElement)
            .where(col(DocumentElement.document_id) == document_id)
            .where(col(DocumentElement.page_number) == page_number)
            .order_by(col(DocumentElement.element_index))
        ).all()
    )
    if not rows:
        return None
    return _assemble(page_number, rows)


def load_document_pages(
    session: Session,
    *,
    document_id: uuid.UUID,
    page_numbers: tuple[int, ...] | None = None,
) -> dict[int, PageText]:
    """Assembled text for every paged element of a document (or only
    ``page_numbers``), keyed by page number, in one query."""

    statement = (
        select(DocumentElement)
        .where(col(DocumentElement.document_id) == document_id)
        .where(col(DocumentElement.page_number).is_not(None))
    )
    if page_numbers is not None:
        if not page_numbers:
            return {}
        statement = statement.where(col(DocumentElement.page_number).in_(page_numbers))
    rows = session.exec(
        statement.order_by(col(DocumentElement.page_number), col(DocumentElement.element_index))
    ).all()
    by_page: dict[int, list[DocumentElement]] = {}
    for row in rows:
        if row.page_number is not None:
            by_page.setdefault(row.page_number, []).append(row)
    return {page: _assemble(page, page_rows) for page, page_rows in by_page.items()}


def iter_document_pages(session: Session, *, document_id: uuid.UUID) -> Iterator[PageText]:
    """Every paged element of a document, assembled one page at a time in page
    order. Rows stream from the database, so a caller that stops early (a
    search budget) never loads the rest of the document."""

    result = session.exec(
        select(DocumentElement)
        .where(col(DocumentElement.document_id) == document_id)
        .where(col(DocumentElement.page_number).is_not(None))
        .order_by(col(DocumentElement.page_number), col(DocumentElement.element_index))
        .execution_options(yield_per=500)
    )
    try:
        current: int | None = None
        rows: list[DocumentElement] = []
        for row in result:
            if row.page_number != current:
                if current is not None:
                    yield _assemble(current, rows)
                current, rows = row.page_number, []
            rows.append(row)
        if current is not None:
            yield _assemble(current, rows)
    finally:
        result.close()


__all__ = [
    "ELEMENT_SEPARATOR",
    "MAX_PAGE_TEXT_CHARS",
    "ElementSpan",
    "PageText",
    "iter_document_pages",
    "load_document_pages",
    "load_page_text",
]
