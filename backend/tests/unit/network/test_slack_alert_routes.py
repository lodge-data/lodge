"""Alerts reach Slack through the governed connector write path.

An operational rule's action and a pipeline notification step with a Slack
destination both end in one Slack ``Message`` create through the registered
writer, with a receipt per firing or delivery.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from sqlmodel import select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.operational_rules import OperationalRule
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.operations.connector_write import execute
from backend.modules.ontology.rules.evaluate import evaluate_rule
from backend.tests.support.connector_writer_fakes import Reply

pytestmark = pytest.mark.unit


def slack_connection(db_session, project) -> ConnectorConfig:
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="slack",
        display_name="Acme Slack",
        config_json={"workspace_id": "TFREE", "channel_ids": ["C1A"]},
        credentials_encrypted=encrypt_credentials({"access_token": "xoxb-acme"}),
        status="active",
    )
    db_session.add(connector)
    db_session.commit()
    return connector


def athlete(db_session, project) -> Entity:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete",
            display_name="Athlete",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "awaiting_reply",
                "states": [{"name": "awaiting_reply", "display_name": "Awaiting reply"}],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete",
        canonical_name="Jo Rivera",
        properties={
            "name": "Jo Rivera",
            "owner_email": "owner@acme.test",
            "backup_email": "backup@acme.test",
        },
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def owner_alert_rule(db_session, project, admin_user, connector) -> OperationalRule:
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="alert_owner",
        display_name="Alert the owner in Slack",
        target_entity_type="athlete",
        parameter_schema={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "backup": {"type": "string"},
                "athlete": {"type": "string"},
            },
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="connector_write",
        adapter_config={
            "connector_type": "slack",
            "connector_id": str(connector.id),
            "record_type": "Message",
            "operation": "create",
            "record_template": {
                "user": "{{owner}}",
                "copy": ["{{backup}}"],
                "text": "{{athlete}} has not replied in 3 days.",
            },
        },
        actor_id=admin_user.id,
    )
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="No reply after 3 days",
        entity_type="athlete",
        trigger_kind="state_dwell",
        trigger_config={"state": "awaiting_reply", "threshold_seconds": 259200},
        effect_kind="execute_operation",
        operation_type_id=operation_type.id,
        parameter_bindings={
            "owner": {"property": "owner_email"},
            "backup": {"property": "backup_email"},
            "athlete": {"property": "name"},
        },
        enabled=True,
        created_by=admin_user.id,
    )
    db_session.add(rule)
    db_session.commit()
    return rule


def queue_slack_replies(writer_api, count: int) -> None:
    writer_api.on("GET", "/api/auth.test", *[Reply(body={"ok": True, "team_id": "TFREE"})] * count)
    for _ in range(count):
        writer_api.on(
            "GET",
            "/api/users.lookupByEmail",
            Reply(body={"ok": True, "user": {"id": "UBACKUP"}}),
            Reply(body={"ok": True, "user": {"id": "UOWNER"}}),
        )
    writer_api.on(
        "POST",
        "/api/conversations.open",
        *[Reply(body={"ok": True, "channel": {"id": "G1"}})] * count,
    )
    writer_api.on(
        "POST",
        "/api/chat.postMessage",
        *[Reply(body={"ok": True, "channel": "G1", "ts": f"1.{n}"}) for n in range(count)],
    )


def test_each_rule_firing_sends_its_own_owner_alert_to_slack(
    db_session, session_factory, project, admin_user, writer_api, monkeypatch
):
    monkeypatch.setattr(
        "backend.modules.ontology.operations.connector_write.get_session", session_factory
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker", Mock()
    )
    connector = slack_connection(db_session, project)
    entity = athlete(db_session, project)
    rule = owner_alert_rule(db_session, project, admin_user, connector)
    queue_slack_replies(writer_api, 2)

    runs = []
    for occurrence in ("dwell-1", "dwell-2"):
        fired = evaluate_rule(db_session, rule=rule, entity=entity, occurrence_key=occurrence)
        db_session.commit()
        assert fired.fired
        execute(db_session, run_id=fired.operation_run_id)
        db_session.commit()
        run = db_session.get(OntologyOperationRun, fired.operation_run_id)
        assert run.status == "succeeded", (run.status, run.error)
        runs.append(run)

    assert [run.status for run in runs] == ["succeeded", "succeeded"]
    assert runs[0].result["record"] == {"channel": "G1", "ts": "1.0"}
    posts = writer_api.calls("POST", "/api/chat.postMessage")
    assert len(posts) == 2
    opened = writer_api.calls("POST", "/api/conversations.open")[0]
    assert opened.read() == b'{"users":"UOWNER,UBACKUP"}'
    assert b"Jo Rivera has not replied in 3 days.\\ncc <@UBACKUP>" in posts[0].read()
    receipts = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).all()
    assert {receipt.request_key for receipt in receipts} == {str(run.id) for run in runs}


def test_pipeline_notification_with_a_slack_destination_writes_through_the_writer(
    db_session, session_factory, project, writer_api, monkeypatch
):
    monkeypatch.setattr("backend.core.db.session.get_session", session_factory)
    from backend.models.pipelines import ManagedPipelineWritebackEffect
    from backend.modules.managed_pipelines.graph.execution import ExecutionNode
    from backend.modules.managed_pipelines.runtime.writeback import (
        dispatch_approved_effects,
        dispatch_writeback_node,
    )
    from backend.tests.unit.operations.test_managed_pipeline_writebacks import (
        _persist_notification_run,
    )

    connector = slack_connection(db_session, project)
    config = {
        "destination": "slack",
        "connector_id": str(connector.id),
        "delivery_destination": "C1A",
        "copy_recipients": ["UBACKUP"],
        "message_template": "Nightly roster check found changes.",
        "review_required": False,
    }
    run_node = _persist_notification_run(db_session, project, config=config)
    node = ExecutionNode(
        node_key=run_node.node_key,
        node_type="notification",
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
    assert effect.target_kind == "connector_write"
    assert effect.target_id == connector.id
    assert effect.payload["connector_write"]["record"] == {
        "channel": "C1A",
        "text": "Nightly roster check found changes.",
        "copy": ["UBACKUP"],
    }
    writer_api.on("GET", "/api/auth.test", Reply(body={"ok": True, "team_id": "TFREE"}))
    writer_api.on(
        "POST", "/api/chat.postMessage", Reply(body={"ok": True, "channel": "C1A", "ts": "2.1"})
    )

    assert dispatch_approved_effects(db_session).sent == 1, effect.last_error

    assert effect.result["record"] == {"channel": "C1A", "ts": "2.1"}
    post = writer_api.calls("POST", "/api/chat.postMessage")[0].read()
    assert b"Nightly roster check found changes.\\ncc <@UBACKUP>" in post
    receipt = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).one()
    assert receipt.request_key == str(effect.id)


def test_slack_notification_step_requires_a_slack_connection(db_session, project):
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.validation.notification_refs import (
        validate_notification_config,
    )

    with pytest.raises(ManagedPipelineValidationError, match="channel ID, Slack user ID"):
        validate_notification_config(db_session, project, {"destination": "slack"})
    with pytest.raises(ManagedPipelineValidationError, match="Choose a valid connection"):
        validate_notification_config(
            db_session,
            project,
            {"destination": "slack", "delivery_destination": "C1A", "connector_id": "nope"},
        )
    other = uuid.uuid4()
    with pytest.raises(ManagedPipelineValidationError, match="slack connection is unavailable"):
        validate_notification_config(
            db_session,
            project,
            {"destination": "slack", "delivery_destination": "C1A", "connector_id": str(other)},
        )


def test_pipeline_rows_in_a_slack_message_are_shown_as_text(project):
    from backend.modules.managed_pipelines.runtime.connector_writeback import writeback_spec

    spec = writeback_spec(
        "notification",
        {"destination": "slack", "delivery_destination": "C1A", "message_template": "New rows"},
        None,
        {"run_node_id": "node-1", "rows": [{"name": "<!channel>"}]},
        project=project,
    )

    assert "&lt;!channel&gt;" in spec["record"]["text"]
    assert "<!channel>" not in spec["record"]["text"]
