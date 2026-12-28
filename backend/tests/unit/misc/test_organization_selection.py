import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Request

from backend.api.auth import memberships
from backend.core.auth.base import AuthUser


@pytest.mark.unit
@pytest.mark.asyncio
async def test_invalid_selection_cannot_fall_back_to_home(monkeypatch):
    home = uuid.uuid4()
    user = AuthUser(
        user_id=str(uuid.uuid4()), email="person@example.org", display_name="Person", tenant_id=home
    )
    monkeypatch.setattr(
        memberships, "resolve_request_host_tenant_async", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(memberships, "organizations", lambda _: {home: "Home"})
    for value in (b"invalid", str(uuid.uuid4()).encode()):
        request = Request(
            {"type": "http", "path": "/api/auth/me", "headers": [(b"x-tenant-id", value)]}
        )
        with pytest.raises(HTTPException) as caught:
            await memberships.resolve_session(user, request)
        assert caught.value.status_code == 403


@pytest.mark.unit
@pytest.mark.asyncio
async def test_tenantless_admin_can_sign_into_org_host_only_with_membership(monkeypatch):
    org_a = uuid.uuid4()
    org_b = uuid.uuid4()
    admin = AuthUser(
        user_id=str(uuid.uuid4()),
        email="ops@example.org",
        display_name="Ops",
        tenant_id=None,
        is_admin=True,
    )
    monkeypatch.setattr(memberships, "organizations", lambda _: {org_a: "Org A"})

    # Platform host (no tenant host): keeps tenant_id=None and is_admin=True.
    monkeypatch.setattr(
        memberships, "resolve_request_host_tenant_async", AsyncMock(return_value=None)
    )
    req_platform = Request({"type": "http", "path": "/api/auth/me", "headers": []})
    resolved_platform = await memberships.resolve_session(admin, req_platform)
    assert resolved_platform.tenant_id is None
    assert resolved_platform.is_admin is True

    # Org host where the admin holds an explicit TenantMembership: scoped to org_a, non-superadmin.
    class _Host:
        def __init__(self, tid: uuid.UUID) -> None:
            self.tenant_id = tid

    monkeypatch.setattr(
        memberships, "resolve_request_host_tenant_async", AsyncMock(return_value=_Host(org_a))
    )
    req_a = Request({"type": "http", "path": "/api/auth/login", "headers": []})
    resolved_a = await memberships.resolve_session(admin, req_a)
    assert resolved_a.tenant_id == org_a
    assert resolved_a.is_admin is False
    assert req_a.state.organization_host is True

    # Org host where the admin has NO TenantMembership: refused with 401.
    monkeypatch.setattr(
        memberships, "resolve_request_host_tenant_async", AsyncMock(return_value=_Host(org_b))
    )
    req_b = Request({"type": "http", "path": "/api/auth/login", "headers": []})
    with pytest.raises(HTTPException) as caught:
        await memberships.resolve_session(admin, req_b)
    assert caught.value.status_code == 401
