"""Query helpers for projection-run output purges.

Pure read helpers over the projected-output tables for one
(projector_id, write_scope) purge scope. The route handlers and the
purge orchestration live in ``purge.py``.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause, same_scope_sql
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUS_SUPERSEDED,
)
from backend.modules.ontology.relationship_contributions.service import (
    RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_mapping_id_for_relationship_scope,
)


def scope_filters(model: Any, run: OntologyProjectionRun, projector_id: str, write_scope: str):
    filters = [
        col(model.project_id) == run.project_id,
        col(model.projector_id) == projector_id,
        col(model.write_scope) == write_scope,
    ]
    if run.tenant_id is None:
        filters.append(col(model.tenant_id).is_(None))
    else:
        filters.append(col(model.tenant_id) == run.tenant_id)
    filters.append(owned_by_clause(model, run.project_branch_id))
    return filters


def relationship_contribution_count(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
) -> int:
    in_run_scope = same_scope_sql(
        "project_branch_id", ":project_branch_id", left_table="ontology_relationship_evidence"
    )
    return int(
        session.scalar(
            text(
                f"""
                SELECT count(*)::bigint
                FROM ontology_relationship_evidence
                WHERE project_id = :project_id
                  AND tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND {in_run_scope}
                  AND projector_id = :projector_id
                  AND write_scope = :write_scope
                """
            ),
            {
                "project_id": run.project_id,
                "tenant_id": run.tenant_id,
                "project_branch_id": run.project_branch_id,
                "projector_id": projector_id,
                "write_scope": write_scope,
            },
        )
        or 0
    )


def property_provenance_rows(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
) -> list[OntologyPropertyProvenance]:
    stmt = select(OntologyPropertyProvenance).where(
        *scope_filters(OntologyPropertyProvenance, run, projector_id, write_scope)
    )
    return list(session.scalars(stmt).all())


def property_provenance_count(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
) -> int:
    stmt = (
        select(func.count())
        .select_from(OntologyPropertyProvenance)
        .where(*scope_filters(OntologyPropertyProvenance, run, projector_id, write_scope))
    )
    return int(session.scalar(stmt) or 0)


def proposal_rows_for_scope(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
    protected: bool,
) -> list[OntologyGraphFactProposal]:
    stmt = select(OntologyGraphFactProposal).where(
        *scope_filters(OntologyGraphFactProposal, run, projector_id, write_scope)
    )
    if protected:
        stmt = stmt.where(col(OntologyGraphFactProposal.status) == REVIEW_STATUS_MANUAL_ASSERTED)
    else:
        stmt = stmt.where(col(OntologyGraphFactProposal.status) != REVIEW_STATUS_MANUAL_ASSERTED)
        stmt = stmt.where(col(OntologyGraphFactProposal.status) != REVIEW_STATUS_SUPERSEDED)
    return list(session.scalars(stmt).all())


def proposal_count(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
    protected: bool,
) -> int:
    return len(
        proposal_rows_for_scope(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
            protected=protected,
        )
    )


def direct_purgeable_relationships(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
) -> list[EntityRelationship]:
    stmt = select(EntityRelationship).where(
        *scope_filters(EntityRelationship, run, projector_id, write_scope)
    )
    rows: list[EntityRelationship] = []
    for relationship in session.scalars(stmt).all():
        if relationship.review_status == REVIEW_STATUS_MANUAL_ASSERTED:
            continue
        if relationship_has_active_contribution_outside_scope(
            session,
            run=run,
            relationship_id=relationship.id,
            projector_id=projector_id,
            write_scope=write_scope,
        ):
            continue
        rows.append(relationship)
    return rows


def purgeable_relationship_count(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
) -> int:
    scoped_contribs = list(
        session.scalars(
            select(OntologyRelationshipContribution).where(
                *scope_filters(OntologyRelationshipContribution, run, projector_id, write_scope)
            )
        ).all()
    )
    relationship_ids = {
        row.relationship_id for row in scoped_contribs if row.relationship_id is not None
    }
    mapping_id = tabular_mapping_id_for_relationship_scope(projector_id, write_scope)
    if mapping_id is not None:
        compact_ids_stmt = (
            select(TabularRelationshipAssertion.relationship_id)
            .join(
                EntityTabularContribution,
                col(EntityTabularContribution.id)
                == TabularRelationshipAssertion.entity_tabular_contribution_id,
            )
            .where(
                col(EntityTabularContribution.project_id) == run.project_id,
                col(EntityTabularContribution.mapping_id) == mapping_id,
            )
        )
        compact_ids_stmt = compact_ids_stmt.where(
            owned_by_clause(EntityTabularContribution, run.project_branch_id)
        )
        relationship_ids.update(session.scalars(compact_ids_stmt))
    purgeable = 0
    for relationship_id in relationship_ids:
        relationship = session.get(EntityRelationship, relationship_id)
        if relationship is None or relationship.review_status == REVIEW_STATUS_MANUAL_ASSERTED:
            continue
        scoped_contribution_ids = {
            row.id for row in scoped_contribs if row.relationship_id == relationship_id
        }
        if relationship_has_active_contribution_outside_scope(
            session,
            run=run,
            relationship_id=relationship_id,
            projector_id=projector_id,
            write_scope=write_scope,
            excluding_contribution_ids=scoped_contribution_ids,
        ):
            continue
        purgeable += 1
    direct_ids = {
        row.id
        for row in direct_purgeable_relationships(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
        )
    }
    return purgeable + len(direct_ids - relationship_ids)


def relationship_has_active_contribution_outside_scope(
    session: Session,
    *,
    run: OntologyProjectionRun,
    relationship_id: uuid.UUID,
    projector_id: str,
    write_scope: str,
    excluding_contribution_ids: set[uuid.UUID] | None = None,
) -> bool:
    stmt = (
        select(OntologyRelationshipContribution.id)
        .where(col(OntologyRelationshipContribution.relationship_id) == relationship_id)
        .where(col(OntologyRelationshipContribution.project_id) == run.project_id)
        .where(
            col(OntologyRelationshipContribution.status) == RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE
        )
    )
    if run.tenant_id is None:
        stmt = stmt.where(col(OntologyRelationshipContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyRelationshipContribution.tenant_id) == run.tenant_id)
    if excluding_contribution_ids:
        stmt = stmt.where(~col(OntologyRelationshipContribution.id).in_(excluding_contribution_ids))
    stmt = stmt.where(
        (col(OntologyRelationshipContribution.projector_id) != projector_id)
        | (col(OntologyRelationshipContribution.write_scope) != write_scope)
    )
    stmt = stmt.where(owned_by_clause(OntologyRelationshipContribution, run.project_branch_id))
    if session.execute(stmt.limit(1)).first() is not None:
        return True
    mapping_id = tabular_mapping_id_for_relationship_scope(projector_id, write_scope)
    compact_stmt = (
        select(TabularRelationshipAssertion.assertion_id)
        .join(
            EntityTabularContribution,
            col(EntityTabularContribution.id)
            == TabularRelationshipAssertion.entity_tabular_contribution_id,
        )
        .where(
            col(TabularRelationshipAssertion.relationship_id) == relationship_id,
            col(EntityTabularContribution.project_id) == run.project_id,
        )
    )
    if mapping_id is not None:
        compact_stmt = compact_stmt.where(col(EntityTabularContribution.mapping_id) != mapping_id)
    if run.tenant_id is None:
        compact_stmt = compact_stmt.where(col(EntityTabularContribution.tenant_id).is_(None))
    else:
        compact_stmt = compact_stmt.where(col(EntityTabularContribution.tenant_id) == run.tenant_id)
    compact_stmt = compact_stmt.where(
        owned_by_clause(EntityTabularContribution, run.project_branch_id)
    )
    return session.execute(compact_stmt.limit(1)).first() is not None
