"""The Runs UI must never show projection runs spinning for dead attempts."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlmodel import Session

from backend.core.ops.tasks.system.projection_run_reconciliation import (
    run_scheduled_projection_run_reconciliation,
)
from backend.models.base import utcnow
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint


def _projection_run(
    session: Session,
    project: Project,
    *,
    age: timedelta,
    materialization_run_id: uuid.UUID | None,
    status: str = "running",
) -> OntologyProjectionRun:
    metadata = {}
    if materialization_run_id is not None:
        metadata["tabular_materialization_run_id"] = str(materialization_run_id)
    row = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        status=status,
        started_at=utcnow() - age,
        source_asset_kind="datatable",
        source_asset_id=uuid.uuid4(),
        projector_id="tabular-entities:test",
        write_scope="test",
        metadata_json=metadata,
        stage_statuses={"entity_projection": {"status": "running"}},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _materialization_run(
    session: Session, project: Project, *, status: str
) -> TabularOntologyMaterializationRun:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"recon_{uuid.uuid4().hex[:8]}",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "k", "type": "TEXT"}],
        row_count=0,
    )
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="recon fixture",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={"entity_type": "thing", "identity_columns": ["k"]},
    )
    session.add(table)
    session.add(mapping)
    row = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        status=status,
        stage=status,
        schema_fingerprint=mapping.schema_fingerprint,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def test_reconciliation_closes_only_dead_tabular_projection_runs(
    db_session: Session,
    project: Project,
) -> None:
    failed_run = _materialization_run(db_session, project, status="failed")
    open_run = _materialization_run(db_session, project, status="running")

    dead = _projection_run(
        db_session, project, age=timedelta(hours=3), materialization_run_id=failed_run.id
    )
    vanished = _projection_run(
        db_session, project, age=timedelta(hours=3), materialization_run_id=uuid.uuid4()
    )
    shielded = _projection_run(
        db_session, project, age=timedelta(hours=3), materialization_run_id=open_run.id
    )
    fresh = _projection_run(
        db_session, project, age=timedelta(minutes=5), materialization_run_id=failed_run.id
    )
    foreign_projector = _projection_run(
        db_session, project, age=timedelta(hours=3), materialization_run_id=None
    )

    closed = run_scheduled_projection_run_reconciliation(db_session)
    db_session.commit()
    db_session.expire_all()

    assert closed == 2
    closed_dead = db_session.get(OntologyProjectionRun, dead.id)
    assert closed_dead.status == "failed"
    # The stage chips flip with the run: a failed run must not keep showing a
    # 'running' stage.
    assert closed_dead.stage_statuses["entity_projection"]["status"] == "failed"
    # Closing stamps the counts, so the runs list never shows the run as
    # unrecorded.
    assert closed_dead.entity_count == 0
    assert closed_dead.relationship_contribution_count == 0
    assert db_session.get(OntologyProjectionRun, vanished.id).status == "failed"
    # An open materialization run shields its projection run; young rows and
    # other projectors' runs are never swept.
    assert db_session.get(OntologyProjectionRun, shielded.id).status == "running"
    assert db_session.get(OntologyProjectionRun, fresh.id).status == "running"
    assert db_session.get(OntologyProjectionRun, foreign_projector.id).status == "running"
