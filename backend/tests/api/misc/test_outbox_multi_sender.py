"""API, worker, and security tests for multi-sender Outbox, warmup, and in-thread replies."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlmodel import Session

from backend.api.workspaces import outbox as api
from backend.core.connectors.sources.gmail.outbox_scope import load_project_outbox_targets
from backend.models.communications.outbox import OutboxMessage, OutboxSender
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.modules.communications import gmail_sender, outbox
from backend.modules.communications.email_sender import EmailDeliveryError

PATH = "/api/app-workspaces/outbox"


def _gmail_connector(db_session: Session, project: Project, name: str) -> ConnectorConfig:
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="gmail",
        display_name=name,
        credentials_encrypted="fixture",
    )
    db_session.add(connector)
    db_session.flush()
    return connector


def test_gmail_raw_message_sets_reply_headers_and_rejects_crlf():
    raw = gmail_sender.build_gmail_raw_message(
        to=["buyer@shop.org"],
        subject="Re: Prints",
        text="Following up!",
        html=None,
        reply_to=None,
        in_reply_to="<orig-1@outbox.lodge>",
        message_id="<reply-2@outbox.lodge>",
    )
    decoded = base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8")
    assert "Message-ID: <reply-2@outbox.lodge>" in decoded
    assert "In-Reply-To: <orig-1@outbox.lodge>" in decoded
    assert "References: <orig-1@outbox.lodge>" in decoded

    with pytest.raises(EmailDeliveryError, match="line breaks"):
        gmail_sender.build_gmail_raw_message(
            to=["buyer@shop.org"],
            subject="Re: Prints",
            text="Hi",
            html=None,
            reply_to=None,
            in_reply_to="<bad>\r\nBcc: evil@attacker.com",
        )


def test_multi_sender_distributes_warms_up_and_threads_follow_ups(
    admin_client, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
):
    params = {"project_id": str(project.id)}
    primary = _gmail_connector(db_session, project, "Primary Gmail")
    domain_b = _gmail_connector(db_session, project, "Secondary Domain")
    db_session.commit()

    by_id = {primary.id: primary, domain_b.id: domain_b}

    def fake_verify(_session, _pid, _tid, _actor, cid=None):
        return by_id[cid] if cid in by_id else primary

    monkeypatch.setattr(api, "sending_connector", fake_verify)
    monkeypatch.setattr(outbox, "sending_connector", fake_verify)

    def command(**body):
        resp = admin_client.post(PATH, params=params, json=body)
        assert resp.status_code == 200, resp.text
        return resp.json()

    # Configure pool: Primary at full 20/day, Secondary warming up -> 5/day on day 0.
    snap = command(
        command="schedule",
        enabled=True,
        timezone_name="UTC",
        starts_at="09:00",
        ends_at="17:00",
        daily_limit=40,
        weekdays=127,
        senders=[
            {"connector_id": str(primary.id), "daily_limit": 20, "warmup_enabled": False},
            {"connector_id": str(domain_b.id), "daily_limit": 20, "warmup_enabled": True},
        ],
    )
    sender_map = {item["connector_id"]: item for item in snap["schedule"]["senders"]}
    assert sender_map[str(primary.id)]["effective_daily_limit"] == 20
    assert sender_map[str(primary.id)]["warming_up"] is False
    assert sender_map[str(domain_b.id)]["effective_daily_limit"] == 5
    assert sender_map[str(domain_b.id)]["warming_up"] is True
    assert snap["schedule"]["effective_daily_limit"] == 25
    original_warmup_ts = sender_map[str(domain_b.id)]["warmup_started_at"]

    # Re-saving schedule with warmup_enabled=True preserves warmup_started_at.
    snap2 = command(
        command="schedule",
        enabled=True,
        timezone_name="UTC",
        starts_at="09:00",
        ends_at="17:00",
        daily_limit=40,
        weekdays=127,
        senders=[
            {"connector_id": str(primary.id), "daily_limit": 20, "warmup_enabled": False},
            {"connector_id": str(domain_b.id), "daily_limit": 20, "warmup_enabled": True},
        ],
    )
    sender_map2 = {item["connector_id"]: item for item in snap2["schedule"]["senders"]}
    assert sender_map2[str(domain_b.id)]["warmup_started_at"] == original_warmup_ts

    # Queue two unpinned cold emails -> should distribute across BOTH mailboxes!
    cold1, cold2 = uuid4(), uuid4()
    command(
        command="queue",
        id=str(cold1),
        recipient="shop1@example.org",
        subject="Botanical Prints",
        body="Hello 1",
    )
    command(
        command="queue",
        id=str(cold2),
        recipient="shop2@example.org",
        subject="Botanical Prints",
        body="Hello 2",
    )

    now = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )
    sent_calls: list[dict] = []

    def fake_send(_session, **kwargs):
        sent_calls.append(kwargs)
        idx = len(sent_calls)
        return {
            "provider_message_id": f"gmail-msg-{idx}",
            "provider_thread_id": kwargs.get("thread_id") or f"gmail-thread-{idx}",
        }

    monkeypatch.setattr(outbox, "send_gmail_email", fake_send)

    claim1 = outbox.claim(db_session, project.id, now)
    assert claim1 is not None
    db_session.commit()
    outbox._deliver(db_session, project.id, *claim1, now=now)
    db_session.commit()

    claim2 = outbox.claim(db_session, project.id, now)
    assert claim2 is not None
    db_session.commit()
    outbox._deliver(db_session, project.id, *claim2, now=now)
    db_session.commit()

    # The two cold sends went out from two DIFFERENT mailboxes!
    assert {claim1[1], claim2[1]} == {primary.id, domain_b.id}

    # Find which cold message went out via domain_b.
    msg_b = db_session.get(OutboxMessage, (cold1, project.id))
    if msg_b is None or msg_b.connector_id != domain_b.id:
        msg_b = db_session.get(OutboxMessage, (cold2, project.id))
    assert msg_b is not None
    assert msg_b.connector_id == domain_b.id
    assert msg_b.provider_thread_id is not None
    assert msg_b.rfc_message_id == f"<{msg_b.id}@outbox.lodge>"

    # Queue a follow-up to msg_b's recipient using follow_up=True (no connector_id or thread_id).
    follow_up_id = uuid4()
    command(
        command="queue",
        id=str(follow_up_id),
        recipient=msg_b.recipient,
        subject="Re: Botanical Prints",
        body="Just checking in!",
        follow_up=True,
    )
    follow_up_row = db_session.get(OutboxMessage, (follow_up_id, project.id))
    assert follow_up_row is not None
    assert follow_up_row.connector_id == domain_b.id
    assert follow_up_row.provider_thread_id == msg_b.provider_thread_id
    assert follow_up_row.in_reply_to == msg_b.rfc_message_id

    # Disable domain_b temporarily -> primary MUST NOT steal domain_b's pinned follow-up!
    sender_b_row = db_session.get(OutboxSender, (project.id, domain_b.id))
    assert sender_b_row is not None
    sender_b_row.enabled = False
    db_session.add(sender_b_row)
    db_session.commit()

    assert outbox.claim(db_session, project.id, now + timedelta(hours=2)) is None

    # Re-enable domain_b -> domain_b claims and delivers in-thread with exact headers!
    sender_b_row.enabled = True
    db_session.add(sender_b_row)
    db_session.commit()

    claim3 = outbox.claim(db_session, project.id, now + timedelta(hours=4))
    assert claim3 is not None
    assert claim3[0] == follow_up_id
    assert claim3[1] == domain_b.id
    db_session.commit()
    outbox._deliver(db_session, project.id, *claim3, now=now + timedelta(hours=4))
    db_session.commit()

    last_call = sent_calls[-1]
    assert last_call["connector_id"] == domain_b.id
    assert last_call["thread_id"] == msg_b.provider_thread_id
    assert last_call["in_reply_to"] == msg_b.rfc_message_id
    assert last_call["references"] == msg_b.rfc_message_id

    # Per-mailbox outbox_scope targets only include that mailbox's sends.
    @contextmanager
    def _factory():
        yield db_session

    targets_b = load_project_outbox_targets(
        _factory, project_id=project.id, tenant_id=project.tenant_id, connector_id=domain_b.id
    )
    assert msg_b.recipient in targets_b.recipient_sent_after
    assert msg_b.provider_thread_id in targets_b.thread_ids
    other_recipient = (
        "shop2@example.org" if msg_b.recipient == "shop1@example.org" else "shop1@example.org"
    )
    assert other_recipient not in targets_b.recipient_sent_after


def test_reply_guards_reject_wrong_mailbox_cross_project_and_duplicate_pool(
    admin_client, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
):
    params = {"project_id": str(project.id)}
    primary = _gmail_connector(db_session, project, "Primary Gmail")
    secondary = _gmail_connector(db_session, project, "Secondary Gmail")

    other_project = Project(
        tenant_id=project.tenant_id, name="Other Project", owner_id=project.owner_id
    )
    db_session.add(other_project)
    db_session.flush()
    foreign_connector = _gmail_connector(db_session, other_project, "Foreign Gmail")

    sent_id = uuid4()
    now = datetime.now(timezone.utc)
    db_session.add(
        OutboxMessage(
            id=sent_id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_id=primary.id,
            recipient="buyer@shop.org",
            subject="Original",
            body="Hello",
            status="sent",
            queued_at=now - timedelta(hours=2),
            attempted_at=now - timedelta(hours=1),
            completed_at=now - timedelta(hours=1),
            provider_message_id="pm-1",
            provider_thread_id="pt-1",
            rfc_message_id="<orig@outbox.lodge>",
        )
    )
    db_session.commit()

    # Duplicate connector in schedule pool -> 422.
    dup = admin_client.post(
        PATH,
        params=params,
        json={
            "command": "schedule",
            "enabled": True,
            "timezone_name": "UTC",
            "starts_at": "09:00",
            "ends_at": "17:00",
            "daily_limit": 20,
            "weekdays": 127,
            "senders": [
                {"connector_id": str(primary.id), "daily_limit": 10},
                {"connector_id": str(primary.id), "daily_limit": 10},
            ],
        },
    )
    assert dup.status_code == 422

    # Empty enabled senders when enabled=True -> 409.
    empty_enabled = admin_client.post(
        PATH,
        params=params,
        json={
            "command": "schedule",
            "enabled": True,
            "timezone_name": "UTC",
            "starts_at": "09:00",
            "ends_at": "17:00",
            "daily_limit": 20,
            "weekdays": 127,
            "senders": [{"connector_id": str(primary.id), "daily_limit": 10, "enabled": False}],
        },
    )
    assert empty_enabled.status_code == 409

    # Conflicting mailbox when replying to a sent message -> 422.
    wrong_sender = admin_client.post(
        PATH,
        params=params,
        json={
            "command": "queue",
            "id": str(uuid4()),
            "recipient": "buyer@shop.org",
            "subject": "Re: Original",
            "body": "Mismatch",
            "reply_to_message_id": str(sent_id),
            "connector_id": str(secondary.id),
        },
    )
    assert wrong_sender.status_code == 422

    # Pinning a connector from another project -> 404.
    foreign_pin = admin_client.post(
        PATH,
        params=params,
        json={
            "command": "queue",
            "id": str(uuid4()),
            "recipient": "buyer@shop.org",
            "subject": "Foreign",
            "body": "Should fail",
            "connector_id": str(foreign_connector.id),
        },
    )
    assert foreign_pin.status_code == 404
