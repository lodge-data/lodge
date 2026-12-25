"""Integration tests for GET /api/projects/{pid}/activity.

The reader's own unit tests (test_activity.py) cover filtering,
cursor pagination, and the clamp. This suite covers the HTTP
contract: auth gate, project-scoping, cursor round-trip, and that
the verb/payload/actor shape matches what the reader returned.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member

pytestmark = pytest.mark.integration


def _event(
    db_session: Session,
    *,
    project_id: uuid.UUID,
    verb: str,
    emitted_at: datetime | None = None,
    actor_id: uuid.UUID | None = None,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
    payload: dict | None = None,
) -> DomainEvent:
    ev = DomainEvent(
        verb=verb,
        project_id=project_id,
        actor_id=actor_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        payload=payload or {},
    )
    if emitted_at is not None:
        ev.emitted_at = emitted_at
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
        _event(db_session, project_id=project.id, verb="project.created")
        res = admin_client.get(f"/api/projects/{project.id}/activity")
        assert res.status_code == 200
        body = res.json()
        assert len(body["entries"]) == 1
        assert body["entries"][0]["verb"] == "project.created"

    def test_non_member_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        _event(db_session, project_id=project.id, verb="project.created")
        res = user_client.get(f"/api/projects/{project.id}/activity")
        assert res.status_code == 404

    def test_viewer_member_can_read(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Viewer is the weakest role — the feed still opens. Above this
        # role, access is strictly wider, so if viewer passes, so does
        # editor/admin by construction.
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        _event(db_session, project_id=project.id, verb="project.created")
        res = user_client.get(f"/api/projects/{project.id}/activity")
        assert res.status_code == 200
        assert len(res.json()["entries"]) == 1

    def test_missing_project_is_404_for_non_sysadmin(
        self,
        user_client: TestClient,
    ) -> None:
        # A non-sysadmin with no effective role on a nonexistent project
        # gets 404 — the anti-enumeration contract. Sysadmins short-
        # circuit to "admin" in effective_role and get 200 with an
        # empty feed, which is fine because they already know every
        # project in the tenant.
        res = user_client.get(f"/api/projects/{uuid.uuid4()}/activity")
        assert res.status_code == 404


class TestFeed:
    def test_project_scoping(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        other = Project(id=uuid.uuid4(), name="Other", description="", owner_id=admin_user.id)
        db_session.add(other)
        db_session.commit()
        _event(db_session, project_id=project.id, verb="x.in-scope")
        _event(db_session, project_id=other.id, verb="x.out-of-scope")
        body = admin_client.get(f"/api/projects/{project.id}/activity").json()
        verbs = {e["verb"] for e in body["entries"]}
        assert "x.in-scope" in verbs
        assert "x.out-of-scope" not in verbs

    def test_newest_first_ordering(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        now = datetime.now(timezone.utc)
        _event(
            db_session,
            project_id=project.id,
            verb="a.old",
            emitted_at=now - timedelta(minutes=10),
        )
        _event(
            db_session,
            project_id=project.id,
            verb="a.new",
            emitted_at=now,
        )
        verbs = [
            e["verb"]
            for e in admin_client.get(f"/api/projects/{project.id}/activity").json()["entries"]
            if e["verb"].startswith("a.")
        ]
        assert verbs == ["a.new", "a.old"]

    def test_cursor_pagination_roundtrip(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        base = datetime.now(timezone.utc)
        for i in range(4):
            _event(
                db_session,
                project_id=project.id,
                verb=f"p.{i:02d}",
                emitted_at=base + timedelta(seconds=i),
            )
        first = admin_client.get(f"/api/projects/{project.id}/activity?limit=2").json()
        assert [e["verb"] for e in first["entries"]] == ["p.03", "p.02"]
        assert first["next_cursor"] is not None
        second = admin_client.get(
            f"/api/projects/{project.id}/activity?limit=2&cursor={first['next_cursor']}"
        ).json()
        assert [e["verb"] for e in second["entries"]] == ["p.01", "p.00"]
        assert second["next_cursor"] is None

    def test_limit_out_of_range_is_422(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/activity?limit=0")
        assert res.status_code == 422
        res = admin_client.get(f"/api/projects/{project.id}/activity?limit=10000")
        assert res.status_code == 422

    def test_payload_and_actor_preserved(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        document = Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Tagged memo",
            source_path="/activity/tagged-memo",
        )
        db_session.add(document)
        db_session.commit()
        asset_id = document.id
        _event(
            db_session,
            project_id=project.id,
            verb="asset.tag.added",
            actor_id=admin_user.id,
            asset_kind="document",
            asset_id=asset_id,
            payload={"label": "urgent", "color": None},
        )
        body = admin_client.get(f"/api/projects/{project.id}/activity").json()
        entry = body["entries"][0]
        assert entry["verb"] == "asset.tag.added"
        assert entry["actor_id"] == str(admin_user.id)
        assert entry["asset_kind"] == "document"
        assert entry["asset_id"] == str(asset_id)
        assert entry["payload"] == {"label": "urgent", "color": None}
