"""Load the relationship rows and evidence behind canonical read-model ids.

A canonical id may name a stored ``entity_relationships`` row or a logical
edge that only bundled tabular observations describe. Both hydrate to an
``EntityRelationship`` so every serializer and operation gate sees one
shape; a stored row wins, and the logical shape comes from the same reader the
network projections use.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.logical_relationships import (
    network_relationships_sql,
    selected_bundle_ids_sql,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    relationship_evidence_select_sql,
)

# The bundled arm of the evidence view unnests every bundle it scans; bound it
# to bundles holding a requested id so the GIN index prunes the rest first.
_BOUNDED_EVIDENCE_SQL = relationship_evidence_select_sql(
    bundle_bounds=selected_bundle_ids_sql(), slot_access=True
)


def relationships_by_id(
    session: Session,
    relationship_ids: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[uuid.UUID, EntityRelationship]:
    """Stored rows by id, plus transient rows for ids only bundles describe."""

    if not relationship_ids:
        return {}
    found = {
        row.id: row
        for row in session.exec(
            select(EntityRelationship).where(col(EntityRelationship.id).in_(relationship_ids))
        ).all()
    }
    bundled_ids = [
        relationship_id for relationship_id in relationship_ids if relationship_id not in found
    ]
    if not bundled_ids:
        return found
    logical_rows = session.execute(
        text(network_relationships_sql(bounded_ids=True)),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "current_project_branch_id": current_project_branch_id(),
            "relationship_ids": bundled_ids,
        },
    ).mappings()
    columns = EntityRelationship.model_fields.keys()
    for row in logical_rows:
        found[row["id"]] = EntityRelationship.model_construct(
            **{name: value for name, value in row.items() if name in columns}
        )
    return found


def relationship_summaries_by_id(
    session: Session,
    relationship_ids: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[uuid.UUID, EntityRelationship]:
    """Load only fields needed by a compact relationship adjacency window.

    Summary windows never expose relationship properties, evidence, or source
    metadata. Selecting the complete ORM row for every edge made a small
    adjacency window proportional to the often-large JSON relationship blob.
    Row-level security has already withheld unreadable edges; bundled-only
    edges use the established logical relationship fallback, which is already
    bounded by the requested ids.
    """
    if not relationship_ids:
        return {}
    rows = session.execute(
        text(
            """
            SELECT id, project_id, tenant_id, from_entity_id, to_entity_id,
                   relationship_type, valid_from, valid_to
            FROM entity_relationships
            WHERE id = ANY(CAST(:relationship_ids AS uuid[]))
              AND project_id = :project_id
              AND tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
            """
        ),
        {
            "relationship_ids": list(relationship_ids),
            "project_id": project_id,
            "tenant_id": tenant_id,
        },
    ).mappings()
    columns = EntityRelationship.model_fields.keys()
    found = {
        row["id"]: EntityRelationship.model_construct(
            **{
                name: row[name]
                for name in columns
                if name in row
                and name
                in {
                    "id",
                    "project_id",
                    "tenant_id",
                    "from_entity_id",
                    "to_entity_id",
                    "relationship_type",
                    "valid_from",
                    "valid_to",
                }
            },
            properties={},
        )
        for row in rows
    }
    bundled_ids = [
        relationship_id for relationship_id in relationship_ids if relationship_id not in found
    ]
    if bundled_ids:
        logical_rows = session.execute(
            text(network_relationships_sql(bounded_ids=True)),
            {
                "project_id": project_id,
                "tenant_id": tenant_id,
                "current_project_branch_id": current_project_branch_id(),
                "relationship_ids": bundled_ids,
            },
        ).mappings()
        for row in logical_rows:
            found[row["id"]] = EntityRelationship.model_construct(
                **{name: value for name, value in row.items() if name in columns}
            )
    return found


def relationship_evidence_by_id(
    session: Session,
    relationships: Sequence[EntityRelationship],
) -> dict[uuid.UUID, list[OntologyRelationshipContribution]]:
    """Active evidence rows per relationship, one statement per project scope."""

    relationship_ids_by_scope: dict[
        tuple[uuid.UUID, uuid.UUID | None],
        list[uuid.UUID],
    ] = defaultdict(list)
    for row in relationships:
        if row.id is not None:
            relationship_ids_by_scope[(row.project_id, row.tenant_id)].append(row.id)
    if not relationship_ids_by_scope:
        return {}

    contribution_rows: list[OntologyRelationshipContribution] = []
    for (project_id, tenant_id), relationship_ids in relationship_ids_by_scope.items():
        contribution_rows.extend(
            OntologyRelationshipContribution.model_construct(**dict(row))
            for row in session.execute(
                text(
                    f"""
                    SELECT *
                    FROM ({_BOUNDED_EVIDENCE_SQL}) evidence
                    WHERE project_id = :project_id
                      AND (tenant_id = :tenant_id OR (:tenant_id IS NULL AND tenant_id IS NULL))
                      AND status = 'active'
                      AND relationship_id = ANY(CAST(:relationship_ids AS uuid[]))
                    ORDER BY created_at DESC
                    """
                ),
                {
                    "project_id": project_id,
                    "tenant_id": tenant_id,
                    "relationship_ids": relationship_ids,
                    "current_project_branch_id": current_project_branch_id(),
                },
            ).mappings()
        )

    by_relationship: dict[uuid.UUID, list[OntologyRelationshipContribution]] = defaultdict(list)
    for contribution_row in contribution_rows:
        if contribution_row.relationship_id is not None:
            by_relationship[contribution_row.relationship_id].append(contribution_row)
    return dict(by_relationship)


__all__ = [
    "relationship_evidence_by_id",
    "relationship_summaries_by_id",
    "relationships_by_id",
]
