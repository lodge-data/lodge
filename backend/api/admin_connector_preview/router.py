"""Router assembly for admin connector preview routes."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.admin_connector_preview.endpoint import router as endpoint_router

router = APIRouter(prefix="/admin/connectors", tags=["admin", "connectors"])
router.include_router(endpoint_router)
