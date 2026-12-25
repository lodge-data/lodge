"""End-to-end tests for tenant-context resolution.

These tests prove the contract from the JWT issuance side through
to the auth dependency stamping the contextvar:

  1. JWT carries the user's ``tenant_id`` claim
  2. ``validate_access_token`` round-trips it onto AuthUser
  3. ``get_current_user`` calls ``set_request_tenant_id`` so endpoint
     code sees the per-request scope via :func:`get_tenant_id`, and
     response middleware can read the same scope from ``Request.state``
  4. The ``X-Tenant-Id`` header sets the scope only for a system admin
     (no home tenant); tenant admins and non-admins keep their own tenant
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


@pytest.fixture
def public_tenant_probe_route(client: TestClient):
    """Mount an unauthenticated probe to prove headers alone do not scope."""
    router = APIRouter()

    @router.get("/test/tenant-public-probe")
    async def probe() -> dict:
        tid = get_tenant_id()
        return {"contextvar_tenant_id": str(tid) if tid else None}

    app = client.app
    app.include_router(router)
    yield "/test/tenant-public-probe"
    app.router.routes = [
        r for r in app.router.routes if getattr(r, "path", None) != "/test/tenant-public-probe"
    ]


@pytest.fixture
def tenant_probe_route(client: TestClient):
    """Mount a one-off probe route that returns the current tenant
    contextvar value. Sits alongside the prod routes, gets removed
    on fixture teardown so it doesn't leak between tests."""
    router = APIRouter()

    @router.get("/test/tenant-probe")
    async def probe(user: AuthUser = Depends(get_current_user)) -> dict:
        tid = get_tenant_id()
        return {
            "auth_user_tenant_id": str(user.tenant_id) if user.tenant_id else None,
            "contextvar_tenant_id": str(tid) if tid else None,
        }

    app = client.app
    app.include_router(router)
    yield "/test/tenant-probe"
    # Teardown: remove the route so a later test doesn't see it.
    app.router.routes = [
        r for r in app.router.routes if getattr(r, "path", None) != "/test/tenant-probe"
    ]


class TestAuthSideTenantResolution:
    def test_jwt_round_trips_tenant_id_onto_auth_user(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        admin_user: User,
        tenant_probe_route: str,
        provisioned_tenant: Tenant,
    ) -> None:
        # Stamp a tenant_id on the user, mint a fresh token, and
        # confirm the contextvar lands the same UUID inside the
        # request.
        tenant_id = provisioned_tenant.id
        admin_user.tenant_id = tenant_id
        db_session.add(admin_user)
        db_session.commit()

        import backend.core.auth.tokens as tokens

        fresh_token = tokens.issue_token_pair(admin_user).access_token
        original_auth = admin_client.headers.get("Authorization")
        admin_client.headers["Authorization"] = f"Bearer {fresh_token}"
        try:
            res = admin_client.get(tenant_probe_route)
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["auth_user_tenant_id"] == str(tenant_id)
            assert body["contextvar_tenant_id"] == str(tenant_id)
        finally:
            if original_auth is not None:
                admin_client.headers["Authorization"] = original_auth
            else:
                admin_client.headers.pop("Authorization", None)

    def test_user_without_tenant_id_resolves_to_none(
        self,
        admin_client: TestClient,
        async_redis,
        admin_user: User,
        tenant_probe_route: str,
    ) -> None:
        # Legacy single-scope deployments: users.tenant_id is NULL.
        # The contextvar must stay None (legacy single-scope mode).
        assert admin_user.tenant_id is None

        res = admin_client.get(tenant_probe_route)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["auth_user_tenant_id"] is None
        assert body["contextvar_tenant_id"] is None

    def test_system_admin_x_tenant_id_header_sets_scope(
        self,
        admin_client: TestClient,
        async_redis,
        admin_user: User,
        tenant_probe_route: str,
        provisioned_tenant: Tenant,
    ) -> None:
        # Admin override path: a system admin (no home tenant) scopes a
        # request into a tenant with the header.
        assert admin_user.tenant_id is None
        admin_client.headers["X-Tenant-Id"] = str(provisioned_tenant.id)
        try:
            res = admin_client.get(tenant_probe_route)
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["auth_user_tenant_id"] is None
            assert body["contextvar_tenant_id"] == str(provisioned_tenant.id)
        finally:
            admin_client.headers.pop("X-Tenant-Id", None)

    def test_tenant_admin_x_tenant_id_header_is_refused(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        admin_user: User,
        tenant_probe_route: str,
        provisioned_tenant: Tenant,
    ) -> None:
        # A tenant-scoped admin cannot scope itself into a sibling tenant.
        user_tenant = provisioned_tenant.id
        header_tenant = create_tenant(db_session, name="Sibling Tenant", slug="sibling-tenant").id
        admin_user.tenant_id = user_tenant
        db_session.add(admin_user)
        db_session.commit()

        import backend.core.auth.tokens as tokens

        fresh_token = tokens.issue_token_pair(admin_user).access_token
        original_auth = admin_client.headers.get("Authorization")
        admin_client.headers["Authorization"] = f"Bearer {fresh_token}"
        admin_client.headers["X-Tenant-Id"] = str(header_tenant)
        try:
            refused = admin_client.get(tenant_probe_route)
            assert refused.status_code == 403, refused.text
            assert refused.json() == {"detail": "Organization access denied"}
            del admin_client.headers["X-Tenant-Id"]
            res = admin_client.get(tenant_probe_route)
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["auth_user_tenant_id"] == str(user_tenant)
            assert body["contextvar_tenant_id"] == str(user_tenant)
        finally:
            if original_auth is not None:
                admin_client.headers["Authorization"] = original_auth
            else:
                admin_client.headers.pop("Authorization", None)
            admin_client.headers.pop("X-Tenant-Id", None)

    def test_non_admin_x_tenant_id_header_is_refused(
        self,
        user_client: TestClient,
        async_redis,
        db_session: Session,
        normal_user: User,
        tenant_probe_route: str,
        provisioned_tenant: Tenant,
    ) -> None:
        user_tenant = provisioned_tenant.id
        # No Tenant row: a refused header must never reach admission.
        header_tenant = uuid.uuid4()
        normal_user.tenant_id = user_tenant
        db_session.add(normal_user)
        db_session.commit()

        import backend.core.auth.tokens as tokens

        fresh_token = tokens.issue_token_pair(normal_user).access_token
        original_auth = user_client.headers.get("Authorization")
        user_client.headers["Authorization"] = f"Bearer {fresh_token}"
        user_client.headers["X-Tenant-Id"] = str(header_tenant)
        try:
            refused = user_client.get(tenant_probe_route)
            assert refused.status_code == 403, refused.text
            assert refused.json() == {"detail": "Organization access denied"}
            del user_client.headers["X-Tenant-Id"]
            res = user_client.get(tenant_probe_route)
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["auth_user_tenant_id"] == str(user_tenant)
            assert body["contextvar_tenant_id"] == str(user_tenant)
        finally:
            if original_auth is not None:
                user_client.headers["Authorization"] = original_auth
            else:
                user_client.headers.pop("Authorization", None)
            user_client.headers.pop("X-Tenant-Id", None)

    def test_unauthenticated_x_tenant_id_header_is_ignored(
        self,
        client: TestClient,
        public_tenant_probe_route: str,
    ) -> None:
        res = client.get(
            public_tenant_probe_route,
            headers={"X-Tenant-Id": str(uuid.uuid4())},
        )

        assert res.status_code == 200, res.text
        assert res.json()["contextvar_tenant_id"] is None
