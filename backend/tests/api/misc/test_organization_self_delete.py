"""An organization's administrator deletes their own self-serve organization.

Every step goes through the real routes and the test database: signup,
deletion, the scheduled purge, and signing up again with the same email.
Stripe is the in-memory fake, Microsoft Marketplace the fake marketplace,
and object storage a recording stand-in.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.db.owner_operations import create_asset_table
from backend.models.access.api_keys import ApiKey
from backend.models.access.guests import Guest
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tenants.growth_trials import GrowthTrial
from backend.models.tenants.share_agreements import TenantShareAgreement
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import request_admission
from backend.modules.metering.presets import STARTER_PRESET
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.tenants import organization_purge
from backend.modules.tenants.self_delete import (
    CONTRACT_ORGANIZATION,
    ORGANIZATION_DELETED,
    WRONG_NAME,
    request_deletion,
)
from backend.modules.tenants.self_serve import CURRENT_TERMS_VERSION
from backend.tests.support.fake_stripe import PRICES
from backend.tests.support.fake_stripe_checkout import install_fake_stripe_checkout
from backend.tests.support.http_fixtures import _create_user, _token_for
from backend.tests.support.self_serve_signup import (
    IDEA,
    configure_self_serve_signup,
    seed_free_ai_models,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

EMAIL = "alex@northstar.example"
PASSWORD = "correct horse battery"
PATH = "/api/billing/self/delete-organization"


class _Storage:
    """Object storage that records what is left, keyed by tenant prefix."""

    def __init__(self) -> None:
        self.keys: list[str] = ["documents/a.pdf", "tables/b.parquet"]

    def list(self, prefix: str = ""):
        return iter(list(self.keys))

    def delete(self, key: str) -> None:
        self.keys.remove(key)


@pytest.fixture
def mailbox(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, session_factory
) -> dict[str, list]:
    configure_self_serve_signup(monkeypatch)
    # The app and the test share one session. The request-usage flusher runs on
    # the app's thread, so a timed flush must not commit in the middle of a purge.
    monkeypatch.setattr(request_admission, "FLUSH_INTERVAL_S", 3600.0)
    seed_free_ai_models(db_session, monkeypatch)
    monkeypatch.setattr("backend.app_database.session_factory", session_factory)
    sent: dict[str, list] = {"verification": []}
    monkeypatch.setattr(
        "backend.api.self_serve.send_self_serve_verification_email",
        lambda _session, **kwargs: sent["verification"].append(kwargs),
    )
    monkeypatch.setattr(
        "backend.modules.communications.onboarding_email.send_resend_email",
        lambda **_kwargs: None,
    )
    return sent


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch, session_factory) -> _Storage:
    """Recorded object storage behind the real metering wrapper.

    ``session_factory`` routes metering's control sessions to the test session,
    so admission sees the tenant the test wrote.
    """
    from backend.core.db import session as db_session_module

    monkeypatch.setattr(db_session_module, "_control_session_factory", session_factory)
    recorded = _Storage()
    # Metered as in production: a deleted tenant's listing must not be refused.
    metered = MeteredStorageBackend(recorded)
    monkeypatch.setattr(organization_purge, "get_object_storage", lambda: metered)
    return recorded


def _sign_up(client: TestClient, mailbox: dict, **fields: object) -> Tenant:
    body = {
        "email": EMAIL,
        "display_name": "Alex Morgan",
        "terms_version": CURRENT_TERMS_VERSION,
        "intended_workflow": IDEA,
        **fields,
    }
    response = client.post("/api/self-serve/signup", json=body)
    assert response.status_code == 202, response.text
    token = mailbox["verification"][-1]["token"]
    verified = client.post(
        "/api/self-serve/verify",
        params={"token": token},
        data={"password": PASSWORD},
        follow_redirects=False,
    )
    assert verified.status_code == 303, verified.text
    return _organization_of(client)


def _organization_of(client: TestClient) -> Tenant:
    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    return Tenant(id=uuid.UUID(me.json()["tenant_id"]))


def _member(db_session: Session, tenant_id: uuid.UUID, email: str, *, admin: bool) -> User:
    user = _create_user(db_session, email=email, is_admin=admin)
    user.tenant_id = tenant_id
    db_session.add(user)
    db_session.commit()
    return user


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token_for(user)}"}


def _other_organization(db_session: Session) -> tuple[Tenant, User]:
    suffix = uuid.uuid4().hex[:6]
    tenant = Tenant(name=f"Neighbor {suffix}", slug=f"neighbor-{suffix}", plan="free")
    db_session.add(tenant)
    db_session.commit()
    return tenant, _member(db_session, tenant.id, f"neighbor-{suffix}@example.com", admin=True)


def _add_data_table(db_session: Session, tenant_id: uuid.UUID) -> str:
    project = db_session.exec(select(Project).where(Project.tenant_id == tenant_id)).first()
    assert project is not None
    name = f"data_{uuid.uuid4().hex[:8]}_orders"
    create_asset_table(db_session, name, [("amount", "numeric")])
    db_session.add(
        DataTable(
            tenant_id=tenant_id,
            project_id=project.id,
            display_name="Orders",
            pg_table_name=name,
            storage_format="native",
        )
    )
    db_session.commit()
    return name


def _guest(session: Session, tenant_id: uuid.UUID, admin_id: uuid.UUID) -> uuid.UUID:
    """A guest invited by the organization's administrator, through the reviewed service."""
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.guests.admin import invite_guest

    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(admin_id))):
        guest = invite_guest(
            session,
            email="guest@partner.example",
            display_name="Partner",
            is_minor=False,
            created_by=admin_id,
        )
        session.commit()
    return guest.id


