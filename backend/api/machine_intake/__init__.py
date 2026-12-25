"""Machine telemetry intake API."""

from fastapi import APIRouter

from backend.api.machine_intake.ingest import router as ingest_router
from backend.api.machine_intake.sources import router as sources_router

router = APIRouter(prefix="/machine-intake", tags=["machine-intake"])
router.include_router(sources_router)
router.include_router(ingest_router)

__all__ = ["router"]
