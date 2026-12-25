"""Ingestion job route package."""

from fastapi import APIRouter

from backend.api.jobs.control import router as control_router
from backend.api.jobs.stream import router as stream_router
from backend.api.jobs.upload import router as upload_router

router = APIRouter()
router.include_router(upload_router)
router.include_router(control_router)
router.include_router(stream_router)
