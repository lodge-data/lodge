"""Resolve an exact property key to one visible, unambiguous entity."""

from __future__ import annotations

import uuid

from sqlalchemy import inspect, or_, select
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.ontology.property_filters import text_property_match_clause
from backend.modules.ontology.property_values.scope import visible_property_clause


def resolve_entity_property_key(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_type: str,
    property_name: str,
    value: str,
) -> str | None:
    """The caller authorizes the project; this lookup preserves branch scope."""
    values = inspect(OntologyPropertyValue).local_table.c
    statement = (
        select(values.entity_id)
        .join(Entity, col(Entity.id) == col(values.entity_id))
        .where(col(values.project_id) == project_id)
        .where(col(Entity.project_id) == project_id)
        .where(or_(values.tenant_id.is_(None), values.tenant_id == col(Entity.tenant_id)))
        .where(col(values.property_name) == property_name)
        .where(col(values.entity_id).is_not(None))
        .where(text_property_match_clause(col(values.value_text), [value]))
        .where(col(Entity.entity_type) == entity_type)
        .where(col(Entity.archived_at).is_(None))
        .where(visible_property_clause(values, tenant_id=col(Entity.tenant_id)))
        .where(branch_scope_clause(Entity))
        .limit(2)
    )
    matches = list(session.execute(statement).scalars())
    return str(matches[0]) if len(matches) == 1 and matches[0] is not None else None
