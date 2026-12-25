"""Record that a property's value changed over time, in one step.

A flat value that would replace a different one is refused by every entity
write: only the writer knows whether the old value was a mistake (a
correction, named in ``corrects``) or the fact changed. This route is the
second answer. In one transaction it makes the property time-varying on its
entity type when it is not yet, keeps the old value in the entity's history,
and writes the new value dated from when it changed.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_read_policy import enforce_object_operation
from backend.api.response_docs import OpenResponse, documented
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import require_scopes
from backend.core.ops.audit_log import record_event
from backend.core.utils.datetime import to_aware_utc
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_TEMPORAL,
    PROPERTY_TYPE_STRING,
)
from backend.modules.ontology.entity_profiles.service import require_profile_write
from backend.modules.ontology.entity_types.crud import (
    get_type_definition_by_name,
    update_type_definition,
)
from backend.modules.ontology.entity_types.validation import InvalidPropertyError
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.property_writes.changes import record_property_change
from backend.modules.ontology.property_writes.schema import (
    observation_value_type,
    write_schemas_by_type,
)
from backend.modules.ontology.property_writes.values import (
    PropertyWriteError,
    coerce_property_value,
)
from backend.modules.ontology.property_writes.write_plan import refresh_after_dated_writes
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.ontology.source_writeback.scope import (
    SourceWritebackRefused,
    note_manual_edit,
)
from backend.modules.permissions.data_access.operation_gate import (
    FieldWriteRefused,
    OperationRefused,
)

router = APIRouter(prefix="/entities", tags=["ontology", "entities"])


class EntityPropertyChange(BaseModel):
    project_id: uuid.UUID
    value: Any = Field(description="The value the property holds from changed_on.")
    changed_on: datetime = Field(
        description="When the new value began to hold in the world, from the source."
    )
    previous_since: datetime | None = Field(
        default=None,
        description=(
            "When the value being replaced began to hold, if known. Without it, the old "
            "value is kept as holding just before the change, which the change itself "
            "establishes; no start date is invented."
        ),
    )
    evidence: str | None = Field(
        default=None,
        max_length=4000,
        description="Where the change is known from.",
    )


class EntityPropertyChangeRecorded(OpenResponse):
    entity_id: uuid.UUID
    property_name: str
    made_temporal: bool = Field(
        description="True when this call made the property time-varying on its type."
    )
    previous_observation_id: uuid.UUID
    observation_id: uuid.UUID
    source_writeback: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "What happened to the source cells the value came from: one item per mapping, "
            "with status written, overwritten, unchanged, or not_written and the reason."
        ),
    )


@router.post(
    "/{entity_id}/properties/{property_name}/changes",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_scopes("write:entities"))],
    response_model=documented(EntityPropertyChangeRecorded),
)
def record_entity_property_change(
    entity_id: uuid.UUID,
    property_name: str,
    body: EntityPropertyChange,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Record that a property's value changed over time, keeping the old value.

    Use this when a record's value is no longer true because the fact changed
    (someone moved, took a new job, a status moved on), not because it was
    wrong; a wrong value is corrected with update_entity_profile and the
    property named in `corrects`. In one transaction: the property becomes
    time-varying on the entity's type if it is not already (which needs
    permission to edit the ontology schema), the current value is kept in the
    entity's history (from previous_since to changed_on, or as holding just
    before changed_on), and the new value is written dated from changed_on.
    The entity must hold a current value to change; for a value it never had,
    write a dated value directly. An entity the caller may not read answers
    404, exactly as a missing one does.
    """

    name = property_name.strip()
    changed_on = to_aware_utc(body.changed_on)
    previous_since = to_aware_utc(body.previous_since) if body.previous_since else None
    if previous_since is not None and previous_since >= changed_on:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="previous_since must be before changed_on.",
        )
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.write")
        entity = session.get(Entity, entity_id)
        if entity is None or entity.project_id != body.project_id or entity.archived_at is not None:
            raise HTTPException(status_code=404, detail="Entity not found.")
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="write",
            not_found_detail="Entity not found.",
        )
        try:
            # The same property write gate a profile edit answers: a caller who
            # may not write a property may not change it.
            require_profile_write(session, entity, (name,))
        except FieldWriteRefused:
            raise
        except OperationRefused as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"property {name!r} is restricted and cannot be edited",
            ) from exc
        # A protected value lives outside the public document; the caller passed
        # the write gate for it, so read it through the governed renderer.
        rendered = render_entity(session, entity)
        previous = (rendered or {}).get("properties", {}).get(name)
        if name.startswith("_") or previous is None or previous == "" or previous == []:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"{name!r} holds no current value on this entity, so there is nothing "
                    "to change. Write the value dated instead: update_entity_profile with "
                    f'{{"{name}": {{"value": ..., "valid_from": "<when it began>"}}}}.'
                ),
            )
        schema = write_schemas_by_type(
            session,
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
            entity_types=[entity.entity_type],
            property_names=[name],
        ).get(entity.entity_type)
        definition = dict((schema.definition(name) if schema else None) or {})
        definition.setdefault("type", _declared_type_of(body.value))
        try:
            value = coerce_property_value(
                name, definition, body.value, entity_type=entity.entity_type
            )
        except PropertyWriteError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        made_temporal = schema is None or schema.time_varying(name) is None
        if made_temporal:
            verify_project_capability(session, body.project_id, user, "ontology.schema.write")
            _make_time_varying(session, entity, name, definition)
        entity = ensure_branch_entity(session, entity)
        value_type = observation_value_type(definition.get("type"))
        evidence = body.evidence or "Recorded as a change of value."
        actor_id = uuid.UUID(str(user.user_id))
        try:
            recorded = record_property_change(
                session,
                entity=entity,
                name=name,
                value=value,
                value_type=value_type,
                changed_on=changed_on,
                observed_at=datetime.now(changed_on.tzinfo),
                evidence=evidence,
                actor_id=actor_id,
                previous=previous,
                previous_since=previous_since,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if recorded.previous is None:
            # Unreachable: a missing current value was refused above.
            raise RuntimeError("the replaced value was not kept in the history")
        refresh_after_dated_writes(session, [entity], property_names=[name])
        try:
            source_writeback = note_manual_edit(
                session,
                entity,
                flat=None,
                dated={name: value_type},
                previous={name: previous},
                actor_id=actor_id,
            )
        except SourceWritebackRefused as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail()) from exc
        record_event(
            session=session,
            event_type="ontology.entity_property.change_recorded",
            actor=user,
            target_type="entity",
            target_id=str(entity.id),
            details={
                "project_id": str(body.project_id),
                "property_name": name,
                "made_temporal": made_temporal,
                "changed_on": changed_on.isoformat(),
                "previous_since": previous_since.isoformat() if previous_since else None,
            },
            required=True,
        )
        session.commit()
        return {
            "entity_id": str(entity.id),
            "property_name": name,
            "made_temporal": made_temporal,
            "previous_observation_id": str(recorded.previous.id),
            "observation_id": str(recorded.current.id),
            "source_writeback": source_writeback,
        }


def _make_time_varying(session: Any, entity: Entity, name: str, definition: dict[str, Any]) -> None:
    """Mark ``name`` temporal on ``entity``'s type, declaring it when it is not."""

    row = get_type_definition_by_name(
        session, tenant_id=entity.tenant_id, project_id=entity.project_id, name=entity.entity_type
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Entity type not found.")
    properties = [dict(prop) for prop in row.properties or []]
    declared = next((prop for prop in properties if prop.get("name") == name), None)
    if declared is None:
        properties.append({"name": name, "type": definition["type"], PROPERTY_TEMPORAL: True})
    else:
        declared[PROPERTY_TEMPORAL] = True
    try:
        update_type_definition(session, type_id=row.id, properties=properties)
    except InvalidPropertyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _declared_type_of(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return PROPERTY_TYPE_STRING


__all__ = ["router"]
