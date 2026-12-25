"""Quo write contracts, provider requests and uncertain-delivery safety."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from sqlmodel import select

from backend.core.connectors.providers.quo import writeback
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    get_writer,
    write_record,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt


def test_catalog_advertises_quos_writes():
    actions = {kind.name: kind.operations for kind in get_writer("quo").record_types}
    assert actions == {
        "Message": ("create",),
        "Contact": ("create", "update"),
        "Task": ("create", "update"),
        "Conversation": ("update",),
    }


@pytest.mark.parametrize(
    "record",
    [
        {"from": "PN1", "to": ["not a phone"], "content": "Hello"},
        {"from": "PN1", "to": ["+15555550123"], "content": "x" * 1601},
        {"from": "https://evil.invalid", "to": ["+15555550123"], "content": "Hello"},
        {"from": "PN1", "to": ["+15555550123", "+15555550123"], "content": "Hello"},
    ],
)
def test_invalid_text_is_rejected(record):
    with pytest.raises(ConnectorWriteError):
        get_writer("quo").validate("Message", "create", record)


def test_http_uses_raw_api_key_and_refuses_redirects(monkeypatch):
    calls = []

    def request(client, method, url, **kwargs):
        calls.append((method, url, kwargs, client.follow_redirects))
        return httpx.Response(
            202,
            json={"data": {"id": "AC1", "status": "queued"}},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx.Client, "request", request)
    result = writeback._request("POST", "/messages", "fixture-key", body={"content": "Hello"})
    assert result["id"] == "AC1"
    assert calls[0][1] == "https://api.quo.com/v1/messages"
    assert calls[0][2]["headers"]["Authorization"] == "fixture-key"
    assert calls[0][3] is False


def test_quos_conversation_response_is_not_wrapped(monkeypatch):
    monkeypatch.setattr(
        httpx.Client,
        "request",
        lambda *a, **kw: httpx.Response(
            200,
            json={"id": "CN1"},
            request=httpx.Request("POST", "https://api.quo.com/v1/conversations/CN1/mark-as-read"),
        ),
    )
    assert writeback._request("POST", "/conversations/CN1/mark-as-read", "fixture") == {"id": "CN1"}


def test_contact_update_preserves_other_fields_and_checks_review(monkeypatch):
    writer = get_writer("quo")
    monkeypatch.setattr(
        writeback, "write_connection", lambda *a: SimpleNamespace(secrets={"api_key": "fixture"})
    )
    current = {
        "id": "CT1",
        "updatedAt": "v1",
        "defaultFields": {
            "firstName": "Old",
            "emails": [{"name": "work", "value": "a@example.invalid"}],
            "phoneNumbers": [],
        },
        "customFields": [{"key": "priority", "value": "high"}],
    }
    calls = []

    def request(method, path, token, **kwargs):
        calls.append((method, path, kwargs))
        return current if method == "GET" else {"id": "CT1", "updatedAt": "v2"}

    monkeypatch.setattr(writeback, "_request", request)
    record = {"id": "CT1", "updatedAt": "v1", "firstName": "New"}
    writer.validate("Contact", "update", record)
    writer.write(
        SimpleNamespace(before_write=None),
        record_type="Contact",
        operation="update",
        record=record,
        request_id="fixture",
    )
    assert calls[1][2]["body"]["defaultFields"]["emails"] == current["defaultFields"]["emails"]
    assert calls[1][2]["body"]["customFields"] == current["customFields"]
    assert calls[1][2]["body"]["defaultFields"]["firstName"] == "New"
    calls.clear()
    with pytest.raises(ConnectorWriteError, match="changed after review"):
        writer.write(
            SimpleNamespace(before_write=None),
            record_type="Contact",
            operation="update",
            record={**record, "updatedAt": "old"},
            request_id="fixture",
        )
    assert len(calls) == 1


class FencedWriter:
    connector_type = "fake"
    requires_dispatch_fence = True
    record_types = (
        writeback.WriteRecordType(name="Message", operations=("create",), output_fields=("id",)),
    )

    def __init__(self, outcome):
        self.write = Mock(side_effect=outcome)

    def validate(self, *args):
        pass

    def account_identity(self, context):
        return "fixture-account"


def _context(db_session, session_factory, project):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="quo",
        status="active",
        credentials_encrypted=encrypt_credentials({"api_key": "fixture"}),
    )
    db_session.add(connector)
    db_session.commit()
    return WriteContext(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=False,
    )


def test_timeout_or_crash_never_replays_send(db_session, session_factory, project):
    context = _context(db_session, session_factory, project)
    args = dict(
        record_type="Message", operation="create", record={"content": "hello"}, key="request-1"
    )
    writer = FencedWriter(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        write_record(writer, context, **args)
    with pytest.raises(ConnectorWriteError, match="may have reached"):
        write_record(writer, context, **args)
    writer.write.assert_called_once()
    receipt = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).one()
    assert receipt.last_failure == {"dispatch_uncertain": True}


def test_definite_refusal_can_retry_and_success_is_replayed(db_session, session_factory, project):
    context = _context(db_session, session_factory, project)
    args = dict(
        record_type="Message",
        operation="create",
        record={"content": "hello"},
        key=str(uuid.uuid4()),
    )
    writer = FencedWriter(
        [
            ConnectorWriteError(
                "rate limited", status_code=429, provider_details={"definitely_not_sent": True}
            ),
            {"id": "AC1"},
        ]
    )
    with pytest.raises(ConnectorWriteError, match="rate limited"):
        write_record(writer, context, **args)
    assert write_record(writer, context, **args) == {"id": "AC1"}
    assert write_record(writer, context, **args) == {"id": "AC1"}
    assert writer.write.call_count == 2


def test_quo_message_through_grants_receipt_and_http(
    db_session, session_factory, project, monkeypatch
):
    context = _context(db_session, session_factory, project)
    calls = []

    def request(client, method, url, **kwargs):
        calls.append((method, url, kwargs))
        return httpx.Response(
            202,
            json={"data": {"id": "AC123", "status": "queued"}},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx.Client, "request", request)
    before = Mock()
    context = WriteContext(**{**context.__dict__, "before_write": before})
    args = dict(
        record_type="Message",
        operation="create",
        record={"from": "PN1", "to": ["+15555550123"], "content": "Hello"},
        key="approved-message-1",
    )
    writer = get_writer("quo")
    assert write_record(writer, context, **args)["id"] == "AC123"
    assert write_record(writer, context, **args)["id"] == "AC123"
    assert len(calls) == 1
    assert calls[0][2]["headers"]["Authorization"] == "fixture"
    before.assert_called_once()


def test_task_status_checks_revision_and_uses_correct_endpoint(monkeypatch):
    writer = get_writer("quo")
    monkeypatch.setattr(
        writeback, "write_connection", lambda *a: SimpleNamespace(secrets={"api_key": "fixture"})
    )
    calls = []

    def request(method, path, token, **kwargs):
        calls.append((method, path))
        return {"taskId": "TK1", "revision": "v1"}

    monkeypatch.setattr(writeback, "_request", request)
    record = {"taskId": "TK1", "revision": "v1", "status": "completed"}
    writer.validate("Task", "update", record)
    writer.write(
        SimpleNamespace(before_write=None),
        record_type="Task",
        operation="update",
        record=record,
        request_id="fixture",
    )
    assert calls == [("GET", "/tasks/TK1"), ("POST", "/tasks/TK1/complete")]
    calls.clear()
    with pytest.raises(ConnectorWriteError, match="changed after review"):
        writer.write(
            SimpleNamespace(before_write=None),
            record_type="Task",
            operation="update",
            record={**record, "revision": "old"},
            request_id="fixture",
        )
    assert calls == [("GET", "/tasks/TK1")]


@pytest.mark.parametrize(
    ("record_type", "operation", "record", "expected_path", "expected_id"),
    [
        (
            "Contact",
            "create",
            {"firstName": "Alex", "emails": ["alex@example.invalid"]},
            "/contacts",
            "CT1",
        ),
        ("Task", "create", {"title": "Call back", "description": "Follow up"}, "/tasks", "TK1"),
        (
            "Conversation",
            "update",
            {"id": "CN1", "status": "done"},
            "/conversations/CN1/mark-as-done",
            "CN1",
        ),
    ],
)
def test_write_actions_use_expected_provider_paths(
    monkeypatch, record_type, operation, record, expected_path, expected_id
):
    writer = get_writer("quo")
    monkeypatch.setattr(
        writeback, "write_connection", lambda *a: SimpleNamespace(secrets={"api_key": "fixture"})
    )
    calls = []

    def request(method, path, token, **kwargs):
        calls.append((method, path, kwargs.get("body")))
        return {"taskId" if record_type == "Task" else "id": expected_id}

    monkeypatch.setattr(writeback, "_request", request)
    writer.validate(record_type, operation, record)
    writer.write(
        SimpleNamespace(before_write=None),
        record_type=record_type,
        operation=operation,
        record=record,
        request_id="fixture",
    )
    assert calls[0][0:2] == ("POST", expected_path)
    if record_type == "Contact":
        assert calls[0][2]["defaultFields"]["emails"] == [
            {"name": "other", "value": "alex@example.invalid"}
        ]


def test_wrong_project_or_tenant_cannot_load_quo_key(db_session, session_factory, project):
    context = _context(db_session, session_factory, project)
    writer = get_writer("quo")
    for override in ({"project_id": uuid.uuid4()}, {"tenant_id": uuid.uuid4()}):
        foreign = WriteContext(**{**context.__dict__, **override})
        with pytest.raises(ConnectorWriteError, match="unavailable in this project"):
            writer.account_identity(foreign)


def test_concurrent_replay_sends_only_once(owner_engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from sqlmodel import Session

    from backend.models.access.users import User
    from backend.models.projects.projects import Project
    from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

    with Session(owner_engine) as session:
        user = User(
            email=f"quo-{uuid.uuid4()}@example.invalid",
            display_name="Quo test",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
        session.add(user)
        session.flush()
        project = Project(
            name="Quo concurrency", owner_id=user.id, tenant_id=DEFAULT_TEST_TENANT_ID
        )
        session.add(project)
        session.flush()
        connector = ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="quo",
            status="active",
            credentials_encrypted=encrypt_credentials({"api_key": "fixture"}),
        )
        session.add(connector)
        session.commit()
        project_id, connector_id, user_id = project.id, connector.id, user.id

    context = WriteContext(
        session_factory=lambda: Session(owner_engine),
        connector_id=connector_id,
        project_id=project_id,
        tenant_id=DEFAULT_TEST_TENANT_ID,
        actor_id=None,
        background=False,
    )
    started, release = Event(), Event()

    def send(context, **kwargs):
        started.set()
        assert release.wait(10)
        return {"id": "AC1"}

    writer = FencedWriter(send)
    args = dict(
        record_type="Message", operation="create", record={"content": "hello"}, key="concurrent"
    )
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(write_record, writer, context, **args)
            if not started.wait(10):
                release.set()
                first.result(timeout=5)
                pytest.fail("The first write never reached the provider")
            second = pool.submit(write_record, writer, context, **args)
            release.set()
            assert first.result(timeout=15) == {"id": "AC1"}
            assert second.result(timeout=15) == {"id": "AC1"}
        writer.write.assert_called_once()
    finally:
        with Session(owner_engine) as session:
            project = session.get(Project, project_id)
            if project:
                session.delete(project)
            user = session.get(User, user_id)
            if user:
                session.delete(user)
            session.commit()


def test_quos_429_is_definitely_rejected_and_preserves_retry_after(monkeypatch):
    def request(client, method, url, **kwargs):
        return httpx.Response(
            429,
            headers={"Retry-After": "12"},
            json={"error": "rate limited"},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx.Client, "request", request)
    with pytest.raises(ConnectorWriteError) as error:
        writeback._request("POST", "/messages", "fixture", body={"content": "Hello"})
    assert error.value.provider_details["definitely_not_sent"] is True
    assert error.value.provider_details["retry_after_seconds"] == 12


def test_quos_500_warns_delivery_is_uncertain(monkeypatch):
    def request(client, method, url, **kwargs):
        return httpx.Response(
            500, json={"error": "unavailable"}, request=httpx.Request(method, url)
        )

    monkeypatch.setattr(httpx.Client, "request", request)
    with pytest.raises(ConnectorWriteError, match="may have accepted") as error:
        writeback._request("POST", "/messages", "fixture", body={"content": "Hello"})
    assert error.value.provider_details["definitely_not_sent"] is False
