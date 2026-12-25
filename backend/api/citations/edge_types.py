"""Citation edge-type catalog route."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.auth import get_current_user
from backend.api.citations.schemas import CitationEdgeTypesOut
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.modules.lineage.registry import citation_edge_type_names

router = APIRouter(prefix="/citations", tags=["lineage"])


@router.get(
    "/edge-types",
    response_model=CitationEdgeTypesOut,
)
def list_citation_edge_types(
    user: AuthUser = Depends(get_current_user),
) -> CitationEdgeTypesOut:
    with get_session() as session:
        names = citation_edge_type_names(session, tenant_id=user.tenant_id)
    return CitationEdgeTypesOut(edge_types=sorted(names))


__all__ = ["list_citation_edge_types", "router"]
