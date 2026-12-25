"""Integration tests for GET /api/assets/{kind}/{asset_id}/activity.

Mirrors the per-project tests but with asset-scoped filtering. The
reader's own unit tests (test_activity.py) cover filter composition
+ pagination — this suite covers the HTTP contract: asset existence
gate, project-boundary auth, and that project-scoped events on the
SAME project but different asset don't leak into this asset's feed.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member

pytestmark = pytest.mark.integration


def _seed_doc(db_session: Session, project: Project, title: str = "doc") -> Document:
    doc = Document(
        project_id=project.id,
        title=title,
        source_path=f"/seed/{title}.txt",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def _event(
    db_session: Session,
    *,
    project_id: uuid.UUID,
    verb: str,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    payload: dict | None = None,
) -> DomainEvent:
    ev = DomainEvent(
        verb=verb,
        project_id=project_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        actor_id=actor_id,
        payload=payload or {},
    )
    db_session.add(ev)
    db_session.commit()
    db_session.refresh(ev)
    return ev


class TestAuth:
    def test_owner_can_read(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        _event(
            db_session,
            project_id=project.id,
            verb="asset.tag.added",
            asset_kind="document",
            asset_id=doc.id,
            payload={"label": "urgent"},
        )
        res = admin_client.get(f"/api/assets/document/{doc.id}/activity")
        assert res.status_code == 200
        body = res.json()
        assert len(body["entries"]) == 1
        assert body["entries"][0]["verb"] == "asset.tag.added"

    def test_viewer_member_can_read(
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
            role="viewer",
        )
        db_session.commit()
        doc = _seed_doc(db_session, project)
        _event(
            db_session,
            project_id=project.id,
            verb="asset.archive",
            asset_kind="document",
            asset_id=doc.id,
        )
        res = user_client.get(f"/api/assets/document/{doc.id}/activity")
        assert res.status_code == 200
        assert len(res.json()["entries"]) == 1

    def test_non_member_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        res = user_client.get(f"/api/assets/document/{doc.id}/activity")
        assert res.status_code == 404

    def test_missing_asset_is_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get(f"/api/assets/document/{uuid.uuid4()}/activity")
        assert res.status_code == 404


class TestFeed:
    def test_asset_scoping_filters_out_same_project_other_asset(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Two documents in the SAME project. Events on doc_b must not
        # appear in doc_a's feed — the filter is on (asset_kind,
        # asset_id), not just project_id.
        doc_a = _seed_doc(db_session, project, "a")
        doc_b = _seed_doc(db_session, project, "b")
        _event(
            db_session,
            project_id=project.id,
            verb="asset.tag.added",
            asset_kind="document",
            asset_id=doc_a.id,
            payload={"label": "in-scope"},
        )
        _event(
            db_session,
            project_id=project.id,
            verb="asset.tag.added",
            asset_kind="document",
            asset_id=doc_b.id,
            payload={"label": "out-of-scope"},
        )
        body = admin_client.get(f"/api/assets/document/{doc_a.id}/activity").json()
        labels = [e["payload"].get("label") for e in body["entries"]]
        assert "in-scope" in labels
        assert "out-of-scope" not in labels

    def test_kind_scoping(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Event with the SAME asset_id but a different asset_kind must
        # not match — UUID collisions between kinds are possible
        # (separate tables).
        doc = _seed_doc(db_session, project)
        _event(
            db_session,
            project_id=project.id,
            verb="asset.tag.added",
            asset_kind="document",
            asset_id=doc.id,
            payload={"label": "doc-event"},
        )
        _event(
            db_session,
            project_id=project.id,
            verb="asset.tag.added",
            asset_kind="entity",
            asset_id=doc.id,  # same UUID, different kind
            payload={"label": "entity-event"},
        )
        body = admin_client.get(f"/api/assets/document/{doc.id}/activity").json()
        labels = [e["payload"].get("label") for e in body["entries"]]
        assert labels == ["doc-event"]

    def test_cursor_pagination(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        for i in range(3):
            _event(
                db_session,
                project_id=project.id,
                verb=f"p.{i:02d}",
                asset_kind="document",
                asset_id=doc.id,
            )
        first = admin_client.get(f"/api/assets/document/{doc.id}/activity?limit=2").json()
        assert len(first["entries"]) == 2
        assert first["next_cursor"] is not None
        second = admin_client.get(
            f"/api/assets/document/{doc.id}/activity?limit=2&cursor={first['next_cursor']}"
        ).json()
        assert len(second["entries"]) == 1
        assert second["next_cursor"] is None

    def test_unknown_kind_is_422(
        self,
        admin_client: TestClient,
    ) -> None:
        # AssetKind is a string enum — an invalid kind fails at FastAPI's
        # path parsing with 422 before reaching the handler.
        res = admin_client.get(f"/api/assets/bogus/{uuid.uuid4()}/activity")
        assert res.status_code == 422
