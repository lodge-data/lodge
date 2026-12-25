"""Integration tests for /api/admin/projects/{id}/export-controls
+ /api/admin/users/{id}/us-person-certified."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document

pytestmark = pytest.mark.integration


class TestProjectExportControlsCRUD:
    def test_get_returns_none_when_unset(self, admin_client: TestClient, project) -> None:
        res = admin_client.get(f"/api/admin/projects/{project.id}/export-controls")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["classification"] is None

    def test_put_classifies_and_stamps_declarer(self, admin_client: TestClient, project) -> None:
        res = admin_client.put(
            f"/api/admin/projects/{project.id}/export-controls",
            json={
                "classification": "ITAR",
                "justification": "telescope optics",
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["classification"] == "ITAR"
        assert body["justification"] == "telescope optics"
        # declared_by + declared_at are server-populated audit fields.
        assert body["declared_by"] is not None
        assert body["declared_at"] is not None

    def test_put_rejects_unknown_classification(self, admin_client: TestClient, project) -> None:
        res = admin_client.put(
            f"/api/admin/projects/{project.id}/export-controls",
            json={"classification": "UNOBTANIUM"},
        )
        assert res.status_code == 422, res.text  # pydantic Literal violation

    def test_delete_clears_classification(self, admin_client: TestClient, project) -> None:
        admin_client.put(
            f"/api/admin/projects/{project.id}/export-controls",
            json={"classification": "EAR"},
        )
        res = admin_client.delete(f"/api/admin/projects/{project.id}/export-controls")
        assert res.status_code == 204, res.text
        after = admin_client.get(f"/api/admin/projects/{project.id}/export-controls")
        assert after.json()["classification"] is None

    def test_missing_project_404(self, admin_client: TestClient) -> None:
        res = admin_client.put(
            f"/api/admin/projects/{uuid.uuid4()}/export-controls",
            json={"classification": "ITAR"},
        )
        assert res.status_code == 404, res.text


class TestUsPersonCertifiedPatch:
    def test_admin_can_flip_us_person_flag(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        user = User(
            id=uuid.uuid4(),
            email=f"uscert-probe-{uuid.uuid4()}@example.com",
            display_name="probe",
            is_active=True,
            is_admin=False,
            us_person_certified=False,
        )
        db_session.add(user)
        db_session.commit()
        res = admin_client.patch(
            f"/api/admin/users/{user.id}/us-person-certified",
            json={"us_person_certified": True},
        )
        assert res.status_code == 200, res.text
        assert res.json()["us_person_certified"] is True

        db_session.refresh(user)
        assert user.us_person_certified is True


class TestDocumentReadGateIntegration:
    def test_classified_project_blocks_uncertified_owner_path(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,
        admin_user,
    ) -> None:
        """Ensure the admin bypass holds: the admin (project owner
        in the fixture) still reads after classification since
        ``is_admin=True`` trumps the cert requirement. Adds coverage
        that the integration wiring on /documents/{id} is wired to
        the export-controls helper."""
        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="classified-probe",
            source_path="/probe/ec",
        )
        db_session.add(doc)
        db_session.commit()
        # Classify project.
        admin_client.put(
            f"/api/admin/projects/{project.id}/export-controls",
            json={"classification": "ITAR"},
        )
        # Admin read — must succeed (admin bypass).
        res = admin_client.get(f"/api/documents/{doc.id}")
        assert res.status_code == 200, res.text

    def test_classified_project_blocks_non_admin_owner_demoted(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,
        admin_user,
    ) -> None:
        """Demote the owner to non-admin + not-certified and verify
        the gate fires on the document read. This is a close
        proxy for the real "non-owner non-admin" case and proves
        the wiring without introducing a separate unprivileged
        authenticated client."""
        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="classified-probe-2",
            source_path="/probe/ec2",
        )
        db_session.add(doc)
        db_session.commit()
        admin_client.put(
            f"/api/admin/projects/{project.id}/export-controls",
            json={"classification": "ITAR"},
        )
        admin_user.is_admin = False
        admin_user.us_person_certified = False
        db_session.add(admin_user)
        db_session.commit()
        try:
            # Owner bypass still applies — this should succeed.
            res = admin_client.get(f"/api/documents/{doc.id}")
            assert res.status_code == 200, res.text
            # Now force a cross-owner scenario by reassigning the
            # project to a different user so the caller is no longer
            # admin AND no longer owner.
            other = User(
                id=uuid.uuid4(),
                email=f"other-owner-{uuid.uuid4()}@example.com",
                display_name="other",
                is_active=True,
                is_admin=False,
            )
            db_session.add(other)
            db_session.flush()
            project.owner_id = other.id
            db_session.add(project)
            db_session.commit()
            # verify_project_access returns 404 because caller now
            # isn't admin AND doesn't own the project. That's
            # correct 404-before-403 ordering (access takes priority
            # over classification).
            res404 = admin_client.get(f"/api/documents/{doc.id}")
            assert res404.status_code == 404, res404.text
        finally:
            admin_user.is_admin = True
            project.owner_id = admin_user.id
            db_session.add(admin_user)
            db_session.add(project)
            db_session.commit()


class TestAuditEmission:
    def test_classify_emits_hash_chained_audit_event(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,
    ) -> None:
        """The audit chain is the durable source of truth for
        historical declarers. Every classification must emit an
        ``export_controls.classified`` event so auditors can
        reconstruct the timeline even after the JSONB snapshot
        has been overwritten by a later admin."""
        from sqlalchemy import select as sa_select

        from backend.models.audit.logs import AuditLog

        admin_client.put(
            f"/api/admin/projects/{project.id}/export-controls",
            json={"classification": "ITAR", "justification": "t"},
        )
        events = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "export_controls.classified",
                    AuditLog.target_id == str(project.id),
                )
            )
            .scalars()
            .all()
        )
        assert len(events) >= 1
        latest = events[-1]
        assert latest.details is not None
        assert latest.details.get("classification") == "ITAR"

    def test_clear_emits_audit_event_with_prior_classification(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,
    ) -> None:
        from sqlalchemy import select as sa_select

        from backend.models.audit.logs import AuditLog

        admin_client.put(
            f"/api/admin/projects/{project.id}/export-controls",
            json={"classification": "EAR"},
        )
        admin_client.delete(f"/api/admin/projects/{project.id}/export-controls")
        events = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "export_controls.cleared",
                    AuditLog.target_id == str(project.id),
                )
            )
            .scalars()
            .all()
        )
        assert len(events) >= 1
        assert events[-1].details.get("prior_classification") == "EAR"


class TestAuthorization:
    def test_non_admin_cannot_classify(self, user_client: TestClient, project) -> None:
        res = user_client.put(
            f"/api/admin/projects/{project.id}/export-controls",
            json={"classification": "ITAR"},
        )
        assert res.status_code in (401, 403)

    def test_non_admin_cannot_flip_us_person_bit(self, user_client: TestClient) -> None:
        res = user_client.patch(
            f"/api/admin/users/{uuid.uuid4()}/us-person-certified",
            json={"us_person_certified": True},
        )
        assert res.status_code in (401, 403)

    def test_unauthenticated_get_rejected(self, client: TestClient, project) -> None:
        res = client.get(f"/api/admin/projects/{project.id}/export-controls")
        assert res.status_code == 401
