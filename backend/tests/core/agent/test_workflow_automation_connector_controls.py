from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session, select

import backend.core.agent.workflow_automation.connector_controls as connector_controls
from backend.core.agent.workflow_automation.tool import (
    QueryWorkflowAutomationTool,
)
from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.connectors.sources.base import Source
from backend.core.connectors.sources.spec import ConfigSpec
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition, definition_to_parts
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    auth_user,
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def _automation_definition_body(
    project: Project,
    *,
    name: str = "Blank",
    **kwargs,
) -> ManagedPipelineDefinitionCreate:
    return ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=name,
        workspace_kind="workflow_automation",
        **kwargs,
    )


def test_control_workflow_automation_creates_registered_connector_config(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": "coingecko",
                "display_name": "Crypto prices",
                "config": {
                    "coin_ids": ["bitcoin", "ethereum", "solana"],
                    "vs_currency": "usd",
                    "days": "1",
                    "materialize_tables": True,
                },
                "credentials": {},
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_connector_created"
    connector_id = uuid.UUID(result["connector"]["id"])
    connector = db_session.get(ConnectorConfig, connector_id)
    assert connector is not None
    assert connector.project_id == project.id
    assert connector.tenant_id == project.tenant_id
    assert connector.connector_type == "coingecko"
    assert connector.display_name == "Crypto prices"
    assert connector.config_json == {
        "coin_ids": ["bitcoin", "ethereum", "solana"],
        "vs_currency": "usd",
        "days": "1",
        "materialize_tables": True,
    }
    assert decrypt_credentials(connector.credentials_encrypted) == {}
    assert result["connector_node_template"] == {
        "node_type": "connector_sync",
        "config": {"connector_id": str(connector.id)},
    }

    query_tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
    )
    query_result = asyncio.run(query_tool.execute({}))
    assert query_result["available_connectors"] == [result["connector"]]
    coingecko_type = next(
        item
        for item in query_result["available_connector_types"]
        if item["connector_type"] == "coingecko"
    )
    # Boolean capability flags are emitted only when true, so the whole
    # catalog fits the agent's tool-result budget; absent means false.
    assert coingecko_type.get("supports_oauth") is not True
    # A type that needs no secret lists its required field names; full JSON
    # Schemas are fetched per type via query_workflow_automation
    # connector_type=... so every registered type fits the agent's
    # tool-result budget.
    assert coingecko_type["config_required"] == ["coin_ids"]


def test_control_workflow_automation_create_connector_then_uses_it_in_dag(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    create_result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": "coingecko",
                "display_name": "Audit market feed",
                "config": {"coin_ids": ["bitcoin"], "days": "1"},
                "credentials": {},
            },
        },
    )
    connector_id = create_result["connector"]["id"]

    workflow_result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "sync_market_feed",
                        "node_type": "connector_sync",
                        "display_name": "Sync market feed",
                        "config": {"connector_id": connector_id},
                    }
                ],
                "functions": [
                    {
                        "key": "shape_prices",
                        "name": "Shape prices",
                        "source_code": (
                            "def run(context):\n    return {'outputs': context.get('inputs', [])}\n"
                        ),
                    }
                ],
            },
        },
    )

    assert "error" not in workflow_result
    nodes, _triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert nodes_by_key["sync_market_feed"].node_type == "connector_sync"
    assert nodes_by_key["sync_market_feed"].config == {"connector_id": connector_id}
    assert nodes_by_key["shape_prices"].dependencies[0]["node_key"] == "sync_market_feed"


def test_control_workflow_automation_create_connector_blocks_unknown_type(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": "made_up_feed",
                "display_name": "Made up feed",
                "config": {},
                "credentials": {},
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == "Unknown connector_type: made_up_feed"


def test_control_workflow_automation_create_connector_missing_required_config_is_configure_later(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    # Missing required config does not block: the connector is persisted as a
    # configure-later draft the operator completes in the UI. The provided
    # (valid) optional field is kept.
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": "coingecko",
                "display_name": "Missing coin ids",
                "config": {"days": "1"},
                "credentials": {},
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_connector_created"
    assert result["connector"]["status"] == "configuration_required"
    assert result["connector"]["missing_required_config"] == ["coin_ids"]
    assert result["connector"]["config"] == {"days": "1"}
    persisted = db_session.exec(
        select(ConnectorConfig).where(ConnectorConfig.display_name == "Missing coin ids")
    ).first()
    assert persisted is not None
    assert persisted.status == "configuration_required"
    assert persisted.config_json == {"days": "1"}


def test_control_workflow_automation_create_connector_rejects_unknown_config_key(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    # Configure-later relaxes only the required constraint; malformed input
    # (an unknown property) is still rejected so the draft stays well-formed.
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": "coingecko",
                "display_name": "Bad config key",
                "config": {"not_a_real_field": "x"},
                "credentials": {},
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    # The rejection must name the registered type and what it accepts, so a
    # payload error cannot be mistaken for a missing connector capability.
    assert "unknown keys ['not_a_real_field']" in result["message"]
    assert "'coingecko' is registered" in result["message"]
    assert "config accepts" in result["message"]
    assert (
        db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.display_name == "Bad config key")
        ).first()
        is None
    )


def test_control_workflow_automation_create_connector_rejects_unknown_credentials(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": "coingecko",
                "display_name": "Unexpected credential",
                "config": {"coin_ids": ["bitcoin"]},
                "credentials": {"api_key": "not-used-by-coingecko"},
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "unknown keys ['api_key']" in result["message"]
    assert "'coingecko' is registered" in result["message"]
    assert (
        db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.display_name == "Unexpected credential")
        ).first()
        is None
    )


