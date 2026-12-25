"""Tests for notification subscription create/update storage behavior."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.communications.notification_subscriptions import NotificationSubscription
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    DuplicateSubscriptionError,
    UnknownDeliveryError,
    create_subscription,
    list_user_subscriptions,
    update_subscription,
)

pytestmark = pytest.mark.unit


class TestCreate:
    def test_project_level(self, db_session: Session, project: Project, normal_user: User) -> None:
        row = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        assert row.asset_kind is None
        assert row.asset_id is None
        assert row.delivery == "in_app"
        assert row.paused_at is None

    def test_asset_level(self, db_session: Session, project: Project, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        row = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="email",
            asset_kind="document",
            asset_id=asset_id,
        )
        db_session.commit()
        assert row.asset_kind == "document"
        assert row.asset_id == asset_id

    def test_idempotent_on_scope(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        a = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        b = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        assert a.id == b.id
        assert len(list_user_subscriptions(db_session, normal_user.id)) == 1

    def test_different_delivery_is_separate_row(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="email",
        )
        db_session.commit()
        assert len(list_user_subscriptions(db_session, normal_user.id)) == 2

    def test_unknown_delivery_raises(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        with pytest.raises(UnknownDeliveryError):
            create_subscription(
                db_session,
                user_id=normal_user.id,
                project_id=project.id,
                delivery="carrier_pigeon",
            )

    def test_create_reject_bad_verb_patterns_shape(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        # Same fix as update: reject at write time so the stored row
        # cannot silently drop every event at match time.
        with pytest.raises(ValueError):
            create_subscription(
                db_session,
                user_id=normal_user.id,
                project_id=project.id,
                delivery="in_app",
                verb_patterns={"exclude": "nope"},
            )
        with pytest.raises(ValueError):
            create_subscription(
                db_session,
                user_id=normal_user.id,
                project_id=project.id,
                delivery="in_app",
                verb_patterns={"include": [1, 2, 3]},
            )

    def test_half_asset_scope_raises(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        with pytest.raises(ValueError):
            create_subscription(
                db_session,
                user_id=normal_user.id,
                project_id=project.id,
                delivery="in_app",
                asset_kind="document",
                asset_id=None,
            )

    def test_check_constraint_blocks_bad_delivery(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        db_session.add(
            NotificationSubscription(
                user_id=normal_user.id,
                project_id=project.id,
                delivery="sms",
                verb_patterns={},
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

    def test_check_constraint_blocks_half_asset_scope(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        db_session.add(
            NotificationSubscription(
                user_id=normal_user.id,
                project_id=project.id,
                delivery="in_app",
                asset_kind="document",
                asset_id=None,
                verb_patterns={},
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()


class TestUpdate:
    def test_update_verb_patterns(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        updated = update_subscription(
            db_session,
            sub.id,
            verb_patterns={"include": ["asset.tag.*"]},
        )
        db_session.commit()
        assert updated is not None
        assert updated.verb_patterns == {"include": ["asset.tag.*"]}

    def test_update_delivery(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        updated = update_subscription(db_session, sub.id, delivery="email")
        db_session.commit()
        assert updated is not None
        assert updated.delivery == "email"

    def test_update_unknown_delivery(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        with pytest.raises(UnknownDeliveryError):
            update_subscription(db_session, sub.id, delivery="snail_mail")

    def test_update_delivery_collision_is_typed_error(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        # User has both in_app AND email subscriptions on the same
        # scope. Trying to "rename" one into the other's delivery
        # channel should surface as DuplicateSubscriptionError, not
        # a raw IntegrityError.
        in_app = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="email",
        )
        db_session.commit()
        with pytest.raises(DuplicateSubscriptionError):
            update_subscription(db_session, in_app.id, delivery="email")

    def test_update_reject_bad_verb_patterns_shape(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        # include must be a list; a bare string would iterate over
        # characters in the matcher and silently drop every event.
        with pytest.raises(ValueError):
            update_subscription(
                db_session,
                sub.id,
                verb_patterns={"include": "asset.tag.*"},
            )

    def test_update_missing_returns_none(self, db_session: Session) -> None:
        assert (
            update_subscription(db_session, uuid.uuid4(), verb_patterns={"include": ["x"]}) is None
        )
