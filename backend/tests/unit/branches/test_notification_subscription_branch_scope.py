"""A run inside a branch can still notify its operator.

Subscribing the triggering user, and then delivering to them, are the last
things a pipeline run does. Both writes are in the notification plane, and
both were refused from inside a branch -- so a run that had already finished
all of its real work died at the final flush and lost everything.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    main_branch_scope_for_person_owned_row,
)
from backend.core.ontology.branch_scope import (
    project_branch_scope as branch_scope,
)
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.communications.notification_subscriptions import (
    NotificationSubscription,
)
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.notifications import create_subscription
from backend.modules.notifications.dispatch import dispatch_event_now
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import join_organization

pytestmark = pytest.mark.unit


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Subscription branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.flush()
    return branch


@pytest.fixture(autouse=True)
def _subscriber_in_the_project(
    db_session: Session, project: Project, admin_user: User, normal_user: User
) -> None:
    """Delivery reaches only people who can still open the project."""
    join_organization(db_session, normal_user, project.tenant_id)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()


def test_create_inside_branch_lands_on_main(
    db_session: Session, project: Project, normal_user: User
) -> None:
    branch = _branch(db_session, project)

    with branch_scope(branch.id):
        assert current_project_branch_id() == branch.id
        row = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
            tenant_id=project.tenant_id,
        )
        # The scope override is released with the block, not leaked past it.
        assert current_project_branch_id() == branch.id

    db_session.commit()

    # Main-only tables carry no ``project_branch_id`` column at all, which is
    # exactly why this write had to be resolved rather than scoped: there is
    # no way to record "belongs to branch X" on the row. So the check that
    # matters is reachability from Main, not a column value.
    assert current_project_branch_id() is None
    stored = db_session.scalars(
        select(NotificationSubscription).where(NotificationSubscription.id == row.id)
    ).one_or_none()
    assert stored is not None
    assert stored.user_id == normal_user.id


def test_create_inside_branch_is_idempotent_from_main(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """The row written from a branch is the same row Main finds, so a later
    run does not create a duplicate that the unique index would reject."""
    branch = _branch(db_session, project)

    with branch_scope(branch.id):
        first = create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
            tenant_id=project.tenant_id,
        )
    db_session.commit()

    second = create_subscription(
        db_session,
        user_id=normal_user.id,
        project_id=project.id,
        delivery="in_app",
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    assert second.id == first.id
    rows = list(
        db_session.scalars(
            select(NotificationSubscription).where(
                NotificationSubscription.user_id == normal_user.id,
                NotificationSubscription.project_id == project.id,
            )
        )
    )
    assert len(rows) == 1


def test_dispatch_inside_branch_reaches_the_inbox(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """The delivery itself is the second half of the failure: even once the
    subscription existed, fanning out to it from inside a branch was refused,
    because the dispatcher builds plain dicts for a Core-level bulk insert and
    the ORM stamping hooks never fire."""
    branch = _branch(db_session, project)

    with branch_scope(branch.id):
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
            tenant_id=project.tenant_id,
        )
        event = DomainEvent(
            verb="asset.tag.added",
            project_id=project.id,
            # No actor: the dispatcher skips the actor's own notification,
            # and an unrelated actor would need a real user row.
            actor_id=None,
            payload={},
        )
        db_session.add(event)
        db_session.flush()
        inserted = dispatch_event_now(db_session, event)

    db_session.commit()

    assert inserted == 1
    # An inbox that empties on checkout is the defect this guards against, so
    # the row has to be readable from Main, not just from the branch that
    # happened to be current when the event fired.
    assert current_project_branch_id() is None
    rows = list(
        db_session.scalars(select(Notification).where(Notification.user_id == normal_user.id))
    )
    assert len(rows) == 1
    assert rows[0].project_branch_id is None


def test_dispatch_inside_branch_stays_idempotent(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """``ON CONFLICT`` has to name every column of the unique constraint,
    including the branch column, or Postgres rejects the statement outright.
    The constraint is NULLS NOT DISTINCT, so the always-NULL branch column
    still collides and a re-run of the dispatcher inserts nothing."""
    branch = _branch(db_session, project)

    with branch_scope(branch.id):
        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
            tenant_id=project.tenant_id,
        )
        event = DomainEvent(
            verb="asset.tag.added",
            project_id=project.id,
            # No actor: the dispatcher skips the actor's own notification,
            # and an unrelated actor would need a real user row.
            actor_id=None,
            payload={},
        )
        db_session.add(event)
        db_session.flush()
        assert dispatch_event_now(db_session, event) == 1
        assert dispatch_event_now(db_session, event) == 0

    db_session.commit()
    assert len(list(db_session.scalars(select(Notification)))) == 1


def test_scope_is_restored_when_the_write_raises(db_session: Session, project: Project) -> None:
    """The exemption must not survive a failure -- otherwise every later write
    in the same request would silently land on Main.

    Aimed at the contextmanager rather than ``create_subscription``: an
    invalid delivery is rejected before the block is ever entered, so driving
    it through the public helper would pass without exercising the unwind.
    """
    branch = _branch(db_session, project)

    with branch_scope(branch.id):
        with pytest.raises(RuntimeError):
            with main_branch_scope_for_person_owned_row():
                assert current_project_branch_id() is None
                raise RuntimeError("write failed")
        assert current_project_branch_id() == branch.id
