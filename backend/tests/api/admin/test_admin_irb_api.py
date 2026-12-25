"""Integration tests for the admin IRB metadata endpoints.

Pin three contracts:

* Admin gate — non-admins get 403 ``Admin privileges required``
  (matching the rest of the admin compliance surface).
* Round-trip — PUT then GET returns the same shape; absent fields
  stay absent rather than persisting as explicit nulls (mirrors the
  ``IrbMetadata.model_dump(exclude_none=True)`` contract in the
  service).
* Audit emission — every write or clear emits a hash-chained event
  (``irb.protocol_set`` / ``irb.protocol_cleared``).
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    """Same hazard as test_documents_access.py — without resetting
    the cached real-Redis client per test, the second API call in a
    class trips ``Event loop is closed`` once the first test's anyio
    portal tears down."""
    return async_redis


def _auth_headers(user: User) -> dict[str, str]:
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(user)
    return {"Authorization": f"Bearer {pair.access_token}"}


def _make_user(db_session: Session, *, email: str, is_admin: bool = False) -> User:
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_active=True,
        is_admin=is_admin,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestAdminGate:
    def test_non_admin_get_403(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        non_admin = _make_user(db_session, email="non-admin-irb-get@team.local")
        res = client.get(
            f"/api/admin/projects/{project.id}/irb",
            headers=_auth_headers(non_admin),
        )
        assert res.status_code == 403

    def test_non_admin_put_403(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        non_admin = _make_user(db_session, email="non-admin-irb-put@team.local")
        res = client.put(
            f"/api/admin/projects/{project.id}/irb",
            headers=_auth_headers(non_admin),
            json={"protocol_number": "IRB-2026-001"},
        )
        assert res.status_code == 403


class TestRoundTrip:
    def test_get_unset_returns_null(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/admin/projects/{project.id}/irb")
        assert res.status_code == 200
        assert res.json() is None

    def test_put_then_get(self, admin_client: TestClient, project: Project) -> None:
        body = {
            "protocol_number": "IRB-2026-PIN",
            "review_type": "Expedited",
            "institution": "Univ of Example IRB-A",
            "principal_investigator": "Dr. Pin",
            "approval_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "consent_basis": "InformedConsent",
            "notes": "Pinned by integration test",
        }
        put_res = admin_client.put(f"/api/admin/projects/{project.id}/irb", json=body)
        assert put_res.status_code == 200, put_res.text
        # Server echoes the validated shape — string dates round-
        # trip through Pydantic, so the GET should equal what we
        # sent (ignoring the field order the server uses).
        get_res = admin_client.get(f"/api/admin/projects/{project.id}/irb")
        assert get_res.status_code == 200
        got = get_res.json()
        for key, expected in body.items():
            assert got[key] == expected, key

    def test_partial_put_clears_omitted(self, admin_client: TestClient, project: Project) -> None:
        # Initial: full row
        admin_client.put(
            f"/api/admin/projects/{project.id}/irb",
            json={
                "protocol_number": "IRB-FULL",
                "approval_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "notes": "to be cleared",
            },
        )
        # Replace with a smaller body — omitted fields should be
        # absent from storage. The model_dump(exclude_none=True)
        # contract is what makes this distinguishable from "stored
        # as null".
        admin_client.put(
            f"/api/admin/projects/{project.id}/irb",
            json={"protocol_number": "IRB-TRIMMED"},
        )
        got = admin_client.get(f"/api/admin/projects/{project.id}/irb").json()
        assert got["protocol_number"] == "IRB-TRIMMED"
        # All other fields come back as null because Pydantic
        # defaults them when not stored. The point of the test
        # is to confirm the SECOND PUT replaced the row rather
        # than merging with the first.
        assert got["notes"] is None
        assert got["approval_date"] is None

    def test_delete_resets(self, admin_client: TestClient, project: Project) -> None:
        admin_client.put(
            f"/api/admin/projects/{project.id}/irb",
            json={"protocol_number": "IRB-TO-DELETE"},
        )
        del_res = admin_client.delete(f"/api/admin/projects/{project.id}/irb")
        assert del_res.status_code == 204
        got = admin_client.get(f"/api/admin/projects/{project.id}/irb")
        assert got.json() is None

    def test_get_nonexistent_project_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/admin/projects/{uuid.uuid4()}/irb")
        assert res.status_code == 404


class TestAuditEmission:
    def test_set_emits_event(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        admin_client.put(
            f"/api/admin/projects/{project.id}/irb",
            json={
                "protocol_number": "IRB-AUDIT-1",
                "approval_date": "2026-01-01",
                "expiration_date": "2027-01-01",
            },
        )
        # Re-query because admin_client commits its own session.
        db_session.expire_all()
        events = list(
            db_session.scalars(
                select(AuditLog)
                .where(AuditLog.event_type == "irb.protocol_set")
                .where(AuditLog.target_id == str(project.id))
            )
        )
        assert len(events) >= 1
        latest = events[-1]
        assert latest.details["protocol_number"] == "IRB-AUDIT-1"
        assert latest.details["approval_date"] == "2026-01-01"

    def test_clear_with_no_prior_does_not_emit(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # DELETE on a project with no IRB metadata should be
        # idempotent (204) but MUST NOT emit a spurious
        # ``irb.protocol_cleared`` event — otherwise the compliance
        # audit log sees fake "cleared" entries with all-null priors,
        # and an auditor reading the chain forward can't tell which
        # clears were real operator actions.
        before = db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == "irb.protocol_cleared")
        ).all()
        before_count = len(list(before))
        res = admin_client.delete(f"/api/admin/projects/{project.id}/irb")
        assert res.status_code == 204
        db_session.expire_all()
        after = db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == "irb.protocol_cleared")
        ).all()
        assert len(list(after)) == before_count

    def test_clear_emits_event_with_prior_state(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        admin_client.put(
            f"/api/admin/projects/{project.id}/irb",
            json={
                "protocol_number": "IRB-AUDIT-2",
                "expiration_date": "2027-06-15",
            },
        )
        admin_client.delete(f"/api/admin/projects/{project.id}/irb")
        db_session.expire_all()
        cleared = list(
            db_session.scalars(
                select(AuditLog)
                .where(AuditLog.event_type == "irb.protocol_cleared")
                .where(AuditLog.target_id == str(project.id))
            )
        )
        assert len(cleared) >= 1
        latest = cleared[-1]
        # The cleared event must carry enough context to reconstruct
        # what was lost — auditors reading the chain forward should
        # see "removed protocol IRB-AUDIT-2 expiring 2027-06-15".
        assert latest.details["prior_protocol_number"] == "IRB-AUDIT-2"
        assert latest.details["prior_expiration_date"] == "2027-06-15"


class TestProtocolActivePinning:
    """Pin: PUT-ing an expired metadata succeeds (the gate is
    enforced at read-time, not at write-time). Operators frequently
    paste the just-renewed protocol with last year's expiration date
    pending the renewal letter — the API doesn't second-guess them.
    """

    def test_expired_metadata_accepted(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        body = {
            "protocol_number": "IRB-EXPIRED",
            "approval_date": "2024-01-01",
            "expiration_date": "2024-12-31",
        }
        res = admin_client.put(f"/api/admin/projects/{project.id}/irb", json=body)
        assert res.status_code == 200, res.text


class TestAddedDate:
    """Anchor: ``date`` types serialize as ISO strings on both sides
    of the wire. A regression to e.g. ``datetime`` would change the
    stored shape and break every reader."""

    def test_date_round_trip(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        approval = date(2026, 3, 15)
        admin_client.put(
            f"/api/admin/projects/{project.id}/irb",
            json={
                "protocol_number": "IRB-DATE-RT",
                "approval_date": approval.isoformat(),
                "expiration_date": "2027-03-14",
            },
        )
        got = admin_client.get(f"/api/admin/projects/{project.id}/irb").json()
        assert got["approval_date"] == "2026-03-15"
