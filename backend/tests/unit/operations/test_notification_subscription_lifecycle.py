"""Tests for notification subscription pause, resume, and delete behavior."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    create_subscription,
    delete_subscription,
    get_subscription,
    pause_subscription,
    resume_subscription,
)

pytestmark = pytest.mark.unit


class TestPauseResume:
    def test_pause_resume_roundtrip(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        assert sub.paused_at is None
        paused = pause_subscription(db_session, sub.id)
        db_session.commit()
        assert paused is not None
        assert paused.paused_at is not None
        resumed = resume_subscription(db_session, sub.id)
        db_session.commit()
        assert resumed is not None
        assert resumed.paused_at is None

    def test_pause_idempotent(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        pause_subscription(db_session, sub.id)
        db_session.commit()
        stamp = get_subscription(db_session, sub.id).paused_at
        pause_subscription(db_session, sub.id)
        db_session.commit()
        # Second pause is a no-op; timestamp does not move so "paused
        # since X" stays accurate.
        assert get_subscription(db_session, sub.id).paused_at == stamp


class TestDelete:
    def test_delete(self, db_session: Session, project: Project, normal_user: User) -> None:
        sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        assert delete_subscription(db_session, sub.id) is True
        db_session.commit()
        assert get_subscription(db_session, sub.id) is None

    def test_delete_missing(self, db_session: Session) -> None:
        assert delete_subscription(db_session, uuid.uuid4()) is False
