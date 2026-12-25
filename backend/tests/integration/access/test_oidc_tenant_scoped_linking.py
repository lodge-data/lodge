"""Tenant IdP sign-in must never reach an account outside the tenant.

A tenant admin configures the tenant's OIDC provider, so the IdP can assert any
email or sub. These tests pin that such an IdP can only sign in (or link) users
who already belong to the tenant, while deployment-level OIDC is unchanged.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.enterprise.auth.oidc.provider import OIDCAuthProvider
from backend.enterprise.auth.oidc.types import OIDCRejectionReason, OIDCScopeRejected
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.tests.support.google_oidc import trust_deployment_issuer

pytestmark = pytest.mark.integration


def _tenant(session: Session) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=f"SSO Org {uuid.uuid4().hex[:6]}",
        slug=f"sso-{uuid.uuid4().hex[:8]}",
        status="active",
    )
    session.add(tenant)
    session.commit()
    return tenant


def _user(
    session: Session,
    *,
    email: str,
    tenant_id: Optional[uuid.UUID],
    is_admin: bool = False,
    auth_provider: str = "local",
    external_id: Optional[str] = None,
) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant_id,
        auth_provider=auth_provider,
        external_id=external_id,
    )
    session.add(user)
    session.commit()
    return user


@pytest.fixture
def provider(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> OIDCAuthProvider:
    monkeypatch.setattr(settings, "oidc_require_invitation", False)
    monkeypatch.setattr(settings, "oidc_auto_create_users", True)
    monkeypatch.setattr(settings, "oidc_admin_groups", [])
    trust_deployment_issuer(db_session, monkeypatch)
    return OIDCAuthProvider(
        lambda: Session(bind=db_session.get_bind(), join_transaction_mode="create_savepoint")
    )


def _oauth(email: str, sub: str) -> MagicMock:
    oauth = MagicMock()
    oauth.oidc.authorize_access_token = AsyncMock(
        return_value={"userinfo": {"sub": sub, "email": email, "email_verified": True}}
    )
    return oauth


def _request() -> SimpleNamespace:
    return SimpleNamespace(client=SimpleNamespace(host="203.0.113.7"), headers={})


async def _login(
    provider: OIDCAuthProvider,
    *,
    email: str,
    sub: str,
    tenant_id: Optional[uuid.UUID],
):
    return await provider.handle_callback(
        _request(), tenant_id=tenant_id, tenant_oauth=_oauth(email, sub)
    )


async def _expect_conflict(provider, *, email, sub, tenant_id) -> None:
    with pytest.raises(OIDCScopeRejected) as exc:
        await _login(provider, email=email, sub=sub, tenant_id=tenant_id)
    assert exc.value.reason is OIDCRejectionReason.CROSS_TENANT_IDENTITY_CONFLICT


def _reload(session: Session, user: User) -> User:
    session.expire_all()
    return session.get(User, user.id)


@pytest.mark.asyncio
async def test_tenant_idp_cannot_link_system_admin_by_email(provider, db_session) -> None:
    tenant = _tenant(db_session)
    operator = _user(db_session, email="ops@deploy.test", tenant_id=None, is_admin=True)

    await _expect_conflict(provider, email=operator.email, sub="forged", tenant_id=tenant.id)

    after = _reload(db_session, operator)
    assert after.auth_provider == "local"
    assert after.external_id is None
    assert after.tenant_id is None


@pytest.mark.asyncio
async def test_tenant_idp_cannot_link_other_tenants_user_by_email(provider, db_session) -> None:
    attacker_tenant = _tenant(db_session)
    victim_tenant = _tenant(db_session)
    victim = _user(db_session, email="victim@victim.test", tenant_id=victim_tenant.id)

    await _expect_conflict(provider, email=victim.email, sub="forged", tenant_id=attacker_tenant.id)

    after = _reload(db_session, victim)
    assert after.auth_provider == "local"
    assert after.external_id is None
    assert after.tenant_id == victim_tenant.id


@pytest.mark.asyncio
async def test_tenant_idp_cannot_match_other_tenants_user_by_forged_sub(
    provider, db_session
) -> None:
    attacker_tenant = _tenant(db_session)
    victim_tenant = _tenant(db_session)
    victim = _user(
        db_session,
        email="victim@victim.test",
        tenant_id=victim_tenant.id,
        auth_provider="oidc",
        external_id="victim-sub",
    )

    await _expect_conflict(
        provider, email="someone@attacker.test", sub="victim-sub", tenant_id=attacker_tenant.id
    )

    assert _reload(db_session, victim).tenant_id == victim_tenant.id
    created = db_session.exec(select(User).where(User.email == "someone@attacker.test")).first()
    assert created is None


@pytest.mark.asyncio
async def test_tenant_idp_cannot_match_system_admin_by_forged_sub(provider, db_session) -> None:
    tenant = _tenant(db_session)
    _user(
        db_session,
        email="ops@deploy.test",
        tenant_id=None,
        is_admin=True,
        auth_provider="oidc",
        external_id="ops-sub",
    )

    await _expect_conflict(provider, email="x@attacker.test", sub="ops-sub", tenant_id=tenant.id)


@pytest.mark.asyncio
async def test_tenant_idp_still_links_same_tenant_user(provider, db_session) -> None:
    tenant = _tenant(db_session)
    member = _user(db_session, email="member@acme.test", tenant_id=tenant.id)

    token = await _login(provider, email=member.email, sub="member-sub", tenant_id=tenant.id)

    assert token.access_token
    after = _reload(db_session, member)
    assert (after.auth_provider, after.external_id) == ("oidc", "member-sub")
    assert after.tenant_id == tenant.id

    # A second login resolves by sub inside the same tenant.
    again = await _login(provider, email=member.email, sub="member-sub", tenant_id=tenant.id)
    assert again.access_token


@pytest.mark.asyncio
async def test_tenant_idp_auto_creates_user_bound_to_tenant(provider, db_session) -> None:
    tenant = _tenant(db_session)

    await _login(provider, email="new@acme.test", sub="new-sub", tenant_id=tenant.id)

    created = db_session.exec(select(User).where(User.email == "new@acme.test")).one()
    assert created.tenant_id == tenant.id
    assert created.is_admin is False


@pytest.mark.asyncio
async def test_deployment_oidc_behaviour_is_unchanged(provider, db_session) -> None:
    operator = _user(db_session, email="ops@deploy.test", tenant_id=None, is_admin=True)
    tenant = _tenant(db_session)
    tenant_user = _user(db_session, email="member@acme.test", tenant_id=tenant.id)

    await _login(provider, email=operator.email, sub="ops-sub", tenant_id=None)
    await _login(provider, email=tenant_user.email, sub="member-sub", tenant_id=None)

    assert _reload(db_session, operator).external_id == "ops-sub"
    assert _reload(db_session, operator).tenant_id is None
    assert _reload(db_session, tenant_user).external_id == "member-sub"
    assert _reload(db_session, tenant_user).tenant_id == tenant.id
