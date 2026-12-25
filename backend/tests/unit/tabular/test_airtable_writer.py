import pytest

from backend.api.connectors.oauth_access import provider_for_access
from backend.core.connectors.oauth.catalog_apps import AIRTABLE_OAUTH
from backend.core.connectors.writers import ConnectorWriteError, get_writer, validate_write
from backend.tests.support.connector_writer_fakes import Reply, stub_connection

MODULE = "backend.core.connectors.providers.airtable_writeback"
RECORD = {"base": "appA", "table": "tblB", "fields": {"Count": 0}}


@pytest.mark.parametrize("operation, method", [("update", "PATCH"), ("create", "POST")])
def test_reviewed_record_delivery(
    monkeypatch, writer_api, write_context, write_events, operation, method
):
    grant = stub_connection(monkeypatch, MODULE, {"api_key": "token"}, {"base_ids": ["appA"]})
    record = dict(RECORD)
    path = "/v0/appA/tblB"
    if operation == "update":
        record["id"] = "recC"
        path += "/recC"
    reply = {"id": "recC", "fields": record["fields"], "createdTime": "2026-01-01"}
    writer_api.on(method, path, Reply(body=reply))
    writer = get_writer("airtable")
    validate_write(writer, "Record", operation, record)
    assert (
        writer.write(
            write_context, record_type="Record", operation=operation, record=record, request_id="r"
        )
        == reply
    )
    assert grant.actions == [f"airtable.Record.{operation}"]
    assert write_events == ["before_write", f"{method} {path}"]
    assert writer_api.body(0) == {"fields": record["fields"]}


def test_connection_base_filter_applies_before_send(monkeypatch, writer_api, write_context):
    stub_connection(monkeypatch, MODULE, {"api_key": "token"}, {"base_ids": ["appB"]})
    with pytest.raises(ConnectorWriteError, match="outside"):
        get_writer("airtable").write(
            write_context, record_type="Record", operation="create", record=RECORD, request_id="r"
        )
    assert not writer_api.requests


def test_write_scope_requires_write_consent():
    assert provider_for_access(AIRTABLE_OAUTH, ["read"]).scopes == ("schema.bases:read",)
    assert (
        "data.records:write"
        in provider_for_access(AIRTABLE_OAUTH, ["airtable.Record.update"]).scopes
    )
