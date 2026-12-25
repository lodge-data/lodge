"""Focused selection queries for the operations runtime."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, desc, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    REVIEW_PENDING_RUN_STATUSES,
    OntologyOperationRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_survivors import fold_targets
from backend.modules.ontology.operations.query_filters import admitted_operation_runs, tenant_filter


def pending_approval_entity_ids(
    session: Session,
    *,
    project: Project,
    entity_type: str | None,
    entity_types: list[str] | None,
    limit: int,
) -> list[uuid.UUID]:
    # Archived targets are kept here: a run waiting on a merged-away entity
    # belongs to its survivor, which is folded to below. An archived entity no
    # merge folded stays out, as before.
    stmt = (
        select(OntologyOperationRun.target_entity_id, Entity.archived_at)
        .join(Entity, col(Entity.id) == col(OntologyOperationRun.target_entity_id))
        .where(OntologyOperationRun.project_id == project.id)
        .where(col(OntologyOperationRun.status).in_(REVIEW_PENDING_RUN_STATUSES))
        .where(Entity.project_id == project.id)
        .where(branch_scope_clause(OntologyOperationRun))
        .where(branch_scope_clause(Entity))
    )
    stmt = tenant_filter(stmt, OntologyOperationRun, project.tenant_id)
    stmt = tenant_filter(stmt, Entity, project.tenant_id)
    if entity_type is not None:
        stmt = stmt.where(Entity.entity_type == entity_type)
    elif entity_types:
        stmt = stmt.where(col(Entity.entity_type).in_(entity_types))
    stmt = admitted_operation_runs(stmt, project_id=project.id, operation="read")
    stmt = stmt.order_by(
        desc(OntologyOperationRun.updated_at), desc(OntologyOperationRun.id)
    ).limit(limit)
    rows = session.exec(stmt).all()
    survivor = fold_targets(
        session, project_id=project.id, entity_ids=[target_id for target_id, _ in rows]
    )
    return list(
        dict.fromkeys(
            survivor[target_id]
            for target_id, archived_at in rows
            if archived_at is None or survivor[target_id] != target_id
        )
    )
