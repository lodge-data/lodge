"""Read identity evidence on the viewer's governed connection.

Only confirmed resolver decisions with a live relationship of a declared identity
type join records. A school fielding a program is an ordinary relationship.
"""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope_sql import (
    branch_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.knowledge.identity_resolution_constants import CROSS_PROJECT_LINK_SOURCE_KIND


def neighboring_records(session: Session, ids: set[uuid.UUID], tenant_id: uuid.UUID | None):
    """Return candidate neighbors. The caller must admit each before traversing it."""
    edge = branch_overlay_predicate_sql(
        "r", table="entity_relationships", resource_kind="relationship"
    )
    declaration = branch_overlay_predicate_sql(
        "t", table="relationship_type_definitions", resource_kind="relationship_type"
    )
    decision = branch_overlay_predicate_sql("d", table="entity_resolution_decisions")
    statement = text(f"""
        SELECT DISTINCT r.id, r.project_id, r.from_entity_id, r.to_entity_id, r.to_entity_project_id
        FROM entity_relationships r
        JOIN relationship_type_definitions t ON t.project_id = r.project_id
            AND t.name = r.relationship_type AND t.to_type_project_id = r.to_entity_project_id
            AND t.identifies_same_entity AND t.deprecated_at IS NULL AND {declaration}
        WHERE (r.from_entity_id = ANY(CAST(:ids AS uuid[]))
                OR r.to_entity_id = ANY(CAST(:ids AS uuid[])))
            AND r.tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid)
            AND r.review_status = 'accepted' AND r.from_entity_project_id IS NULL AND {edge}
            AND (r.valid_from IS NULL OR r.valid_from <= now())
            AND (r.valid_to IS NULL OR r.valid_to >= now())
            AND EXISTS (SELECT 1 FROM entity_resolution_decisions d
                WHERE d.project_id = r.project_id AND d.source_entity_id = r.from_entity_id
                  AND d.candidate_entity_id = r.to_entity_id AND d.source_kind = :kind
                  AND d.status = 'rejected' AND d.protected AND d.resolved_outcome = 'same_entity'
                  AND d.prediction_metadata ->> 'link_relationship_type' = t.name AND {decision})
    """)
    return session.execute(
        statement,
        {
            **branch_scope_sql_params(),
            "ids": list(ids),
            "tenant": tenant_id,
            "kind": CROSS_PROJECT_LINK_SOURCE_KIND,
        },
    ).all()
