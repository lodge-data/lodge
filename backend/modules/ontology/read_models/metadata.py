"""Relationship metadata serialization for ontology read models."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)

RELATIONSHIP_FRESHNESS_FRESH = "fresh"
RELATIONSHIP_FRESHNESS_STALE = "stale"
RELATIONSHIP_FRESHNESS_UNBACKED = "unbacked"


def shared_metadata(
    relationship: EntityRelationship,
    *,
    evidence_rows: Sequence[OntologyRelationshipContribution],
    proposal_rows: Sequence[OntologyGraphFactProposal],
) -> dict[str, Any]:
    evidence = [evidence_item(row) for row in evidence_rows]
    source = source_payload(relationship, evidence_rows)
    lineage = lineage_payload(relationship)
    locators = locator_payload(relationship, evidence_rows)
    freshness = freshness_payload(relationship, evidence_rows)
    review = review_payload(relationship, proposal_rows)
    return {
        "confidence": relationship.confidence,
        "review_status": relationship.review_status,
        "source_kind": freshness["source_kind"],
        "evidence_count": len(evidence),
        "freshness": freshness,
        "source": source,
        "lineage": lineage,
        "locators": locators,
        "evidence": evidence,
        "review": review,
    }


def evidence_item(row: OntologyRelationshipContribution) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "source": {
            "asset_kind": row.source_asset_kind,
            "asset_id": str(row.source_asset_id),
            "materialization_id": (
                str(row.source_materialization_id) if row.source_materialization_id else None
            ),
            "locator": row.source_locator,
        },
        "evidence_locator": row.evidence_locator,
        "evidence_summary": row.evidence_summary,
        "output_locator": row.output_locator,
        "projector_id": row.projector_id,
        "write_scope": row.write_scope,
        "confidence": row.confidence,
        "review_status": row.review_status,
        "status": row.status,
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }


def source_payload(
    relationship: EntityRelationship,
    evidence_rows: Sequence[OntologyRelationshipContribution],
) -> dict[str, Any]:
    first = evidence_rows[0] if evidence_rows else None
    source_asset_kind = relationship.source_asset_kind or (
        first.source_asset_kind if first is not None else None
    )
    source_asset_id = relationship.source_asset_id or (
        first.source_asset_id if first is not None else None
    )
    materialization_id = relationship.source_materialization_id or (
        first.source_materialization_id if first is not None else None
    )
    source_locator = relationship.source_locator or contribution_locator(first)
    return {
        "asset_kind": source_asset_kind,
        "asset_id": str(source_asset_id) if source_asset_id else None,
        "materialization_id": str(materialization_id) if materialization_id else None,
        "locator": source_locator,
    }


def lineage_payload(relationship: EntityRelationship) -> dict[str, Any]:
    return {
        "projection_run_id": (
            str(relationship.projection_run_id) if relationship.projection_run_id else None
        ),
        "projector_id": relationship.projector_id,
        "write_scope": relationship.write_scope,
    }


def locator_payload(
    relationship: EntityRelationship,
    evidence_rows: Sequence[OntologyRelationshipContribution],
) -> dict[str, Any]:
    first = evidence_rows[0] if evidence_rows else None
    source_locator = relationship.source_locator or contribution_locator(first)
    evidence_locators = [
        row.evidence_locator for row in evidence_rows if row.evidence_locator is not None
    ]
    return {
        "source": source_locator,
        "output": relationship.output_locator or relationship_output_locator(relationship),
        "evidence": evidence_locators,
    }


def relationship_output_locator(relationship: EntityRelationship) -> dict[str, str]:
    return {"relationship_id": str(relationship.id)}


def contribution_locator(row: OntologyRelationshipContribution | None) -> dict | None:
    if row is None:
        return None
    return row.source_locator or row.evidence_locator


def freshness_payload(
    relationship: EntityRelationship,
    evidence_rows: Sequence[OntologyRelationshipContribution],
) -> dict[str, Any]:
    active_count = sum(1 for row in evidence_rows if row.status == "active")
    stale_count = sum(1 for row in evidence_rows if row.status == "stale")
    if active_count:
        status = RELATIONSHIP_FRESHNESS_FRESH
    elif stale_count:
        status = RELATIONSHIP_FRESHNESS_STALE
    elif relationship.projection_run_id or relationship.source_asset_kind:
        status = RELATIONSHIP_FRESHNESS_FRESH
    else:
        status = RELATIONSHIP_FRESHNESS_UNBACKED

    updated_values: list[datetime] = [relationship.updated_at]
    updated_values.extend(row.updated_at for row in evidence_rows)
    source = source_payload(relationship, evidence_rows)
    return {
        "status": status,
        "source_kind": source.get("asset_kind"),
        "last_updated_at": iso(max(updated_values, key=datetime_sort_key)),
        "active_evidence_count": active_count,
        "stale_evidence_count": stale_count,
    }


def review_payload(
    relationship: EntityRelationship,
    proposal_rows: Sequence[OntologyGraphFactProposal],
) -> dict[str, Any]:
    statuses = sorted({row.status for row in proposal_rows})
    return {
        "status": relationship.review_status,
        "proposal_count": len(proposal_rows),
        "statuses": statuses,
        "proposals": [public_proposal(row) for row in proposal_rows],
    }


def public_proposal(proposal: OntologyGraphFactProposal) -> dict[str, Any]:
    return {
        "id": str(proposal.id),
        "fact_kind": proposal.fact_kind,
        "status": proposal.status,
        "title": proposal.title,
        "confidence": proposal.confidence,
        "relationship_id": str(proposal.relationship_id) if proposal.relationship_id else None,
        "property_name": proposal.property_name,
        "decided_at": proposal.decided_at.isoformat() if proposal.decided_at else None,
        "superseded_by_id": (str(proposal.superseded_by_id) if proposal.superseded_by_id else None),
        "created_at": proposal.created_at.isoformat(),
    }


def empty_source() -> dict[str, Any]:
    return {
        "asset_kind": None,
        "asset_id": None,
        "materialization_id": None,
        "locator": None,
    }


def empty_lineage() -> dict[str, Any]:
    return {
        "projection_run_id": None,
        "projector_id": None,
        "write_scope": None,
    }


def empty_locators() -> dict[str, Any]:
    return {
        "source": None,
        "output": None,
        "evidence": [],
    }


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def datetime_sort_key(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


__all__ = [
    "RELATIONSHIP_FRESHNESS_FRESH",
    "RELATIONSHIP_FRESHNESS_STALE",
    "RELATIONSHIP_FRESHNESS_UNBACKED",
    "shared_metadata",
]
