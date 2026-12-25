"""A refused prerequisite creates no action; selecting a permitted account resumes safely."""

import time
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlmodel import select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.security.grants import bind_account
from backend.core.connectors.security.requirements import ConnectionRequired
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.managed_pipelines.connections import check_node_connection
from backend.modules.ontology.operations import create_operation_type
from backend.tests.api.ontology.test_ontology_operations import _seed_entity
from backend.tests.support.pipeline_actors import pipeline_actor_scope as pipeline_actor_scope

pytestmark = pytest.mark.integration


def share_without_unattended_use(session, account, project):
    """A shared login whose owner has not allowed unattended use."""
    account.audience = "projects"
    account.project_ids = [str(project.id)]
    account.background_enabled = False
    session.add(account)
    session.commit()


def account_connection(
    session, project, user, *, actions=None, background=False, provider="quickbooks"
):
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=user.id,
        connector_type=provider,
        display_name="Chosen company",
        audience="projects" if background else "personal",
        project_ids=[str(project.id)] if background else [],
        allowed_actions=actions or ["read"],
        background_enabled=background,
        resource_config={},
        credentials_encrypted=encrypt_credentials(
            {
                "access_token": "test-access",
                "refresh_token": "test-refresh",
                "realm_id": "123",
                "environment": "sandbox",
                "expires_at": time.time() + 3600,
            }
        ),
    )
    session.add(account)
    session.flush()
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type=provider,
        display_name="Chosen company",
        credentials_encrypted="",
        status="active",
    )
    bind_account(connector, account)
    session.add(connector)
    session.commit()
    return connector, account


def proposal(session, project, user):
    entity = _seed_entity(session, project)
    action = create_operation_type(
        session,
        project=project,
        name="post_record",
        display_name="Post record",
        target_entity_type="church",
        execution_adapter="connector_write",
        parameter_schema={"type": "object", "properties": {"record": {"type": "object"}}},
        adapter_config={
            "connector_type": "quickbooks",
            "record_type": "Purchase",
            "operation": "create",
        },
        approval_policy={"requires_approval": True},
        actor_id=user.id,
    )
    session.commit()
    return {
        "operation_type_id": str(action.id),
        "target_entity_id": str(entity.id),
        "parameters": {"record": {"Line": [{"Amount": 12}]}},
        "execute": True,
    }


def test_action_prompts_before_creation_and_keeps_approval(
    admin_client, db_session, project, admin_user
):
    body = proposal(db_session, project, admin_user)
    url = f"/api/ontology/operation-runs?project_id={project.id}"
    response = admin_client.post(url, json=body)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["connection"] == {
        "connector_type": "quickbooks",
        "actions": ["quickbooks.Purchase.create"],
        "background": False,
    }
    assert not db_session.exec(select(OntologyOperationRun)).all()
    connector, _ = account_connection(
        db_session, project, admin_user, actions=["read", "quickbooks.Purchase.create"]
    )
    result = admin_client.post(url, json={**body, "connector_id": str(connector.id)})
    assert result.status_code == 201, result.text
    data = result.json()
    assert data["status"] == "pending_approval"
    assert data["parameters"] == body["parameters"]
    assert data["result"]["config"]["connector_id"] == str(connector.id)
    assert data["result"]["config"]["connection_name"] == "Chosen company"


@pytest.mark.parametrize(
    "provider,actions",
    [
        ("gmail", ["gmail.send"]),
        ("quickbooks", ["quickbooks.Purchase.create"]),
        ("google_drive", ["read"]),
    ],
)
def test_step_checks_exact_permissions_and_background(
    admin_client, db_session, project, admin_user, provider, actions
):
    connector, account = account_connection(db_session, project, admin_user, provider=provider)
    body = {
        "project_id": str(project.id),
        "connector_id": str(connector.id),
        "connector_type": provider,
        "actions": actions,
    }
    response = admin_client.post("/api/connectors/check-access", json=body)
    assert response.status_code == (200 if actions == ["read"] else 409), response.text
    account.allowed_actions = ["read", *actions]
    db_session.add(account)
    db_session.commit()
    assert admin_client.post("/api/connectors/check-access", json=body).status_code == 200
    # The caller's own personal login runs their own unattended steps.
    background = {**body, "background": True}
    assert admin_client.post("/api/connectors/check-access", json=background).status_code == 200
    share_without_unattended_use(db_session, account, project)
    assert admin_client.post("/api/connectors/check-access", json=background).status_code == 409
    account.status = "revoked"
    db_session.add(account)
    db_session.commit()
    assert admin_client.post("/api/connectors/check-access", json=body).status_code == 409


def test_selection_cannot_cross_project_or_provider(admin_client, db_session, project, admin_user):
    connector, _ = account_connection(db_session, project, admin_user)
    body = {
        "project_id": str(project.id),
        "connector_id": str(connector.id),
        "connector_type": "gmail",
        "actions": ["gmail.send"],
    }
    assert admin_client.post("/api/connectors/check-access", json=body).status_code == 404
    assert (
        admin_client.post(
            "/api/connectors/check-access", json={**body, "project_id": str(uuid.uuid4())}
        ).status_code
        == 404
    )


def _check_scheduled_write(session, project, connector, actor_id):
    check_node_connection(
        session,
        project=project,
        node=SimpleNamespace(
            node_type="connector_write",
            config={
                "connector_type": "quickbooks",
                "connector_id": str(connector.id),
                "record_type": "Purchase",
                "operation": "create",
            },
        ),
        actor_id=actor_id,
        run=SimpleNamespace(trigger_reason="schedule"),
        run_node=Mock(),
    )


