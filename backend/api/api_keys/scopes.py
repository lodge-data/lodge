"""API key scope catalog and update routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException

from backend.api.api_keys.rendering import api_key_to_read
from backend.api.api_keys.schemas import ApiKeyRead, ScopeCatalogEntry, ScopeUpdateBody
from backend.api.api_keys.tenancy import load_visible_key, require_interactive_merge_grant
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.get("/scopes", response_model=list[ScopeCatalogEntry])
async def get_scope_catalog(
    _user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> list[ScopeCatalogEntry]:
    from backend.core.auth.scopes import SCOPE_CATALOG

    return [
        ScopeCatalogEntry(name=scope.name, description=scope.description) for scope in SCOPE_CATALOG
    ]


@router.patch("/{key_id}/scopes", response_model=ApiKeyRead)
def patch_key_scopes(
    key_id: uuid.UUID,
    body: ScopeUpdateBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> ApiKeyRead:
    from backend.core.auth.scopes import validate_scope_list
    from backend.modules.api_keys import update_api_key_scopes

    try:
        normalized = validate_scope_list(body.scopes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    with get_session() as session:
        row = load_visible_key(session, key_id)
        if row.revoked_at is not None:
            raise HTTPException(status_code=404, detail="api key not found")
        require_interactive_merge_grant(user, before=row.scopes, after=normalized)
        update_api_key_scopes(session, row=row, scopes=normalized, actor_id=parse_actor(user))
        session.commit()
        session.refresh(row)
        return api_key_to_read(row, now=datetime.now(timezone.utc))


__all__ = ["get_scope_catalog", "patch_key_scopes", "router"]
