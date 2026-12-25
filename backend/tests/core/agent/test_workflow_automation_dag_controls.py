from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session, select

from backend.core.agent.workflow_automation.tool import (
    QueryWorkflowAutomationTool,
)
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask
from backend.models.communications.conversations import Message
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import (
    create_pipeline_definition,
    definition_to_parts,
    get_pipeline_definition,
)
from backend.tests.core.agent.fixtures.workflow_automation_acceptance_prompts import (
    EXACT_AUTOMATION_ACCEPTANCE_PROMPTS,
)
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


def _add_user_prompt(db_session: Session, project: Project, conv, content: str) -> None:
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conv.id,
            role="user",
            content=content,
        )
    )
    db_session.commit()


def _connector_config(
    db_session: Session,
    project: Project,
    *,
    connector_type: str,
    display_name: str,
    config: dict,
    credentials: dict | None = None,
) -> ConnectorConfig:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type=connector_type,
        display_name=display_name,
        credentials_encrypted=encrypt_credentials(credentials or {}),
        status="active",
        config_json=config,
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)
    return connector


def _dependency_node_key(dependency) -> str:
    if isinstance(dependency, dict):
        return str(dependency.get("node_key") or "")
    return str(dependency.node_key)


def _generate_workflow_from_exact_prompt(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    *,
    prompt: str,
    name: str,
) -> tuple[dict, dict, list]:
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(db_session, project, conv, prompt)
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
                "action": "generate_workflow",
                "name": name,
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    definition_id = uuid.UUID(result["managed_pipeline"]["definition_id"])
    definition = get_pipeline_definition(db_session, project=project, definition_id=definition_id)
    nodes, triggers = definition_to_parts(db_session, definition)
    return result, {node.node_key: node for node in nodes}, triggers


@pytest.mark.parametrize(
    "case",
    [case for case in EXACT_AUTOMATION_ACCEPTANCE_PROMPTS if case.requires_market_stream],
    ids=lambda case: case.prompt_id,
)
def test_exact_market_prompt_without_nodes_blocks_instead_of_fabricating(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    case,
) -> None:
    """A market prompt with an empty payload must block, not invent a workflow.

    The deleted live-market repair layer used to rewrite these payloads with
    hardcoded demo connectors and symbols. The generic path requires the agent
    to supply connector/analytics nodes itself and returns a repairable blocker
    when none are given.
    """
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(db_session, project, conv, case.text)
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
                "action": "generate_workflow",
                "name": f"Acceptance {case.prompt_id}",
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker", result
    assert result["blocked"] is True
    assert "must include at least one" in result["message"]
    connectors = db_session.exec(
        select(ConnectorConfig).where(ConnectorConfig.project_id == project.id)
    ).all()
    assert connectors == []


def test_control_workflow_automation_materializes_connector_then_operation(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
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
                "name": "Live BTC/SOL/PLTR/HYPE Price Monitor",
                "connector_nodes": [
                    {
                        "node_key": "sync_coingecko",
                        "node_type": "connector_sync",
                        "display_name": "Sync CoinGecko",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
                "functions": [
                    {
                        "key": "shape_prices",
                        "name": "Shape crypto prices",
                        "source_code": (
                            "def run(context):\n    return {'outputs': context.get('inputs', [])}\n"
                        ),
                    }
                ],
            },
        },
    )

    assert "error" not in result
    assert result.get("blocked") is not True, result
    nodes, triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert nodes_by_key["sync_coingecko"].node_type == "connector_sync"
    assert nodes_by_key["sync_coingecko"].config == {"connector_id": str(coingecko_connector.id)}
    assert nodes_by_key["shape_prices"].node_type == "function_run"
    assert nodes_by_key["shape_prices"].dependencies[0]["node_key"] == "sync_coingecko"
    assert {trigger.trigger_type for trigger in triggers} == {
        "manual",
        "connector_completion",
    }
    query_tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        fallback_workspace_id=str(definition.id),
    )
    query_result = asyncio.run(query_tool.execute({}))
    graph_nodes = {node["node_key"]: node for node in query_result["graph"]["nodes"]}
    assert graph_nodes["shape_prices"]["upstream_node_keys"] == ["sync_coingecko"]
    assert graph_nodes["shape_prices"]["declared_inputs"]


