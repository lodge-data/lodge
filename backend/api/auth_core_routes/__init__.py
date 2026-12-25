"""Core authentication routes."""

from fastapi import APIRouter

from backend.api.auth_core_routes.admin_access import my_admin_access
from backend.api.auth_core_routes.admin_access import router as admin_access_router
from backend.api.auth_core_routes.email_change import router as email_change_router
from backend.api.auth_core_routes.login import login
from backend.api.auth_core_routes.login import router as login_router
from backend.api.auth_core_routes.passwords import change_password, complete_password_setup
from backend.api.auth_core_routes.passwords import router as password_router
from backend.api.auth_core_routes.projects import my_projects
from backend.api.auth_core_routes.projects import router as projects_router
from backend.api.auth_core_routes.session import logout, me, refresh
from backend.api.auth_core_routes.session import router as session_router
from backend.api.auth_core_routes.setup import complete_initial_setup, setup_status
from backend.api.auth_core_routes.setup import router as setup_router

router = APIRouter()
router.include_router(login_router)
router.include_router(password_router)
router.include_router(session_router)
router.include_router(setup_router)
router.include_router(projects_router)
router.include_router(admin_access_router)
router.include_router(email_change_router)

__all__ = [
    "change_password",
    "complete_initial_setup",
    "complete_password_setup",
    "login",
    "logout",
    "me",
    "my_admin_access",
    "my_projects",
    "refresh",
    "router",
    "setup_status",
]
