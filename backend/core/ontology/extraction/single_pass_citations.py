"""Cite single-pass extraction evidence back to its chunk and page.

The extractor reads the assembled document text and returns verbatim evidence
windows (mention contexts, relation evidence). Each window is located in the
assembled text with the normalised verbatim matcher, mapped to the chunk it
falls in, and turned into a document locator:

``{"chunk_id", "chunk_index", "page_number", "start_offset", "end_offset"}``

``start_offset``/``end_offset`` are offsets into that chunk's ``content``
(clipped to the chunk when a window runs across a chunk boundary).
``page_number`` is the chunk's page when it has one; when a chunk spans pages,
it is the page whose element text contains the window (or, for a window that
itself crosses a page break, its opening). Keys whose value is unknown are
omitted, and evidence that cannot be located yields no locator rather than a
guessed one.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from lodge_verbatim import QuoteSearcher

from backend.core.ontology.extraction.single_pass_shared import (
    AssembledChunk,
    AssembledDocument,
)

#: Characters of a window used to find the page where a page-crossing window starts.
_PAGE_PREFIX_CHARS = 60

PageTextLoader = Callable[[tuple[int, ...]], Mapping[int, str]]


class EvidenceLocator:
    """Locates evidence windows in one assembled document, caching per window."""

    def __init__(self, document: AssembledDocument, load_page_texts: PageTextLoader) -> None:
        self._document = document
        self._starts = [chunk.start for chunk in document.chunks]
        self._load_page_texts = load_page_texts
        self._searcher = QuoteSearcher(document.text)
        self._page_searchers: dict[int, QuoteSearcher] | None = None
        self._cache: dict[str, dict[str, Any] | None] = {}

    def locate(self, window: str) -> dict[str, Any] | None:
        """The document locator for a verbatim window, or None."""

        if not window or not window.strip():
            return None
        if window not in self._cache:
            self._cache[window] = self._locate(window)
        located = self._cache[window]
        return dict(located) if located is not None else None

    def locate_first(self, windows: Iterable[str]) -> dict[str, Any] | None:
        for window in windows:
            located = self.locate(window)
            if located is not None:
                return located
        return None

    def _locate(self, window: str) -> dict[str, Any] | None:
        if not self._document.chunks:
            return None
        found = self._searcher.find(window)
        if found is None:
            return None
        position = max(0, bisect.bisect_right(self._starts, found.start) - 1)
        chunk = self._document.chunks[position]
        if found.start >= chunk.end:
            # The match opens on the separator between two chunks.
            if position + 1 >= len(self._document.chunks):
                return None
            chunk = self._document.chunks[position + 1]
        locator: dict[str, Any] = {}
        if chunk.chunk_id is not None:
            locator["chunk_id"] = str(chunk.chunk_id)
        if chunk.chunk_index is not None:
            locator["chunk_index"] = chunk.chunk_index
        page = self._page_for(chunk, window)
        if page is not None:
            locator["page_number"] = page
        if locator.keys() & {"chunk_id", "chunk_index"}:
            start = max(found.start, chunk.start) - chunk.start
            end = min(found.end, chunk.end) - chunk.start
            if end > start:
                locator["start_offset"] = start
                locator["end_offset"] = end
        return locator or None

    def _page_for(self, chunk: AssembledChunk, window: str) -> int | None:
        if not chunk.page_numbers:
            return None
        if len(chunk.page_numbers) == 1:
            return chunk.page_numbers[0]
        if self._page_searchers is None:
            # Only pages of multi-page chunks ever need their element text.
            pages = sorted(
                {
                    page
                    for placed in self._document.chunks
                    if len(placed.page_numbers) > 1
                    for page in placed.page_numbers
                }
            )
            self._page_searchers = {
                page: QuoteSearcher(text)
                for page, text in self._load_page_texts(tuple(pages)).items()
            }
        for probe in (window, window.strip()[:_PAGE_PREFIX_CHARS]):
            for page in chunk.page_numbers:
                searcher = self._page_searchers.get(page)
                if searcher is not None and searcher.find(probe) is not None:
                    return page
        return None


def entity_evidence_windows(record: Any) -> list[str]:
    """An entity record's citable windows, most specific first: each mention's
    verbatim context, then each mention's surface form, then the name."""

    mentions = list(getattr(record, "mentions", None) or [])
    windows = [str(getattr(m, "context", "") or "") for m in mentions]
    windows += [str(getattr(m, "surface", "") or "") for m in mentions]
    windows.append(str(getattr(record, "canonical_name", "") or ""))
    seen: set[str] = set()
    ordered: list[str] = []
    for window in windows:
        if window.strip() and window not in seen:
            seen.add(window)
            ordered.append(window)
    return ordered


def entity_locators(locator: EvidenceLocator, record: Any) -> list[dict[str, Any]]:
    """Every distinct locator for a record: one per located mention context,
    or the first locatable fallback window when no context locates."""

    mention_contexts = [
        str(getattr(m, "context", "") or "") for m in (getattr(record, "mentions", None) or [])
    ]
    located: list[dict[str, Any]] = []
    for context in mention_contexts:
        found = locator.locate(context)
        if found is not None and found not in located:
            located.append(found)
    if located:
        return located
    fallback = locator.locate_first(entity_evidence_windows(record))
    return [fallback] if fallback is not None else []


__all__ = [
    "EvidenceLocator",
    "PageTextLoader",
    "entity_evidence_windows",
    "entity_locators",
]
