"""Run-scope semantics for the two node-run buttons.

Run this node = ONLY the start node (upstream reused from prior outputs);
Run from here = the start node plus its downstream closure. Run-to-node
(upstream closure) has no UI surface anymore.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineRunStatus
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.service import (
    create_pipeline_definition,
)
from backend.modules.managed_pipelines.runs.records import (
    create_pipeline_run_record,
    run_nodes_for_run,
)

pytestmark = pytest.mark.unit


def _definition(db_session: Session, project: Project):
    return create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="chain",
            workspace_kind="workflow_automation",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="a", node_type="ontology_query", config={}, enabled=True
                ),
                ManagedPipelineNodeSpec(
                    node_key="b",
                    node_type="operation_report",
                    config={},
                    enabled=True,
                    dependencies=[ManagedPipelineDependencySpec(node_key="a")],
                ),
                ManagedPipelineNodeSpec(
                    node_key="c",
                    node_type="operation_report",
                    config={},
                    enabled=True,
                    dependencies=[ManagedPipelineDependencySpec(node_key="b")],
                ),
            ],
            triggers=[],
        ),
        actor_id=None,
    )


def _succeed_node(
    db_session: Session,
    definition,
    node_key: str,
    *,
    run_key: str,
) -> None:
    """Give ``node_key`` a prior successful run output that reuse can pick up."""
    prior = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key=run_key,
        trigger_reason="manual",
    )
    now = datetime.now(timezone.utc)
    for node in run_nodes_for_run(db_session, prior.id):
        if node.node_key == node_key:
            node.status = ManagedPipelineRunStatus.SUCCEEDED.value
            node.completed_at = now
            node.output_assets = [
                {
                    "asset_kind": "primitive_asset_bundle",
                    "role": "ontology_entities",
                    "rows": [{"entity_id": "prior-output"}],
                }
            ]
            db_session.add(node)
    prior.status = ManagedPipelineRunStatus.SUCCEEDED.value
    prior.completed_at = now
    db_session.add(prior)
    db_session.commit()










