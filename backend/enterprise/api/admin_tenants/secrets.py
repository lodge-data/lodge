"""Tenant admin route domain."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import SQLModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_tenants.common import _actor_or_none
from backend.modules.tenants.secrets import (
    InvalidSecretKeyError,
    InvalidSecretValueError,
    SecretMetadata,
    TenantNotWritableError,
    TenantSecretError,
    delete_secret,
    list_secret_keys,
    set_secret,
)
from backend.modules.tenants.service import (
    get_tenant_by_id,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class _TenantSecretWriteBody(SQLModel):
    """Body of ``PUT /admin/tenants/{id}/secrets/{key}``."""

    value: str


class _TenantSecretRead(SQLModel):
    """Public projection of a stored secret. ``ciphertext`` and the
    plaintext are intentionally absent. ``last_rotated_at`` aliases
    ``updated_at`` because that's what an admin actually wants to
    see in the UI."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    key: str
    created_by_user_id: Optional[uuid.UUID]
    created_at: datetime
    last_rotated_at: datetime


def _to_read(meta: SecretMetadata) -> _TenantSecretRead:
    return _TenantSecretRead(
        id=meta.id,
        tenant_id=meta.tenant_id,
        key=meta.key,
        created_by_user_id=meta.created_by_user_id,
        created_at=meta.created_at,
        last_rotated_at=meta.updated_at,
    )


@router.get(
    "/{tenant_id}/secrets",
    response_model=list[_TenantSecretRead],
)
def list_tenant_secrets_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> list[_TenantSecretRead]:
    """List the stored secret keys for a tenant. Values are never
    returned. 404 if the tenant is missing or soft-deleted (matches
    the rest of this router's anti-enumeration posture)."""
    with get_session() as session:
        tenant = get_tenant_by_id(session, tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        rows = list_secret_keys(session, tenant_id=tenant_id)
        return [_to_read(r) for r in rows]


@router.put(
    "/{tenant_id}/secrets/{key}",
    response_model=_TenantSecretRead,
)
def set_tenant_secret_endpoint(
    tenant_id: uuid.UUID,
    key: str,
    body: _TenantSecretWriteBody,
    _admin: AuthUser = Depends(require_system_admin),
) -> _TenantSecretRead:
    """Set or rotate a secret. Encrypts at rest. Response carries
    metadata only — the plaintext is never echoed back, even on
    create. To recover a leaked secret, rotate it (a second PUT
    with the new value); there is no reveal path."""
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        try:
            meta = set_secret(
                session,
                tenant_id=tenant_id,
                key=key,
                value=body.value,
                actor_id=actor_id,
            )
        except TenantNotWritableError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidSecretKeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except InvalidSecretValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except TenantSecretError:
            # Catch-all for unexpected store failures (FK race,
            # unique-collision, DB-layer errors). Don't echo the key
            # name or the raw psycopg2 error string back to the HTTP
            # response — both the key (e.g. ``"oidc.client_secret"``)
            # and the underlying error often carry constraint names
            # + tenant IDs that admins don't need from a 500 body.
            # Keep the detail in server-side logs only.
            logger.exception(
                "Unexpected error persisting secret for tenant %s key %r",
                tenant_id,
                key,
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Secret store error. Check server logs.",
            )
        session.commit()
        return _to_read(meta)


@router.delete(
    "/{tenant_id}/secrets/{key}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_tenant_secret_endpoint(
    tenant_id: uuid.UUID,
    key: str,
    _admin: AuthUser = Depends(require_system_admin),
) -> None:
    """Remove a secret. Idempotent — returns 204 whether or not
    the row existed. Distinct from set_secret + delete_secret in
    other CRUD where missing-row returns 404; here the key is
    user-supplied and a leaked key showing up in 404s vs 204s
    would be a presence oracle.

    Soft-deleted tenants are accepted here (note ``include_deleted=True``
    in the lookup): otherwise an admin who knows a key name could
    probe whether a tenant is soft-deleted by comparing 404 vs 204,
    which is itself a presence oracle for tenant status. Truly-
    nonexistent UUIDs still 404 because that one isn't sensitive
    (the admin supplied the UUID; "does this UUID exist at all"
    is verifiable via the tenants list endpoint anyway)."""
    with get_session() as session:
        tenant = get_tenant_by_id(session, tenant_id, include_deleted=True)
        if tenant is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        try:
            delete_secret(session, tenant_id=tenant_id, key=key)
        except InvalidSecretKeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
