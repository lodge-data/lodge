"""Delete one native time-series observation (a dated property entry) on an entity.

These are the rows ``POST .../timeseries/{property_name}/observations`` writes,
for example a person's location entry valid from August 2022. Reads at raw
granularity return each one's ``observation_id``.

Branch rule: an observation the checked-out branch wrote is deleted from the
branch. An observation owned by Main cannot be removed from a branch, because
observations carry no branch tombstone; that request answers 409 and names
Main, so the caller switches to Main (or closes the interval with a new
observation on the branch) instead of getting a silent no-op or a 500.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_read_policy import enforce_object_operation
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import require_scopes
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.modules.ontology.geo.history_placement import place_entities_from_history
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.source_writeback.scope import note_manual_edit
from backend.modules.ontology.timeseries.native_shadow import apply_native_shadows
from backend.modules.ontology.timeseries.resolution_sources import source_owners
from backend.modules.project_branches.scope_refusals import cross_scope_write_detail

router = APIRouter(prefix="/entities", tags=["ontology", "entities"])

_NOT_FOUND = "Observation not found."
_ENTITY_NOT_FOUND = "Entity not found."


@router.delete(
    "/{entity_id}/timeseries/{property_name}/observations/{observation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_scopes("write:entities"))],
)
def delete_entity_timeseries_observation(
    entity_id: uuid.UUID,
    property_name: str,
    observation_id: uuid.UUID,
    request: Request,
    project_id: uuid.UUID = Query(..., description="Project the entity belongs to."),
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Delete one observation by its `observation_id`.

    The property's current value and map placement are recomputed from the
    remaining history. An entity the caller may not read answers 404, exactly
    as a missing one does. On a branch, an observation owned by Main answers
    409: switch to Main to delete it.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        entity = visible_scoped_row_or_none(session, Entity, entity_id)
        if entity is None or entity.project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_ENTITY_NOT_FOUND)
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="write",
            properties=(property_name,),
            not_found_detail=_ENTITY_NOT_FOUND,
        )
        # The entity's history includes its sources: the Main row a branch copy
        # was forked from, and entities merged into it. An observation on any
        # of them is this entity's entry, exactly as the read path shows it.
        sources = {
            source_id
            for source_id, owners in source_owners(
                session, entity_ids=[entity.id], tenant_id=entity.tenant_id, project_id=project_id
            ).items()
            if entity.id in owners
        }
        sources.add(entity.id)
        sources.add(entity_id)
        observation = session.exec(
            select(EntityTimeSeriesObservation)
            .where(EntityTimeSeriesObservation.id == observation_id)
            .where(EntityTimeSeriesObservation.project_id == project_id)
            .where(EntityTimeSeriesObservation.property_name == property_name)
        ).one_or_none()
        if (
            observation is None
            or observation.entity_id not in sources
            or observation.tenant_id != entity.tenant_id
        ):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        refusal = cross_scope_write_detail(observation, noun="observation", action="delete it")
        if refusal is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refusal)
        snapshot = {
            "observed_at": observation.observed_at.isoformat(),
            "valid_from": observation.valid_from.isoformat() if observation.valid_from else None,
            "valid_to": observation.valid_to.isoformat() if observation.valid_to else None,
            "value": observation.value,
            "value_type": observation.value_type,
            "evidence": observation.evidence,
            "source_locator": observation.source_locator,
            "owner_entity_id": str(observation.entity_id),
        }
        previous = dict(entity.properties or {})
        session.delete(observation)
        session.flush()
        if current_project_branch_id() is not None:
            # The recomputed current value lands on the branch's copy, never Main.
            entity = ensure_branch_entity(session, entity)
        apply_native_shadows(session, [entity], property_names=[property_name])
        place_entities_from_history(session, [entity], property_names=[property_name])
        # The value now shown is written to the source cell it came from, or
        # the delete is refused (409) before anything commits.
        note_manual_edit(
            session,
            entity,
            flat=None,
            dated={property_name: str(snapshot["value_type"])},
            previous=previous,
            actor_id=uuid.UUID(str(user.user_id)),
        )
        record_event(
            session=session,
            event_type="ontology.entity_timeseries.observation_deleted",
            actor=user,
            target_type="entity",
            target_id=str(entity.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "project_id": str(project_id),
                "property_name": property_name,
                "observation_id": str(observation_id),
                "observation": snapshot,
            },
            required=True,
        )
        session.commit()


__all__ = ["router"]
