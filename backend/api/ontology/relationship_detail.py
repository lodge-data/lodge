"""Ontology relationship detail and property-provenance routes."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
)
from backend.api.ontology.relationship_schemas import RelationshipDetail
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ontology.provenance.properties import list_relationship_property_provenance
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.ontology.read_models.service import relationship_read_model

router = APIRouter()


@router.get("/relationships/{relationship_id}", response_model=documented(RelationshipDetail))
def get_relationship(
    relationship_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Get a relationship detail record with contribution and review history."""
    with get_session() as session:
        relationship = visible_scoped_row_or_none(session, EntityRelationship, relationship_id)
        if relationship is None:
            raise HTTPException(status_code=404, detail="Relationship not found")
        verify_project_capability(session, relationship.project_id, user, "ontology.data.read")
        enforce_entity_content_read(
            session,
            relationship.project_id,
            user,
            asset_kind="relationship",
            asset_id=relationship.id,
        )
        # Row-level security admitted the edge (its access tuple includes both
        # endpoints'); a public read also needs its embed requirement.
        enforce_object_operation(
            session,
            relationship,
            target_kind="relationship",
            operation="read",
            not_found_detail="Relationship not found",
        )
        rendered = relationship_read_model(session, relationship)
        if rendered is None:
            raise HTTPException(status_code=404, detail="Relationship not found")
        rendered["projection"] = {
            **rendered["lineage"],
            "source_asset_kind": rendered["source"]["asset_kind"],
            "source_asset_id": rendered["source"]["asset_id"],
            "source_locator": rendered["locators"]["source"],
            "output_locator": rendered["locators"]["output"],
            "confidence": rendered["confidence"],
            "review_status": rendered["review_status"],
            "freshness": rendered["freshness"],
        }
        rendered["contributions"] = rendered["evidence"]
        rendered["proposals"] = rendered["review"]["proposals"]
        rendered["review_summary"] = {
            "proposal_count": rendered["review"]["proposal_count"],
            "statuses": rendered["review"]["statuses"],
        }
        return rendered


@router.get("/relationships/{relationship_id}/properties/{property_name}/provenance")
def get_relationship_property_provenance(
    relationship_id: uuid.UUID,
    property_name: str,
    limit: int = Query(default=50, ge=1, le=100),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Explain which sources produced one relationship property value."""
    with get_session() as session:
        relationship = visible_scoped_row_or_none(session, EntityRelationship, relationship_id)
        if relationship is None:
            raise HTTPException(status_code=404, detail="Relationship not found")
        verify_project_capability(session, relationship.project_id, user, "ontology.data.read")
        enforce_entity_content_read(
            session,
            relationship.project_id,
            user,
            asset_kind="relationship",
            asset_id=relationship.id,
        )
        # Provenance rows are policed like the edge: a caller not cleared for a
        # protected value of this edge reads none of them. A public read also
        # needs the edge's and this property's embed requirement.
        enforce_object_operation(
            session,
            relationship,
            target_kind="relationship",
            operation="read",
            properties=[property_name],
            not_found_detail="Property provenance not found",
        )
        response = list_relationship_property_provenance(
            session,
            relationship_id=relationship.id,
            tenant_id=relationship.tenant_id,
            project_id=relationship.project_id,
            project_branch_id=relationship.project_branch_id,
            property_name=property_name,
            limit=limit,
        )
        return response


__all__ = ["router"]
