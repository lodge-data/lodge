"""Router assembly for admin entity-resolution contract routes."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.admin_entity.resolution_contracts.create import router as create_router
from backend.api.admin_entity.resolution_contracts.listing import router as listing_router
from backend.api.admin_entity.resolution_contracts.update import router as update_router

_PREFIX = "/admin/entity-resolution-contracts"

router = APIRouter()
router.include_router(listing_router, prefix=_PREFIX, tags=["admin", "ontology"])
router.include_router(create_router, prefix=_PREFIX, tags=["admin", "ontology"])
router.include_router(update_router, prefix=_PREFIX, tags=["admin", "ontology"])
