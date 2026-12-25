"""Tests that tag + project mutations emit activity events."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


def _events(db_session: Session, verb: str) -> list[DomainEvent]:
    return list(db_session.scalars(select(DomainEvent).where(DomainEvent.verb == verb)))


def _seed_doc(db_session: Session, project: Project) -> Document:
    doc = Document(
        project_id=project.id,
        title="tag-target",
        source_path="/seed/tag-target.txt",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestTagEvents:
    def test_create_tag_emits(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        res = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "label": "urgent",
            },
        )
        assert res.status_code == 201
        evts = _events(db_session, "asset.tag.added")
        assert len(evts) == 1
        ev = evts[0]
        assert ev.project_id == project.id
        assert ev.asset_kind == "document"
        assert ev.asset_id == doc.id
        assert ev.payload["label"] == "urgent"

    def test_delete_tag_by_id_emits(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        created = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "label": "tmp",
            },
        ).json()
        res = admin_client.delete(f"/api/tags/{created['id']}")
        assert res.status_code == 204
        evts = _events(db_session, "asset.tag.removed")
        assert len(evts) == 1
        assert evts[0].payload["label"] == "tmp"
        assert evts[0].asset_id == doc.id

    def test_delete_tag_by_label_emits(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "label": "byelabel",
            },
        )
        res = admin_client.delete(
            f"/api/projects/{project.id}/tags?asset_kind=document&asset_id={doc.id}&label=byelabel"
        )
        assert res.status_code == 204
        evts = _events(db_session, "asset.tag.removed")
        assert len(evts) == 1
        assert evts[0].payload["label"] == "byelabel"

    def test_delete_tag_by_label_noop_emits_nothing(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Idempotent delete on an authorized asset: no tag to remove → no event.
        doc = _seed_doc(db_session, project)
        res = admin_client.delete(
            f"/api/projects/{project.id}/tags?asset_kind=document&asset_id={doc.id}&label=never"
        )
        assert res.status_code == 204
        assert _events(db_session, "asset.tag.removed") == []


class TestProjectEvents:
    def test_create_emits(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        tenant = Tenant(
            id=uuid.uuid4(),
            name="Activity Tenant",
            slug=f"activity-{uuid.uuid4().hex[:8]}",
        )
        db_session.add(tenant)
        db_session.commit()
        res = admin_client.post(
            "/api/projects",
            headers={"X-Tenant-Id": str(tenant.id)},
            json={"name": "New Proj"},
        )
        assert res.status_code == 201
        evts = _events(db_session, "project.created")
        assert len(evts) == 1
        assert evts[0].payload["name"] == "New Proj"
        assert evts[0].project_id == uuid.UUID(res.json()["id"])

    def test_rename_emits_with_old_and_new(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        orig = project.name
        res = admin_client.put(
            f"/api/projects/{project.id}",
            json={"name": "Renamed"},
        )
        assert res.status_code == 200
        evts = _events(db_session, "project.renamed")
        assert len(evts) == 1
        p = evts[0].payload
        assert p["old_name"] == orig
        assert p["new_name"] == "Renamed"

    def test_rename_same_name_is_noop(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        admin_client.put(
            f"/api/projects/{project.id}",
            json={"name": project.name},
        )
        assert _events(db_session, "project.renamed") == []

    def test_delete_emits_with_payload(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch,
        session_factory,
    ) -> None:
        from backend.workers.operations import project_deletions as worker

        monkeypatch.setattr(worker.run_project_deletion, "send", lambda job_id: None)
        monkeypatch.setattr(worker.runtime, "get_session", session_factory)
        name = project.name
        pid = project.id
        res = admin_client.delete(f"/api/projects/{pid}")
        assert res.status_code == 202
        from backend.modules.events.bus import subscription

        dispatched = []
        with subscription(lambda event: dispatched.append((event.verb, event.project_id))):
            worker.run_project_deletion.fn(res.json()["id"])
        assert ("project.deleted", None) in dispatched
        evts = _events(db_session, "project.deleted")
        assert len(evts) == 1
        # project_id is NULL on the event row to avoid FK conflict with
        # the deleted project; id + name live in the payload.
        assert evts[0].project_id is None
        assert evts[0].payload["project_id"] == str(pid)
        assert evts[0].payload["name"] == name
