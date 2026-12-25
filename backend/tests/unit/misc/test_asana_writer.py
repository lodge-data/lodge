"""Asana Task and Story writes: validation, replay keys, preconditions, and failures."""

import pytest

from backend.core.connectors.providers.asana.writeback import AsanaWriter
from backend.core.connectors.writers import ConnectorWriteError
from backend.tests.support.connector_writer_fakes import Reply, stub_connection

MODULE = "backend.core.connectors.providers.asana.writeback"
TOKEN = {"access_token": "pat-1"}
TASK = {"gid": "900", "permalink_url": "https://app.asana.com/0/1/900", "modified_at": "t2"}


def write(write_context, record_type, operation, record):
    return AsanaWriter().write(
        write_context, record_type=record_type, operation=operation, record=record, request_id="r"
    )


@pytest.mark.parametrize(
    ("record_type", "operation", "record", "message"),
    [
        ("Task", "create", {"projects": ["1"]}, "requires a name"),
        ("Task", "create", {"name": "Follow up"}, "at least one project"),
        ("Task", "create", {"name": "x", "projects": ["roster"]}, "numeric Asana ID"),
        ("Task", "create", {"name": "x", "projects": ["1"], "due_on": "Friday"}, "YYYY-MM-DD"),
        ("Task", "create", {"name": "x", "projects": ["1"], "assignee": "Pat"}, "assignee"),
        ("Task", "create", {"name": "x", "projects": ["1"], "tags": ["a"]}, "does not accept"),
        ("Task", "create", {"name": "x", "workspace": "1", "custom_fields": {"a": 1}}, "custom"),
        ("Task", "update", {"task": "900"}, "at least one field"),
        ("Task", "update", {"name": "x"}, "numeric Asana ID"),
        ("Story", "create", {"task": "900", "text": " "}, "requires text"),
    ],
)
def test_invalid_records_are_refused(record_type, operation, record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        AsanaWriter().validate(record_type, operation, record)


def test_receipt_keys():
    writer = AsanaWriter()
    assert (
        writer.receipt_key(
            record_type="Task",
            operation="create",
            record={"name": "x"},
            target_key="athlete-1",
            request_key="run-1",
        )
        == "run-1"
    )
    assert (
        writer.receipt_key(
            record_type="Task",
            operation="update",
            record={"task": "900", "modified_at": "t1", "name": "x"},
            target_key="athlete-1",
            request_key="run-2",
        )
        == "900:t1:run-2"
    )


def test_status_change_opens_a_task(monkeypatch, writer_api, write_context, write_events):
    stub = stub_connection(monkeypatch, MODULE, TOKEN)
    writer_api.on("POST", "/api/1.0/tasks", Reply(status=201, body={"data": TASK}))

    result = write(
        write_context,
        "Task",
        "create",
        {
            "name": "Send renewal",
            "projects": ["11"],
            "assignee": "owner@acme.test",
            "due_on": "2026-11-01",
            "custom_fields": {"55": "Terminated"},
        },
    )

    assert result == TASK
    assert stub.actions == ["asana.Task.create"]
    assert writer_api.body(0) == {
        "data": {
            "name": "Send renewal",
            "projects": ["11"],
            "assignee": "owner@acme.test",
            "due_on": "2026-11-01",
            "custom_fields": {"55": "Terminated"},
        }
    }
    assert writer_api.requests[0].url.params["opt_fields"] == "gid,permalink_url,modified_at"
    assert write_events == ["before_write", "POST /api/1.0/tasks"]


def test_stale_update_is_refused_before_changing_the_task(monkeypatch, writer_api, write_context):
    stub_connection(monkeypatch, MODULE, TOKEN)
    writer_api.on("GET", "/api/1.0/tasks/900", Reply(body={"data": {**TASK, "projects": []}}))

    with pytest.raises(ConnectorWriteError, match="changed after it was reviewed") as caught:
        write(write_context, "Task", "update", {"task": "900", "modified_at": "t1", "name": "New"})

    assert caught.value.status_code == 409
    assert [r.method for r in writer_api.requests] == ["GET"]


def test_update_changes_fields_and_adds_missing_projects(
    monkeypatch, writer_api, write_context, write_events
):
    stub_connection(monkeypatch, MODULE, TOKEN)
    writer_api.on(
        "GET", "/api/1.0/tasks/900", Reply(body={"data": {**TASK, "projects": [{"gid": "11"}]}})
    )
    writer_api.on("PUT", "/api/1.0/tasks/900", Reply(body={"data": {**TASK, "modified_at": "t3"}}))
    writer_api.on("POST", "/api/1.0/tasks/900/addProject", Reply(body={"data": {}}))

    result = write(
        write_context,
        "Task",
        "update",
        {"task": "900", "modified_at": "t2", "notes": "Signed", "projects": ["11", "12"]},
    )

    assert result["modified_at"] == "t3"
    assert writer_api.body(1) == {"data": {"notes": "Signed"}}
    assert writer_api.body(2) == {"data": {"project": "12"}}
    assert write_events.count("before_write") == 2


def test_comment_on_a_task(monkeypatch, writer_api, write_context):
    stub = stub_connection(monkeypatch, MODULE, TOKEN)
    writer_api.on(
        "POST", "/api/1.0/tasks/900/stories", Reply(status=201, body={"data": {"gid": "7"}})
    )

    assert write(write_context, "Story", "create", {"task": "900", "text": "Called agent"}) == {
        "gid": "7"
    }
    assert stub.actions == ["asana.Story.create"]
    assert writer_api.body(0) == {"data": {"text": "Called agent"}}


def test_server_error_keeps_asanas_support_phrase(monkeypatch, writer_api, write_context):
    stub_connection(monkeypatch, MODULE, TOKEN)
    failure = {"errors": [{"message": "Server Error", "phrase": "6 sad squid snuggle softly"}]}
    writer_api.on(
        "POST",
        "/api/1.0/tasks/900/stories",
        Reply(status=500, body=failure, headers={"x-request-id": "abc"}),
    )

    with pytest.raises(ConnectorWriteError, match="HTTP 500") as caught:
        write(write_context, "Story", "create", {"task": "900", "text": "x"})

    assert caught.value.provider_details == {
        "x-request-id": "abc",
        "asana_phrase": "6 sad squid snuggle softly",
    }
    assert caught.value.response == failure


def test_rate_limit_reports_the_wait(monkeypatch, writer_api, write_context):
    stub_connection(monkeypatch, MODULE, TOKEN)
    writer_api.on(
        "POST",
        "/api/1.0/tasks",
        Reply(status=429, body={"errors": []}, headers={"Retry-After": "12"}),
    )

    with pytest.raises(ConnectorWriteError, match="retry after 12 seconds") as caught:
        write(write_context, "Task", "create", {"name": "x", "projects": ["1"]})

    assert caught.value.provider_details["retry_after_seconds"] == 12
    assert len(writer_api.requests) == 1


def test_revoked_token_is_retired(monkeypatch, writer_api, write_context):
    stub = stub_connection(monkeypatch, MODULE, TOKEN)
    writer_api.on("POST", "/api/1.0/tasks", Reply(status=401, body={"errors": [{"message": "No"}]}))

    with pytest.raises(ConnectorWriteError):
        write(write_context, "Task", "create", {"name": "x", "projects": ["1"]})

    assert stub.retired == ["pat-1"]
