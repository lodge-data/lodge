"""Appended null batches must not prevent a table being mapped or compacted."""

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.transactions import compact_datatable
from backend.models.projects.projects import Project
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def native_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")


def test_appended_null_chunk_can_be_mapped_and_compacted(
    db_session: Session, project: Project, admin_client: TestClient
) -> None:
    table = ingest(
        db_session,
        project,
        pd.DataFrame({"case_id": ["A"], "reason": ["burr"], "closure_notes": [float("nan")]}),
        "quality_cases_append",
    )
    from backend.modules.ontology.tabular_mapping.profile import profile_datatable_for_ontology

    initial_profile = profile_datatable_for_ontology(
        db_session, datatable=table, tenant_id=project.tenant_id, discover_relationships=False
    )
    initial_profile_id = initial_profile.id
    db_session.commit()
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.tables.ingestion.core import append_table_from_dataframe

    with principal_scope(AccessPrincipal("user", str(project.owner_id))):
        append_table_from_dataframe(
            db_session,
            datatable_id=table.id,
            project_id=project.id,
            df=pd.DataFrame(
                {
                    "case_id": ["B", "C"],
                    "reason": pd.array([None, None], dtype="float64"),
                    "closure_notes": ["fixed", "checked"],
                }
            ),
            content_hash="blank-reason",
        )
        append_table_from_dataframe(
            db_session,
            datatable_id=table.id,
            project_id=project.id,
            df=pd.DataFrame({"case_id": ["D"], "reason": ["crack"], "closure_notes": ["done"]}),
            content_hash="text-reason",
        )

    assert read_datatable_arrow(db_session, table).column("reason").to_pylist() == [
        "burr",
        None,
        None,
        "crack",
    ]
    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        json={
            "datatable_id": str(table.id),
            "mapping_config": {
                "entity_type": "quality_case",
                "stratum": "operational",
                "name_column": "case_id",
                "identity_columns": ["case_id"],
                "property_mappings": [
                    {"type": "string", "column": "case_id", "property": "case_id"},
                    {"type": "string", "column": "closure_notes", "property": "closure_notes"},
                ],
            },
        },
    )
    assert response.status_code == 201, response.text
    import uuid

    from backend.models.tables.tabular_ontology import (
        TabularOntologyMapping,
        TabularOntologyProfile,
    )
    from backend.modules.ontology.tabular_mapping.service import (
        materialize_tabular_ontology_mapping,
    )

    profile = db_session.exec(
        select(TabularOntologyProfile)
        .where(TabularOntologyProfile.datatable_id == table.id)
        .order_by(TabularOntologyProfile.captured_at.desc())
    ).first()
    assert profile.id != initial_profile_id
    notes = next(c for c in profile.column_profiles if c["name"] == "closure_notes")
    assert notes["property_type"] == "string"
    assert next(c for c in table.columns if c["name"] == "closure_notes")["type"] == "TEXT"
    from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot

    history = db_session.exec(
        select(DataTableSchemaSnapshot).where(DataTableSchemaSnapshot.datatable_id == table.id)
    ).all()
    assert any(
        any(c.get("name") == "closure_notes" and c.get("type") == "TEXT" for c in h.schema_snapshot)
        for h in history
    )
    mapping = db_session.get(TabularOntologyMapping, uuid.UUID(response.json()["id"]))
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed", run.failures
    assert run.entity_count == 4
    result = compact_datatable(db_session, datatable_id=table.id)
    assert result.skipped_reason is None
    assert read_datatable_arrow(db_session, table).column("reason").to_pylist() == [
        "burr",
        None,
        None,
        "crack",
    ]
    from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream

    with open_datatable_arrow_stream(db_session, table) as stream:
        assert [
            row["closure_notes"] for batch in stream.iter_batches() for row in batch.to_pylist()
        ] == [None, "fixed", "checked", "done"]


def test_conflicting_non_null_values_are_not_silently_coerced(
    db_session: Session, project: Project, admin_client: TestClient
) -> None:
    import pyarrow as pa

    from backend.tests.api.apps.test_duckdb_query_layer_active_files import _append

    table = ingest(db_session, project, pd.DataFrame({"reason": ["burr"]}), "incompatible")
    _append(db_session, table, pd.DataFrame({"reason": [1.5]}), "number-reason")
    with pytest.raises(pa.ArrowTypeError, match="reason"):
        read_datatable_arrow(db_session, table)
    with pytest.raises(pa.ArrowTypeError, match="reason"):
        compact_datatable(db_session, datatable_id=table.id)
    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        json={
            "datatable_id": str(table.id),
            "mapping_config": {"entity_type": "quality_case", "name_column": "reason"},
        },
    )
    assert response.status_code == 422, response.text
    assert "incompatible column types" in response.json()["detail"]
    assert "reason" in response.json()["detail"]


