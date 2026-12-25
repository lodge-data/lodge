"""SEC EDGAR filing row normalization."""

from __future__ import annotations

from typing import Any, Optional


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _primary_doc_url(cik: str, accession: str, primary_doc: Optional[str]) -> Optional[str]:
    """Build the public document URL from EDGAR's archive layout."""

    if not primary_doc:
        return None
    cik_no_zeros = cik.lstrip("0") or "0"
    acc_no_dashes = accession.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{cik_no_zeros}/{acc_no_dashes}/{primary_doc}"


def _row_from_filing(
    *,
    cik: str,
    company_name: Optional[str],
    ticker: Optional[str],
    filing: dict[str, Any],
    synced_at: str,
) -> Optional[dict[str, Any]]:
    accession = filing.get("accessionNumber")
    if not isinstance(accession, str) or not accession:
        return None
    return {
        "cik": cik,
        "accession_number": accession,
        "ticker": ticker,
        "company_name": company_name,
        "filing_type": _stringify(filing.get("form")),
        "filing_date": _stringify(filing.get("filingDate")),
        "report_date": _stringify(filing.get("reportDate")),
        "acceptance_datetime": _stringify(filing.get("acceptanceDateTime")),
        "act": _stringify(filing.get("act")),
        "file_number": _stringify(filing.get("fileNumber")),
        "film_number": _stringify(filing.get("filmNumber")),
        "primary_doc": _stringify(filing.get("primaryDocument")),
        "primary_doc_description": _stringify(filing.get("primaryDocDescription")),
        "primary_doc_url": _primary_doc_url(
            cik, accession, _stringify(filing.get("primaryDocument"))
        ),
        "is_xbrl": bool(filing.get("isXBRL", 0)),
        "is_inline_xbrl": bool(filing.get("isInlineXBRL", 0)),
        "size_bytes": filing.get("size"),
        "synced_at": synced_at,
    }


def _zip_filings_block(recent: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert EDGAR's columnar ``recent`` block into per-filing dicts."""

    keys = (
        "accessionNumber",
        "filingDate",
        "reportDate",
        "acceptanceDateTime",
        "act",
        "form",
        "fileNumber",
        "filmNumber",
        "primaryDocument",
        "primaryDocDescription",
        "isXBRL",
        "isInlineXBRL",
        "size",
    )
    columns = {k: recent.get(k) or [] for k in keys}
    n = min(len(v) for v in columns.values() if isinstance(v, list))
    out: list[dict[str, Any]] = []
    for i in range(n):
        row: dict[str, Any] = {}
        for k in keys:
            col = columns[k]
            if isinstance(col, list) and i < len(col):
                row[k] = col[i]
            else:
                row[k] = None
        out.append(row)
    return out
