"""Locked point lookups for an already bounded graph frontier."""

import uuid

from sqlalchemy import bindparam, func, true
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.query_filters import tenant_filter


def graph_entities(
    session: Session, run: OntologyOperationRun, ids: set[uuid.UUID]
) -> list[Entity]:
    if not ids:
        return []
    requested = select(
        func.unnest(bindparam("graph_entity_ids", type_=ARRAY(UUID))).label("id")
    ).subquery()
    ordered = select(requested.c.id).order_by(requested.c.id).offset(0).subquery()
    entity_stmt = select(Entity).where(
        Entity.id == ordered.c.id,
        Entity.project_id == run.project_id,
        col(Entity.archived_at).is_(None),
        branch_scope_clause(Entity),
    )
    entity_stmt = tenant_filter(entity_stmt, Entity, run.tenant_id)
    # OFFSET 0 preserves a point lookup per requested ID instead of flattening
    # into a project-wide scan under RLS estimates. Order IDs before locking.
    locked = entity_stmt.correlate(ordered).offset(0).with_for_update().lateral()
    entity = aliased(Entity, locked)
    statement = (
        select(entity)
        .select_from(ordered.join(locked, true()))
        .order_by(col(entity.id))
        .execution_options(populate_existing=True)
    )
    return list(session.exec(statement, params={"graph_entity_ids": sorted(ids)}).all())
