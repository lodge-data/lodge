"""System-admin acceptance boundary for verified Lodge Free requests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.self_serve_signups import SelfServeSignup


def _signup(signup_id: uuid.UUID) -> SimpleNamespace:
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=signup_id,
        email="alex@northstar.example",
        display_name="Alex Morgan",
        company="Northstar Manufacturing",
        role="Operations lead",
        team_size="11-50",
        country_code="US",
        intended_workflow="Monitor supplier delays and produce a daily exception briefing.",
        referral_source="Search",
        starting_use_case=None,
        terms_version="2026-08-24",
        terms_accepted_at=now,
        verified_at=now,
        accepted_at=now,
        accepted_by_user_id=uuid.uuid4(),
        accepted_by_email="admin@test.local",
        status="provisioned",
        tenant_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        created_at=now,
        updated_at=now,
    )


def test_system_admin_acceptance_is_the_only_provisioning_api(
    admin_client: TestClient,
    admin_user,
    monkeypatch,
) -> None:
    signup_id = uuid.uuid4()
    signup = _signup(signup_id)
    calls: list[dict] = []

    def _accept(*_args, **kwargs):
        calls.append(kwargs)
        return (
            signup,
            SimpleNamespace(
                id=signup.user_id,
                tenant_id=signup.tenant_id,
                email=signup.email,
                display_name=signup.display_name,
            ),
            "/set-password?token=setup-capability&next=%2Fprojects%2Fproject-id%2Fhome",
            SimpleNamespace(expires_at=datetime.now(timezone.utc)),
        )

    monkeypatch.setattr(
        "backend.api.admin.self_serve_signups.accept_and_provision",
        _accept,
    )
    monkeypatch.setattr(
        "backend.api.admin.self_serve_signups.deliver_setup_link_email",
        lambda *_args, **_kwargs: _async_result((True, None)),
    )
    monkeypatch.setattr(
        "backend.api.admin.self_serve_signups.record_event",
        lambda **_kwargs: None,
    )

    response = admin_client.post(f"/api/admin/self-serve-signups/{signup_id}/accept")

    assert response.status_code == 200
    assert response.json()["signup"]["status"] == "provisioned"
    assert response.json()["setup_path"] is None
    assert response.json()["setup_email_sent"] is True
    assert calls == [
        {
            "signup_id": signup_id,
            "accepted_by_user_id": admin_user.id,
            "accepted_by_email": admin_user.email,
        }
    ]


def test_tenant_user_cannot_accept_free_signup(
    user_client: TestClient,
) -> None:
    response = user_client.post(f"/api/admin/self-serve-signups/{uuid.uuid4()}/accept")

    assert response.status_code == 403


def test_tenant_admin_cannot_list_or_accept_free_signups(
    client: TestClient,
    admin_user,
    db_session: Session,
    provisioned_tenant,
) -> None:
    from backend.core.auth.tokens import issue_token_pair

    admin_user.tenant_id = provisioned_tenant.id
    db_session.add(admin_user)
    db_session.commit()
    token = issue_token_pair(admin_user).access_token
    client.headers.update({"Authorization": f"Bearer {token}"})

    list_response = client.get("/api/admin/self-serve-signups")
    accept_response = client.post(f"/api/admin/self-serve-signups/{uuid.uuid4()}/accept")

    assert list_response.status_code == 403
    assert accept_response.status_code == 403
    assert list_response.json()["detail"] == "System admin privileges required"
    assert accept_response.json()["detail"] == "System admin privileges required"


async def _async_result(value):
    return value


def test_system_admin_list_defaults_to_verified_requests(
    admin_client: TestClient,
    db_session: Session,
) -> None:
    now = datetime.now(timezone.utc)
    for index, signup_status in enumerate(("pending", "verified")):
        db_session.add(
            SelfServeSignup(
                email=f"applicant-{index}@example.org",
                email_domain="example.org",
                display_name=f"Applicant {index}",
                company="Example",
                role="Operator",
                team_size="2-10",
                country_code="US",
                intended_workflow="Review operational exceptions before daily dispatch.",
                terms_version="2026-08-24",
                terms_accepted_at=now,
                token_hash=f"{index:064d}",
                expires_at=now,
                verified_at=now if signup_status == "verified" else None,
                status=signup_status,
            )
        )
    db_session.commit()

    response = admin_client.get("/api/admin/self-serve-signups")

    assert response.status_code == 200
    assert [row["email"] for row in response.json()] == ["applicant-1@example.org"]


def test_system_admin_lists_several_statuses_at_once(
    admin_client: TestClient,
    db_session: Session,
) -> None:
    now = datetime.now(timezone.utc)
    for index, signup_status in enumerate(("pending", "verified", "accepted", "provisioned")):
        db_session.add(
            SelfServeSignup(
                email=f"queue-{index}@example.org",
                email_domain="example.org",
                display_name=f"Applicant {index}",
                company="Example",
                role="Operator",
                team_size="2-10",
                country_code="US",
                intended_workflow="Review operational exceptions before daily dispatch.",
                terms_version="2026-12-12",
                terms_accepted_at=now,
                token_hash=f"{index + 10:064d}",
                expires_at=now,
                verified_at=None if signup_status == "pending" else now,
                status=signup_status,
            )
        )
    db_session.commit()

    response = admin_client.get("/api/admin/self-serve-signups?status=pending&status=verified")

    assert response.status_code == 200
    assert sorted(row["email"] for row in response.json()) == [
        "queue-0@example.org",
        "queue-1@example.org",
    ]


def test_the_retired_card_step_status_is_refused(admin_client: TestClient) -> None:
    response = admin_client.get("/api/admin/self-serve-signups?status=card_pending")

    assert response.status_code == 422
