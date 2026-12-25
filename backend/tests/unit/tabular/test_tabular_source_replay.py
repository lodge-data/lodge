"""Tests for connector replay planning for missing tabular source snapshots."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from pytest import MonkeyPatch
from sqlmodel import Session, select

from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineRun,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.sources.health_constants import (
    SOURCE_HEALTH_METADATA_KEY,
)
from backend.modules.ontology.tabular_mapping.sources.replay import (
    dispatch_project_tabular_source_replays,
    plan_project_tabular_source_replays,
)
from backend.tests.support.pipeline_actors import pipeline_actor_scope  # noqa: F401

pytestmark = pytest.mark.usefixtures("pipeline_actor_scope")


def test_plans_replay_through_the_pipeline_step_of_the_latest_completed_sync(
    db_session: Session,
    project: Project,
) -> None:
    connector = _connector(db_session, project)
    first = _unreadable_mapping(db_session, project, connector, source_path="source:a")
    second = _unreadable_mapping(db_session, project, connector, source_path="source:b")
    old_step = _pipeline_step(db_session, project, connector, name="Old")
    new_step = _pipeline_step(db_session, project, connector, name="New")
    _job(
        db_session,
        project,
        connector,
        step=old_step,
        completed_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    latest = _job(
        db_session,
        project,
        connector,
        step=new_step,
        materialized_tables=[first, second],
    )
    db_session.commit()

    plan = plan_project_tabular_source_replays(db_session, project=project)

    assert plan["problem_mappings"] == 2
    assert plan["replayable_connectors"] == 1
    group = plan["groups"][0]
    assert group["connector_id"] == str(connector.id)
    assert group["target_count"] == 2
    assert group["source_paths"] == ["source:a", "source:b"]
    assert group["latest_job_id"] == str(latest.id)
    assert group["pipeline_definition_id"] == str(new_step[0].id)
    assert group["pipeline_node_key"] == "sync_source"
    assert group["pipeline_source"] == "latest_completed_connector_job"


def test_prefers_latest_job_that_materialized_target_row_counts(
    db_session: Session,
    project: Project,
) -> None:
    connector = _connector(db_session, project)
    datatable = _unreadable_mapping(db_session, project, connector, source_path="source:a")
    exact_step = _pipeline_step(db_session, project, connector, name="Exact")
    newer_step = _pipeline_step(db_session, project, connector, name="Newer")
    exact_job = _job(
        db_session,
        project,
        connector,
        step=exact_step,
        completed_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        materialized_tables=[datatable],
    )
    _job(db_session, project, connector, step=newer_step)
    db_session.commit()

    plan = plan_project_tabular_source_replays(db_session, project=project)

    assert plan["groups"][0]["latest_job_id"] == str(exact_job.id)
    assert plan["groups"][0]["pipeline_definition_id"] == str(exact_step[0].id)


def test_plans_replay_for_mapping_deactivated_by_source_health(
    db_session: Session,
    project: Project,
) -> None:
    connector = _connector(db_session, project)
    datatable = _unreadable_mapping(db_session, project, connector, source_path="source:a")
    mapping = db_session.scalars(
        select(TabularOntologyMapping).where(TabularOntologyMapping.datatable_id == datatable.id)
    ).one()
    mapping.status = "superseded"
    mapping.mapping_config = {
        **mapping.mapping_config,
        SOURCE_HEALTH_METADATA_KEY: {
            "status": "unreadable",
            "action": "deactivated_unreadable_source",
            "reason": "missing source snapshot",
        },
    }
    _job(db_session, project, connector, step=_pipeline_step(db_session, project, connector))
    db_session.commit()

    plan = plan_project_tabular_source_replays(db_session, project=project)

    assert plan["problem_mappings"] == 1
    assert plan["replayable_connectors"] == 1
    assert plan["groups"][0]["targets"][0]["mapping_id"] == str(mapping.id)


def test_ignores_deactivated_mapping_when_active_replacement_exists(
    db_session: Session,
    project: Project,
) -> None:
    connector = _connector(db_session, project)
    datatable = _unreadable_mapping(db_session, project, connector, source_path="source:a")
    active_mapping = db_session.scalars(
        select(TabularOntologyMapping).where(TabularOntologyMapping.datatable_id == datatable.id)
    ).one()
    inactive_mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=0,
        status="superseded",
        name="Old Replay source:a",
        schema_fingerprint="old-replay-source-a",
        mapping_config={
            "entity_type": "old_replay_entity",
            SOURCE_HEALTH_METADATA_KEY: {
                "status": "unreadable",
                "action": "deactivated_unreadable_source",
                "reason": "missing source snapshot",
            },
        },
    )
    db_session.add(inactive_mapping)
    _job(db_session, project, connector, step=_pipeline_step(db_session, project, connector))
    db_session.commit()

    plan = plan_project_tabular_source_replays(db_session, project=project)

    assert plan["problem_mappings"] == 1
    assert plan["groups"][0]["targets"][0]["mapping_id"] == str(active_mapping.id)


def test_replay_starts_one_pipeline_run_per_connection_and_never_a_bare_sync(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
) -> None:
    import backend.workers.ingest as ingest

    connector = _connector(db_session, project)
    _unreadable_mapping(db_session, project, connector, source_path="source:a")
    step = _pipeline_step(db_session, project, connector)
    _job(db_session, project, connector, step=step)
    db_session.commit()
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send",
        lambda **_kwargs: pytest.fail("a replay never starts a bare sync"),
    )
    offered: list[uuid.UUID] = []
    monkeypatch.setattr(
        "backend.workers.managed_pipelines.enqueue_managed_pipeline_advance",
        lambda **kwargs: offered.append(kwargs["run_id"]),
    )
    started: list[dict[str, Any]] = []

    def fake_start(session: Session, **kwargs: Any) -> ManagedPipelineRun:
        started.append(kwargs)
        run = ManagedPipelineRun(
            tenant_id=project.tenant_id,
            definition_id=kwargs["definition_id"],
            project_id=project.id,
            run_key=kwargs["run_key"],
            definition_version=1,
            trigger_reason=kwargs["trigger_reason"],
            status="pending",
            actor_id=kwargs["actor_id"],
        )
        session.add(run)
        session.flush()
        return run

    monkeypatch.setattr("backend.modules.managed_pipelines.start_pipeline_run", fake_start)

    result = dispatch_project_tabular_source_replays(db_session, project=project, actor_id=None)

    assert result["dispatched_connectors"] == 1
    assert started == [
        {
            "project": project,
            "definition_id": step[0].id,
            "actor_id": project.owner_id,
            "trigger_reason": "manual",
            "run_key": started[0]["run_key"],
            "input_fingerprints": {
                "replay_connector_config": {"sync_source": {"query": "as produced"}}
            },
            "start_node_keys": ["sync_source"],
            "include_downstream": True,
            "advance_immediately": False,
        }
    ]
    assert started[0]["run_key"].startswith("ontology_tabular_source_replay:")
    dispatched = result["dispatched"][0]
    assert dispatched["pipeline_definition_id"] == str(step[0].id)
    assert offered == [uuid.UUID(dispatched["pipeline_run_id"])]


def test_replay_uses_the_only_pipeline_that_syncs_a_connection_without_pipeline_history(
    db_session: Session,
    project: Project,
) -> None:
    connector = _connector(db_session, project)
    _unreadable_mapping(db_session, project, connector, source_path="source:a")
    _job(db_session, project, connector, step=None)
    definition, _run = _pipeline_step(db_session, project, connector)
    db_session.commit()

    group = plan_project_tabular_source_replays(db_session, project=project)["groups"][0]

    assert group["replayable"] is True
    assert group["pipeline_definition_id"] == str(definition.id)
    assert group["pipeline_source"] == "only_pipeline_using_connection"


def test_blocks_replay_when_no_pipeline_uses_the_connection(
    db_session: Session,
    project: Project,
) -> None:
    connector = _connector(db_session, project)
    _unreadable_mapping(db_session, project, connector, source_path="source:a")
    _job(db_session, project, connector, step=None)
    db_session.commit()

    plan = plan_project_tabular_source_replays(db_session, project=project)

    assert plan["replayable_connectors"] == 0
    assert plan["blocked_connectors"] == 1
    assert plan["groups"][0]["reason"] == "No pipeline uses this connection."


def test_blocks_replay_when_several_pipelines_could_rebuild_it(
    db_session: Session,
    project: Project,
) -> None:
    connector = _connector(db_session, project)
    _unreadable_mapping(db_session, project, connector, source_path="source:a")
    _pipeline_step(db_session, project, connector, name="One")
    _pipeline_step(db_session, project, connector, name="Two")
    db_session.commit()

    group = plan_project_tabular_source_replays(db_session, project=project)["groups"][0]

    assert group["replayable"] is False
    assert group["reason"].startswith("Several pipelines use this connection")


def _pipeline_step(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    *,
    name: str = "Replay",
) -> tuple[ManagedPipelineDefinition, ManagedPipelineRun]:
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"{name} {uuid.uuid4()}",
        created_by=project.owner_id,
        updated_by=project.owner_id,
    )
    db_session.add(definition)
    db_session.flush()
    db_session.add(
        ManagedPipelineNode(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            node_key="sync_source",
            node_type="connector_sync",
            display_name="Sync source",
            config={"connector_id": str(connector.id), "dispatch_mode": "pipeline"},
        )
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"run-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status="succeeded",
        actor_id=project.owner_id,
    )
    db_session.add(run)
    db_session.flush()
    return definition, run


def _connector(
    db_session: Session,
    project: Project,
    *,
    config_json: dict[str, Any] | None = None,
) -> ConnectorConfig:
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="test_source",
        display_name="Replay Source",
        credentials_encrypted="{}",
        config_json={} if config_json is None else config_json,
        status="active",
    )
    db_session.add(connector)
    db_session.flush()
    return connector


def _job(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    *,
    step: tuple[ManagedPipelineDefinition, ManagedPipelineRun] | None,
    completed_at: datetime | None = None,
    materialized_tables: list[DataTable] | None = None,
) -> IngestionJob:
    completed = completed_at or datetime.now(timezone.utc)
    result_details: dict[str, Any] = {"connector_config_overrides": {"query": "as produced"}}
    if materialized_tables:
        result_details["test_source"] = {
            "tables": [
                {
                    "id": str(datatable.id),
                    "rows": datatable.row_count,
                    "display_name": datatable.display_name,
                }
                for datatable in materialized_tables
            ]
        }
    job = IngestionJob(
        tenant_id=project.tenant_id,
        project_id=project.id,
        started_by=project.owner_id,
        status="complete",
        job_type="connector_sync",
        connector_id=connector.id,
        pipeline_run_id=step[1].id if step is not None else None,
        pipeline_node_key="sync_source" if step is not None else None,
        result_details=result_details,
        started_at=completed,
        completed_at=completed,
    )
    db_session.add(job)
    db_session.flush()
    return job


def _unreadable_mapping(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    *,
    source_path: str,
) -> DataTable:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"Replay {source_path}",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=1,
        source_filename=source_path,
        connector_config_id=connector.id,
        source_path=source_path,
        status="active",
    )
    db_session.add(datatable)
    db_session.flush()
    transaction = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=datatable.id,
        transaction_type="snapshot",
        parquet_object_key=f"missing/{uuid.uuid4()}.parquet",
        row_count=1,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=datatable.columns,
        idempotency_key=f"missing-{datatable.id}",
    )
    db_session.add(transaction)
    db_session.flush()
    db_session.add(
        DataTableFile(
            tenant_id=project.tenant_id,
            datatable_id=datatable.id,
            content=CONTENT_DATA,
            parquet_object_key=transaction.parquet_object_key,
            row_count=1,
            begin_transaction_id=transaction.id,
            file_order=0,
        )
    )
    datatable.live_transaction_id = transaction.id
    db_session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=datatable.id,
            version=1,
            status="active",
            name=f"Replay {source_path}",
            schema_fingerprint=f"replay-{source_path}",
            mapping_config={"entity_type": "replay_entity"},
        )
    )
    return datatable
