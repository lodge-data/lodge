"""Bounded, locked logical relationship inputs for function-backed operations."""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import visible_namespace_ids_sql
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.errors import OperationValidationError


def graph_relationships(
    session: Session,
    run: OntologyOperationRun,
    frontier: set[uuid.UUID],
    direction: str,
    relationship_types: list[str] | None,
    review_statuses: list[str],
    maximum: int,
) -> list[EntityRelationship]:
    """Read physical and bundled edges, retaining their source locks to commit.

    Bound candidates before hydrating values. Re-read after locking to include a
    writer that committed while the locks waited; a changed frontier is retried
    instead of saving a mixture of unlocked graph revisions.
    """
    params = {
        "project_id": run.project_id,
        "tenant_id": run.tenant_id,
        "current_project_branch_id": current_project_branch_id(),
        "frontier_ids": list(frontier),
        "direction": direction,
        "relationship_types": relationship_types,
        "review_statuses": review_statuses,
        "limit": maximum + 1,
    }
    statement = text(
        "SELECT * FROM (" + network_relationships_sql(incident=True) + ") r "
        "WHERE r.review_status=ANY(CAST(:review_statuses AS text[])) "
        "AND (:relationship_types IS NULL "
        "OR r.relationship_type=ANY(CAST(:relationship_types AS text[]))) "
        "ORDER BY r.id LIMIT :limit"
    )

    def read():
        rows = session.execute(statement, params).mappings().all()
        if len(rows) > maximum:
            raise OperationValidationError(
                f"function graph snapshot exceeds max_relationships={maximum}; "
                "narrow the configured traversal"
            )
        return rows

    rows = read()
    ids = [row["id"] for row in rows]
    if not ids:
        return []
    scope = {
        "ids": ids,
        "project": run.project_id,
        "tenant": run.tenant_id,
        "branch": current_project_branch_id(),
    }
    session.execute(
        text(
            "SELECT id FROM entity_relationships WHERE id=ANY(CAST(:ids AS uuid[])) "
            "AND project_id=:project AND tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid) "
            "ORDER BY id FOR UPDATE"
        ),
        scope,
    )
    session.execute(
        text(
            "SELECT 1 FROM tabular_relationship_bundles b WHERE b.project_id=:project "
            "AND b.tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid) "
            "AND b.relationship_ids && CAST(:ids AS uuid[]) "
            f"AND b.branch_scope_id=ANY({visible_namespace_ids_sql(':branch')}) "
            "ORDER BY b.branch_scope_id,b.bundle_id FOR UPDATE"
        ),
        scope,
    )
    current = read()
    if {row["id"] for row in current} != set(ids):
        raise OperationValidationError("function graph inputs changed; retry the operation")
    fields = EntityRelationship.model_fields.keys()
    return [
        EntityRelationship.model_construct(
            **{key: value for key, value in row.items() if key in fields}
        )
        for row in current
    ]
