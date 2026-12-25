"""Inbox ownership, unlike source-event provenance, is independent of checkout."""

from datetime import timedelta

import pytest
from sqlmodel import select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.communications.notifications import (
    Notification,
    notification_event_fields,
)
from backend.models.events.domain_events import DomainEvent
from backend.models.project_branches import ProjectBranch
from backend.modules.notifications import list_inbox
from backend.modules.notifications.dispatch import persist_person_owned_notifications
from backend.tests.support.notification_fixtures import notification_reader_membership  # noqa: F401

pytestmark = pytest.mark.contract


@pytest.fixture
def inbox(db_session, project, normal_user, admin_user):
    branches = [
        ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name=name, clock_at=utcnow()
        )
        for name in ("first", "second")
    ]
    db_session.add_all(branches)
    db_session.flush()
    stamp = utcnow() - timedelta(minutes=5)
    for index, branch_id in enumerate((None, branches[0].id, branches[1].id)):
        with project_branch_scope(branch_id):
            event = DomainEvent(
                project_id=project.id,
                tenant_id=project.tenant_id,
                verb="asset.tag.added",
                payload={"label": str(index)},
            )
            db_session.add(event)
            db_session.flush()
            persist_person_owned_notifications(
                db_session,
                [
                    {
                        **notification_event_fields(event),
                        "user_id": normal_user.id,
                        "delivery": "in_app",
                        "delivered_at": stamp + timedelta(seconds=index),
                    }
                ],
            )
    # A direct ORM delivery from inside a branch lands on Main.
    with project_branch_scope(branches[1].id):
        direct_event = DomainEvent(
            project_id=project.id, tenant_id=project.tenant_id, verb="comment.mentioned"
        )
        db_session.add(direct_event)
        db_session.flush()
        direct = Notification(
            **notification_event_fields(direct_event),
            user_id=normal_user.id,
            delivery="in_app",
            delivered_at=stamp,
        )
        db_session.add(direct)
        db_session.flush()
        assert direct.project_branch_id is None
    for user_id, delivery in ((admin_user.id, "in_app"), (normal_user.id, "email")):
        db_session.add(
            Notification(**notification_event_fields(event), user_id=user_id, delivery=delivery)
        )
    db_session.commit()
    # Explicit expected IDs so a broken list cannot weaken the fixture.
    ids = [
        str(n.id)
        for n in db_session.exec(
            select(Notification)
            .where(Notification.user_id == normal_user.id, Notification.delivery == "in_app")
            .execution_options(include_all_project_branches=True)
        ).all()
    ]
    return branches, ids


@pytest.mark.parametrize("checkout", [None, 0, 1])
def test_list_count_and_read_survive_checkout(
    user_client, db_session, normal_user, inbox, checkout
):
    branches, ids = inbox
    headers = {} if checkout is None else {"X-Lodge-Branch-Id": str(branches[checkout].id)}
    response = user_client.get("/api/notifications", headers=headers)
    assert response.status_code == 200
    assert {n["id"] for n in response.json()["notifications"]} == set(ids)
    assert response.json()["unread_count"] == 4
    assert user_client.get("/api/notifications/unread-count", headers=headers).json() == {
        "unread_count": 4
    }
    with project_branch_scope(branches[0].id):
        assert len(list_inbox(db_session, normal_user.id)) == 4
        # Ordinary event reads remain exactly branch scoped.
        assert len(db_session.exec(select(DomainEvent)).all()) == 1
    for notification_id in ids:
        response = user_client.post(
            "/api/notifications/read", headers=headers, json={"ids": [notification_id]}
        )
        assert response.status_code == 200
        assert response.json() == {"updated": 1}
    for branch in branches:
        headers = {"X-Lodge-Branch-Id": str(branch.id)}
        body = user_client.get("/api/notifications", headers=headers).json()
        assert body["unread_count"] == 0
        assert all(n["read_at"] for n in body["notifications"])
        assert user_client.get("/api/notifications/unread-count", headers=headers).json() == {
            "unread_count": 0
        }


def test_mark_all_uses_recipient_channel_and_snapshot(user_client, db_session, admin_user, inbox):
    branches, _ = inbox
    headers = {"X-Lodge-Branch-Id": str(branches[0].id)}
    rows = user_client.get("/api/notifications", headers=headers).json()["notifications"]
    before = rows[1]["delivered_at"]
    response = user_client.post(
        "/api/notifications/read-all", headers=headers, json={"before": before}
    )
    assert response.status_code == 200
    assert response.json() == {"updated": 3}
    assert user_client.get("/api/notifications/unread-count", headers=headers).json() == {
        "unread_count": 1
    }
    assert user_client.post("/api/notifications/read-all", headers=headers, json={}).json() == {
        "updated": 1
    }
    assert user_client.post("/api/notifications/read-all", headers=headers, json={}).json() == {
        "updated": 0
    }
    db_session.expire_all()
    assert list_inbox(db_session, admin_user.id)[0].read_at is None
    email = db_session.exec(select(Notification).where(Notification.delivery == "email")).one()
    assert email.read_at is None
    assert user_client.post(
        "/api/notifications/read", headers=headers, json={"ids": [str(email.id)]}
    ).json() == {"updated": 0}


def test_recipient_and_event_tenant_isolation(
    user_client, db_session, normal_user, admin_user, inbox
):
    branches, _ = inbox
    headers = {"X-Lodge-Branch-Id": str(branches[0].id)}
    foreign = list_inbox(db_session, admin_user.id)[0]
    assert user_client.post(
        "/api/notifications/read", headers=headers, json={"ids": [str(foreign.id)]}
    ).json() == {"updated": 0}
    body = user_client.get("/api/notifications", headers=headers).json()
    assert str(foreign.id) not in {n["id"] for n in body["notifications"]}
    # The inbox never dereferences event_id: a pointer at another tenant's
    # event cannot disclose that event's payload.
    foreign_event = DomainEvent(
        tenant_id=None, verb="asset.tag.added", payload={"label": "foreign secret"}
    )
    db_session.add(foreign_event)
    db_session.flush()
    own = list_inbox(db_session, normal_user.id)[0]
    own.event_id = foreign_event.id
    db_session.add(own)
    db_session.commit()
    body = user_client.get("/api/notifications", headers=headers).json()
    served = next(n for n in body["notifications"] if n["id"] == str(own.id))
    assert served["payload"] == own.payload
    assert "foreign secret" not in str(body)
