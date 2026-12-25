"""Walk a relationship neighbourhood in one request.

An app that shows a graph neighbourhood (a coaching lineage, an org chart, a
supply chain) used to read it hop by hop, one round trip per hop. This route
walks it on the server, one set-wise statement per depth, under exactly the
access, tenant and branch rules the relationship reads apply.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_ref_reads import resolve_selected_ids
from backend.api.ontology.entity_relationships import validate_relationship_time_window
from backend.api.ontology.relationship_traverse_cache import traverse_lookup
from backend.api.ontology.relationship_traverse_compute import TRAVERSE_SURFACE, compute_traversal
from backend.api.ontology.relationship_traverse_models import (
    RelationshipTraversal,
    RelationshipTraverseRequest,
)
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.modules.ontology.read_model_entities import project_tenant_id

router = APIRouter()


@router.post("/relationships/traverse", response_model=documented(RelationshipTraversal))
def traverse_relationships(
    request: Request,
    body: RelationshipTraverseRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> Response | dict[str, Any]:
    """Walk relationships outward from start entities, transitively, in one request.

    Each depth is one set-wise read, so the cost follows the depth and not the
    number of entities reached. Every edge and entity passes the checks the
    relationship batch applies; an edge with an endpoint the caller cannot see is
    never returned and never counted, and `truncated` is decided only over edges
    the caller can see. A relationship is returned once however many paths reach
    it, and a cycle is walked once.
    """

    validate_relationship_time_window(
        valid_at=body.valid_at, valid_from=body.valid_from, valid_to=body.valid_to
    )
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        # A merged-away start id walks from its survivor; the stored response is
        # keyed by the ids the walk read.
        body = body.model_copy(
            update={
                "start_entity_ids": resolve_selected_ids(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    entity_ids=body.start_entity_ids,
                )
            }
        )
        lookup = traverse_lookup(
            session,
            request,
            project_id=project_id,
            tenant_id=tenant_id,
            capabilities=authz.capabilities,
            body=body,
        )
        # A stored response skips the computation; the disclosure below is
        # recorded for it exactly as for a computed one.
        if lookup.response is None:
            payload, disclosure = compute_traversal(
                session, body, project_id=project_id, tenant_id=tenant_id
            )
        else:
            disclosure = lookup.hit_disclosure
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_relationships",
            asset_id=project_id,
            details=disclosure,
        )
        if lookup.response is not None:
            return lookup.response
        return lookup.respond(payload, surface=TRAVERSE_SURFACE, disclosure=disclosure)
