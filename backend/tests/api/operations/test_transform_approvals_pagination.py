"""Pagination and model-shape tests for transform approval proposals."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms.approvals import TransformApprovalProposal
from backend.tests.api.operations.transform_approval_test_helpers import seed_transform, v1_id

pytestmark = pytest.mark.integration


class TestPagination:
    def test_list_respects_limit(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        """Cap on row count keeps a long propose-to-deny history
        from blowing up a single response."""
        import sqlalchemy

        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        # Seed 5 denied proposals via direct DB (use normal_user
        # as proposer to dodge the unique-pending constraint).
        for _ in range(5):
            db_session.add(
                TransformApprovalProposal(
                    tenant_id=project.tenant_id,
                    transform_id=t.id,
                    version_id=v1,
                    version_number=1,
                    status="denied",
                    proposed_by=normal_user.id,
                    proposed_at=db_session.execute(sqlalchemy.text("SELECT NOW()")).scalar(),
                )
            )
        db_session.commit()
        res = admin_client.get(f"/api/transforms/{t.id}/approval-proposals?limit=2")
        assert res.status_code == 200
        assert len(res.json()) == 2

    def test_list_offset_pages_through(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user,
    ) -> None:
        import sqlalchemy

        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        for _ in range(3):
            db_session.add(
                TransformApprovalProposal(
                    tenant_id=project.tenant_id,
                    transform_id=t.id,
                    version_id=v1,
                    version_number=1,
                    status="denied",
                    proposed_by=normal_user.id,
                    proposed_at=db_session.execute(sqlalchemy.text("SELECT NOW()")).scalar(),
                )
            )
        db_session.commit()
        page_1 = admin_client.get(
            f"/api/transforms/{t.id}/approval-proposals?limit=2&offset=0"
        ).json()
        page_2 = admin_client.get(
            f"/api/transforms/{t.id}/approval-proposals?limit=2&offset=2"
        ).json()
        assert len(page_1) == 2
        assert len(page_2) == 1
        # Pages must not overlap on the same id.
        page_1_ids = {row["id"] for row in page_1}
        page_2_ids = {row["id"] for row in page_2}
        assert page_1_ids.isdisjoint(page_2_ids)


class TestModelShape:
    def test_proposal_belongs_to_transform_via_fk(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        v1 = v1_id(db_session, t)
        p = TransformApprovalProposal(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            transform_id=t.id,
            version_id=v1,
            version_number=1,
            status="pending",
            proposed_at=db_session.execute(__import__("sqlalchemy").text("SELECT NOW()")).scalar(),
        )
        db_session.add(p)
        db_session.commit()
        db_session.refresh(p)
        assert p.transform_id == t.id

    def test_transform_read_exposes_published_fields(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """The new published_* columns flow through TransformRead
        so existing GET /api/transforms/{id} clients see
        approval state without a follow-up endpoint hit."""
        t = seed_transform(db_session, project)
        res = admin_client.get(f"/api/transforms/{t.id}")
        assert res.status_code == 200
        body = res.json()
        assert "published_version_id" in body
        assert body["published_version_id"] is None
        assert "published_at" in body
        assert "published_by" in body
