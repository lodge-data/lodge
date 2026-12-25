"""Comment mention API integration tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.comments.mentions import MENTION_VERB
from backend.tests.integration.apps.comment_mentions_test_helpers import (
    add_member,
    bind_session,
    count_notifications,
    make_app,
    make_user,
    seed_document,
)
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_record

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


class TestPostCommentMentions:
    def test_mention_notifies_member(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "hey @bob review pls"},
        )
        assert resp.status_code == 201
        assert count_notifications(db_session, user_id=bob.id, verb=MENTION_VERB) == 1
        # Author never gets paged for their own comment.
        assert count_notifications(db_session, user_id=admin_user.id, verb=MENTION_VERB) == 0

    def test_no_mention_emits_nothing(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "plain comment, no pings"},
        )
        assert resp.status_code == 201
        events = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == MENTION_VERB))
        )
        assert events == []

    def test_self_mention_no_notification(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Owner mentioning themselves via ``@admin``.
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "@admin note to self"},
        )
        assert resp.status_code == 201
        assert count_notifications(db_session, user_id=admin_user.id, verb=MENTION_VERB) == 0

    def test_mention_of_member_who_cannot_read_the_asset_is_silent(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        doc = seed_document(db_session, project)
        defined = define_dimension(db_session, project, "team", ["staff"])
        restrict_record(db_session, defined, "documents", doc.id, "staff")
        grant_principal(db_session, defined, AccessPrincipal("user", str(admin_user.id)), "staff")
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))

        resp = client.post(f"/api/assets/document/{doc.id}/comments", json={"body": "@bob look"})
        assert resp.status_code == 201, resp.text
        assert count_notifications(db_session, user_id=bob.id, verb=MENTION_VERB) == 0

        grant_principal(db_session, defined, AccessPrincipal("user", str(bob.id)), "staff")
        db_session.commit()
        resp = client.post(f"/api/assets/document/{doc.id}/comments", json={"body": "@bob now"})
        assert resp.status_code == 201, resp.text
        assert count_notifications(db_session, user_id=bob.id, verb=MENTION_VERB) == 1

    def test_mention_outsider_silent(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        outsider = make_user(db_session, "ghost@test.local", project=project)
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "@ghost outside the project"},
        )
        assert resp.status_code == 201
        # Outsider must not get a notification - they're not in the
        # project. This is the cross-project leak guard.
        assert count_notifications(db_session, user_id=outsider.id, verb=MENTION_VERB) == 0


class TestEditCommentMentions:
    def test_edit_only_notifies_new_mentions(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        carol = make_user(db_session, "carol@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        add_member(db_session, project=project, user=carol)
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        # Initial post mentions Bob.
        post = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "hey @bob"},
        )
        assert post.status_code == 201
        comment_id = post.json()["id"]
        assert count_notifications(db_session, user_id=bob.id, verb=MENTION_VERB) == 1
        assert count_notifications(db_session, user_id=carol.id, verb=MENTION_VERB) == 0
        # Edit adds Carol but keeps Bob.
        patch = client.patch(
            f"/api/comments/{comment_id}",
            json={"body": "hey @bob and @carol"},
        )
        assert patch.status_code == 200
        # Bob's count unchanged - re-mention does not re-page.
        assert count_notifications(db_session, user_id=bob.id, verb=MENTION_VERB) == 1
        # Carol now paged exactly once.
        assert count_notifications(db_session, user_id=carol.id, verb=MENTION_VERB) == 1

    def test_edit_drops_mention_no_new_notif(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        post = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "@bob first"},
        )
        comment_id = post.json()["id"]
        # Removing Bob from the body should not fire any notification.
        client.patch(
            f"/api/comments/{comment_id}",
            json={"body": "no mention now"},
        )
        # Still exactly one notification from the initial post.
        assert count_notifications(db_session, user_id=bob.id, verb=MENTION_VERB) == 1