def test_control_workflow_automation_constructor_validation_is_blocker(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RejectingSource(Source):
        connector_type = "rejecting_source"
        OUTPUT_KINDS = ("tables",)

        @classmethod
        def spec(cls) -> ConfigSpec:
            return ConfigSpec(
                connector_type=cls.connector_type,
                display_name="Rejecting source",
                config_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
                credentials_schema={"type": "object", "properties": {}},
            )

        def __init__(self, credentials: dict, config: dict) -> None:
            super().__init__(credentials, config)
            raise RuntimeError("query is semantically invalid")

        def check_connection(self) -> tuple[bool, str | None]:
            return True, None

        def streams(self) -> list:
            return []

    monkeypatch.setattr(
        connector_controls.SourceRegistry,
        "get",
        staticmethod(lambda connector_type: RejectingSource),
    )
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": "rejecting_source",
                "display_name": "Rejected source",
                "config": {"query": "bad"},
                "credentials": {},
            },
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == (
        "Connector type 'rejecting_source' rejected the supplied config: "
        "query is semantically invalid"
    )
    assert (
        db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.display_name == "Rejected source")
        ).first()
        is None
    )


def test_control_workflow_automation_requires_existing_connector_node(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "fetch_external",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(uuid.uuid4())},
                    }
                ],
                "functions": [
                    {
                        "key": "shape",
                        "name": "Shape source",
                        "source_code": "def run(context):\n    return context\n",
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert (
        result["message"] == "connector_nodes[0].config.connector_id must reference an available "
        "first-party connector"
    )


def test_control_workflow_automation_rejects_inactive_connector_node(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    coingecko_connector.status = "disconnected"
    db_session.add(coingecko_connector)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "sync_prices",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
                "functions": [
                    {
                        "key": "shape",
                        "name": "Shape source",
                        "source_code": "def run(context):\n    return context\n",
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert (
        result["message"] == "connector_nodes[0].config.connector_id must reference an available "
        "first-party connector"
    )
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []


def _s3_create_payload(
    *,
    display_name: str,
    config: dict,
    credentials: dict,
    reuse_from: str | None = None,
) -> dict:
    payload: dict = {
        "action": "create_connector",
        "connector_type": "s3",
        "display_name": display_name,
        "config": config,
        "credentials": credentials,
    }
    if reuse_from is not None:
        payload["reuse_credentials_from_connector_id"] = reuse_from
    return payload


def test_control_workflow_automation_creates_s3_connector_with_credentials(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A credentialed source (S3) must be creatable with config + AWS credentials.

    S3 was previously dropped from the agent's connector plan entirely because it
    requires credentials; the generic path now surfaces it and create_connector
    persists a config with encrypted, non-empty credentials.
    """
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": _s3_create_payload(
                display_name="Church crawl S3",
                config={
                    "bucket": "lodge-web-corpus-raw-20260608-mark",
                    "region": "us-east-2",
                    "prefix": "web-corpus/catholic-parish-outreach/2026-06-26/",
                },
                credentials={
                    "access_key_id": "AKIAEXAMPLEACCESSKEY",
                    "secret_access_key": "examplesecretaccesskeyvalue",
                },
            ),
        },
    )

    assert result["render_hint"] == "workflow_automation_connector_created", result
    connector_id = uuid.UUID(result["connector"]["id"])
    connector = db_session.get(ConnectorConfig, connector_id)
    assert connector is not None
    assert connector.connector_type == "s3"
    assert connector.config_json["bucket"] == "lodge-web-corpus-raw-20260608-mark"
    assert connector.config_json["region"] == "us-east-2"
    assert connector.config_json["prefix"] == "web-corpus/catholic-parish-outreach/2026-06-26/"
    # Credentials are encrypted and non-empty, and decrypt back to the supplied keys.
    assert connector.credentials_encrypted
    decrypted = decrypt_credentials(
        db_session.get(ConnectorAccount, connector.account_id).credentials_encrypted
    )
    assert decrypted == {
        "access_key_id": "AKIAEXAMPLEACCESSKEY",
        "secret_access_key": "examplesecretaccesskeyvalue",
    }
    # The agent-facing serialization reports credentials are present without
    # exposing the values.
    assert result["connector"]["has_credentials"] is True
    assert "secret_access_key" not in str(result["connector"])


def test_control_workflow_automation_reuses_s3_credentials_from_sibling_connector(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A second S3 connector can reuse a sibling's credentials instead of re-asking."""
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    first = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": _s3_create_payload(
                display_name="S3 source A",
                config={"bucket": "bucket-a", "region": "us-east-2"},
                credentials={
                    "access_key_id": "AKIAEXAMPLEACCESSKEY",
                    "secret_access_key": "examplesecretaccesskeyvalue",
                },
            ),
        },
    )
    first_id = first["connector"]["id"]

    second = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": _s3_create_payload(
                display_name="S3 source B",
                config={"bucket": "bucket-a", "region": "us-east-2"},
                credentials={},
                reuse_from=first_id,
            ),
        },
    )

    assert second["render_hint"] == "workflow_automation_connector_created", second
    second_connector = db_session.get(ConnectorConfig, uuid.UUID(second["connector"]["id"]))
    assert second_connector is not None
    assert second_connector.config_json["bucket"] == "bucket-a"
    assert (
        second_connector.account_id
        == db_session.get(ConnectorConfig, uuid.UUID(first_id)).account_id
    )
    # Reused credentials are present and match the sibling's.
    assert second["connector"]["has_credentials"] is True
    assert decrypt_credentials(
        db_session.get(ConnectorAccount, second_connector.account_id).credentials_encrypted
    ) == {
        "access_key_id": "AKIAEXAMPLEACCESSKEY",
        "secret_access_key": "examplesecretaccesskeyvalue",
    }


