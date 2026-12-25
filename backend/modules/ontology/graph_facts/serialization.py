"""API serialization helpers for ontology graph fact proposals."""

from __future__ import annotations

from typing import Any

from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal


def proposal_to_dict(proposal: OntologyGraphFactProposal) -> dict[str, Any]:
    """Serialize a proposal for API responses."""
    return {
        "id": str(proposal.id),
        "tenant_id": str(proposal.tenant_id) if proposal.tenant_id else None,
        "project_id": str(proposal.project_id),
        "proposal_key": proposal.proposal_key,
        "fact_kind": proposal.fact_kind,
        "status": proposal.status,
        "protected": proposal.protected,
        "title": proposal.title,
        "rationale": proposal.rationale,
        "proposed_payload": proposal.proposed_payload,
        "current_payload": proposal.current_payload,
        "accepted_payload": proposal.accepted_payload,
        "review_policy": proposal.review_policy,
        "source": {
            "asset_kind": proposal.source_asset_kind,
            "asset_id": str(proposal.source_asset_id) if proposal.source_asset_id else None,
            "materialization_id": (
                str(proposal.source_materialization_id)
                if proposal.source_materialization_id
                else None
            ),
            "locator": proposal.source_locator,
        },
        "evidence": {
            "locator": proposal.evidence_locator,
            "summary": proposal.evidence_summary,
        },
        "projection_run_id": (
            str(proposal.projection_run_id) if proposal.projection_run_id else None
        ),
        "projector_id": proposal.projector_id,
        "write_scope": proposal.write_scope,
        "confidence": proposal.confidence,
        "target_entity_id": str(proposal.target_entity_id) if proposal.target_entity_id else None,
        "from_entity_id": str(proposal.from_entity_id) if proposal.from_entity_id else None,
        "to_entity_id": str(proposal.to_entity_id) if proposal.to_entity_id else None,
        "relationship_type": proposal.relationship_type,
        "relationship_id": str(proposal.relationship_id) if proposal.relationship_id else None,
        "relationship_contribution_id": (
            str(proposal.relationship_contribution_id)
            if proposal.relationship_contribution_id
            else None
        ),
        "property_name": proposal.property_name,
        "proposed_value": proposal.proposed_value,
        "current_value": proposal.current_value,
        "proposed_by": str(proposal.proposed_by) if proposal.proposed_by else None,
        "decided_by": str(proposal.decided_by) if proposal.decided_by else None,
        "decided_at": proposal.decided_at.isoformat() if proposal.decided_at else None,
        "decision_note": proposal.decision_note,
        "superseded_by_id": str(proposal.superseded_by_id) if proposal.superseded_by_id else None,
        "created_at": proposal.created_at.isoformat(),
        "updated_at": proposal.updated_at.isoformat(),
    }


def proposal_to_public_dict(proposal: OntologyGraphFactProposal) -> dict[str, Any]:
    """Serialize a proposal without admin-only lineage and decision internals."""
    return {
        "id": str(proposal.id),
        "project_id": str(proposal.project_id),
        "fact_kind": proposal.fact_kind,
        "status": proposal.status,
        "title": proposal.title,
        "confidence": proposal.confidence,
        "target_entity_id": str(proposal.target_entity_id) if proposal.target_entity_id else None,
        "from_entity_id": str(proposal.from_entity_id) if proposal.from_entity_id else None,
        "to_entity_id": str(proposal.to_entity_id) if proposal.to_entity_id else None,
        "relationship_type": proposal.relationship_type,
        "relationship_id": str(proposal.relationship_id) if proposal.relationship_id else None,
        "property_name": proposal.property_name,
        "decided_at": proposal.decided_at.isoformat() if proposal.decided_at else None,
        "superseded_by_id": str(proposal.superseded_by_id) if proposal.superseded_by_id else None,
        "created_at": proposal.created_at.isoformat(),
        "updated_at": proposal.updated_at.isoformat(),
    }


__all__ = ["proposal_to_dict", "proposal_to_public_dict"]
