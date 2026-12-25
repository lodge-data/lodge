"""arXiv connector.

Compatibility facade for the arXiv implementation. Importing this module
preserves SourceRegistry registration and the public helper symbols used by
tests and callers.
"""

from __future__ import annotations

from backend.core.connectors.sources.arxiv.config import (
    ARXIV_API_URL,
    ARXIV_PDF_BASE,
    MAX_FEED_BYTES,
    PDF_MIME_TYPE,
    ArxivConfigError,
    _api_params,
    _coerce_int,
    _escape_query_phrase,
    _normalize_config,
    _search_query,
    _user_agent,
)
from backend.core.connectors.sources.arxiv.feed import (
    ATOM_NS,
    _compact_arxiv_id,
    _normalize_space,
    _parse_datetime,
    _parse_feed,
    _text,
)
from backend.core.connectors.sources.arxiv.models import ArxivPaper
from backend.core.connectors.sources.arxiv.source import ArxivSource
from backend.core.connectors.sources.arxiv.spec import build_arxiv_spec
from backend.core.connectors.sources.arxiv.storage import ArxivStorageProvider
from backend.core.connectors.sources.arxiv.stream import ArxivPapersStream

__all__ = [
    "ARXIV_API_URL",
    "ARXIV_PDF_BASE",
    "ATOM_NS",
    "MAX_FEED_BYTES",
    "PDF_MIME_TYPE",
    "ArxivConfigError",
    "ArxivPaper",
    "ArxivPapersStream",
    "ArxivSource",
    "ArxivStorageProvider",
    "build_arxiv_spec",
    "_api_params",
    "_coerce_int",
    "_compact_arxiv_id",
    "_escape_query_phrase",
    "_normalize_config",
    "_normalize_space",
    "_parse_datetime",
    "_parse_feed",
    "_search_query",
    "_text",
    "_user_agent",
]
