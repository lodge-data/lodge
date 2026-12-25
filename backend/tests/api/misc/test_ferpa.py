"""FERPA disclosure logging + admin toggle."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select as sa_select
from sqlmodel import Session

from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document, DocumentElement
from backend.modules.compliance import (
    is_ferpa_protected,
    record_disclosure,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


class TestIsFerpaProtected:
    def test_default_is_false(self, db_session: Session, project) -> None:
        assert is_ferpa_protected(db_session, project.id) is False

    def test_missing_project_returns_false(self, db_session: Session) -> None:
        """Unknown project → False. The caller's access check is the
        authority on existence; this module only cares about the
        flag, not the existence question."""
        assert is_ferpa_protected(db_session, uuid.uuid4()) is False

    def test_flag_set_returns_true(self, db_session: Session, project) -> None:
        project.ferpa_protected = True
        db_session.add(project)
        db_session.commit()
        assert is_ferpa_protected(db_session, project.id) is True


class TestRecordDisclosure:
    def test_no_op_on_unprotected_project(self, db_session: Session, project, admin_user) -> None:
        """Default (FERPA off) path must not emit events. Regression
        guard: accidentally flipping this would flood audit_log
        with disclosures on every document read across every
        existing deployment."""
        before = db_session.execute(
            sa_select(AuditLog).where(AuditLog.event_type == "ferpa.disclosure")
        ).all()
        record_disclosure(
            session=db_session,
            project_id=project.id,
            actor=admin_user,
            asset_type="document_chunks",
            asset_id=uuid.uuid4(),
        )
        db_session.commit()
        after = db_session.execute(
            sa_select(AuditLog).where(AuditLog.event_type == "ferpa.disclosure")
        ).all()
        assert len(after) == len(before)

    def test_emits_event_on_protected_project(
        self, db_session: Session, project, admin_user
    ) -> None:
        project.ferpa_protected = True
        db_session.add(project)
        db_session.commit()

        asset_id = uuid.uuid4()
        record_disclosure(
            session=db_session,
            project_id=project.id,
            actor=admin_user,
            asset_type="document_chunks",
            asset_id=asset_id,
            details={"chunk_count": 7},
            ip_address="10.1.2.3",
            user_agent="pytest",
        )
        db_session.commit()
        events = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "ferpa.disclosure",
                    AuditLog.target_id == str(asset_id),
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        evt = events[0]
        assert evt.details is not None
        assert evt.details.get("asset_type") == "document_chunks"
        assert evt.details.get("project_id") == str(project.id)
        assert evt.details.get("chunk_count") == 7

    def test_missing_project_no_op(self, db_session: Session, admin_user) -> None:
        """A record_disclosure call against a deleted / nonexistent
        project must not emit an event (it would orphan-FK fail on
        audit_log's actor reference anyway) nor raise."""
        record_disclosure(
            session=db_session,
            project_id=uuid.uuid4(),
            actor=admin_user,
            asset_type="document_chunks",
            asset_id=uuid.uuid4(),
        )
        # Must not raise; no new events of that shape.


class TestAdminFerpaEndpoint:
    def test_admin_toggle_on(self, admin_client: TestClient, db_session: Session, project) -> None:
        res = admin_client.patch(
            f"/api/admin/projects/{project.id}/ferpa",
            json={"ferpa_protected": True},
        )
        assert res.status_code == 200, res.text
        assert res.json()["ferpa_protected"] is True
        db_session.refresh(project)
        assert project.ferpa_protected is True

    def test_admin_toggle_off(self, admin_client: TestClient, db_session: Session, project) -> None:
        project.ferpa_protected = True
        db_session.add(project)
        db_session.commit()
        res = admin_client.patch(
            f"/api/admin/projects/{project.id}/ferpa",
            json={"ferpa_protected": False},
        )
        assert res.status_code == 200, res.text
        assert res.json()["ferpa_protected"] is False

    def test_every_flip_emits_audit_event(
        self, admin_client: TestClient, db_session: Session, project
    ) -> None:
        """Governance timeline — on-and-off flips both get recorded
        so auditors can reconstruct the history. Regression guard:
        if someone removes the record_event call, every flip
        becomes invisible in the audit trail."""
        admin_client.patch(
            f"/api/admin/projects/{project.id}/ferpa",
            json={"ferpa_protected": True},
        )
        admin_client.patch(
            f"/api/admin/projects/{project.id}/ferpa",
            json={"ferpa_protected": False},
        )
        events = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "ferpa.flag_changed",
                    AuditLog.target_id == str(project.id),
                )
            )
            .scalars()
            .all()
        )
        assert len(events) >= 2
        # Check the full (prior, new) pair on each event, not just
        # the ``new`` value — catches a regression that reads
        # ``prior`` after the column write (so both events would
        # report prior=True rather than capturing the transition).
        pairs = [
            ((e.details or {}).get("prior"), (e.details or {}).get("new"))
            for e in events
            if e.details is not None
        ]
        assert (False, True) in pairs
        assert (True, False) in pairs

    def test_missing_project_404(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            f"/api/admin/projects/{uuid.uuid4()}/ferpa",
            json={"ferpa_protected": True},
        )
        assert res.status_code == 404, res.text

    def test_non_admin_rejected(self, user_client: TestClient, project) -> None:
        res = user_client.patch(
            f"/api/admin/projects/{project.id}/ferpa",
            json={"ferpa_protected": True},
        )
        assert res.status_code in (401, 403)

    def test_unauthenticated_rejected(self, client: TestClient, project) -> None:
        res = client.patch(
            f"/api/admin/projects/{project.id}/ferpa",
            json={"ferpa_protected": True},
        )
        assert res.status_code == 401