def test_stream_analytics_node_requires_structured_stream_trigger(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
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
                "definition_id": str(definition.id),
                "name": "Live BTC/SOL/PLTR/HYPE Price Monitor",
                "connector_nodes": [
                    {
                        "node_key": "market_feed",
                        "node_type": "connector_sync",
                        "display_name": "Market feed",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
                "analytics_nodes": [
                    {
                        "node_key": "frontier_risk",
                        "node_type": "stream_analytics",
                        "display_name": "Frontier risk analytics",
                        "dependencies": ["market_feed"],
                        "config": {
                            "entity_column": "symbol",
                            "time_column": "observed_at",
                            "value_column": "price",
                            "window_size": 64,
                            "zscore_threshold": 2.5,
                            "drift_threshold": 0.03,
                            "progress_every_rows": 1000,
                        },
                    }
                ],
                "writeback_nodes": [
                    {
                        "node_key": "risk_output",
                        "node_type": "datatable_materialization",
                        "display_name": "Materialize risk signals",
                        "dependencies": ["frontier_risk"],
                        "config": {"mode": "materialize_upstream"},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker", result
    assert result["blocked"] is True
    assert "trigger_type='stream'" in result["message"]


def test_control_workflow_automation_agent_creates_live_connector_then_analytics(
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

    connector_result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": "coinbase_market_data",
                "display_name": "Coinbase live market feed",
                "config": {
                    "product_ids": ["BTC-USD", "SOL-USD"],
                    "channels": ["ticker", "market_trades", "heartbeats"],
                    "capture_seconds": 2,
                    "max_records_per_sync": 100,
                    "materialize_tables": True,
                },
                "credentials": {},
            },
        },
    )

    assert connector_result["render_hint"] == "workflow_automation_connector_created"
    connector_id = connector_result["connector"]["id"]

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Live BTC/SOL/PLTR/HYPE Price Monitor",
                "connector_nodes": [
                    {
                        "node_key": "coinbase_live_ticks",
                        "node_type": "connector_sync",
                        "display_name": "Capture live market ticks",
                        "config": {
                            "connector_id": connector_id,
                            "connector_type": "coinbase_market_data",
                        },
                    }
                ],
                "analytics_nodes": [
                    {
                        "node_key": "market_microstructure_signals",
                        "node_type": "stream_analytics",
                        "display_name": "Market microstructure signals",
                        "dependencies": ["coinbase_live_ticks"],
                        "config": {
                            "entity_column": "product_id",
                            "time_column": "event_time",
                            "value_column": "price",
                            "window_size": 16,
                            "zscore_threshold": 2,
                            "drift_threshold": 0.02,
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "live_market_stream",
                        "trigger_type": "stream",
                        "display_name": "Live market stream",
                        "config": {},
                    },
                    {
                        "trigger_key": "duplicate_live_market_stream",
                        "trigger_type": "stream",
                        "display_name": "Duplicate live market stream",
                        "config": {"connector_id": connector_id},
                    },
                ],
            },
        },
    )

    assert "error" not in result
    assert result.get("blocked") is not True, result
    nodes, triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert nodes_by_key["coinbase_live_ticks"].config == {
        "connector_id": connector_id,
        "connector_type": "coinbase_market_data",
        "dispatch_mode": "pipeline",
    }
    assert nodes_by_key["market_microstructure_signals"].node_type == "stream_analytics"
    assert nodes_by_key["market_microstructure_signals"].dependencies[0]["node_key"] == (
        "coinbase_live_ticks"
    )
    triggers_by_key = {trigger.trigger_key: trigger for trigger in triggers}
    assert {trigger.trigger_type for trigger in triggers} == {"manual", "stream"}
    assert sum(1 for trigger in triggers if trigger.trigger_type == "stream") == 1
    assert triggers_by_key[f"stream-{connector_id}"].config == {"connector_id": connector_id}


def test_polling_payload_is_not_rewritten_by_live_prompt_words(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(
        db_session,
        project,
        conv,
        "Set up a live monitor for BTC, SOL, PLTR, and HYPE that keeps a "
        "running price table, flags sharp moves, and shows me the latest "
        "anomalies in a separate review table.",
    )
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
                "name": "Live BTC/SOL/PLTR/HYPE Price Monitor",
                "connector_nodes": [
                    {
                        "node_key": "coingecko_prices",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
                "functions": [
                    {
                        "key": "normalize_prices",
                        "name": "Normalize prices",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
                "schedule_cron": "*/5 * * * *",
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    assert result.get("blocked") is not True
    nodes, triggers = definition_to_parts(db_session, definition)
    assert {node.node_key for node in nodes} == {"coingecko_prices", "normalize_prices"}
    assert "stream" not in {trigger.trigger_type for trigger in triggers}


def test_fresh_generation_retry_reuses_same_prompt_workflow(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(
        db_session,
        project,
        conv,
        (
            "Build a durable price pipeline for BTC and SOL that survives "
            "repeated runs and avoids duplicate outputs."
        ),
    )
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )
    payload = {
        "action": "invoke_control",
        "workspace_kind": "workflow_automation",
        "control_tool": "control_workflow_automation",
        "payload": {
            "action": "generate_workflow",
            "name": "Durable BTC SOL price pipeline",
            "connector_nodes": [
                {
                    "node_key": "coingecko_prices",
                    "node_type": "connector_sync",
                    "config": {"connector_id": str(coingecko_connector.id)},
                }
            ],
            "triggers": [
                {"trigger_key": "manual", "trigger_type": "manual"},
            ],
        },
    }

    first = run_tool(tool, payload)
    second = run_tool(tool, payload)

    assert first["render_hint"] == "pipeline_generated_workflow", first
    assert second["render_hint"] == "pipeline_generated_workflow", second
    assert first["managed_pipeline"]["definition_id"] == second["managed_pipeline"]["definition_id"]
    definitions = db_session.exec(
        select(ManagedPipelineDefinition)
        .where(ManagedPipelineDefinition.project_id == project.id)
        .where(ManagedPipelineDefinition.workspace_kind == "workflow_automation")
    ).all()
    assert len(definitions) == 1


def test_s3_prompt_does_not_silently_build_project_assets_workflow(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """An S3 ingestion prompt must not silently become a project-assets search.

    The deleted semantic recipe router forced any prompt containing "document"
    (including this church-crawl S3 parse request) into a project_semantic_workflow
    agent node backed by a lodge_project_assets connector with query terms scraped
    from the prompt. The generic generation path now leaves such a prompt without
    nodes when no S3 connector has been created, returning a blocker that asks the
    agent/operator to call create_connector for S3 first instead of substituting an
    unrelated project-assets workflow.
    """
    prompt = (
        "Take the S3 json.gz output from the church crawl and parse it into "
        "document assets for the rows so the ontology can extract parishes, "
        "priests, staff members, and relationships."
    )
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(db_session, project, conv, prompt)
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
                "action": "generate_workflow",
                "name": "Church crawl document parsing",
            },
        },
    )

    # No connector has been created, so the generic path has no nodes to build
    # from and must block rather than fabricate a project-assets search workflow.
    assert result["render_hint"] == "workflow_automation_blocker", result
    assert result["blocked"] is True
    # Regression guard: the old recipe auto-created a lodge_project_assets
    # connector with query terms scraped from this prompt. No such connector
    # should be created for an S3 ingestion request.
    project_asset_connectors = list(
        db_session.exec(
            select(ConnectorConfig)
            .where(ConnectorConfig.project_id == project.id)
            .where(ConnectorConfig.connector_type == "lodge_project_assets")
        )
    )
    assert project_asset_connectors == []


def test_stream_graph_preserves_explicit_delivery_node(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    existing = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Live BTC/SOL/PLTR/HYPE Price Monitor"),
        actor_id=admin_user.id,
    )
    hyperliquid = _connector_config(
        db_session,
        project,
        connector_type="hyperliquid_market_data",
        display_name="Hyperliquid live mids",
        config={
            "symbols": ["BTC", "SOL", "HYPE"],
            "capture_seconds": 10,
            "max_records_per_sync": 50000,
            "materialize_tables": True,
        },
    )
    yahoo_live = _connector_config(
        db_session,
        project,
        connector_type="yahoo_finance_live_market_data",
        display_name="Yahoo Finance live PLTR quotes",
        config={
            "symbols": ["PLTR"],
            "capture_seconds": 10,
            "max_records_per_sync": 50000,
            "materialize_tables": True,
        },
    )
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(
        db_session,
        project,
        conv,
        "Set up a live monitor for BTC, SOL, PLTR, and HYPE that keeps a "
        "running price table, flags sharp moves, and shows me the latest "
        "anomalies in a separate review table.",
    )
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
                "action": "generate_workflow",
                "name": "Live BTC/SOL/PLTR/HYPE Price Monitor",
                "connector_nodes": [
                    {
                        "node_key": "hyperliquid_live_prices",
                        "node_type": "connector_sync",
                        "display_name": "Hyperliquid live prices",
                        "config": {
                            "connector_id": str(hyperliquid.id),
                            "connector_type": "hyperliquid_market_data",
                        },
                    },
                    {
                        "node_key": "pltr_live_quotes",
                        "node_type": "connector_sync",
                        "display_name": "PLTR live quotes",
                        "config": {
                            "connector_id": str(yahoo_live.id),
                            "connector_type": "yahoo_finance_live_market_data",
                        },
                    },
                ],
                "analytics_nodes": [
                    {
                        "node_key": "market_anomalies",
                        "node_type": "stream_analytics",
                        "display_name": "Market anomaly review",
                        "dependencies": ["hyperliquid_live_prices", "pltr_live_quotes"],
                        "config": {
                            "entity_column": "symbol",
                            "time_column": "observed_at",
                            "value_column": "price",
                            "window_size": 16,
                            "zscore_threshold": 2,
                            "drift_threshold": 0.02,
                        },
                    }
                ],
                "writeback_nodes": [
                    {
                        "node_key": "notify_review",
                        "node_type": "notification",
                        "config": {},
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "hyperliquid_stream",
                        "trigger_type": "stream",
                        "config": {"connector_id": str(hyperliquid.id)},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    definition_id = uuid.UUID(result["managed_pipeline"]["definition_id"])
    assert definition_id == existing.id
    definition = get_pipeline_definition(db_session, project=project, definition_id=definition_id)
    assert definition.name == "Live BTC/SOL/PLTR/HYPE Price Monitor"
    nodes, triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert "hyperliquid_live_prices" in nodes_by_key
    assert "pltr_live_quotes" in nodes_by_key
    assert nodes_by_key["notify_review"].node_type == "notification"
    assert nodes_by_key["notify_review"].enabled is False
    assert nodes_by_key["notify_review"].config["configuration_required"] is True
    assert nodes_by_key["market_anomalies"].node_type == "stream_analytics"
    assert {dep["node_key"] for dep in nodes_by_key["market_anomalies"].dependencies} == {
        "hyperliquid_live_prices",
        "pltr_live_quotes",
    }
    # The stream trigger from the payload is kept; the connector node without a
    # trigger gets the default connector_completion trigger from the graph
    # builder (the deleted demo repair layer used to strip it).
    trigger_types = {trigger.trigger_type for trigger in triggers}
    assert "stream" in trigger_types
    assert "manual" in trigger_types
    assert "cron" not in trigger_types


def test_fresh_setup_prompt_updates_active_automation_workspace(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    active = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Open stale workflow"),
        actor_id=admin_user.id,
    )
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(
        db_session,
        project,
        conv,
        "Set up this pipeline to sync the configured source into a review table.",
    )
    _add_user_prompt(
        db_session,
        project,
        conv,
        "[system] Continue now by calling control_workflow_automation with "
        "action=generate_workflow.",
    )
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(active.id),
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
                "name": "Live anomaly monitor",
                "connector_nodes": [
                    {
                        "node_key": "coingecko_prices",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow"
    definition_id = uuid.UUID(result["managed_pipeline"]["definition_id"])
    assert definition_id == active.id
    active_nodes, _active_triggers = definition_to_parts(db_session, active)
    assert [node.node_key for node in active_nodes] == ["coingecko_prices"]


def test_changed_most_recently_prompt_updates_active_automation_workspace(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    active = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Open Coinbase workflow"),
        actor_id=admin_user.id,
    )
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(
        db_session,
        project,
        conv,
        "I want this pipeline to pull the configured source and show what changed most recently.",
    )
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(active.id),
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
                "name": "Live Watchlist Market Risk Feed",
                "connector_nodes": [
                    {
                        "node_key": "watchlist_prices",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    definition_id = uuid.UUID(result["managed_pipeline"]["definition_id"])
    assert definition_id == active.id
    active_nodes, _active_triggers = definition_to_parts(db_session, active)
    assert [node.node_key for node in active_nodes] == ["watchlist_prices"]


def test_control_workflow_automation_accepts_trigger_type_without_trigger_key(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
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
                        "node_key": "sync_coingecko",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
                "functions": [
                    {
                        "key": "shape_prices",
                        "name": "Shape crypto prices",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
                "triggers": [{"trigger_type": "manual"}],
            },
        },
    )

    assert "error" not in result
    _nodes, triggers = definition_to_parts(db_session, definition)
    manual = next(trigger for trigger in triggers if trigger.trigger_type == "manual")
    assert manual.trigger_key == "manual"


def test_control_workflow_automation_wires_enabled_node_for_configure_later_connector(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    # A connector node referencing a configure-later connector (one whose
    # settings/credentials the operator has not supplied yet) is wired as a
    # normal enabled node rather than blocking generation. Readiness lives on the
    # connector's ``configuration_required`` status, not on a disabled node, so
    # finishing setup from the connector card is all it takes to run.
    s3_connector = _connector_config(
        db_session,
        project,
        connector_type="s3",
        display_name="Church crawl S3 credentials",
        config={},
    )
    s3_connector.status = "configuration_required"
    db_session.add(s3_connector)
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(
        db_session,
        project,
        conv,
        "Sync the saved S3 files.",
    )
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
                "action": "generate_workflow",
                "name": "Church crawl parse",
                "connector_nodes": [
                    {
                        "node_key": "sync_s3",
                        "node_type": "connector_sync",
                        "display_name": "Sync S3",
                        "config": {"connector_id": str(s3_connector.id)},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    definition_id = uuid.UUID(result["managed_pipeline"]["definition_id"])
    definition = get_pipeline_definition(db_session, project=project, definition_id=definition_id)
    nodes, _triggers = definition_to_parts(db_session, definition)
    sync_node = next(node for node in nodes if node.node_key == "sync_s3")
    assert sync_node.enabled is True
    assert "configuration_required" not in sync_node.config


def test_control_workflow_automation_preserves_existing_connector_settings_on_edit(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    s3_connector = _connector_config(
        db_session,
        project,
        connector_type="s3",
        display_name="Church crawl S3 credentials",
        config={},
        credentials={
            "access_key_id": "test-access-key",
            "secret_access_key": "test-secret-key",
        },
    )
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(
            project,
            name="Church crawl parse",
            nodes=[
                {
                    "node_key": "sync_s3",
                    "node_type": "connector_sync",
                    "display_name": "Sync S3",
                    "config": {
                        "connector_id": str(s3_connector.id),
                        "dispatch_mode": "pipeline",
                        "connector_config": {
                            "bucket": "lodge-web-corpus-raw-20260608-mark",
                            "region": "us-east-2",
                            "prefix": "web-corpus/catholic-parish-outreach/2026-06-26/",
                            "ingest": {"other": "register"},
                        },
                    },
                }
            ],
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    _add_user_prompt(db_session, project, conv, "Update the saved S3 workflow.")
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
                "definition_id": str(definition.id),
                "connector_nodes": [
                    {
                        "node_key": "sync_s3",
                        "node_type": "connector_sync",
                        "display_name": "Sync S3",
                        "config": {
                            "connector_id": str(s3_connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    updated = get_pipeline_definition(db_session, project=project, definition_id=definition.id)
    nodes, _triggers = definition_to_parts(db_session, updated)
    sync_node = next(node for node in nodes if node.node_key == "sync_s3")
    assert sync_node.config["connector_config"] == {
        "bucket": "lodge-web-corpus-raw-20260608-mark",
        "region": "us-east-2",
        "prefix": "web-corpus/catholic-parish-outreach/2026-06-26/",
        "ingest": {"other": "register"},
    }


def test_control_workflow_automation_normalizes_agent_connector_node_shape(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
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
                        "key": "sync_coingecko",
                        "name": "Sync CoinGecko",
                        "connector_id": str(coingecko_connector.id),
                    }
                ],
                "functions": [
                    {
                        "key": "shape_prices",
                        "name": "Shape crypto prices",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
                "triggers": [{"type": "manual"}],
            },
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "pipeline_generated_workflow", result
    nodes, triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert nodes_by_key["sync_coingecko"].node_type == "connector_sync"
    assert nodes_by_key["sync_coingecko"].display_name == "Sync CoinGecko"
    assert nodes_by_key["sync_coingecko"].config == {"connector_id": str(coingecko_connector.id)}
    assert nodes_by_key["shape_prices"].dependencies[0]["node_key"] == "sync_coingecko"
    manual = next(trigger for trigger in triggers if trigger.trigger_type == "manual")
    assert manual.trigger_key == "manual"


def test_control_workflow_automation_normalizes_writeback_type_alias(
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
                "action": "generate_workflow",
                "name": "Weekly report delivery",
                "agent_nodes": [
                    {
                        "key": "draft_report",
                        "name": "Draft cited report",
                        "instructions": "Draft the report and cite Lodge evidence.",
                    }
                ],
                "writeback_nodes": [
                    {
                        "key": "email_report",
                        "name": "Email report",
                        "writeback_type": "notification",
                        "enabled": True,
                        "settings": {"subject": "Weekly report"},
                    }
                ],
                "triggers": [{"type": "schedule", "schedule_cron": "0 8 * * 5"}],
            },
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "pipeline_generated_workflow", result
    definition_id = uuid.UUID(result["managed_pipeline"]["definition_id"])

    definition = get_pipeline_definition(db_session, project=project, definition_id=definition_id)
    nodes, triggers = definition_to_parts(db_session, definition)
    report_node = next(node for node in nodes if node.node_key == "agent-draft_report")
    email_node = next(node for node in nodes if node.node_key == "email_report")
    schedule = next(trigger for trigger in triggers if trigger.trigger_key == "schedule")
    manual = next(trigger for trigger in triggers if trigger.trigger_key == "manual")
    assert report_node.node_type == "agent_run"
    assert email_node.node_type == "notification"
    assert email_node.display_name == "Email report"
    assert email_node.enabled is False
    assert email_node.dependencies[0]["node_key"] == "agent-draft_report"
    assert email_node.config["subject"] == "Weekly report"
    assert email_node.config["configuration_required"] is True
    assert schedule.trigger_type == "cron"
    assert schedule.config == {"schedule": "0 8 * * 5"}
    assert manual.trigger_type == "manual"


def test_control_workflow_automation_reuses_visible_agent_label_when_task_name_collides(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    existing_task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft cited report",
        status="draft",
        goal_prompt="Existing draft task.",
        created_by=admin_user.id,
    )
    db_session.add(existing_task)
    db_session.commit()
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
                "action": "generate_workflow",
                "name": "Weekly report delivery",
                "agent_nodes": [
                    {
                        "key": "draft_report",
                        "name": "Draft cited report",
                        "instructions": "Draft the report and cite Lodge evidence.",
                    }
                ],
                "writeback_nodes": [
                    {
                        "key": "email_report",
                        "name": "Email report",
                        "writeback_type": "notification",
                        "settings": {"subject": "Weekly report"},
                    }
                ],
            },
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "pipeline_generated_workflow"
    definition_id = uuid.UUID(result["managed_pipeline"]["definition_id"])
    definition = get_pipeline_definition(db_session, project=project, definition_id=definition_id)
    nodes, _triggers = definition_to_parts(db_session, definition)
    report_node = next(node for node in nodes if node.node_key == "agent-draft_report")
    assert report_node.display_name == "Draft cited report"
    generated_task_id = uuid.UUID(report_node.config["agent_task_id"])
    generated_task = db_session.get(WorkflowAgentTask, generated_task_id)
    assert generated_task is not None
    assert generated_task.name == "Draft cited report (2)"


def test_control_workflow_automation_fills_single_connector_completion_trigger(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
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
                        "key": "sync_coingecko",
                        "connector_id": str(coingecko_connector.id),
                    }
                ],
                "functions": [
                    {
                        "key": "shape_prices",
                        "name": "Shape crypto prices",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
                "triggers": [{"type": "connector_completion"}],
            },
        },
    )

    assert "error" not in result
    _nodes, triggers = definition_to_parts(db_session, definition)
    trigger = next(
        trigger for trigger in triggers if trigger.trigger_type == "connector_completion"
    )
    assert trigger.config == {"connector_id": str(coingecko_connector.id)}


def test_control_workflow_automation_bad_trigger_returns_blocker_not_tool_error(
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
                "functions": [
                    {
                        "key": "shape_prices",
                        "name": "Shape crypto prices",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
                "triggers": [{"display_name": "Manual run"}],
            },
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == "trigger specs require trigger_type"


def test_control_workflow_automation_preserves_explicit_datatable_materialization(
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
                "functions": [
                    {
                        "key": "shape_claims",
                        "name": "Shape claims",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "output_schema": [{"asset_kind": "datatable", "role": "claims"}],
                    }
                ],
                "writeback_nodes": [
                    {
                        "node_key": "publish_claims",
                        "node_type": "datatable_materialization",
                        "config": {},
                    }
                ],
            },
        },
    )

    assert "error" not in result
    nodes, _triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert set(nodes_by_key) == {"shape_claims", "publish_claims"}


def test_control_workflow_automation_keeps_explicit_existing_datatable_materialization(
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
    _add_user_prompt(
        db_session,
        project,
        conv,
        "Materialize existing claims output from this workflow into the existing review table.",
    )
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
                "functions": [
                    {
                        "key": "shape_claims",
                        "name": "Shape claims",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "output_schema": [{"asset_kind": "datatable", "role": "claims"}],
                    }
                ],
                "writeback_nodes": [
                    {
                        "node_key": "publish_claims",
                        "node_type": "datatable_materialization",
                        "config": {"upstream_node_key": "shape_claims"},
                    }
                ],
            },
        },
    )

    assert "error" not in result
    nodes, _triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert set(nodes_by_key) == {"shape_claims", "publish_claims"}
    assert nodes_by_key["publish_claims"].node_type == "datatable_materialization"
    assert nodes_by_key["publish_claims"].dependencies == [
        {
            "node_key": "shape_claims",
            "required": True,
            "on_failure": "stop_downstream",
            "include_upstream": False,
        }
    ]
