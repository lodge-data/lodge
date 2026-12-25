"""Proposal keying and upsert helpers for inferred relationships."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_graph_fact_proposals import GRAPH_FACT_KIND_RELATIONSHIP
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.service import (
    ProposalUpsertResult,
    stable_graph_fact_proposal_key,
    upsert_graph_fact_proposal,
)
from backend.modules.ontology.inferred_relationships.contracts import (
    INFERRED_RELATIONSHIP_PROJECTOR_KEY,
    PROPOSAL_TITLE_MAX_LENGTH,
    RelationshipInferenceCandidate,
    RelationshipInferenceResult,
)
from backend.modules.ontology.inferred_relationships.payloads import (
    entity_payload,
    review_evidence_summary,
)


def inferred_relationship_projector_id(relationship_type_id: uuid.UUID | str) -> str:
    """Return the concrete projector id for one relationship type."""

    return f"{INFERRED_RELATIONSHIP_PROJECTOR_KEY}:{relationship_type_id}"


def inferred_relationship_write_scope(relationship_type_id: uuid.UUID | str) -> str:
    """Return the proposal/write scope owned by one relationship type."""

    return f"{INFERRED_RELATIONSHIP_PROJECTOR_KEY}:{relationship_type_id}"


def inferred_relationship_proposal_key(
    *,
    relationship_type: str,
    from_entity_id: uuid.UUID | str,
    to_entity_id: uuid.UUID | str,
) -> str:
    """Return the endpoint-only key used to suppress duplicate inference."""

    return stable_graph_fact_proposal_key(
        {
            "projector_key": INFERRED_RELATIONSHIP_PROJECTOR_KEY,
            "fact_kind": GRAPH_FACT_KIND_RELATIONSHIP,
            "relationship_type": str(relationship_type),
            "from_entity_id": str(from_entity_id),
            "to_entity_id": str(to_entity_id),
        }
    )


def upsert_inferred_proposal(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_type: RelationshipTypeDefinition,
    policy: Mapping[str, Any],
    projection_run: OntologyProjectionRun,
    actor_id: uuid.UUID | None,
    candidate: RelationshipInferenceCandidate,
    inference: RelationshipInferenceResult,
) -> ProposalUpsertResult:
    proposal_title = (
        f"Inferred {relationship_type.display_name}: "
        f"{candidate.from_profile.display_name} -> {candidate.to_profile.display_name}"
    )
    payload = {
        "relationship_type_id": str(relationship_type.id),
        "relationship_type": relationship_type.name,
        "properties": {
            **inference.properties,
            "_inferred": {
                "projector_key": INFERRED_RELATIONSHIP_PROJECTOR_KEY,
                "relationship_type_id": str(relationship_type.id),
                "source_projection_run_id": str(projection_run.id),
            },
        },
        "from": entity_payload(candidate.from_entity, candidate.from_profile),
        "to": entity_payload(candidate.to_entity, candidate.to_profile),
    }
    return upsert_graph_fact_proposal(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
        proposal_key=candidate.proposal_key,
        title=truncate_proposal_title(proposal_title),
        proposed_payload=payload,
        current_payload={},
        rationale=inference.rationale,
        protected=True,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=candidate.from_entity.id,
        source_locator=candidate.evidence_locator,
        evidence_locator=candidate.evidence_locator,
        evidence_summary=review_evidence_summary(
            candidate=candidate,
            inference=inference,
        ),
        projection_run_id=projection_run.id,
        projector_id=inferred_relationship_projector_id(relationship_type.id),
        write_scope=inferred_relationship_write_scope(relationship_type.id),
        confidence=inference.confidence,
        from_entity_id=candidate.from_entity.id,
        to_entity_id=candidate.to_entity.id,
        relationship_type=relationship_type.name,
        proposed_by=actor_id,
        review_policy={
            "schema": "lodge.inferred_relationship_review_policy.v1",
            "relationship_type_id": str(relationship_type.id),
            "relationship_type": relationship_type.name,
            "inference_policy": dict(policy),
            "auto_accept_allowed": bool(policy.get("auto_accept")),
        },
    )


def truncate_proposal_title(value: str) -> str:
    value = " ".join(str(value or "").split())
    if len(value) <= PROPOSAL_TITLE_MAX_LENGTH:
        return value
    return f"{value[: PROPOSAL_TITLE_MAX_LENGTH - 3].rstrip()}..."


def should_auto_accept(policy: Mapping[str, Any], confidence: float) -> bool:
    if not bool(policy.get("auto_accept")):
        return False
    threshold = policy.get("auto_accept_threshold")
    return threshold is not None and confidence >= float(threshold)


__all__ = [
    "inferred_relationship_projector_id",
    "inferred_relationship_proposal_key",
    "inferred_relationship_write_scope",
    "should_auto_accept",
    "upsert_inferred_proposal",
]
