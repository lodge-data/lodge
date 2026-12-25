"""Admin API for ontology graph fact proposal review."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import has_tenant_capability, require_tenant_capability
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.modules.ontology.graph_facts.redaction import proposals_to_redacted_dicts
from backend.modules.ontology.graph_facts.service import (
    GraphFactProposalNotFoundError,
    InvalidGraphFactProposalError,
    accept_graph_fact_proposal,
    list_graph_fact_proposals,
    reject_graph_fact_proposal,
    repair_accepted_graph_fact_proposal,
    supersede_graph_fact_proposal,
    upsert_graph_fact_proposal,
)

router = APIRouter(
    prefix="/admin/ontology/fact-proposals",
    tags=["admin", "ontology"],
)


class GraphFactProposalCreate(BaseModel):
    project_id: uuid.UUID
    fact_kind: str = Field(max_length=64)
    proposal_key: str | None = Field(default=None, max_length=512)
    title: str = Field(max_length=256)
    rationale: str | None = Field(default=None, max_length=4000)
    proposed_payload: dict[str, Any] = Field(default_factory=dict)
    current_payload: dict[str, Any] = Field(default_factory=dict)
    protected: bool = True
    source_asset_kind: str | None = Field(default=None, max_length=64)
    source_asset_id: uuid.UUID | None = None
    source_materialization_id: uuid.UUID | None = None
    source_locator: dict[str, Any] | None = None
    evidence_locator: dict[str, Any] | None = None
    evidence_summary: str | None = Field(default=None, max_length=4000)
    projection_run_id: uuid.UUID | None = None
    projector_id: str | None = Field(default=None, max_length=160)
    write_scope: str | None = Field(default=None, max_length=256)
    confidence: float | None = Field(default=None, ge=0, le=1)
    target_entity_id: uuid.UUID | None = None
    from_entity_id: uuid.UUID | None = None
    to_entity_id: uuid.UUID | None = None
    relationship_type: str | None = Field(default=None, max_length=64)
    property_name: str | None = Field(default=None, max_length=256)
    proposed_value: Any = None
    current_value: Any = None
    review_policy: dict[str, Any] = Field(default_factory=dict)


class GraphFactDecision(BaseModel):
    note: str | None = Field(default=None, max_length=4000)


class GraphFactRepairDecision(GraphFactDecision):
    resolved_outcome: Literal[
        "distinct",
        "specialization_left_to_right",
        "specialization_right_to_left",
    ] = "distinct"


class GraphFactRejectDecision(GraphFactDecision):
    protected: bool = True


class GraphFactSupersedeDecision(GraphFactDecision):
    superseded_by_id: uuid.UUID | None = None


def _proposal_or_404(
    session,
    *,
    proposal_id: uuid.UUID,
    user: AuthUser,
) -> OntologyGraphFactProposal:
    row = session.get(OntologyGraphFactProposal, proposal_id)
    if row is None:
        raise HTTPException(status_code=404, detail="graph fact proposal not found")
    verify_project_access(session, row.project_id, user, capability="ontology.build.read")
    return row


def _redacted_proposal(
    session,
    row: OntologyGraphFactProposal,
    user: AuthUser,
) -> dict[str, Any]:
    """One proposal for this caller, with mandatory-marked property values withheld."""
    return _redacted_proposals(session, [row], user)[0]


def _redacted_proposals(
    session,
    rows: list[OntologyGraphFactProposal],
    user: AuthUser,
) -> list[dict[str, Any]]:
    """Render proposals through the caller's governed record access."""
    return proposals_to_redacted_dicts(session, rows, operation="read")


def _graph_fact_error(exc: Exception) -> HTTPException:
    if isinstance(exc, GraphFactProposalNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (InvalidGraphFactProposalError, ValueError)):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    return HTTPException(status_code=500, detail="graph fact proposal operation failed")


