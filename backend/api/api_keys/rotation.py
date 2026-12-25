"""API key rotation routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.admin_users.common import require_admin_authority_over
from backend.api.api_keys.schemas import ApiKeyIssued, FinalizeResponse, RotateBody, RotateResponse
from backend.api.api_keys.tenancy import load_visible_key, require_interactive_merge_grant
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.modules.api_keys import (
    ApiKeyAlreadyRotatedError,
    ApiKeyNotFoundError,
    finalize_expired_rotations,
    rotate_api_key,
)

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.post(
    "/{key_id}/rotate",
    response_model=RotateResponse,
    status_code=status.HTTP_200_OK,
)
def rotate_key(
    key_id: uuid.UUID,
    body: RotateBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> RotateResponse:
    actor = parse_actor(user)
    with get_session() as session:
        # The successor inherits every scope, so rotating a merge-granted key
        # mints a new merge credential: only a signed-in administrator may.
        rotating = load_visible_key(session, key_id)
        require_interactive_merge_grant(user, before=(), after=rotating.scopes)
        if rotating.user_id is not None and rotating.user_id != actor:
            # The successor's plaintext comes back to the caller, so rotating
            # someone else's key is taking the key over: the same ceiling as
            # issuing one for them.
            owner = session.get(User, rotating.user_id)
            if owner is not None:
                require_admin_authority_over(session, user, owner)
        try:
            issued = rotate_api_key(
                session, key_id=key_id, actor_id=actor, grace_hours=body.grace_hours
            )
        except ApiKeyNotFoundError as exc:
            raise HTTPException(status_code=404, detail="api key not found") from exc
        except ApiKeyAlreadyRotatedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        from backend.models.access.api_keys import ApiKey

        rotated = session.get(ApiKey, key_id)
        assert rotated is not None
        grace_until = rotated.rotation_grace_until
        assert grace_until is not None
        session.commit()

    return RotateResponse(
        rotated_id=key_id,
        successor=ApiKeyIssued(
            id=issued.id,
            name=issued.name,
            user_id=issued.user_id,
            service_account_id=issued.service_account_id,
            key_prefix=issued.key_prefix,
            created_by=actor or issued.user_id or uuid.uuid4(),
            created_at=issued.created_at,
            plaintext=issued.plaintext,
        ),
        grace_until=grace_until,
    )


@router.post("/finalize-rotations", response_model=FinalizeResponse)
def finalize_rotations(
    user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> FinalizeResponse:
    actor = parse_actor(user)
    with get_session() as session:
        finalized = finalize_expired_rotations(
            session, actor_id=actor, principal_tenant_id=get_tenant_id()
        )
        session.commit()
    return FinalizeResponse(
        finalized_count=len(finalized),
        finalized_ids=finalized,
    )


__all__ = ["finalize_rotations", "rotate_key", "router"]
