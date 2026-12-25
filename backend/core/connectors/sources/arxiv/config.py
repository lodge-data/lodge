"""Configuration helpers for the arXiv source."""

from __future__ import annotations

import re
from typing import Any

from backend.config import settings

ARXIV_API_URL = "https://export.arxiv.org/api/query"
ARXIV_PDF_BASE = "https://arxiv.org/pdf"
MAX_FEED_BYTES = 5 * 1024 * 1024
PDF_MIME_TYPE = "application/pdf"


class ArxivConfigError(ValueError):
    """Invalid arXiv connector configuration."""


def _normalize_config(raw: dict[str, Any]) -> dict[str, Any]:
    config = dict(raw or {})
    query = str(config.get("query") or "").strip()
    if not query:
        raise ArxivConfigError("query is required")
    if len(query) > 256:
        raise ArxivConfigError("query must be 256 characters or fewer")

    category = str(config.get("category") or "").strip()
    if len(category) > 32:
        raise ArxivConfigError("category must be 32 characters or fewer")
    if category and not re.fullmatch(r"[A-Za-z.-]+(?:\.[A-Za-z-]+)?", category):
        raise ArxivConfigError("category must look like an arXiv category such as cs.CL")

    max_results = _coerce_int(config.get("max_results") or 25, "max_results")
    if max_results < 1 or max_results > 200:
        raise ArxivConfigError("max_results must be between 1 and 200")

    from_year = _coerce_int(config.get("from_year") or 0, "from_year")
    to_year = _coerce_int(config.get("to_year") or 0, "to_year")
    if from_year and (from_year < 1991 or from_year > 2100):
        raise ArxivConfigError("from_year must be between 1991 and 2100")
    if to_year and (to_year < 1991 or to_year > 2100):
        raise ArxivConfigError("to_year must be between 1991 and 2100")
    if from_year and to_year and from_year > to_year:
        raise ArxivConfigError("from_year must be less than or equal to to_year")

    sort_by = str(config.get("sort_by") or "submittedDate")
    if sort_by not in {"relevance", "lastUpdatedDate", "submittedDate"}:
        raise ArxivConfigError("sort_by must be relevance, lastUpdatedDate, or submittedDate")
    sort_order = str(config.get("sort_order") or "descending")
    if sort_order not in {"ascending", "descending"}:
        raise ArxivConfigError("sort_order must be ascending or descending")

    mailto = str(config.get("mailto") or "").strip()
    if len(mailto) > 256:
        raise ArxivConfigError("mailto must be 256 characters or fewer")

    estimated_pdf_bytes = _coerce_int(
        config.get("estimated_pdf_bytes") or 1_500_000,
        "estimated_pdf_bytes",
    )
    if estimated_pdf_bytes < 1 or estimated_pdf_bytes > settings.max_upload_bytes:
        raise ArxivConfigError(
            f"estimated_pdf_bytes must be between 1 and {settings.max_upload_bytes}"
        )

    ingest = config.get("ingest")
    return {
        "query": query,
        "category": category,
        "from_year": from_year or None,
        "to_year": to_year or None,
        "max_results": max_results,
        "sort_by": sort_by,
        "sort_order": sort_order,
        "mailto": mailto,
        "estimated_pdf_bytes": estimated_pdf_bytes,
        "ingest": ingest if isinstance(ingest, dict) else {},
    }


def _coerce_int(value: Any, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ArxivConfigError(f"{field} must be an integer") from exc


def _api_params(config: dict[str, Any]) -> dict[str, str | int]:
    return {
        "search_query": _search_query(config),
        "start": 0,
        "max_results": config["max_results"],
        "sortBy": config["sort_by"],
        "sortOrder": config["sort_order"],
    }


def _search_query(config: dict[str, Any]) -> str:
    parts = [f'all:"{_escape_query_phrase(config["query"])}"']
    if config.get("category"):
        parts.append(f"cat:{config['category']}")
    if config.get("from_year") or config.get("to_year"):
        start = f"{config.get('from_year') or 1991}01010000"
        end = f"{config.get('to_year') or 2100}12312359"
        parts.append(f"submittedDate:[{start} TO {end}]")
    return " AND ".join(parts)


def _escape_query_phrase(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _user_agent(config: dict[str, Any]) -> str:
    mailto = config.get("mailto")
    if mailto:
        return f"Lodge arXiv connector (mailto:{mailto})"
    return "Lodge arXiv connector (https://lodge.local)"
