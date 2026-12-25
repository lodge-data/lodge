"""Tests for the notification dispatcher + inbox helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    create_subscription,
    dispatch_event_now,
    dispatch_recent_events,
    list_inbox,
    mark_read,
    pause_subscription,
)
from backend.tests.support.notification_fixtures import notification_reader_membership  # noqa: F401

pytestmark = pytest.mark.unit


def _make_user(db_session: Session, email: str) -> User:
    from backend.core.auth.local import hash_password

    u = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=False,
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


def _emit(
    db_session: Session,
    *,
    project_id: uuid.UUID,
    verb: str,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    emitted_at: datetime | None = None,
) -> DomainEvent:
    ev = DomainEvent(
        verb=verb,
        project_id=project_id,
        actor_id=actor_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        payload={},
    )
    if emitted_at is not None:
        ev.emitted_at = emitted_at
    db_session.add(ev)
    db_session.commit()
    db_session.refresh(ev)
    return ev


class TestDispatchEventNow:
    def test_creates_row_for_subscriber(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        ev = _emit(db_session, project_id=project.id, verb="asset.tag.added")
        inserted = dispatch_event_now(db_session, ev)
        db_session.commit()
        assert inserted == 1
        rows = list(db_session.scalars(select(Notification)))
        assert len(rows) == 1
        assert rows[0].event_id == ev.id
        assert rows[0].user_id == normal_user.id
        assert rows[0].delivery == "in_app"

    def test_idempotent_on_rerun(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        ev = _emit(db_session, project_id=project.id, verb="asset.tag.added")
        dispatch_event_now(db_session, ev)
        db_session.commit()
        second = dispatch_event_now(db_session, ev)
        db_session.commit()
        # ON CONFLICT DO NOTHING — the second call returns 0 rowcount.
        assert second == 0
        assert len(list(db_session.scalars(select(Notification)))) == 1

    def test_skips_actor_own_event(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # User subscribed to their own project. They do something —
        # don't notify them about their own action.
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        ev = _emit(
            db_session,
            project_id=project.id,
            verb="asset.tag.added",
            actor_id=normal_user.id,
        )
        inserted = dispatch_event_now(db_session, ev)
        db_session.commit()
        assert inserted == 0
        assert list(db_session.scalars(select(Notification))) == []

    def test_owner_only_verb_skipped_by_subscription_matcher(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        """saved_search.alert is the canonical owner-only verb — the
        alerts module writes a direct in_app row for the saved-search
        owner, so the subscription matcher MUST NOT fan out to other
        users' subscriptions even when their wildcard pattern matches.
        Regression guard against a leak where user B's wildcard
        ``saved_search.*`` subscription would notify them on user A's
        personal alerts."""
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
            verb_patterns={"include": ["saved_search.*"]},
        )
        ev = _emit(
            db_session,
            project_id=project.id,
            verb="saved_search.alert",
        )
        inserted = dispatch_event_now(db_session, ev)
        db_session.commit()
        assert inserted == 0
        assert list(db_session.scalars(select(Notification))) == []

    def test_paused_subscription_skipped(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        pause_subscription(db_session, sub.id)
        db_session.commit()
        ev = _emit(db_session, project_id=project.id, verb="asset.tag.added")
        inserted = dispatch_event_now(db_session, ev)
        db_session.commit()
        assert inserted == 0

    def test_null_project_event_skipped(self, db_session: Session, normal_user: User) -> None:
        # project.deleted carries project_id=NULL by design — no subs
        # can match a deleted project's id, and we skip dispatch
        # early rather than querying with NULL.
        ev = DomainEvent(
            verb="project.deleted",
            project_id=None,
            payload={"project_id": str(uuid.uuid4())},
        )
        db_session.add(ev)
        db_session.commit()
        db_session.refresh(ev)
        assert dispatch_event_now(db_session, ev) == 0

    def test_fans_out_to_all_matching_deliveries(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Same user, three channels, one event → three notification rows.
        for ch in ("in_app", "email", "slack"):
            create_subscription(
                db_session,
                user_id=normal_user.id,
                project_id=project.id,
                delivery=ch,
            )
        ev = _emit(db_session, project_id=project.id, verb="asset.tag.added")
        inserted = dispatch_event_now(db_session, ev)
        db_session.commit()
        assert inserted == 3
        rows = list(db_session.scalars(select(Notification)))
        assert {r.delivery for r in rows} == {"in_app", "email", "slack"}

    def test_verb_pattern_filter_applies(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
            verb_patterns={"include": ["project.*"]},
        )
        # asset.tag.added doesn't match "project.*" — skipped.
        ev = _emit(db_session, project_id=project.id, verb="asset.tag.added")
        assert dispatch_event_now(db_session, ev) == 0
        db_session.commit()
        # A reader-visible project rename matches — delivered.
        ev2 = _emit(db_session, project_id=project.id, verb="project.renamed")
        assert dispatch_event_now(db_session, ev2) == 1


class TestDispatchRecentEvents:
    def test_sweeps_lookback_window(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        now = datetime.now(timezone.utc)
        for i in range(3):
            _emit(
                db_session,
                project_id=project.id,
                verb=f"p.{i:02d}",
                emitted_at=now - timedelta(minutes=i),
            )
        stats = dispatch_recent_events(db_session)
        assert stats["events_scanned"] == 3
        assert stats["notifications_created"] == 3

    def test_drops_events_outside_lookback(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        now = datetime.now(timezone.utc)
        # Event 3 hours old — default lookback is 1h, so we shouldn't
        # see it.
        _emit(
            db_session,
            project_id=project.id,
            verb="p.stale",
            emitted_at=now - timedelta(hours=3),
        )
        # Fresh event — should dispatch.
        _emit(db_session, project_id=project.id, verb="p.fresh")
        stats = dispatch_recent_events(db_session)
        assert stats["events_scanned"] == 1
        assert stats["notifications_created"] == 1
        rows = list(db_session.scalars(select(Notification)))
        assert len(rows) == 1

    def test_idempotent_across_ticks(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        _emit(db_session, project_id=project.id, verb="p.a")
        dispatch_recent_events(db_session)
        a = list(db_session.scalars(select(Notification)))
        # Second tick — same events still visible, 0 new rows.
        stats = dispatch_recent_events(db_session)
        b = list(db_session.scalars(select(Notification)))
        assert stats["notifications_created"] == 0
        assert len(a) == len(b) == 1


class TestInbox:
    def test_lists_newest_first(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        ev1 = _emit(db_session, project_id=project.id, verb="p.a")
        dispatch_event_now(db_session, ev1)
        db_session.commit()
        ev2 = _emit(db_session, project_id=project.id, verb="p.b")
        dispatch_event_now(db_session, ev2)
        db_session.commit()
        inbox = list_inbox(db_session, normal_user.id)
        assert len(inbox) == 2
        # Newest first — ev2 delivered after ev1.
        assert inbox[0].event_id == ev2.id

    def test_unread_only_filter(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        _emit(db_session, project_id=project.id, verb="p.a")
        _emit(db_session, project_id=project.id, verb="p.b")
        dispatch_recent_events(db_session)
        inbox = list_inbox(db_session, normal_user.id)
        mark_read(db_session, normal_user.id, [inbox[0].id])
        db_session.commit()
        unread = list_inbox(db_session, normal_user.id, unread_only=True)
        assert len(unread) == 1
        assert unread[0].id != inbox[0].id

    def test_other_user_inbox_isolated(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        other = _make_user(db_session, "other-inbox@test.local")
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        _emit(db_session, project_id=project.id, verb="p.a")
        dispatch_recent_events(db_session)
        assert list_inbox(db_session, other.id) == []
        assert len(list_inbox(db_session, normal_user.id)) == 1

    def test_in_app_only_in_inbox(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Email/slack rows are audit + future-transport, not inbox.
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="email",
        )
        _emit(db_session, project_id=project.id, verb="p.a")
        dispatch_recent_events(db_session)
        assert list_inbox(db_session, normal_user.id) == []


class TestMarkRead:
    def test_marks_own_row(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        _emit(db_session, project_id=project.id, verb="p.a")
        dispatch_recent_events(db_session)
        inbox = list_inbox(db_session, normal_user.id)
        updated = mark_read(db_session, normal_user.id, [inbox[0].id])
        db_session.commit()
        assert updated == 1
        refreshed = list_inbox(db_session, normal_user.id)
        assert refreshed[0].read_at is not None

    def test_cannot_mark_other_users_row(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        other = _make_user(db_session, "other-mark@test.local")
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        _emit(db_session, project_id=project.id, verb="p.a")
        dispatch_recent_events(db_session)
        victim = list_inbox(db_session, normal_user.id)[0]
        # `other` tries to mark `normal_user`'s row read.
        updated = mark_read(db_session, other.id, [victim.id])
        db_session.commit()
        assert updated == 0
        # Row stays unread.
        refreshed = list_inbox(db_session, normal_user.id)
        assert refreshed[0].read_at is None

    def test_already_read_is_noop(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        _emit(db_session, project_id=project.id, verb="p.a")
        dispatch_recent_events(db_session)
        notif = list_inbox(db_session, normal_user.id)[0]
        mark_read(db_session, normal_user.id, [notif.id])
        db_session.commit()
        # Second mark_read call returns 0 — row already has read_at set.
        second = mark_read(db_session, normal_user.id, [notif.id])
        db_session.commit()
        assert second == 0

    def test_empty_list_short_circuits(self, db_session: Session, normal_user: User) -> None:
        assert mark_read(db_session, normal_user.id, []) == 0
