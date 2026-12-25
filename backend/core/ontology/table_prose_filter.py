"""Helpers for keeping table/list substrate out of prose entity extraction."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

_SOURCE_HINT_RE = re.compile(
    r"\b(table|standings?|schedule|roster|stat(?:s|istics)?|leaderboard|ranking|"
    r"rankings|poll|box score|play-by-play)\b",
    re.IGNORECASE,
)
_NUMBERED_ROW_RE = re.compile(r"(?:^|\s)(?:#\s*)?\d{1,3}[.)]?\s+[A-Z][A-Za-z0-9.'’-]+")
_RECORD_RE = re.compile(r"\b\d{1,2}-\d{1,2}(?:-\d{1,2})?\b")
_TIME_DATE_RE = re.compile(
    r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{1,2}:\d{2}\b",
    re.IGNORECASE,
)
_COLUMNISH_SEPARATOR_RE = re.compile(r"\s{2,}|\s+[|·]\s+")


def is_table_like_prose(
    text_value: str,
    *,
    source_title: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> bool:
    text_value = " ".join(str(text_value or "").split())
    if not text_value:
        return False

    metadata = metadata or {}
    element_type = str(
        metadata.get("element_type")
        or metadata.get("category")
        or metadata.get("type")
        or metadata.get("structure")
        or ""
    ).lower()
    if element_type in {"table", "table_row", "table-cell", "datatable"}:
        return True

    combined_source = f"{source_title} {metadata.get('source_title') or ''}"
    source_hint = bool(_SOURCE_HINT_RE.search(combined_source))
    text_hint = bool(_SOURCE_HINT_RE.search(text_value[:400]))
    numbered_rows = len(_NUMBERED_ROW_RE.findall(text_value))
    records = len(_RECORD_RE.findall(text_value))
    dates = len(_TIME_DATE_RE.findall(text_value))
    separators = len(_COLUMNISH_SEPARATOR_RE.findall(text_value[:1200]))
    dense_numbers = _numeric_token_share(text_value) >= 0.18

    if source_hint and (numbered_rows >= 3 or records >= 3 or dates >= 3):
        return True
    if text_hint and numbered_rows >= 4:
        return True
    if source_hint and dense_numbers and separators >= 6:
        return True
    return False


def document_has_web_table(
    session: Any,
    *,
    document_id: Any | None,
    project_id: Any | None,
    source_url: str | None = None,
) -> bool:
    from sqlalchemy import text

    clauses: list[str] = []
    params: dict[str, Any] = {}
    if document_id is not None:
        clauses.append("document_id = :document_id")
        params["document_id"] = document_id
    if source_url:
        clauses.append("source_url = :source_url")
        params["source_url"] = source_url
    if not clauses:
        return False
    project_sql = ""
    if project_id is not None:
        project_sql = " AND project_id = :project_id"
        params["project_id"] = project_id
    query = text(
        f"""
        SELECT 1
        FROM web_corpus_data_tables
        WHERE status NOT IN ('failed', 'error')
          AND ({" OR ".join(clauses)})
          {project_sql}
        LIMIT 1
        """
    )
    return session.execute(query, params).first() is not None


def filter_table_like_chunks(
    chunks: Iterable[dict[str, Any]],
    *,
    table_backed_source: bool,
    source_title: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    kept: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for chunk in chunks:
        raw_metadata = chunk.get("metadata_json")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        content = str(chunk.get("content") or "")
        if table_backed_source and is_table_like_prose(
            content,
            source_title=source_title,
            metadata=metadata,
        ):
            skipped.append(chunk)
        else:
            kept.append(chunk)
    return kept, skipped


def _numeric_token_share(text_value: str) -> float:
    tokens = re.findall(r"[A-Za-z0-9:/.-]+", text_value)
    if not tokens:
        return 0.0
    numeric = sum(1 for token in tokens if any(ch.isdigit() for ch in token))
    return numeric / len(tokens)
