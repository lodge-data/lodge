"""Admin extraction-batch job-control router (mounted under /admin/ontology)."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.admin_ontology.extraction_batches.routes import router as routes_router

router = APIRouter(tags=["admin", "ontology"])
router.include_router(routes_router, prefix="/admin/ontology/extraction-batches")

__all__ = ["router"]
