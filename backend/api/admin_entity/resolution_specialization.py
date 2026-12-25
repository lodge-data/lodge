"""Admin API for reviewed contract-backed entity-resolution decisions."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from backend.api.admin_entity.resolution_activation import _activate_decision_revision
from backend.api.admin_entity.resolution_review_disclosure import (
    CommittedResolutionReview,
    SpecializedResolutionReview,
    committed_review_receipt,
)
from backend.api.admin_entity.resolution_serialization import (
    DecisionSpecializationBody,
    _decision_to_read,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.service import (
    accept_graph_fact_proposal,
    upsert_graph_fact_proposal,
)
from backend.modules.ontology.identity_resolution.decision_result_access import (
    require_decision_model_reads,
)
from backend.modules.ontology.resolution import (
    InvalidResolutionDecisionError,
    ResolutionDecisionNotFoundError,
    get_decision,
    reject_decision,
)
from backend.modules.ontology.resolution.decision_repair_specialization import (
    validate_specializable_decision,
)
from backend.modules.ontology.specialization import (
    SPECIALIZATION_POLICY_VERSION,
    SPECIALIZATION_RELATIONSHIP_TYPE,
    ensure_specialization_relationship_type,
    require_specialization_endpoints,
)

router = APIRouter()


@router.post(
    "/{decision_id}/specialize",
    response_model=Annotated[
        SpecializedResolutionReview | CommittedResolutionReview, Field(discriminator="type")
    ],
)
def specialize_resolution_decision(
    decision_id: uuid.UUID,
    body: DecisionSpecializationBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> SpecializedResolutionReview | CommittedResolutionReview:
    """Protect an identity pair and accept a directional specialization edge."""

    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            include_all_tenants = tenant_id is None
            existing = get_decision(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                include_all_tenants=include_all_tenants,
            )
            effective_tenant_id = existing.tenant_id if include_all_tenants else tenant_id
            verify_project_access(
                session, existing.project_id, user, capability="ontology.identity_resolution.read"
            )
            require_decision_model_reads(session, [existing], user=user)
            validate_specializable_decision(existing)
            endpoint_ids = {existing.source_entity_id, existing.candidate_entity_id}
            if body.from_entity_id not in endpoint_ids or body.to_entity_id not in endpoint_ids:
                raise InvalidResolutionDecisionError(
                    "specialization endpoints must be the decision endpoints"
                )
            ensure_specialization_relationship_type(
                session,
                tenant_id=effective_tenant_id,
                project_id=existing.project_id,
                created_by=actor_id,
            )
            source, target = require_specialization_endpoints(
                session,
                tenant_id=effective_tenant_id,
                project_id=existing.project_id,
                from_entity_id=body.from_entity_id,
                to_entity_id=body.to_entity_id,
            )
            note = body.note or (
                f"{source.canonical_name} is a specialization/facet of "
                f"{target.canonical_name}; identity merge protected."
            )
            proposal_result = upsert_graph_fact_proposal(
                session,
                tenant_id=effective_tenant_id,
                project_id=existing.project_id,
                fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
                title=(f"{source.canonical_name} specializes {target.canonical_name}")[:256],
                proposed_payload={
                    "properties": {
                        "m3_adjudication": {
                            "decision": "specialization_of",
                            "identity_outcome": "protected_distinct",
                            "policy_version": SPECIALIZATION_POLICY_VERSION,
                            "source_resolution_decision_id": str(existing.id),
                        }
                    }
                },
                rationale=note,
                protected=True,
                source_asset_kind=AssetKind.ENTITY,
                source_asset_id=body.from_entity_id,
                evidence_summary=note,
                projector_id="manual_entity_resolution_specialization",
                write_scope=f"manual_entity_resolution_specialization:{existing.id}",
                confidence=1.0,
                from_entity_id=body.from_entity_id,
                to_entity_id=body.to_entity_id,
                relationship_type=SPECIALIZATION_RELATIONSHIP_TYPE,
                proposed_by=actor_id,
                review_policy={
                    "schema": "lodge.identity_resolution.manual_specialization.v1",
                    "source_resolution_decision_id": str(existing.id),
                    "policy_version": SPECIALIZATION_POLICY_VERSION,
                },
            )
            accepted_proposal = accept_graph_fact_proposal(
                session,
                proposal_result.proposal.id,
                tenant_id=effective_tenant_id,
                project_id=existing.project_id,
                actor_id=actor_id,
                note=note,
            )
            row = reject_decision(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=note,
                include_all_tenants=include_all_tenants,
                resolved_outcome=(
                    "specialization_left_to_right"
                    if body.from_entity_id == existing.source_entity_id
                    else "specialization_right_to_left"
                ),
            )
            _activate_decision_revision(
                session,
                tenant_id=effective_tenant_id,
                project_id=row.project_id,
                decision_id=row.id,
                actor_id=actor_id,
                label=f"Specialized resolution decision {row.id}",
            )
        except ResolutionDecisionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (InvalidResolutionDecisionError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        receipt = committed_review_receipt(session, row, user=user, action="specialize")
        if receipt is not None:
            return receipt
        response = SpecializedResolutionReview(
            type="review_result",
            decision=_decision_to_read(row),
            relationship_proposal_id=accepted_proposal.id,
            from_entity_id=body.from_entity_id,
            to_entity_id=body.to_entity_id,
            relationship_type=SPECIALIZATION_RELATIONSHIP_TYPE,
        )
        receipt = committed_review_receipt(session, row, user=user, action="specialize")
        if receipt is not None:
            return receipt
        return response
