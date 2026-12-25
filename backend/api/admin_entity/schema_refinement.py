"""Operator-governed schema-refinement API.

``propose`` never writes: it asks the configured LLM for a categorical
restructuring of the project's ontology and returns it for review. ``apply``
writes only the proposal the operator approved (and possibly edited) in the
review panel. Both require the ``ontology.schema.write`` capability -- the same
governance authority as the rest of the entity-type surface -- and are scoped by
``verify_project_access`` so a caller can only refine a project they can see.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.modules.ontology.schema_refiner import (
    InvalidProposalError,
    ProposalShapeError,
    apply,
    proposal_from_mapping,
    propose,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/entity-types/schema-refinement",
    tags=["admin", "ontology"],
)


class ProposeRequest(BaseModel):
    project_id: uuid.UUID = Field(description="Project whose schema to refine.")


class EntityTypeProposalIn(BaseModel):
    """One reviewed entity-type disposition submitted for apply."""

    name: str
    disposition: str
    rationale: str
    parent_type: Optional[str] = None
    attribute_on: Optional[str] = None
    attribute_name: Optional[str] = None
    implies_relationship: bool = False


class RelationshipConsolidationIn(BaseModel):
    deprecate: str
    into: str
    as_alias: bool = True
    rationale: str


class ApplyRequest(BaseModel):
    project_id: uuid.UUID
    entity_types: list[EntityTypeProposalIn] = Field(default_factory=list)
    relationship_consolidations: list[RelationshipConsolidationIn] = Field(default_factory=list)


@router.post("/propose")
async def propose_refinement(
    body: ProposeRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return a reviewable refinement proposal. Writes nothing."""
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.schema.write"
        )
        project = verify_project_access(session, body.project_id, user)
        proposal = await propose(session, project)
        return proposal.to_dict()


@router.post("/apply")
def apply_refinement(
    body: ApplyRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Apply the operator-approved proposal atomically."""
    actor_id = parse_actor(user)
    raw = {
        "entity_types": [item.model_dump() for item in body.entity_types],
        "relationship_consolidations": [
            item.model_dump() for item in body.relationship_consolidations
        ],
    }
    try:
        proposal = proposal_from_mapping(raw)
    except ProposalShapeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.schema.write"
        )
        project = verify_project_access(session, body.project_id, user)
        try:
            result = apply(session, project, proposal, actor_id)
        except InvalidProposalError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        return result.summary()
