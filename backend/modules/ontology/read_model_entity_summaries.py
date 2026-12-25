"""Minimal entity rows for summary and projected-property reads."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.property_values import readable_values


@dataclass(frozen=True)
class ActiveEntitySummary:
    id: uuid.UUID
    project_id: uuid.UUID
    entity_type: str
    canonical_name: str
    mention_count: int
    properties: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None


def fast_projected_properties_sql(
    row_alias: Literal["e", "projected_source"],
    fields: Sequence[str],
) -> tuple[str, dict[str, str]]:
    """Build requested JSON without enumerating every key in the source object.

    Field names remain bound parameters. Small fixed-size ``jsonb_build_object``
    chunks avoid PostgreSQL's function-argument limit and preserve both explicit
    JSON nulls and missing keys.
    """

    if row_alias not in {"e", "projected_source"}:
        raise ValueError("Unsupported fast entity projection alias")
    unique_fields = list(dict.fromkeys(fields))
    if not unique_fields:
        return "'{}'::jsonb", {}
    properties = f"({row_alias}.properties)::jsonb"
    params = {f"projected_field_{index}": name for index, name in enumerate(unique_fields)}
    chunks: list[str] = []
    for chunk_start in range(0, len(unique_fields), 32):
        indexes = range(chunk_start, min(chunk_start + 32, len(unique_fields)))
        pairs = ", ".join(
            f":projected_field_{index}, {properties} -> :projected_field_{index}"
            for index in indexes
        )
        absent = ", ".join(
            "CASE WHEN "
            f"{properties} ? :projected_field_{index} THEN NULL::text "
            f"ELSE :projected_field_{index} END"
            for index in indexes
        )
        chunks.append(f"(jsonb_build_object({pairs}) - array_remove(ARRAY[{absent}], NULL))")
    return " || ".join(chunks), params


def projected_properties_by_id(
    session: Session,
    ids: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    fields: Sequence[str],
    defer_protected_values: bool = False,
) -> dict[uuid.UUID, dict[str, Any]]:
    """The requested properties of already-selected visible ids, one keyed read.

    Each document is parsed once, for the rows a page actually returns.
    Protected values are rejoined from their policed store unless the caller
    will rejoin them during final rendering under the same principal.
    """

    if not ids or not fields:
        return {}
    projection_sql, projection_params = fast_projected_properties_sql("projected_source", fields)
    rows = session.execute(
        text(
            f"""
            SELECT entity_row.id, ({projection_sql}) AS properties
            FROM entities entity_row
            CROSS JOIN LATERAL (
                SELECT entity_row.properties::jsonb AS properties OFFSET 0
            ) projected_source
            WHERE entity_row.id = ANY(CAST(:entity_ids AS uuid[]))
              AND entity_row.project_id = :project_id
              AND entity_row.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
            """
        ),
        {
            "entity_ids": list(ids),
            "project_id": project_id,
            "tenant_id": tenant_id,
            **projection_params,
        },
    ).all()
    projected = {row[0]: row[1] for row in rows if isinstance(row[1], dict)}
    return (
        projected
        if defer_protected_values
        else overlay_readable_projected_values(session, projected, fields)
    )


def overlay_readable_projected_values(
    session: Session,
    projected: dict[uuid.UUID, dict[str, Any]],
    fields: Sequence[str],
) -> dict[uuid.UUID, dict[str, Any]]:
    """Overlay admitted protected values on this request's already-governed projections."""

    if not projected or not fields:
        return projected
    wanted = set(fields)
    protected = readable_values(session, AssetKind.ENTITY, list(projected), names=list(wanted))
    for entity_id, values in protected.items():
        selected = {name: value for name, value in values.items() if name in wanted}
        if selected and entity_id in projected:
            projected[entity_id] = {**projected[entity_id], **selected}
    return projected


def entity_summaries_by_id(
    session: Session,
    ids: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> list[ActiveEntitySummary]:
    """Summaries for already-selected visible ids, in the given order."""

    if not ids:
        return []
    rows = session.execute(
        text(
            """
            SELECT
                id,
                entity_type,
                canonical_name,
                mention_count,
                created_at,
                updated_at
            FROM entities
            WHERE id = ANY(CAST(:entity_ids AS uuid[]))
              AND project_id = :project_id
              AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
            """
        ),
        {
            "entity_ids": list(ids),
            "project_id": project_id,
            "tenant_id": tenant_id,
        },
    ).mappings()
    by_id = {
        row.id: ActiveEntitySummary(
            id=row.id,
            project_id=project_id,
            entity_type=row.entity_type,
            canonical_name=row.canonical_name,
            mention_count=row.mention_count,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in rows
    }
    return [by_id[entity_id] for entity_id in ids if entity_id in by_id]


def entity_projections_by_id(
    session: Session,
    ids: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    fields: Sequence[str],
    defer_protected_values: bool = False,
) -> list[ActiveEntitySummary]:
    """Load requested properties without decoding unrelated entity content.

    Protected values the caller may read are rejoined from their policed store
    unless ``defer_protected_values`` is set (when the caller rejoins them in
    final rendering under the same principal). These detached read rows cannot
    replace complete Entity instances in the session map.
    """
    if not ids:
        return []
    projection_sql, projection_params = fast_projected_properties_sql("e", fields)
    rows = (
        session.execute(
            text(
                f"""
            WITH scoped AS MATERIALIZED (
                SELECT id, entity_type, canonical_name, mention_count,
                       created_at, updated_at,
                       properties::jsonb AS properties
                FROM entities
                WHERE id = ANY(CAST(:entity_ids AS uuid[]))
                  AND project_id = :project_id
                  AND tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
            )
            SELECT e.id, CAST(:project_id AS uuid) AS project_id,
                e.entity_type, e.canonical_name, e.mention_count,
                e.created_at, e.updated_at,
                {projection_sql} AS properties
            FROM scoped e
            """
            ),
            {
                "entity_ids": list(ids),
                "project_id": project_id,
                "tenant_id": tenant_id,
                **projection_params,
            },
        )
        .mappings()
        .all()
    )
    raw_properties = {
        row.id: row.properties if isinstance(row.properties, dict) else {} for row in rows
    }
    properties = (
        raw_properties
        if defer_protected_values
        else overlay_readable_projected_values(session, raw_properties, fields)
    )
    by_id = {
        row.id: ActiveEntitySummary(
            id=row.id,
            project_id=row.project_id,
            entity_type=row.entity_type,
            canonical_name=row.canonical_name,
            mention_count=row.mention_count,
            properties=properties[row.id],
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in rows
    }
    return [by_id[entity_id] for entity_id in ids if entity_id in by_id]


__all__ = [
    "ActiveEntitySummary",
    "entity_projections_by_id",
    "entity_summaries_by_id",
    "fast_projected_properties_sql",
    "projected_properties_by_id",
    "overlay_readable_projected_values",
]
