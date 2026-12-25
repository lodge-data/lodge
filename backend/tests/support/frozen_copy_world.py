"""A template that holds what a copy can only carry frozen, or carry with its runtime.

Built on ``definition_copy_world.build_template``, it adds:

- a connector's table with rows, a pipeline that only syncs it, and a
  pipeline that syncs it and then scores it, with a connector trigger;
- a Lodge operations monitor connector's table (rows about the template
  itself) and a connector's raw sync file;
- a table a pipeline step wrote that is no longer in the template;
- an approved SQL transform with its output table and a pipeline that runs it;
- a regression model with an approved version on Azure ML compute and a
  pipeline that predicts with it;
- a superseded version of the suppliers mapping, which the shipments
  mapping's relationship still names;
- an app whose source carries the all-zero UUID as a placeholder.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import pandas as pd
from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.files.persistence import create_file_asset
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.connectors.configs import ConnectorConfig
from backend.models.file_asset import FileAsset
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputePolicy,
    ModelComputeProfile,
    ModelVersion,
)
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.transforms.storage import Transform
from backend.modules.app_workspaces.service import DEFAULT_SOURCE_FILES, create_app_workspace
from backend.modules.managed_pipelines.definitions.service import create_pipeline_definition
from backend.modules.managed_pipelines.function_materialize import (
    PIPELINE_FUNCTION_PRODUCER_KIND,
)
from backend.modules.modeling.runtime_resolution import set_runtime_defaults
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.modules.projects.definition_copy import ids as ids_module
from backend.modules.versions.snapshots.transform import snapshot_transform
from backend.tests.support.acting_person import acting_as
from backend.tests.support.definition_copy_world import DAILY_CRON, TemplateWorld

PRICE_ROWS = pd.DataFrame(
    {"ticker": ["AAA", "BBB", "CCC"], "close": [10.5, 20.25, 30.0], "volume": [100, 200, 300]}
)
OPS_ROWS = pd.DataFrame({"review_key": ["r1", "r2"], "detail": ["internal error", "stale"]})
ORPHAN_ROWS = pd.DataFrame({"hour": [1, 2], "level": [0.5, 0.75]})
SUMMARY_ROWS = pd.DataFrame({"supplier_id": ["S1"], "shipments": [2]})
RAW_SYNC_BYTES = b'{"alerts": []}'
ARTIFACT_BYTES = b"joblib model bytes"
MANIFEST_BYTES = b'{"result": "trained"}'
LOCK_BYTES = b'{"python": "3.12"}'
TRANSFORM_SQL = "SELECT supplier_id, COUNT(*) AS shipments FROM shipments GROUP BY supplier_id"
NIL_UUID = str(ids_module.NIL_UUID)


@dataclass
class FrozenWorld:
    base: TemplateWorld
    connector: ConnectorConfig
    prices: DataTable
    ops_review: DataTable
    raw_sync_file: FileAsset
    orphan: DataTable
    transform: Transform
    summary: DataTable
    model: ModelAsset
    version: ModelVersion
    profile: ModelComputeProfile
    sync_only: ManagedPipelineDefinition
    sync_and_score: ManagedPipelineDefinition
    summarize: ManagedPipelineDefinition
    predict: ManagedPipelineDefinition
    superseded_suppliers_mapping: TabularOntologyMapping


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _connector(session: Session, world: TemplateWorld, connector_type: str) -> ConnectorConfig:
    org = world.org
    connector = ConnectorConfig(
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        connector_type=connector_type,
        display_name=connector_type,
        credentials_encrypted=encrypt_credentials({"api_key": "template-secret"}),
        status="active",
        config_json={},
    )
    session.add(connector)
    session.flush()
    return connector


def _table(
    session: Session,
    world: TemplateWorld,
    name: str,
    rows: pd.DataFrame,
    *,
    source_filename: str | None = None,
) -> DataTable:
    return create_table_from_dataframe(
        session,
        world.org.project.id,
        display_name=name,
        df=rows.copy(),
        source_filename=source_filename or f"{name}.csv",
    )


def _pipeline(
    session: Session,
    world: TemplateWorld,
    name: str,
    nodes: list[ManagedPipelineNodeSpec],
    triggers: list[ManagedPipelineTriggerSpec] | None = None,
) -> ManagedPipelineDefinition:
    org = world.org
    return create_pipeline_definition(
        session,
        project=org.project,
        actor_id=org.user.id,
        body=ManagedPipelineDefinitionCreate(
            project_id=org.project.id,
            name=name,
            triggers_enabled=True,
            nodes=nodes,
            triggers=triggers or [],
        ),
    )


def _put(world: TemplateWorld, key: str, data: bytes) -> None:
    with project_storage_scope(world.org.tenant_id, world.org.project.id):
        get_object_storage().put(key, data, content_type="application/octet-stream")


def _model(session: Session, world: TemplateWorld) -> tuple[ModelAsset, ModelVersion]:
    org = world.org
    model = ModelAsset(
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        name="Shipment weight",
        description="Predicts shipment weight.",
        task_type="regression",
        target_column="weight_kg",
        input_schema={"columns": [{"name": "pieces", "type": "BIGINT"}]},
        output_schema={"columns": [{"name": "prediction", "type": "number"}]},
        training_spec={"algorithm": "ridge", "alpha": 1},
        release_policy={"metric_thresholds": {"r2": {"min": 0.1}}},
        created_by=org.user.id,
        updated_by=org.user.id,
    )
    session.add(model)
    session.flush()
    keys = {
        "artifact_key": f"models/{model.id}/artifacts/{_sha(ARTIFACT_BYTES)}.joblib",
        "manifest_key": f"models/runs/{uuid.uuid4()}/result-{_sha(MANIFEST_BYTES)}.json",
        "environment_lock_key": f"models/{model.id}/environments/{_sha(LOCK_BYTES)}.json",
    }
    for key, data in zip(keys.values(), (ARTIFACT_BYTES, MANIFEST_BYTES, LOCK_BYTES)):
        _put(world, key, data)
    version = ModelVersion(
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        model_id=model.id,
        version=3,
        state="approved",
        runtime_kind="builtin_tabular",
        source_kind="managed_import",
        artifact_sha256=_sha(ARTIFACT_BYTES),
        artifact_size_bytes=len(ARTIFACT_BYTES),
        manifest_sha256=_sha(MANIFEST_BYTES),
        environment_lock_sha256=_sha(LOCK_BYTES),
        input_schema=model.input_schema,
        output_schema=model.output_schema,
        metrics_summary={"r2": 0.4},
        created_by=org.user.id,
        approved_by=org.user.id,
        approved_at=datetime.now(timezone.utc),
        **keys,
    )
    session.add(version)
    session.flush()
    return model, version


def _compute(session: Session, world: TemplateWorld, model: ModelAsset) -> ModelComputeProfile:
    org = world.org
    profile = ModelComputeProfile(
        tenant_id=org.tenant_id,
        name="cpu-ds1v2-standard",
        display_name="CPU small",
        provider="azure_ml_serverless",
        region="centralus",
        instance_type="Standard_DS1_v2",
        quota_name="standardDSv2Family",
        cores_per_instance=1,
        max_runtime_seconds=1800,
        hourly_rate_microusd=73_000,
        environment_id="azureml:lodge-tabular:1",
        code_id="azureml:lodge-runner:1",
        created_by=org.user.id,
    )
    session.add(profile)
    session.flush()
    session.add(
        ModelComputePolicy(
            tenant_id=org.tenant_id,
            monthly_budget_microusd=15_000_000,
            per_run_limit_microusd=1_000_000,
            allowed_profile_ids=[str(profile.id)],
            allowed_regions=["centralus"],
            updated_by=org.user.id,
        )
    )
    session.flush()
    set_runtime_defaults(
        session,
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        model_id=model.id,
        compute_profile_id=profile.id,
        serving_profile_id=None,
        actor_id=org.user.id,
    )
    return profile


def _transform(session: Session, world: TemplateWorld) -> tuple[Transform, DataTable]:
    org = world.org
    transform = Transform(
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        display_name="Supplier summary",
        kind="sql",
        operation_kind="code",
        operation_config={},
        source_code=TRANSFORM_SQL,
        inputs=[{"name": "shipments", "kind": "datatable", "id": str(world.shipments.id)}],
        schedule_cron="0 6 * * *",
        auto_rerun_on_upstream=True,
        created_by=org.user.id,
    )
    session.add(transform)
    session.flush()
    summary = _table(
        session,
        world,
        "Supplier summary",
        SUMMARY_ROWS,
        source_filename=f"transform:{transform.id}",
    )
    transform.output_asset_kind = "datatable"
    transform.output_asset_id = summary.id
    version = snapshot_transform(session, transform.id, label="approved", actor_id=org.user.id)
    transform.published_version_id = version.id
    transform.published_at = datetime.now(timezone.utc)
    session.add(transform)
    session.flush()
    return transform, summary


def add_frozen_template_parts(session: Session, world: TemplateWorld) -> FrozenWorld:
    org = world.org
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        connector = _connector(session, world, "yahoo_finance")
        prices = _table(session, world, "Prices", PRICE_ROWS)
        prices.connector_config_id = connector.id
        ops_connector = _connector(session, world, "lodge_project_operations")
        ops_review = _table(session, world, "Operations review items", OPS_ROWS)
        ops_review.connector_config_id = ops_connector.id
        session.add_all([prices, ops_review])
        raw_sync_file = create_file_asset(
            session,
            project_id=org.project.id,
            tenant_id=org.tenant_id,
            created_by=org.user.id,
            data=RAW_SYNC_BYTES,
            filename="alerts source snapshot",
            content_type="application/json",
            metadata={"connector_config_id": str(connector.id), "page_index": 0},
        )
        sync_node = ManagedPipelineNodeSpec(
            node_key="sync",
            node_type="connector_sync",
            config={"connector_id": str(connector.id), "dispatch_mode": "pipeline"},
        )
        connector_trigger = ManagedPipelineTriggerSpec(
            trigger_key="after_sync",
            trigger_type="connector_completion",
            display_name="After sync",
            config={"connector_id": str(connector.id)},
            enabled=True,
        )
        sync_only = _pipeline(session, world, "Prices sync", [sync_node], [connector_trigger])
        sync_and_score = _pipeline(
            session,
            world,
            "Prices sync and score",
            [
                sync_node,
                ManagedPipelineNodeSpec(
                    node_key="score_prices",
                    node_type="function_run",
                    config={
                        "function_id": str(world.function.id),
                        "static_input_assets": [
                            {"asset_kind": "datatable", "asset_id": str(prices.id)}
                        ],
                    },
                    dependencies=[ManagedPipelineDependencySpec(node_key="sync")],
                ),
            ],
            [
                connector_trigger,
                ManagedPipelineTriggerSpec(
                    trigger_key="by_hand",
                    trigger_type="manual",
                    display_name="By hand",
                    config={},
                    enabled=True,
                ),
                # Scoped to the connector step and the scoring step.
                ManagedPipelineTriggerSpec(
                    trigger_key="daily_score",
                    trigger_type="cron",
                    display_name="Daily sync and score",
                    config={**DAILY_CRON, "target_node_keys": ["sync", "score_prices"]},
                    enabled=True,
                ),
                # Scoped to the connector step alone.
                ManagedPipelineTriggerSpec(
                    trigger_key="hourly_sync",
                    trigger_type="cron",
                    display_name="Hourly sync",
                    config={
                        "schedule": "0 * * * *",
                        "timezone": "UTC",
                        "target_node_keys": ["sync"],
                    },
                    enabled=True,
                ),
            ],
        )
        orphan = _table(session, world, "Chest level hourly", ORPHAN_ROWS)
        orphan.producer_kind = PIPELINE_FUNCTION_PRODUCER_KIND
        orphan.producer_ref = f"{world.scoring.id}:retired_step"
        session.add(orphan)
        transform, summary = _transform(session, world)
        summarize = _pipeline(
            session,
            world,
            "Summarize suppliers",
            [
                ManagedPipelineNodeSpec(
                    node_key="summarize",
                    node_type="transform_run",
                    config={"transform_id": str(transform.id), "published_only": True},
                )
            ],
        )
        model, version = _model(session, world)
        profile = _compute(session, world, model)
        predict = _pipeline(
            session,
            world,
            "Predict weights",
            [
                ManagedPipelineNodeSpec(
                    node_key="predict",
                    node_type="model_predict",
                    config={
                        "model_version_id": str(version.id),
                        "input_datatable_id": str(world.shipments.id),
                        "max_runtime_seconds": 1200,
                        "requested_instances": 1,
                    },
                )
            ],
        )
        superseded = world.suppliers_mapping
        with acting_as(org.user, org.tenant_id):
            create_manual_tabular_mapping(
                session,
                datatable=world.suppliers,
                project_id=org.project.id,
                tenant_id=org.tenant_id,
                actor_id=org.user.id,
                mapping_config={**superseded.mapping_config, "name_column": "supplier_name"},
                title="Suppliers v2",
                proposed_by="test",
            )
        create_app_workspace(
            session,
            project_id=org.project.id,
            tenant_id=org.tenant_id,
            actor_id=org.user.id,
            name="Market board",
            description="Prices with a placeholder id.",
            source_files={
                **DEFAULT_SOURCE_FILES,
                "src/placeholder.ts": f"export const NONE = '{NIL_UUID}';\n",
            },
        )
        session.flush()
    return FrozenWorld(
        base=world,
        connector=connector,
        prices=prices,
        ops_review=ops_review,
        raw_sync_file=raw_sync_file,
        orphan=orphan,
        transform=transform,
        summary=summary,
        model=model,
        version=version,
        profile=profile,
        sync_only=sync_only,
        sync_and_score=sync_and_score,
        summarize=summarize,
        predict=predict,
        superseded_suppliers_mapping=superseded,
    )
