from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.pipelines import (
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.managed_pipelines.freshness import (
    FreshnessStatus,
    evaluate_pipeline_freshness,
)
from backend.tests.unit.agent.freshness_evaluator_helpers import (
    connector_pipeline,
    make_connector,
    make_datatable,
    seed_active_mapping,
    seed_pipeline_run_with_datatable_output,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def test_ontology_rollup_is_none_when_no_mapping_bound(
    db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=2))
    datatable = make_datatable(db_session, project)
    definition = connector_pipeline(db_session, project, admin_user, connector)
    seed_pipeline_run_with_datatable_output(
        db_session,
        project=project,
        definition=definition,
        datatable=datatable,
        completed_at=now - timedelta(minutes=5),
    )

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.ontology_rollup is None
    assert snapshot.ontology_mapping_count == 0


def test_ontology_rollup_is_unknown_when_mapping_bound_but_never_run(
    db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=2))
    datatable = make_datatable(db_session, project)
    definition = connector_pipeline(db_session, project, admin_user, connector)
    seed_pipeline_run_with_datatable_output(
        db_session,
        project=project,
        definition=definition,
        datatable=datatable,
        completed_at=now - timedelta(minutes=5),
    )
    seed_active_mapping(db_session, project, datatable)

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.ontology_rollup is FreshnessStatus.UNKNOWN
    assert snapshot.ontology_mapping_count == 1


def test_ontology_rollup_is_fresh_when_recent_completed_run(
    db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=2))
    datatable = make_datatable(db_session, project)
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 60, "fail_after_minutes": 240},
    )
    seed_pipeline_run_with_datatable_output(
        db_session,
        project=project,
        definition=definition,
        datatable=datatable,
        completed_at=now - timedelta(minutes=5),
    )
    mapping = seed_active_mapping(db_session, project, datatable)
    db_session.add(
        TabularOntologyMaterializationRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            mapping_id=mapping.id,
            datatable_id=datatable.id,
            status="completed",
            schema_fingerprint="fp",
            row_count=10,
            entity_count=10,
            relationship_count=0,
            failed_row_count=0,
            started_at=now - timedelta(minutes=10),
            completed_at=now - timedelta(minutes=5),
        )
    )
    db_session.commit()

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.ontology_rollup is FreshnessStatus.FRESH
    assert snapshot.ontology_mapping_count == 1


def test_ontology_rollup_picks_worst_status_across_mappings(
    db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=2))
    fresh_table = make_datatable(db_session, project)
    stale_table = make_datatable(db_session, project)
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 30, "fail_after_minutes": 240},
    )
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=definition.active_version,
        run_key=f"two:{uuid.uuid4().hex[:8]}",
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        ManagedPipelineRunNode(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            run_id=run.id,
            definition_id=definition.id,
            project_id=project.id,
            node_key="sync_two",
            node_type="connector_sync",
            status=ManagedPipelineRunStatus.SUCCEEDED.value,
            completed_at=now - timedelta(minutes=5),
            output_assets=[
                {"asset_kind": "datatable", "asset_id": str(fresh_table.id), "role": "out"},
                {"asset_kind": "datatable", "asset_id": str(stale_table.id), "role": "out"},
            ],
        )
    )
    fresh_mapping = seed_active_mapping(db_session, project, fresh_table)
    stale_mapping = seed_active_mapping(db_session, project, stale_table)
    db_session.add(
        TabularOntologyMaterializationRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            mapping_id=fresh_mapping.id,
            datatable_id=fresh_table.id,
            status="completed",
            schema_fingerprint="fp",
            row_count=1,
            entity_count=1,
            relationship_count=0,
            failed_row_count=0,
            started_at=now - timedelta(minutes=10),
            completed_at=now - timedelta(minutes=5),
        )
    )
    db_session.add(
        TabularOntologyMaterializationRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            mapping_id=stale_mapping.id,
            datatable_id=stale_table.id,
            status="completed",
            schema_fingerprint="fp",
            row_count=1,
            entity_count=1,
            relationship_count=0,
            failed_row_count=0,
            started_at=now - timedelta(hours=2),
            completed_at=now - timedelta(hours=1, minutes=30),
        )
    )
    db_session.commit()

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.ontology_mapping_count == 2
    assert snapshot.ontology_rollup is FreshnessStatus.STALE
