"""An invitation applies only to a sign-in through the tenant it belongs to.

Invitations used to match on email alone, so one meant for tenant A (possibly
admin-on-first-login) took effect when that address signed in through tenant B's
IdP and made the invitee an administrator of B.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.config import settings
from backend.enterprise.auth.oidc import _find_active_invitation
from backend.enterprise.auth.oidc.provider import OIDCAuthProvider
from backend.enterprise.auth.oidc.types import OIDCRejectionReason, OIDCScopeRejected
from backend.models.access.invitations import PendingUserInvitation
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.tests.support.google_oidc import DEPLOYMENT_ISSUER, trust_deployment_issuer

pytestmark = pytest.mark.integration


def _tenant(session: Session) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=f"Inv Org {uuid.uuid4().hex[:6]}",
        slug=f"inv-{uuid.uuid4().hex[:8]}",
        status="active",
    )
    session.add(tenant)
    session.commit()
    return tenant


def _invite(
    session: Session, *, email: str, tenant_id: Optional[uuid.UUID], admin: bool = False
) -> PendingUserInvitation:
    row = PendingUserInvitation(
        email=email,
        tenant_id=tenant_id,
        is_admin_on_first_login=admin,
        invited_by_email="admin@lodge.local",
    )
    session.add(row)
    session.commit()
    return row


@pytest.fixture
def provider(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> OIDCAuthProvider:
    monkeypatch.setattr(settings, "oidc_require_invitation", True)
    monkeypatch.setattr(settings, "oidc_auto_create_users", False)
    monkeypatch.setattr(settings, "oidc_admin_groups", [])
    trust_deployment_issuer(db_session, monkeypatch)
    return OIDCAuthProvider(
        lambda: Session(bind=db_session.get_bind(), join_transaction_mode="create_savepoint")
    )


async def _login(
    provider: OIDCAuthProvider,
    *,
    email: str,
    tenant_id: Optional[uuid.UUID],
    issuer: str = DEPLOYMENT_ISSUER,
):
    oauth = MagicMock()
    claims = {"iss": issuer, "sub": f"sub-{email}", "email": email, "email_verified": True}
    oauth.oidc.authorize_access_token = AsyncMock(return_value={"userinfo": claims})
    request = SimpleNamespace(client=SimpleNamespace(host="203.0.113.7"), headers={})
    return await provider.handle_callback(request, tenant_id=tenant_id, tenant_oauth=oauth)


@pytest.mark.asyncio
async def test_invitation_for_tenant_a_does_not_apply_through_tenant_b(provider, db_session):
    tenant_a, tenant_b = _tenant(db_session), _tenant(db_session)
    invitation = _invite(db_session, email="x@acme.test", tenant_id=tenant_a.id, admin=True)

    with pytest.raises(OIDCScopeRejected) as exc:
        await _login(provider, email="x@acme.test", tenant_id=tenant_b.id)

    assert exc.value.reason is OIDCRejectionReason.INVITATION_REQUIRED
    assert db_session.exec(select(User).where(User.email == "x@acme.test")).first() is None
    db_session.expire_all()
    assert db_session.get(PendingUserInvitation, invitation.id).consumed_at is None


@pytest.mark.asyncio
async def test_invitation_applies_through_its_own_tenant_and_binds_user(provider, db_session):
    tenant_a = _tenant(db_session)
    invitation = _invite(db_session, email="y@acme.test", tenant_id=tenant_a.id, admin=True)

    token = await _login(provider, email="y@acme.test", tenant_id=tenant_a.id)

    assert token.access_token
    user = db_session.exec(select(User).where(User.email == "y@acme.test")).one()
    assert user.tenant_id == tenant_a.id
    assert user.is_admin is True
    db_session.expire_all()
    consumed = db_session.get(PendingUserInvitation, invitation.id)
    assert consumed.consumed_at is not None and consumed.consumed_by_user_id == user.id


@pytest.mark.asyncio
async def test_tenant_invitation_does_not_apply_to_deployment_login(provider, db_session):
    tenant_a = _tenant(db_session)
    _invite(db_session, email="z@acme.test", tenant_id=tenant_a.id, admin=True)

    with pytest.raises(OIDCScopeRejected) as exc:
        await _login(provider, email="z@acme.test", tenant_id=None)

    assert exc.value.reason is OIDCRejectionReason.INVITATION_REQUIRED
    assert db_session.exec(select(User).where(User.email == "z@acme.test")).first() is None


@pytest.mark.asyncio
async def test_deployment_invitation_does_not_apply_to_tenant_login(provider, db_session):
    tenant_a = _tenant(db_session)
    _invite(db_session, email="w@acme.test", tenant_id=None, admin=True)

    with pytest.raises(OIDCScopeRejected) as exc:
        await _login(provider, email="w@acme.test", tenant_id=tenant_a.id)

    assert exc.value.reason is OIDCRejectionReason.INVITATION_REQUIRED


@pytest.mark.asyncio
async def test_deployment_invitation_applies_to_deployment_login(provider, db_session):
    _invite(db_session, email="v@acme.test", tenant_id=None)

    await _login(provider, email="v@acme.test", tenant_id=None)

    user = db_session.exec(select(User).where(User.email == "v@acme.test")).one()
    assert user.tenant_id is None and user.is_admin is False


def test_find_active_invitation_selects_the_logins_tenant(db_session):
    tenant_a, tenant_b = _tenant(db_session), _tenant(db_session)
    in_a = _invite(db_session, email="both@acme.test", tenant_id=tenant_a.id)
    in_b = _invite(db_session, email="both@acme.test", tenant_id=tenant_b.id)

    assert _find_active_invitation(db_session, "both@acme.test", tenant_a.id).id == in_a.id
    assert _find_active_invitation(db_session, "both@acme.test", tenant_b.id).id == in_b.id
    assert _find_active_invitation(db_session, "both@acme.test", None) is None


def test_uniqueness_is_per_tenant_including_null_tenant(db_session):
    tenant_a, tenant_b = _tenant(db_session), _tenant(db_session)
    _invite(db_session, email="dup@acme.test", tenant_id=tenant_a.id)
    _invite(db_session, email="dup@acme.test", tenant_id=tenant_b.id)
    _invite(db_session, email="dup@acme.test", tenant_id=None)

    for tenant_id in (tenant_a.id, None):
        with pytest.raises(IntegrityError):
            _invite(db_session, email="dup@acme.test", tenant_id=tenant_id)
        db_session.rollback()


@pytest.mark.asyncio
async def test_tenant_require_invitation_flag_is_enforced(provider, db_session, monkeypatch):
    from backend.models.tenants.oidc_configs import TenantOidcConfig

    monkeypatch.setattr(settings, "oidc_require_invitation", False)
    monkeypatch.setattr(settings, "oidc_auto_create_users", True)
    tenant_a = _tenant(db_session)
    issuer = "https://idp.example.com"
    db_session.add(
        TenantOidcConfig(
            tenant_id=tenant_a.id,
            provider_url=issuer,
            client_id="c",
            client_secret_encrypted="x",
            require_invitation=True,
        )
    )
    db_session.commit()

    with pytest.raises(OIDCScopeRejected) as exc:
        await _login(provider, email="open@acme.test", tenant_id=tenant_a.id, issuer=issuer)
    assert exc.value.reason is OIDCRejectionReason.INVITATION_REQUIRED

    _invite(db_session, email="open@acme.test", tenant_id=tenant_a.id)
    token = await _login(provider, email="open@acme.test", tenant_id=tenant_a.id, issuer=issuer)
    assert token.access_token
