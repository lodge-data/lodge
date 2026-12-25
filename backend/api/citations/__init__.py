"""Manual citation authoring API package."""

from fastapi import APIRouter

from backend.api.citations.edge_types import list_citation_edge_types
from backend.api.citations.edge_types import router as edge_types_router
from backend.api.citations.routes import delete_citation, patch_citation, post_citation
from backend.api.citations.routes import router as mutation_router
from backend.api.citations.schemas import (
    AssetRef,
    CitationCreate,
    CitationEdgeTypesOut,
    CitationUpdate,
)

router = APIRouter()
router.include_router(mutation_router)
router.include_router(edge_types_router)

__all__ = [
    "AssetRef",
    "CitationCreate",
    "CitationEdgeTypesOut",
    "CitationUpdate",
    "delete_citation",
    "list_citation_edge_types",
    "patch_citation",
    "post_citation",
    "router",
]
