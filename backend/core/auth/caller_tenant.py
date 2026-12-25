"""Resolve the authenticated caller's tenant scope without reading request parameters."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status

from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id


def caller_tenant_or_none(user: AuthUser) -> uuid.UUID | None:
    """The caller's own tenant, else the ambient tenant context, else None."""
    return user.tenant_id if user.tenant_id is not None else get_tenant_id()


def caller_tenant_id(user: AuthUser) -> uuid.UUID:
    """Resolve the caller's tenant, or 400 when none resolves."""
    tenant_id = caller_tenant_or_none(user)
    if tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant is associated with this session",
        )
    return tenant_id
