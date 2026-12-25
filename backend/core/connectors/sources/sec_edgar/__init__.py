"""SEC EDGAR submissions-index connector source.

Compatibility facade for the SEC EDGAR implementation. Importing this module
preserves the ``SourceRegistry`` side effect and the helper symbols used by
existing tests and callers.
"""

from __future__ import annotations

from backend.core.connectors.sources.sec_edgar.config import (
    _DEFAULT_MAX_FILINGS_PER_CIK,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _EDGAR_BASE,
    _MAX_CIKS_PER_SOURCE,
    _MAX_MAX_FILINGS_PER_CIK,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_FILINGS_PER_CIK,
    _MIN_TIMEOUT_SECONDS,
    SECEDGARConfigError,
    _coerce_ciks,
    _coerce_filing_types,
    _normalize_cik,
)
from backend.core.connectors.sources.sec_edgar.records import (
    _primary_doc_url,
    _row_from_filing,
    _stringify,
    _zip_filings_block,
)
from backend.core.connectors.sources.sec_edgar.source import SECEDGARSource
from backend.core.connectors.sources.sec_edgar.spec import build_sec_edgar_spec
from backend.core.connectors.sources.sec_edgar.stream import SECEDGARCIKStream

__all__ = [
    "SECEDGARCIKStream",
    "SECEDGARConfigError",
    "SECEDGARSource",
    "build_sec_edgar_spec",
    "_DEFAULT_MAX_FILINGS_PER_CIK",
    "_DEFAULT_OUTPUT_TABLE_NAME",
    "_DEFAULT_TIMEOUT_SECONDS",
    "_DEFAULT_USER_AGENT",
    "_EDGAR_BASE",
    "_MAX_CIKS_PER_SOURCE",
    "_MAX_MAX_FILINGS_PER_CIK",
    "_MAX_TIMEOUT_SECONDS",
    "_MIN_MAX_FILINGS_PER_CIK",
    "_MIN_TIMEOUT_SECONDS",
    "_coerce_ciks",
    "_coerce_filing_types",
    "_normalize_cik",
    "_primary_doc_url",
    "_row_from_filing",
    "_stringify",
    "_zip_filings_block",
]
