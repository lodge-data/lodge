"""API key issuance, listing, and revocation routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.admin_users.common import require_admin_authority_over
from backend.api.api_keys.rendering import api_key_to_read
from backend.api.api_keys.schemas import ApiKeyCreate, ApiKeyIssued, ApiKeyRead
from backend.api.api_keys.tenancy import (
    load_visible_key,
    require_interactive_merge_grant,
    require_visible_principal,
    require_visible_projects,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.modules.api_keys import (
    ApiKeyNotFoundError,
    issue_api_key,
    list_api_keys,
    revoke_api_key,
)

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.post("", response_model=ApiKeyIssued, status_code=status.HTTP_201_CREATED)
def create_api_key(
    body: ApiKeyCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> ApiKeyIssued:
    actor = parse_actor(user)
    if body.service_account_id is not None and body.user_id is not None:
        raise HTTPException(
            status_code=400,
            detail="pass service_account_id XOR user_id, not both",
        )
    from backend.core.auth.scopes import validate_scope_list

    try:
        scopes = validate_scope_list(body.scopes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    require_interactive_merge_grant(user, before=(), after=scopes)
    expires_at: Optional[datetime] = None
    if body.expires_in_days is not None:
        expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)
    with get_session() as session:
        # A project id that does not resolve would silently produce a key
        # that 404s everything, which reads as "the feature is broken"
        # rather than "you typo'd an id". Reject it at issue time, and never
        # let a tenant administrator mint a key into another tenant.
        require_visible_projects(session, body.project_ids or ())
        require_visible_principal(
            session,
            user_id=body.user_id or actor,
            service_account_id=body.service_account_id,
        )
        if body.user_id is not None and body.user_id != actor:
            # A key acts with its owner's authority, so minting one for someone
            # else is managing their account: the same ceiling applies, or a
            # credential grant becomes a key that acts as an administrator.
            owner = session.get(User, body.user_id)
            if owner is not None:
                require_admin_authority_over(session, user, owner)
        if body.service_account_id is not None:
            issued = issue_api_key(
                session,
                name=body.name.strip(),
                service_account_id=body.service_account_id,
                created_by=actor,
                rate_limit_per_minute=body.rate_limit_per_minute,
                max_concurrent_requests=body.max_concurrent_requests,
                expires_at=expires_at,
                scopes=scopes,
                project_ids=body.project_ids,
            )
        else:
            target_user_id = body.user_id or actor
            issued = issue_api_key(
                session,
                name=body.name.strip(),
                user_id=target_user_id,
                created_by=actor,
                rate_limit_per_minute=body.rate_limit_per_minute,
                max_concurrent_requests=body.max_concurrent_requests,
                expires_at=expires_at,
                scopes=scopes,
                project_ids=body.project_ids,
            )
        session.commit()
    return ApiKeyIssued(
        id=issued.id,
        name=issued.name,
        user_id=issued.user_id,
        service_account_id=issued.service_account_id,
        key_prefix=issued.key_prefix,
        created_by=actor,
        created_at=issued.created_at,
        rate_limit_per_minute=body.rate_limit_per_minute,
        max_concurrent_requests=body.max_concurrent_requests,
        expires_at=expires_at,
        is_expired=False,
        scopes=scopes,
        project_ids=body.project_ids,
        plaintext=issued.plaintext,
    )


@router.get("", response_model=list[ApiKeyRead])
def list_keys(
    include_revoked: bool = Query(default=False),
    owner_user_id: Optional[uuid.UUID] = Query(default=None),
    service_account_id: Optional[uuid.UUID] = Query(default=None),
    _user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> list[ApiKeyRead]:
    with get_session() as session:
        rows = list_api_keys(
            session,
            user_id=owner_user_id,
            service_account_id=service_account_id,
            include_revoked=include_revoked,
            principal_tenant_id=get_tenant_id(),
        )
    now = datetime.now(timezone.utc)
    return [api_key_to_read(row, now=now) for row in rows]


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_key(
    key_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> None:
    actor = parse_actor(user)
    with get_session() as session:
        load_visible_key(session, key_id)
        try:
            revoke_api_key(session, key_id=key_id, actor_id=actor)
            session.commit()
        except ApiKeyNotFoundError as exc:
            raise HTTPException(status_code=404, detail="api key not found") from exc


__all__ = ["create_api_key", "delete_key", "list_keys", "router"]
