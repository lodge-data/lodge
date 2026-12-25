"""Configuration helpers for the SEC EDGAR source."""

from __future__ import annotations

from typing import Any, Optional

_EDGAR_BASE = "https://data.sec.gov"
_DEFAULT_USER_AGENT = "Lodge Connector (+https://joinlodge.com hello@joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "sec_filings"
_DEFAULT_TIMEOUT_SECONDS = 30
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_MAX_FILINGS_PER_CIK = 100
_MIN_MAX_FILINGS_PER_CIK = 1
_MAX_MAX_FILINGS_PER_CIK = 1000
_MAX_CIKS_PER_SOURCE = 50


class SECEDGARConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _normalize_cik(value: Any) -> str:
    """Accept common CIK forms and return the 10-digit zero-padded form."""

    if isinstance(value, int):
        stripped = str(value)
    elif isinstance(value, str):
        stripped = value.strip()
    else:
        raise SECEDGARConfigError(f"config.ciks entry {value!r} must be an int or string.")
    if stripped.upper().startswith("CIK"):
        stripped = stripped[3:]
    if not stripped or not stripped.isdigit():
        raise SECEDGARConfigError(
            f"config.ciks entry {value!r} is not a valid CIK (digits only "
            "or 'CIK' followed by digits)."
        )
    if len(stripped) > 10:
        raise SECEDGARConfigError(f"config.ciks entry {value!r} has more than 10 digits.")
    return stripped.zfill(10)


def _coerce_ciks(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise SECEDGARConfigError("config.ciks must be a non-empty list of CIK identifiers.")
    cleaned: list[str] = []
    for entry in value:
        normalized = _normalize_cik(entry)
        if normalized not in cleaned:
            cleaned.append(normalized)
    if not cleaned:
        raise SECEDGARConfigError("config.ciks must contain at least one CIK.")
    if len(cleaned) > _MAX_CIKS_PER_SOURCE:
        raise SECEDGARConfigError(
            f"config.ciks has {len(cleaned)} entries; max {_MAX_CIKS_PER_SOURCE} per connector."
        )
    return cleaned


def _coerce_filing_types(value: Any) -> Optional[list[str]]:
    if value is None or value == [] or value == "":
        return None
    if not isinstance(value, list):
        raise SECEDGARConfigError("config.filing_types must be a list of strings (or omitted).")
    cleaned: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise SECEDGARConfigError(f"config.filing_types contains non-string entry: {entry!r}")
        stripped = entry.strip().upper()
        if stripped and stripped not in cleaned:
            cleaned.append(stripped)
    return cleaned or None
