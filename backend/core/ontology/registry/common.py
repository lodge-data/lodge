"""Shared projection guards for ontology registry writes."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.ontology.cross_project import (
    foreign_main_entity,
    require_endpoint_reader,
    require_same_tenant,
)
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    ProjectionEnvelope,
    require_projection_envelope,
)


def require_project_envelope(
    envelope: ProjectionEnvelope | None,
    project_id: uuid.UUID,
) -> ProjectionEnvelope:
    envelope = require_projection_envelope(envelope)
    if envelope.project_id != project_id:
        raise ProjectionContractError(
            "projection envelope project_id does not match ontology write project_id"
        )
    return envelope


def assert_tenant_compatible(
    row_tenant_id: uuid.UUID | None,
    envelope: ProjectionEnvelope,
) -> None:
    if row_tenant_id is not None and envelope.tenant_id != row_tenant_id:
        raise ProjectionContractError(
            "projection envelope tenant_id does not match ontology row tenant_id"
        )


def readable_relationship_endpoint(
    session: Session,
    entity_id: uuid.UUID,
    project_id: uuid.UUID,
    role: str,
) -> Entity:
    """The endpoint entity, from the writing project or from another project of its tenant.

    An endpoint outside the writing project must be readable by the writer
    (row-level security hides one that is not, exactly as it hides a missing
    one), belong to the same tenant, be in a project whose ontology the writer
    may read (``ontology.data.read``), and be read on its owner's Main. Whether
    the relationship type declares that project is checked by the caller that
    knows the type (:func:`require_declared_sides`).
    """

    entity = session.get(Entity, entity_id)
    if entity is not None and entity.project_id != project_id:
        owner_project_id = entity.project_id
        require_same_tenant(session, project_id, owner_project_id, role=role)
        require_endpoint_reader(session, owner_project_id, role=role)
        entity = foreign_main_entity(session, entity_id, owner_project_id)
    if entity is None:
        raise ProjectionContractError(
            f"relationship {role} entity does not belong to ontology write project_id"
        )
    return entity


def require_relationship_endpoint(
    session: Session,
    entity_id: uuid.UUID,
    project_id: uuid.UUID,
    role: str,
) -> Entity:
    """A :func:`readable_relationship_endpoint` that is not archived, so it may gain an edge."""

    entity = readable_relationship_endpoint(session, entity_id, project_id, role)
    if entity.archived_at is not None:
        raise ProjectionContractError(
            f"relationship {role} entity is archived and cannot receive new edges"
        )
    return entity


def relationship_tenant_id(
    from_entity: Entity,
    to_entity: Entity,
    envelope: ProjectionEnvelope,
) -> uuid.UUID | None:
    endpoint_tenant_ids = {
        tenant_id
        for tenant_id in (from_entity.tenant_id, to_entity.tenant_id)
        if tenant_id is not None
    }
    if len(endpoint_tenant_ids) > 1:
        raise ProjectionContractError("relationship endpoints belong to different tenants")
    endpoint_tenant_id = next(iter(endpoint_tenant_ids), None)
    assert_tenant_compatible(endpoint_tenant_id, envelope)
    return endpoint_tenant_id or envelope.tenant_id


def entity_output_properties(properties: dict | None) -> list[str]:
    names = {"canonical_name"}
    for key in (properties or {}).keys():
        text = str(key).strip()
        if text:
            names.add(text)
    return sorted(names)
