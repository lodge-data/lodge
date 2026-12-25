"""Accepting a review decision that matches records of two projects.

The decision came from a cross-project resolution run (``cross_project_resolution``).
Accepting it never merges: it links this project's record to the other project's
record with the run's declared relationship type, written as the reviewer through
the same registry path as the manual link route, and closes the decision as a
protected non-merge whose resolved outcome is ``same_entity``
(``cross_project_resolution.links``).
"""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session

from backend.api.admin_entity.resolution_run_cross_project import (
    readable_decisions,
    review_entity_snapshots,
)
from backend.api.admin_entity.resolution_serialization import (
    DecisionAcceptBody,
    EntityResolutionDecisionRead,
    _decision_to_read,
)
from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.modules.asset_graph.assets.network_graph_projection import (
    refresh_network_projection_after_write,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.cross_project_resolution.access import (
    CrossProjectRunRefused,
    link_type,
)
from backend.modules.ontology.cross_project_resolution.links import (
    LINK_TYPE_KEY,
    SAME_ENTITY_OUTCOME,
    TARGET_PROJECT_KEY,
    create_link,
)
from backend.modules.ontology.projection.contract import ProjectionContractError
from backend.modules.ontology.resolution import reject_decision
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)


class LinkedResolutionReview(BaseModel):
    """An accepted cross-project match: a link, not a merge."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["link_result"]
    decision: EntityResolutionDecisionRead
    relationship_id: uuid.UUID
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str


def accept_cross_project_decision(
    session: Session,
    *,
    decision: EntityResolutionDecision,
    body: DecisionAcceptBody,
    user: AuthUser,
    actor_id: Optional[uuid.UUID],
    decided_via: Optional[str],
) -> LinkedResolutionReview:
    """Link the pair and close the decision in the caller's transaction, then commit."""

    if not readable_decisions(session, [decision], user=user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="resolution decision not found")
    if decision.status != RESOLUTION_DECISION_PROPOSED:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="only proposed resolution decisions can be accepted"
        )
    if decision.source_entity_id is None or decision.candidate_entity_id is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="resolution decision no longer has two live endpoints",
        )
    if body.keeper_entity_id != decision.source_entity_id:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "a cross-project match keeps both records and links them; keeper_entity_id "
                "must name this project's record, the decision's source_entity_id"
            ),
        )
    if body.canonical_name:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="a cross-project link renames neither record; omit canonical_name",
        )
    metadata = decision.prediction_metadata or {}
    target_project_id = uuid.UUID(str(metadata[TARGET_PROJECT_KEY]))
    # ``readable_decisions`` above checked the reader's access to the other project's record.
    verify_project_capability(session, decision.project_id, user, "ontology.data.write")
    source = session.get(Entity, decision.source_entity_id)
    if source is None or source.archived_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="this project's record is no longer active"
        )
    # As the manual link route: ``write`` on this project's record, ``read`` on the other.
    try:
        require_operation(session, decision.project_id, AssetKind.ENTITY, source.id, "write")
        require_operation(
            session, target_project_id, AssetKind.ENTITY, decision.candidate_entity_id, "read"
        )
    except OperationRefused as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail="resolution decision not found"
        ) from exc
    try:
        link = link_type(
            session,
            source_project_id=decision.project_id,
            target_project_id=target_project_id,
            relationship_type=str(metadata[LINK_TYPE_KEY]),
            entity_type_name=source.entity_type,
        )
        relationship = create_link(
            session,
            tenant_id=decision.tenant_id,
            project_id=decision.project_id,
            source_entity_id=decision.source_entity_id,
            target_entity_id=decision.candidate_entity_id,
            link=link,
            actor_id=actor_id,
            metadata={"resolution_decision_id": str(decision.id)},
        )
    except (CrossProjectRunRefused, ProjectionContractError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    closed = reject_decision(
        session,
        decision_id=decision.id,
        tenant_id=decision.tenant_id,
        actor_id=actor_id,
        note=body.note,
        resolved_outcome=SAME_ENTITY_OUTCOME,
        decided_via=decided_via,
    )
    refresh_network_projection_after_write(
        session, project_id=decision.project_id, source="entity_resolution_cross_project_link"
    )
    relationship_id = relationship.id
    from_entity_id, to_entity_id = relationship.from_entity_id, relationship.to_entity_id
    session.commit()
    session.refresh(closed)
    return LinkedResolutionReview(
        type="link_result",
        decision=_decision_to_read(
            closed, live_snapshots=review_entity_snapshots(session, [closed])
        ),
        relationship_id=relationship_id,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        relationship_type=link.name,
    )


__all__ = ["LinkedResolutionReview", "accept_cross_project_decision"]
