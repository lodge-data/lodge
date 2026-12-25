"""``/api/auth/analytics`` tells the web app whether to load analytics and session replay.

``/api/auth/me`` is part of the public API contract and stays exactly the caller.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.api


def _tenant_user(db_session: Session, admin_user: User) -> None:
    admin_user.tenant_id = DEFAULT_TEST_TENANT_ID
    db_session.add(admin_user)
    db_session.commit()


def _set_replay_flag(db_session: Session, value: bool) -> None:
    tenant = db_session.get(Tenant, DEFAULT_TEST_TENANT_ID)
    assert tenant is not None
    tenant.settings_json = {
        **(tenant.settings_json or {}),
        "feature_flags": {"session_replay": value},
    }
    db_session.add(tenant)
    db_session.commit()


def _add_self_serve_signup(db_session: Session) -> None:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    db_session.add(
        SelfServeSignup(
            email="owner@selfserve.example",
            email_domain="selfserve.example",
            display_name="Owner",
            company="Self Serve",
            role="Owner",
            team_size="1",
            country_code="US",
            intended_workflow="Evaluate a governed workflow from public data.",
            terms_version="2026-08-24",
            terms_accepted_at=now,
            token_hash="0" * 64,
            expires_at=now,
            status="provisioned",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
    )
    db_session.commit()


def test_managed_tenant_gets_analytics_without_replay(
    admin_client: TestClient, admin_user: User, db_session: Session
) -> None:
    _tenant_user(db_session, admin_user)

    analytics = admin_client.get("/api/auth/analytics").json()

    assert analytics == {
        "enabled": True,
        "session_replay": False,
        "plan": "enterprise",
        "billing_state": "active",
        "self_serve": False,
    }


def test_starter_or_growth_tenant_is_self_serve_with_replay(
    admin_client: TestClient, admin_user: User, db_session: Session
) -> None:
    _tenant_user(db_session, admin_user)
    tenant = db_session.get(Tenant, DEFAULT_TEST_TENANT_ID)
    assert tenant is not None
    tenant.plan = "starter"
    tenant.billing_state = "trialing"
    db_session.add(tenant)
    db_session.commit()

    analytics = admin_client.get("/api/auth/analytics").json()

    assert analytics["self_serve"] is True
    assert analytics["session_replay"] is True
    assert (analytics["plan"], analytics["billing_state"]) == ("starter", "trialing")


def test_self_serve_tenant_gets_replay_until_an_operator_turns_it_off(
    admin_client: TestClient, admin_user: User, db_session: Session
) -> None:
    _tenant_user(db_session, admin_user)
    _add_self_serve_signup(db_session)

    assert admin_client.get("/api/auth/analytics").json()["session_replay"] is True
    _set_replay_flag(db_session, False)
    assert admin_client.get("/api/auth/analytics").json()["session_replay"] is False


def test_managed_tenant_replay_follows_its_feature_flag(
    admin_client: TestClient, admin_user: User, db_session: Session
) -> None:
    _tenant_user(db_session, admin_user)
    _set_replay_flag(db_session, True)

    assert admin_client.get("/api/auth/analytics").json()["session_replay"] is True


def test_deployment_switch_turns_the_browser_off(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "posthog_enabled", False)

    assert admin_client.get("/api/auth/analytics").json()["enabled"] is False


def test_me_keeps_the_public_contract(admin_client: TestClient) -> None:
    assert "analytics" not in admin_client.get("/api/auth/me").json()