def test_control_workflow_automation_create_s3_connector_then_generates_workflow(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """End-to-end: create an S3 connector, then generate a workflow that wires it
    to an agent node. This is the path the operator's S3 ingestion request should
    take now that credentialed sources are no longer silently dropped.
    """
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    create_result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": _s3_create_payload(
                display_name="Church crawl S3",
                config={
                    "bucket": "lodge-web-corpus-raw-20260608-mark",
                    "region": "us-east-2",
                    "prefix": "web-corpus/catholic-parish-outreach/2026-06-26/",
                },
                credentials={
                    "access_key_id": "AKIAEXAMPLEACCESSKEY",
                    "secret_access_key": "examplesecretaccesskeyvalue",
                },
            ),
        },
    )
    connector_id = create_result["connector"]["id"]

    workflow_result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "church_crawl_s3",
                        "node_type": "connector_sync",
                        "display_name": "Sync church crawl S3",
                        "config": {"connector_id": connector_id},
                    }
                ],
                "agent_nodes": [
                    {
                        "key": "parse_crawl_documents",
                        "name": "Parse church crawl documents",
                        "goal_prompt": (
                            "Parse the S3 json.gz rows from the upstream connector "
                            "into document assets the ontology can extract."
                        ),
                        "output_contract": {"asset_kind": "datatable"},
                    }
                ],
            },
        },
    )

    assert "error" not in workflow_result, workflow_result
    assert workflow_result["render_hint"] == "pipeline_generated_workflow", workflow_result
    nodes, _triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    s3_node = nodes_by_key["church_crawl_s3"]
    assert s3_node.node_type == "connector_sync"
    assert s3_node.config["connector_id"] == connector_id
    agent_node = nodes_by_key["agent-parse_crawl_documents"]
    assert agent_node.node_type == "agent_run"
    assert agent_node.dependencies[0]["node_key"] == "church_crawl_s3"


def test_control_workflow_automation_create_empty_s3_connector_then_wires_enabled_node(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """The operator can ask for an S3-only automation without supplying a bucket
    or credentials yet: create an empty configure-later connector and wire it
    into the workflow as a normal enabled node. Readiness lives on the connector
    (status ``configuration_required`` until the operator finishes setup from the
    connector card); the node itself is not disabled.
    """
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    create_result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": _s3_create_payload(
                display_name="Church crawl S3",
                config={},
                credentials={},
            ),
        },
    )
    assert create_result["render_hint"] == "workflow_automation_connector_created"
    connector = create_result["connector"]
    assert connector["status"] == "configuration_required"
    assert connector["missing_required_config"] == ["bucket", "region"]
    assert connector["requires_credentials"] is True
    assert connector["has_credentials"] is False
    connector_id = connector["id"]

    workflow_result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "church_crawl_s3",
                        "node_type": "connector_sync",
                        "display_name": "Sync church crawl S3",
                        "config": {"connector_id": connector_id},
                    }
                ],
            },
        },
    )

    assert "error" not in workflow_result, workflow_result
    assert workflow_result["render_hint"] == "pipeline_generated_workflow", workflow_result
    nodes, _triggers = definition_to_parts(db_session, definition)
    s3_node = next(node for node in nodes if node.node_key == "church_crawl_s3")
    assert s3_node.config["connector_id"] == connector_id
    assert s3_node.enabled is True
    assert "configuration_required" not in s3_node.config
    # The connector, not the node, carries the not-ready state.
    refreshed = db_session.get(ConnectorConfig, uuid.UUID(connector_id))
    assert refreshed.status == "configuration_required"
