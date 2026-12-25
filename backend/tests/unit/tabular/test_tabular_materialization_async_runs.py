"""Durability contracts for queued tabular ontology materializations."""

from __future__ import annotations

import os
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest
from dramatiq.middleware import Interrupt
from sqlalchemy import Engine
from sqlmodel import Session, select

import backend.modules.ontology.projection.runner as projection_runner
import backend.workers.runtime as worker_runtime
from backend.core.middleware.principal_context import principal_scope
from backend.core.ops import drain_lease
from backend.core.ops.tasks.system.run_recovery import (
    run_scheduled_run_recovery,
)
from backend.core.runtime import Claimed
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import (
    BLOCKED_DATATABLE_ADMISSION,
    BLOCKED_DEPENDENCY_ADMISSION,
    BLOCKED_PROJECT_ADMISSION,
    PROJECT_ADMISSION_CONCURRENCY,
    MaterializationCancelled,
    _run_matches_current_materialization_request,
    claim_materialization_run,
    enqueue_materialization_run,
    record_progress,
    request_run_cancellation,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.modules.ontology.tabular_mapping.writer_admission import BLOCKED_UPSTREAM_PENDING
from backend.tests.support.database_fixtures import FIXTURE_READER, ensure_fixture_reader
from backend.tests.support.materialization_dispatch import dispatches as dispatches
from backend.workers import access_context
from backend.workers.tabular_materialization import run_tabular_materialization_actor

pytestmark = pytest.mark.unit


def _table_and_mapping(
    session: Session,
    project: Project,
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Cleaned Coach Roster Rows - Team Keyed",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "team_identity_key", "type": "TEXT"},
            {"name": "team_name", "type": "TEXT"},
        ],
        row_count=175_746,
    )
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Cleaned Coach Roster Rows - Team Keyed → basketball_team",
        schema_fingerprint="fixture",
        mapping_config={
            "entity_type": "basketball_team",
            "identity_columns": ["team_identity_key"],
            "aggregation": "row_per_entity",
            "name_column": "team_name",
        },
    )
    session.add(table)
    session.add(mapping)
    session.commit()
    session.refresh(table)
    session.refresh(mapping)
    return table, mapping


