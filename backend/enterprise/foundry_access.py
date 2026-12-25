"""Access gate for private Lodge founder control-plane routes."""

from __future__ import annotations

from fastapi import Depends, HTTPException, status

from backend.api.auth import require_system_admin
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_request


def require_foundry_operator(user: AuthUser = Depends(require_system_admin)) -> AuthUser:
    if not settings.internal_control_plane_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    if not is_system_admin_request(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System administrator access required",
        )
    if user.principal_kind != "user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Founder control plane requires a user session",
        )
    return user


__all__ = ["require_foundry_operator"]
