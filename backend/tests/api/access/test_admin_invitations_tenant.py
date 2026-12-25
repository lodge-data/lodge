"""Tenant administrators manage their own tenant's invitations, and only those."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.models.access.invitations import PendingUserInvitation
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant

pytestmark = [pytest.mark.integration, pytest.mark.tenant_isolation]

TENANT_A = uuid.UUID("aaaaaaaa-4444-4000-8000-000000000001")
TENANT_B = uuid.UUID("bbbbbbbb-4444-4000-8000-000000000002")
URL = "/api/admin/invitations"


@pytest.fixture(autouse=True)
def tenants(db_session: Session) -> None:
    db_session.add(Tenant(id=TENANT_A, name="Tenant A", slug="inv-tenant-a"))
    db_session.add(Tenant(id=TENANT_B, name="Tenant B", slug="inv-tenant-b"))
    db_session.commit()
    # Both tenants own example.com, the domain _email() invites on.
    _verify_domain(db_session, TENANT_A, "example.com")
    _verify_domain(db_session, TENANT_B, "example.com")


def _verify_domain(session: Session, tenant_id: uuid.UUID, domain: str) -> None:
    from backend.models.tenants.oidc_domain_verifications import TenantOidcDomainVerification

    session.add(
        TenantOidcDomainVerification(
            tenant_id=tenant_id,
            domain=domain,
            challenge_token=uuid.uuid4().hex,
            status="verified",
        )
    )
    session.commit()


def _user(session: Session, *, tenant_id, is_admin: bool, email: str | None = None) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email or f"u-{uuid.uuid4().hex[:8]}@test.local",
        display_name="User",
        hashed_password=hash_password("test-password-1234"),
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _grant_user_manage(session: Session, user: User) -> None:
    role = RoleDefinition(
        tenant_id=user.tenant_id,
        project_id=None,
        scope="tenant",
        key=f"custom_{uuid.uuid4().hex[:8]}",
        name="User manager",
        description="Test grant.",
        capabilities=["tenant.user.manage"],
        builtin=False,
        public_label="member",
        grants_project_read=False,
    )
    session.add(role)
    session.flush()
    session.add(
        TenantRoleGrant(tenant_id=user.tenant_id, user_id=user.id, group_id=None, role_id=role.id)
    )
    session.commit()


def _as(client: TestClient, user: User) -> TestClient:
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    return client


def _invitation(session: Session, *, tenant_id, email: str) -> PendingUserInvitation:
    row = PendingUserInvitation(email=email, tenant_id=tenant_id, invited_by_email="x@test.local")
    session.add(row)
    session.commit()
    return row


def _email() -> str:
    return f"invitee-{uuid.uuid4().hex[:8]}@example.com"


def test_tenant_admin_lists_only_own_tenant(client: TestClient, db_session: Session) -> None:
    mine = _invitation(db_session, tenant_id=TENANT_A, email=_email())
    theirs = _invitation(db_session, tenant_id=TENANT_B, email=_email())
    deployment = _invitation(db_session, tenant_id=None, email=_email())

    res = _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True)).get(URL)

    assert res.status_code == 200, res.text
    ids = {i["id"] for i in res.json()["invitations"]}
    assert str(mine.id) in ids
    assert str(theirs.id) not in ids and str(deployment.id) not in ids


def test_tenant_admin_creates_into_own_tenant(client: TestClient, db_session: Session) -> None:
    email = _email()
    res = _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True)).post(
        URL, json={"email": email, "is_admin_on_first_login": True}
    )

    assert res.status_code == 201, res.text
    assert res.json()["tenant_id"] == str(TENANT_A)
    assert res.json()["is_admin_on_first_login"] is True


def test_tenant_admin_cannot_choose_another_tenant(client: TestClient, db_session: Session) -> None:
    res = _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True)).post(
        URL, json={"email": _email(), "tenant_id": str(TENANT_B)}
    )

    assert res.status_code == 403, res.text
    assert not db_session.exec(
        select(PendingUserInvitation).where(PendingUserInvitation.tenant_id == TENANT_B)
    ).all()


def test_user_manager_without_administrator_cannot_invite_an_admin(
    client: TestClient, db_session: Session
) -> None:
    manager = _user(db_session, tenant_id=TENANT_A, is_admin=False)
    _grant_user_manage(db_session, manager)
    _as(client, manager)

    refused = client.post(URL, json={"email": _email(), "is_admin_on_first_login": True})
    allowed = client.post(URL, json={"email": _email()})

    assert refused.status_code == 403, refused.text
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["tenant_id"] == str(TENANT_A)
    assert allowed.json()["is_admin_on_first_login"] is False


def test_member_without_capability_is_refused(client: TestClient, db_session: Session) -> None:
    _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=False))
    assert client.get(URL).status_code == 403
    assert client.post(URL, json={"email": _email()}).status_code == 403


def test_tenant_admin_deletes_only_own_tenant(client: TestClient, db_session: Session) -> None:
    mine = _invitation(db_session, tenant_id=TENANT_A, email=_email())
    theirs = _invitation(db_session, tenant_id=TENANT_B, email=_email())
    mine_id, theirs_id = mine.id, theirs.id
    _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True))

    assert client.delete(f"{URL}/{theirs_id}").status_code == 404
    assert client.delete(f"{URL}/{mine_id}").status_code == 204
    db_session.expire_all()
    assert db_session.get(PendingUserInvitation, theirs_id) is not None
    assert db_session.get(PendingUserInvitation, mine_id) is None


def test_existence_of_accounts_in_other_tenants_is_not_revealed(
    client: TestClient, db_session: Session
) -> None:
    """Only the caller's own tenant answers "already a user".

    Answering for every tenant made create an oracle for whether an address
    has an account anywhere in the deployment. An invitation for someone whose
    account lives elsewhere is harmless: that sign-in is refused as a
    cross-tenant identity conflict.
    """
    here, elsewhere = _email(), _email()
    _user(db_session, tenant_id=TENANT_A, is_admin=False, email=here)
    _user(db_session, tenant_id=TENANT_B, is_admin=False, email=elsewhere)
    _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True))

    own = client.post(URL, json={"email": here})
    other = client.post(URL, json={"email": elsewhere})

    assert own.status_code == 409, own.text
    assert other.status_code == 201, other.text


def test_tenant_may_only_invite_on_a_domain_it_verified(
    client: TestClient, db_session: Session
) -> None:
    """No squatting addresses the tenant does not own.

    A tenant administrator controls their own IdP; without proof of domain
    ownership they could invite someone@othercompany.com and assert it.
    """
    _verify_domain(db_session, TENANT_B, "victim.test")
    _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True))

    refused = client.post(URL, json={"email": "cfo@victim.test"})

    assert refused.status_code == 400, refused.text
    assert "Verify" in refused.json()["detail"]
    assert not db_session.exec(
        select(PendingUserInvitation).where(PendingUserInvitation.email == "cfo@victim.test")
    ).all()


def test_operator_identity_is_withheld_from_tenant_viewers(
    client: TestClient, db_session: Session
) -> None:
    operator = _user(db_session, tenant_id=None, is_admin=True, email="ops@lodge.test")
    colleague = _user(db_session, tenant_id=TENANT_A, is_admin=True, email="lead@example.com")
    by_operator = PendingUserInvitation(
        email=_email(),
        tenant_id=TENANT_A,
        invited_by_user_id=operator.id,
        invited_by_email=operator.email,
    )
    by_colleague = PendingUserInvitation(
        email=_email(),
        tenant_id=TENANT_A,
        invited_by_user_id=colleague.id,
        invited_by_email=colleague.email,
    )
    db_session.add_all([by_operator, by_colleague])
    db_session.commit()

    res = _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True)).get(URL)

    assert res.status_code == 200, res.text
    inviters = {i["id"]: i["invited_by_email"] for i in res.json()["invitations"]}
    assert inviters[str(by_operator.id)] is None
    assert inviters[str(by_colleague.id)] == "lead@example.com"


def test_same_email_may_be_invited_by_two_tenants(client: TestClient, db_session: Session) -> None:
    email = _email()
    _invitation(db_session, tenant_id=TENANT_B, email=email)

    res = _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True)).post(
        URL, json={"email": email}
    )
    assert res.status_code == 201, res.text
    assert client.post(URL, json={"email": email}).status_code == 409


def test_invitation_domain_must_be_on_tenant_allowlist(
    client: TestClient, db_session: Session
) -> None:
    from backend.models.tenants.oidc_configs import TenantOidcConfig

    db_session.add(
        TenantOidcConfig(
            tenant_id=TENANT_A,
            provider_url="https://idp.example.com",
            client_id="c",
            client_secret_encrypted="x",
            allowed_email_domains="acme.test",
            require_verified_domain=False,
        )
    )
    db_session.commit()
    _verify_domain(db_session, TENANT_A, "acme.test")
    _verify_domain(db_session, TENANT_A, "other.test")
    _as(client, _user(db_session, tenant_id=TENANT_A, is_admin=True))

    # Owned but not on the SSO allowlist: still refused.
    assert client.post(URL, json={"email": "a@other.test"}).status_code == 400
    assert client.post(URL, json={"email": "a@acme.test"}).status_code == 201


def test_system_admin_sees_all_and_chooses_tenant(
    admin_client: TestClient, db_session: Session
) -> None:
    other = _invitation(db_session, tenant_id=TENANT_B, email=_email())

    listed = {i["id"] for i in admin_client.get(URL).json()["invitations"]}
    assert str(other.id) in listed

    chosen = admin_client.post(URL, json={"email": _email(), "tenant_id": str(TENANT_A)})
    assert chosen.status_code == 201 and chosen.json()["tenant_id"] == str(TENANT_A)

    none = admin_client.post(URL, json={"email": _email()})
    assert none.status_code == 201 and none.json()["tenant_id"] is None

    missing = admin_client.post(URL, json={"email": _email(), "tenant_id": str(uuid.uuid4())})
    assert missing.status_code == 404

    assert admin_client.delete(f"{URL}/{other.id}").status_code == 204
