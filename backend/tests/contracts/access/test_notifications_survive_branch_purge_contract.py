"""A branch purge never empties anyone's inbox.

Notifications referenced their event with ON DELETE CASCADE and rendered by
joining it, and some were written with the branch label. Purging a branch
deletes its events and its labelled rows, so every notification that branch
produced vanished. A notification is its recipient's: it carries what it
renders, stays on Main, and when what it points at is gone it stays readable
with no link.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.communications.conversations import Conversation
from backend.models.communications.notifications import (
    Notification,
    notification_event_fields,
)
from backend.models.events.domain_events import DomainEvent
from backend.modules.project_branches.purge import purge_branch_state
from backend.tests.integration.branches.branch_merge_helpers import new_branch
from backend.tests.support.notification_fixtures import notification_reader_membership  # noqa: F401

pytestmark = pytest.mark.contract


def test_branch_notifications_survive_purge_and_degrade_their_link(
    user_client, db_session: Session, project, normal_user, admin_user
) -> None:
    branch = new_branch(db_session, project)
    main_target = Conversation(project_id=project.id, user_id=normal_user.id, title="kept")
    db_session.add(main_target)
    db_session.commit()
    branch_asset = uuid.uuid4()

    with project_branch_scope(branch.id):
        event_ids = []
        for asset_kind, asset_id, label in (
            ("document", branch_asset, "gone"),
            ("conversation", main_target.id, "kept"),
        ):
            event = DomainEvent(
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=admin_user.id,
                verb="asset.tag.added",
                asset_kind=asset_kind,
                asset_id=asset_id,
                payload={"label": label},
            )
            db_session.add(event)
            db_session.flush()
            event_ids.append(event.id)
            db_session.add(
                Notification(
                    **notification_event_fields(event), user_id=normal_user.id, delivery="in_app"
                )
            )
        db_session.commit()

    purge_branch_state(db_session, branch_id=branch.id)
    db_session.commit()

    assert not db_session.exec(
        select(DomainEvent)
        .where(col(DomainEvent.id).in_(event_ids))
        .execution_options(include_all_project_branches=True)
    ).all()
    kept = db_session.exec(
        select(Notification).where(col(Notification.event_id).in_(event_ids))
    ).all()
    assert len(kept) == 2
    assert all(row.project_branch_id is None for row in kept)

    body = user_client.get("/api/notifications").json()
    rows = {row["payload"]["label"]: row for row in body["notifications"]}
    assert rows["gone"]["verb"] == "asset.tag.added"
    assert rows["gone"]["actor_display_name"] == admin_user.display_name
    assert rows["gone"]["target_available"] is False
    assert rows["kept"]["target_available"] is True
    assert body["unread_count"] == 2


def test_a_mention_on_a_branch_is_delivered_on_main_with_its_event(
    db_session: Session, project, normal_user, admin_user
) -> None:
    from backend.models.assets.comments import AssetComment
    from backend.modules.comments.mentions import MENTION_VERB, notify_mention_recipients

    branch = new_branch(db_session, project)
    comment = AssetComment(
        project_id=project.id,
        tenant_id=project.tenant_id,
        asset_kind="document",
        asset_id=uuid.uuid4(),
        author_id=admin_user.id,
        body="@reader look",
    )
    with project_branch_scope(branch.id):
        assert (
            notify_mention_recipients(db_session, comment=comment, recipient_ids={normal_user.id})
            == 1
        )
        db_session.commit()

    row = db_session.exec(
        select(Notification).where(
            Notification.user_id == normal_user.id, Notification.verb == MENTION_VERB
        )
    ).one()
    assert row.project_branch_id is None
    assert row.actor_id == admin_user.id
    assert row.payload["body_excerpt"] == "@reader look"
