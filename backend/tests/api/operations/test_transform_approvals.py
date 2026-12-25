"""Propose, list, and read tests for transform approval proposals."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms.approvals import TransformApprovalProposal
from backend.tests.api.operations.transform_approval_test_helpers import seed_transform, v1_id

pytestmark = pytest.mark.integration


class TestPropose:
    def test_propose_201(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        res = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1), "reason": "ready for prod"},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["status"] == "pending"
        assert body["version_id"] == str(v1)
        assert body["version_number"] == 1
        assert body["reason"] == "ready for prod"
        assert body["decided_by"] is None

    def test_propose_unknown_transform_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.post(
            f"/api/transforms/{uuid.uuid4()}/approval-proposals",
            json={"version_id": str(uuid.uuid4())},
        )
        assert res.status_code == 404

    def test_propose_cross_asset_version_422(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """version_id from a DIFFERENT transform must NOT be
        usable to propose against this one - same cross-asset
        URL-swap defense the restore endpoint uses."""
        t1 = seed_transform(db_session, project)
        t2 = seed_transform(db_session, project)
        v_of_t1 = v1_id(db_session, t1)
        res = admin_client.post(
            f"/api/transforms/{t2.id}/approval-proposals",
            json={"version_id": str(v_of_t1)},
        )
        assert res.status_code == 422
        assert "this transform" in res.json()["detail"]

    def test_propose_unknown_version_422(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        res = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(uuid.uuid4())},
        )
        assert res.status_code == 422

    def test_second_pending_proposal_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Partial unique index (status='pending') blocks a
        second pending proposal - operators can't flood the
        review queue."""
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        first = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1)},
        )
        assert first.status_code == 201
        second = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1)},
        )
        assert second.status_code == 409
        assert "pending" in second.json()["detail"].lower()

    def test_propose_after_decision_lands(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        """After a denial lands, a fresh proposal can be filed
        - the partial unique index only excludes the pending
        slice."""
        import backend.core.auth.tokens as tokens

        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        # Propose as normal_user (non-admin) so admin_client can
        # decide it without hitting the self-approve guard.
        non_admin_token = tokens.issue_token_pair(normal_user).access_token
        original_auth = admin_client.headers.get("Authorization")
        admin_client.headers.update({"Authorization": f"Bearer {non_admin_token}"})
        # Grant project access to normal_user via an admin
        # sidecar - but easier path: seed project membership.
        # Use admin to do the propose by switching back. Instead
        # of forking the user model, propose via DB directly:
        admin_client.headers.update({"Authorization": original_auth})
        # Direct DB: create a proposal owned by normal_user.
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
        # Admin denies it.
        deny = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals/{proposal.id}/deny",
            json={"note": "needs more tests"},
        )
        assert deny.status_code == 200, deny.text
        # New proposal lands now that the prior is decided.
        res = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1), "reason": "second attempt"},
        )
        assert res.status_code == 201, res.text


class TestList:
    def test_list_returns_proposals(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1)},
        )
        res = admin_client.get(f"/api/transforms/{t.id}/approval-proposals")
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 1
        assert body[0]["version_number"] == 1

    def test_list_filter_unknown_status_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        res = admin_client.get(f"/api/transforms/{t.id}/approval-proposals?status_filter=bogus")
        assert res.status_code == 400

    def test_list_filter_pending_only(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        # Seed one denied + one pending. Use normal_user as the
        # proposer to dodge self-approve guard.
        denied = TransformApprovalProposal(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            transform_id=t.id,
            version_id=v1,
            version_number=1,
            status="denied",
            proposed_by=normal_user.id,
            proposed_at=db_session.execute(__import__("sqlalchemy").text("SELECT NOW()")).scalar(),
        )
        pending = TransformApprovalProposal(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            transform_id=t.id,
            version_id=v1,
            version_number=1,
            status="pending",
            proposed_by=normal_user.id,
            proposed_at=db_session.execute(__import__("sqlalchemy").text("SELECT NOW()")).scalar(),
        )
        db_session.add_all([denied, pending])
        db_session.commit()
        res = admin_client.get(f"/api/transforms/{t.id}/approval-proposals?status_filter=pending")
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 1
        assert body[0]["status"] == "pending"


class TestRead:
    def test_read_200(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        created = admin_client.post(
            f"/api/transforms/{t.id}/approval-proposals",
            json={"version_id": str(v1)},
        ).json()
        res = admin_client.get(f"/api/transforms/{t.id}/approval-proposals/{created['id']}")
        assert res.status_code == 200

    def test_cross_transform_swap_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t1 = seed_transform(db_session, project)
        t2 = seed_transform(db_session, project)
        v1 = v1_id(db_session, t1)
        proposal = admin_client.post(
            f"/api/transforms/{t1.id}/approval-proposals",
            json={"version_id": str(v1)},
        ).json()
        res = admin_client.get(f"/api/transforms/{t2.id}/approval-proposals/{proposal['id']}")
        assert res.status_code == 404
