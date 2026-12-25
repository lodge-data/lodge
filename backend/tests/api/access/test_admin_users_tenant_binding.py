"""Tenant binding at user create/update.

A system admin can pick the tenant explicitly; with no explicit choice
the ambient scope wins, and on managed single-tenant installs the one
active tenant is inferred (a fresh customer VPS's bootstrap admin used
to mint tenant-less users). Tenant-scoped admins can never choose.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


def _make_tenant(session: Session, name: str) -> Tenant:
    tenant = Tenant(name=name, slug=name.lower().replace(" ", "-"), settings_json={})
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    return tenant


def _tenant_admin_client(
    client: TestClient, session: Session, tenant_id: uuid.UUID
) -> TestClient:
    admin = User(
        id=uuid.uuid4(),
        email=f"tadmin-{uuid.uuid4().hex[:8]}@test.local",
        display_name="Tenant Admin",
        hashed_password=hash_password("test-password-1234"),
        is_admin=True,
        is_active=True,
        tenant_id=tenant_id,
    )
    session.add(admin)
    session.commit()
    client.headers.update(
        {"Authorization": f"Bearer {issue_token_pair(admin).access_token}"}
    )
    return client


def test_system_admin_creates_user_with_explicit_tenant(
    admin_client: TestClient, db_session: Session
) -> None:
    tenant = _make_tenant(db_session, f"Explicit {uuid.uuid4().hex[:6]}")
    email = f"explicit-{uuid.uuid4().hex[:8]}@test.local"

    res = admin_client.post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Explicit",
            "tenant_id": str(tenant.id),
        },
    )

    assert res.status_code == 201, res.text
    assert res.json()["tenant_id"] == str(tenant.id)
    user = db_session.exec(select(User).where(User.email == email)).one()
    assert user.tenant_id == tenant.id


@pytest.mark.usefixtures("without_default_test_tenant")
def test_create_infers_single_tenant_on_managed_install(
    admin_client: TestClient, db_session: Session, monkeypatch
) -> None:
    tenant = _make_tenant(db_session, f"Managed {uuid.uuid4().hex[:6]}")
    monkeypatch.setattr(settings, "deployment_max_tenants", 1)
    email = f"inferred-{uuid.uuid4().hex[:8]}@test.local"

    res = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Inferred"},
    )

    assert res.status_code == 201, res.text
    user = db_session.exec(select(User).where(User.email == email)).one()
    assert user.tenant_id == tenant.id


def test_explicit_tenant_requires_live_tenant(
    admin_client: TestClient,
) -> None:
    res = admin_client.post(
        "/api/admin/users",
        json={
            "email": f"ghost-{uuid.uuid4().hex[:8]}@test.local",
            "display_name": "Ghost",
            "tenant_id": str(uuid.uuid4()),
        },
    )
    assert res.status_code == 400
    assert "active tenant" in res.json()["detail"]


def test_tenant_admin_cannot_choose_tenant(
    client: TestClient, db_session: Session
) -> None:
    home = _make_tenant(db_session, f"Home {uuid.uuid4().hex[:6]}")
    other = _make_tenant(db_session, f"Other {uuid.uuid4().hex[:6]}")
    tenant_client = _tenant_admin_client(client, db_session, home.id)

    res = tenant_client.post(
        "/api/admin/users",
        json={
            "email": f"steal-{uuid.uuid4().hex[:8]}@test.local",
            "display_name": "Steal",
            "tenant_id": str(other.id),
        },
    )
    assert res.status_code == 403

    # Without an explicit tenant, their own scope stamps the user.
    email = f"scoped-{uuid.uuid4().hex[:8]}@test.local"
    res = tenant_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Scoped"},
    )
    assert res.status_code == 201, res.text
    user = db_session.exec(select(User).where(User.email == email)).one()
    assert user.tenant_id == home.id


def test_system_admin_reassigns_tenant(
    admin_client: TestClient, db_session: Session
) -> None:
    tenant = _make_tenant(db_session, f"Target {uuid.uuid4().hex[:6]}")
    email = f"move-{uuid.uuid4().hex[:8]}@test.local"
    created = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Move"},
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]

    res = admin_client.patch(
        f"/api/admin/users/{user_id}",
        json={"tenant_id": str(tenant.id)},
    )
    assert res.status_code == 200, res.text
    assert res.json()["tenant_id"] == str(tenant.id)

    cleared = admin_client.patch(
        f"/api/admin/users/{user_id}",
        json={"tenant_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["tenant_id"] is None


def test_cannot_change_own_tenant_binding(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    tenant = _make_tenant(db_session, f"Self {uuid.uuid4().hex[:6]}")
    res = admin_client.patch(
        f"/api/admin/users/{admin_user.id}",
        json={"tenant_id": str(tenant.id)},
    )
    assert res.status_code == 400
    assert "own tenant" in res.json()["detail"]


def test_tenant_admin_cannot_reassign_tenant(
    client: TestClient, db_session: Session
) -> None:
    home = _make_tenant(db_session, f"HomeR {uuid.uuid4().hex[:6]}")
    other = _make_tenant(db_session, f"OtherR {uuid.uuid4().hex[:6]}")
    member = User(
        id=uuid.uuid4(),
        email=f"member-{uuid.uuid4().hex[:8]}@test.local",
        display_name="Member",
        hashed_password=hash_password("test-password-1234"),
        is_admin=False,
        is_active=True,
        tenant_id=home.id,
    )
    db_session.add(member)
    db_session.commit()
    tenant_client = _tenant_admin_client(client, db_session, home.id)

    res = tenant_client.patch(
        f"/api/admin/users/{member.id}",
        json={"tenant_id": str(other.id)},
    )
    assert res.status_code == 403
