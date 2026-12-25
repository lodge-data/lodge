"""Integration tests for the access-request workflow."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.requests import AccessRequest
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.modules.permissions.role_lookup import (
    key_for_role_id,
    role_id_for_key,
    role_row_for_key,
)

pytestmark = pytest.mark.integration


def _make_user(db_session: Session, email: str) -> User:
    from backend.core.auth.local import hash_password

    u = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=False,
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


def _events(db_session: Session, verb: str) -> list[DomainEvent]:
    return list(db_session.scalars(select(DomainEvent).where(DomainEvent.verb == verb)))


class TestCreate:
    def test_creates_pending(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        res = user_client.post(
            f"/api/projects/{project.id}/access-requests",
            json={"requested_role": "viewer", "reason": "need read access"},
        )
        assert res.status_code == 201
        body = res.json()
        assert body["status"] == "pending"
        assert body["requested_role"] == "viewer"
        assert body["requested_by"] == str(normal_user.id)
        assert body["reason"] == "need read access"
        # DomainEvent fired.
        events = _events(db_session, "project.access_request.created")
        assert len(events) == 1

    def test_resubmit_returns_existing_pending(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        res_a = user_client.post(
            f"/api/projects/{project.id}/access-requests",
            json={"requested_role": "viewer"},
        )
        assert res_a.status_code == 201
        res_b = user_client.post(
            f"/api/projects/{project.id}/access-requests",
            json={"requested_role": "editor"},
        )
        # Resubmit returns the EXISTING row — 200, not 201 (no new
        # resource was created).
        assert res_b.status_code == 200
        assert res_a.json()["id"] == res_b.json()["id"]
        # Only one create event, not two.
        assert len(_events(db_session, "project.access_request.created")) == 1

    def test_already_have_access_is_400(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        # Requesting viewer while already editor → redundant.
        res = user_client.post(
            f"/api/projects/{project.id}/access-requests",
            json={"requested_role": "viewer"},
        )
        assert res.status_code == 400

    def test_unknown_role_is_400(
        self,
        user_client: TestClient,
        project: Project,
    ) -> None:
        res = user_client.post(
            f"/api/projects/{project.id}/access-requests",
            json={"requested_role": "overlord"},
        )
        assert res.status_code == 400

    def test_missing_project_is_404(
        self,
        user_client: TestClient,
    ) -> None:
        res = user_client.post(
            f"/api/projects/{uuid.uuid4()}/access-requests",
            json={"requested_role": "viewer"},
        )
        assert res.status_code == 404


def _seed_pending(
    db_session: Session, project: Project, requester: User, role: str = "viewer"
) -> AccessRequest:
    row = AccessRequest(
        project_id=project.id,
        requested_by=requester.id,
        role_id=role_id_for_key(db_session, key=role, tenant_id=None),
        status="pending",
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


class TestList:
    def test_admin_lists(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_pending(db_session, project, normal_user)
        res = admin_client.get(f"/api/projects/{project.id}/access-requests")
        assert res.status_code == 200
        body = res.json()
        assert len(body["requests"]) == 1
        assert set(body["statuses"]) == {"pending", "approved", "denied"}

    def test_non_admin_list_is_404(
        self,
        user_client: TestClient,
        project: Project,
    ) -> None:
        res = user_client.get(f"/api/projects/{project.id}/access-requests")
        assert res.status_code == 404

    def test_mine_returns_own_requests(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_pending(db_session, project, normal_user)
        res = user_client.get(f"/api/projects/{project.id}/access-requests/mine")
        assert res.status_code == 200
        assert len(res.json()["requests"]) == 1

    def test_status_filter(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_pending(db_session, project, normal_user)
        body = admin_client.get(
            f"/api/projects/{project.id}/access-requests?status_filter=pending"
        ).json()
        assert len(body["requests"]) == 1
        body = admin_client.get(
            f"/api/projects/{project.id}/access-requests?status_filter=approved"
        ).json()
        assert body["requests"] == []


class TestApprove:
    def test_approve_grants_membership(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        row = _seed_pending(db_session, project, normal_user, role="editor")
        res = admin_client.post(
            f"/api/projects/{project.id}/access-requests/{row.id}/approve",
            json={"note": "ok"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "approved"
        assert body["decision_note"] == "ok"
        assert body["decided_at"] is not None
        # Membership was created.
        rows = list(
            db_session.scalars(
                select(ProjectMember).where(
                    ProjectMember.project_id == project.id,
                    ProjectMember.user_id == normal_user.id,
                )
            )
        )
        assert len(rows) == 1
        assert key_for_role_id(db_session, rows[0].role_id) == "editor"
        # Events fired.
        assert _events(db_session, "project.access_request.approved")
        assert _events(db_session, "project.member.added")

    def test_approve_already_decided_is_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        row = _seed_pending(db_session, project, normal_user)
        assert (
            admin_client.post(
                f"/api/projects/{project.id}/access-requests/{row.id}/approve",
                json={},
            ).status_code
            == 200
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/access-requests/{row.id}/approve",
            json={},
        )
        assert res.status_code == 409

    def test_approve_when_role_mismatch_existing_is_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # User is already editor; a request for "viewer" would try to
        # add_member with a different role → MemberRoleMismatchError →
        # 409 response.
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        # Manually seed a pending request at a different role (the
        # public POST would 400 here because caller already has editor).
        row = AccessRequest(
            project_id=project.id,
            requested_by=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            status="pending",
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)
        res = admin_client.post(
            f"/api/projects/{project.id}/access-requests/{row.id}/approve",
            json={},
        )
        assert res.status_code == 409

    def test_non_admin_approve_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        req_row = AccessRequest(
            project_id=project.id,
            requested_by=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            status="pending",
        )
        db_session.add(req_row)
        db_session.commit()
        res = user_client.post(
            f"/api/projects/{project.id}/access-requests/{req_row.id}/approve",
            json={},
        )
        assert res.status_code == 404

    def test_approve_missing_is_404(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/access-requests/{uuid.uuid4()}/approve",
            json={},
        )
        assert res.status_code == 404


class TestDeny:
    def test_deny_stamps_status(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        row = _seed_pending(db_session, project, normal_user, role="editor")
        res = admin_client.post(
            f"/api/projects/{project.id}/access-requests/{row.id}/deny",
            json={"note": "not yet"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "denied"
        assert body["decision_note"] == "not yet"
        # No membership was created.
        assert (
            list(
                db_session.scalars(
                    select(ProjectMember).where(
                        ProjectMember.project_id == project.id,
                        ProjectMember.user_id == normal_user.id,
                    )
                )
            )
            == []
        )
        # Deny event fired; no member.added event.
        assert _events(db_session, "project.access_request.denied")
        assert _events(db_session, "project.member.added") == []

    def test_deny_already_decided_is_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        row = _seed_pending(db_session, project, normal_user)
        assert (
            admin_client.post(
                f"/api/projects/{project.id}/access-requests/{row.id}/deny",
                json={},
            ).status_code
            == 200
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/access-requests/{row.id}/deny",
            json={},
        )
        assert res.status_code == 409


class TestApprovalGrantsTheApprovedRow:
    """Approval must grant the exact role row the request recorded.

    Creating a request resolves the role with the project's tenant AND project;
    the approval used to call ``add_member`` with a NAME and neither, so it
    re-resolved to the NULL-tenant built-in. Two different ``role_definitions``
    rows for one reviewed decision, reachable on any ordinary tenant project
    with no custom role involved.

    Capabilities are identical today, because a built-in's set is computed from
    its key rather than read from the row -- so nothing escalates and no test
    that checked ACCESS would have noticed. What was wrong is the reference: the
    membership pointed at a role belonging to no tenant, which stops being
    harmless the moment a tenant's own row is what carries the meaning.
    """

    def test_approval_grants_the_row_the_request_recorded(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        from backend.modules.permissions.members import member_row

        requested = role_row_for_key(
            db_session,
            key="viewer",
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        # The precondition that makes this a real divergence rather than a
        # tautology: the tenant's row is NOT the NULL-tenant row the name would
        # resolve to without a tenant. If these were equal the test would pass
        # under the old code too and prove nothing.
        null_tenant = role_row_for_key(db_session, key="viewer", tenant_id=None, project_id=None)
        assert requested.id != null_tenant.id
        assert requested.tenant_id == project.tenant_id

        row = AccessRequest(
            project_id=project.id,
            requested_by=normal_user.id,
            role_id=requested.id,
            status="pending",
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)

        res = admin_client.post(
            f"/api/projects/{project.id}/access-requests/{row.id}/approve",
            json={"note": "ok"},
        )
        assert res.status_code == 200, res.text

        member = member_row(db_session, project_id=project.id, user_id=normal_user.id)
        assert member is not None
        assert member.role_id == requested.id, (
            "approval granted a different role_definitions row than the one the "
            "request recorded and the admin approved"
        )
