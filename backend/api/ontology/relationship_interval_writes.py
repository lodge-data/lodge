"""Valid-time interval repair for ontology relationships."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.ontology.entity_read_policy import enforce_entity_content_read
from backend.api.ontology.relationship_schemas import RECORD_RESPONSE
from backend.api.ontology.relationship_write_gate import enforce_relationship_write
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.ontology.manual_relationship_edits import (
    record_manual_relationship_interval_edit,
)
from backend.modules.ontology.operations.object_state import ensure_branch_relationship
from backend.modules.ontology.read_models.service import relationship_read_model
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.valid_time import parse_valid_time_cell

router = APIRouter()

# One detail for every refusal: a missing edge, another project's edge, and one
# the caller may not read must be indistinguishable, or the write probes policy.
_NOT_FOUND = "Relationship not found in this project"


class RelationshipValidIntervalRequest(BaseModel):
    """Full-replace repair of an edge's valid-time window.

    Both fields are always applied exactly as given: the caller states the
    whole interval, so a wrongly-stamped bound can be corrected and a
    mistaken interval cleared (both None) without touching anything else.
    """

    project_id: uuid.UUID
    valid_from: str | None = None
    valid_to: str | None = None


def parse_interval_bounds(
    valid_from: str | None, valid_to: str | None
) -> "tuple[datetime | None, datetime | None]":
    try:
        parsed_from = parse_valid_time_cell(valid_from, edge="from", label="valid_from")
        parsed_to = parse_valid_time_cell(valid_to, edge="to", label="valid_to")
        if parsed_from is not None and parsed_to is not None and parsed_from > parsed_to:
            raise MappingValidationError(
                f"valid_from {parsed_from.isoformat()} is after valid_to {parsed_to.isoformat()}."
            )
    except MappingValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return parsed_from, parsed_to


@router.patch("/relationships/{relationship_id}/valid-interval", response_model=RECORD_RESPONSE)
def update_relationship_valid_interval(
    relationship_id: uuid.UUID,
    body: RelationshipValidIntervalRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Set, correct, or clear the valid-time window on a relationship.

    The repair surface for intervals: a bound stamped from a bad source cell
    or a hand-asserted dated fact is fixed here without re-running the
    mapping that produced the edge. Full-replace semantics -- the request
    states the entire interval. An edge the caller may not read answers 404,
    exactly as a missing one does.
    """

    valid_from, valid_to = parse_interval_bounds(body.valid_from, body.valid_to)
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.write")
        relationship = session.get(EntityRelationship, relationship_id)
        if relationship is None or relationship.project_id != body.project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        tenant_id = get_project_tenant_id(session, body.project_id)
        if relationship.tenant_id is not None and relationship.tenant_id != tenant_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        # A caller who cannot read the edge cannot change it. These are the gates
        # GET /relationships/{id} applies, each answering with the missing-edge 404.
        enforce_relationship_write(session, relationship, not_found_detail=_NOT_FOUND)
        # The echo is a read of the edge, so it answers to the content controls
        # GET applies; checked before the write so a refusal writes nothing.
        enforce_entity_content_read(
            session, body.project_id, user, asset_kind="relationship", asset_id=relationship.id
        )
        previous_valid_from = relationship.valid_from
        previous_valid_to = relationship.valid_to
        previous = {
            "valid_from": (
                relationship.valid_from.isoformat() if relationship.valid_from else None
            ),
            "valid_to": relationship.valid_to.isoformat() if relationship.valid_to else None,
        }
        # Correcting a Main-owned edge from a checked-out branch used to reach
        # the flush guard and fail with "cannot mutate a Main resource from
        # this branch", after the interval had already been parsed and the
        # previous value read. Fork the edge into the branch first, exactly as
        # the ontology operation effects do.
        relationship = ensure_branch_relationship(session, relationship)
        relationship.valid_from = valid_from
        relationship.valid_to = valid_to
        session.add(relationship)
        projection_run_id, fingerprints = record_manual_relationship_interval_edit(
            session,
            relationship=relationship,
            actor_id=parse_actor(user),
            actor_email=user.email,
            previous_valid_from=previous_valid_from,
            previous_valid_to=previous_valid_to,
        )
        record_event(
            session=session,
            event_type="ontology.relationship.valid_interval_update",
            actor=user,
            target_type="relationship",
            target_id=str(relationship.id),
            details={
                "project_id": str(body.project_id),
                "projection_run_id": str(projection_run_id),
                "previous": previous,
                "valid_from": valid_from.isoformat() if valid_from else None,
                "valid_to": valid_to.isoformat() if valid_to else None,
                "value_fingerprints": fingerprints,
            },
            required=True,
        )
        rendered = relationship_read_model(session, relationship)
        session.commit()
        if rendered is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        return rendered
