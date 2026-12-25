"""Ontology graph fact proposal endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.ontology.entity_read_policy import enforce_object_operation
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.service import (
    InvalidGraphFactProposalError,
    accept_graph_fact_proposal,
    proposal_to_public_dict,
    upsert_graph_fact_proposal,
)

router = APIRouter()


class EntityProfileProposalCreate(BaseModel):
    property_name: str = Field(max_length=256)
    proposed_value: Any
    title: str | None = Field(default=None, max_length=256)
    rationale: str | None = Field(default=None, max_length=4000)
    evidence_locator: dict[str, Any] | None = None
    evidence_summary: str | None = Field(default=None, max_length=4000)
    confidence: float | None = Field(default=None, ge=0, le=1)
    assert_now: bool = False


class RelationshipProposalCreate(BaseModel):
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str = Field(max_length=64)
    properties: dict[str, Any] = Field(default_factory=dict)
    title: str | None = Field(default=None, max_length=256)
    rationale: str | None = Field(default=None, max_length=4000)
    evidence_locator: dict[str, Any] | None = None
    evidence_summary: str | None = Field(default=None, max_length=4000)
    confidence: float | None = Field(default=None, ge=0, le=1)
    assert_now: bool = False


def _proposal_response(result, proposal) -> dict[str, Any]:
    return {
        "proposal": proposal_to_public_dict(proposal),
        "created": result.created,
        "suppressed": result.suppressed,
    }


@router.post("/entities/{entity_id}/profile/proposals", status_code=status.HTTP_201_CREATED)
def propose_entity_profile_fact(
    entity_id: uuid.UUID,
    body: EntityProfileProposalCreate,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Create a reviewable profile fact, or assert it immediately with write authority."""

    actor_id = parse_actor(user)
    with get_session() as session:
        entity = session.get(Entity, entity_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Entity not found")
        # Write grade, not govern, even though the admin console's
        # create_fact_proposal route reaches the same
        # upsert_graph_fact_proposal under ontology.build.write. The split is
        # deliberate: this route is narrow (one fixed fact_kind, one entity
        # property), while the console route accepts arbitrary fact_kind,
        # proposal_key, write_scope, projection_run_id, protected and
        # review_policy. Do not unify them without deciding which population
        # each authority should admit.
        verify_project_capability(session, entity.project_id, user, "ontology.data.write")
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="write",
            properties=(body.property_name,),
            not_found_detail="Entity not found",
        )
        verify_project_export_controls(
            session,
            entity.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        title = body.title or f"Review {body.property_name} for {entity.canonical_name}"
        try:
            result = upsert_graph_fact_proposal(
                session,
                tenant_id=entity.tenant_id,
                project_id=entity.project_id,
                fact_kind="profile_fact",
                title=title,
                rationale=body.rationale,
                source_asset_kind=AssetKind.ENTITY,
                source_asset_id=entity.id,
                source_locator={"property": body.property_name},
                evidence_locator=body.evidence_locator,
                evidence_summary=body.evidence_summary,
                confidence=body.confidence,
                target_entity_id=entity.id,
                property_name=body.property_name,
                proposed_value=body.proposed_value,
                proposed_by=actor_id,
            )
            proposal = result.proposal
            if body.assert_now and not result.suppressed:
                proposal = accept_graph_fact_proposal(
                    session,
                    proposal.id,
                    tenant_id=proposal.tenant_id,
                    project_id=proposal.project_id,
                    actor_id=actor_id,
                    note="Manual profile assertion",
                    manual_assertion=True,
                )
        except (InvalidGraphFactProposalError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(proposal)
        return _proposal_response(result, proposal)


@router.post("/relationships/proposals", status_code=status.HTTP_201_CREATED)
def propose_relationship_fact(
    body: RelationshipProposalCreate,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Create a reviewable relationship fact, or assert it immediately with write authority."""

    actor_id = parse_actor(user)
    with get_session() as session:
        source = session.get(Entity, body.from_entity_id)
        target = session.get(Entity, body.to_entity_id)
        if source is None or target is None or source.project_id != target.project_id:
            raise HTTPException(status_code=404, detail="Relationship endpoints not found")
        # Write grade for the reason given at propose_entity_profile_fact:
        # the admin console's create_fact_proposal is the govern-graded,
        # arbitrary-payload path to the same upsert.
        verify_project_capability(session, source.project_id, user, "ontology.data.write")
        for endpoint in (source, target):
            enforce_object_operation(
                session,
                endpoint,
                target_kind="entity",
                operation="write",
                not_found_detail="Relationship endpoints not found",
            )
        verify_project_export_controls(
            session,
            source.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        endpoint_tenant_ids = {
            tenant_id for tenant_id in (source.tenant_id, target.tenant_id) if tenant_id is not None
        }
        if len(endpoint_tenant_ids) > 1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Relationship endpoints belong to different tenants",
            )
        tenant_id = next(iter(endpoint_tenant_ids), None)
        current = session.scalars(
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == source.project_id)
            .where(col(EntityRelationship.from_entity_id) == source.id)
            .where(col(EntityRelationship.to_entity_id) == target.id)
            .where(col(EntityRelationship.relationship_type) == body.relationship_type)
            # A live proposal must not resolve its "current" edge to a
            # managed-pipeline test-run sandbox relationship; an in-scope
            # caller still sees its own rows.
            .where(branch_scope_clause(EntityRelationship))
        ).first()
        title = body.title or f"Review {body.relationship_type.replace('_', ' ')} relationship"
        try:
            result = upsert_graph_fact_proposal(
                session,
                tenant_id=tenant_id,
                project_id=source.project_id,
                fact_kind="relationship",
                title=title,
                rationale=body.rationale,
                proposed_payload={"properties": body.properties},
                current_payload={
                    "relationship_id": str(current.id),
                    "properties": current.properties or {},
                }
                if current is not None
                else {},
                source_asset_kind=AssetKind.ENTITY,
                source_asset_id=source.id,
                source_locator=None,
                evidence_locator=body.evidence_locator,
                evidence_summary=body.evidence_summary,
                confidence=body.confidence,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type=body.relationship_type,
                proposed_by=actor_id,
            )
            proposal = result.proposal
            if body.assert_now and not result.suppressed:
                proposal = accept_graph_fact_proposal(
                    session,
                    proposal.id,
                    tenant_id=proposal.tenant_id,
                    project_id=proposal.project_id,
                    actor_id=actor_id,
                    note="Manual relationship assertion",
                    manual_assertion=True,
                )
        except (InvalidGraphFactProposalError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(proposal)
        return _proposal_response(result, proposal)
