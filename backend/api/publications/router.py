"""Published-dataset route package."""

from fastapi import APIRouter

from backend.api.publications.create import router as create_router
from backend.api.publications.lifecycle import router as lifecycle_router
from backend.api.publications.read import router as read_router

router = APIRouter(tags=["publications"])
router.include_router(create_router)
router.include_router(read_router)
router.include_router(lifecycle_router)
