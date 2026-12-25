"""Router assembly for admin user management routes."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.admin_users.create import router as create_router
from backend.api.admin_users.email_change import router as email_change_router
from backend.api.admin_users.listing import router as listing_router
from backend.api.admin_users.password_setup import router as password_setup_router
from backend.api.admin_users.sessions import router as sessions_router
from backend.api.admin_users.update import router as update_router

router = APIRouter()
router.include_router(listing_router)
router.include_router(create_router)
router.include_router(password_setup_router)
router.include_router(update_router)
router.include_router(sessions_router)
router.include_router(email_change_router)
