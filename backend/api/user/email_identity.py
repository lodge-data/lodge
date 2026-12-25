"""Per-user email sender identity endpoints.

Three routes, all authenticated and scoped to ``request.user`` -- a user only
ever reads or writes their own sender identity, never another user's.

  GET    /api/users/me/email-identity   -> {from_address, reply_to}
  PUT    /api/users/me/email-identity   -> upsert (blank field clears it)
  DELETE /api/users/me/email-identity   -> remove the identity row

The from/reply-to a user sets here are what outreach emails they approve are
delivered from (the ``email`` operation layers this over the tenant default).
Neither field is a credential; the authorizing Resend API key stays tenant-
scoped in the encrypted secrets store.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.communications.user_email_identity import (
    EmailIdentityError,
    clear_user_email_identity,
    get_user_email_identity,
    set_user_email_identity,
)

router = APIRouter(prefix="/users/me/email-identity", tags=["users", "email"])


class EmailIdentity(BaseModel):
    """The user's sender identity, used for both read and write. On write a
    blank/omitted field clears that part (replace-not-merge, matching the
    notification-preferences contract): frontends send the full state every
    write."""

    from_address: Optional[str] = None
    reply_to: Optional[str] = None


@router.get("", response_model=EmailIdentity)
def get_my_email_identity(
    user: AuthUser = Depends(get_current_user),
) -> EmailIdentity:
    user_id = parse_actor(user)
    with get_session() as session:
        identity = get_user_email_identity(session, user_id)
    return EmailIdentity(from_address=identity.from_address, reply_to=identity.reply_to)


@router.put("", response_model=EmailIdentity)
def put_my_email_identity(
    body: EmailIdentity,
    user: AuthUser = Depends(get_current_user),
) -> EmailIdentity:
    user_id = parse_actor(user)
    # The identity carries the user's current tenant for scoped cascade cleanup;
    # a NULL-tenant (system) user simply stores a NULL-tenant identity.
    tenant_id = user.tenant_id if user.tenant_id is not None else get_tenant_id()
    with get_session() as session:
        try:
            identity = set_user_email_identity(
                session,
                user_id=user_id,
                tenant_id=tenant_id,
                from_address=body.from_address,
                reply_to=body.reply_to,
            )
        except EmailIdentityError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        session.commit()
    return EmailIdentity(from_address=identity.from_address, reply_to=identity.reply_to)


@router.delete("", response_model=EmailIdentity)
def delete_my_email_identity(
    user: AuthUser = Depends(get_current_user),
) -> EmailIdentity:
    user_id = parse_actor(user)
    with get_session() as session:
        clear_user_email_identity(session, user_id)
        session.commit()
    return EmailIdentity(from_address=None, reply_to=None)


__all__ = ["router"]
