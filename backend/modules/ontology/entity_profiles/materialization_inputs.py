"""Complete current values for profile materialization and source fingerprints."""

import uuid
from collections.abc import Collection

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import worker_system_access_active
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.permissions.data_access.operation_gate import OperationRefused
from backend.modules.permissions.data_access.record_admission import assert_governed, visible_ids


def admit_materialization_inputs(session: Session, entity_ids: Collection[uuid.UUID]) -> None:
    """A partial reader cannot rebuild a full shared profile."""
    if worker_system_access_active() or not entity_ids:
        return
    assert_governed(session)
    if session.scalar(
        text("SELECT EXISTS(SELECT 1 FROM lodge_hidden_properties('entity',CAST(:ids AS uuid[])))"),
        {"ids": list(entity_ids)},
    ):
        raise OperationRefused("The selected content is not available")


def materialization_entity(session: Session, entity: Entity) -> Entity:
    """A detached value view carrying readable protected values, never a partial input."""
    admit_materialization_inputs(session, [entity.id])
    if not worker_system_access_active() and entity.id not in visible_ids(
        session, entity.project_id, AssetKind.ENTITY, [entity.id]
    ):
        raise OperationRefused("The selected content is not available")
    rendered = render_entity(session, entity)
    if rendered is None:
        raise OperationRefused("The selected content is not available")
    return entity.model_copy(update={"properties": rendered["properties"]})
