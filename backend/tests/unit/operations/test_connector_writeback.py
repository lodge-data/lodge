"""Replay-safe provider writes, QuickBooks as a registered writer, and pipeline delivery."""

import uuid
from unittest.mock import Mock

import pytest
from sqlmodel import select

from backend.core.connectors.providers.quickbooks.client import QuickBooksClient, QuickBooksError
from backend.core.connectors.providers.quickbooks.writeback import QuickBooksWriter
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteRecordType,
    get_writer,
    write_actions,
    write_record,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt


class FakeWriter:
    connector_type = "fake"
    record_types = (
        WriteRecordType(name="Contact", operations=("create", "update"), output_fields=("id",)),
    )

    def __init__(self, account="account-1"):
        self.account = account
        self.write = Mock(return_value={"id": "456"})

    def validate(self, record_type, operation, record):
        if operation == "update" and "id" not in record:
            raise ConnectorWriteError("Update requires the record id.")

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return target_key

    def account_identity(self, context):
        return self.account


def make_connection(db_session, project, connector_type="quickbooks"):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type=connector_type,
        display_name="Test connection",
        credentials_encrypted=encrypt_credentials({"realm_id": "123"}),
        status="active",
    )
    db_session.add(connector)
    db_session.commit()
    return connector


def make_context(session_factory, project, connector):
    return WriteContext(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=False,
    )


def make_client(db_session, session_factory, project):
    connector = make_connection(db_session, project)
    return QuickBooksClient(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )


ARGS = dict(record_type="Contact", operation="create", record={"name": "One"}, key="contact-1")


def test_replay_and_reconnect_return_durable_provider_receipt(db_session, session_factory, project):
    writer = FakeWriter()
    connector = make_connection(db_session, project)
    context = make_context(session_factory, project, connector)
    result = write_record(writer, context, **ARGS)
    assert write_record(writer, context, **ARGS) == result
    writer.write.assert_called_once()
    db_session.delete(db_session.get(ConnectorConfig, connector.id))
    db_session.commit()
    reconnected = make_context(session_factory, project, make_connection(db_session, project))
    writer.write.reset_mock()
    assert write_record(writer, reconnected, **ARGS) == result
    writer.write.assert_not_called()
    receipt = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).one()
    assert receipt.response == result
    assert receipt.request == {
        "record_type": "Contact",
        "operation": "create",
        "record": {"name": "One"},
    }


def test_branch_replay_uses_the_shared_provider_receipt(db_session, session_factory, project):
    writer = FakeWriter()
    context = make_context(session_factory, project, make_connection(db_session, project))
    assert write_record(writer, context, **ARGS) == {"id": "456"}
    with selected_branch_scope(uuid.uuid4()):
        assert write_record(writer, context, **ARGS) == {"id": "456"}
    writer.write.assert_called_once()


def test_receipts_are_scoped_by_the_remote_account(db_session, session_factory, project):
    context = make_context(session_factory, project, make_connection(db_session, project))
    first, second = FakeWriter("account-1"), FakeWriter("account-2")
    write_record(first, context, **ARGS)
    write_record(second, context, **ARGS)
    first.write.assert_called_once()
    second.write.assert_called_once()


def test_changed_record_cannot_reuse_accepted_key(db_session, session_factory, project):
    writer = FakeWriter()
    context = make_context(session_factory, project, make_connection(db_session, project))
    write_record(writer, context, **ARGS)
    with pytest.raises(ConnectorWriteError, match="different data"):
        write_record(writer, context, **{**ARGS, "record": {"name": "Two"}})
    writer.write.assert_called_once()


