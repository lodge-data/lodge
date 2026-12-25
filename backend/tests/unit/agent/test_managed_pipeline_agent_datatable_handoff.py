from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.automation import AgentProjectAsset, WorkflowAgentTask
from backend.models.communications.conversations import Conversation
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.agent_task_outputs import (
    conversation_generated_assets,
)
from backend.modules.managed_pipelines.agent_task_outputs_validation import (
    validate_required_outputs,
)
from backend.modules.managed_pipelines.agent_task_prompts import agent_question
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.ontology_operation_runtime import _target_rows
from backend.modules.managed_pipelines.typed_io import UpstreamLinkError, validate_upstream_link
from backend.tests.unit.agent.agent_run_helpers import (
    finish_agent_step,
    seed_pipeline_run,
    start_agent_step,
)


def test_datatable_prompt_requires_direct_typed_delivery(
    project: Project,
) -> None:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Research cohort",
        goal_prompt="Research every athlete and emit the combined ledger.",
        output_contract={
            "asset_kind": "datatable",
            "deliverable": "strict research ledger",
            "no_truncation": True,
        },
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-research-cohort-01",
        node_type="agent_run",
        status="running",
    )

    prompt = agent_question(
        task=task,
        settings={},
        inputs=[],
        run_node=run_node,
        project=project,
        output_role="combined_ledger",
    )

    assert "action='deliver_table'" in prompt
    assert "role='combined_ledger'" in prompt
    assert "Do not call deliver_file for this output" in prompt
    assert '"output_role": "combined_ledger"' in prompt
    assert "The DataTable returned by deliver_table is the durable pipeline deliverable" in prompt


def test_agent_output_role_preflight_rejects_mismatched_consumer(
    db_session: Session,
    project: Project,
) -> None:
    upstream = ManagedPipelineNodeSpec(
        node_key="research",
        node_type="agent_run",
        display_name="Research",
        config={"agent_task_id": str(uuid.uuid4()), "row_output_role": "combined_ledger"},
    )
    downstream = ManagedPipelineNodeSpec(
        node_key="validate",
        node_type="agent_run",
        display_name="Validate",
        config={
            "agent_task_id": str(uuid.uuid4()),
            "upstream_node_key": "research",
            "upstream_output_role": "different_ledger",
        },
    )

    with pytest.raises(UpstreamLinkError, match="different_ledger"):
        validate_upstream_link(
            db_session,
            downstream=downstream,
            upstream=upstream,
            project=project,
        )


def test_agent_output_role_preflight_accepts_matching_consumer(
    db_session: Session,
    project: Project,
) -> None:
    upstream = ManagedPipelineNodeSpec(
        node_key="research",
        node_type="agent_run",
        display_name="Research",
        config={"agent_task_id": str(uuid.uuid4()), "row_output_role": "combined_ledger"},
    )
    downstream = ManagedPipelineNodeSpec(
        node_key="validate",
        node_type="agent_run",
        display_name="Validate",
        config={
            "agent_task_id": str(uuid.uuid4()),
            "upstream_node_key": "research",
            "upstream_output_role": "combined_ledger",
        },
    )

    validate_upstream_link(
        db_session,
        downstream=downstream,
        upstream=upstream,
        project=project,
    )


@pytest.mark.usefixtures("acting_admin")
def test_delivered_datatable_role_hydrates_rows_for_operation_propose(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    run = seed_pipeline_run(db_session, project, admin_user)
    started_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Agent table handoff",
        mode="build",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft campaign rows",
        goal_prompt="Emit campaign_drafts rows.",
        output_contract={"asset_kind": "datatable", "deliverable": "campaign_drafts"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=run.definition_id,
        project_id=project.id,
        node_key="agent-drafts",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    start_agent_step(db_session, project, run_node, started_at=started_at)
    table = create_table_from_dataframe(
        db_session,
        project.id,
        "Campaign drafts",
        pd.DataFrame(
            [
                {
                    "campaign_entity_id": str(uuid.uuid4()),
                    "operation_parameters": {"subject": "Hello"},
                }
            ]
        ),
    )
    db_session.add(
        AgentProjectAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            conversation_id=conversation.id,
            asset_kind="datatable",
            asset_id=table.id,
            display_name=table.display_name,
            summary="Typed campaign rows",
            metadata_json={
                "source": "run_python.deliver_table",
                "role": "campaign_drafts",
            },
            created_by=admin_user.id,
        )
    )
    db_session.commit()

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )
    bundles = [
        asset
        for asset in assets
        if asset.get("asset_kind") == "primitive_asset_bundle"
        and asset.get("role") == "campaign_drafts"
    ]
    assert len(bundles) == 1
    assert bundles[0]["row_count"] == 1
    assert bundles[0]["source_asset_id"] == str(table.id)
    delivered_tables = [asset for asset in assets if asset.get("asset_kind") == "datatable"]
    assert len(delivered_tables) == 1
    assert delivered_tables[0]["row_count"] == 1
    validate_required_outputs(task.output_contract, assets)

    finish_agent_step(db_session, project, run_node, assets)
    propose = ExecutionNode(
        node_key="propose-campaigns",
        node_type="operation_propose",
        config={"upstream_output_role": "campaign_drafts"},
        dependencies=[{"node_key": "agent-drafts"}],
        enabled=True,
    )
    assert (
        _target_rows(
            db_session,
            project,
            propose,
            {"agent-drafts": run_node},
        )
        == bundles[0]["rows"]
    )
