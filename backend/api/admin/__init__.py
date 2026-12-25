from fastapi import APIRouter

from backend.api.admin.connectors import router as connectors_router
from backend.api.admin.connectors.sync import router as connector_sync_router
from backend.api.admin.data_assets.table_listing import router as table_listing_router
from backend.api.admin.platform.build_info import router as build_info_router
from backend.api.admin.platform.config import router as config_router
from backend.api.admin.platform.entitlements import router as entitlements_router
from backend.api.admin.platform.models import router as models_router
from backend.api.admin.platform.projects import router as projects_router
from backend.api.admin_users import router as users_router

router = APIRouter(prefix="/admin", tags=["admin"])

router.include_router(users_router)
router.include_router(build_info_router)
router.include_router(config_router)
router.include_router(entitlements_router)
router.include_router(projects_router)
router.include_router(connectors_router)
router.include_router(connector_sync_router)
router.include_router(models_router)
router.include_router(table_listing_router)

__all__ = ["router"]
