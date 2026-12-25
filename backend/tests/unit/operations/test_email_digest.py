"""Tests for the email digest worker + pref helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    DigestMessage,
    create_subscription,
    dispatch_email_digests,
    dispatch_event_now,
    get_digest_pref,
    upsert_digest_pref,
)
from backend.modules.notifications.email import (
    _cadence_is_due,
    _compose_digest,
    _format_row,
)
from backend.tests.support.notification_fixtures import notification_reader_membership  # noqa: F401

pytestmark = pytest.mark.unit


@dataclass
class FakeSender:
    """EmailSender double. Records every send + optionally raises."""

    raise_exc: Optional[Exception] = None
    sent: list[DigestMessage] = field(default_factory=list)

    def __call__(self, message: DigestMessage) -> None:
        if self.raise_exc is not None:
            raise self.raise_exc
        self.sent.append(message)


def _emit_email_notification(
    db_session: Session,
    project: Project,
    recipient: User,
    actor: User,
    verb: str = "asset.tag.added",
) -> Notification:
    """Seed one delivery=email notification for recipient."""
    # Idempotent subscription — fine if this is called multiple
    # times for the same user.
    create_subscription(
        db_session,
        user_id=recipient.id,
        project_id=project.id,
        delivery="email",
    )
    ev = DomainEvent(
        verb=verb,
        project_id=project.id,
        actor_id=actor.id,
        asset_kind="document",
        payload={"label": "L"},
    )
    db_session.add(ev)
    db_session.commit()
    db_session.refresh(ev)
    dispatch_event_now(db_session, ev)
    db_session.commit()
    # Retrieve the notification we just produced.
    return list(
        db_session.scalars(
            select(Notification).where(
                Notification.delivery == "email",
                Notification.event_id == ev.id,
            )
        )
    )[0]


class TestCadenceDueHelper:
    def test_off_never_due(self) -> None:
        now = datetime.now(timezone.utc)
        assert _cadence_is_due("off", None, now) is False
        assert _cadence_is_due("off", now - timedelta(days=30), now) is False

    def test_null_last_sent_is_due(self) -> None:
        now = datetime.now(timezone.utc)
        assert _cadence_is_due("daily", None, now) is True
        assert _cadence_is_due("weekly", None, now) is True

    def test_daily_cadence(self) -> None:
        now = datetime.now(timezone.utc)
        # 23 hours ago — interval is 23h so it's due.
        assert _cadence_is_due("daily", now - timedelta(hours=23), now) is True
        # 10 hours ago — not due.
        assert _cadence_is_due("daily", now - timedelta(hours=10), now) is False

    def test_weekly_cadence(self) -> None:
        now = datetime.now(timezone.utc)
        assert _cadence_is_due("weekly", now - timedelta(days=7), now) is True
        assert _cadence_is_due("weekly", now - timedelta(days=3), now) is False

    def test_unknown_cadence_never_due(self) -> None:
        now = datetime.now(timezone.utc)
        assert _cadence_is_due("biennial", None, now) is False


class TestFormatRow:
    def test_verb_shapes(self, db_session: Session, project: Project) -> None:
        # Mirror of the Slack format test — picks on each verb family
        # so regressions to the fallback path are caught.
        for verb, marker in {
            "project.created": "Project created",
            "asset.tag.added": "Tag",
            "glossary.term.approved": "Glossary term",
            "unknown.verb.x": "unknown.verb.x",
        }.items():
            ev = DomainEvent(
                verb=verb,
                project_id=project.id,
                payload={"name": "n", "label": "L", "term": "T"},
            )
            assert marker in _format_row(ev)


class TestComposeDigest:
    def test_subject_pluralization(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        one = _emit_email_notification(db_session, project, normal_user, admin_user)
        msg = _compose_digest(normal_user, [one])
        assert "1 new update" in msg.subject
        two_a = _emit_email_notification(db_session, project, normal_user, admin_user, verb="p.a")
        two_b = _emit_email_notification(db_session, project, normal_user, admin_user, verb="p.b")
        msg2 = _compose_digest(normal_user, [two_a, two_b])
        assert "2 new updates" in msg2.subject

    def test_body_contains_each_row(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        notif = _emit_email_notification(db_session, project, normal_user, admin_user)
        # Rendered from the notification alone: its event may be purged.
        db_session.delete(db_session.get(DomainEvent, notif.event_id))
        db_session.flush()
        msg = _compose_digest(normal_user, [notif])
        assert "Tag 'L' added to document" in msg.body

    def test_to_email_is_recipient(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        notif = _emit_email_notification(db_session, project, normal_user, admin_user)
        msg = _compose_digest(normal_user, [notif])
        assert msg.to_email == normal_user.email


class TestPrefCRUD:
    def test_upsert_validates_cadence(self, db_session: Session, normal_user: User) -> None:
        with pytest.raises(ValueError):
            upsert_digest_pref(
                db_session,
                user_id=normal_user.id,
                cadence="monthly",
            )

    def test_upsert_idempotent(self, db_session: Session, normal_user: User) -> None:
        a = upsert_digest_pref(db_session, user_id=normal_user.id, cadence="daily")
        db_session.commit()
        b = upsert_digest_pref(db_session, user_id=normal_user.id, cadence="weekly")
        db_session.commit()
        assert a.id == b.id
        assert b.cadence == "weekly"


class TestDispatchDigest:
    def test_sends_when_due_and_has_items(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        upsert_digest_pref(db_session, user_id=normal_user.id, cadence="daily")
        notif = _emit_email_notification(db_session, project, normal_user, admin_user)
        db_session.commit()
        sender = FakeSender()
        result = dispatch_email_digests(db_session, sender=sender)
        assert result.sent == 1
        assert result.skipped_empty == 0
        assert result.failed == 0
        assert len(sender.sent) == 1
        msg = sender.sent[0]
        assert msg.to_email == normal_user.email
        # Notification row stamped sent_at.
        db_session.expire(notif)
        db_session.refresh(notif)
        assert notif.sent_at is not None
        # Pref row stamped last_sent_at.
        pref = get_digest_pref(db_session, normal_user.id)
        assert pref is not None
        assert pref.last_sent_at is not None
        assert pref.last_error is None

    def test_skips_users_not_due(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        # Sent 1 hour ago — daily cadence isn't due (23h interval).
        now = datetime.now(timezone.utc)
        pref = upsert_digest_pref(db_session, user_id=normal_user.id, cadence="daily")
        pref.last_sent_at = now - timedelta(hours=1)
        db_session.add(pref)
        _emit_email_notification(db_session, project, normal_user, admin_user)
        db_session.commit()
        sender = FakeSender()
        result = dispatch_email_digests(db_session, sender=sender, now=now)
        assert result.sent == 0
        assert result.skipped_not_due == 1
        assert sender.sent == []

    def test_due_but_empty_stamps_anyway(
        self,
        db_session: Session,
        normal_user: User,
    ) -> None:
        # Opted in but no unsent email notifications. Must stamp
        # last_sent_at so we don't tight-loop on empty inboxes.
        upsert_digest_pref(db_session, user_id=normal_user.id, cadence="daily")
        db_session.commit()
        sender = FakeSender()
        result = dispatch_email_digests(db_session, sender=sender)
        assert result.sent == 0
        assert result.skipped_empty == 1
        assert sender.sent == []
        pref = get_digest_pref(db_session, normal_user.id)
        assert pref is not None
        assert pref.last_sent_at is not None

    def test_test_mode_short_circuits_send(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        upsert_digest_pref(
            db_session,
            user_id=normal_user.id,
            cadence="daily",
            test_mode=True,
        )
        notif = _emit_email_notification(db_session, project, normal_user, admin_user)
        db_session.commit()
        sender = FakeSender(raise_exc=AssertionError("must not be called in test_mode"))
        result = dispatch_email_digests(db_session, sender=sender)
        assert result.sent == 1
        assert sender.sent == []
        # Notification still stamped — test_mode is about skipping
        # the SMTP send, not about skipping downstream state.
        db_session.expire(notif)
        db_session.refresh(notif)
        assert notif.sent_at is not None

    def test_send_failure_isolated_to_user(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        # One user's broken mailbox shouldn't kill the whole batch
        # — their last_error is recorded + result.failed counts up
        # but the transaction still commits.
        upsert_digest_pref(db_session, user_id=normal_user.id, cadence="daily")
        notif = _emit_email_notification(db_session, project, normal_user, admin_user)
        db_session.commit()
        sender = FakeSender(raise_exc=ConnectionError("smtp down"))
        result = dispatch_email_digests(db_session, sender=sender)
        assert result.sent == 0
        assert result.failed == 1
        pref = get_digest_pref(db_session, normal_user.id)
        assert pref is not None
        assert pref.last_error is not None
        assert "smtp down" in pref.last_error
        # On failure, notification row stays unsent so the next
        # successful tick picks it up.
        db_session.expire(notif)
        db_session.refresh(notif)
        assert notif.sent_at is None
        # last_sent_at NOT stamped — cadence stays due.
        assert pref.last_sent_at is None

    def test_off_cadence_excluded(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        upsert_digest_pref(db_session, user_id=normal_user.id, cadence="off")
        _emit_email_notification(db_session, project, normal_user, admin_user)
        db_session.commit()
        sender = FakeSender()
        result = dispatch_email_digests(db_session, sender=sender)
        assert result.sent == 0
        assert result.skipped_empty == 0
        # Off-cadence users aren't even counted as due/not-due; the
        # pref filter drops them before the loop.
        assert sender.sent == []

    def test_no_prefs_is_zero(self, db_session: Session) -> None:
        # No opted-in users → immediate noop without error.
        result = dispatch_email_digests(db_session, sender=FakeSender())
        assert result == type(result)(sent=0, skipped_empty=0, skipped_not_due=0, failed=0)