def test_worker_keeps_successful_projection_terminal_after_commit(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A post-commit ORM refresh must not rewrite completed work as failed."""

    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        include_inferred_relationships=True,
        trigger_kind="scheduled",
        materialization_context={"source": "test-scheduled-refresh"},
    )
    run_id = run.id
    db_session.commit()

    projection_options: dict[str, object] = {}

    def fake_projection(
        session: Session,
        *,
        existing_run: TabularOntologyMaterializationRun,
        deferred_terminal_state: MaterializationTerminalState,
        **kwargs,
    ) -> TabularOntologyMaterializationRun:
        projection_options.update(kwargs)
        existing_run.row_count = 175_746
        existing_run.entity_count = 4_071
        existing_run.failed_row_count = 0
        deferred_terminal_state.record("completed")
        session.add(existing_run)
        return existing_run

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(projection_runner, "run_tabular_mapping_projection", fake_projection)
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_args, **_kwargs: nullcontext())

    run_tabular_materialization_actor.fn(str(run_id))

    db_session.expire_all()
    finished = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert finished is not None
    assert finished.status == "completed"
    assert finished.stage == "completed"
    assert finished.rows_processed == 175_746
    assert finished.entity_count == 4_071
    assert finished.error is None
    assert finished.lease_token is None
    assert finished.lease_expires_at is None
    assert projection_options["trigger_kind"] == "scheduled"
    assert projection_options["include_inferred_relationships"] is True
    assert projection_options["materialization_context"] == {"source": "test-scheduled-refresh"}


@pytest.mark.parametrize("committed_cursor", [False, True])
def test_worker_interrupt_hands_off_outside_rolled_back_work_transaction(
    engine: Engine,
    owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    committed_cursor: bool,
) -> None:
    from backend.tests.conftest import DEFAULT_TEST_TENANT_ID, _create_user

    # Engine-only tests start with no principal, and project-read RLS hides
    # every project from an anonymous session. Fixture setup, verification and
    # cleanup read as the fixture reader. The worker under test runs the way
    # its reviewed ``system`` access policy runs it in production: the owner
    # connection, no principal, inside the explicit system worker scope.
    ensure_fixture_reader(owner_engine)
    with principal_scope(FIXTURE_READER):
        setup = Session(engine)
        admin = _create_user(
            setup,
            email=f"interrupt-{uuid.uuid4().hex[:8]}@test.local",
            is_admin=True,
        )
        project = Project(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            name=f"Interrupt durability {uuid.uuid4().hex[:8]}",
            owner_id=admin.id,
        )
        setup.add(project)
        setup.commit()
        project_id, admin_id = project.id, admin.id

        def cleanup_committed_fixture() -> None:
            from sqlalchemy import delete

            from backend.models.access.users import User

            with principal_scope(FIXTURE_READER), Session(engine) as cleanup:
                cleanup.execute(delete(Project).where(Project.id == project_id))
                cleanup.execute(delete(User).where(User.id == admin_id))
                cleanup.commit()

        request.addfinalizer(cleanup_committed_fixture)
        table, mapping = _table_and_mapping(setup, project)
        run = enqueue_materialization_run(
            setup,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )
        run_id = run.id
        project_id = project.id
        tenant_id = project.tenant_id
        setup.commit()
        setup.close()

    uncommitted_name = f"interrupt-rollback-{uuid.uuid4()}"

    def interrupted_projection(
        session: Session,
        *,
        existing_run: TabularOntologyMaterializationRun,
        phase_checkpoint,
        **_kwargs,
    ) -> TabularOntologyMaterializationRun:
        if committed_cursor:
            session.add(
                TabularMaterializationRunCursor(
                    run_id=existing_run.id,
                    rows_committed=10_000,
                    batch_seq=1,
                    stream_fingerprint="a" * 64,
                    head_row_keys_checksum="b" * 64,
                )
            )
            phase_checkpoint()
        session.add(
            Entity(
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type="basketball_team",
                canonical_name=uncommitted_name,
            )
        )
        session.flush()
        raise Interrupt("revision retirement")

    monkeypatch.setattr(worker_runtime, "get_session", lambda: Session(owner_engine))
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        interrupted_projection,
    )
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())

    with access_context.scheduler_access_scope(), pytest.raises(Interrupt):
        run_tabular_materialization_actor.fn(str(run_id))

    with principal_scope(FIXTURE_READER), Session(engine) as verify:
        handed_off = verify.get(TabularOntologyMaterializationRun, run_id)
        assert handed_off is not None
        assert handed_off.status == "queued"
        assert handed_off.lease_token is None
        assert handed_off.attempt_count == 0
        assert (verify.get(TabularMaterializationRunCursor, run_id) is not None) is committed_cursor
        assert not any(
            entity.canonical_name == uncommitted_name
            for entity in verify.exec(select(Entity).where(Entity.project_id == project_id)).all()
        )
        # Independent sessions are required to exercise the real transaction
        # boundary, so leave no queued fixture for later recovery tests.
        handed_off.status = "failed"
        verify.add(handed_off)
        verify.commit()


def test_enqueue_reuses_active_run_for_same_mapping(
    db_session: Session,
    project: Project,
) -> None:
    """Repeated agent polling must not create concurrent duplicate work."""

    table, mapping = _table_and_mapping(db_session, project)
    first = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    db_session.commit()
    second = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert second.id == first.id


def test_completed_run_freshness_accepts_mixed_database_timestamp_awareness(
    db_session: Session,
    project: Project,
) -> None:
    """Production schemas can return aware run times and naive asset times."""

    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    run.status = "completed"
    run.failed_row_count = 0
    run.completed_at = datetime(2026, 7, 29, 18, 30, tzinfo=timezone.utc)
    mapping.updated_at = datetime(2026, 7, 29, 18, 0)
    table.updated_at = datetime(2026, 7, 29, 18, 0)

    assert _run_matches_current_materialization_request(
        run,
        mapping=mapping,
        datatable=table,
        requested_options={
            "include_inferred_relationships": False,
        },
    )


@pytest.mark.parametrize(
    ("scenario", "reuses_completed"),
    [
        ("unchanged", True),
        ("stage_telemetry", True),
        ("force", False),
        ("mapping_changed", False),
        # A rename or merge moves updated_at only; the recorded content still matches.
        ("mapping_touched", True),
        ("datatable_changed", False),
        ("relationship_dependency", True),
    ],
)
def test_enqueue_reuses_only_current_dependency_free_completed_run(
    db_session: Session,
    project: Project,
    scenario: str,
    reuses_completed: bool,
) -> None:
    table, mapping = _table_and_mapping(db_session, project)
    if scenario == "relationship_dependency":
        mapping.mapping_config = {
            **mapping.mapping_config,
            "relationship_mappings": [{"relationship_type": "coaches_team"}],
        }
        db_session.add(mapping)
        db_session.commit()
    first = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    first.status = "completed"
    first.stage = "completed"
    first.completed_at = utcnow()
    if scenario == "stage_telemetry":
        first.execution_options = {
            **(first.execution_options or {}),
            "stage_timings": {"seconds": {"materialize_rows": 1.25}},
        }
    if scenario in {"mapping_changed", "mapping_touched", "datatable_changed"}:
        changed = table if scenario == "datatable_changed" else mapping
        changed.updated_at = first.completed_at + timedelta(seconds=1)
        if scenario == "mapping_changed":
            mapping.mapping_config = {**mapping.mapping_config, "name_column": "changed"}
        db_session.add(changed)
    db_session.add(first)
    db_session.commit()

    result = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        force_rebuild=scenario == "force",
    )

    assert (result.id == first.id) is reuses_completed
    assert result.status == ("completed" if reuses_completed else "queued")


def test_relationship_completed_reuse_invalidates_when_target_generation_changes(
    db_session: Session,
    project: Project,
) -> None:
    target_table, target_mapping = _table_and_mapping(db_session, project)
    source_table, source_mapping = _table_and_mapping(db_session, project)
    source_mapping.mapping_config = {
        **source_mapping.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "coaches_team",
                "target_mapping_id": str(target_mapping.id),
                "target_id_column": "team_identity_key",
            }
        ],
    }
    db_session.add(source_mapping)
    db_session.commit()

    target_run = enqueue_materialization_run(
        db_session,
        mapping=target_mapping,
        datatable=target_table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    target_run.status = "completed"
    target_run.stage = "completed"
    target_run.completed_at = utcnow()
    source_run = enqueue_materialization_run(
        db_session,
        mapping=source_mapping,
        datatable=source_table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    source_run.status = "completed"
    source_run.stage = "completed"
    source_run.completed_at = utcnow()
    db_session.commit()

    reused = enqueue_materialization_run(
        db_session,
        mapping=source_mapping,
        datatable=source_table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    assert reused.id == source_run.id

    replacement = enqueue_materialization_run(
        db_session,
        mapping=target_mapping,
        datatable=target_table,
        tenant_id=project.tenant_id,
        actor_id=None,
        force_rebuild=True,
    )
    replacement.status = "completed"
    replacement.stage = "completed"
    replacement.completed_at = utcnow()
    db_session.commit()

    invalidated = enqueue_materialization_run(
        db_session,
        mapping=source_mapping,
        datatable=source_table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    assert invalidated.id != source_run.id
    assert invalidated.status == "queued"


def test_enqueue_reuses_expired_run_for_worker_recovery(
    db_session: Session,
    project: Project,
) -> None:
    """An expired lease is redispatched as the same auditable run."""

    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    run.status = "running"
    run.lease_token = uuid.uuid4()
    run.lease_expires_at = utcnow() - timedelta(minutes=1)
    db_session.add(run)
    db_session.commit()

    recovered = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert recovered.id == run.id


def test_claim_admits_independent_datatables_up_to_the_project_cap(
    db_session: Session,
    project: Project,
) -> None:
    """Independent datatables of one project run concurrently, capped.

    The historical one-at-a-time rule serialized completely independent
    tables behind whichever run claimed first; distinct dependency-unrelated
    datatables now share the project up to PROJECT_ADMISSION_CONCURRENCY.
    """

    runs: list[TabularOntologyMaterializationRun] = []
    for _index in range(5):
        table, mapping = _table_and_mapping(db_session, project)
        runs.append(
            enqueue_materialization_run(
                db_session,
                mapping=mapping,
                datatable=table,
                tenant_id=project.tenant_id,
                actor_id=None,
            )
        )
    db_session.commit()

    claims = [claim_materialization_run(db_session, run_id=run.id) for run in runs]
    db_session.commit()

    assert sum(isinstance(claim, Claimed) for claim in claims) == PROJECT_ADMISSION_CONCURRENCY
    db_session.expire_all()
    rows = [
        db_session.get(TabularOntologyMaterializationRun, run.id)  # type: ignore[union-attr]
        for run in runs
    ]
    assert [row.status for row in rows].count("running") == PROJECT_ADMISSION_CONCURRENCY
    assert [row.status for row in rows].count("queued") == 5 - PROJECT_ADMISSION_CONCURRENCY
    # The ones that waited say WHY they are waiting. A queued row with an
    # empty progress blob and no error is indistinguishable from a lost queue
    # message, which is how an admission-starved run stayed invisible.
    blocked = [row.blocked_reason for row in rows if row.status == "queued"]
    assert all(reason == BLOCKED_PROJECT_ADMISSION for reason in blocked)


def test_claim_serializes_same_datatable_materializations(
    db_session: Session,
    project: Project,
) -> None:
    """Two mappings of ONE datatable never run concurrently: stale cleanup
    and type-mismatch archiving are datatable-scoped, and two writers would
    archive each other's in-flight output."""

    table, mapping = _table_and_mapping(db_session, project)
    second_mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=2,
        status="active",
        name="second mapping of the same table",
        schema_fingerprint="fixture",
        mapping_config={
            "entity_type": "basketball_team",
            "identity_columns": ["team_identity_key"],
            "aggregation": "row_per_entity",
            "name_column": "team_name",
        },
    )
    db_session.add(second_mapping)
    db_session.commit()
    first = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    second = enqueue_materialization_run(
        db_session,
        mapping=second_mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    db_session.commit()

    assert isinstance(claim_materialization_run(db_session, run_id=first.id), Claimed)
    refused = claim_materialization_run(db_session, run_id=second.id)
    db_session.commit()

    assert not isinstance(refused, Claimed)
    db_session.expire_all()
    second_row = db_session.get(TabularOntologyMaterializationRun, second.id)
    assert second_row is not None
    assert second_row.blocked_reason == BLOCKED_DATATABLE_ADMISSION


def test_claim_serializes_dependency_related_materializations(
    db_session: Session,
    project: Project,
) -> None:
    """A mapping whose relationships resolve against another mapping's
    entities waits for that mapping's run."""

    target_table, target_mapping = _table_and_mapping(db_session, project)
    dependent_table, dependent_mapping = _table_and_mapping(db_session, project)
    dependent_mapping.mapping_config = {
        **dict(dependent_mapping.mapping_config or {}),
        "relationship_mappings": [
            {
                "relationship_type": "plays_for",
                "target_mapping_id": str(target_mapping.id),
                "target_id_column": "team_identity_key",
            }
        ],
    }
    db_session.add(dependent_mapping)
    db_session.commit()
    target_run = enqueue_materialization_run(
        db_session,
        mapping=target_mapping,
        datatable=target_table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    dependent_run = enqueue_materialization_run(
        db_session,
        mapping=dependent_mapping,
        datatable=dependent_table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    db_session.commit()

    assert isinstance(claim_materialization_run(db_session, run_id=target_run.id), Claimed)
    refused = claim_materialization_run(db_session, run_id=dependent_run.id)
    db_session.commit()

    assert not isinstance(refused, Claimed)
    db_session.expire_all()
    dependent_row = db_session.get(TabularOntologyMaterializationRun, dependent_run.id)
    assert dependent_row is not None
    assert dependent_row.blocked_reason == BLOCKED_DEPENDENCY_ADMISSION


def test_queued_run_cancels_immediately(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    request_run_cancellation(db_session, run=run)

    assert run.status == "cancelled"
    assert run.stage == "cancelled"
    assert run.cancel_requested_at is not None
    assert run.completed_at is not None


def test_running_run_observes_cooperative_cancellation(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    run.status = "running"
    run.lease_token = uuid.uuid4()
    run.lease_expires_at = utcnow() + timedelta(minutes=5)
    db_session.add(run)
    db_session.commit()

    request_run_cancellation(db_session, run=run)
    db_session.commit()

    with pytest.raises(MaterializationCancelled):
        record_progress(
            session_factory,
            run_id=run.id,
            lease_token=run.lease_token,
            stage="projecting_entities",
            rows_processed=1_000,
            rows_total=175_746,
        )


def test_recovery_redispatches_expired_run_without_replacing_it(
    db_session: Session,
    project: Project,
    dispatches: list[dict[str, object]],
) -> None:
    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    run.status = "running"
    run.lease_token = uuid.uuid4()
    # Dead: past the lease TTL and then past a full reclaim grace on top.
    run.lease_expires_at = utcnow() - timedelta(minutes=6)
    run.first_claimed_at = utcnow() - timedelta(minutes=30)
    run.attempt_count = 1
    db_session.add(run)
    db_session.commit()

    handled = run_scheduled_run_recovery(db_session)

    assert handled == 1
    assert [message["run_id"] for message in dispatches] == [str(run.id)]
    db_session.expire_all()
    reclaimed = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert reclaimed is not None
    # Recovery fences the dead execution and offers the same row again. Queue
    # latency is not an execution attempt; only the actor-side claim may start
    # attempt two and create its lease.
    assert reclaimed.status == "queued"
    assert reclaimed.attempt_count == 1
    assert reclaimed.lease_token is None
    assert "lease_token" not in dispatches[0]


def test_cancel_requested_run_is_finalized_by_the_worker_it_is_redispatched_to(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    dispatches: list[dict[str, object]],
) -> None:
    """A cancellation whose worker was SIGKILLed still reaches ``cancelled``.

    There is no bespoke "finalize stale cancellations" sweep any more. The run
    is reclaimed like any other dead run, and the worker it is handed to reads
    the cancel flag before touching the graph and terminalizes it through the
    fenced cancel path.
    """

    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    run_id = run.id
    run.status = "running"
    run.lease_token = uuid.uuid4()
    run.lease_expires_at = utcnow() - timedelta(minutes=6)
    run.first_claimed_at = utcnow() - timedelta(minutes=30)
    run.attempt_count = 1
    run.cancel_requested_at = utcnow() - timedelta(minutes=2)
    db_session.add(run)
    db_session.commit()

    assert run_scheduled_run_recovery(db_session) == 1
    assert [message["run_id"] for message in dispatches] == [str(run_id)]

    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        _projection_that_must_not_run,
    )

    run_tabular_materialization_actor.fn(str(run_id))

    db_session.expire_all()
    finished = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert finished is not None
    assert finished.status == "cancelled"
    assert finished.stage == "cancelled"
    assert finished.lease_token is None


def _projection_that_must_not_run(*_args, **_kwargs):
    raise AssertionError("a cancelled run must not touch the graph")


def _link(session: Session, source: TabularOntologyMapping, target: TabularOntologyMapping) -> None:
    source.mapping_config = {
        **dict(source.mapping_config or {}),
        "relationship_mappings": [
            {
                "relationship_type": "plays_for",
                "target_mapping_id": str(target.id),
                "target_id_column": "team_identity_key",
            }
        ],
    }
    session.add(source)
    session.commit()


def _enqueue(
    session: Session, project: Project, table: DataTable, mapping: TabularOntologyMapping
) -> TabularOntologyMaterializationRun:
    run = enqueue_materialization_run(
        session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    session.commit()
    return run


def _blocked_reason(session: Session, run_id: uuid.UUID) -> str | None:
    session.expire_all()
    row = session.get(TabularOntologyMaterializationRun, run_id)
    assert row is not None
    return row.blocked_reason


def test_a_run_waits_for_the_queued_run_of_a_mapping_it_links_to(
    db_session: Session,
    project: Project,
) -> None:
    """Admitted ahead of its target mapping's queued run, a dependent run used
    to fail its relationship preflight at once."""

    target_table, target_mapping = _table_and_mapping(db_session, project)
    dependent_table, dependent_mapping = _table_and_mapping(db_session, project)
    _link(db_session, dependent_mapping, target_mapping)
    target_run = _enqueue(db_session, project, target_table, target_mapping)
    dependent_run = _enqueue(db_session, project, dependent_table, dependent_mapping)

    refused = claim_materialization_run(db_session, run_id=dependent_run.id)
    db_session.commit()
    assert not isinstance(refused, Claimed)
    assert _blocked_reason(db_session, dependent_run.id) == BLOCKED_UPSTREAM_PENDING

    target_row = db_session.get(TabularOntologyMaterializationRun, target_run.id)
    assert target_row is not None
    target_row.status = "completed"
    target_row.completed_at = utcnow()
    db_session.add(target_row)
    db_session.commit()
    assert isinstance(claim_materialization_run(db_session, run_id=dependent_run.id), Claimed)


def test_a_run_waits_for_a_linked_mapping_queued_after_it(
    db_session: Session,
    project: Project,
) -> None:
    target_table, target_mapping = _table_and_mapping(db_session, project)
    dependent_table, dependent_mapping = _table_and_mapping(db_session, project)
    _link(db_session, dependent_mapping, target_mapping)
    dependent_run = _enqueue(db_session, project, dependent_table, dependent_mapping)
    _enqueue(db_session, project, target_table, target_mapping)

    refused = claim_materialization_run(db_session, run_id=dependent_run.id)
    db_session.commit()
    assert not isinstance(refused, Claimed)
    assert _blocked_reason(db_session, dependent_run.id) == BLOCKED_UPSTREAM_PENDING


def test_a_linked_mappings_run_that_cannot_run_does_not_hold_a_dependent_back(
    db_session: Session,
    project: Project,
) -> None:
    target_table, target_mapping = _table_and_mapping(db_session, project)
    dependent_table, dependent_mapping = _table_and_mapping(db_session, project)
    _link(db_session, dependent_mapping, target_mapping)
    target_run = _enqueue(db_session, project, target_table, target_mapping)
    dependent_run = _enqueue(db_session, project, dependent_table, dependent_mapping)
    target_row = db_session.get(TabularOntologyMaterializationRun, target_run.id)
    assert target_row is not None
    target_row.cancel_requested_at = utcnow()
    db_session.add(target_row)
    db_session.commit()

    assert isinstance(claim_materialization_run(db_session, run_id=dependent_run.id), Claimed)


def test_mappings_that_link_to_each_other_run_oldest_first(
    db_session: Session,
    project: Project,
) -> None:
    first_table, first_mapping = _table_and_mapping(db_session, project)
    second_table, second_mapping = _table_and_mapping(db_session, project)
    _link(db_session, first_mapping, second_mapping)
    _link(db_session, second_mapping, first_mapping)
    first_run = _enqueue(db_session, project, first_table, first_mapping)
    second_run = _enqueue(db_session, project, second_table, second_mapping)

    refused = claim_materialization_run(db_session, run_id=second_run.id)
    db_session.commit()
    assert not isinstance(refused, Claimed)
    assert _blocked_reason(db_session, second_run.id) == BLOCKED_UPSTREAM_PENDING
    assert isinstance(claim_materialization_run(db_session, run_id=first_run.id), Claimed)
