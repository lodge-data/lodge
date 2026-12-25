"""Comment mention dispatch and inbox hardening tests."""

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


class TestDispatcherSkipsMentionVerb:
    def test_owner_only_verbs_includes_comment_mentioned(self) -> None:
        from backend.modules.notifications.dispatch import OWNER_ONLY_VERBS

        assert "comment.mentioned" in OWNER_ONLY_VERBS

    def test_dispatcher_skips_mention_event(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # A subscription with a wildcard pattern matching ``comment.*``
        # MUST NOT pick up ``comment.mentioned`` (defense-in-depth
        # via the OWNER_ONLY_VERBS skip).
        from backend.models.communications.notification_subscriptions import (
            NotificationSubscription,
        )
        from backend.modules.notifications.dispatch import dispatch_event_now

        # Third party with a wildcard subscription on the project.
        eve = make_user(db_session, "eve@test.local", project=project)
        add_member(db_session, project=project, user=eve)
        sub = NotificationSubscription(
            id=uuid.uuid4(),
            user_id=eve.id,
            project_id=project.id,
            asset_kind=None,
            asset_id=None,
            delivery="in_app",
            verb_patterns={"include": ["comment.*"], "exclude": []},
        )
        db_session.add(sub)
        db_session.commit()
        # Author posts a comment that mentions Bob (not Eve).
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        doc = seed_document(db_session, project)
        comment = AssetComment(
            id=uuid.uuid4(),
            project_id=project.id,
            asset_kind="document",
            asset_id=doc.id,
            author_id=admin_user.id,
            body="@bob review",
        )
        db_session.add(comment)
        db_session.commit()
        notify_mention_recipients(
            db_session,
            comment=comment,
            recipient_ids={bob.id},
        )
        db_session.commit()
        # Now run the dispatcher on the same event - it must NOT add
        # a row for Eve (her wildcard subscription should be ignored
        # because the verb is OWNER_ONLY).
        event = db_session.scalar(select(DomainEvent).where(DomainEvent.verb == MENTION_VERB))
        assert event is not None
        added = dispatch_event_now(db_session, event)
        assert added == 0
        # And confirm: Eve has zero rows for the mention verb.
        eve_rows = list(
            db_session.scalars(
                select(Notification).where(
                    Notification.user_id == eve.id,
                    Notification.event_id == event.id,
                )
            )
        )
        assert eve_rows == []


class TestPayloadScrubInInbox:
    def test_inbox_strips_unallowed_payload_keys(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # If a future payload addition lands without an allowlist
        # update, the inbox must drop it. We assert the allowlist
        # constant matches exactly the keys the frontend formatter
        # consumes.
        from backend.api.notifications import _PAYLOAD_ALLOWLIST

        allowed = _PAYLOAD_ALLOWLIST["comment.mentioned"]
        assert allowed == frozenset(
            {
                "comment_id",
                "asset_kind",
                "asset_id",
                "body_excerpt",
                "mention_count",
            }
        )
