"""Admin realtime collaboration routes."""

from fastapi import APIRouter

from backend.api.admin_realtime.collab_state import router as collab_state_router
from backend.api.admin_realtime.connections import router as connections_router
from backend.api.admin_realtime.health import router as health_router

router = APIRouter(prefix="/admin/realtime", tags=["admin", "realtime"])
router.include_router(health_router)
router.include_router(connections_router)
router.include_router(collab_state_router)