def test_uncertain_delivery_retries_with_same_provider_request_id(
    db_session, session_factory, project
):
    writer = FakeWriter()
    writer.write.side_effect = [ConnectorWriteError("timeout"), {"id": "1"}]
    context = make_context(session_factory, project, make_connection(db_session, project))
    with pytest.raises(ConnectorWriteError, match="timeout"):
        write_record(writer, context, **ARGS)
    assert write_record(writer, context, **ARGS) == {"id": "1"}
    assert writer.write.call_args_list[0] == writer.write.call_args_list[1]


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"operation": "update", "record": {"name": "x"}}, "record id"),
        ({"operation": "delete"}, "not 'delete'"),
        ({"record_type": "Invoice"}, "cannot write 'Invoice'"),
        ({"record": {}}, "nonempty record"),
        ({"key": " "}, "stable record key"),
    ],
)
def test_invalid_write_does_not_reserve_a_receipt(
    db_session, session_factory, project, override, message
):
    writer = FakeWriter()
    writer.account_identity = Mock()
    context = make_context(session_factory, project, make_connection(db_session, project))
    with pytest.raises(ConnectorWriteError, match=message):
        write_record(writer, context, **{**ARGS, **override})
    writer.account_identity.assert_not_called()
    assert db_session.exec(select(ConnectorWritebackReceipt)).first() is None


def test_failed_receipt_retains_full_provider_fault_and_trace(db_session, session_factory, project):
    connector = make_connection(db_session, project)
    context = make_context(session_factory, project, connector)
    fault = {"Fault": {"Error": [{"code": "2010", "Detail": "x" * 2500}]}}
    failure = QuickBooksError("Rejected", status_code=400, response=fault, intuit_tid="support-42")
    writer = QuickBooksWriter()
    writer.account_identity = Mock(return_value="company-123")
    client = Mock()
    client.write.side_effect = failure
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            "backend.core.connectors.providers.quickbooks.writeback._client", lambda _: client
        )
        with pytest.raises(ConnectorWriteError):
            write_record(
                writer,
                context,
                record_type="Vendor",
                operation="create",
                record={"DisplayName": "One"},
                key="vendor-failed",
            )
    receipt = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).one()
    assert receipt.last_failure == {**failure.diagnostics()}
    assert receipt.response is None


def test_quickbooks_writer_contract():
    writer = get_writer("quickbooks")
    assert isinstance(writer, QuickBooksWriter)
    names = {kind.name for kind in writer.record_types}
    assert "Invoice" in names and "TaxCode" not in names
    assert "quickbooks.Invoice.update" in write_actions("quickbooks")
    assert write_actions("jira") == ["jira.Issue.create"]
    with pytest.raises(ConnectorWriteError, match="SyncToken"):
        writer.validate("Purchase", "update", {"Id": "1"})
    with pytest.raises(ConnectorWriteError, match="cannot write records"):
        get_writer("rss_atom")
    key = writer.receipt_key(
        record_type="Vendor",
        operation="update",
        record={"Id": "1", "SyncToken": "3"},
        target_key="t",
        request_key="run-1",
    )
    assert key == "t:3"
    assert (
        writer.receipt_key(
            record_type="Vendor", operation="create", record={}, target_key="t", request_key="r"
        )
        == "t"
    )


def test_cross_project_connection_rejected_before_network(db_session, session_factory, project):
    client = make_client(db_session, session_factory, project)
    client.project_id = uuid.uuid4()
    with pytest.raises(QuickBooksError, match="unavailable"):
        client._authorization()


def test_rotated_tokens_persist_and_company_cannot_change_mid_delivery(
    db_session, session_factory, project, monkeypatch
):
    from backend.core.connectors.security.crypto import decrypt_credentials

    client = make_client(db_session, session_factory, project)
    connection = db_session.get(ConnectorConfig, client.connector_id)
    connection.credentials_encrypted = encrypt_credentials(
        {"realm_id": "123", "refresh_token": "old", "expires_at": 0}
    )
    db_session.add(connection)
    db_session.commit()
    refresh = Mock(
        return_value={"access_token": "access", "refresh_token": "rotated", "expires_in": 3600}
    )
    monkeypatch.setattr(
        "backend.core.connectors.providers.quickbooks.client.refresh_access_token", refresh
    )
    assert client._authorization()[1] == "access"
    db_session.refresh(connection)
    credentials = decrypt_credentials(connection.credentials_encrypted)
    assert credentials["refresh_token"] == "rotated"
    assert client._authorization()[1] == "access"
    refresh.assert_called_once()
    credentials["realm_id"] = "456"
    connection.credentials_encrypted = encrypt_credentials(credentials)
    db_session.add(connection)
    db_session.commit()
    with pytest.raises(QuickBooksError, match="company changed"):
        client._authorization()


