"""Direct writes for sparse entity property observations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_read_policy import enforce_object_operation
from backend.api.ontology.timeseries_schemas import TimeseriesObservationsInserted
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import require_scopes
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.geo.history_placement import place_entities_from_history
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.property_writes.values import PropertyWriteError
from backend.modules.ontology.property_writes.write_plan import refuse_research_time
from backend.modules.ontology.source_writeback.scope import note_manual_edit
from backend.modules.ontology.timeseries.native_shadow import apply_native_shadows
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
)

router = APIRouter(prefix="/entities", tags=["ontology", "entities"])
_MAX_OBSERVATIONS_PER_CALL = 400


class DirectObservationInput(BaseModel):
    observed_at: datetime = Field(
        description="When the source reported the value: when it was read or researched."
    )
    valid_from: datetime | None = Field(
        default=None,
        description=(
            "When the fact began to hold in the world (the date someone started a job, "
            "moved, or began a term), from the source or from research. Not when the "
            "source was read; that is observed_at. If neither gives a start date, ask "
            "the user rather than guessing."
        ),
    )
    valid_to: datetime | None = Field(
        default=None, description="When the fact stopped holding; omit while it still holds."
    )
    value: Any
    value_type: str = Field(pattern="^(number|string|boolean|datetime)$")
    evidence: str = Field(min_length=1, max_length=4000)
    source_locator: dict[str, Any] | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=512)


class DirectObservationBatch(BaseModel):
    project_id: uuid.UUID
    observations: list[DirectObservationInput] = Field(
        min_length=1,
        max_length=_MAX_OBSERVATIONS_PER_CALL,
    )


@router.post(
    "/{entity_id}/timeseries/{property_name}/observations",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_scopes("write:entities"))],
    response_model=documented(TimeseriesObservationsInserted),
)
def insert_entity_timeseries_observations(
    entity_id: uuid.UUID,
    property_name: str,
    body: DirectObservationBatch,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Append sparse native observations without creating a DataTable.

    An entity the caller may not read answers 404, exactly as a missing one does.
    """

    with get_session() as session:
        verify_project_capability(
            session,
            body.project_id,
            user,
            "ontology.data.write",
        )
        entity = session.get(Entity, entity_id)
        if entity is None or entity.project_id != body.project_id or entity.archived_at is not None:
            raise HTTPException(status_code=404, detail="Entity not found.")
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="write",
            properties=(property_name,),
            not_found_detail="Entity not found.",
        )
        # Checked for every item before any is written: a batch is all or nothing.
        try:
            for item in body.observations:
                refuse_research_time(property_name, item.valid_from, item.observed_at)
        except PropertyWriteError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        entity = ensure_branch_entity(session, entity)
        previous = dict(entity.properties or {})
        results: list[dict[str, Any]] = []
        inserted = 0
        value_type_cache: dict[tuple[uuid.UUID, str], str] = {}
        try:
            for item in body.observations:
                observation, created = insert_entity_timeseries_observation(
                    session,
                    entity=entity,
                    property_name=property_name,
                    observed_at=item.observed_at,
                    value=item.value,
                    value_type=item.value_type,
                    evidence=item.evidence,
                    source_locator=item.source_locator,
                    idempotency_key=item.idempotency_key,
                    actor_id=uuid.UUID(str(user.user_id)),
                    valid_from=item.valid_from,
                    valid_to=item.valid_to,
                    value_type_cache=value_type_cache,
                )
                inserted += int(created)
                results.append(
                    {
                        "observation_id": str(observation.id),
                        "observed_at": observation.observed_at.isoformat(),
                        "valid_from": (
                            observation.valid_from.isoformat()
                            if observation.valid_from is not None
                            else None
                        ),
                        "valid_to": (
                            observation.valid_to.isoformat()
                            if observation.valid_to is not None
                            else None
                        ),
                        "created": created,
                    }
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if inserted:
            apply_native_shadows(session, [entity], property_names=[property_name])
            place_entities_from_history(session, [entity], property_names=[property_name])
            # A new latest value of a source-backed property is written to its
            # source cell, or refused (409) before anything commits.
            note_manual_edit(
                session,
                entity,
                flat=None,
                dated={property_name: body.observations[0].value_type},
                previous=previous,
                actor_id=uuid.UUID(str(user.user_id)),
            )
        record_event(
            session=session,
            event_type="ontology.entity_timeseries.observations_inserted",
            actor=user,
            target_type="entity",
            target_id=str(entity.id),
            details={
                "project_id": str(body.project_id),
                "property_name": property_name,
                "inserted": inserted,
                "replayed": len(results) - inserted,
            },
            required=True,
        )
        session.commit()
        return {
            "entity_id": str(entity.id),
            "property_name": property_name,
            "inserted": inserted,
            "replayed": len(results) - inserted,
            "observations": results,
        }
