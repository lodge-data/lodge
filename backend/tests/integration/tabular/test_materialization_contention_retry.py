"""A contended final outbox write rolls back before a fenced checkpoint retry."""

from contextlib import contextmanager, nullcontext

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.events.domain_events import DomainEvent
from backend.models.tables.tabular_ontology import (
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.tests.integration.network.test_stage27_tabular_graph_chain import _Lease
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_ontology,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def committed_project(engine, owner_engine):
    import uuid

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.access.users import User
    from backend.models.projects.projects import Project

    with Session(engine) as session:
        user = User(email=f"contention-{uuid.uuid4()}@test.local", display_name="Contention test")
        session.add(user)
        session.flush()
        project = Project(name="Completion transaction test", owner_id=user.id)
        session.add(project)
        session.commit()
        session.refresh(project)
        user_id, project_id = user.id, project.id
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(user_id))),
        ):
            try:
                yield session, project
            finally:
                session.rollback()
                with owner_engine.begin() as cleanup:
                    cleanup.execute(
                        text("DELETE FROM asset_edges WHERE created_by=:id"), {"id": user_id}
                    )
                    cleanup.execute(
                        text("DELETE FROM domain_events WHERE project_id=:id"), {"id": project_id}
                    )
                    cleanup.execute(text("DELETE FROM projects WHERE id=:id"), {"id": project_id})
                    cleanup.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct", "sanitized-cause"])
def test_final_output_event_contention_retries_after_rollback(
    engine, owner_engine, committed_project, monkeypatch, native_scratch_for_small_tests, wrapped
):
    import backend.core.runtime.sessions as runtime_sessions
    import backend.workers.runtime as runtime
    from backend.modules.ontology.projection import async_runs
    from backend.modules.ontology.tabular_mapping.materialization import completion
    from backend.workers import tabular_materialization as worker

    db, project = committed_project
    _seed_ontology(db, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"])
    table = _datatable(
        db,
        project,
        name="Final event contention",
        columns=_columns("account_id", "name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db, table, entity_type="account", identity_columns=["account_id"], name_column="name"
    )
    _patch_rows(monkeypatch, {table.id: [{"account_id": "one", "name": "Complete source value"}]})
    run = enqueue_materialization_run(
        db, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=project.owner_id
    )
    run_id = run.id
    db.commit()

    closed_work = []

    @contextmanager
    def sessions():
        with Session(engine) as session:
            try:
                yield session
            finally:
                closed_work.append(session.get_transaction() is not None)

    monkeypatch.setattr(runtime, "get_session", sessions)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime_sessions, "progress_session", sessions)
    monkeypatch.setattr(async_runs, "materialization_lease", lambda **kwargs: nullcontext(_Lease()))
    monkeypatch.setattr(
        "backend.core.ops.drain_lease.hold_drain_lease", lambda *a, **k: nullcontext()
    )
    record = completion._record_materialization_outputs
    errors = []
    first = True
    with owner_engine.connect() as holder:

        def contended_record(session, **kwargs):
            nonlocal first
            if first:
                first = False
                # Another transaction holds the event table when the final event is written.
                holder.execute(text("LOCK TABLE domain_events IN SHARE MODE"))
                session.execute(text("SET LOCAL lock_timeout='25ms'"))
            try:
                return record(session, **kwargs)
            except DBAPIError as exc:
                errors.append(exc)
                assert exc.orig.pgcode == "55P03"
                if wrapped:
                    raise RuntimeError("Completion event could not be recorded") from None
                raise

        monkeypatch.setattr(completion, "_record_materialization_outputs", contended_record)
        worker.run_tabular_materialization_actor.fn(str(run_id))
        holder.rollback()

    db.expire_all()
    pending = db.get(TabularOntologyMaterializationRun, run_id)
    assert len(errors) == 1
    assert pending.status == "queued"
    assert pending.attempt_count == 1 and pending.lease_token is None and pending.error is None
    audit = pending.execution_options["lock_contention_retry"]
    assert audit["phase_progress"]["stage"] == "completion.record_outputs"
    assert audit["stage_timings"] and audit["error"]
    assert pending.phase_progress == {}
    deadline, source = pending.deadline_at, pending.source_transaction_id
    cursor = db.execute(
        select(TabularMaterializationRunCursor).where(
            TabularMaterializationRunCursor.run_id == run_id
        )
    ).scalar_one()
    assert cursor.rows_committed == 1
    event_filter = (
        DomainEvent.verb == "ontology.tabular.materialized",
        DomainEvent.asset_id == table.id,
    )
    assert db.scalar(select(func.count()).select_from(DomainEvent).where(*event_filter)) == 0
    db.commit()

    worker.run_tabular_materialization_actor.fn(str(run_id))
    db.expire_all()
    completed = db.get(TabularOntologyMaterializationRun, run_id)
    assert completed.status == "completed"
    assert completed.attempt_count == 2 and completed.row_count == completed.entity_count == 1
    assert completed.deadline_at == deadline and completed.source_transaction_id == source
    assert completed.execution_options["lock_contention_retry"] == audit
    assert db.scalar(select(func.count()).select_from(DomainEvent).where(*event_filter)) == 1
    assert closed_work
