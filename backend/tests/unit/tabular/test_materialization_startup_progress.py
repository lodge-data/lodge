"""Startup lifecycle writes must commit before independent progress updates."""

import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import Engine, event, text
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.core.runtime import lock_run_for_commit
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.projection.materialization_progress import MaterializationProgress
from backend.modules.ontology.projection.materialization_run_kind import MATERIALIZATION_RUN_KIND
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.tests.support.acting_person import acting_as
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.row_stream_helpers import fake_open_row_stream
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    _ROWS,
    _install_native_sql_helpers,  # noqa: F401
    _mapping_fixture,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


class PreparationStarted(Exception):
    """End the startup probe before output persistence."""


@pytest.mark.parametrize("full_run,large_profiles", [(False, False), (True, False), (True, True)])
def test_reading_progress_uses_existing_checkpoint_after_baseline_autoflush(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, caplog, full_run, large_profiles, request
) -> None:
    owner_id = uuid.uuid4()
    with (
        Session(engine, expire_on_commit=False) as work,
        acting_as(owner_id, DEFAULT_TEST_TENANT_ID),
    ):
        owner = User(
            id=owner_id,
            email=f"startup-{uuid.uuid4()}@test.local",
            display_name="Startup",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
        work.add(owner)
        work.flush()
        project = Project(
            name="Startup progress", owner_id=owner.id, tenant_id=DEFAULT_TEST_TENANT_ID
        )
        work.add(project)
        work.commit()
        project_id = project.id

        def cleanup():
            with Session(engine) as cleanup_session, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
                # Polymorphic lineage endpoints have no project cascade.
                cleanup_session.execute(
                    text("""
                        DELETE FROM asset_edges
                        WHERE upstream_kind = 'datatable'
                          AND upstream_id IN (SELECT id FROM data_tables WHERE project_id = :id)
                    """),
                    {"id": project_id},
                )
                cleanup_session.execute(
                    text("DELETE FROM projects WHERE id = :id"), {"id": project_id}
                )
                cleanup_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner_id})
                cleanup_session.commit()

        request.addfinalizer(cleanup)
        table, mapping = _mapping_fixture(work, project, suffix=f"-{uuid.uuid4().hex[:8]}")
        transaction = DataTableTransaction(
            datatable_id=table.id,
            tenant_id=project.tenant_id,
            transaction_type="snapshot",
            parquet_object_key="synthetic-startup.parquet",
            row_count=len(_ROWS),
            effective_row_count=len(_ROWS),
            committed_at=datetime.now(timezone.utc),
            schema_snapshot=table.columns,
            idempotency_key=str(uuid.uuid4()),
        )
        work.add(transaction)
        work.commit()
        table.live_transaction_id = transaction.id
        work.add(table)
        token = uuid.uuid4()
        run = TabularOntologyMaterializationRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=owner_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=transaction.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="running",
            lease_token=token,
            lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        work.add(run)
        work.commit()
        checkpoints = []
        flushed_plan_before_checkpoint = []

        @event.listens_for(work, "after_flush")
        def record_plan_flush(session, context):
            if not reading_results and "input_delta" in (run.execution_options or {}):
                flushed_plan_before_checkpoint.append(len(checkpoints))

        @contextmanager
        def progress_session():
            with Session(engine) as side:
                side.execute(text("SET LOCAL statement_timeout='150ms'"))
                yield side

        progress = MaterializationProgress(progress_session, run_id=run.id, lease_token=token)
        reading_results = []

        def report(stage, done=None, total=None):
            if stage == "preparing_rows" and not full_run:
                raise PreparationStarted()
            before = len(caplog.records)
            progress.report(stage, done, total)
            if stage == "reading_rows" and total is not None:
                with Session(engine) as observed:
                    durable = observed.get(TabularOntologyMaterializationRun, run.id)
                    assert durable is not None
                    reading_results.append((durable.stage, len(checkpoints)))
                assert not any(
                    "progress write failed" in record.getMessage()
                    for record in caplog.records[before:]
                )

        def checkpoint():
            lock_run_for_commit(work, MATERIALIZATION_RUN_KIND, run.id, token)
            work.commit()
            checkpoints.append(True)

        monkeypatch.setattr(tabular_mapping, "open_row_stream", fake_open_row_stream(_ROWS))
        if large_profiles:
            from backend.modules.ontology.tabular_mapping.materialization import (
                postprocessing,
                scale_policy,
            )

            original_policy = scale_policy.large_materialization_policy
            monkeypatch.setattr(
                scale_policy,
                "large_materialization_policy",
                lambda *args, **kwargs: {**original_policy(*args, **kwargs), "large_run": True},
            )
            monkeypatch.setattr(postprocessing, "_FINALIZE_ENTITY_CHUNK", 2)
        terminal = MaterializationTerminalState()
        with nullcontext() if full_run else pytest.raises(PreparationStarted):
            tabular_mapping.materialize_tabular_ontology_mapping(
                work,
                mapping=mapping,
                datatable=table,
                tenant_id=project.tenant_id,
                actor_id=owner_id,
                existing_run=run,
                include_inferred_relationships=False,
                progress_callback=report,
                phase_checkpoint=checkpoint,
                deferred_terminal_state=terminal,
            )
        if full_run:
            assert terminal.status == "completed"
            assert run.row_count == len(_ROWS)
            work.flush()
            with Session(engine) as observed:
                durable = observed.get(TabularOntologyMaterializationRun, run.id)
                assert durable is not None and durable.status == "running"
                assert durable.entity_count == 0
            assert not any(
                "progress write failed" in record.getMessage() for record in caplog.records
            )
        # The first checkpoint stores the mapping digest. The second commits the
        # plan before the first progress write from another connection.
        assert flushed_plan_before_checkpoint[0] == 1
        assert reading_results == [("reading_rows", 2)]
        work.refresh(run)
        assert run.execution_options["input_delta"]["selection_mode"] == "full"
