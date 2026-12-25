"""Active entity/relationship type definition lookups for typed graph effects."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.ontology.cross_project import relationship_type_definition
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import active_entity_type_named


def _validate_relationship_endpoints(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    relationship_type: str,
    from_entity: Entity,
    to_entity: Entity,
) -> None:
    _validate_relationship_endpoint_types(
        session,
        operation_type=operation_type,
        relationship_type=relationship_type,
        from_entity_type=from_entity.entity_type,
        to_entity_type=to_entity.entity_type,
    )


def _validate_relationship_endpoint_types(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    relationship_type: str,
    from_entity_type: str,
    to_entity_type: str,
) -> None:
    row = _active_relationship_type(
        session,
        project_id=operation_type.project_id,
        tenant_id=operation_type.tenant_id,
        name=relationship_type,
    )
    if row.from_entity_type not in {ENTITY_TYPE_WILDCARD, from_entity_type}:
        raise OperationValidationError("relationship from_ref does not match relationship type")
    if row.to_entity_type not in {ENTITY_TYPE_WILDCARD, to_entity_type}:
        raise OperationValidationError("relationship to_ref does not match relationship type")


def _active_relationship_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    name: str,
) -> RelationshipTypeDefinition:
    row = relationship_type_definition(session, project_id, name)
    if row is None or row.deprecated_at is not None or row.tenant_id != tenant_id:
        raise OperationValidationError(f"relationship type {name!r} is not active")
    return row


def _require_active_entity_type(
    session: Session,
    operation_type: OntologyOperationTypeDefinition,
    entity_type: str,
) -> EntityTypeDefinition:
    row = active_entity_type_named(
        session,
        tenant_id=operation_type.tenant_id,
        project_id=operation_type.project_id,
        name=entity_type,
    )
    if row is None:
        raise OperationValidationError(f"entity type {entity_type!r} is not active")
    return row