@router.get("")
def list_fact_proposals(
    project_id: uuid.UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    fact_kind: str | None = None,
    entity_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        if project_id is not None:
            verify_project_capability(
                session, project_id, user, required_capability="ontology.data.read"
            )
            project = verify_project_access(session, project_id, user)
            tenant_id = project.tenant_id
        elif not has_tenant_capability(user, "tenant.ontology.manage"):
            raise HTTPException(status_code=403, detail="Tenant ontology access required")
        rows = list_graph_fact_proposals(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            status=status_filter,
            fact_kind=fact_kind,
            entity_id=entity_id,
            limit=limit,
        )
        return {"items": _redacted_proposals(session, list(rows), user)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_fact_proposal(
    body: GraphFactProposalCreate,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.build.write")
        project = verify_project_access(session, body.project_id, user)
        try:
            result = upsert_graph_fact_proposal(
                session,
                tenant_id=project.tenant_id,
                project_id=body.project_id,
                fact_kind=body.fact_kind,
                proposal_key=body.proposal_key,
                title=body.title,
                proposed_payload=body.proposed_payload,
                current_payload=body.current_payload,
                rationale=body.rationale,
                protected=body.protected,
                source_asset_kind=body.source_asset_kind,
                source_asset_id=body.source_asset_id,
                source_materialization_id=body.source_materialization_id,
                source_locator=body.source_locator,
                evidence_locator=body.evidence_locator,
                evidence_summary=body.evidence_summary,
                projection_run_id=body.projection_run_id,
                projector_id=body.projector_id,
                write_scope=body.write_scope,
                confidence=body.confidence,
                target_entity_id=body.target_entity_id,
                from_entity_id=body.from_entity_id,
                to_entity_id=body.to_entity_id,
                relationship_type=body.relationship_type,
                property_name=body.property_name,
                proposed_value=body.proposed_value,
                current_value=body.current_value,
                proposed_by=actor_id,
                review_policy=body.review_policy,
            )
        except Exception as exc:
            raise _graph_fact_error(exc) from exc
        record_event(
            session=session,
            event_type="admin.ontology_graph_fact_proposal.create",
            actor=user,
            target_type="ontology_graph_fact_proposal",
            target_id=str(result.proposal.id),
            details={
                "project_id": str(body.project_id),
                "fact_kind": result.proposal.fact_kind,
                "status": result.proposal.status,
                "suppressed": result.suppressed,
            },
        )
        session.commit()
        session.refresh(result.proposal)
        return {
            "proposal": _redacted_proposal(session, result.proposal, user),
            "created": result.created,
            "suppressed": result.suppressed,
        }


@router.get("/{proposal_id}")
def get_fact_proposal(
    proposal_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    with get_session() as session:
        row = _proposal_or_404(session, proposal_id=proposal_id, user=user)
        return _redacted_proposal(session, row, user)


@router.post("/{proposal_id}/accept")
def accept_fact_proposal(
    proposal_id: uuid.UUID,
    body: GraphFactDecision,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    actor_id = parse_actor(user)
    with get_session() as session:
        row = _proposal_or_404(session, proposal_id=proposal_id, user=user)
        try:
            accepted = accept_graph_fact_proposal(
                session,
                row.id,
                tenant_id=row.tenant_id,
                project_id=row.project_id,
                actor_id=actor_id,
                note=body.note,
            )
        except Exception as exc:
            raise _graph_fact_error(exc) from exc
        record_event(
            session=session,
            event_type="admin.ontology_graph_fact_proposal.accept",
            actor=user,
            target_type="ontology_graph_fact_proposal",
            target_id=str(accepted.id),
            details={"project_id": str(accepted.project_id), "fact_kind": accepted.fact_kind},
        )
        session.commit()
        session.refresh(accepted)
        return _redacted_proposal(session, accepted, user)


@router.post("/{proposal_id}/reject")
def reject_fact_proposal(
    proposal_id: uuid.UUID,
    body: GraphFactRejectDecision,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    actor_id = parse_actor(user)
    with get_session() as session:
        row = _proposal_or_404(session, proposal_id=proposal_id, user=user)
        try:
            rejected = reject_graph_fact_proposal(
                session,
                row.id,
                tenant_id=row.tenant_id,
                project_id=row.project_id,
                actor_id=actor_id,
                note=body.note,
                protected=body.protected,
            )
        except Exception as exc:
            raise _graph_fact_error(exc) from exc
        record_event(
            session=session,
            event_type="admin.ontology_graph_fact_proposal.reject",
            actor=user,
            target_type="ontology_graph_fact_proposal",
            target_id=str(rejected.id),
            details={"project_id": str(rejected.project_id), "fact_kind": rejected.fact_kind},
        )
        session.commit()
        session.refresh(rejected)
        return _redacted_proposal(session, rejected, user)


@router.post("/{proposal_id}/repair")
def repair_fact_proposal(
    proposal_id: uuid.UUID,
    body: GraphFactRepairDecision,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    actor_id = parse_actor(user)
    with get_session() as session:
        row = _proposal_or_404(session, proposal_id=proposal_id, user=user)
        try:
            repaired = repair_accepted_graph_fact_proposal(
                session,
                row.id,
                tenant_id=row.tenant_id,
                project_id=row.project_id,
                actor_id=actor_id,
                note=body.note,
                resolved_outcome=body.resolved_outcome,
            )
        except Exception as exc:
            raise _graph_fact_error(exc) from exc
        record_event(
            session=session,
            event_type="admin.ontology_graph_fact_proposal.repair",
            actor=user,
            target_type="ontology_graph_fact_proposal",
            target_id=str(repaired.id),
            details={"project_id": str(repaired.project_id), "fact_kind": repaired.fact_kind},
        )
        session.commit()
        session.refresh(repaired)
        return _redacted_proposal(session, repaired, user)


@router.post("/{proposal_id}/supersede")
def supersede_fact_proposal(
    proposal_id: uuid.UUID,
    body: GraphFactSupersedeDecision,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    actor_id = parse_actor(user)
    with get_session() as session:
        row = _proposal_or_404(session, proposal_id=proposal_id, user=user)
        try:
            superseded = supersede_graph_fact_proposal(
                session,
                row.id,
                tenant_id=row.tenant_id,
                project_id=row.project_id,
                actor_id=actor_id,
                note=body.note,
                superseded_by_id=body.superseded_by_id,
            )
        except Exception as exc:
            raise _graph_fact_error(exc) from exc
        record_event(
            session=session,
            event_type="admin.ontology_graph_fact_proposal.supersede",
            actor=user,
            target_type="ontology_graph_fact_proposal",
            target_id=str(superseded.id),
            details={"project_id": str(superseded.project_id), "fact_kind": superseded.fact_kind},
        )
        session.commit()
        session.refresh(superseded)
        return _redacted_proposal(session, superseded, user)
