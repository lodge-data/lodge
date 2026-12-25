from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlmodel import select

from backend.api.workspaces import outbox as api
from backend.core.clients.fixed_window import WindowCounts
from backend.models.communications.outbox import OutboxMessage
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.communications import outbox

PATH = "/api/app-workspaces/outbox"


def test_outbox_requires_sign_in(client, project):
    assert client.get(PATH, params={"project_id": str(project.id)}).status_code == 401


def test_reviewed_queue_pauses_cancels_and_paces_one_delivery(
    admin_client, db_session, project, monkeypatch
):
    params = {"project_id": str(project.id)}
    empty = admin_client.get(PATH, params=params).json()
    assert empty["schedule"] is None
    assert empty["project_id"] == str(project.id)

    unavailable = admin_client.post(
        PATH,
        params=params,
        json={
            "command": "schedule",
            "enabled": True,
            "timezone_name": "UTC",
            "starts_at": "09:00",
            "ends_at": "17:00",
            "daily_limit": 8,
            "weekdays": 31,
        },
    )
    assert unavailable.status_code == 409

    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="gmail",
        display_name="Test mailbox",
        credentials_encrypted="fixture",
    )
    db_session.add(connector)
    db_session.commit()
    monkeypatch.setattr(api, "sending_connector", lambda *args: connector)
    monkeypatch.setattr(outbox, "sending_connector", lambda *args: connector)

    def command(**body):
        result = admin_client.post(PATH, params=params, json=body)
        assert result.status_code == 200, result.text
        return result.json()

    first, second, cancelled = uuid4(), uuid4(), uuid4()
    for item in (first, first, second, cancelled):
        command(
            command="queue",
            id=str(item),
            recipient="buyer@example.com",
            subject="Reviewed message",
            body="Hello",
        )
    snapshot = command(command="cancel", id=str(cancelled))
    assert len(snapshot["messages"]) == 3
    assert snapshot["schedule"] is None
    now = (datetime.now(timezone.utc) + timedelta(days=1)).replace(hour=10, minute=0)
    assert outbox.claim(db_session, project.id, now) is None

    command(
        command="schedule",
        enabled=True,
        timezone_name="UTC",
        starts_at="09:00",
        ends_at="17:00",
        daily_limit=8,
        weekdays=127,
    )

    claimed = outbox.claim(db_session, project.id, now)
    assert claimed and claimed[0] == first
    db_session.commit()

    def send(session, **kwargs):
        assert kwargs["background"] is True
        assert kwargs["to"] == ["buyer@example.com"]
        return {"provider_message_id": "fixture-message"}

    monkeypatch.setattr(outbox, "send_gmail_email", send)
    outbox.require_send_access(db_session, project.id, claimed[2])
    outbox._deliver(db_session, project.id, *claimed, now=now)
    db_session.commit()

    delivered = db_session.get(OutboxMessage, (first, project.id))
    assert delivered.status == "sent", delivered.error
    assert outbox.claim(db_session, project.id, now + timedelta(minutes=59)) is None
    command(command="pause")
    assert outbox.claim(db_session, project.id, now + timedelta(hours=1)) is None
    assert db_session.get(OutboxMessage, (second, project.id)).status == "queued"
    assert db_session.get(OutboxMessage, (cancelled, project.id)).status == "cancelled"


