"""Slack delivery of subscription notifications through the project's Slack connection.

Slack's HTTP API is answered by a recorded fake; everything else (subscriptions,
the connection, grants, receipts) is real.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    MAX_SEND_ATTEMPTS,
    create_subscription,
    dispatch_event_now,
    dispatch_slack,
)
from backend.tests.support.connector_writer_fakes import FakeProvider, Reply
from backend.tests.support.notification_fixtures import notification_reader_membership  # noqa: F401

pytestmark = pytest.mark.unit

POST = "/api/chat.postMessage"


def _connect_slack(db_session: Session, project: Project, name: str = "Acme") -> ConnectorConfig:
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="slack",
        display_name=name,
        config_json={"workspace_id": "TFREE", "channel_ids": ["C1A"]},
        credentials_encrypted=encrypt_credentials({"access_token": "xoxb-acme"}),
        status="active",
    )
    db_session.add(connector)
    db_session.commit()
    return connector


def _seed_slack_notification(
    db_session: Session, project: Project, recipient: User, actor: User
) -> Notification:
    create_subscription(db_session, user_id=recipient.id, project_id=project.id, delivery="slack")
    event = DomainEvent(
        verb="asset.tag.added",
        project_id=project.id,
        actor_id=actor.id,
        asset_kind="document",
        payload={"label": "urgent"},
    )
    db_session.add(event)
    db_session.commit()
    db_session.refresh(event)
    dispatch_event_now(db_session, event)
    db_session.commit()
    return list(db_session.scalars(select(Notification).where(Notification.delivery == "slack")))[
        -1
    ]


def _slack_answers(writer_api: FakeProvider, count: int = 1, post: Reply | None = None) -> None:
    writer_api.on("GET", "/api/auth.test", *[Reply(body={"ok": True, "team_id": "TFREE"})] * count)
    writer_api.on(
        "GET",
        "/api/users.lookupByEmail",
        *[Reply(body={"ok": True, "user": {"id": "UREADER"}})] * count,
    )
    writer_api.on(
        "POST",
        "/api/conversations.open",
        *[Reply(body={"ok": True, "channel": {"id": "D1"}})] * count,
    )
    writer_api.on(
        "POST",
        POST,
        *[post or Reply(body={"ok": True, "channel": "D1", "ts": f"1.{n}"}) for n in range(count)],
    )


def _dispatch(db_session: Session, session_factory, **kwargs):
    return dispatch_slack(db_session, session_factory=session_factory, **kwargs)


def test_sends_a_direct_message_from_the_project_slack_app(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    notif = _seed_slack_notification(db_session, project, normal_user, actor=admin_user)
    _connect_slack(db_session, project)
    _slack_answers(writer_api)

    result = _dispatch(db_session, session_factory)

    assert (result.succeeded, result.failed) == (1, 0)
    assert writer_api.calls("GET", "/api/users.lookupByEmail")[0].url.params["email"] == (
        normal_user.email
    )
    assert b"Tag *urgent* added to document" in writer_api.calls("POST", POST)[0].read()
    db_session.refresh(notif)
    assert notif.sent_at is not None
    receipt = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).one()
    assert receipt.request_key == str(notif.id)


def test_next_tick_sends_nothing_again(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    _seed_slack_notification(db_session, project, normal_user, actor=admin_user)
    _connect_slack(db_session, project)
    _slack_answers(writer_api)
    _dispatch(db_session, session_factory)

    second = _dispatch(db_session, session_factory)

    assert (second.succeeded, second.failed) == (0, 0)
    assert len(writer_api.calls("POST", POST)) == 1


def test_projects_without_a_slack_connection_wait_without_blocking_others(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    notif = _seed_slack_notification(db_session, project, normal_user, actor=admin_user)

    result = _dispatch(db_session, session_factory)

    assert (result.succeeded, result.failed) == (0, 0)
    assert writer_api.requests == []
    db_session.refresh(notif)
    assert (notif.send_attempts, notif.sent_at) == (0, None)


def test_two_slack_connections_are_ambiguous_and_never_guessed(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    notif = _seed_slack_notification(db_session, project, normal_user, actor=admin_user)
    _connect_slack(db_session, project, "Workspace A")
    _connect_slack(db_session, project, "Workspace B")

    result = _dispatch(db_session, session_factory)

    assert result.failed == 1
    assert writer_api.requests == []
    db_session.refresh(notif)
    assert notif.send_attempts == 1 and notif.sent_at is None


def test_rate_limit_retries_on_a_later_tick(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    notif = _seed_slack_notification(db_session, project, normal_user, actor=admin_user)
    _connect_slack(db_session, project)
    _slack_answers(
        writer_api,
        post=Reply(
            status=429, body={"ok": False, "error": "ratelimited"}, headers={"Retry-After": "5"}
        ),
    )

    result = _dispatch(db_session, session_factory)

    assert result.failed == 1
    db_session.refresh(notif)
    assert notif.send_attempts == 1 and notif.sent_at is None


def test_permanent_refusal_stops_retrying(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    notif = _seed_slack_notification(db_session, project, normal_user, actor=admin_user)
    _connect_slack(db_session, project)
    writer_api.on("GET", "/api/auth.test", Reply(body={"ok": True, "team_id": "TFREE"}))
    writer_api.on(
        "GET", "/api/users.lookupByEmail", Reply(body={"ok": False, "error": "users_not_found"})
    )

    result = _dispatch(db_session, session_factory)

    assert result.failed == 1
    db_session.refresh(notif)
    assert notif.send_attempts == MAX_SEND_ATTEMPTS
    assert notif.sent_at is not None
    assert writer_api.calls("POST", POST) == []


def test_rows_past_the_attempt_cap_are_not_selected(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    notif = _seed_slack_notification(db_session, project, normal_user, actor=admin_user)
    notif.send_attempts = MAX_SEND_ATTEMPTS
    db_session.add(notif)
    db_session.commit()
    _connect_slack(db_session, project)

    result = _dispatch(db_session, session_factory)

    assert (result.succeeded, result.failed) == (0, 0)
    assert writer_api.requests == []


def test_batch_limit_respected(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    for _ in range(3):
        _seed_slack_notification(db_session, project, normal_user, actor=admin_user)
    _connect_slack(db_session, project)
    _slack_answers(writer_api, count=2)

    result = _dispatch(db_session, session_factory, batch_limit=2)

    assert result.succeeded == 2


def test_message_text_names_the_event(project: Project) -> None:
    from backend.modules.notifications.slack import _format_message

    cases = {
        "project.created": "Project created",
        "project.renamed": "Project renamed",
        "project.deleted": "Project deleted",
        "asset.tag.added": "Tag",
        "asset.tag.removed": "Tag",
        "glossary.term.proposed": "Glossary term",
        "unknown.verb.wild": "unknown.verb.wild",
    }
    for verb, marker in cases.items():
        event = DomainEvent(
            verb=verb,
            project_id=project.id,
            payload={"name": "n", "old_name": "a", "new_name": "b", "label": "L", "term": "T"},
        )
        assert marker in _format_message(event), verb


def test_user_supplied_names_cannot_mention_anyone(project: Project) -> None:
    from backend.modules.notifications.slack import _format_message

    event = DomainEvent(
        verb="asset.tag.added",
        project_id=project.id,
        asset_kind="document",
        payload={"label": "<!channel>"},
    )
    assert _format_message(event) == ":label: Tag *&lt;!channel&gt;* added to document"
