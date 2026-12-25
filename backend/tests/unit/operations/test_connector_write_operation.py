"""Provider-write object actions stay queued until confirmed and preserve failure state."""

import uuid
from unittest.mock import Mock

import pytest

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.connectors.writers import ConnectorWriteError
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.operations import (
    approve_operation_run,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.connector_write import execute, validate_config
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.unit.operations.test_connector_writeback import make_connection


def setup_run(db_session, session_factory, project, admin_user, monkeypatch):
    connector = make_connection(db_session, project)
    operational_facility_type(db_session, project, name="accounting_record")
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="accounting_record",
        canonical_name="Expense",
    )
    db_session.add(target)
    db_session.flush()
    operation = create_operation_type(
        db_session,
        project=project,
        name="post_accounting",
        display_name="Post accounting record",
        target_entity_type="accounting_record",
        parameter_schema={
            "type": "object",
            "properties": {"record": {"type": "object"}},
            "required": ["record"],
        },
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="connector_write",
        adapter_config={
            "connector_type": "quickbooks",
            "connector_id": str(connector.id),
            "record_type": "Purchase",
            "operation": "create",
        },
        resulting_state="running",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        parameters={"record": {"Line": [{"Amount": 10}]}},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    approve_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker", Mock()
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()
    assert run.status == "executing"
    assert run.result["handed_off"] is True
    return run, target


@pytest.mark.parametrize("succeeds", [True, False])
def test_worker_only_completes_confirmed_writes(
    db_session, session_factory, project, admin_user, monkeypatch, succeeds
):
    run, target = setup_run(db_session, session_factory, project, admin_user, monkeypatch)
    from sqlmodel import select

    from backend.models.knowledge.ontology_operations import OntologyObjectState

    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == target.id)
    ).one()
    initial = state.state
    send = Mock(
        return_value={"adapter": "connector_write", "record": {"Id": "44", "SyncToken": "0"}}
    )
    if not succeeds:
        send.side_effect = ConnectorWriteError("provider refused")
    monkeypatch.setattr("backend.modules.ontology.operations.connector_write.perform_write", send)
    execute(db_session, run_id=run.id)
    assert run.status == ("succeeded" if succeeds else "failed")
    db_session.refresh(state)
    assert state.state == ("running" if succeeds else initial)
    send.assert_called_once()


def test_cancelled_operation_never_sends(
    db_session, session_factory, project, admin_user, monkeypatch
):
    run, _ = setup_run(db_session, session_factory, project, admin_user, monkeypatch)
    from backend.models.base import utcnow

    run.cancel_requested_at = utcnow()
    db_session.add(run)
    db_session.commit()
    send = Mock()
    monkeypatch.setattr("backend.modules.ontology.operations.connector_write.perform_write", send)
    execute(db_session, run_id=run.id)
    assert run.status == "cancelled"
    send.assert_not_called()


def test_queued_operation_with_invalid_effect_never_sends(
    db_session, session_factory, project, admin_user, monkeypatch
):
    from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition

    run, _ = setup_run(db_session, session_factory, project, admin_user, monkeypatch)
    operation = db_session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    operation.effect_schema = {"set_properties": {"status": "done"}}
    db_session.add(operation)
    db_session.commit()
    send = Mock()
    monkeypatch.setattr("backend.modules.ontology.operations.connector_write.perform_write", send)

    execute(db_session, run_id=run.id)

    assert run.status == "failed"
    assert "unknown keys" in run.error
    send.assert_not_called()