def _table_exists(db_session: Session, name: str) -> bool:
    return (
        db_session.execute(text("SELECT to_regclass(:n)"), {"n": f"public.{name}"}).scalar()
        is not None
    )


def test_an_administrator_deletes_the_organization_and_signing_up_again_lands_on_free(
    client: TestClient, db_session: Session, mailbox: dict, storage: _Storage
) -> None:
    tenant_id = _sign_up(client, mailbox).id
    admin = db_session.exec(select(User).where(User.email == EMAIL)).one()
    member = _member(db_session, tenant_id, "sam@northstar.example", admin=False)
    neighbor, neighbor_admin = _other_organization(db_session)
    asset_table = _add_data_table(db_session, tenant_id)
    guest_id = _guest(db_session, tenant_id, admin.id)
    shared_in = TenantShareAgreement(
        tenant_owner_id=neighbor.id,
        tenant_recipient_id=tenant_id,
        asset_kind="table",
        asset_id=uuid.uuid4(),
        granted_by_user_id=neighbor_admin.id,
    )
    db_session.add(shared_in)
    db_session.add(
        ApiKey(
            tenant_id=tenant_id,
            user_id=admin.id,
            name="ci",
            key_hash=uuid.uuid4().hex * 2,
            key_prefix="lodge_ab",
            created_by=admin.id,
        )
    )
    db_session.commit()
    tenant = db_session.get(Tenant, tenant_id)
    assert tenant is not None and tenant.on_growth_trial
    name = tenant.display_name

    check = client.get(PATH)
    assert check.status_code == 200, check.text
    assert check.json() == {"name": name, "refusal": None, "member_count": 2}

    wrong = client.post(PATH, json={"confirmation": name.upper()})
    assert wrong.status_code == 400
    assert wrong.json()["detail"] == WRONG_NAME
    db_session.expire_all()
    assert db_session.get(Tenant, tenant_id).status == "active"

    deleted = client.post(PATH, json={"confirmation": name})
    assert deleted.status_code == 204, deleted.text
    cleared = deleted.headers.get_list("set-cookie")
    assert any(c.startswith("access_token=") and "Max-Age=0" in c for c in cleared)

    # Access ends at once: the member's own token no longer signs in.
    assert client.get("/api/auth/me", headers=_bearer(member)).status_code == 401
    db_session.expire_all()
    tenant = db_session.get(Tenant, tenant_id)
    assert tenant is not None
    assert tenant.status == "deleted" and tenant.purge_requested_at is not None
    assert db_session.exec(select(ApiKey).where(ApiKey.tenant_id == tenant_id)).one().revoked_at
    trial = db_session.exec(select(GrowthTrial).where(GrowthTrial.tenant_id == tenant_id)).one()
    assert trial.outcome == "organization_deleted"
    audit = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == ORGANIZATION_DELETED, AuditLog.target_id == str(tenant_id)
        )
    ).one()
    assert audit.actor_user_id == admin.id
    assert audit.details["revoked"]["members"] == 2
    assert audit.details["final_usage"] == {"status": "not_billed", "reason": "no_stripe_customer"}
    # Guests and the share another organization made into this one end too.
    assert audit.details["revoked"]["guests"] == 1
    assert audit.details["revoked"]["share_agreements"] == 1
    assert db_session.get(Guest, guest_id).status == "suspended"
    assert db_session.get(TenantShareAgreement, shared_in.id).revoked_at is not None

    member_id, neighbor_id, neighbor_admin_id = member.id, neighbor.id, neighbor_admin.id
    audit_id, trial_id = audit.id, trial.id
    assert organization_purge.purge_requested_organizations(db_session) == 1

    db_session.expire_all()
    assert db_session.get(Tenant, tenant_id) is None
    assert db_session.exec(select(User).where(User.tenant_id == tenant_id)).all() == []
    assert db_session.get(User, member_id) is None
    assert db_session.get(Guest, guest_id) is None
    assert storage.keys == []
    assert not _table_exists(db_session, asset_table)
    # Another organization and its people are untouched.
    assert db_session.get(Tenant, neighbor_id) is not None
    assert db_session.get(User, neighbor_admin_id) is not None
    # The audit record and the Growth trial record outlive the organization.
    assert db_session.get(AuditLog, audit_id) is not None
    kept = db_session.get(GrowthTrial, trial_id)
    assert kept is not None and kept.tenant_id is None and kept.email == EMAIL

    client.cookies.clear()
    again = _sign_up(client, mailbox, plan="growth", interval="month")
    db_session.expire_all()
    new_tenant = db_session.get(Tenant, again.id)
    assert new_tenant is not None and new_tenant.id != tenant_id
    assert (new_tenant.plan, new_tenant.billing_state) == ("free", "active")
    assert not new_tenant.on_growth_trial
    row = db_session.exec(select(SelfServeSignup).where(SelfServeSignup.email == EMAIL)).one()
    assert (row.status, row.tenant_id) == ("provisioned", new_tenant.id)


