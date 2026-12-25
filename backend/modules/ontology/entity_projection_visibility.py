"""Narrow governed identity reads for materialized aggregate projections."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.entity_visibility_models import EntityPageRow


def projection_visibility_rows(
    session: Session,
    *,
    with_clause: str,
    from_clause: str,
    where_clause: str,
    params: dict[str, Any],
) -> list[EntityPageRow]:
    """Run the existing visibility boundary without directory ordering work."""

    rows = list(
        session.execute(
            text(
                f"""
                {with_clause}
                SELECT entity_row.id,
                       entity_row.entity_type,
                       entity_row.canonical_name,
                       entity_row.mention_count
                {from_clause}
                {where_clause}
                """
            ),
            {
                **params,
            },
        ).all()
    )
    return [
        EntityPageRow(
            entity_id=row[0],
            sort_value=None,
            entity_type=row[1],
            canonical_name=row[2],
            mention_count=row[3],
        )
        for row in rows
    ]


__all__ = ["projection_visibility_rows"]
