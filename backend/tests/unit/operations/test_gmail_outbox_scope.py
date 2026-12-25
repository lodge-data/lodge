"""Unit and security tests for Gmail outbox_threads sync scope."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
import responses
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.connectors.ingesters.record_ingester import ingest_record
from backend.core.connectors.security.accounts import require_within_selection
from backend.core.connectors.sources.base import StreamRecord, SyncMode
from backend.core.connectors.sources.gmail import GmailSource
from backend.core.connectors.sources.gmail.outbox_scope import build_recipient_queries
from backend.models.communications.outbox import OutboxMessage
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.tests.unit.operations._gmail_connector_test_helpers import (
    DEFAULT_CREDS,
    GMAIL_BASE,
    gmail_label,
    gmail_message,
)
from backend.tests.unit.misc._http_json_test_helpers import drain_stream

pytestmark = pytest.mark.unit


def _epoch_ms(moment: datetime) -> str:
    return str(int(moment.timestamp() * 1000))


def _session_factory(db_session: Session):
    @contextmanager
    def _factory():
        yield db_session

    return _factory


def _connector(db_session: Session, project: Project) -> ConnectorConfig:
    config = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="gmail",
        display_name="Project Gmail",
        credentials_encrypted="",
        config_json={"sync_scope": "outbox_threads"},
    )
    db_session.add(config)
    db_session.flush()
    return config


def _record_sent_outbox(
    db_session: Session,
    project: Project,
    *,
    recipient: str,
    sent_at: datetime,
    status: str = "sent",
) -> OutboxMessage:
    msg = OutboxMessage(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        recipient=recipient,
        subject="Partnership",
        body="Hello",
        status=status,
        queued_at=sent_at - timedelta(minutes=5),
        attempted_at=sent_at - timedelta(seconds=10),
        completed_at=sent_at,
    )
    db_session.add(msg)
    db_session.flush()
    return msg


def _record_tracked_thread(
    db_session: Session,
    project: Project,
    *,
    thread_id: str,
    sent_at: datetime,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="email_draft",
        canonical_name=f"Draft {thread_id}",
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    apply_action_writeback(
        db_session,
        entity,
        properties={
            "provider_thread_id": thread_id,
            "sent_at": sent_at.isoformat(),
        },
        authority="system",
        actor_id=None,
        operation_run_id=None,
    )
    db_session.flush()
    return entity


def test_invalid_sync_scope_is_rejected() -> None:
    with pytest.raises(ValueError, match="sync_scope"):
        GmailSource(credentials=DEFAULT_CREDS, config={"sync_scope": "everything"})


def test_recipient_queries_batch_and_reject_unsafe_addresses() -> None:
    sent_at = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    recipients = [f"buyer{i}@example.com" for i in range(12)] + [
        'bad" OR label:inbox@example.com',
        "has space@example.com",
    ]
    queries = build_recipient_queries(recipients, earliest_sent_at=sent_at, extra_query="-in:chats")
    assert len(queries) == 2
    assert all("bad" not in q and "has space" not in q for q in queries)
    assert all("(-in:chats)" in q and "after:" in q for q in queries)


@responses.activate
def test_outbox_scope_makes_no_thread_requests_when_nothing_sent(
    db_session: Session, project: Project
) -> None:
    connector = _connector(db_session, project)
    source = GmailSource(credentials=DEFAULT_CREDS, config={"sync_scope": "outbox_threads"})
    source.bind_runtime(session_factory=_session_factory(db_session), connector=connector)

    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))

    assert records == []
    assert len(responses.calls) == 0


@responses.activate
def test_outbox_scope_filters_unreplied_personal_and_historical_threads(
    db_session: Session, project: Project
) -> None:
    sent_at = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
    connector = _connector(db_session, project)
    _record_sent_outbox(db_session, project, recipient="Judy <judy@shop.org>", sent_at=sent_at)
    _record_sent_outbox(db_session, project, recipient="staff@shrine.org", sent_at=sent_at)
    _record_sent_outbox(
        db_session, project, recipient="queued@shop.org", sent_at=sent_at, status="queued"
    )
    _record_tracked_thread(db_session, project, thread_id="t-deleted", sent_at=sent_at)

    # Another project's send must not leak into this project's sync.
    other = Project(tenant_id=project.tenant_id, name="Other Project", owner_id=project.owner_id)
    db_session.add(other)
    db_session.flush()
    _record_sent_outbox(db_session, other, recipient="secret@other.org", sent_at=sent_at)

    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={
            "threads": [
                {"id": "t-sent-only"},
                {"id": "t-direct-reply"},
                {"id": "t-forwarded-reply"},
                {"id": "t-new-thread-reply"},
                {"id": "t-old-history"},
                {"id": "t-unrelated-personal"},
            ]
        },
        status=200,
    )
    responses.add(
        responses.GET, f"{GMAIL_BASE}/threads/t-deleted", json={"error": {"code": 404}}, status=404
    )
    # 1. Unreplied outbound-only thread -> skip
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/t-sent-only",
        json={
            "id": "t-sent-only",
            "messages": [
                {
                    **gmail_message(
                        "m-1",
                        sender="me@art.com",
                        recipient="judy@shop.org",
                        subject="Art",
                        body="Hello Judy",
                    ),
                    "labelIds": ["SENT"],
                    "internalDate": _epoch_ms(sent_at),
                }
            ],
        },
        status=200,
    )
    # 2. Direct reply on-thread -> keep
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/t-direct-reply",
        json={
            "id": "t-direct-reply",
            "messages": [
                {
                    **gmail_message(
                        "m-2a",
                        sender="me@art.com",
                        recipient="judy@shop.org",
                        subject="Art",
                        body="Hello Judy",
                    ),
                    "labelIds": ["SENT"],
                    "internalDate": _epoch_ms(sent_at),
                },
                {
                    **gmail_message(
                        "m-2b",
                        sender="judy@shop.org",
                        recipient="me@art.com",
                        subject="Re: Art",
                        body="Yes, let's order 50 prints!",
                    ),
                    "labelIds": ["INBOX"],
                    "internalDate": _epoch_ms(sent_at + timedelta(hours=2)),
                },
            ],
        },
        status=200,
    )
    # 3. Forwarded coworker reply on same thread -> keep
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/t-forwarded-reply",
        json={
            "id": "t-forwarded-reply",
            "messages": [
                {
                    **gmail_message(
                        "m-3a",
                        sender="me@art.com",
                        recipient="staff@shrine.org",
                        subject="Shrine prints",
                        body="Hello",
                    ),
                    "labelIds": ["SENT"],
                    "internalDate": _epoch_ms(sent_at),
                },
                {
                    **gmail_message(
                        "m-3b",
                        sender="buyer@shrine.org",
                        recipient="me@art.com",
                        subject="Re: Shrine prints",
                        body="Staff forwarded this to me.",
                    ),
                    "labelIds": ["INBOX"],
                    "internalDate": _epoch_ms(sent_at + timedelta(hours=3)),
                },
            ],
        },
        status=200,
    )
    # 4. Brand-new thread from tracked recipient after send -> keep
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/t-new-thread-reply",
        json={
            "id": "t-new-thread-reply",
            "messages": [
                {
                    **gmail_message(
                        "m-4",
                        sender="judy@shop.org",
                        recipient="me@art.com",
                        subject="Separate question",
                        body="Saw your note — call me",
                    ),
                    "labelIds": ["INBOX"],
                    "internalDate": _epoch_ms(sent_at + timedelta(hours=4)),
                }
            ],
        },
        status=200,
    )
    # 5. Pre-outreach historical email from tracked recipient -> skip
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/t-old-history",
        json={
            "id": "t-old-history",
            "messages": [
                {
                    **gmail_message(
                        "m-5",
                        sender="judy@shop.org",
                        recipient="me@art.com",
                        subject="Old receipt",
                        body="From last year",
                    ),
                    "labelIds": ["INBOX"],
                    "internalDate": _epoch_ms(sent_at - timedelta(days=30)),
                }
            ],
        },
        status=200,
    )
    # 6. Unrelated personal email -> skip
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/t-unrelated-personal",
        json={
            "id": "t-unrelated-personal",
            "messages": [
                {
                    **gmail_message(
                        "m-6",
                        sender="mom@family.com",
                        recipient="me@art.com",
                        subject="Dinner",
                        body="See you at 6",
                    ),
                    "labelIds": ["INBOX"],
                    "internalDate": _epoch_ms(sent_at + timedelta(hours=1)),
                }
            ],
        },
        status=200,
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config={"sync_scope": "outbox_threads"})
    source.bind_runtime(session_factory=_session_factory(db_session), connector=connector)

    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))

    assert [r.data["id"] for r in records] == [
        "t-direct-reply",
        "t-forwarded-reply",
        "t-new-thread-reply",
    ]
    assert all(r.data["_lodge_document_metadata"]["has_inbound_reply"] is True for r in records)
    assert "secret@other.org" not in responses.calls[0].request.url
    assert "queued@shop.org" not in responses.calls[0].request.url


@responses.activate
def test_outbox_scope_respects_allowed_label_ids(db_session: Session, project: Project) -> None:
    sent_at = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
    connector = _connector(db_session, project)
    _record_tracked_thread(db_session, project, thread_id="t-wrong-label", sent_at=sent_at)

    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={"labels": [gmail_label("Label_Work", "Work")]},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/t-wrong-label",
        json={
            "id": "t-wrong-label",
            "messages": [
                {
                    **gmail_message(
                        "m-1",
                        sender="buyer@shop.org",
                        recipient="me@art.com",
                        subject="Re: Prints",
                        body="Interested",
                    ),
                    "labelIds": ["INBOX"],
                    "internalDate": _epoch_ms(sent_at + timedelta(hours=1)),
                }
            ],
        },
        status=200,
    )

    source = GmailSource(
        credentials=DEFAULT_CREDS,
        config={"sync_scope": "outbox_threads", "label_ids": ["Label_Work"]},
    )
    source.bind_runtime(session_factory=_session_factory(db_session), connector=connector)

    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))

    assert records == []


@responses.activate
def test_outbox_scope_preview_reports_empty_state_without_listing_mailbox(
    db_session: Session, project: Project
) -> None:
    connector = _connector(db_session, project)
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={"labels": [gmail_label("INBOX", "INBOX", "system")]},
        status=200,
    )
    source = GmailSource(credentials=DEFAULT_CREDS, config={"sync_scope": "outbox_threads"})
    preview = asyncio.run(
        source.preview_sync(
            session_factory=_session_factory(db_session),
            connector=connector,
            streams=source.streams(),
        )
    )
    assert preview["query"]["sync_scope"] == "outbox_threads"
    assert preview["totals"]["records_found"] == 0
    assert preview["records"] == []
    assert any("No project outbox emails" in w for w in preview["warnings"])


def test_sync_scope_narrowing_allowed_and_widening_blocked() -> None:
    # Narrowing from unset or mailbox -> outbox_threads is allowed.
    require_within_selection("gmail", {}, {"sync_scope": "outbox_threads"})
    require_within_selection("gmail", {"sync_scope": "mailbox"}, {"sync_scope": "outbox_threads"})
    require_within_selection(
        "gmail", {"sync_scope": "outbox_threads"}, {"sync_scope": "outbox_threads"}
    )

    # Widening outbox_threads -> mailbox or unset must fail.
    with pytest.raises(HTTPException) as exc:
        require_within_selection(
            "gmail", {"sync_scope": "outbox_threads"}, {"sync_scope": "mailbox"}
        )
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        require_within_selection("gmail", {"sync_scope": "outbox_threads"}, {})
    assert exc.value.status_code == 403

    # Unknown values or non-gmail connectors must fail.
    with pytest.raises(HTTPException) as exc:
        require_within_selection("gmail", {}, {"sync_scope": "unknown"})
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        require_within_selection("slack", {}, {"sync_scope": "outbox_threads"})
    assert exc.value.status_code == 403


def test_record_ingester_forwards_document_metadata() -> None:
    captured: dict[str, Any] = {}

    class _FakePipeline:
        async def process_file(self, **kwargs: Any) -> Any:
            captured.update(kwargs)
            return SimpleNamespace(status="processed", document_id=uuid.uuid4(), error=None)

    stream = SimpleNamespace(name="threads", primary_key="id")
    connector = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    record = StreamRecord(
        data={
            "id": "t-1",
            "_lodge_document_title": "Gmail: Hello",
            "_lodge_document_text": "Thread text",
            "_lodge_document_metadata": {"has_inbound_reply": True},
        }
    )
    result = asyncio.run(
        ingest_record(
            record=record,
            stream=stream,  # type: ignore[arg-type]
            connector=connector,  # type: ignore[arg-type]
            pipeline=_FakePipeline(),
            session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        )
    )
    assert result.status == "processed"
    assert captured["extra_metadata"] == {"has_inbound_reply": True}
