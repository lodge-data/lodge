"""Realtime collaboration session endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.realtime.internal import router as internal_realtime_router
from backend.api.realtime.operational_map import router as operational_map_router
from backend.api.realtime.public import router as public_realtime_router
from backend.api.realtime.resources import router as realtime_resources_router

router = APIRouter(prefix="/realtime", tags=["realtime"])
router.include_router(public_realtime_router)
router.include_router(operational_map_router)

internal_router = APIRouter(prefix="/internal/realtime", tags=["internal-realtime"])
internal_router.include_router(internal_realtime_router)
internal_router.include_router(realtime_resources_router)

__all__ = ["internal_router", "router"]
