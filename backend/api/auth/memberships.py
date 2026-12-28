"""Resolve a human session before stamping request and database scope."""

import asyncio
import uuid

from fastapi import HTTPException, Request
from sqlmodel import col, select

from backend.core.auth.base import AuthUser
from backend.core.db.session import get_control_session
from backend.core.enterprise_hooks import resolve_request_host_tenant_async
from backend.core.middleware.tenant_context import HEADER_NAME, parse_tenant_header
from backend.models.access.users import TenantMembership
from backend.models.tenants.tenants import Tenant


def organizations(user_id: str) -> dict[uuid.UUID, str]:
    with get_control_session() as session:
        return dict(
            session.exec(
                select(Tenant.id, Tenant.name)
                .join(TenantMembership, col(TenantMembership.tenant_id) == col(Tenant.id))
                .where(
                    TenantMembership.user_id == uuid.UUID(user_id),
                    col(TenantMembership.is_active).is_(True),
                    Tenant.status == "active",
                    col(Tenant.deleted_at).is_(None),
                )
                .order_by(col(Tenant.name), col(Tenant.id))
            ).all()
        )


async def resolve_session(user: AuthUser, request: Request) -> AuthUser:
    host = await resolve_request_host_tenant_async(request)
    if user.principal_kind != "user" or user.granted_scopes is not None:
        if host and host.tenant_id != user.tenant_id:
            raise HTTPException(
                401, "This session belongs to a different organization. Sign in again."
            )
        return user
    if user.tenant_id is None and host is None:
        return user
    choices = await asyncio.to_thread(organizations, user.user_id)
    header = request.headers.get(HEADER_NAME) or None
    selected = parse_tenant_header(header)
    if header is not None and (selected is None or (host and host.tenant_id != selected)):
        raise HTTPException(403, "Invalid organization selection")
    if host:
        selected = host.tenant_id
    elif selected is None:
        selected = parse_tenant_header(request.cookies.get(f"lodge_org_{user.user_id}"))
        if selected not in choices and request.url.path in {
            "/api/auth/login",
            "/api/auth/me",
            "/api/auth/refresh",
        }:
            request.state.clear_organization = selected is not None
            selected = None
        if selected is None:
            selected = user.tenant_id if user.tenant_id in choices else next(iter(choices), None)
    if selected not in choices:
        if host:
            raise HTTPException(
                401, "This session belongs to a different organization. Sign in again."
            )
        raise HTTPException(403, "Organization access denied")
    request.state.organizations = choices
    request.state.organization_host = host is not None
    return user.model_copy(
        update={"tenant_id": selected, "is_admin": user.is_admin and selected == user.tenant_id}
    )