def test_deleting_a_paid_organization_cancels_its_stripe_subscription_at_once(
    client: TestClient,
    db_session: Session,
    mailbox: dict,
    storage: _Storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stripe = install_fake_stripe_checkout(monkeypatch)
    tenant_id = _sign_up(client, mailbox, plan="starter", interval="month").id
    tenant = db_session.get(Tenant, tenant_id)
    assert tenant is not None and tenant.stripe_customer_id is not None
    [checkout] = stripe.checkout_sessions_by_id.values()
    subscription_id = stripe.add_subscription(
        tenant.stripe_customer_id, PRICES[("starter", "month")], status="active"
    )
    tenant.plan = "starter"
    tenant.settings_json = STARTER_PRESET.tenant_settings()
    tenant.stripe_subscription_id = subscription_id
    db_session.add(tenant)
    db_session.commit()

    deleted = client.post(PATH, json={"confirmation": tenant.display_name})

    assert deleted.status_code == 204, deleted.text
    assert stripe.canceled_subscriptions == [subscription_id]
    assert checkout["status"] == "expired"
    audit = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == ORGANIZATION_DELETED, AuditLog.target_id == str(tenant_id)
        )
    ).one()
    assert audit.details["billing"] == {
        "biller": "stripe",
        "canceled_subscriptions": [subscription_id],
    }
    # The month so far is rated and frozen at deletion; within the allowance
    # nothing is charged.
    assert audit.details["final_usage"]["status"] == "nothing_due"
    assert audit.details["final_usage"]["amount_microusd"] == 0


