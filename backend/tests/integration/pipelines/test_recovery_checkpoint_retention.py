"""Recovery references retain exact scratch generations until superseded."""

import uuid
from datetime import timedelta

import pytest
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationPreparedRow,
    TabularMaterializationRunKey,
)
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
    delete_terminal_scratch_batch,
)
from backend.tests.support.acting_person import acting_as
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.unit.tabular.test_tabular_materialization_scratch_reclamation import _run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("status", ["queued", "running", "stalled", "failed", "cancelled"])
def test_recovery_retains_prepared_and_row_evidence_until_success(db_session, project, status):
    checkpoint = _run(db_session, project, status="failed")
    checkpoint.completed_at = utcnow() - timedelta(days=2)
    scratch, prepared, obsolete = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cursor = TabularMaterializationRunCursor(
        run_id=checkpoint.id,
        scratch_generation=scratch,
        stream_fingerprint="a" * 64,
        head_row_keys_checksum="b" * 64,
    )
    preparation = TabularMaterializationPreparationCursor(
        run_id=checkpoint.id,
        generation=prepared,
        aggregation="time_series",
        preparation_complete=True,
        prepared_row_count=1,
        stream_fingerprint="c" * 64,
        head_row_keys_checksum="d" * 64,
    )
    recovery = TabularOntologyMaterializationRun(
        tenant_id=checkpoint.tenant_id,
        project_id=checkpoint.project_id,
        project_branch_id=checkpoint.project_branch_id,
        datatable_id=checkpoint.datatable_id,
        mapping_id=checkpoint.mapping_id,
        schema_fingerprint=checkpoint.schema_fingerprint,
        status=status,
        execution_options={
            "bounded_recovery": {
                "checkpoint_run_id": str(checkpoint.id),
                "scratch_generation": str(scratch),
                "prepared_generation": str(prepared),
            }
        },
    )
    db_session.add_all([checkpoint, cursor, preparation, recovery])
    db_session.flush()
    db_session.add_all(
        [
            TabularMaterializationRunKey(
                run_id=checkpoint.id, generation=g, kind="entity_key", key="a", is_new=False
            )
            for g in (scratch, obsolete)
        ]
    )
    db_session.add(
        TabularMaterializationPreparedRow(
            run_id=checkpoint.id,
            generation=prepared,
            ordinal=0,
            source_position=None,
            payload={"id": "a"},
        )
    )
    db_session.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=100) == 1
    db_session.commit()
    db_session.refresh(cursor)
    db_session.refresh(preparation)
    assert cursor.stream_fingerprint == "a" * 64
    assert preparation.preparation_complete
    assert (
        len(
            db_session.exec(
                select(TabularMaterializationRunKey).where(
                    TabularMaterializationRunKey.run_id == checkpoint.id
                )
            ).all()
        )
        == 1
    )
    recovery.status = "completed"
    db_session.add(recovery)
    db_session.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=100) == 2
    db_session.commit()
    db_session.refresh(cursor)
    db_session.refresh(preparation)
    assert cursor.stream_fingerprint == ""
    assert not preparation.preparation_complete


@pytest.mark.parametrize(
    "case", ["other_mapping", "other_generation", "malformed_id", "superseded"]
)
def test_recovery_pin_does_not_retain_unrelated_or_superseded_scratch(db_session, project, case):
    checkpoint = _run(db_session, project, status="failed")
    checkpoint.completed_at = utcnow() - timedelta(days=2)
    generation = uuid.uuid4()
    db_session.add(checkpoint)
    recovery = _run(db_session, project, status="failed")
    if case != "other_mapping":
        recovery.mapping_id = checkpoint.mapping_id
        recovery.datatable_id = checkpoint.datatable_id
    recovery.execution_options = {
        "bounded_recovery": {
            "checkpoint_run_id": "not-a-uuid" if case == "malformed_id" else str(checkpoint.id),
            "scratch_generation": str(uuid.uuid4() if case == "other_generation" else generation),
        }
    }
    db_session.add(recovery)
    db_session.add(
        TabularMaterializationRunKey(
            run_id=checkpoint.id,
            generation=generation,
            kind="entity_key",
            key="a",
            is_new=False,
        )
    )
    if case == "superseded":
        completed = TabularOntologyMaterializationRun(
            tenant_id=checkpoint.tenant_id,
            project_id=checkpoint.project_id,
            datatable_id=checkpoint.datatable_id,
            mapping_id=checkpoint.mapping_id,
            schema_fingerprint=checkpoint.schema_fingerprint,
            status="completed",
            created_at=utcnow() + timedelta(seconds=1),
        )
        db_session.add(completed)
    db_session.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=100) == 1


