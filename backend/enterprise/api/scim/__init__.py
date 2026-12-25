"""SCIM 2.0 provisioning route package."""

from fastapi import APIRouter

from .discovery import router as discovery_router
from .groups import router as groups_router
from .users import router as users_router

router = APIRouter(prefix="/scim/v2", tags=["scim"])
router.include_router(discovery_router)
router.include_router(users_router)
router.include_router(groups_router)

__all__ = ["router"]