def test_a_stripe_failure_deletes_nothing(
    client: TestClient,
    db_session: Session,
    mailbox: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import stripe as stripe_sdk

    stripe = install_fake_stripe_checkout(monkeypatch)
    tenant_id = _sign_up(client, mailbox, plan="starter", interval="month").id
    tenant = db_session.get(Tenant, tenant_id)
    assert tenant is not None

    class _Unreachable:
        def __getattr__(self, _name: str):
            def _down(*_args, **_kwargs):
                raise stripe_sdk.APIConnectionError("Stripe is unreachable")

            return _down

    monkeypatch.setattr(type(stripe), "subscriptions", property(lambda _self: _Unreachable()))

    deleted = client.post(PATH, json={"confirmation": tenant.display_name})

    assert deleted.status_code == 502, deleted.text
    db_session.expire_all()
    tenant = db_session.get(Tenant, tenant_id)
    assert tenant is not None and tenant.status == "active" and tenant.purge_requested_at is None
    assert db_session.exec(select(User).where(User.email == EMAIL)).one().is_active


def test_a_member_who_is_not_an_administrator_cannot_delete(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    tenant_id = _sign_up(client, mailbox).id
    member = _member(db_session, tenant_id, "sam@northstar.example", admin=False)
    tenant = db_session.get(Tenant, tenant_id)
    assert tenant is not None
    client.cookies.clear()

    assert client.get(PATH, headers=_bearer(member)).status_code == 403
    refused = client.post(PATH, json={"confirmation": tenant.display_name}, headers=_bearer(member))

    assert refused.status_code == 403
    db_session.expire_all()
    assert db_session.get(Tenant, tenant_id).status == "active"


def test_a_deployment_administrator_cannot_delete_an_organization_through_this_route(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    tenant_id = _sign_up(client, mailbox).id
    tenant = db_session.get(Tenant, tenant_id)
    assert tenant is not None
    operator = _create_user(db_session, email="operator@lodge.example", is_admin=True)
    client.cookies.clear()
    headers = {**_bearer(operator), "X-Tenant-Id": str(tenant_id)}

    refused = client.post(PATH, json={"confirmation": tenant.display_name}, headers=headers)

    assert refused.status_code == 403
    db_session.expire_all()
    assert db_session.get(Tenant, tenant_id).status == "active"


@pytest.mark.parametrize("plan", ["enterprise", "free"])
def test_an_organization_not_created_by_self_serve_signup_is_refused(
    client: TestClient, db_session: Session, plan: str
) -> None:
    suffix = uuid.uuid4().hex[:6]
    tenant = Tenant(name=f"Contract {suffix}", slug=f"contract-{suffix}", plan=plan)
    db_session.add(tenant)
    db_session.commit()
    admin = _member(db_session, tenant.id, f"admin-{suffix}@contract.example", admin=True)

    check = client.get(PATH, headers=_bearer(admin))
    refused = client.post(PATH, json={"confirmation": tenant.name}, headers=_bearer(admin))

    assert check.status_code == 200
    assert check.json()["refusal"] == CONTRACT_ORGANIZATION
    assert refused.status_code == 409
    assert refused.json()["detail"] == CONTRACT_ORGANIZATION
    db_session.expire_all()
    assert db_session.get(Tenant, tenant.id).status == "active"


def _marketplace_organization(db_session: Session, monkeypatch: pytest.MonkeyPatch):
    from backend.core.auth.microsoft.entra_tokens import MicrosoftIdentity
    from backend.modules.billing.marketplace.subscriptions import configure_organization
    from backend.tests.support.fake_microsoft_marketplace import (
        BUYER_TENANT,
        install_fake_marketplace,
    )

    fake = install_fake_marketplace(monkeypatch)
    purchase, _token = fake.add_subscription()
    identity = MicrosoftIdentity(
        tenant_id=BUYER_TENANT,
        object_id="buyer-1",
        display_name="Dana Ruiz",
        email="dana@plant.example",
        verified_email="dana@plant.example",
    )
    configured = configure_organization(db_session, purchase, identity)
    db_session.commit()
    tenant = db_session.get(Tenant, configured.row.tenant_id)
    actor = AuthUser(
        user_id=str(configured.user.id),
        email=configured.user.email,
        display_name="Dana Ruiz",
        is_admin=True,
        tenant_id=tenant.id,
    )
    return fake, purchase, tenant, actor


def test_a_microsoft_billed_organization_must_cancel_in_azure_first(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, storage: _Storage
) -> None:
    from backend.modules.billing.closure import MARKETPLACE_STILL_BILLING
    from backend.modules.billing.stripe_api import BillingError

    fake, purchase, tenant, actor = _marketplace_organization(db_session, monkeypatch)
    name = tenant.display_name

    with pytest.raises(BillingError) as refused:
        request_deletion(db_session, tenant.id, actor=actor, confirmation=name)
    assert str(refused.value) == MARKETPLACE_STILL_BILLING
    db_session.rollback()

    fake.set(purchase.id, status="Unsubscribed")
    request_deletion(db_session, tenant.id, actor=actor, confirmation=name)
    db_session.commit()
    assert organization_purge.purge_requested_organizations(db_session) == 1
    db_session.expire_all()
    assert db_session.get(Tenant, tenant.id) is None


def test_an_operator_soft_deleted_organization_is_left_for_the_operator(
    db_session: Session, storage: _Storage
) -> None:
    suffix = uuid.uuid4().hex[:6]
    tenant = Tenant(
        name=f"Held {suffix}",
        slug=f"held-{suffix}",
        status="deleted",
        deleted_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    db_session.add(tenant)
    db_session.commit()

    assert organization_purge.purge_requested_organizations(db_session) == 0
    assert db_session.get(Tenant, tenant.id) is not None
    assert storage.keys == ["documents/a.pdf", "tables/b.parquet"]


def _requested_purge(db_session: Session, *, claimed_at: datetime | None) -> uuid.UUID:
    suffix = uuid.uuid4().hex[:6]
    now = datetime.now(timezone.utc)
    tenant = Tenant(
        name=f"Leaving {suffix}",
        slug=f"leaving-{suffix}",
        status="deleted",
        deleted_at=now,
        purge_requested_at=now,
        purge_claimed_at=claimed_at,
    )
    db_session.add(tenant)
    db_session.commit()
    return tenant.id


def test_a_purge_another_run_holds_is_left_to_that_run(
    db_session: Session, storage: _Storage
) -> None:
    tenant_id = _requested_purge(db_session, claimed_at=datetime.now(timezone.utc))

    assert organization_purge.purge_requested_organizations(db_session) == 0
    with pytest.raises(organization_purge.PurgeInProgressError):
        organization_purge.purge_organization(db_session, tenant_id)

    db_session.expire_all()
    assert db_session.get(Tenant, tenant_id) is not None
    assert storage.keys == ["documents/a.pdf", "tables/b.parquet"]


def test_a_purge_that_died_is_taken_over_after_its_lease_and_finishes(
    db_session: Session, storage: _Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = _requested_purge(db_session, claimed_at=None)
    # The first run removes the files, then dies before the rows go.
    real_purge_tenant = organization_purge.purge_tenant
    attempts: list[uuid.UUID] = []

    def dies_once(session: Session, purged: uuid.UUID, **kwargs: object):
        attempts.append(purged)
        if len(attempts) == 1:
            raise RuntimeError("worker died")
        return real_purge_tenant(session, purged, **kwargs)

    monkeypatch.setattr(organization_purge, "purge_tenant", dies_once)
    assert organization_purge.purge_requested_organizations(db_session) == 0
    db_session.expire_all()
    tenant = db_session.get(Tenant, tenant_id)
    assert tenant is not None and storage.keys == []
    # A failure releases the claim; a run killed outright leaves it to expire.
    assert tenant.purge_claimed_at is None
    tenant.purge_claimed_at = datetime.now(timezone.utc) - organization_purge.PURGE_LEASE * 2
    db_session.add(tenant)
    db_session.commit()

    assert organization_purge.purge_requested_organizations(db_session) == 1

    db_session.expire_all()
    assert db_session.get(Tenant, tenant_id) is None
    assert attempts == [tenant_id, tenant_id]


def test_metering_admits_only_the_purged_tenant_while_its_data_is_removed(
    db_session: Session,
) -> None:
    from backend.modules.metering.admission import AdmissionRefused
    from backend.modules.metering.resources import resource_policy, tenant_cleanup

    deleted, other = (
        Tenant(
            name=f"Gone {suffix}",
            slug=f"gone-{suffix}",
            status="deleted",
            deleted_at=datetime.now(timezone.utc),
        )
        for suffix in (uuid.uuid4().hex[:6], uuid.uuid4().hex[:6])
    )
    db_session.add_all([deleted, other])
    db_session.commit()

    with pytest.raises(AdmissionRefused):
        resource_policy(db_session, deleted.id)
    with tenant_cleanup(deleted.id):
        resource_policy(db_session, deleted.id)
        # Another inactive tenant is still refused inside the same purge.
        with pytest.raises(AdmissionRefused):
            resource_policy(db_session, other.id)
    with pytest.raises(AdmissionRefused):
        resource_policy(db_session, deleted.id)
