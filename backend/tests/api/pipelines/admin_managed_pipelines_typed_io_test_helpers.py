"""Shared helpers for admin managed-pipeline typed-IO tests."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform, TransformKind
from backend.modules.assets import AssetKind


def columns(*names: str) -> list[dict[str, str]]:
    return [{"name": name, "type": "TEXT"} for name in names]


def datatable(
    session: Session,
    project: Project,
    *,
    name: str,
    table_columns: list[dict[str, str]] | None = None,
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=table_columns or columns("id", "value"),
        row_count=0,
        source_filename=f"{name}.csv",
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def transform_with_inputs(
    session: Session,
    project: Project,
    admin_user: User,
    *,
    input_tables: list[DataTable],
    output_table: DataTable | None = None,
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"Transform {uuid.uuid4()}",
        kind=TransformKind.SQL.value,
        source_code="SELECT 1 AS value",
        inputs=[
            {
                "kind": AssetKind.DATATABLE.value,
                "id": str(table.id),
                "name": table.display_name.lower().replace(" ", "_"),
            }
            for table in input_tables
        ],
        output_asset_kind=AssetKind.DATATABLE.value if output_table else None,
        output_asset_id=output_table.id if output_table else None,
        created_by=admin_user.id,
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def connector_to_transform_payload(
    project: Project,
    connector: ConnectorConfig,
    transform: Transform,
    *,
    transform_config_extras: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Two-node pipeline: connector_sync upstream, transform_run downstream."""
    transform_config: dict[str, Any] = {"transform_id": str(transform.id)}
    if transform_config_extras:
        transform_config.update(transform_config_extras)
    return {
        "project_id": str(project.id),
        "name": f"Typed IO pipeline {uuid.uuid4()}",
        "status": "active",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "sync_source",
                "node_type": "connector_sync",
                "display_name": "Sync source",
                "config": {"connector_id": str(connector.id)},
            },
            {
                "node_key": "publish",
                "node_type": "transform_run",
                "display_name": "Publish",
                "config": transform_config,
            },
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual run",
                "config": {},
            },
            {
                "trigger_key": "after_sync",
                "trigger_type": "connector_completion",
                "display_name": "After connector sync",
                "config": {"connector_id": str(connector.id)},
            },
        ],
    }


def post_definition(client: TestClient, payload: dict[str, Any]) -> Any:
    return client.post("/api/admin/pipelines/definitions", json=payload)
