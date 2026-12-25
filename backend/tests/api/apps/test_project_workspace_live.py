from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.projects.workspace import _live_attachment_map
from backend.models.documents.documents import Document
from backend.models.pipelines import ManagedPipelineRunStatus
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineTrigger
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis", "acting_admin")]


def test_workspace_live_filter_returns_attached_assets_with_controls(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Live market ticks",
        pg_table_name=f"data_{project.id.hex[:8]}_live_market_ticks",
        row_count=10_000,
    )
    db_session.add(table)
    db_session.add(
        Document(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Static memo",
            source_path="/seed/static-memo.txt",
            chunk_count=1,
        )
    )
    definition = ManagedPipelineDefinition(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Live market monitor",
        status="active",
        workspace_kind="workflow_automation",
        active_version=1,
    )
    db_session.add(definition)
    trigger = ManagedPipelineTrigger(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        trigger_key="live_ticks",
        trigger_type="stream",
        display_name="Live ticks",
        config={"connector_id": str(uuid.uuid4())},
    )
    db_session.add(trigger)
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=1,
        trigger_id=trigger.id,
        run_key=f"stream:{uuid.uuid4()}",
        trigger_reason="stream",
        status=ManagedPipelineRunStatus.RUNNING.value,
    )
    db_session.add(run)
    db_session.add(
        ManagedPipelineRunNode(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            run_id=run.id,
            node_key="market_feed",
            node_type="connector_sync",
            status=ManagedPipelineRunStatus.RUNNING.value,
            output_assets=[
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": str(table.id),
                    "display_name": table.display_name,
                }
            ],
        )
    )
    db_session.commit()

    all_assets = admin_client.get(f"/api/projects/{project.id}/workspace")
    assert all_assets.status_code == 200, all_assets.text
    assert {asset["kind"] for asset in all_assets.json()["assets"]} >= {
        AssetKind.DATATABLE.value,
        AssetKind.DOCUMENT.value,
    }

    live_assets = admin_client.get(
        f"/api/projects/{project.id}/workspace",
        params={"live_only": "true", "include_live": "false"},
    )

    assert live_assets.status_code == 200, live_assets.text
    body = live_assets.json()
    assert body["total"] == 1
    asset = body["assets"][0]
    assert asset["kind"] == AssetKind.DATATABLE.value
    assert asset["id"] == str(table.id)
    assert asset["live"] == {
        "state": "running",
        "run_id": str(run.id),
        "definition_id": str(definition.id),
        "trigger_id": str(trigger.id),
        "trigger_key": "live_ticks",
        "pipeline_name": "Live market monitor",
        "run_status": ManagedPipelineRunStatus.RUNNING.value,
        "attached_via": "stream_output",
        "updated_at": run.updated_at.isoformat().replace("+00:00", "Z"),
    }


def test_workspace_live_filter_keeps_controls_when_resumed_run_has_no_outputs_yet(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Resumed live feed",
        pg_table_name=f"data_{project.id.hex[:8]}_resumed_live_feed",
        row_count=4_000,
    )
    definition = ManagedPipelineDefinition(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Resumed live monitor",
        status="active",
        workspace_kind="workflow_automation",
        active_version=1,
    )
    trigger = ManagedPipelineTrigger(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        trigger_key="resumed_ticks",
        trigger_type="stream",
        display_name="Resumed ticks",
        enabled=True,
        config={"connector_id": str(uuid.uuid4())},
    )
    previous_output_run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=1,
        trigger_id=trigger.id,
        run_key=f"stream:{uuid.uuid4()}",
        trigger_reason="stream",
        status=ManagedPipelineRunStatus.CANCELLED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(table.id),
                "display_name": table.display_name,
            }
        ],
    )
    pending_run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=1,
        trigger_id=trigger.id,
        run_key=f"stream:{uuid.uuid4()}",
        trigger_reason="stream",
        status=ManagedPipelineRunStatus.PENDING.value,
        output_assets=[],
    )
    db_session.add_all([table, definition, trigger, previous_output_run, pending_run])
    db_session.commit()

    response = admin_client.get(
        f"/api/projects/{project.id}/workspace",
        params={"live_only": "true", "kind": ["datatable"]},
    )

    assert response.status_code == 200, response.text
    assets = response.json()["assets"]
    table_asset = next(asset for asset in assets if asset["id"] == str(table.id))
    assert table_asset["live"]["state"] == "running"
    assert table_asset["live"]["run_id"] == str(pending_run.id)
    assert table_asset["live"]["run_status"] == ManagedPipelineRunStatus.PENDING.value
    assert table_asset["live"]["trigger_id"] == str(trigger.id)


def test_live_attachment_map_does_not_silently_cap_stream_producers(
    db_session: Session,
    project: Project,
) -> None:
    definition = ManagedPipelineDefinition(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Many live producers",
        status="active",
        workspace_kind="workflow_automation",
        active_version=1,
    )
    db_session.add(definition)
    expected_refs: set[tuple[str, uuid.UUID]] = set()
    for index in range(505):
        asset_id = uuid.uuid4()
        expected_refs.add((AssetKind.DATATABLE.value, asset_id))
        trigger = ManagedPipelineTrigger(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            trigger_key=f"stream_{index}",
            trigger_type="stream",
            display_name=f"Stream {index}",
            config={"connector_id": str(uuid.uuid4())},
        )
        run = ManagedPipelineRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            definition_version=1,
            trigger_id=trigger.id,
            run_key=f"stream:{uuid.uuid4()}",
            trigger_reason="stream",
            status=ManagedPipelineRunStatus.CANCELLED.value,
            output_assets=[
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": str(asset_id),
                    "display_name": f"Live output {index}",
                }
            ],
        )
        db_session.add(trigger)
        db_session.add(run)
    db_session.commit()

    live_map = _live_attachment_map(db_session, project.id)

    assert expected_refs.issubset(live_map.keys())
    assert len([ref for ref in live_map if ref[0] == AssetKind.DATATABLE.value]) >= 505
