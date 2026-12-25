"""Router assembly for transform test routes."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.transform_tests.create import router as create_router
from backend.api.transform_tests.delete import router as delete_router
from backend.api.transform_tests.listing import router as listing_router
from backend.api.transform_tests.read import router as read_router
from backend.api.transform_tests.run import router as run_router
from backend.api.transform_tests.update import router as update_router

router = APIRouter(prefix="/transforms", tags=["transforms", "tests"])
router.include_router(create_router)
router.include_router(listing_router)
router.include_router(read_router)
router.include_router(update_router)
router.include_router(delete_router)
router.include_router(run_router)
