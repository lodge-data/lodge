"""Response-cache inputs of ``POST /relationships/traverse``.

The route owns authentication, authorization and computation; this module only
turns its request into the cache's request spec. A traversal reads relationships,
so its fence is the relationship fence: it also requires the relationship version
triggers and treats a relationship policy or marking as caller-dependent.
"""

from __future__ import annotations

import uuid

from fastapi import Request
from sqlmodel import Session

from backend.api.ontology.read_cache import ReadCacheLookup, open_lookup
from backend.api.ontology.relationship_traverse_compute import TRAVERSE_SURFACE
from backend.api.ontology.relationship_traverse_models import RelationshipTraverseRequest


def traverse_spec(request: Request, body: RelationshipTraverseRequest) -> dict[str, object]:
    """The whole validated body plus every query parameter.

    ``model_dump`` carries every field of the request model, so a field added to
    it is part of the key without anyone mentioning it here. The type allowlists
    are sorted by the model, since their order is not part of the request; the
    start order is kept, because it orders the entities in the response.
    """

    return {
        "query": sorted(request.query_params.multi_items()),
        "body": body.model_dump(mode="json"),
    }


def traverse_lookup(
    session: Session,
    request: Request,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    capabilities: frozenset[str],
    body: RelationshipTraverseRequest,
) -> ReadCacheLookup:
    """Consult the cache for one traversal."""

    return open_lookup(
        session,
        request,
        surface=TRAVERSE_SURFACE,
        project_id=project_id,
        tenant_id=tenant_id,
        capabilities=capabilities,
        entity_type=None,
        spec=lambda: traverse_spec(request, body),
        relationships=True,
    )


__all__ = ["TRAVERSE_SURFACE", "traverse_lookup", "traverse_spec"]
