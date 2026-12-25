"""Canonical entity/revision id lookups for a single entity or relationship."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def canonical_endpoint_ids_for_relationship(
    session: Session,
    relationship: EntityRelationship,
) -> tuple[uuid.UUID, uuid.UUID]:
    active_revision_id = active_entity_graph_revision_id_for_project(
        session,
        project_id=relationship.project_id,
    )
    if active_revision_id is None:
        return relationship.from_entity_id, relationship.to_entity_id
    row = (
        session.execute(
            text(
                f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True)}
            SELECT
                COALESCE(from_m.canonical_entity_id, :from_entity_id) AS canonical_from_entity_id,
                COALESCE(to_m.canonical_entity_id, :to_entity_id) AS canonical_to_entity_id
            FROM (SELECT 1) seed
            LEFT JOIN effective_revision_memberships from_m
              ON from_m.member_entity_id = :from_entity_id
            LEFT JOIN effective_revision_memberships to_m
              ON to_m.member_entity_id = :to_entity_id
            """
            ),
            {
                "active_revision_id": active_revision_id,
                "from_entity_id": relationship.from_entity_id,
                "to_entity_id": relationship.to_entity_id,
            },
        )
        .mappings()
        .one()
    )
    return row["canonical_from_entity_id"], row["canonical_to_entity_id"]


def canonical_entity_id_for_entity(
    session: Session,
    entity_id: uuid.UUID,
) -> uuid.UUID | None:
    entity = session.get(Entity, entity_id)
    if entity is None:
        return None
    return canonical_entity_id_for_member(
        session,
        active_revision_id=active_entity_graph_revision_id_for_project(
            session,
            project_id=entity.project_id,
        ),
        entity_id=entity_id,
    )


def canonical_entity_id_for_member(
    session: Session,
    *,
    active_revision_id: uuid.UUID | None,
    entity_id: uuid.UUID,
) -> uuid.UUID:
    if active_revision_id is None:
        return entity_id
    row = (
        session.execute(
            text(
                f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(
                include_self_overrides=True,
                member_entity_filter_sql="membership.member_entity_id = :entity_id",
            )}
            SELECT COALESCE(
                (
                    SELECT membership.canonical_entity_id
                    FROM effective_revision_memberships membership
                    WHERE membership.member_entity_id = :entity_id
                    LIMIT 1
                ),
                :entity_id
            ) AS canonical_entity_id
            """
            ),
            {"active_revision_id": active_revision_id, "entity_id": entity_id},
        )
        .mappings()
        .one()
    )
    return row["canonical_entity_id"]


def active_entity_graph_revision_id_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> uuid.UUID | None:
    return active_entity_graph_revision_id(session, project_id=project_id)


__all__ = [
    "canonical_endpoint_ids_for_relationship",
    "canonical_entity_id_for_entity",
    "canonical_entity_id_for_member",
    "active_entity_graph_revision_id_for_project",
]
