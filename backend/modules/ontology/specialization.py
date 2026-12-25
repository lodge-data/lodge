"""Shared specialization relationship policy for ontology facets."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_ONE,
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.identity_resolution.type_scope import world_entity_types
from backend.modules.ontology.projection.contract import REVIEW_STATUS_ACCEPTED
from backend.modules.ontology.relationship_types.service import create_relationship_type

SPECIALIZATION_RELATIONSHIP_TYPE = "specialization_of"
SPECIALIZATION_DISPLAY_NAME = "Specialization of"
SPECIALIZATION_DESCRIPTION = (
    "Generic facet/container relationship. The source entity is a separately "
    "addressable specialization, facet, subdivision, program, edition, or "
    "contained entity of the broader target entity. This is not identity."
)
SPECIALIZATION_POLICY_VERSION = "lodge.ontology.specialization.v2"


def ensure_specialization_relationship_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    created_by: uuid.UUID | None = None,
) -> RelationshipTypeDefinition:
    """Seed the generic specialization relationship type once per project."""

    stmt = (
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project_id)
        .where(col(RelationshipTypeDefinition.name) == SPECIALIZATION_RELATIONSHIP_TYPE)
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
    )
    if tenant_id is None:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id) == tenant_id)
    existing = session.exec(stmt).first()
    if existing is not None:
        if (
            existing.from_entity_type != ENTITY_TYPE_WILDCARD
            or existing.to_entity_type != ENTITY_TYPE_WILDCARD
            or existing.cardinality != CARDINALITY_MANY_TO_ONE
        ):
            raise ValueError(
                f"{SPECIALIZATION_RELATIONSHIP_TYPE} exists with an incompatible "
                "shape; it must be wildcard -> wildcard, many_to_one"
            )
        return existing

    return create_relationship_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        name=SPECIALIZATION_RELATIONSHIP_TYPE,
        display_name=SPECIALIZATION_DISPLAY_NAME,
        from_entity_type=ENTITY_TYPE_WILDCARD,
        to_entity_type=ENTITY_TYPE_WILDCARD,
        cardinality=CARDINALITY_MANY_TO_ONE,
        description=SPECIALIZATION_DESCRIPTION,
        properties=[],
        inference_enabled=False,
        inference_policy={
            "schema": "lodge.relationship_inference_policy.v1",
            "auto_accept": False,
            "instructions": (
                "Only use for a separately addressable facet/container edge. "
                "Never use it as an identity merge."
            ),
        },
        created_by=created_by,
    )


def specialization_path_exists(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    source_entity_id: uuid.UUID,
    target_entity_id: uuid.UUID,
    max_depth: int = 32,
) -> bool:
    """Return whether source already reaches target by specialization edges."""

    if source_entity_id == target_entity_id:
        return True
    seen = {source_entity_id}
    frontier = {source_entity_id}
    for _depth in range(max(1, max_depth)):
        stmt = (
            select(EntityRelationship.to_entity_id)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(col(EntityRelationship.relationship_type) == SPECIALIZATION_RELATIONSHIP_TYPE)
            .where(col(EntityRelationship.review_status) == REVIEW_STATUS_ACCEPTED)
            .where(col(EntityRelationship.from_entity_id).in_(list(frontier)))
        )
        if tenant_id is None:
            stmt = stmt.where(col(EntityRelationship.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(EntityRelationship.tenant_id) == tenant_id)
        next_nodes = set(session.exec(stmt).all()) - seen
        if target_entity_id in next_nodes:
            return True
        if not next_nodes:
            return False
        seen.update(next_nodes)
        frontier = next_nodes
    return False


def specialization_edge_would_cycle(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
) -> bool:
    """A new from -> to specialization cycles when to already reaches from."""

    return specialization_path_exists(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        source_entity_id=to_entity_id,
        target_entity_id=from_entity_id,
    )


def require_specialization_endpoints(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    registered_world_types: Collection[str] | None = None,
) -> tuple[Entity, Entity]:
    """Load and validate same-project specialization endpoints."""

    if from_entity_id == to_entity_id:
        raise ValueError("specialization_of cannot point an entity at itself")
    source = visible_scoped_row_or_none(session, Entity, from_entity_id)
    target = visible_scoped_row_or_none(session, Entity, to_entity_id)
    if source is None or target is None:
        raise ValueError("specialization_of endpoint does not exist")
    if source.id == target.id:
        raise ValueError("specialization_of cannot point an entity at itself")
    if source.project_id != project_id or target.project_id != project_id:
        raise ValueError("specialization_of endpoint project_id mismatch")
    if source.tenant_id != tenant_id or target.tenant_id != tenant_id:
        raise ValueError("specialization_of endpoint tenant_id mismatch")
    if source.archived_at is not None or target.archived_at is not None:
        raise ValueError("specialization_of endpoint is archived")
    _require_specialization_endpoint_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        source_type=source.entity_type,
        target_type=target.entity_type,
        registered_world_types=registered_world_types,
    )
    if specialization_edge_would_cycle(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        from_entity_id=source.id,
        to_entity_id=target.id,
    ):
        raise ValueError("specialization_of would create a cycle")
    return source, target


def _require_specialization_endpoint_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    source_type: str,
    target_type: str,
    registered_world_types: Collection[str] | None,
) -> None:
    """Require cross-type facets to connect registered world entities.

    The rigid type DAG constrains identity comparability. It cannot constrain
    specialization direction because valid facets commonly cross rigid families,
    such as a facility belonging to an organization or a team belonging to a
    university. Direction is established by the adjudicated relationship evidence.
    """

    if source_type == target_type:
        return

    world_types = (
        registered_world_types
        if registered_world_types is not None
        else world_entity_types(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        )
    )
    block_reason = specialization_endpoint_type_block_reason(
        source_type=source_type,
        target_type=target_type,
        registered_world_types=world_types,
    )
    if block_reason is not None:
        raise ValueError(block_reason)


def specialization_endpoint_type_block_reason(
    *,
    source_type: str,
    target_type: str,
    registered_world_types: Collection[str],
) -> str | None:
    """Return why a facet cannot connect its endpoint types, if any."""

    if source_type == target_type:
        return None
    if source_type in registered_world_types and target_type in registered_world_types:
        return None
    return (
        "cross-type specialization_of requires active world entity type definitions "
        f"for both endpoints ({source_type} -> {target_type})"
    )


__all__ = [
    "SPECIALIZATION_DESCRIPTION",
    "SPECIALIZATION_DISPLAY_NAME",
    "SPECIALIZATION_POLICY_VERSION",
    "SPECIALIZATION_RELATIONSHIP_TYPE",
    "ensure_specialization_relationship_type",
    "require_specialization_endpoints",
    "specialization_endpoint_type_block_reason",
    "specialization_edge_would_cycle",
    "specialization_path_exists",
]
