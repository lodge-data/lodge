"""Comment mention notification fanout integration tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.comments import AssetComment
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.comments.mentions import MENTION_VERB, notify_mention_recipients
from backend.tests.integration.apps.comment_mentions_test_helpers import (
    add_member,
    make_user,
    seed_document,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


class TestNotifyMentionRecipients:
    def test_emits_event_and_notifications(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        carol = make_user(db_session, "carol@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        add_member(db_session, project=project, user=carol)
        doc = seed_document(db_session, project)
        comment = AssetComment(
            id=uuid.uuid4(),
            tenant_id=None,
            project_id=project.id,
            asset_kind="document",
            asset_id=doc.id,
            author_id=admin_user.id,
            body="hey @bob and @carol look at this",
        )
        db_session.add(comment)
        db_session.commit()
        notify_mention_recipients(
            db_session,
            comment=comment,
            recipient_ids={bob.id, carol.id},
        )
        db_session.commit()
        events = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == MENTION_VERB))
        )
        assert len(events) == 1
        notifications = list(
            db_session.scalars(select(Notification).where(Notification.event_id == events[0].id))
        )
        assert {n.user_id for n in notifications} == {bob.id, carol.id}
        assert all(n.delivery == "in_app" for n in notifications)

    def test_zero_recipients_emits_nothing(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        comment = AssetComment(
            id=uuid.uuid4(),
            project_id=project.id,
            asset_kind="document",
            asset_id=doc.id,
            author_id=admin_user.id,
            body="no @nobody mentioned",
        )
        db_session.add(comment)
        db_session.commit()
        notify_mention_recipients(
            db_session,
            comment=comment,
            recipient_ids=set(),
        )
        db_session.commit()
        events = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == MENTION_VERB))
        )
        assert events == []

    def test_payload_excerpt_capped(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        doc = seed_document(db_session, project)
        long_body = "@bob " + ("x" * 1000)
        comment = AssetComment(
            id=uuid.uuid4(),
            project_id=project.id,
            asset_kind="document",
            asset_id=doc.id,
            author_id=admin_user.id,
            body=long_body,
        )
        db_session.add(comment)
        db_session.commit()
        notify_mention_recipients(
            db_session,
            comment=comment,
            recipient_ids={bob.id},
        )
        db_session.commit()
        event = db_session.scalar(select(DomainEvent).where(DomainEvent.verb == MENTION_VERB))
        assert event is not None
        assert len(event.payload["body_excerpt"]) <= 256