def test_reaper_skips_checkpoint_locked_by_admission(engine):
    from sqlalchemy import text
    from sqlmodel import Session

    from backend.models.access.users import User
    from backend.models.projects.projects import Project

    owner_id, project_id = uuid.uuid4(), uuid.uuid4()
    with acting_as(owner_id, DEFAULT_TEST_TENANT_ID), Session(engine) as setup:
        setup.add(
            User(
                id=owner_id,
                email=f"retention-{owner_id}@test.local",
                display_name="Retention",
                tenant_id=DEFAULT_TEST_TENANT_ID,
            )
        )
        setup.add(
            Project(
                id=project_id, name="Retention", owner_id=owner_id, tenant_id=DEFAULT_TEST_TENANT_ID
            )
        )
        setup.commit()
        checkpoint = _run(setup, setup.get(Project, project_id), status="failed")
        checkpoint.completed_at = utcnow() - timedelta(days=2)
        generation = uuid.uuid4()
        setup.add(checkpoint)
        setup.add(
            TabularMaterializationRunKey(
                run_id=checkpoint.id,
                generation=generation,
                kind="entity_key",
                key="a",
                is_new=False,
            )
        )
        setup.commit()
        run_id, mapping_id, table_id = checkpoint.id, checkpoint.mapping_id, checkpoint.datatable_id
        schema = checkpoint.schema_fingerprint
    try:
        with (
            acting_as(owner_id, DEFAULT_TEST_TENANT_ID),
            Session(engine) as admission,
            Session(engine) as reaper,
        ):
            retained = admission.get(TabularOntologyMaterializationRun, run_id)
            admission.refresh(retained, with_for_update=True)
            reaper.execute(text("SET LOCAL statement_timeout='2s'"))
            assert delete_terminal_scratch_batch(reaper, batch_size=100) == 0
            reaper.commit()
            recovery = TabularOntologyMaterializationRun(
                tenant_id=DEFAULT_TEST_TENANT_ID,
                project_id=project_id,
                datatable_id=table_id,
                mapping_id=mapping_id,
                schema_fingerprint=schema,
                status="queued",
                execution_options={
                    "bounded_recovery": {
                        "checkpoint_run_id": str(run_id),
                        "scratch_generation": str(generation),
                    }
                },
            )
            admission.add(recovery)
            admission.commit()
            assert delete_terminal_scratch_batch(reaper, batch_size=100) == 0
            assert (
                reaper.execute(
                    text("SELECT count(*) FROM tabular_materialization_run_keys WHERE run_id=:run"),
                    {"run": run_id},
                ).scalar_one()
                == 1
            )
            reaper.commit()
    finally:
        with Session(engine) as cleanup:
            for table, key, value in [
                ("tabular_ontology_materialization_runs", "mapping_id", mapping_id),
                ("tabular_ontology_mappings", "id", mapping_id),
                ("data_tables", "id", table_id),
                ("projects", "id", project_id),
                ("users", "id", owner_id),
            ]:
                cleanup.execute(text(f"DELETE FROM {table} WHERE {key}=:id"), {"id": value})
            cleanup.commit()


def test_actual_recovery_admission_fences_checkpoint_reclamation(engine, monkeypatch):
    from sqlalchemy import text
    from sqlmodel import Session

    from backend.models.access.users import User
    from backend.models.projects.projects import Project
    from backend.modules.ontology.tabular_mapping.bounded_recovery_plan import (
        enqueue_bounded_recovery,
    )
    from backend.tests.integration.pipelines.test_bounded_recovery_admission import seed

    owner_id, project_id = uuid.uuid4(), uuid.uuid4()
    try:
        with (
            acting_as(owner_id, DEFAULT_TEST_TENANT_ID),
            Session(engine) as admission,
            Session(engine) as reaper,
        ):
            admission.add(
                User(
                    id=owner_id,
                    email=f"pin-{owner_id}@test.local",
                    display_name="Pin",
                    tenant_id=DEFAULT_TEST_TENANT_ID,
                )
            )
            admission.add(
                Project(
                    id=project_id, name="Pin", owner_id=owner_id, tenant_id=DEFAULT_TEST_TENANT_ID
                )
            )
            admission.commit()
            args, checkpoint, _ = seed(admission, admission.get(Project, project_id), monkeypatch)
            checkpoint.completed_at = utcnow() - timedelta(days=2)
            cursor = admission.get(TabularMaterializationRunCursor, checkpoint.id)
            admission.add(checkpoint)
            admission.add(
                TabularMaterializationRunKey(
                    run_id=checkpoint.id,
                    generation=cursor.scratch_generation,
                    kind="entity_key",
                    key="retained",
                    is_new=False,
                )
            )
            admission.commit()
            recovery = enqueue_bounded_recovery(admission, **args)
            assert recovery.status == "queued"
            reaper.execute(text("SET LOCAL statement_timeout='2s'"))
            delete_terminal_scratch_batch(reaper, batch_size=100)
            assert (
                reaper.execute(
                    text("SELECT count(*) FROM tabular_materialization_run_keys WHERE run_id=:run"),
                    {"run": checkpoint.id},
                ).scalar_one()
                == 1
            )
            reaper.commit()
            admission.commit()
            delete_terminal_scratch_batch(reaper, batch_size=100)
            assert (
                reaper.execute(
                    text("SELECT count(*) FROM tabular_materialization_run_keys WHERE run_id=:run"),
                    {"run": checkpoint.id},
                ).scalar_one()
                == 1
            )
            reaper.commit()
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(text("DELETE FROM projects WHERE id=:id"), {"id": project_id})
            cleanup.execute(text("DELETE FROM users WHERE id=:id"), {"id": owner_id})
            cleanup.commit()
