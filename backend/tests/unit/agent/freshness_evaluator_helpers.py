from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.assets.materializations import AssetMaterialization
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.managed_pipelines import create_pipeline_definition


def make_connector(
    session: Session,
    project: Project,
    *,
    last_sync_at: datetime | None,
) -> ConnectorConfig:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        display_name="freshness fixture",
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json={"coin_ids": ["bitcoin"]},
        last_sync_at=last_sync_at,
    )
    session.add(connector)
    session.commit()
    session.refresh(connector)
    return connector


def make_datatable(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"freshness {uuid.uuid4().hex[:8]}",
        pg_table_name=f"dt_freshness_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def seed_asset_materialization(
    session: Session,
    project: Project,
    datatable_id: uuid.UUID,
    *,
    emitted_at: datetime,
) -> None:
    row = AssetMaterialization(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        asset_kind="datatable",
        asset_id=datatable_id,
        emitted_at=emitted_at,
    )
    session.add(row)
    session.commit()


def connector_pipeline(
    session: Session,
    project: Project,
    admin_user: User,
    connector: ConnectorConfig,
    *,
    freshness_policy: dict[str, Any] | None = None,
) -> Any:
    body = ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=f"freshness pipeline {uuid.uuid4().hex[:8]}",
        status="active",
        freshness_policy=freshness_policy or {},
        nodes=[
            ManagedPipelineNodeSpec(
                node_key="sync_market",
                node_type="connector_sync",
                display_name="Sync market",
                config={"connector_id": str(connector.id)},
            )
        ],
        triggers=[
            ManagedPipelineTriggerSpec(
                trigger_key="manual",
                trigger_type="manual",
                display_name="Manual run",
                config={},
            ),
            ManagedPipelineTriggerSpec(
                trigger_key="after_sync",
                trigger_type="connector_completion",
                display_name="After sync",
                config={"connector_id": str(connector.id)},
            ),
        ],
    )
    return create_pipeline_definition(session, project=project, body=body, actor_id=admin_user.id)


def seed_pipeline_run_with_datatable_output(
    session: Session,
    *,
    project: Project,
    definition,
    datatable: DataTable,
    completed_at: datetime,
) -> None:
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=definition.active_version,
        run_key=f"ontology:{uuid.uuid4().hex[:8]}",
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
    )
    session.add(run)
    session.flush()
    session.add(
        ManagedPipelineRunNode(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            run_id=run.id,
            definition_id=definition.id,
            project_id=project.id,
            node_key="sync_market",
            node_type="connector_sync",
            status=ManagedPipelineRunStatus.SUCCEEDED.value,
            completed_at=completed_at,
            output_assets=[
                {
                    "asset_kind": "datatable",
                    "asset_id": str(datatable.id),
                    "role": "connector_output",
                }
            ],
        )
    )
    session.commit()


def seed_active_mapping(
    session: Session,
    project: Project,
    datatable: DataTable,
) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name=f"{datatable.display_name} ontology",
        schema_fingerprint="fp",
        mapping_config={},
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping
