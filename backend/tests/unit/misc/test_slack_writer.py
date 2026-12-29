"""Slack Message writes: validation, replay keys, delivery, and provider failures."""

import pytest

from backend.core.connectors.providers.slack.writeback import SlackWriter
from backend.core.connectors.writers import ConnectorWriteError
from backend.tests.support.connector_writer_fakes import Reply, stub_connection

MODULE = "backend.core.connectors.providers.slack.writeback"
BOT = {"access_token": "xoxb-test"}
OK_POST = Reply(body={"ok": True, "channel": "D1", "ts": "1700.0001"})


def write(write_context, record, operation="create", request_id="receipt-1"):
    return SlackWriter().write(
        write_context,
        record_type="Message",
        operation=operation,
        record=record,
        request_id=request_id,
    )


@pytest.mark.parametrize(
    ("operation", "record", "message"),
    [
        ("create", {"channel": "C1A", "user": "U1A", "text": "x"}, "not both"),
        ("create", {"text": "x"}, "not both"),
        ("create", {"channel": "C1A"}, "requires text"),
        ("create", {"channel": "C1A", "text": "x", "blocks": []}, "does not accept blocks"),
        ("create", {"channel": "general", "text": "x"}, "channel ID"),
        ("create", {"user": "owner", "text": "x"}, "user ID"),
        ("create", {"channel": "C1A", "text": "x", "copy": ["U1A", "U1A"]}, "more than once"),
        ("create", {"channel": "C1A", "text": "x", "thread_ts": "yesterday"}, "timestamp"),
        ("create", {"channel": "C1A", "text": "x" * 40_001}, "40000"),
        ("update", {"channel": "C1A", "text": "x"}, "its ts"),
        ("update", {"ts": "1.2", "text": "x"}, "its channel"),
    ],
)
def test_invalid_messages_are_refused_before_any_request(operation, record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        SlackWriter().validate("Message", operation, record)


def test_each_request_posts_its_own_message_and_each_edit_is_its_own_write():
    writer = SlackWriter()
    record = {"channel": "C1A", "text": "Owner alert"}
    first = writer.receipt_key(
        record_type="Message", operation="create", record=record, target_key="e", request_key="r1"
    )
    second = writer.receipt_key(
        record_type="Message", operation="create", record=record, target_key="e", request_key="r2"
    )
    assert first == "r1" and second == "r2"
    edit = {"channel": "C1A", "ts": "1.2", "text": "v1"}
    keys = {
        writer.receipt_key(
            record_type="Message",
            operation="update",
            record={**edit, "text": text},
            target_key="e",
            request_key=request,
        )
        for text, request in [("v1", "r1"), ("v1", "r2"), ("v2", "r1")]
    }
    assert len(keys) == 2
    assert all(key.startswith("C1A:1.2:") for key in keys)


def test_owner_dm_copies_the_backup_into_the_conversation(
    monkeypatch, writer_api, write_context, write_events
):
    stub = stub_connection(monkeypatch, MODULE, BOT)
    writer_api.on(
        "GET",
        "/api/users.lookupByEmail",
        Reply(body={"ok": True, "user": {"id": "UBACKUP"}}),
        Reply(body={"ok": True, "user": {"id": "UOWNER"}}),
    )
    writer_api.on(
        "POST", "/api/conversations.open", Reply(body={"ok": True, "channel": {"id": "G9"}})
    )
    writer_api.on("POST", "/api/chat.postMessage", OK_POST)

    result = write(
        write_context,
        {"user": "owner@acme.test", "text": "Contract due", "copy": ["b@acme.test"]},
    )

    assert result == {"channel": "D1", "ts": "1700.0001"}
    assert stub.actions == ["slack.Message.create"]
    assert writer_api.body(2) == {"users": "UOWNER,UBACKUP"}
    post = writer_api.body(3)
    assert post["channel"] == "G9"
    assert post["text"] == "Contract due\ncc <@UBACKUP>"
    assert post["metadata"]["event_payload"] == {"request_id": "receipt-1"}
    assert writer_api.requests[3].headers["authorization"] == "Bearer xoxb-test"
    assert write_events[-2:] == ["before_write", "POST /api/chat.postMessage"]
    assert write_events.count("before_write") == 1


def test_channel_post_in_a_thread_and_edit(monkeypatch, writer_api, write_context):
    stub_connection(monkeypatch, MODULE, BOT)
    writer_api.on("POST", "/api/chat.postMessage", OK_POST)
    writer_api.on(
        "POST", "/api/chat.update", Reply(body={"ok": True, "channel": "C1A", "ts": "1.2"})
    )

    write(write_context, {"channel": "C1A", "text": "Escalation", "thread_ts": "1.1"})
    edited = write(write_context, {"channel": "C1A", "ts": "1.2", "text": "Resolved"}, "update")

    assert writer_api.body(0)["thread_ts"] == "1.1"
    assert writer_api.body(1) == {
        "channel": "C1A",
        "ts": "1.2",
        "text": "Resolved",
        "blocks": [],
    }
    assert edited == {"channel": "C1A", "ts": "1.2"}


def test_slack_refusal_keeps_the_request_id_and_full_response(
    monkeypatch, writer_api, write_context
):
    stub_connection(monkeypatch, MODULE, BOT)
    refusal = {"ok": False, "error": "channel_not_found"}
    writer_api.on(
        "POST",
        "/api/chat.postMessage",
        Reply(body=refusal, headers={"x-slack-req-id": "req-77"}),
    )

    with pytest.raises(ConnectorWriteError, match="Invite it") as caught:
        write(write_context, {"channel": "C1A", "text": "x"})

    assert caught.value.provider_details == {"x-slack-req-id": "req-77"}
    assert caught.value.response == refusal
    assert len(writer_api.requests) == 1


def test_rate_limit_reports_the_wait_without_retrying(monkeypatch, writer_api, write_context):
    stub_connection(monkeypatch, MODULE, BOT)
    writer_api.on(
        "POST",
        "/api/chat.postMessage",
        Reply(
            status=429,
            body={"ok": False, "error": "ratelimited"},
            headers={"Retry-After": "30", "x-slack-req-id": "req-1"},
        ),
    )

    with pytest.raises(ConnectorWriteError, match="retry after 30 seconds") as caught:
        write(write_context, {"channel": "C1A", "text": "x"})

    assert caught.value.status_code == 429
    assert caught.value.provider_details == {"x-slack-req-id": "req-1", "retry_after_seconds": 30}
    assert len(writer_api.requests) == 1


def test_revoked_token_is_retired(monkeypatch, writer_api, write_context):
    stub = stub_connection(monkeypatch, MODULE, BOT)
    writer_api.on(
        "POST", "/api/chat.postMessage", Reply(body={"ok": False, "error": "invalid_auth"})
    )

    with pytest.raises(ConnectorWriteError, match="invalid_auth"):
        write(write_context, {"channel": "C1A", "text": "x"})

    assert stub.retired == ["xoxb-test"]


def test_user_tokens_cannot_write(monkeypatch, writer_api, write_context):
    stub_connection(monkeypatch, MODULE, {"access_token": "xoxp-person"})

    with pytest.raises(ConnectorWriteError, match="bot token"):
        write(write_context, {"channel": "C1A", "text": "x"})

    assert writer_api.requests == []


def test_receipts_are_scoped_to_the_connected_workspace(monkeypatch, writer_api, write_context):
    stub_connection(monkeypatch, MODULE, BOT, {"workspace_id": "TFREE"})
    writer_api.on(
        "GET",
        "/api/auth.test",
        Reply(body={"ok": True, "team_id": "TFREE"}),
        Reply(body={"ok": True, "team_id": "TOTHER"}),
    )

    assert SlackWriter().account_identity(write_context) == "slack:TFREE"
    with pytest.raises(ConnectorWriteError, match="different workspace"):
        SlackWriter().account_identity(write_context)
