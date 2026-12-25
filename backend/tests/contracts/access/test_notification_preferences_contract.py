"""A saved mute controls real delivery, regardless of the recipient's admin role."""

import uuid

import pytest
from sqlmodel import select

from backend.core.auth.tokens import issue_token_pair
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.communications.notifications import Notification
from backend.models.connectors.configs import ConnectorConfig
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    count_unread,
    create_subscription,
    dispatch_event_now,
    list_inbox,
)
from backend.modules.notifications.dispatch import dispatch_recent_events
from backend.modules.notifications.email import _pending_notifications_for_user
from backend.modules.notifications.slack import dispatch_slack
from backend.modules.ontology.status.events import ensure_default_ontology_admin_subscriptions

pytestmark = pytest.mark.contract


def project_for(session, user):
    project = Project(
        name=f"notifications-{uuid.uuid4()}", owner_id=user.id, tenant_id=user.tenant_id
    )
    session.add(project)
    session.commit()
    for channel in ("in_app", "email", "slack"):
        create_subscription(session, user_id=user.id, project_id=project.id, delivery=channel)
    session.commit()
    return project


def emit(session, project, verb):
    event = DomainEvent(project_id=project.id, tenant_id=project.tenant_id, verb=verb)
    session.add(event)
    session.commit()
    return event


@pytest.mark.parametrize("sysadmin", [False, True])
def test_saved_global_mute_controls_dispatch_badge_history_and_pending_delivery(
    db_session,
    admin_user,
    normal_user,
    client,
    session_factory,
    writer_api,
    sysadmin,
):
    user = admin_user if sysadmin else normal_user
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    first = project_for(db_session, user)
    second = project_for(db_session, user)
    # Existing records, including queued external deliveries, must obey the new preference.
    for project in (first, second):
        assert (
            dispatch_event_now(
                db_session, emit(db_session, project, "ontology.contract_incomplete")
            )
            == 3
        )
    assert dispatch_event_now(db_session, emit(db_session, first, "asset.tag.added")) == 3
    db_session.commit()
    assert count_unread(db_session, user.id) == 3
    stored = len(
        list(db_session.scalars(select(Notification).where(Notification.user_id == user.id)))
    )
    response = client.patch(
        "/api/users/me/notification-preferences", json={"muted_categories": ["ontology"]}
    )
    assert response.status_code == 200
    assert response.json()["muted_categories"] == ["ontology"]
    assert client.get("/api/users/me/notification-preferences").json()["muted_categories"] == [
        "ontology"
    ]
    assert count_unread(db_session, user.id) == 1
    assert [row.verb for row in list_inbox(db_session, user.id)] == ["asset.tag.added"]
    assert [row.verb for row in _pending_notifications_for_user(db_session, user.id, 50)] == [
        "asset.tag.added"
    ]
    # Only the ontology queue has a Slack connection; the unrelated asset event is elsewhere.
    db_session.add(
        ConnectorConfig(
            project_id=second.id,
            tenant_id=second.tenant_id,
            connector_type="slack",
            display_name="Slack",
            status="active",
            config_json={"workspace_id": "TFREE"},
            credentials_encrypted=encrypt_credentials({"access_token": "xoxb-test"}),
        )
    )
    db_session.commit()
    assert dispatch_slack(db_session, session_factory=session_factory).succeeded == 0
    assert writer_api.requests == []
    # A project born after the save, including its automatic admin subscription, inherits the mute.
    future = project_for(db_session, user)
    ensure_default_ontology_admin_subscriptions(
        db_session, tenant_id=future.tenant_id, project_id=future.id
    )
    db_session.commit()
    for project in (first, second, future):
        for verb in (
            "ontology.contract_incomplete",
            "ontology.tabular.materialized",
            "entity.deleted",
        ):
            dispatch_event_now(db_session, emit(db_session, project, verb))
            assert (
                len(
                    list(
                        db_session.scalars(
                            select(Notification).where(Notification.user_id == user.id)
                        )
                    )
                )
                == stored
            )
    dispatch_recent_events(db_session)
    assert (
        len(list(db_session.scalars(select(Notification).where(Notification.user_id == user.id))))
        == stored
    )
    assert client.get("/api/notifications/unread-count").json() == {"unread_count": 1}
    # Muting does not destroy historical evidence.
    assert (
        len(list(db_session.scalars(select(Notification).where(Notification.user_id == user.id))))
        == stored
    )


def test_partial_preference_updates_preserve_other_settings_and_are_user_scoped(
    db_session,
    admin_user,
    normal_user,
    client,
):
    path = "/api/users/me/notification-preferences"
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(admin_user).access_token}"})
    first = client.patch(
        path, json={"muted_categories": ["ontology"], "muted_events": ["asset.tag.added"]}
    )
    assert first.status_code == 200
    assert client.patch(path, json={"mention_notifications_enabled": False}).json() == {
        "mention_notifications_enabled": False,
        "muted_categories": ["ontology"],
        "muted_events": ["asset.tag.added"],
    }
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(normal_user).access_token}"})
    assert client.get(path).json() == {
        "mention_notifications_enabled": True,
        "muted_categories": [],
        "muted_events": [],
    }
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(admin_user).access_token}"})
    project = project_for(db_session, admin_user)
    assert dispatch_event_now(db_session, emit(db_session, project, "asset.tag.added")) == 0
    assert client.patch(path, json={"muted_events": []}).status_code == 200
    assert dispatch_event_now(db_session, emit(db_session, project, "asset.tag.added")) == 3
    assert client.get(path).json()["muted_categories"] == ["ontology"]
    assert client.patch(path, json={"muted_categories": ["typo"]}).status_code == 422
    assert client.patch(path, json={"muted_events": ["does.not.exist"]}).status_code == 422
