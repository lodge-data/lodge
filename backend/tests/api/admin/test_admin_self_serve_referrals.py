"""System admins count self-serve signups by the app whose badge referred them."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace


def _signup(session: Session, **attribution: object) -> None:
    now = datetime.now(timezone.utc)
    address = f"{secrets.token_hex(4)}@northstar.example"
    session.add(
        SelfServeSignup(
            email=address,
            email_domain="northstar.example",
            display_name="Alex Morgan",
            company="Northstar",
            role="Operations lead",
            team_size="11-50",
            country_code="US",
            intended_workflow="Monitor supplier delays and produce a daily exception briefing.",
            terms_version="2026-12-12",
            terms_accepted_at=now,
            token_hash=secrets.token_hex(32),
            expires_at=now,
            **attribution,
        )
    )
    session.commit()


def test_admin_counts_signups_per_referring_org_and_app(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = AppWorkspace(tenant_id=project.tenant_id, project_id=project.id, name="Roster")
    db_session.add(app)
    db_session.commit()
    referred = {
        "referral_code": "lr_0123456789abcdef",
        "referral_status": "resolved",
        "referral_tenant_id": project.tenant_id,
        "referral_app_workspace_id": app.id,
    }
    _signup(db_session, **referred, status="provisioned")
    _signup(db_session, **referred)
    _signup(db_session, referral_code="lr_ffffffffffffffff", referral_status="unresolved")
    _signup(db_session)

    response = admin_client.get("/api/admin/self-serve-signups/referrals")

    assert response.status_code == 200, response.text
    resolved, unresolved = response.json()
    assert resolved["referral_status"] == "resolved"
    assert resolved["referral_app_workspace_id"] == str(app.id)
    assert resolved["referral_tenant_id"] == str(project.tenant_id)
    assert resolved["app_name"] == "Roster"
    assert (resolved["signups"], resolved["provisioned"]) == (2, 1)
    assert unresolved["referral_status"] == "unresolved"
    assert unresolved["referral_app_workspace_id"] is None
    assert (unresolved["signups"], unresolved["provisioned"]) == (1, 0)


def test_signup_list_shows_each_signups_attribution(
    admin_client: TestClient, db_session: Session
) -> None:
    app_id = uuid.uuid4()
    _signup(
        db_session,
        status="verified",
        referral_code="lr_0123456789abcdef",
        referral_status="unresolved",
        utm_source="built_with_lodge",
        utm_medium="app_badge",
        utm_campaign=str(app_id),
    )

    (row,) = admin_client.get("/api/admin/self-serve-signups").json()

    assert row["referral_status"] == "unresolved"
    assert (row["utm_source"], row["utm_medium"], row["utm_campaign"]) == (
        "built_with_lodge",
        "app_badge",
        str(app_id),
    )


def test_only_system_admins_read_referral_counts(client: TestClient) -> None:
    assert client.get("/api/admin/self-serve-signups/referrals").status_code in {401, 403}
