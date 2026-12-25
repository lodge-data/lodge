"""Generic feature helpers for web corpus classifiers."""

from __future__ import annotations

import uuid
from typing import Any


def score_terms(tokens: set[str], terms: set[str], weight: float) -> float:
    if not terms:
        return 0.0
    return clamp(min(1.0, len(tokens & terms) * weight))


def tokens(value: str) -> set[str]:
    token = []
    values: set[str] = set()
    for character in value.lower():
        if character.isalnum() or character in {"'", "-"}:
            token.append(character)
        elif token:
            values.add("".join(token))
            token = []
    if token:
        values.add("".join(token))
    return values


def normalize_terms(values: tuple[str, ...]) -> tuple[str, ...]:
    normalized: set[str] = set()
    for value in values:
        normalized.update(tokens(value))
    return tuple(sorted(normalized))


def table_payloads(structured: dict[str, Any]) -> list[dict[str, Any]]:
    tables = structured.get("tables")
    if not isinstance(tables, list):
        return []
    return [table for table in tables if isinstance(table, dict)]


def table_tokens(tables: list[dict[str, Any]]) -> set[str]:
    joined: list[str] = []
    for table in tables:
        joined.extend(str(column) for column in table.get("columns") or [])
        joined.append(str(table.get("caption") or ""))
    return tokens(" ".join(joined))


def table_structure_score(tables: list[dict[str, Any]]) -> float:
    if not tables:
        return 0.0
    rows = sum(positive_int(table.get("row_count")) for table in tables)
    columns = sum(positive_int(table.get("column_count")) for table in tables)
    return clamp(min(0.65, len(tables) * 0.08 + min(rows, 300) / 700 + min(columns, 50) / 220))


def positive_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def sampled(fetch_id: uuid.UUID, sample_rate: float) -> bool:
    if sample_rate <= 0:
        return False
    return int(fetch_id.hex[:8], 16) / 0xFFFFFFFF <= sample_rate


def clamp(score: float) -> float:
    return round(min(1.0, max(0.0, score)), 4)


__all__ = [
    "clamp",
    "normalize_terms",
    "positive_int",
    "sampled",
    "score_terms",
    "table_payloads",
    "table_structure_score",
    "table_tokens",
    "tokens",
]
