"""Source evidence shared by bounded and set-based branch readiness checks."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql, same_scope_sql
from backend.models.knowledge.entities import EntityRelationship

_CONTRIBUTION_SAME_BRANCH = same_scope_sql(
    "contribution.project_branch_id",
    "relationship.project_branch_id",
    left_table="ontology_relationship_contributions",
    right_table="entity_relationships",
)

_ASSERTED_CONTRIBUTION = """
      AND contribution.project_id = relationship.project_id
      AND contribution.tenant_id IS NOT DISTINCT FROM relationship.tenant_id
      AND contribution.status = 'active'
      AND contribution.review_status = 'accepted'
      AND contribution.polarity = 'asserted'
      AND contribution.source_asset_id IS NOT NULL
      AND contribution.source_asset_kind <> ''"""

_MAIN_CONTRIBUTION = main_owned_sql("contribution", table="ontology_relationship_contributions")

# Correlated against the fixed ``relationship`` alias in both callers. A source
# assertion on another tenant, project, or branch cannot certify this edge.
#
# The second arm covers a branch working copy of a Main edge. Editing an
# entity on a branch copies every adjacent Main edge onto the branch, re-pointed
# at the entity's copy (``ensure_branch_entity``). The copy carries the edge's
# inline evidence columns, but evidence held as contributions stays on the Main
# row. Merge writes the copy back onto that same Main row, so the Main row's
# accepted assertions certify the copy. Only Main contributions on the exact row
# this copy was branched from count, never another branch's.
CONTRIBUTION_EVIDENCE_SQL = f"""
(EXISTS (
    SELECT 1 FROM ontology_relationship_contributions AS contribution
    WHERE contribution.relationship_id = relationship.id
      AND {_CONTRIBUTION_SAME_BRANCH}{_ASSERTED_CONTRIBUTION}
)
OR EXISTS (
    SELECT 1
    FROM project_branch_changes AS working_copy
    JOIN ontology_relationship_contributions AS contribution
      ON contribution.relationship_id = working_copy.logical_resource_id
    WHERE working_copy.branch_id = relationship.project_branch_id
      AND working_copy.resource_kind = 'relationship'
      AND working_copy.resource_id = relationship.id
      AND working_copy.logical_resource_id <> relationship.id
      AND working_copy.change_type <> 'deleted'
      AND {_MAIN_CONTRIBUTION}{_ASSERTED_CONTRIBUTION}
))
"""


def relationships_without_evidence(
    session: Session, relationships: Sequence[EntityRelationship]
) -> list[str]:
    """Check only the bounded page's edges that lack inline source evidence."""
    candidates: list[uuid.UUID] = [
        relationship.id
        for relationship in relationships
        if not (
            relationship.source_chunk_id
            or relationship.source_asset_id
            or relationship.source_materialization_id
            or relationship.source_locator
            or relationship.projection_run_id
        )
    ]
    if not candidates:
        return []
    supported = set(
        session.scalars(
            text(
                f"SELECT relationship.id FROM entity_relationships AS relationship "
                f"WHERE relationship.id = ANY(CAST(:ids AS uuid[])) "
                f"AND {CONTRIBUTION_EVIDENCE_SQL}"
            ),
            {"ids": candidates},
        )
    )
    return [str(value) for value in candidates if value not in supported]