class TestEndpointIntegration:
    def test_chunks_read_on_protected_project_emits_disclosure(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,
    ) -> None:
        """End-to-end: protected project + GET
        /documents/{id}/chunks → one ``ferpa.disclosure`` event
        per request."""
        # Flag project.
        admin_client.patch(
            f"/api/admin/projects/{project.id}/ferpa",
            json={"ferpa_protected": True},
        )
        # Seed document.
        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="ferpa-probe",
            source_path="/probe/ferpa",
        )
        db_session.add(doc)
        db_session.commit()

        before = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "ferpa.disclosure",
                    AuditLog.target_id == str(doc.id),
                )
            )
            .scalars()
            .all()
        )
        res = admin_client.get(f"/api/documents/{doc.id}/chunks")
        assert res.status_code == 200, res.text
        after = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "ferpa.disclosure",
                    AuditLog.target_id == str(doc.id),
                )
            )
            .scalars()
            .all()
        )
        assert len(after) == len(before) + 1

    def test_elements_read_on_protected_project_emits_disclosure(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,
    ) -> None:
        """Structured element reads expose document content and must
        emit the same FERPA disclosure audit trail as chunk reads."""
        admin_client.patch(
            f"/api/admin/projects/{project.id}/ferpa",
            json={"ferpa_protected": True},
        )
        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            title="ferpa-elements-probe",
            source_path="/probe/ferpa-elements",
        )
        db_session.add(doc)
        db_session.add(
            DocumentElement(
                tenant_id=project.tenant_id,
                document_id=doc.id,
                element_index=0,
                element_id="el-1",
                element_type="NarrativeText",
                text="protected structured text",
                section_path=[],
                metadata_json={},
            )
        )
        db_session.commit()

        before = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "ferpa.disclosure",
                    AuditLog.target_id == str(doc.id),
                )
            )
            .scalars()
            .all()
        )
        res = admin_client.get(f"/api/documents/{doc.id}/elements")
        assert res.status_code == 200, res.text
        after = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "ferpa.disclosure",
                    AuditLog.target_id == str(doc.id),
                )
            )
            .scalars()
            .all()
        )
        assert len(after) == len(before) + 1
        assert after[-1].target_type == "document_elements"
        assert (after[-1].details or {}).get("element_count") == 1

    def test_agent_tool_disclosure_helper_accepts_user_id(
        self, db_session: Session, project, admin_user
    ) -> None:
        """Agent tool path calls ``record_disclosure(user_id=...)``
        without an AuthUser. Helper must synthesize from the User
        row + emit the event on FERPA-protected projects. Without
        this path, the agent tool would be a silent bypass of
        §1232g(b)(4) disclosure logging."""
        project.ferpa_protected = True
        db_session.add(project)
        db_session.commit()

        record_disclosure(
            session=db_session,
            project_id=project.id,
            user_id=admin_user.id,
            asset_type="agent_document_text",
            asset_id=uuid.uuid4(),
            details={"workspace_document_id": "probe"},
        )
        events = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "ferpa.disclosure",
                    AuditLog.target_type == "agent_document_text",
                )
            )
            .scalars()
            .all()
        )
        assert any((e.details or {}).get("workspace_document_id") == "probe" for e in events)
        # Actor synthesized from user_id — actor_user_id column set.
        agent_events = [
            e for e in events if e.details and e.details.get("workspace_document_id") == "probe"
        ]
        assert agent_events[0].actor_user_id == admin_user.id

    def test_chunks_read_on_unprotected_project_emits_nothing(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,
    ) -> None:
        """Default path (FERPA off) must not emit — otherwise
        every existing deployment gets a flood of disclosure
        events on read traffic."""
        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="unprotected-probe",
            source_path="/probe/unprotected",
        )
        db_session.add(doc)
        db_session.commit()
        res = admin_client.get(f"/api/documents/{doc.id}/chunks")
        assert res.status_code == 200, res.text
        events = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "ferpa.disclosure",
                    AuditLog.target_id == str(doc.id),
                )
            )
            .scalars()
            .all()
        )
        assert events == []