def test_upload_append_rejects_real_type_conflicts_without_writing(
    db_session: Session, project: Project
) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.tables.ingestion.core import append_table_from_dataframe

    table = ingest(db_session, project, pd.DataFrame({"priority": [1.5]}), "numeric_priority")
    with (
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
        pytest.raises(ValueError, match="incompatible non-null column types"),
    ):
        append_table_from_dataframe(
            db_session,
            datatable_id=table.id,
            project_id=project.id,
            df=pd.DataFrame({"priority": ["high"]}),
            content_hash="conflicting-priority",
        )
    db_session.rollback()
    db_session.refresh(table)
    assert table.row_count == 1
    assert read_datatable_arrow(db_session, table).column("priority").to_pylist() == [1.5]


def test_append_cannot_impersonate_schema_actor(db_session: Session, project: Project) -> None:
    import uuid

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.tables.ingestion.core import append_table_from_dataframe

    table = ingest(db_session, project, pd.DataFrame({"notes": [float("nan")]}), "actor_scope")
    with (
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
        pytest.raises(RuntimeError, match="explicit system worker scope"),
    ):
        append_table_from_dataframe(
            db_session,
            datatable_id=table.id,
            project_id=project.id,
            df=pd.DataFrame({"notes": ["text"]}),
            content_hash="impersonated-append",
            schema_actor_id=uuid.uuid4(),
        )


def test_compaction_repairs_legacy_inferred_metadata(db_session: Session, project: Project) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.tables.transactions import commit_append

    table = ingest(db_session, project, pd.DataFrame({"notes": [float("nan")]}), "legacy_schema")
    commit_append(
        db_session, datatable_id=table.id, df=pd.DataFrame({"notes": ["text"]}),
        schema_snapshot=table.columns, idempotency_key="legacy-append", enqueue_compaction=False,
    )
    db_session.commit()
    with principal_scope(AccessPrincipal("user", str(project.owner_id))):
        compact_datatable(db_session, datatable_id=table.id)
    db_session.refresh(table)
    assert next(c for c in table.columns if c["name"] == "notes")["type"] == "TEXT"
    assert read_datatable_arrow(db_session, table).column("notes").to_pylist() == [None, "text"]


@pytest.mark.parametrize("active", [True, False])
def test_upload_worker_reconciles_as_its_recorded_actor(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, active: bool
) -> None:
    import os
    from contextlib import contextmanager

    from sqlalchemy import text

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.tables.ingestion.core import compute_content_hash
    from backend.models.access.users import User
    from backend.models.connectors.ingestion_jobs import IngestionJob
    from backend.workers import access_context
    from backend.workers.documents.upload_processing import run_datatable_upload

    table = ingest(
        db_session, project, pd.DataFrame({"id": ["A"], "notes": [float("nan")]}), "upload_actor"
    )
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=project.owner_id,
        job_type="datatable_upload",
    )
    db_session.add(job)
    actor = db_session.get(User, project.owner_id)
    assert actor is not None
    actor.is_active = active
    db_session.add(actor)
    db_session.commit()
    job_id, table_id = str(job.id), str(table.id)
    data = b"id,notes\nB,checked\n"
    updates = []

    @contextmanager
    def same_session():
        yield db_session

    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    token = access_context._mode.set("system")
    # The production system worker uses the privileged connection pool. Keep
    # the fixture's transaction while using its owner role for this invocation.
    db_session.execute(text("SET ROLE NONE"))
    try:
        with principal_scope(None):
            run_datatable_upload(
                job_id,
                "staging",
                "",
                "case.csv",
                compute_content_hash(data),
                table_id,
                refresh_settings=lambda: None,
                get_session=same_session,
                load_staging=lambda _key: data,
                update_job=lambda _job_id, **fields: updates.append(fields),
            )
    finally:
        access_context._mode.reset(token)
        from backend.tests.support.database_fixtures import RUNTIME_ROLE

        db_session.execute(text(f'SET ROLE "{RUNTIME_ROLE}"'))
    if not active:
        assert updates[-1]["status"] == "failed", updates[-1]
        assert "no longer active" in updates[-1]["error_message"]
        return
    assert updates[-1]["status"] == "complete", updates[-1]
    db_session.refresh(table)
    assert next(c for c in table.columns if c["name"] == "notes")["type"] == "TEXT"
