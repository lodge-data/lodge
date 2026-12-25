"""Decision and enumeration-defense tests for transform approval proposals."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.models.transforms.approvals import TransformApprovalProposal
from backend.tests.api.operations.transform_approval_test_helpers import seed_transform, v1_id

pytestmark = pytest.mark.integration


class TestApproveDeny:
    def test_self_approve_forbidden_403(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Separation-of-duties: the proposer cannot also be
        the decider. admin_client both proposes AND attempts
        to approve - the second call must 403."""
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        proposal = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1)},
        ).json()
        res = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals/{proposal['id']}/approve",
            json={},
        )
        assert res.status_code == 403
        assert "your own" in res.json()["detail"].lower()

    def test_approve_pins_published_version(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        """Successful approval stamps published_version_id /
        published_at / published_by on the parent transform."""
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        # Proposer is normal_user (different from admin); admin
        # decides.
        proposal = TransformApprovalProposal(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            transform_id=t.id,
            version_id=v1,
            version_number=1,
            status="pending",
            proposed_by=normal_user.id,
            proposed_at=db_session.execute(__import__("sqlalchemy").text("SELECT NOW()")).scalar(),
        )
        db_session.add(proposal)
        db_session.commit()
        res = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals/{proposal.id}/approve",
            json={"note": "looks good"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "approved"
        assert body["decision_note"] == "looks good"
        # Refresh + verify the published_* columns landed on
        # the transform row.
        db_session.expire_all()
        refreshed = db_session.get(Transform, t.id)
        assert refreshed is not None
        assert refreshed.published_version_id == v1
        assert refreshed.published_at is not None
        # Pin tz-awareness on the round-trip - the model column
        # uses ``DateTime(timezone=True)``; if a future edit
        # silently drops ``timezone=True`` (as the original PR
        # 14.13 draft did), the comparison vs ``utcnow()``
        # downstream will TypeError-on-naive at the scheduler
        # layer. Cheap guard against that regression.
        assert refreshed.published_at.tzinfo is not None
        assert refreshed.published_by is not None

    def test_deny_does_not_pin_version(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        proposal = TransformApprovalProposal(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            transform_id=t.id,
            version_id=v1,
            version_number=1,
            status="pending",
            proposed_by=normal_user.id,
            proposed_at=db_session.execute(__import__("sqlalchemy").text("SELECT NOW()")).scalar(),
        )
        db_session.add(proposal)
        db_session.commit()
        res = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals/{proposal.id}/deny",
            json={"note": "missing tests"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "denied"
        db_session.expire_all()
        refreshed = db_session.get(Transform, t.id)
        assert refreshed.published_version_id is None

    def test_repeat_decision_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        proposal = TransformApprovalProposal(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            transform_id=t.id,
            version_id=v1,
            version_number=1,
            status="pending",
            proposed_by=normal_user.id,
            proposed_at=db_session.execute(__import__("sqlalchemy").text("SELECT NOW()")).scalar(),
        )
        db_session.add(proposal)
        db_session.commit()
        first = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals/{proposal.id}/approve",
            json={},
        )
        assert first.status_code == 200
        again = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals/{proposal.id}/approve",
            json={},
        )
        assert again.status_code == 409
        assert "already approved" in again.json()["detail"]

    def test_non_admin_cannot_decide(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        import backend.core.auth.tokens as tokens

        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        # admin proposes; normal_user attempts to decide.
        created = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1)},
        ).json()
        non_admin_token = tokens.issue_token_pair(normal_user).access_token
        admin_client.headers.update({"Authorization": f"Bearer {non_admin_token}"})
        res = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals/{created['id']}/approve",
            json={},
        )
        # 403 (not admin) OR 404 (verify_project_access for a
        # non-member) - either is correct rejection.
        assert res.status_code in (403, 404)


class TestEnumerationDefense:
    """Pin the anti-enumeration posture caught in /security:
    a non-member must get 404 from the decide endpoints, NOT
    403, so the response can't be used as an existence oracle
    for transforms in other projects."""

    def test_non_admin_non_member_gets_404_not_403_on_decide(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        import backend.core.auth.tokens as tokens

        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        # Admin proposes (so the proposal exists in the DB).
        created = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1)},
        ).json()
        # Switch to non-admin non-member and try to decide.
        non_admin_token = tokens.issue_token_pair(normal_user).access_token
        admin_client.headers.update({"Authorization": f"Bearer {non_admin_token}"})
        res = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals/{created['id']}/approve",
            json={},
        )
        # Must be 404 (access check fires first). 403 would
        # leak that the transform_id and proposal_id are real.
        assert res.status_code == 404, res.text
