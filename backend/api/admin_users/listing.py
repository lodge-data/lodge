"""Admin user listing and read routes."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlmodel import select

from backend.api.admin_users.common import admin_authority_shortfall, shared_accounts
from backend.api.auth.tenant_capabilities import (
    caller_tenant_capabilities,
    has_tenant_capability,
    require_tenant_capability,
)
from backend.api.deps import get_or_404, get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import apply_tenant_filter, get_tenant_id
from backend.models.access.users import User, UserRead
from backend.modules.permissions.tenant_roles import tenant_roles_by_user

router = APIRouter()


class UserTenantRole(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    via_group: bool


class PaginatedUsersResponse(BaseModel):
    users: list[UserRead]
    total: int
    offset: int
    limit: int
    oidc_admin_groups_active: bool
    # Users on this page the caller may deactivate, delete, or sign out
    # (admin_authority_shortfall is None). Listing needs only tenant.user.read.
    manageable_user_ids: list[uuid.UUID]
    # Each listed user's tenant-wide roles, keyed by user id (users with none
    # are absent). ``via_group`` roles come from a group and are changed there.
    tenant_roles: dict[uuid.UUID, list[UserTenantRole]]


def _tenant_roles(session: Any, users: Any) -> dict[uuid.UUID, list[UserTenantRole]]:
    """Roles are tenant-scoped, so resolve each user's in their own tenant (a
    system admin's page can span tenants)."""
    by_tenant: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    for u in users:
        by_tenant.setdefault(get_tenant_id() or u.tenant_id, []).append(u.id)
    out: dict[uuid.UUID, list[UserTenantRole]] = {}
    for tenant_id, user_ids in by_tenant.items():
        for user_id, roles in tenant_roles_by_user(
            session, tenant_id=tenant_id, user_ids=user_ids
        ).items():
            out[user_id] = [
                UserTenantRole(id=role.id, key=role.key, name=role.name, via_group=via_group)
                for role, via_group in sorted(roles, key=lambda pair: pair[0].name)
            ]
    return out


def _manageable_user_ids(session: Any, actor: AuthUser, users: Any) -> list[uuid.UUID]:
    if not has_tenant_capability(actor, "tenant.user.manage"):
        return []
    # The actor's own authority, resolved once for the page rather than per row.
    held = None if actor.is_admin else caller_tenant_capabilities(actor)
    shared = shared_accounts([u.id for u in users])
    return [
        u.id
        for u in users
        if admin_authority_shortfall(session, actor, u, held=held, shared=shared) is None
    ]


@router.get("/users", response_model=PaginatedUsersResponse)
def list_users(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    search: Optional[str] = Query(default=None),
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.read")),
) -> PaginatedUsersResponse:
    """List users with optional email/display_name search and pagination."""
    from sqlalchemy import func, or_

    with get_session() as session:
        # Tenant-scoped admins see only their own tenant's users; system
        # admins (no ambient tenant) keep the cross-tenant view.
        base = apply_tenant_filter(select(User), User)
        if search:
            pattern = f"%{search.lower()}%"
            base = base.where(
                or_(
                    func.lower(User.email).like(pattern),
                    func.lower(User.display_name).like(pattern),
                )
            )

        count_stmt = apply_tenant_filter(select(func.count()).select_from(User), User)
        if search:
            count_stmt = count_stmt.where(
                or_(
                    func.lower(User.email).like(f"%{search.lower()}%"),
                    func.lower(User.display_name).like(f"%{search.lower()}%"),
                )
            )
        total = int(session.execute(count_stmt).scalar() or 0)

        statement = base.offset(offset).limit(limit).order_by(User.email)
        users = session.exec(statement).all()
        return PaginatedUsersResponse(
            users=[_read(u) for u in users],
            total=total,
            offset=offset,
            limit=limit,
            oidc_admin_groups_active=bool(settings.oidc_admin_groups),
            manageable_user_ids=_manageable_user_ids(session, _admin, users),
            tenant_roles=_tenant_roles(session, users),
        )


@router.get("/users/{user_id}", response_model=UserRead)
def get_user(
    user_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.read")),
) -> UserRead:
    with get_session() as session:
        user = get_or_404(session, User, user_id, detail="User not found")
        from backend.models.access.users import belongs_to

        tenant = get_tenant_id()
        if tenant and not belongs_to(session, user, tenant):
            from fastapi import HTTPException

            raise HTTPException(404, "User not found")
        return _read(user)


def _read(user: User) -> UserRead:
    row = UserRead.model_validate(user)
    tenant = get_tenant_id()
    if tenant and user.tenant_id != tenant:
        return row.model_copy(update={"tenant_id": tenant, "is_admin": False})
    return row
