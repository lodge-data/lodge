"""Admin tenant management API."""

from __future__ import annotations

from fastapi import APIRouter

from backend.enterprise.api.admin_tenants.core import router as core_router
from backend.enterprise.api.admin_tenants.email import router as email_router
from backend.enterprise.api.admin_tenants.exports import router as exports_router
from backend.enterprise.api.admin_tenants.lifecycle import router as lifecycle_router
from backend.enterprise.api.admin_tenants.secrets import router as secrets_router
from backend.enterprise.api.admin_tenants.shares import router as shares_router

router = APIRouter(tags=["admin", "tenants"])
router.include_router(core_router, prefix="/admin/tenants")
router.include_router(secrets_router, prefix="/admin/tenants")
router.include_router(email_router, prefix="/admin/tenants")
router.include_router(lifecycle_router, prefix="/admin/tenants")
router.include_router(exports_router, prefix="/admin/tenants")
router.include_router(shares_router, prefix="/admin/tenants")

__all__ = ["router"]
