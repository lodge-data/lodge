"""Service account admin endpoints.

Admin-only CRUD over machine identities. Keys are issued through
the existing ``/api/api-keys`` endpoint by passing
``service_account_id`` (mutually exclusive with ``user_id``).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.modules.service_accounts import (
    ServiceAccountNotFoundError,
    create_service_account,
    deactivate_service_account,
    list_service_accounts,
    update_service_account,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/service-accounts", tags=["service-accounts"])


# Service account names flow into AuthUser.email /
# display_name as ``svc-{name}@service.lodge.local`` /
# ``svc:{name}``. That value is accepted + propagated by
# downstream consumers (audit log, notifications, any future
# webhook payload) that treat AuthUser.email as a real address.
# An unsanitized name with CR/LF/``@``/quotes/HTML would be a
# header-injection / log-injection vector via the identity
# layer. Restrict to the safe subset ops actually need.
_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$"


class ServiceAccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128, pattern=_NAME_PATTERN)
    description: Optional[str] = Field(default=None, max_length=512)


class ServiceAccountUpdate(BaseModel):
    """Partial update. ``None`` on a field means "don't touch"
    (PATCH semantics); passing an empty string for ``description``
    explicitly clears it."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=128, pattern=_NAME_PATTERN)
    description: Optional[str] = Field(default=None, max_length=512)


class ServiceAccountRead(BaseModel):
    id: uuid.UUID
    name: str
    description: Optional[str] = None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    deactivated_at: Optional[datetime] = None


@router.post("", response_model=ServiceAccountRead, status_code=status.HTTP_201_CREATED)
def create(
    body: ServiceAccountCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> ServiceAccountRead:
    actor = parse_actor(user)
    with get_session() as session:
        row = create_service_account(
            session,
            name=body.name.strip(),
            description=body.description.strip() if body.description else None,
            created_by=actor,
        )
        session.commit()
        return ServiceAccountRead(
            id=row.id,
            name=row.name,
            description=row.description,
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
            deactivated_at=row.deactivated_at,
        )


@router.get("", response_model=list[ServiceAccountRead])
def list_(
    include_deactivated: bool = Query(default=False),
    _user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> list[ServiceAccountRead]:
    with get_session() as session:
        rows = list_service_accounts(
            session,
            include_deactivated=include_deactivated,
        )
    return [
        ServiceAccountRead(
            id=row.id,
            name=row.name,
            description=row.description,
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
            deactivated_at=row.deactivated_at,
        )
        for row in rows
    ]


@router.patch("/{service_account_id}", response_model=ServiceAccountRead)
def patch(
    service_account_id: uuid.UUID,
    body: ServiceAccountUpdate,
    _user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> ServiceAccountRead:
    with get_session() as session:
        try:
            row = update_service_account(
                session,
                service_account_id=service_account_id,
                name=body.name.strip() if body.name else None,
                description=(body.description.strip() if body.description is not None else None),
            )
        except ServiceAccountNotFoundError as e:
            raise HTTPException(status_code=404, detail="service account not found") from e
        session.commit()
        return ServiceAccountRead(
            id=row.id,
            name=row.name,
            description=row.description,
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
            deactivated_at=row.deactivated_at,
        )


@router.delete("/{service_account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(
    service_account_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> None:
    """Deactivate a service account. 404 when the row is missing
    OR already deactivated — same anti-enumeration pattern as
    api-keys revoke."""
    with get_session() as session:
        try:
            deactivate_service_account(session, service_account_id=service_account_id)
            session.commit()
        except ServiceAccountNotFoundError as e:
            raise HTTPException(status_code=404, detail="service account not found") from e
