"""API key admin API package."""

from fastapi import APIRouter

from backend.api.api_keys.idle import post_revoke_idle
from backend.api.api_keys.idle import router as idle_router
from backend.api.api_keys.lifecycle import create_api_key, delete_key, list_keys
from backend.api.api_keys.lifecycle import router as lifecycle_router
from backend.api.api_keys.rotation import finalize_rotations, rotate_key
from backend.api.api_keys.rotation import router as rotation_router
from backend.api.api_keys.schemas import (
    ApiKeyCreate,
    ApiKeyIssued,
    ApiKeyRead,
    FinalizeResponse,
    RevokeIdleRequest,
    RevokeIdleResponse,
    RotateBody,
    RotateResponse,
    ScopeCatalogEntry,
    ScopeUpdateBody,
)
from backend.api.api_keys.scopes import get_scope_catalog, patch_key_scopes
from backend.api.api_keys.scopes import router as scopes_router
from backend.modules.api_keys import is_expired as _is_expired

router = APIRouter()
router.include_router(lifecycle_router)
router.include_router(scopes_router)
router.include_router(idle_router)
router.include_router(rotation_router)

__all__ = [
    "ApiKeyCreate",
    "ApiKeyIssued",
    "ApiKeyRead",
    "FinalizeResponse",
    "RevokeIdleRequest",
    "RevokeIdleResponse",
    "RotateBody",
    "RotateResponse",
    "ScopeCatalogEntry",
    "ScopeUpdateBody",
    "_is_expired",
    "create_api_key",
    "delete_key",
    "finalize_rotations",
    "get_scope_catalog",
    "list_keys",
    "patch_key_scopes",
    "post_revoke_idle",
    "rotate_key",
    "router",
]
