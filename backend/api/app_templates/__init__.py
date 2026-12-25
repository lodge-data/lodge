"""App template API routes."""

from fastapi import APIRouter

from backend.api.app_templates.routes import router as catalog_router
from backend.api.app_templates.update_routes import router as update_router

router = APIRouter()
router.include_router(catalog_router)
router.include_router(update_router)

__all__ = ["router"]