def test_send_after_holds_a_message_until_its_time_and_reschedule_moves_it(
    admin_client, db_session, project, monkeypatch
):
    params = {"project_id": str(project.id)}
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="gmail",
        display_name="Test mailbox",
        credentials_encrypted="fixture",
    )
    db_session.add(connector)
    db_session.commit()
    monkeypatch.setattr(api, "sending_connector", lambda *args: connector)
    monkeypatch.setattr(outbox, "sending_connector", lambda *args: connector)

    def command(expect=200, **body):
        result = admin_client.post(PATH, params=params, json=body)
        assert result.status_code == expect, result.text
        return result.json()

    command(
        command="schedule",
        enabled=True,
        timezone_name="UTC",
        starts_at="00:00",
        ends_at="23:59",
        daily_limit=500,
        weekdays=127,
    )
    later = (datetime.now(timezone.utc) + timedelta(days=3)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )
    scheduled, plain = uuid4(), uuid4()
    message = {"recipient": "buyer@example.com", "subject": "Reviewed", "body": "Hello"}
    snapshot = command(command="queue", id=str(scheduled), send_after=later.isoformat(), **message)
    stored = next(m for m in snapshot["messages"] if m["id"] == str(scheduled))
    assert datetime.fromisoformat(stored["send_after"]) == later
    # Nothing else is queued, so the next send is the scheduled one.
    assert datetime.fromisoformat(snapshot["next_send_at"]) >= later

    def release(message_id):
        # Undo the claim's reservation so the next claim sees the queue again.
        row = db_session.get(OutboxMessage, (message_id, project.id))
        row.status, row.attempted_at = "queued", None
        db_session.commit()

    command(command="queue", id=str(plain), **message)
    soon = datetime.now(timezone.utc) + timedelta(minutes=1)
    claimed = outbox.claim(db_session, project.id, soon)
    assert claimed and claimed[0] == plain
    release(plain)

    # Moving the scheduled message earlier makes it due; clearing it does too.
    command(command="cancel", id=str(plain))
    assert outbox.claim(db_session, project.id, soon) is None
    db_session.commit()
    command(command="reschedule", id=str(scheduled), send_after=None)
    claimed = outbox.claim(db_session, project.id, soon)
    assert claimed and claimed[0] == scheduled
    release(scheduled)

    # A send time more than a year out, or on a message no longer queued, is refused.
    too_far = (datetime.now(timezone.utc) + timedelta(days=400)).isoformat()
    command(422, command="reschedule", id=str(scheduled), send_after=too_far)
    command(409, command="reschedule", id=str(plain), send_after=later.isoformat())
    # A naive time is refused: the send time must say which zone it is in.
    command(422, command="queue", id=str(uuid4()), send_after="2030-01-01T10:00:00", **message)


def test_send_test_goes_to_the_signed_in_person_now_and_never_joins_the_queue(
    admin_client, admin_user, db_session, project, monkeypatch
):
    params = {"project_id": str(project.id)}
    test = {"command": "send_test", "subject": "Intro", "body": "Hi Sam"}
    monkeypatch.setattr(api, "count_in_window", lambda *a, **k: WindowCounts([1], 60))

    missing = admin_client.post(PATH, params=params, json=test)
    assert missing.status_code == 409
    assert "Connect a Gmail account" in missing.json()["detail"]

    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="gmail",
        display_name="Test mailbox",
        credentials_encrypted="fixture",
    )
    db_session.add(connector)
    db_session.commit()
    sent = []

    def send(session, **kwargs):
        sent.append(kwargs)
        return {"provider_message_id": "fixture-test"}

    monkeypatch.setattr(api, "send_gmail_email", send)
    # Any recipient in the request is ignored: the model has no such field.
    result = admin_client.post(PATH, params=params, json={**test, "recipient": "x@example.com"})
    assert result.status_code == 200, result.text
    assert result.json()["test_sent_to"] == admin_user.email
    assert result.json()["messages"] == []
    [call] = sent
    assert call["to"] == [admin_user.email]
    assert call["subject"] == "[Test] Intro"
    assert call["background"] is False
    assert call["connector_id"] == connector.id
    assert db_session.exec(select(OutboxMessage)).all() == []

    def fail(session, **kwargs):
        raise api.EmailDeliveryError("token expired")

    monkeypatch.setattr(api, "send_gmail_email", fail)
    failed = admin_client.post(PATH, params=params, json=test)
    assert failed.status_code == 409
    assert failed.json()["detail"] == "Gmail did not send the test: token expired"

    monkeypatch.setattr(
        api, "count_in_window", lambda *a, **k: WindowCounts([api.TEST_SENDS_PER_HOUR + 1], 60)
    )
    limited = admin_client.post(PATH, params=params, json=test)
    assert limited.status_code == 429


def test_send_test_refuses_when_the_counter_is_down(admin_client, project, monkeypatch):
    def down(*args, **kwargs):
        raise ConnectionError("redis")

    params = {"project_id": str(project.id)}
    monkeypatch.setattr(api, "count_in_window", down)
    monkeypatch.setattr(api, "resolve_gmail_connector", lambda *a, **k: ConnectorConfig(id=uuid4()))
    result = admin_client.post(
        PATH, params=params, json={"command": "send_test", "subject": "Intro", "body": "Hi"}
    )
    assert result.status_code == 503
