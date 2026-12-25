"""Tests for the transform execution-lineage read model."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.assets.materializations import AssetMaterialization
from backend.models.assets.versions import AssetVersion
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.models.transforms.usage_events import TransformUsageEvent

pytestmark = pytest.mark.integration


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _seed_table(
    session: Session,
    project: Project,
    *,
    name: str,
    rows: int = 0,
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=name,
        pg_table_name=f"data_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "id", "type": "integer"}],
        row_count=rows,
        source_filename=f"{name}.csv",
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _seed_transform(
    session: Session,
    project: Project,
    *,
    input_table: DataTable | None = None,
    output_table: DataTable | None = None,
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="lineage transform",
        kind="sql",
        source_code="SELECT 1 AS id",
        inputs=[
            {
                "name": "source",
                "kind": "datatable",
                "id": str(input_table.id),
            }
        ]
        if input_table
        else [],
        output_asset_kind="datatable" if output_table else None,
        output_asset_id=output_table.id if output_table else None,
        version=2,
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def test_execution_lineage_links_run_inputs_output_version_and_materialization(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    async_redis,
) -> None:
    input_table = _seed_table(db_session, project, name="Source table", rows=3)
    output_table = _seed_table(db_session, project, name="Output table", rows=3)
    transform = _seed_transform(
        db_session,
        project,
        input_table=input_table,
        output_table=output_table,
    )
    now = _utcnow()
    v1 = AssetVersion(
        tenant_id=project.tenant_id,
        asset_kind="transform",
        asset_id=transform.id,
        version_number=1,
        label="created",
        snapshot={"source_code": "SELECT 1"},
        created_at=now - timedelta(minutes=20),
    )
    v2 = AssetVersion(
        tenant_id=project.tenant_id,
        asset_kind="transform",
        asset_id=transform.id,
        version_number=2,
        label="reviewed",
        snapshot={"source_code": "SELECT 1 AS id"},
        created_at=now - timedelta(minutes=5),
    )
    run = TransformUsageEvent(
        transform_id=transform.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        kind="sql",
        outcome="success",
        duration_ms=42,
        output_row_count=3,
        emitted_at=now,
    )
    materialization = AssetMaterialization(
        tenant_id=project.tenant_id,
        asset_kind="datatable",
        asset_id=output_table.id,
        emitted_at=now - timedelta(seconds=1),
        metadata_json={
            "transform_id": str(transform.id),
            "transform_kind": "sql",
            "row_count": 3,
        },
    )
    db_session.add(v1)
    db_session.add(v2)
    db_session.add(run)
    db_session.add(materialization)
    db_session.commit()

    res = admin_client.get(f"/api/transforms/{transform.id}/execution-lineage")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["transform_id"] == str(transform.id)
    assert body["inputs"] == [
        {
            "kind": "datatable",
            "id": str(input_table.id),
            "name": "Source table",
        }
    ]
    assert body["output"] == {
        "kind": "datatable",
        "id": str(output_table.id),
        "name": "Output table",
    }
    assert len(body["runs"]) == 1
    run_body = body["runs"][0]
    assert run_body["id"] == str(run.id)
    assert run_body["outcome"] == "success"
    assert run_body["duration_ms"] == 42
    assert run_body["version"]["id"] == str(v2.id)
    assert run_body["version"]["version_number"] == 2
    assert run_body["materialization"]["id"] == str(materialization.id)
    assert run_body["materialization"]["row_count"] == 3


def test_execution_lineage_uses_checkpoint_at_or_before_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    async_redis,
) -> None:
    transform = _seed_transform(db_session, project)
    now = _utcnow()
    before_run = AssetVersion(
        tenant_id=project.tenant_id,
        asset_kind="transform",
        asset_id=transform.id,
        version_number=1,
        snapshot={"source_code": "SELECT 1"},
        created_at=now - timedelta(minutes=10),
    )
    after_run = AssetVersion(
        tenant_id=project.tenant_id,
        asset_kind="transform",
        asset_id=transform.id,
        version_number=2,
        snapshot={"source_code": "SELECT 2"},
        created_at=now + timedelta(minutes=10),
    )
    db_session.add(before_run)
    db_session.add(after_run)
    db_session.add(
        TransformUsageEvent(
            transform_id=transform.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            kind="sql",
            outcome="error",
            duration_ms=5,
            emitted_at=now,
        )
    )
    db_session.commit()

    res = admin_client.get(f"/api/transforms/{transform.id}/execution-lineage")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["runs"][0]["version"]["id"] == str(before_run.id)
    assert body["runs"][0]["version"]["version_number"] == 1
    assert body["runs"][0]["materialization"] is None


def test_execution_lineage_does_not_hydrate_cross_project_input_names(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    async_redis,
) -> None:
    other_project = Project(
        id=uuid.uuid4(),
        name="Other Project",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.commit()
    outside_table = _seed_table(db_session, other_project, name="Do Not Reveal", rows=1)
    transform = _seed_transform(db_session, project, input_table=outside_table)

    res = admin_client.get(f"/api/transforms/{transform.id}/execution-lineage")

    assert res.status_code == 200, res.text
    assert res.json()["inputs"] == [
        {
            "kind": "datatable",
            "id": str(outside_table.id),
            "name": "source",
        }
    ]


def test_execution_lineage_requires_project_access(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    async_redis,
) -> None:
    transform = _seed_transform(db_session, project)

    res = user_client.get(f"/api/transforms/{transform.id}/execution-lineage")

    assert res.status_code in (403, 404)


def test_unknown_transform_execution_lineage_404(
    admin_client: TestClient,
    async_redis,
) -> None:
    res = admin_client.get(f"/api/transforms/{uuid.uuid4()}/execution-lineage")

    assert res.status_code == 404
