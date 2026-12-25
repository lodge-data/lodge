"""Tests for the activity-feed reader."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.activity import list_activity
from backend.modules.activity.service import ActivityCursor

pytestmark = pytest.mark.unit


def _event(
    db_session: Session,
    *,
    verb: str,
    project_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
    emitted_at: datetime | None = None,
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


class TestListActivity:
    def test_unfiltered_returns_newest_first(self, db_session: Session, project: Project) -> None:
        now = datetime.now(timezone.utc)
        # Write out of order; reader should sort by emitted_at DESC.
        _event(
            db_session,
            verb="a.first",
            project_id=project.id,
            emitted_at=now - timedelta(minutes=10),
        )
        _event(
            db_session,
            verb="a.second",
            project_id=project.id,
            emitted_at=now - timedelta(minutes=5),
        )
        _event(
            db_session,
            verb="a.third",
            project_id=project.id,
            emitted_at=now,
        )
        page = list_activity(db_session)
        verbs = [e.verb for e in page.entries if e.verb.startswith("a.")]
        assert verbs == ["a.third", "a.second", "a.first"]
        assert page.next_cursor is None

    def test_project_filter(self, db_session: Session, project: Project, admin_user) -> None:
        other = Project(
            id=uuid.uuid4(),
            name="Other",
            description="",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        _event(db_session, verb="b.a", project_id=project.id)
        _event(db_session, verb="b.b", project_id=other.id)
        page = list_activity(db_session, project_id=project.id)
        assert {e.verb for e in page.entries if e.verb.startswith("b.")} == {"b.a"}

    @pytest.mark.usefixtures("acting_admin")
    def test_asset_filter(self, db_session: Session, project: Project) -> None:
        documents = [
            Document(
                tenant_id=project.tenant_id,
                project_id=project.id,
                title=f"Notes {index}",
                source_path=f"uploads/notes-{index}.txt",
            )
            for index in range(2)
        ]
        db_session.add_all(documents)
        db_session.commit()
        asset_id, other_id = (document.id for document in documents)
        _event(
            db_session,
            verb="c.a",
            project_id=project.id,
            asset_kind="document",
            asset_id=asset_id,
        )
        _event(
            db_session,
            verb="c.b",
            project_id=project.id,
            asset_kind="document",
            asset_id=other_id,
        )
        page = list_activity(
            db_session,
            asset_kind="document",
            asset_id=asset_id,
        )
        assert {e.verb for e in page.entries if e.verb.startswith("c.")} == {"c.a"}

    def test_actor_filter(self, db_session: Session, admin_user, normal_user) -> None:
        _event(db_session, verb="d.a", actor_id=admin_user.id)
        _event(db_session, verb="d.b", actor_id=normal_user.id)
        page = list_activity(db_session, actor_id=admin_user.id)
        assert {e.verb for e in page.entries if e.verb.startswith("d.")} == {"d.a"}

    def test_pagination(self, db_session: Session, project: Project) -> None:
        base = datetime.now(timezone.utc)
        for i in range(5):
            _event(
                db_session,
                verb=f"p.{i:02d}",
                project_id=project.id,
                emitted_at=base + timedelta(seconds=i),
            )
        first = list_activity(db_session, project_id=project.id, limit=2)
        assert [e.verb for e in first.entries] == ["p.04", "p.03"]
        assert first.next_cursor is not None
        second = list_activity(
            db_session,
            project_id=project.id,
            limit=2,
            cursor=first.next_cursor,
        )
        assert [e.verb for e in second.entries] == ["p.02", "p.01"]
        assert second.next_cursor is not None
        third = list_activity(
            db_session,
            project_id=project.id,
            limit=2,
            cursor=second.next_cursor,
        )
        assert [e.verb for e in third.entries] == ["p.00"]
        assert third.next_cursor is None

    def test_actor_display_name_hydrated_from_users_join(
        self,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        """LEFT JOIN onto users surfaces the actor's display_name on
        each entry so the feed UI doesn't have to do an N+1 lookup.
        Mirrors the inbox feed's list_inbox_with_event JOIN."""
        _event(
            db_session,
            verb="actor.name.probe",
            project_id=project.id,
            actor_id=admin_user.id,
        )
        page = list_activity(db_session, project_id=project.id)
        match = next(e for e in page.entries if e.verb == "actor.name.probe")
        # admin_user fixture seeds display_name; assert non-null.
        assert match.actor_display_name is not None
        assert match.actor_display_name == admin_user.display_name
        # actor_id stays present for downstream consumers that need it.
        assert match.actor_id == admin_user.id

    def test_actor_display_name_null_for_system_event(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Events with actor_id=NULL (system-driven, e.g. scheduler
        ticks) flow through the LEFT JOIN with display_name=None
        rather than being excluded from the feed."""
        _event(
            db_session,
            verb="system.probe",
            project_id=project.id,
            actor_id=None,
        )
        page = list_activity(db_session, project_id=project.id)
        match = next(e for e in page.entries if e.verb == "system.probe")
        assert match.actor_id is None
        assert match.actor_display_name is None

    def test_owner_only_verbs_excluded_from_feed(
        self, db_session: Session, project: Project
    ) -> None:
        """Critical regression: ``saved_search.alert`` is the
        canonical owner-only verb. Its DomainEvent
        carries the owner's raw query + every matched asset's name
        in the payload. The activity feed is shared across project
        viewers, so leaking owner-only verbs into ``list_activity``
        would expose a saved-search owner's bookmarks + match list
        to every other project member."""
        _event(db_session, verb="saved_search.alert", project_id=project.id)
        _event(db_session, verb="asset.tag.added", project_id=project.id)
        page = list_activity(db_session, project_id=project.id)
        verbs = [e.verb for e in page.entries]
        assert "saved_search.alert" not in verbs
        assert "asset.tag.added" in verbs

    def test_limit_clamp(self, db_session: Session, project: Project) -> None:
        # Negative/zero clamps up to 1; huge value clamps to 200.
        # Just verify the clamp doesn't raise.
        list_activity(db_session, project_id=project.id, limit=0)
        list_activity(db_session, project_id=project.id, limit=10_000)

    def test_garbage_cursor_resets(self, db_session: Session, project: Project) -> None:
        _event(db_session, verb="g.a", project_id=project.id)
        # Tampered cursor: reader decodes None and returns from the top
        # rather than 500-ing.
        page = list_activity(
            db_session,
            project_id=project.id,
            cursor="definitely-not-base64-json",
        )
        assert any(e.verb == "g.a" for e in page.entries)

    def test_cursor_roundtrip(self) -> None:
        c = ActivityCursor(
            emitted_at=datetime(2026, 4, 18, 12, 0, tzinfo=timezone.utc),
            id=uuid.uuid4(),
        )
        decoded = ActivityCursor.decode(c.encode())
        assert decoded is not None
        assert decoded.emitted_at == c.emitted_at
        assert decoded.id == c.id
