from __future__ import annotations

import asyncio

import pytest
from sqlmodel import Session

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.lodge_project_operations import (
    LodgeProjectOperationsSource,
)
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def test_project_operations_source_reports_operator_review_items(
    db_session: Session,
    project: Project,
    admin_user: User,
    session_factory,
) -> None:
    monitored_connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="coinbase_market_data",
        display_name="Coinbase live prices",
        credentials_encrypted="{}",
        status="active",
        config_json={"product_ids": ["BTC-USD"]},
    )
    operations_connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="lodge_project_operations",
        display_name="Project operations monitor",
        credentials_encrypted="{}",
        status="active",
        config_json={"lookback_days": 30, "stale_after_hours": 1},
    )
    stale_definition = ManagedPipelineDefinition(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Stale workflow",
        status="active",
        workspace_kind="workflow_automation",
    )
    failed_definition = ManagedPipelineDefinition(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Broken workflow",
        status="active",
        workspace_kind="workflow_automation",
    )
    db_session.add(monitored_connector)
    db_session.add(operations_connector)
    db_session.add(stale_definition)
    db_session.add(failed_definition)
    db_session.commit()
    db_session.refresh(monitored_connector)
    db_session.refresh(operations_connector)
    db_session.refresh(failed_definition)

    failed_job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=admin_user.id,
        status="failed",
        job_type="connector_sync",
        connector_id=monitored_connector.id,
        total_files=3,
        processed_files=2,
        failed_files=1,
        error_message="upstream unavailable",
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=failed_definition.id,
        run_key="broken-workflow-1",
        definition_version=1,
        trigger_reason="manual",
        status="failed",
        terminal_error_summary="node failed",
    )
    db_session.add(failed_job)
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)

    failed_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        definition_id=failed_definition.id,
        node_key="market_data",
        node_type="connector_sync",
        status="failed",
        attempt_count=1,
        error_samples=[{"message": "connector timeout"}],
    )
    missing_output_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        definition_id=failed_definition.id,
        node_key="analytics",
        node_type="stream_analytics",
        status="succeeded",
        output_assets=[],
    )
    db_session.add(failed_node)
    db_session.add(missing_output_node)
    db_session.commit()

    source = LodgeProjectOperationsSource(
        credentials={},
        config={"lookback_days": 30, "stale_after_hours": 1},
    )
    source.bind_runtime(session_factory=session_factory, connector=operations_connector)
    stream = source.streams()[0]

    async def _collect() -> list[dict]:
        return [
            record.data
            async for record in stream.read_records(sync_mode=SyncMode.INCREMENTAL)
        ]

    review_rows = asyncio.run(_collect())

    assert {row["issue_type"] for row in review_rows} >= {
        "connector_run_needs_review",
        "pipeline_node_failed",
        "missing_node_outputs",
        "stale_automation",
    }
    assert source._tables["connector_runs"][0]["connector_name"] == "Coinbase live prices"
    assert source._tables["failed_pipeline_nodes"][0]["error_detail"] == "connector timeout"
    assert source._tables["missing_outputs"][0]["node_key"] == "analytics"
    assert any(
        row["workflow_name"] == "Stale workflow"
        for row in source._tables["stale_automations"]
    )


def test_project_operations_source_advertises_streaming_monitor_capability() -> None:
    spec = LodgeProjectOperationsSource.spec()

    assert spec.features["supports_streaming"] is True
    assert spec.features["trigger_modes"] == ["stream", "manual"]
