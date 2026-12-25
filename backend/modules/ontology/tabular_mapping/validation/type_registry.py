"""Entity and relationship type registry validation for tabular mappings."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import OntologySchema
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.tabular_mapping.common import _NAME_RE, MappingValidationError


def entity_type_exists(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    name: str,
) -> bool:
    if not _NAME_RE.match(name):
        raise MappingValidationError(
            f"entity_type {name!r} must be lowercase snake_case and at most 64 chars."
        )
    stmt = select(EntityTypeDefinition.id).where(col(EntityTypeDefinition.name) == name)
    if tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    stmt = stmt.where(col(EntityTypeDefinition.deprecated_at).is_(None))
    if session.scalar(stmt) is not None:
        return True
    schema = session.scalar(
        select(OntologySchema).where(col(OntologySchema.project_id) == project_id)
    )
    if schema is None:
        return False
    return any(
        isinstance(item, dict) and item.get("name") == name for item in schema.entity_types or []
    )


def relationship_type_exists(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    name: str,
) -> bool:
    if not _NAME_RE.match(name):
        raise MappingValidationError(
            f"relationship_type {name!r} must be lowercase snake_case and at most 64 chars."
        )
    stmt = select(RelationshipTypeDefinition.id).where(col(RelationshipTypeDefinition.name) == name)
    if tenant_id is None:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(col(RelationshipTypeDefinition.project_id) == project_id)
    stmt = stmt.where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
    if session.scalar(stmt) is not None:
        return True
    schema = session.scalar(
        select(OntologySchema).where(col(OntologySchema.project_id) == project_id)
    )
    if schema is None:
        return False
    return any(
        isinstance(item, dict) and item.get("name") == name
        for item in schema.relationship_types or []
    )


def entity_type_stratum(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    name: str,
) -> str | None:
    """The live registry row's stratum for ``name``, or None if absent."""
    stmt = select(EntityTypeDefinition.stratum).where(col(EntityTypeDefinition.name) == name)
    if tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    stmt = stmt.where(col(EntityTypeDefinition.deprecated_at).is_(None))
    return session.scalar(stmt)
