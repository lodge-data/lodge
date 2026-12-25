"""Tests for dispatcher-facing notification subscription event listing."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    create_subscription,
    list_subscriptions_for_event,
    pause_subscription,
)

pytestmark = pytest.mark.unit


class TestListForEvent:
    def test_project_level_matches_any_asset_event(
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
        db_session.commit()
        matches = list_subscriptions_for_event(
            db_session,
            project_id=project.id,
            verb="asset.tag.added",
            asset_kind="document",
            asset_id=uuid.uuid4(),
        )
        assert len(matches) == 1

    def test_asset_level_matches_only_own_asset(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        asset_id = uuid.uuid4()
        other_id = uuid.uuid4()
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
            asset_kind="document",
            asset_id=asset_id,
        )
        db_session.commit()
        assert (
            len(
                list_subscriptions_for_event(
                    db_session,
                    project_id=project.id,
                    verb="asset.tag.added",
                    asset_kind="document",
                    asset_id=asset_id,
                )
            )
            == 1
        )
        assert (
            list_subscriptions_for_event(
                db_session,
                project_id=project.id,
                verb="asset.tag.added",
                asset_kind="document",
                asset_id=other_id,
            )
            == []
        )

    def test_paused_subscriptions_excluded(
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
        db_session.commit()
        pause_subscription(db_session, sub.id)
        db_session.commit()
        assert (
            list_subscriptions_for_event(
                db_session,
                project_id=project.id,
                verb="asset.tag.added",
                asset_kind="document",
                asset_id=uuid.uuid4(),
            )
            == []
        )

    def test_verb_patterns_filter_applied(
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
        db_session.commit()
        # Tag event does not match "project.*", so it is skipped.
        assert (
            list_subscriptions_for_event(
                db_session,
                project_id=project.id,
                verb="asset.tag.added",
                asset_kind="document",
                asset_id=uuid.uuid4(),
            )
            == []
        )
        # Project event matches.
        matches = list_subscriptions_for_event(
            db_session,
            project_id=project.id,
            verb="project.member.added",
        )
        assert len(matches) == 1

    def test_project_level_never_matches_other_project(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        other = Project(
            id=uuid.uuid4(),
            name="Other",
            description="",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()
        # Event on `other`; our subscription on `project` should not match.
        assert (
            list_subscriptions_for_event(
                db_session,
                project_id=other.id,
                verb="asset.tag.added",
                asset_kind="document",
                asset_id=uuid.uuid4(),
            )
            == []
        )

    def test_no_asset_event_only_project_subs_match(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # An event with no asset scope, e.g. project.created. The
        # dispatcher filters asset-level subs out of these; they
        # explicitly want events on one asset, not project-wide ones.
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        asset_sub = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="email",
            asset_kind="document",
            asset_id=uuid.uuid4(),
        )
        db_session.commit()
        matches = list_subscriptions_for_event(
            db_session,
            project_id=project.id,
            verb="project.created",
        )
        assert len(matches) == 1
        assert matches[0].id != asset_sub.id
