"""Integration tests for per-user notification preferences."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.asset_comments import (
    asset_router as asset_comments_asset_router,
)
from backend.api.asset_comments import (
    project_mentionable_router,
)
from backend.api.deps import set_session_factory
from backend.api.user.notification_preferences import (
    router as user_notification_preferences_router,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.local import hash_password
from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.comments.mentions import (
    MENTION_VERB,
    list_mentionable_users,
    resolve_mentions_to_users,
)
from backend.modules.comments.preferences import (
    NotificationPreferenceAccessDeniedError,
    NotificationPreferences,
    get_user_notification_preferences,
    set_user_notification_preferences,
)
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import join_organization

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_user(session: Session, email: str, *, is_admin: bool = False) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@", 1)[0],
        hashed_password=hash_password("password"),
        is_active=True,
        is_admin=is_admin,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _add_member(session: Session, *, project: Project, user: User, role: str = "viewer") -> None:
    join_organization(session, user, project.tenant_id)
    session.add(
        ProjectMember(
            id=uuid.uuid4(),
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key=role, tenant_id=project.tenant_id),
            added_by=project.owner_id,
        )
    )
    session.commit()


def _seed_document(session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="prefs-test-doc",
        source_path="/prefs/test/doc",
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(user_notification_preferences_router, prefix="/api")
    app.include_router(asset_comments_asset_router, prefix="/api")
    app.include_router(project_mentionable_router, prefix="/api")
    from backend.api.auth import get_current_user

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.display_name,
            is_admin=authed_user.is_admin,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    return app


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestService:
    def test_default_is_opted_in(self, db_session: Session, admin_user: User) -> None:
        prefs = get_user_notification_preferences(db_session, user_id=admin_user.id)
        assert prefs.mention_notifications_enabled is True

    def test_set_opt_out(self, db_session: Session, admin_user: User) -> None:
        out = set_user_notification_preferences(
            db_session,
            user_id=admin_user.id,
            prefs=NotificationPreferences(mention_notifications_enabled=False),
        )
        db_session.commit()
        assert out.mention_notifications_enabled is False
        # Re-read to confirm persistence.
        again = get_user_notification_preferences(db_session, user_id=admin_user.id)
        assert again.mention_notifications_enabled is False

    def test_set_opt_back_in(self, db_session: Session, admin_user: User) -> None:
        set_user_notification_preferences(
            db_session,
            user_id=admin_user.id,
            prefs=NotificationPreferences(mention_notifications_enabled=False),
        )
        db_session.commit()
        set_user_notification_preferences(
            db_session,
            user_id=admin_user.id,
            prefs=NotificationPreferences(mention_notifications_enabled=True),
        )
        db_session.commit()
        again = get_user_notification_preferences(db_session, user_id=admin_user.id)
        assert again.mention_notifications_enabled is True

    def test_get_missing_user_404_shape(self, db_session: Session) -> None:
        with pytest.raises(LookupError):
            get_user_notification_preferences(db_session, user_id=uuid.uuid4())

    def test_set_missing_user_404_shape(self, db_session: Session) -> None:
        with pytest.raises(LookupError):
            set_user_notification_preferences(
                db_session,
                user_id=uuid.uuid4(),
                prefs=NotificationPreferences(),
            )

    def test_inactive_user_cannot_set(self, db_session: Session, admin_user: User) -> None:
        admin_user.is_active = False
        db_session.add(admin_user)
        db_session.commit()
        with pytest.raises(NotificationPreferenceAccessDeniedError):
            set_user_notification_preferences(
                db_session,
                user_id=admin_user.id,
                prefs=NotificationPreferences(mention_notifications_enabled=False),
            )


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_get_returns_default(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get("/api/users/me/notification-preferences")
        assert resp.status_code == 200
        assert resp.json() == {
            "mention_notifications_enabled": True,
            "muted_categories": [],
            "muted_events": [],
        }

    def test_patch_round_trip(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.patch(
            "/api/users/me/notification-preferences",
            json={"mention_notifications_enabled": False},
        )
        assert resp.status_code == 200
        assert resp.json() == {
            "mention_notifications_enabled": False,
            "muted_categories": [],
            "muted_events": [],
        }
        # Confirm GET reflects the new state.
        get_resp = client.get("/api/users/me/notification-preferences")
        assert get_resp.json() == {
            "mention_notifications_enabled": False,
            "muted_categories": [],
            "muted_events": [],
        }

    def test_patch_invalid_body_422(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.patch(
            "/api/users/me/notification-preferences",
            json={"mention_notifications_enabled": "not-a-bool"},
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# End-to-end: opt-out actually filters mentions
# ---------------------------------------------------------------------------


class TestOptOutFiltersMentions:
    def test_opted_out_user_not_resolved(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        # Bob opts out.
        set_user_notification_preferences(
            db_session,
            user_id=bob.id,
            prefs=NotificationPreferences(mention_notifications_enabled=False),
        )
        db_session.commit()
        recipients = resolve_mentions_to_users(
            db_session,
            body="@bob ping",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert recipients == set()

    def test_opted_out_user_invisible_in_picker(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        set_user_notification_preferences(
            db_session,
            user_id=bob.id,
            prefs=NotificationPreferences(mention_notifications_enabled=False),
        )
        db_session.commit()
        rows = list_mentionable_users(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        # Bob must not surface in the autocomplete picker — if he can't
        # be mentioned, the picker shouldn't tease that he can.
        assert bob.id not in {r.user_id for r in rows}

    def test_opted_out_user_re_opted_in_resolves(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        set_user_notification_preferences(
            db_session,
            user_id=bob.id,
            prefs=NotificationPreferences(mention_notifications_enabled=False),
        )
        db_session.commit()
        # Re-opt-in.
        set_user_notification_preferences(
            db_session,
            user_id=bob.id,
            prefs=NotificationPreferences(mention_notifications_enabled=True),
        )
        db_session.commit()
        recipients = resolve_mentions_to_users(
            db_session,
            body="@bob ping",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert recipients == {bob.id}

    def test_direct_notify_call_strips_opted_out_user(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Defense-in-depth regression: ``notify_mention_recipients``
        # is the dispatch boundary. Even when a caller bypasses
        # ``resolve_tokens_to_users`` and hands in a recipient set
        # directly (future bulk-import / webhook paths), the opt-out
        # MUST still be honored. This guards against the gap where
        # the resolver filters but the dispatcher doesn't.
        from backend.models.assets.comments import AssetComment
        from backend.modules.comments.mentions import notify_mention_recipients

        bob = _make_user(db_session, "bob@test.local")
        carol = _make_user(db_session, "carol@test.local")
        _add_member(db_session, project=project, user=bob)
        _add_member(db_session, project=project, user=carol)
        # Bob opts out, Carol stays opted in.
        set_user_notification_preferences(
            db_session,
            user_id=bob.id,
            prefs=NotificationPreferences(mention_notifications_enabled=False),
        )
        db_session.commit()
        doc = _seed_document(db_session, project)
        comment = AssetComment(
            id=uuid.uuid4(),
            project_id=project.id,
            asset_kind="document",
            asset_id=doc.id,
            author_id=admin_user.id,
            body="hand-built recipients test",
        )
        db_session.add(comment)
        db_session.commit()
        # Hand-built recipient set including the opted-out user.
        added = notify_mention_recipients(
            db_session,
            comment=comment,
            recipient_ids={bob.id, carol.id},
        )
        db_session.commit()
        # Only Carol got a row; Bob's opt-out was honored at the
        # dispatch boundary, not just the resolver.
        assert added == 1
        bob_notifs = list(
            db_session.scalars(select(Notification).where(Notification.user_id == bob.id))
        )
        carol_notifs = list(
            db_session.scalars(select(Notification).where(Notification.user_id == carol.id))
        )
        assert bob_notifs == []
        assert len(carol_notifs) == 1

    def test_direct_notify_call_all_opted_out_emits_nothing(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # When every recipient has opted out, the function must
        # short-circuit BEFORE creating a DomainEvent — otherwise we
        # land an empty event with mention_count=0.
        from backend.models.assets.comments import AssetComment
        from backend.modules.comments.mentions import notify_mention_recipients

        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        set_user_notification_preferences(
            db_session,
            user_id=bob.id,
            prefs=NotificationPreferences(mention_notifications_enabled=False),
        )
        db_session.commit()
        doc = _seed_document(db_session, project)
        comment = AssetComment(
            id=uuid.uuid4(),
            project_id=project.id,
            asset_kind="document",
            asset_id=doc.id,
            author_id=admin_user.id,
            body="all opted out",
        )
        db_session.add(comment)
        db_session.commit()
        added = notify_mention_recipients(
            db_session,
            comment=comment,
            recipient_ids={bob.id},
        )
        db_session.commit()
        assert added == 0
        events = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == MENTION_VERB))
        )
        assert events == []

    def test_endpoint_post_comment_no_notification_for_opted_out(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Real end-to-end: post a comment via HTTP that mentions Bob,
        # who has opted out. No notification row should be created.
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        set_user_notification_preferences(
            db_session,
            user_id=bob.id,
            prefs=NotificationPreferences(mention_notifications_enabled=False),
        )
        db_session.commit()
        doc = _seed_document(db_session, project)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "hey @bob review"},
        )
        assert resp.status_code == 201
        # No mention DomainEvent emitted (zero recipients short-circuits).
        events = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == MENTION_VERB))
        )
        assert events == []
        # No Notification row for Bob with that verb.
        bob_notifs = list(
            db_session.scalars(select(Notification).where(Notification.user_id == bob.id))
        )
        assert bob_notifs == []