@pytest.mark.parametrize("boundary", ["tenant", "disabled"])
def test_connection_scope_and_disable_checked_before_network(
    db_session, session_factory, project, boundary
):
    client = make_client(db_session, session_factory, project)
    if boundary == "tenant":
        client.tenant_id = uuid.uuid4()
    else:
        connection = db_session.get(ConnectorConfig, client.connector_id)
        connection.status = "paused"
        db_session.add(connection)
        db_session.commit()
    with pytest.raises(QuickBooksError, match="unavailable"):
        client._authorization()


def test_pipeline_queues_review_then_delivers_confirmed_record(
    db_session, session_factory, project, monkeypatch
):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        from datetime import datetime, timezone

        from backend.models.pipelines import ManagedPipelineWritebackEffect
        from backend.modules.managed_pipelines.graph.execution import ExecutionNode
        from backend.modules.managed_pipelines.runtime.writeback import (
            approve_effect,
            cancel_effect,
            dispatch_approved_effects,
            dispatch_writeback_node,
        )
        from backend.tests.support.pipeline_writebacks import _persist_notification_run

        connector = make_connection(db_session, project)
        config = {
            "connector_type": "quickbooks",
            "connector_id": str(connector.id),
            "record_type": "Vendor",
            "operation": "create",
            "record": {"DisplayName": "Supplier"},
            "record_key": "supplier-1",
        }
        run_node = _persist_notification_run(db_session, project, config=config)
        node = ExecutionNode(
            node_key=run_node.node_key,
            node_type="connector_write",
            config=config,
            dependencies=[],
            enabled=True,
        )
        dispatch_writeback_node(
            db_session,
            project=project,
            definition_node=node,
            run_node=run_node,
            run_nodes={},
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        db_session.commit()
        effect = db_session.exec(
            select(ManagedPipelineWritebackEffect).where(
                ManagedPipelineWritebackEffect.run_node_id == run_node.id
            )
        ).one()
        assert effect.status == "pending_review"
        assert effect.target_kind == "connector_write"
        assert effect.payload["connector_write"]["record_type"] == "Vendor"
        send = Mock(return_value={"Id": "20", "SyncToken": "0"})
        monkeypatch.setattr(
            "backend.modules.managed_pipelines.runtime.connector_writeback.write_record", send
        )
        assert dispatch_approved_effects(db_session).attempted == 0
        approve_effect(db_session, effect=effect, actor_id=project.owner_id)
        db_session.commit()
        assert dispatch_approved_effects(db_session).sent == 1
        assert effect.result == {
            "connector_type": "quickbooks",
            "record_type": "Vendor",
            "record": {"Id": "20", "SyncToken": "0"},
        }
        assert dispatch_approved_effects(db_session).attempted == 0
        send.assert_called_once()
        assert send.call_args.kwargs["record"] == {"DisplayName": "Supplier"}
        assert send.call_args.kwargs["key"] == "supplier-1"
        with pytest.raises(Exception, match="already terminal"):
            cancel_effect(db_session, effect=effect, actor_id=project.owner_id)


@pytest.mark.parametrize("approved", [False, True])
def test_pipeline_creator_is_not_an_unattended_write_approval(monkeypatch, approved):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from backend.modules.managed_pipelines.runtime.connector_writeback import send_connector_write

    owner = uuid.uuid4()
    effect = SimpleNamespace(
        id=uuid.uuid4(),
        target_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        approved_by=owner if approved else None,
        payload={
            "connector_write": {
                "connector_type": "quickbooks",
                "record_type": "Vendor",
                "operation": "create",
                "record": {"DisplayName": "Supplier"},
                "record_key": "supplier",
            }
        },
    )
    sender = Mock(return_value={"Id": "1"})
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector_writeback.write_record", sender
    )
    session = Mock()
    session.get.return_value = SimpleNamespace(actor_id=owner)
    send_connector_write(session, effect=effect, now=datetime.now(timezone.utc))
    context = sender.call_args.args[1]
    assert context.actor_id == owner
    assert context.background is not approved
