"""Shared helpers for admin managed-pipeline registry API tests."""

# ruff: noqa: F401

from __future__ import annotations

import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_service
from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.core.connectors.jobs.dispatch import connector_lock_key
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.storage.tiered_read import TieredReadResult
from backend.core.transforms.execution.sql import TransformExecutionError, TransformResult
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.assets.versions import AssetVersion
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.pipelines import (
    ManagedPipelineBackfill,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineRun,
    ManagedPipelineRunEvent,
    ManagedPipelineRunEventKind,
    ManagedPipelineRunStatus,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.transforms import Transform, TransformKind, TransformOperationKind
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines import (
    advance_pipeline_run,
    create_pipeline_definition,
    create_pipeline_run_record,
    dispatch_due_pipeline_triggers,
    dispatch_pipeline_triggers_for_connector_completion,
    run_nodes_for_run,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table
from backend.tests.support.pipeline_actors import (
    as_pipeline_worker,
    persist_stored_table,
    persist_transform_output,
    pipeline_actor_scope,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def pipeline_project_scope(project: Project):
    """Direct pipeline service calls use the admitted project's tenant."""
    with tenant_scope(project.tenant_id):
        yield


def _advance_run_for_assertions(
    db_session: Session,
    *,
    project: Project,
    run_id: str,
    actor_id: uuid.UUID | None = None,
) -> None:
    advance_pipeline_run(
        db_session,
        project=project,
        run_id=uuid.UUID(run_id),
        actor_id=actor_id,
    )
    db_session.commit()


def _definition_payload(project: Project, connector: ConnectorConfig) -> dict:
    return {
        "project_id": str(project.id),
        "name": "Live market data pipeline",
        "description": "Sync and publish governed market data.",
        "status": "active",
        "retry_policy": {"max_attempts": 3},
        "freshness_policy": {"max_lag_minutes": 15},
        "nodes": [
            {
                "node_key": "sync_market",
                "node_type": "connector_sync",
                "display_name": "Sync market feed",
                "config": {"connector_id": str(connector.id)},
            }
        ],
        # connector_sync nodes require a connector_completion trigger so the
        # pipeline observes new syncs from the connector's own scheduler. See
        # _validate_connector_sync_trigger_coverage in service.py.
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


def _create_transform(
    session: Session,
    project: Project,
    admin_user: User,
    *,
    display_name: str = "Publish market facts",
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=display_name,
        kind=TransformKind.SQL.value,
        source_code="SELECT 1 AS value",
        created_by=admin_user.id,
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def _connector_transform_payload(
    project: Project,
    connector: ConnectorConfig,
    transform: Transform,
    *,
    triggers: list[dict] | None = None,
    retry_policy: dict | None = None,
) -> dict:
    return {
        "project_id": str(project.id),
        "name": f"Connector to transform {uuid.uuid4()}",
        "status": "active",
        "retry_policy": retry_policy or {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "sync_market",
                "node_type": "connector_sync",
                "display_name": "Sync market feed",
                "config": {"connector_id": str(connector.id)},
            },
            {
                "node_key": "publish_market",
                "node_type": "transform_run",
                "display_name": "Publish market facts",
                "config": {"transform_id": str(transform.id)},
                "dependencies": [{"node_key": "sync_market"}],
            },
        ],
        # See _validate_connector_sync_trigger_coverage: connector_sync nodes
        # require a connector_completion trigger so the pipeline observes new
        # syncs from the connector's own scheduler.
        "triggers": triggers
        if triggers is not None
        else [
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


def _transform_only_payload(
    project: Project,
    transform: Transform,
    *,
    triggers: list[dict] | None = None,
    retry_policy: dict | None = None,
) -> dict:
    return {
        "project_id": str(project.id),
        "name": f"Transform only {uuid.uuid4()}",
        "status": "active",
        "retry_policy": retry_policy or {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "publish_market",
                "node_type": "transform_run",
                "display_name": "Publish market facts",
                "config": {"transform_id": str(transform.id)},
            }
        ],
        "triggers": triggers
        if triggers is not None
        else [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual run",
                "config": {},
            }
        ],
    }


def _patch_transform_executor(monkeypatch: pytest.MonkeyPatch, *, row_count: int = 7) -> uuid.UUID:
    output_id = uuid.uuid4()

    def _fake_execute(
        session: Session,
        transform: Transform,
        **_kwargs: Any,
    ) -> TransformResult:
        persist_transform_output(
            session,
            transform,
            output_id=output_id,
            pg_table_name="dt_pipeline_output",
            row_count=row_count,
        )
        return TransformResult(
            output_datatable_id=output_id,
            pg_table_name="dt_pipeline_output",
            row_count=row_count,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform",
        _fake_execute,
    )
    return output_id


def _assert_unmapped_tables_noted(body: dict[str, Any]) -> None:
    """A run whose output tables are not on the Data Map yet succeeds with a note."""
    assert body["status"] == ManagedPipelineRunStatus.SUCCEEDED.value, body.get(
        "terminal_error_summary"
    )
    assert body["aggregate_counts"]["ontology_unmapped_tables"] >= 1
    assert "ontology_contract_blockers" not in body["aggregate_counts"]
    assert any(
        asset.get("role") == "pipeline_border_unmapped_table" for asset in body["output_assets"]
    )


def _seed_connector_job(
    session: Session,
    *,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    status: str = "complete",
    result_details: dict | None = None,
) -> IngestionJob:
    """Seed an IngestionJob for a connector. Returns the persisted job.

    Replaces the old monkey-patched dispatch helper. Under the
    observe-only model, pipelines do not start syncs themselves -- they
    observe the most recent
    IngestionJob written by the connector's own scheduler. Tests now
    seed that job directly in the DB.
    """
    job = IngestionJob(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=connector.project_id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status=status,
        total_files=2 if status == "complete" else 0,
        processed_files=2 if status == "complete" else 0,
        result_details=result_details,
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def _create_admin(session: Session, *, email: str, tenant_id: uuid.UUID) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("test-password-1234"),
        is_admin=True,
        is_active=True,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _columns(*names: str) -> list[dict[str, str]]:
    return [{"name": name, "type": "TEXT"} for name in names]


def _datatable(
    session: Session,
    project: Project,
    *,
    name: str,
    columns: list[dict[str, str]],
    pk_columns: list[str] | None = None,
    row_count: int = 0,
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=columns,
        row_count=row_count,
        source_filename=f"{name}.csv",
        pk_columns=pk_columns,
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _seed_entity_type(session: Session, project: Project, name: str) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.replace("_", " ").title(),
            properties=[],
        )
    )
    session.commit()


def _mapping(
    session: Session,
    table: DataTable,
    *,
    entity_type: str,
    identity_columns: list[str],
    name_column: str | None,
    property_mappings: list[dict[str, str]] | None = None,
) -> TabularOntologyMapping:
    config = {
        "entity_type": entity_type,
        "display_name": entity_type.replace("_", " ").title(),
        "identity_columns": identity_columns,
        "name_column": name_column,
        "property_mappings": property_mappings or [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _patch_tabular_rows(
    monkeypatch: pytest.MonkeyPatch,
    rows_by_table: dict[uuid.UUID, list[dict[str, Any]]],
) -> None:

    monkeypatch.setattr(
        tabular_service,
        "open_row_stream",
        fake_open_row_stream_by_table(rows_by_table),
    )


def _entity(
    session: Session,
    project: Project,
    *,
    name: str,
    entity_type: str = "person",
    properties: dict[str, Any] | None = None,
) -> Entity:
    row = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[name],
        properties=properties or {},
        mention_count=1,
        source_documents=[],
        context_summary="",
    )
    session.add(row)
    session.flush()
    return row


def _scope_lineage_project(
    db_session: Session,
    *,
    project: Project,
    admin_user: User,
    connector: ConnectorConfig | None = None,
) -> None:
    """Give lineage-producing pipeline tests a normal tenant-scoped project."""
    tenant_id = project.tenant_id or admin_user.tenant_id or uuid.uuid4()
    project.tenant_id = tenant_id
    admin_user.tenant_id = tenant_id
    db_session.add(project)
    db_session.add(admin_user)
    if connector is not None:
        connector.tenant_id = tenant_id
        db_session.add(connector)
    db_session.commit()


__all__ = [name for name in globals() if not name.startswith("__")]
