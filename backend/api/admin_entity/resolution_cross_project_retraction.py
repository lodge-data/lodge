"""Retract cross-project links a run applied to a source that does not single out one target.

``cross_project_resolution.retraction`` decides which links go: those a run
applied itself whose source record holds, or is proposed for, another target of
the same link type. A dry run (the default) lists them; applying removes each
link through the branch deletion path and reopens its decision for review.
Person-decided links and links added by hand are never touched.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlmodel import Session

from backend.api.admin_entity.resolution_run_cross_project import require_active_source_branch
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.api.ontology.relationship_write_gate import enforce_relationship_write
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.modules.asset_graph.assets.network_graph_projection import (
    refresh_network_projection_after_write,
)
from backend.modules.ontology.cross_project_resolution.access import (
    CrossProjectRunRefused,
    link_type,
    require_initiator_capabilities,
    require_projects,
)
from backend.modules.ontology.cross_project_resolution.retraction import (
    RETRACTION_SOURCE,
    Retraction,
    apply_retractions,
    plan_retractions,
)
from backend.modules.ontology.identity_resolution.runs.automatic_runs import active_root_run

router = APIRouter(prefix="/admin/entity-resolution-decisions", tags=["admin", "ontology"])

_NOT_FOUND = "Relationship not found in this project"


class AmbiguousLinkRetractionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID = Field(description="The project that owns the links (the source).")
    target_project_id: uuid.UUID = Field(description="The project the links point into.")
    link_relationship_type: str = Field(
        min_length=1,
        max_length=64,
        description="The declared link type the cross-project runs wrote.",
    )
    dry_run: bool = Field(
        default=True,
        description="List the links that would be retracted without changing anything.",
    )


class RetractedLink(BaseModel):
    decision_id: uuid.UUID
    source_entity_id: uuid.UUID
    source_name: str | None
    target_entity_id: uuid.UUID
    target_name: str | None
    relationship_ids: list[uuid.UUID]
    competing_target_ids: list[uuid.UUID] = Field(
        description="The source's other linked or proposed targets of this link type."
    )


class AmbiguousLinkRetractionRead(BaseModel):
    dry_run: bool
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    target_project_id: uuid.UUID
    link_relationship_type: str
    source_count: int = Field(description="Source records with at least one retracted link.")
    link_count: int = Field(description="Links removed, or that would be on a dry run.")
    retractions: list[RetractedLink] = Field(
        description="Every retracted pair; reopened as a proposed review decision when applied."
    )


def _read(retraction: Retraction) -> RetractedLink:
    decision = retraction.decision
    assert decision.source_entity_id is not None and decision.candidate_entity_id is not None
    return RetractedLink(
        decision_id=decision.id,
        source_entity_id=decision.source_entity_id,
        source_name=(decision.source_entity_snapshot or {}).get("canonical_name"),
        target_entity_id=decision.candidate_entity_id,
        target_name=(decision.candidate_entity_snapshot or {}).get("canonical_name"),
        relationship_ids=[link.id for link in retraction.links],
        competing_target_ids=retraction.competing_target_ids,
    )


def _lock_link_type(
    session: Session, *, project_id: uuid.UUID, branch: uuid.UUID | None, link_name: str
) -> None:
    """Serialize retractions of one link type in one branch scope."""

    key = f"cross-project-retraction:{project_id}:{branch}:{link_name}"
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


@router.post("/retract-ambiguous-links", response_model=AmbiguousLinkRetractionRead)
def retract_ambiguous_cross_project_links(
    body: AmbiguousLinkRetractionBody,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
) -> AmbiguousLinkRetractionRead:
    """Remove links a cross-project run applied to a source that names several targets.

    Selects every link of the type that a run applied itself (never one a
    person accepted or added) whose source record holds, or is proposed for,
    another target of that type. On a dry run (the default) nothing changes.
    Otherwise each link is deleted in the selected branch scope (X-Lodge-Branch-Id)
    and its decision reopened as a proposed review decision naming the
    competing targets, so later runs leave the pair for a person.
    """

    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, "ontology.identity_resolution.configure"
        )
        project = verify_project_access(session, body.project_id, user)
        require_initiator_capabilities(
            session,
            user=user,
            source_project_id=body.project_id,
            target_project_id=body.target_project_id,
        )
        scoped_branch = require_active_source_branch(session, body.project_id)
        try:
            require_projects(
                session,
                source_project_id=body.project_id,
                target_project_id=body.target_project_id,
            )
            link = link_type(
                session,
                source_project_id=body.project_id,
                target_project_id=body.target_project_id,
                relationship_type=body.link_relationship_type.strip().lower(),
                entity_type_name=None,
            )
        except CrossProjectRunRefused as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        if not body.dry_run:
            _lock_link_type(
                session, project_id=body.project_id, branch=scoped_branch, link_name=link.name
            )
            if active_root_run(
                session, project_id=body.project_id, entity_type_name=link.source_entity_type
            ):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    detail="A resolution run of this type is active; retract after it finishes.",
                )
        retractions = plan_retractions(
            session,
            tenant_id=project.tenant_id,
            project_id=body.project_id,
            target_project_id=body.target_project_id,
            link_name=link.name,
        )
        for retraction in retractions:
            for relationship in retraction.links:
                enforce_relationship_write(
                    session, relationship, properties=None, not_found_detail=_NOT_FOUND
                )
        response = AmbiguousLinkRetractionRead(
            dry_run=body.dry_run,
            project_id=body.project_id,
            project_branch_id=scoped_branch,
            target_project_id=body.target_project_id,
            link_relationship_type=link.name,
            source_count=len({r.decision.source_entity_id for r in retractions}),
            link_count=sum(len(r.links) for r in retractions),
            retractions=[_read(retraction) for retraction in retractions],
        )
        if body.dry_run or not retractions:
            return response
        apply_retractions(session, retractions, actor_id=parse_actor(user))
        record_event(
            session=session,
            event_type="ontology.cross_project_link.retract_ambiguous",
            actor=user,
            target_type="project",
            target_id=str(body.project_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"source": RETRACTION_SOURCE, **response.model_dump(mode="json")},
            required=True,
        )
        refresh_network_projection_after_write(
            session, project_id=body.project_id, source=RETRACTION_SOURCE
        )
        session.commit()
        return response


__all__ = ["router"]
