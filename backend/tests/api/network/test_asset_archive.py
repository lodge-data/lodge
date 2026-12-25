"""Tests for the archive/restore endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.workspace_project_listing import list_project_assets
from backend.modules.lineage import record_edge

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_document(session: Session, project: Project) -> Document:
    doc = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="archive-target",
        source_path="/seed/archive-target.txt",
        chunk_count=0,
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


class TestArchive:
    def test_archives_a_document(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)

        res = admin_client.post(f"/api/assets/document/{doc.id}/archive")
        assert res.status_code == 204, res.text

        db_session.expire(doc)
        db_session.refresh(doc)
        assert doc.archived_at is not None

    def test_is_idempotent(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)

        r1 = admin_client.post(f"/api/assets/document/{doc.id}/archive")
        assert r1.status_code == 204
        db_session.expire(doc)
        db_session.refresh(doc)
        first_stamp = doc.archived_at
        assert first_stamp is not None

        r2 = admin_client.post(f"/api/assets/document/{doc.id}/archive")
        assert r2.status_code == 204
        db_session.expire(doc)
        db_session.refresh(doc)
        # Stamp must not move when already archived (so history stays stable).
        assert doc.archived_at == first_stamp

    def test_archive_is_copy_on_write_inside_a_project_branch(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        branch = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Archive cleanup",
            clock_at=datetime.now(timezone.utc),
        )
        db_session.add(branch)
        db_session.commit()

        response = admin_client.post(
            f"/api/assets/document/{doc.id}/archive",
            headers={"X-Lodge-Branch-Id": str(branch.id)},
        )

        assert response.status_code == 204, response.text
        db_session.expire_all()
        main = db_session.get(Document, doc.id)
        assert main is not None
        assert main.archived_at is None
        with selected_branch_scope(branch.id):
            working = visible_scoped_row_or_none(db_session, Document, doc.id)
            assert working is not None
            assert working.id != doc.id
            assert working.archived_at is not None

            active_rows = list_project_assets(
                db_session,
                project.id,
                kinds=[AssetKind.DOCUMENT],
                include_archived=False,
                include_asset_details=False,
                include_thumbnails=False,
            )
            assert active_rows == []

            archived_rows = list_project_assets(
                db_session,
                project.id,
                kinds=[AssetKind.DOCUMENT],
                include_archived=True,
                include_asset_details=False,
                include_thumbnails=False,
            )
            assert [row.id for row in archived_rows] == [working.id]

    def test_emits_domain_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        admin_client.post(f"/api/assets/document/{doc.id}/archive")

        event = db_session.scalars(
            sa.select(DomainEvent)
            .where(DomainEvent.asset_id == doc.id)
            .where(DomainEvent.verb == "asset.archive")
        ).first()
        assert event is not None
        assert event.asset_kind == "document"
        assert event.project_id == project.id

    def test_emits_audit_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)

        res = admin_client.post(f"/api/assets/document/{doc.id}/archive")

        assert res.status_code == 204, res.text
        audit = db_session.scalars(
            sa.select(AuditLog)
            .where(AuditLog.event_type == "asset.archive")
            .where(AuditLog.target_type == "document")
            .where(AuditLog.target_id == str(doc.id))
        ).one()
        assert audit.details["decision"] == "archived"
        assert audit.details["project_id"] == str(project.id)

    def test_unknown_kind_is_422(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/assets/not-a-real-kind/{uuid.uuid4()}/archive")
        assert res.status_code == 422

    def test_unknown_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/assets/document/{uuid.uuid4()}/archive")
        assert res.status_code == 404

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        res = user_client.post(f"/api/assets/document/{doc.id}/archive")
        # verify_project_access intentionally 404s for non-owners to avoid
        # leaking asset existence.
        assert res.status_code == 404


class TestDependencyImpactPreview:
    def test_reports_upstream_and_downstream_assets(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = _seed_document(db_session, project)
        target = Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="downstream.txt",
            source_path="/seed/downstream.txt",
            chunk_count=0,
        )
        parent = Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="upstream.txt",
            source_path="/seed/upstream.txt",
            chunk_count=0,
        )
        db_session.add_all([target, parent])
        db_session.commit()
        db_session.refresh(target)
        db_session.refresh(parent)
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=parent.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=source.id,
            edge_type="derived_from",
            tenant_id=project.tenant_id,
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=target.id,
            edge_type="derived_from",
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{source.id}/dependency-impact",
            params={"action": "archive"},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["action"] == "archive"
        assert body["origin"]["id"] == str(source.id)
        assert body["origin"]["name"] == source.title
        assert body["upstream_summary"] == {
            "direct_count": 1,
            "total_count": 1,
            "inaccessible_count": 0,
            "missing_count": 0,
        }
        assert body["downstream_summary"] == {
            "direct_count": 1,
            "total_count": 1,
            "inaccessible_count": 0,
            "missing_count": 0,
        }
        assert body["upstream"][0]["name"] == parent.title
        assert body["downstream"][0]["name"] == target.title

    def test_reports_archived_upstream_parent_state(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = _seed_document(db_session, project)
        parent = Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="archived-upstream.txt",
            source_path="/seed/archived-upstream.txt",
            chunk_count=0,
            archived_at=datetime.now(timezone.utc),
        )
        db_session.add(parent)
        db_session.commit()
        db_session.refresh(parent)
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=parent.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=source.id,
            edge_type="derived_from",
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{source.id}/dependency-impact",
            params={"action": "archive"},
        )

        assert res.status_code == 200, res.text
        upstream = res.json()["upstream"][0]
        assert upstream["id"] == str(parent.id)
        assert upstream["name"] == parent.title
        assert upstream["archived_at"] is not None
        assert upstream["accessible"] is True

    def test_labels_downstream_ontology_operation_without_name_column(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = _seed_document(db_session, project)
        target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="parish",
            canonical_name="St. Mary Outreach",
            properties={},
        )
        operation_type = OntologyOperationTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"send-outreach-{uuid.uuid4()}",
            display_name="Send outreach email",
            target_entity_type="parish",
        )
        db_session.add_all([target, operation_type])
        db_session.commit()
        operation_run = OntologyOperationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_type_id=operation_type.id,
            target_entity_id=target.id,
        )
        db_session.add(operation_run)
        db_session.commit()
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.ONTOLOGY_OPERATION,
            downstream_id=operation_run.id,
            edge_type="produces",
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{source.id}/dependency-impact",
            params={"action": "delete"},
        )

        assert res.status_code == 200, res.text
        assert res.json()["downstream"][0]["name"] == ("Send outreach email: St. Mary Outreach")

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        res = user_client.get(f"/api/assets/document/{doc.id}/dependency-impact")
        assert res.status_code == 404


class TestRestore:
    def test_clears_archived_at(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        admin_client.post(f"/api/assets/document/{doc.id}/archive")

        res = admin_client.post(f"/api/assets/document/{doc.id}/restore")
        assert res.status_code == 204

        db_session.expire(doc)
        db_session.refresh(doc)
        assert doc.archived_at is None

    def test_is_idempotent_on_non_archived(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        # Never archived.
        res = admin_client.post(f"/api/assets/document/{doc.id}/restore")
        assert res.status_code == 204

        # No restore event should be recorded either (pure no-op).
        event_count = db_session.scalar(
            sa.select(sa.func.count())
            .select_from(DomainEvent)
            .where(DomainEvent.asset_id == doc.id)
            .where(DomainEvent.verb == "asset.restore")
        )
        assert event_count == 0

    def test_emits_restore_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        admin_client.post(f"/api/assets/document/{doc.id}/archive")
        admin_client.post(f"/api/assets/document/{doc.id}/restore")

        event = db_session.scalars(
            sa.select(DomainEvent)
            .where(DomainEvent.asset_id == doc.id)
            .where(DomainEvent.verb == "asset.restore")
        ).first()
        assert event is not None

    def test_emits_audit_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        admin_client.post(f"/api/assets/document/{doc.id}/archive")

        res = admin_client.post(f"/api/assets/document/{doc.id}/restore")

        assert res.status_code == 204, res.text
        audit = db_session.scalars(
            sa.select(AuditLog)
            .where(AuditLog.event_type == "asset.restore")
            .where(AuditLog.target_type == "document")
            .where(AuditLog.target_id == str(doc.id))
        ).one()
        assert audit.details["decision"] == "restored"
        assert audit.details["project_id"] == str(project.id)


class TestPolymorphism:
    def test_archives_an_entity_kind(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        ent = Entity(
            project_id=project.id,
            entity_type="person",
            canonical_name="Bob",
            mention_count=0,
        )
        db_session.add(ent)
        db_session.commit()
        db_session.refresh(ent)

        res = admin_client.post(f"/api/assets/entity/{ent.id}/archive")
        assert res.status_code == 204
        db_session.expire(ent)
        db_session.refresh(ent)
        assert ent.archived_at is not None
