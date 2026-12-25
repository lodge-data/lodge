"""Small entity/relationship batch lookups used by projection window loaders."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.read_models.service import (
    relationship_graph_edge_payload,
    relationship_graph_metadata_lookup,
)


def _entity_lookup(session: Session, entity_ids: list[uuid.UUID]) -> dict[uuid.UUID, Entity]:
    if not entity_ids:
        return {}
    rows = session.exec(
        select(Entity)
        .where(col(Entity.id).in_(entity_ids))
        .where(col(Entity.archived_at).is_(None))
    ).all()
    return {row.id: row for row in rows}


def _display_name_lookup(
    session: Session,
    entity_ids: list[uuid.UUID],
) -> dict[uuid.UUID, str]:
    if not entity_ids:
        return {}
    rows = session.exec(
        select(
            col(EntityProfile.entity_id),
            col(EntityProfile.display_name),
        ).where(col(EntityProfile.entity_id).in_(entity_ids))
    ).all()
    return {entity_id: display_name for entity_id, display_name in rows}


def _epoch_or_none(value: "datetime | None") -> float | None:
    """Valid-time bound as epoch seconds for wire payloads; None = unbounded."""
    return value.timestamp() if value is not None else None


def _logical_relationship_rows(
    session: Session,
    relationship_ids: list[uuid.UUID],
    *,
    scope: dict[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    unique_ids = list(dict.fromkeys(relationship_ids))
    for offset in range(0, len(unique_ids), 5_000):
        rows.extend(
            dict(row)
            for row in session.execute(
                text(
                    network_relationships_sql(
                        projection_scope="projection_id" in scope,
                        bounded_ids=True,
                    )
                ),
                {**scope, "relationship_ids": unique_ids[offset : offset + 5_000]},
            ).mappings()
        )
    return rows


def _relationship_edge_fields_lookup(
    session: Session,
    relationship_ids: list[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
) -> dict[uuid.UUID, tuple[dict[str, Any], float | None, float | None]]:
    rows = _logical_relationship_rows(
        session,
        relationship_ids,
        scope={
            "project_id": project_id,
            "tenant_id": tenant_id,
            "current_project_branch_id": project_branch_id,
        },
    )
    return {
        row["id"]: (
            row["properties"] or {},
            _epoch_or_none(row["valid_from"]),
            _epoch_or_none(row["valid_to"]),
        )
        for row in rows
    }


def _relationship_valid_bounds_lookup(
    session: Session,
    relationship_ids: list[uuid.UUID],
    *,
    projection_id: uuid.UUID,
) -> dict[uuid.UUID, tuple[float | None, float | None]]:
    rows = _logical_relationship_rows(
        session, relationship_ids, scope={"projection_id": projection_id}
    )
    return {
        row["id"]: (_epoch_or_none(row["valid_from"]), _epoch_or_none(row["valid_to"]))
        for row in rows
    }


def _relationship_edge_metadata_lookup(
    session: Session,
    relationship_ids: list[uuid.UUID],
    *,
    projection_id: uuid.UUID,
) -> dict[str, dict[str, Any]]:
    relationships = [
        EntityRelationship.model_construct(**row)
        for row in _logical_relationship_rows(
            session,
            relationship_ids,
            scope={"projection_id": projection_id},
        )
    ]
    metadata = relationship_graph_metadata_lookup(session, relationships)
    return {
        relationship_id: relationship_graph_edge_payload(row)
        for relationship_id, row in metadata.items()
    }
