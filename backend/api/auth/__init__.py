"""Authentication API facade."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.auth.dependencies import (
    AuthResponse,
    ChangePasswordRequest,
    LoginRequest,
    PasswordSetupRequest,
    PasswordSetupResponse,
    _check_login_rate,
    _clear_auth_cookies,
    _enforce_password_change_gate,
    _login_attempts,
    _request_tenant_id,
    _resolve_api_key_user,
    _set_auth_cookies,
    get_auth_provider,
    get_current_user,
    is_system_admin_request,
    require_admin,
    require_system_admin,
    set_auth_provider,
)
from backend.api.auth.sessions import router as session_router
from backend.api.auth_core_routes import router as core_router

router = APIRouter(prefix="/auth", tags=["auth"])
router.include_router(core_router)
router.include_router(session_router)

__all__ = [
    "AuthResponse",
    "ChangePasswordRequest",
    "LoginRequest",
    "PasswordSetupRequest",
    "PasswordSetupResponse",
    "_check_login_rate",
    "_clear_auth_cookies",
    "_enforce_password_change_gate",
    "_login_attempts",
    "_request_tenant_id",
    "_resolve_api_key_user",
    "_set_auth_cookies",
    "get_auth_provider",
    "get_current_user",
    "is_system_admin_request",
    "require_admin",
    "require_system_admin",
    "router",
    "set_auth_provider",
]
