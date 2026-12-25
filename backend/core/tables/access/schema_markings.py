"""Resolve complete schema marking requirements in the source table's project."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.access.scope import column_requirements


def canonical_schema_markings(
    session: Session,
    selections: Sequence[tuple[Any, Sequence[Mapping[str, Any]]]],
) -> list[dict[str, frozenset[str] | None]]:
    """Unknown aliases hide their column; source schema bytes remain unchanged."""
    requirements = [column_requirements(schema) for _, schema in selections]
    sources: dict[tuple[str, str], set[str]] = {}
    for (table, _), columns in zip(selections, requirements, strict=True):
        if columns:
            sources.setdefault((str(table.project_id), str(table.id)), set()).update(
                marking for ids in columns.values() for marking in ids
            )
    requests = []
    for (project, identifier), values in sources.items():
        ids = sorted(values)
        for start in range(0, len(ids), 50000):
            requests.append(
                {
                    "project_id": project,
                    "table_id": identifier,
                    "markings": ids[start : start + 50000],
                }
            )
    mapped: dict[tuple[str, str], str | None] = {}
    for start in range(0, len(requests), 500):
        for identifier, requested, key in session.execute(
            text(
                "SELECT table_id,requested_id,key_id "
                "FROM lodge_table_marking_key_map(CAST(:batch AS jsonb))"
            ),
            {"batch": json.dumps(requests[start : start + 500])},
        ):
            mapped[str(identifier), requested] = str(key) if key is not None else None
    result = []
    for (table, _), columns in zip(selections, requirements, strict=True):
        resolved = {}
        for name, marking_ids in columns.items():
            keys = [mapped.get((str(table.id), value)) for value in marking_ids]
            resolved[name] = (
                frozenset(key for key in keys if key is not None)
                if all(key is not None for key in keys)
                else None
            )
        result.append(resolved)
    return result
