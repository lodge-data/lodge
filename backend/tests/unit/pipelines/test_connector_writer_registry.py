"""The writer registry contract every two-way connector meets, and a real receipt round trip."""

import inspect
import uuid

import pytest
from sqlmodel import select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.writers import (
    _WRITERS,
    ConnectorWriteError,
    WriteContext,
    _load_writers,
    get_writer,
    write_actions,
    write_record,
    write_record_types,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.tests.support.connector_writer_fakes import Reply

_load_writers()
WRITERS = sorted(_WRITERS)


def test_collaboration_apps_register_writers():
    assert {"slack", "asana", "google_drive", "quickbooks"} <= set(WRITERS)
    assert "slack.Message.update" in write_actions("slack")
    assert {"asana.Task.create", "asana.Task.update", "asana.Story.create"} <= set(
        write_actions("asana")
    )
    assert {"google_drive.Row.create", "google_drive.Row.update", "google_drive.Row.move"} <= set(
        write_actions("google_drive")
    )


@pytest.mark.parametrize("connector_type", WRITERS)
def test_writer_meets_the_contract(connector_type):
    writer = get_writer(connector_type)
    assert writer.connector_type == connector_type
    assert "request_key" in inspect.signature(writer.receipt_key).parameters
    for kind in write_record_types(connector_type):
        described = kind.as_dict()
        assert described["label"] and described["operations"] and described["output_fields"]
        names = [field["name"] for field in described["fields"]]
        assert len(names) == len(set(names))
        for field in described["fields"]:
            assert field["kind"] in {"text", "list", "mapping", "json"}
            assert set(field["required_for"]) <= set(kind.operations)


@pytest.mark.parametrize(
    ("connector_type", "record_type", "record"),
    [
        ("slack", "Message", {"channel": "C1A", "text": "x"}),
        ("asana", "Task", {"name": "x", "projects": ["1"]}),
        ("asana", "Story", {"task": "1", "text": "x"}),
        ("google_drive", "Row", {"spreadsheet_id": "s", "sheet": "t", "values": {"a": 1}}),
    ],
)
def test_append_style_creates_are_one_write_per_request(connector_type, record_type, record):
    writer = get_writer(connector_type)
    keys = {
        writer.receipt_key(
            record_type=record_type,
            operation="create",
            record=record,
            target_key="same-object",
            request_key=request,
        )
        for request in ("run-1", "run-2")
    }
    assert len(keys) == 2


def test_slack_message_round_trip_through_a_real_connection_and_receipt(
    db_session, session_factory, project, writer_api
):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="slack",
        display_name="Acme Slack",
        config_json={"workspace_id": "TFREE", "channel_ids": ["C1A"]},
        credentials_encrypted=encrypt_credentials({"access_token": "xoxb-live"}),
        status="active",
    )
    db_session.add(connector)
    db_session.commit()
    write_context = WriteContext(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=True,
    )
    writer_api.on("GET", "/api/auth.test", *[Reply(body={"ok": True, "team_id": "TFREE"})] * 2)
    writer_api.on(
        "POST", "/api/chat.postMessage", Reply(body={"ok": True, "channel": "C1A", "ts": "9.1"})
    )
    writer = get_writer("slack")
    record = {"channel": "C1A", "text": "Athlete moved to Terminated"}

    for _ in range(2):
        result = write_record(
            writer,
            write_context,
            record_type="Message",
            operation="create",
            record=record,
            key="run-1",
        )

    assert result == {"channel": "C1A", "ts": "9.1"}
    assert len(writer_api.calls("POST", "/api/chat.postMessage")) == 1
    receipt = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).one()
    assert receipt.id == uuid.uuid5(project.id, "slack:TFREE:Message:create:run-1")
    assert receipt.response == result


def test_a_connection_of_another_app_cannot_write_slack(db_session, session_factory, project):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="asana",
        display_name="Asana",
        credentials_encrypted=encrypt_credentials({"access_token": "pat"}),
        status="active",
    )
    db_session.add(connector)
    db_session.commit()
    write_context = WriteContext(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=True,
    )
    with pytest.raises(ConnectorWriteError, match="slack connection is unavailable"):
        get_writer("slack").account_identity(write_context)
