"""Committed pipeline lifecycle fixtures for real writeback admission tests."""

import uuid

from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
)
from backend.tests.support.database_roles import owner_role


def _persist_notification_run(
    db_session,
    project,
    *,
    config: dict,
) -> ManagedPipelineRunNode:
    definition = ManagedPipelineDefinition(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Standalone alert {uuid.uuid4()}",
        status="draft",
        owner_id=project.owner_id,
        created_by=project.owner_id,
        updated_by=project.owner_id,
    )
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"run-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.RUNNING.value,
        actor_id=project.owner_id,
    )
    run_node = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="nightly_alert",
        node_type="notification",
        status=ManagedPipelineRunStatus.RUNNING.value,
    )
    with owner_role(db_session):
        db_session.add(definition)
        db_session.flush()
        db_session.add(run)
        db_session.flush()
        db_session.add(run_node)
        db_session.flush()
    db_session.commit()
    return run_node


def seal_pipeline_fixture_output(session, project, node):
    """Seal newly authored fixture content at its first persisted output write."""
    from backend.modules.assets import AssetKind, model_for
    from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot

    session.add(node)
    session.flush()
    outputs = []
    for output in node.output_assets:
        identity = output.get("asset_id") or output.get("source_asset_id")
        sources = []
        if identity:
            source = session.get(model_for(AssetKind(output["asset_kind"])), uuid.UUID(identity))
            if source is not None and source.project_id == project.id:
                sources = [{"asset_kind": output["asset_kind"], "asset_id": identity}]
        outputs.append(
            capture_snapshot(
                session,
                project,
                node,
                output,
                actor_id=project.owner_id,
                sources=sources,
                parents=[],
            )
        )
    node.output_assets = outputs
    session.add(node)