def test_background_node_stops_before_dispatch(db_session, project, admin_user):
    connector, account = account_connection(
        db_session, project, admin_user, actions=["read", "quickbooks.Purchase.create"]
    )
    share_without_unattended_use(db_session, account, project)
    with pytest.raises(ConnectionRequired):
        _check_scheduled_write(db_session, project, connector, admin_user.id)


def test_the_owners_scheduled_node_uses_their_personal_login(db_session, project, admin_user):
    connector, _ = account_connection(
        db_session, project, admin_user, actions=["read", "quickbooks.Purchase.create"]
    )
    _check_scheduled_write(db_session, project, connector, admin_user.id)


def test_expired_grant_prompts_but_outage_does_not(
    admin_client, db_session, project, admin_user, monkeypatch
):
    from backend.core.connectors.oauth.flow import OAuthFlowError, OAuthReconnectRequired

    connector, account = account_connection(db_session, project, admin_user)
    account.credentials_encrypted = encrypt_credentials(
        {"access_token": "expired", "refresh_token": "old", "expires_at": 1}
    )
    db_session.add(account)
    db_session.commit()
    body = {
        "project_id": str(project.id),
        "connector_id": str(connector.id),
        "connector_type": "quickbooks",
        "actions": ["read"],
    }
    for error, status in [
        (OAuthReconnectRequired("expired"), 409),
        (OAuthFlowError("outage"), 503),
    ]:
        monkeypatch.setattr(
            "backend.core.connectors.security.step_tokens.credential_reader",
            lambda *args, **kwargs: Mock(side_effect=error),
        )
        response = admin_client.post("/api/connectors/check-access", json=body)
        assert response.status_code == status, response.text


def test_same_provider_connection_from_another_project_is_rejected(
    admin_client, db_session, project, admin_user
):
    from backend.models.projects.projects import Project

    other = Project(tenant_id=project.tenant_id, name="Other project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    connector, _ = account_connection(db_session, other, admin_user)
    response = admin_client.post(
        "/api/connectors/check-access",
        json={
            "project_id": str(project.id),
            "connector_id": str(connector.id),
            "connector_type": "quickbooks",
            "actions": ["read"],
        },
    )
    assert response.status_code == 404


def test_scheduled_run_blocks_without_retrying_external_dispatch(
    db_session, project, admin_user, monkeypatch, pipeline_actor_scope
):
    from backend.models.pipelines import (
        ManagedPipelineDefinitionCreate,
        ManagedPipelineNodeSpec,
        ManagedPipelineRunNode,
    )
    from backend.modules.managed_pipelines.definitions.service import create_pipeline_definition
    from backend.modules.managed_pipelines.runs.execution import advance_pipeline_run
    from backend.modules.managed_pipelines.runs.records import create_pipeline_run_record

    connector, account = account_connection(
        db_session, project, admin_user, actions=["read", "quickbooks.Purchase.create"]
    )
    share_without_unattended_use(db_session, account, project)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        actor_id=admin_user.id,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Scheduled accounting",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="post",
                    node_type="connector_write",
                    config={
                        "connector_type": "quickbooks",
                        "connector_id": str(connector.id),
                        "record_type": "Purchase",
                        "operation": "create",
                        "record_key": "receipt-one",
                        "record": {"Line": [{"Amount": 1}]},
                    },
                )
            ],
        ),
    )
    run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="scheduled-one",
        trigger_reason="schedule",
        actor_id=admin_user.id,
    )
    db_session.commit()
    dispatch = Mock(side_effect=AssertionError("External dispatch must not run without consent"))
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.node_dispatch._dispatch_ready_node_by_type",
        dispatch,
    )
    advance_pipeline_run(db_session, project=project, run_id=run.id, actor_id=admin_user.id)
    db_session.commit()
    node = db_session.exec(
        select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run.id)
    ).one()
    assert node.status == "blocked"
    assert node.attempt_count == 1
    assert node.error_samples[0]["kind"] == "connection_required"
    assert node.error_samples[0]["connection"]["background"] is True
    dispatch.assert_not_called()


def test_rejected_token_does_not_retire_a_concurrent_refresh(
    db_session, session_factory, project, admin_user
):
    from backend.core.connectors.security.step_tokens import record_rejected_token

    connector, account = account_connection(db_session, project, admin_user)
    record_rejected_token(connector, "old-token", session_factory=session_factory)
    db_session.refresh(account)
    assert account.status == "active"
    record_rejected_token(connector, "test-access", session_factory=session_factory)
    db_session.refresh(account)
    assert account.status == "expired"


def test_refresh_preserves_write_only_consent(
    admin_client, db_session, project, admin_user, monkeypatch
):
    from backend.core.connectors.security import step_tokens

    action = "quickbooks.Purchase.create"
    connector, account = account_connection(db_session, project, admin_user, actions=[action])
    account.credentials_encrypted = encrypt_credentials(
        {"access_token": "expired", "refresh_token": "old", "expires_at": 1}
    )
    db_session.add(account)
    db_session.commit()
    reader = Mock(return_value=Mock(return_value={"access_token": "fresh"}))
    monkeypatch.setattr(step_tokens, "credential_reader", reader)
    response = admin_client.post(
        "/api/connectors/check-access",
        json={
            "project_id": str(project.id),
            "connector_id": str(connector.id),
            "connector_type": "quickbooks",
            "actions": [action],
        },
    )
    assert response.status_code == 200, response.text
    assert reader.call_args.kwargs["action"] == action
