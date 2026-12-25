"""Revision-aware canonical relationship row queries."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.read_models.branch_entity_identity import canonical_branch_entity_sql
from backend.modules.ontology.read_models.revision_entity_lookup import (
    active_entity_graph_revision_id_for_project,
)
from backend.modules.ontology.read_models.revision_entity_relationship_window import (
    canonical_relationship_rows_for_entity,
    canonical_relationship_window_for_entity,
)
from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
    canonical_relationship_windows_for_entities,
)
from backend.modules.ontology.read_models.revision_relationship_candidates import (
    canonical_relationship_ctes_sql,
    relationship_operation_params,
)
from backend.modules.ontology.read_models.revision_sql import CanonicalRelationshipRow
from backend.modules.permissions.data_access.rules import AccessOperation

_ENDPOINT_FILTER_PREDICATE = """AND (
    filter_ids.from_id IS NULL
    OR cr.canonical_from_entity_id = filter_ids.from_id
)
AND (
    filter_ids.to_id IS NULL
    OR cr.canonical_to_entity_id = filter_ids.to_id
)"""


def canonical_relationship_rows_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    operation: AccessOperation = "read",
    from_entity_id: uuid.UUID | None = None,
    to_entity_id: uuid.UUID | None = None,
    relationship_type: str | None = None,
    limit: int,
    offset: int = 0,
) -> list[CanonicalRelationshipRow]:
    """Return a paged relationship read-model slice through the active revision.

    Physical rows and bundled tabular observations are one candidate set, so a
    bundled mapping's relationships page exactly like stored rows.
    """

    active_revision_id = active_entity_graph_revision_id_for_project(
        session,
        project_id=project_id,
    )

    from_joins, _, from_id = canonical_branch_entity_sql("filters.from_id", "filter_from")
    to_joins, _, to_id = canonical_branch_entity_sql("filters.to_id", "filter_to")

    params: dict[str, object] = {
        "active_revision_id": active_revision_id,
        "project_id": project_id,
        "tenant_id": tenant_id,
        "canonical_from_filter": from_entity_id,
        "canonical_to_filter": to_entity_id,
        "relationship_type": relationship_type,
        "valid_at": None,
        "valid_from": None,
        "valid_to": None,
        "relationship_offset": offset,
        "relationship_limit": limit,
        "current_project_branch_id": current_project_branch_id(),
    }
    params.update(relationship_operation_params(operation))
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True, inline=True)},
            filter_ids AS (
                SELECT {from_id} AS from_id, {to_id} AS to_id
                FROM (SELECT CAST(:canonical_from_filter AS uuid) AS from_id,
                             CAST(:canonical_to_filter AS uuid) AS to_id) filters
                {from_joins}
                {to_joins}
            ),
            {
                canonical_relationship_ctes_sql(
                    per_requested_entity=False,
                    operation=operation,
                    eligible_joins="CROSS JOIN filter_ids",
                    eligible_predicate=_ENDPOINT_FILTER_PREDICATE,
                )
            }
            SELECT
                cr.relationship_id,
                cr.canonical_from_entity_id,
                cr.canonical_to_entity_id
            FROM eligible_relationships cr
            ORDER BY cr.updated_at DESC NULLS LAST, cr.relationship_id ASC
            OFFSET :relationship_offset
            LIMIT :relationship_limit
            """
        ),
        params,
    ).mappings()
    return [
        CanonicalRelationshipRow(
            relationship_id=row["relationship_id"],
            canonical_from_entity_id=row["canonical_from_entity_id"],
            canonical_to_entity_id=row["canonical_to_entity_id"],
        )
        for row in rows
    ]


def canonical_relationship_rows_for_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
    limit_per_entity: int,
    operation: AccessOperation = "read",
) -> tuple[dict[uuid.UUID, list[CanonicalRelationshipRow]], dict[uuid.UUID, int]]:
    """Return bounded canonical relationship windows and totals for multiple entities."""

    windows = canonical_relationship_windows_for_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        limit_per_entity=max(1, limit_per_entity),
        operation=operation,
    )
    return (
        {entity_id: window.rows for entity_id, window in windows.items() if window.rows},
        {entity_id: window.total for entity_id, window in windows.items() if window.rows},
    )


__all__ = [
    "canonical_relationship_window_for_entity",
    "canonical_relationship_rows_for_entity",
    "canonical_relationship_rows_for_project",
    "canonical_relationship_rows_for_entities",
]