def test_worker_rejects_run_from_another_branch_before_sending(
    db_session, session_factory, project, admin_user, monkeypatch
):
    run, _ = setup_run(db_session, session_factory, project, admin_user, monkeypatch)
    send = Mock()
    monkeypatch.setattr("backend.modules.ontology.operations.connector_write.perform_write", send)
    monkeypatch.setattr(
        "backend.modules.ontology.operations.connector_write.current_project_branch_id",
        lambda: uuid.uuid4(),
    )

    with pytest.raises(OperationValidationError, match="outside the active project branch"):
        execute(db_session, run_id=run.id)
    send.assert_not_called()


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"connector_type": "firecrawl", "record_type": "Page", "operation": "create"}, "writable"),
        (
            {"connector_type": "quickbooks", "record_type": "TaxCode", "operation": "create"},
            "writable",
        ),
        (
            {"connector_type": "quickbooks", "record_type": "Vendor", "operation": "delete"},
            "supports",
        ),
        (
            {
                "connector_type": "quickbooks",
                "record_type": "Vendor",
                "operation": "create",
                "output_mapping": {"vendor_id": "Balance"},
            },
            "Outputs must map",
        ),
    ],
)
def test_definition_rejects_unwritable_configs(config, message):
    schema = {
        "type": "object",
        "properties": {"record": {"type": "object"}, "vendor_id": {"type": "string"}},
        "required": ["record"],
    }
    with pytest.raises(OperationValidationError, match=message):
        validate_config(config, schema)


def test_definition_requires_record_object_input():
    config = {"connector_type": "quickbooks", "record_type": "Vendor", "operation": "create"}
    with pytest.raises(OperationValidationError, match="object action input"):
        validate_config(config, {"type": "object", "properties": {}})


SLACK_ALERT = {
    "connector_type": "slack",
    "record_type": "Message",
    "operation": "create",
    "record_template": {
        "user": "{{owner}}",
        "copy": ["{{backup}}"],
        "text": "{{athlete}} has not replied in 3 days",
    },
}
ALERT_INPUTS = {
    "type": "object",
    "properties": {
        "owner": {"type": "string"},
        "backup": {"type": "string"},
        "athlete": {"type": "string"},
    },
}


def test_a_record_template_replaces_the_record_input():
    validate_config(SLACK_ALERT, ALERT_INPUTS)


def test_a_record_template_names_only_action_inputs():
    with pytest.raises(OperationValidationError, match="agent, which is not an action input"):
        validate_config({**SLACK_ALERT, "record_template": {"text": "{{agent}}"}}, ALERT_INPUTS)


@pytest.mark.parametrize(
    ("template", "message"),
    [
        ({"user": "{{owner}}", "text": "x", "ts": "1.2"}, "has no ts field"),
        ({"user": "{{owner}}"}, "Fill in text"),
    ],
)
def test_a_record_template_fits_the_provider_fields(template, message):
    with pytest.raises(OperationValidationError, match=message):
        validate_config({**SLACK_ALERT, "record_template": template}, ALERT_INPUTS)


def test_record_template_fills_fields_and_leaves_out_missing_ones():
    from backend.modules.ontology.operations.connector_write_template import build_record

    record = build_record(SLACK_ALERT, {"owner": "o@acme.test", "backup": None, "athlete": "Jo"})
    assert record == {"user": "o@acme.test", "copy": [], "text": "Jo has not replied in 3 days"}
    with_list = build_record(
        {"record_template": {"projects": "{{projects}}", "name": "Renew {{athlete}}"}},
        {"projects": ["1", "2"], "athlete": None},
    )
    assert with_list == {"projects": ["1", "2"], "name": "Renew "}
    with pytest.raises(OperationValidationError, match="record object input"):
        build_record({"record_template": {"user": "{{owner}}"}}, {})


def test_object_data_cannot_act_as_slack_markup():
    from backend.core.connectors.providers.slack.writeback import SlackWriter
    from backend.modules.ontology.operations.connector_write_template import build_record

    record = build_record(
        {"record_template": {"text": "Update on {{athlete}}", "user": "{{owner}}"}},
        {"athlete": "<!channel> & co", "owner": "o@acme.test"},
        SlackWriter.escape_input,
    )

    assert record == {"text": "Update on &lt;!channel&gt; &amp; co", "user": "o@acme.test"}
    whole = build_record(
        {"record_template": {"text": "{{note}}"}}, {"note": "<!here>"}, SlackWriter.escape_input
    )
    assert whole == {"text": "&lt;!here&gt;"}
