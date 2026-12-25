"""Canonical-rank lookup and stale-membership deletion for decision components."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy import bindparam, text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.modules.ontology.identity_resolution.revisions.relationship_roles import (
    requirement_rows_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_components import (
    _chunks,
    _EntityCanonicalRank,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decisions_constants import (
    _COMPONENT_QUERY_CHUNK_SIZE,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
)
from backend.modules.ontology.identity_resolution.type_scope import rigid_type_depths

# The entities whose rank (and snapshot) a component compile reads.
_RANKED_ENTITY_PREDICATE_SQL = """
    entity_row.project_id = :project_id
    AND ((:tenant_id IS NULL AND entity_row.tenant_id IS NULL)
         OR entity_row.tenant_id = :tenant_id)
    AND (:include_archived OR entity_row.archived_at IS NULL)
    AND entity_row.id IN :entity_ids
"""


def _entity_canonical_ranks(
    session: Session,
    *,
    revision: EntityGraphRevision,
    entity_ids: list[uuid.UUID],
    include_archived: bool = False,
) -> dict[uuid.UUID, _EntityCanonicalRank]:
    """Survivor-ranking fields for every ranked entity in the components.

    Only the ranking columns are read. A parentless repair replays every held
    merge, so the components can span hundreds of thousands of entities, and
    holding each one's properties and source documents here exhausted the
    worker. Member snapshots are written from the rows in SQL instead (see
    ``fill_member_entity_snapshots``).
    """

    stmt = text(
        f"""
        SELECT
            entity_row.id,
            COALESCE(entity_row.mention_count, 0) AS mention_count,
            cardinality(COALESCE(entity_row.source_documents, ARRAY[]::text[]))
                AS source_document_count,
            entity_row.created_at,
            entity_row.entity_type
        FROM entities entity_row
        WHERE {_RANKED_ENTITY_PREDICATE_SQL}
        """
    ).bindparams(bindparam("entity_ids", expanding=True))
    rows: list[Any] = []
    for chunk in _chunks(entity_ids, _COMPONENT_QUERY_CHUNK_SIZE):
        rows.extend(
            session.execute(
                stmt,
                {
                    "project_id": revision.project_id,
                    "tenant_id": revision.tenant_id,
                    "entity_ids": chunk,
                    "include_archived": include_archived,
                },
            )
        )
    type_depths = rigid_type_depths(
        session,
        tenant_id=revision.tenant_id,
        project_id=revision.project_id,
        entity_types={str(row.entity_type) for row in rows},
    )
    return {
        row.id: _EntityCanonicalRank(
            type_depth=type_depths.get(str(row.entity_type), 0),
            mention_count=int(row.mention_count or 0),
            source_document_count=int(row.source_document_count or 0),
            created_at=row.created_at,
            entity_id=row.id,
            entity_type=str(row.entity_type or ""),
        )
        for row in rows
    }


def fill_member_entity_snapshots(
    session: Session,
    *,
    revision: EntityGraphRevision,
    member_entity_ids: list[uuid.UUID],
    include_archived: bool = False,
) -> None:
    """Write each listed member's entity snapshot onto its membership row.

    Covers the same entities ``_entity_canonical_ranks`` ranks; a member with
    no ranked entity row keeps the empty snapshot it was written with.
    """

    stmt = text(
        f"""
        UPDATE entity_graph_revision_memberships membership
        SET entity_snapshot = jsonb_build_object(
            'id', entity_row.id::text,
            'entity_type', entity_row.entity_type,
            'canonical_name', entity_row.canonical_name,
            'aliases', COALESCE(to_jsonb(entity_row.aliases), '[]'::jsonb),
            'properties', COALESCE(entity_row.properties::jsonb, '{{}}'::jsonb),
            'mention_count', COALESCE(entity_row.mention_count, 0),
            'source_documents', COALESCE(to_jsonb(entity_row.source_documents), '[]'::jsonb)
        )
        FROM entities entity_row
        WHERE membership.revision_id = :revision_id
          AND membership.member_entity_id = entity_row.id
          AND {_RANKED_ENTITY_PREDICATE_SQL}
        """
    ).bindparams(bindparam("entity_ids", expanding=True))
    for chunk in _chunks(member_entity_ids, _COMPONENT_QUERY_CHUNK_SIZE):
        session.execute(
            stmt,
            {
                "revision_id": revision.id,
                "project_id": revision.project_id,
                "tenant_id": revision.tenant_id,
                "entity_ids": chunk,
                "include_archived": include_archived,
            },
        )


def _entity_relationship_requirements(
    session: Session,
    *,
    revision: EntityGraphRevision,
    entity_ids: list[uuid.UUID],
) -> dict[uuid.UUID, dict[str, int]]:
    """How many roles of each required type every entity holds.

    Counted in SQL: a hub entity can hold millions of relationships, and one
    Python string per endpoint row scales with relationships, not entities.
    """

    requirements: dict[uuid.UUID, dict[str, int]] = defaultdict(dict)
    stmt = text(
        f"""
        SELECT role.entity_id, role.required_type, count(*) AS role_count
        FROM ({requirement_rows_sql("{column} IN :entity_ids")}) role
        GROUP BY role.entity_id, role.required_type
        """
    ).bindparams(bindparam("entity_ids", expanding=True))
    for chunk in _chunks(entity_ids, _COMPONENT_QUERY_CHUNK_SIZE):
        rows = session.execute(
            stmt,
            {
                "project_id": revision.project_id,
                "tenant_id": revision.tenant_id,
                "entity_ids": chunk,
            },
        )
        for row in rows:
            entity_requirements = requirements[row.entity_id]
            required_type = str(row.required_type)
            entity_requirements[required_type] = entity_requirements.get(required_type, 0) + int(
                row.role_count
            )
    return dict(requirements)


def _delete_component_memberships(
    session: Session,
    *,
    revision: EntityGraphRevision,
    member_entity_ids: list[uuid.UUID],
) -> None:
    invalidate_effective_memberships(session, revision_ids=[revision.id])
    table = getattr(EntityGraphRevisionMembership, "__table__")
    for chunk in _chunks(member_entity_ids, _COMPONENT_QUERY_CHUNK_SIZE):
        session.execute(
            table.delete().where(
                table.c.revision_id == revision.id,
                table.c.member_entity_id.in_(chunk),
            )
        )
