"""Unit tests for ``mark_all_read``."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    create_subscription,
    list_inbox,
    mark_all_read,
    mark_read,
)
from backend.modules.notifications import dispatch_recent_events as dispatch
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import join_organization
from backend.tests.support.pipeline_actors import as_pipeline_worker

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]

# The scheduled sweep runs as a system worker.
dispatch_recent_events = as_pipeline_worker(dispatch)


def _open_project_to(db_session: Session, project: Project, user: User) -> None:
    """Subscribers hear only about projects they can open."""
    join_organization(db_session, user, project.tenant_id)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id),
            added_by=project.owner_id,
        )
    )
    db_session.commit()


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
    project: Project,
    verb: str,
    emitted_at: datetime | None = None,
) -> DomainEvent:
    ev = DomainEvent(
        verb=verb,
        project_id=project.id,
        tenant_id=project.tenant_id,
        payload={},
    )
    if emitted_at is not None:
        ev.emitted_at = emitted_at
    db_session.add(ev)
    db_session.commit()
    db_session.refresh(ev)
    return ev


def _seed_inbox(
    db_session: Session,
    *,
    project: Project,
    user: User,
    count: int,
) -> None:
    """Create ``count`` in_app notification rows for ``user``."""
    _open_project_to(db_session, project, user)
    create_subscription(
        db_session,
        user_id=user.id,
        project_id=project.id,
        delivery="in_app",
    )
    for i in range(count):
        _emit(db_session, project=project, verb=f"p.{i}")
    dispatch_recent_events(db_session)


class TestMarkAllRead:
    def test_marks_all_unread_in_app(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_inbox(db_session, project=project, user=normal_user, count=5)
        # Sanity: 5 unread.
        inbox = list_inbox(db_session, normal_user.id)
        assert len(inbox) == 5
        assert all(n.read_at is None for n in inbox)
        updated = mark_all_read(db_session, normal_user.id)
        db_session.commit()
        assert updated == 5
        refreshed = list_inbox(db_session, normal_user.id)
        assert all(n.read_at is not None for n in refreshed)

    def test_skips_already_read(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_inbox(db_session, project=project, user=normal_user, count=3)
        first = list_inbox(db_session, normal_user.id)[0]
        mark_read(db_session, normal_user.id, [first.id])
        db_session.commit()
        # 2 still unread.
        updated = mark_all_read(db_session, normal_user.id)
        db_session.commit()
        assert updated == 2

    def test_user_isolation(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Two users, each with unread rows. mark_all_read for one
        # MUST NOT touch the other's rows. Don't pin an exact
        # count: the dispatcher's lookback-window semantics make
        # both subscribers receive each emitted event after both
        # subscriptions exist, so the intermediate counts vary.
        # The isolation invariant is what matters: other's rows
        # stay unread regardless.
        other = _make_user(db_session, "other@test.local")
        _seed_inbox(db_session, project=project, user=normal_user, count=2)
        _seed_inbox(db_session, project=project, user=other, count=3)
        normal_unread_before = sum(
            1 for n in list_inbox(db_session, normal_user.id) if n.read_at is None
        )
        updated = mark_all_read(db_session, normal_user.id)
        db_session.commit()
        # Returned count is everything the user had unread —
        # whatever the dispatcher built, this should match.
        assert updated == normal_unread_before
        # Other's rows untouched — the strict isolation contract.
        other_inbox = list_inbox(db_session, other.id)
        assert other_inbox  # non-empty (precondition for the test)
        assert all(n.read_at is None for n in other_inbox)

    def test_only_in_app_marked(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Subscribe via in_app + email + slack on the same project.
        # Only the in_app row's read_at should land — the email +
        # slack rows are audit artifacts, not inbox items.
        _open_project_to(db_session, project, normal_user)
        for delivery in ("in_app", "email", "slack"):
            create_subscription(
                db_session,
                user_id=normal_user.id,
                project_id=project.id,
                delivery=delivery,
            )
        _emit(db_session, project=project, verb="p.x")
        dispatch_recent_events(db_session)
        rows = list(db_session.scalars(select(Notification)))
        # 3 rows total — one per delivery.
        assert len(rows) == 3
        updated = mark_all_read(db_session, normal_user.id)
        db_session.commit()
        # Only the in_app row had its read_at stamped.
        assert updated == 1
        rows_after = list(db_session.scalars(select(Notification)))
        for r in rows_after:
            if r.delivery == "in_app":
                assert r.read_at is not None
            else:
                assert r.read_at is None

    def test_before_cutoff_filters_newer_rows(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Snapshot semantics: mark only rows delivered AT OR BEFORE
        # the cutoff. Newer rows (arrived between the user's render
        # and click) stay unread.
        _open_project_to(db_session, project, normal_user)
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        # Old event at T-10s.
        old_ev = _emit(
            db_session,
            project=project,
            verb="p.old",
            emitted_at=datetime.now(timezone.utc) - timedelta(seconds=10),
        )
        # Recent event "now" (delivered after the snapshot).
        new_ev = _emit(db_session, project=project, verb="p.new")
        dispatch_recent_events(db_session)
        # Snapshot the old delivery cutoff.
        rows = list(db_session.scalars(select(Notification)))
        old_row = next(r for r in rows if r.event_id == old_ev.id)
        new_row = next(r for r in rows if r.event_id == new_ev.id)
        # Cutoff strictly before the new row's delivered_at.
        cutoff = old_row.delivered_at + timedelta(microseconds=1)
        # Coerce to UTC if SQLite returned naive.
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=timezone.utc)
        # Pick the cutoff to be < new_row.delivered_at.
        new_delivered = new_row.delivered_at
        if new_delivered.tzinfo is None:
            new_delivered = new_delivered.replace(tzinfo=timezone.utc)
        assert cutoff < new_delivered, "test setup: cutoff must be before new row"
        updated = mark_all_read(db_session, normal_user.id, before=cutoff)
        db_session.commit()
        assert updated == 1
        # Re-read via list_inbox (the documented post-condition
        # contract for mark_all_read) rather than session.get —
        # the bulk UPDATE uses synchronize_session=False so the
        # identity map for the touched rows is stale until commit
        # invalidates it. expire_on_commit=True does the right
        # thing here, but the API contract says "re-read via
        # list_inbox / count_unread" so the test exercises that
        # path explicitly.
        inbox_after = list_inbox(db_session, normal_user.id)
        by_id = {n.id: n for n in inbox_after}
        assert by_id[old_row.id].read_at is not None
        assert by_id[new_row.id].read_at is None

    def test_empty_inbox_returns_zero(
        self,
        db_session: Session,
        normal_user: User,
    ) -> None:
        updated = mark_all_read(db_session, normal_user.id)
        db_session.commit()
        assert updated == 0

    def test_idempotent_second_call_zero(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_inbox(db_session, project=project, user=normal_user, count=3)
        first = mark_all_read(db_session, normal_user.id)
        db_session.commit()
        assert first == 3
        # Second call — nothing new to mark.
        second = mark_all_read(db_session, normal_user.id)
        db_session.commit()
        assert second == 0

    def test_unknown_user_id_returns_zero(self, db_session: Session) -> None:
        # A bad user_id doesn't leak (silent no-op, zero rows).
        updated = mark_all_read(db_session, uuid.uuid4())
        db_session.commit()
        assert updated == 0
