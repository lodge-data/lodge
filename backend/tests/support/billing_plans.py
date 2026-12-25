"""Builders shared by the plan subscription tests: tenants, Stripe events and the route client."""

from __future__ import annotations

import uuid

from fastapi import FastAPI

from backend.api.auth.dependencies import get_current_user
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.policy import ResourcePolicy
from backend.modules.metering.presets import FREE_PRESET, PAID_PLAN_PRESETS
from backend.tests.support.fake_stripe import PRICES

HOUR_MS = 3_600_000
DAY = 86_400


def make_tenant(db_session, fake, **fields) -> Tenant:
    customer_id = fields.pop("stripe_customer_id", None) or fake.add_customer()
    suffix = uuid.uuid4().hex[:6]
    tenant = Tenant(
        name=f"Acme {suffix}",
        slug=f"acme-{suffix}",
        stripe_customer_id=customer_id,
        **fields,
    )
    db_session.add(tenant)
    db_session.flush()
    return tenant


def subscribed_tenant(
    db_session, fake, plan="starter", interval="month", status="active", **fields
):
    """A self-serve tenant whose subscription is already mirrored."""
    tenant = make_tenant(db_session, fake, plan=plan, billing_interval=interval, **fields)
    tenant.stripe_subscription_id = fake.add_subscription(
        tenant.stripe_customer_id, PRICES[(plan, interval)], status=status
    )
    tenant.settings_json = PAID_PLAN_PRESETS[plan].tenant_settings()
    tenant.billing_state = "trialing" if status == "trialing" else "active"
    db_session.add(tenant)
    db_session.flush()
    return tenant


def free_tenant(db_session, fake, **fields) -> Tenant:
    """A Free organization: no subscription, Free's allowances, a Stripe customer only if given."""
    fields.setdefault("stripe_customer_id", None)
    suffix = uuid.uuid4().hex[:6]
    tenant = Tenant(
        name=f"Free {suffix}",
        slug=f"free-{suffix}",
        plan="free",
        settings_json=FREE_PRESET.tenant_settings(),
        **fields,
    )
    db_session.add(tenant)
    db_session.flush()
    return tenant


def stripe_event(event_type: str, obj: dict) -> dict:
    return {
        "id": f"evt_{uuid.uuid4().hex}",
        "type": event_type,
        "data": {"object": obj},
    }


def resources_of(tenant: Tenant) -> ResourcePolicy:
    return ResourcePolicy.model_validate(tenant.settings_json["resources"])


def add_admin(db_session, tenant: Tenant) -> User:
    user = User(
        email=f"admin-{uuid.uuid4().hex[:6]}@example.com",
        display_name="Admin",
        is_admin=True,
        is_active=True,
        tenant_id=tenant.id,
    )
    db_session.add(user)
    db_session.flush()
    return user


def route_client(db_session, tenant: Tenant):
    from fastapi.testclient import TestClient

    from backend.api.billing import router
    from backend.core.db.session import set_session_factory

    class _Bound:
        def __enter__(self):
            return db_session

        def __exit__(self, *_):
            return None

    set_session_factory(lambda: _Bound())
    user = AuthUser(
        user_id=str(uuid.uuid4()),
        email="owner@example.com",
        display_name="Owner",
        tenant_id=tenant.id,
        is_admin=True,
        principal_kind="user",
    )
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)
