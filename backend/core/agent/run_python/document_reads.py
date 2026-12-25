"""Located document reads recorded in a conversation's read ledger."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DocumentRead:
    """One read of document content and where in the document it came from.

    ``chunk_index`` and ``page_number`` are set when the reading tool knows
    them; a read without either covers the whole document.
    """

    document_id: str
    chunk_index: int | None = None
    page_number: int | None = None

    def locator(self) -> dict[str, int] | None:
        locator = {
            key: value
            for key, value in (
                ("chunk_index", self.chunk_index),
                ("page_number", self.page_number),
            )
            if value is not None
        }
        return locator or None

    def ledger_entry(self) -> dict[str, Any]:
        return {"document_id": self.document_id, **(self.locator() or {})}


def document_read_records(value: Any) -> list[dict[str, Any]]:
    """Normalize the ledger's persisted ``document_reads`` list."""
    if not isinstance(value, list):
        return []
    records: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        document_id = item.get("document_id")
        if not isinstance(document_id, str) or not document_id:
            continue
        read = DocumentRead(
            document_id=document_id,
            chunk_index=_int_at_least(item.get("chunk_index"), 0),
            page_number=_int_at_least(item.get("page_number"), 1),
        )
        records.append(read.ledger_entry())
    return records


def chunk_page_fields(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """The page fields a document tool returns with each chunk, so an agent can
    cite ``page`` from them: the page the chunk starts on (null when unknown)
    and every page it covers. The start page is also where the read ledger
    locates the read; the locator grammar holds one page.

    Metadata comes from ingestion and vector payloads, so anything but a list
    of positive integers in ``page_numbers`` is ignored rather than iterated.
    An explicit ``page_number`` wins as the start page; otherwise the first
    listed page is."""
    if not isinstance(metadata, dict):
        return {"page_number": None, "page_numbers": []}
    listed = metadata.get("page_numbers")
    candidates = listed if isinstance(listed, list) else []
    pages = {page for page in (_int_at_least(value, 1) for value in candidates) if page is not None}
    start = _int_at_least(metadata.get("page_number"), 1)
    if start is not None:
        pages.add(start)
    ordered = sorted(pages)
    return {
        "page_number": start if start is not None else (ordered[0] if ordered else None),
        "page_numbers": ordered,
    }


def _int_at_least(value: Any, minimum: int) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= minimum:
        return value
    return None


__all__ = [
    "DocumentRead",
    "chunk_page_fields",
    "document_read_records",
]
