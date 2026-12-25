"""Commit fencing and terminal recovery for tabular materializations."""

from __future__ import annotations

import logging
import threading
import uuid
from contextlib import nullcontext
from datetime import timedelta

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, col, select

import backend.workers.tabular_materialization as materialization_worker
from backend.core.ops.tasks.system.run_recovery import run_scheduled_run_recovery
from backend.core.runtime import (
    FAILURE_DEADLINE_EXCEEDED,
    Claimed,
    claim_run,
    force_fail_run,
)
from backend.models.access.users import User
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import (
    RUN_KIND,
    STATUS_RUNNING,
    claim_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.tests.support.acting_person import acting_as
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import (
    _queued_run,
)
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import (
    dispatches as dispatches,
)

pytestmark = pytest.mark.integration


def test_a_run_past_its_deadline_is_failed_with_the_numbers(
    db_session: Session,
    project: Project,
    dispatches: list[dict[str, object]],
) -> None:
    """A run that will never finish is failed honestly, not retried forever."""

    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    db_session.refresh(run)
    run.deadline_at = utcnow() - RUN_KIND.deadline_grace - timedelta(minutes=1)
    run.first_claimed_at = utcnow() - RUN_KIND.max_duration
    run.work_units_done = 17
    run.work_units_total = 25_748
    db_session.add(run)
    db_session.commit()

    for _tick in range(3):
        run_scheduled_run_recovery(db_session)

    db_session.expire_all()
    failed = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert failed is not None
    assert failed.status == "failed"
    assert failed.failure_kind == "deadline_exceeded"
    assert "17 of 25748 rows done" in (failed.error or "")
    # Clearing the lease is what makes the deadline enforceable against a
    # worker blocked inside libpq: its next write matches nothing and aborts.
    assert failed.lease_token is None
    assert dispatches == []


def _projection_that_defers_its_terminal_state(
    session: Session,
    *,
    existing_run: TabularOntologyMaterializationRun,
    deferred_terminal_state: MaterializationTerminalState,
    **_kwargs,
) -> TabularOntologyMaterializationRun:
    """The claimed completion path reduced to its lifecycle contract."""

    existing_run.row_count = 25_748
    existing_run.entity_count = 341
    deferred_terminal_state.record("completed")
    session.add(existing_run)
    session.flush()
    return existing_run


def test_the_actor_terminalizes_atomically_with_the_projection_outputs(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The happy path commits outputs and its fenced terminal state together."""

    import backend.modules.ontology.projection.runner as projection_runner
    import backend.workers.runtime as worker_runtime
    from backend.core.ops import drain_lease

    run = _queued_run(db_session, project)
    run_id = run.id

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        _projection_that_defers_its_terminal_state,
    )
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_a, **_k: nullcontext())
    drain_dispatches: list[object] = []
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda *args, **kwargs: drain_dispatches.append((args, kwargs)),
    )

    with caplog.at_level(logging.WARNING, logger="backend.workers.tabular_materialization"):
        materialization_worker.run_tabular_materialization_actor.fn(str(run_id))
    assert "lost its lease" not in caplog.text

    db_session.expire_all()
    finished = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert finished is not None
    assert finished.status == "completed"
    assert finished.stage == "completed"
    assert finished.row_count == 25_748
    assert finished.entity_count == 341
    assert finished.rows_processed == 25_748
    assert finished.error is None
    assert finished.lease_token is None
    assert finished.lease_expires_at is None
    graph_execution = db_session.exec(
        select(AssetGraphExecution).where(
            col(AssetGraphExecution.partition_key) == str(project.id),
            col(AssetGraphExecution.asset_key) == "network_graph_projection",
        )
    ).one()
    assert graph_execution.status == AssetGraphExecutionStatus.QUEUED
    assert graph_execution.source == "tabular_materialization_completion"
    assert len(drain_dispatches) == 1


@pytest.mark.parametrize("revocation", ["force_fail", "reclaim"])
def test_revocation_wins_before_commit_and_rolls_back_materialized_graph_outputs(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    revocation: str,
) -> None:
    """A zombie cannot commit graph rows after force-fail or lease reclaim.

    The projection has flushed a real Entity into worker A's transaction.  A
    separate transaction then revokes A's lease in the last-check/commit
    window.  The commit fence must observe that ordering and roll the Entity
    back; checking only the heartbeat's in-memory event would lose this race.
    """

    import backend.modules.ontology.projection.runner as projection_runner
    import backend.workers.runtime as worker_runtime
    from backend.core.ops import drain_lease

    owner_id = uuid.uuid4()
    project_id = uuid.uuid4()
    projection_id = uuid.uuid4()
    with Session(engine) as setup, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        setup.add(
            User(
                id=owner_id,
                email=f"lease-fence-{uuid.uuid4()}@test.local",
                display_name="Lease fence",
                tenant_id=DEFAULT_TEST_TENANT_ID,
            )
        )
        setup.add(
            Project(
                id=project_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                name=f"Lease fence {uuid.uuid4()}",
                owner_id=owner_id,
            )
        )
        setup.commit()
        project = setup.get(Project, project_id)
        assert project is not None
        setup.add(
            OntologyProjectionRun(
                id=projection_id,
                project_id=project_id,
                source_asset_kind="datatable",
                source_asset_id=project_id,
                projector_id="lease-fence-test",
                write_scope="test",
            )
        )
        setup.commit()
        run = _queued_run(setup, project, suffix=f"-{revocation}")
        run_id = run.id

    def session_factory() -> Session:
        return Session(engine)

    output_id = uuid.uuid4()
    projection_flushed = threading.Event()
    allow_commit = threading.Event()

    def projection_with_output(
        session: Session,
        *,
        existing_run: TabularOntologyMaterializationRun,
        deferred_terminal_state: MaterializationTerminalState,
        phase_checkpoint,
        **_kwargs,
    ) -> TabularOntologyMaterializationRun:
        from backend.modules.events import build_domain_event, publish_and_persist
        from backend.modules.ontology.tabular_mapping.materialization.finalization import (
            _completion_progress_callback,
        )

        # Match the real phase boundary immediately before terminal output
        # construction: earlier run metadata is durable and no run-row lock is
        # carried into the lease-revocation race below.
        phase_checkpoint()
        projection = session.get(OntologyProjectionRun, projection_id)
        assert projection is not None
        projection.status = "completed"
        projection.completed_at = utcnow()
        session.add(projection)
        session.flush()
        completion_progress = _completion_progress_callback(None, None, phase_checkpoint)
        assert completion_progress is not None
        completion_progress("completion.flush_projection", 1, 1)
        session.add(
            Entity(
                id=output_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                project_id=project_id,
                entity_type="lease_fence_probe",
                canonical_name=f"must roll back after {revocation}",
            )
        )
        session.flush()
        publish_and_persist(
            session,
            build_domain_event(
                "ontology.tabular.materialized",
                asset_kind="datatable",
                asset_id=output_id,
                project_id=project_id,
                payload={"run_id": str(existing_run.id)},
            ),
        )
        completion_progress("completion.record_outputs", 1, 1)
        projection_flushed.set()
        assert allow_commit.wait(timeout=10), "test did not release the worker"
        existing_run.row_count = 1
        existing_run.entity_count = 1
        deferred_terminal_state.record("completed")
        return existing_run

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        projection_with_output,
    )
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_a, **_k: nullcontext())

    worker_errors: list[BaseException] = []

    def run_worker() -> None:
        try:
            with acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
                materialization_worker.run_tabular_materialization_actor.fn(str(run_id))
        except BaseException as exc:  # pragma: no cover - asserted below
            worker_errors.append(exc)

    worker = threading.Thread(target=run_worker, daemon=True)
    worker.start()
    assert projection_flushed.wait(timeout=10), "worker never reached the commit race"

    with session_factory() as revoker, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        if revocation == "force_fail":
            assert force_fail_run(
                revoker,
                RUN_KIND,
                run_id,
                error="operator deadline",
                failure_kind=FAILURE_DEADLINE_EXCEEDED,
            )
        else:
            claimed = revoker.get(TabularOntologyMaterializationRun, run_id)
            assert claimed is not None
            claimed.lease_expires_at = utcnow() - RUN_KIND.reclaim_grace - timedelta(minutes=1)
            revoker.add(claimed)
            revoker.commit()
            successor = claim_run(revoker, RUN_KIND, run_id)
            assert isinstance(successor, Claimed)
        revoker.commit()

    allow_commit.set()
    worker.join(timeout=10)
    assert not worker.is_alive(), "worker did not unwind after losing its lease"
    assert worker_errors == []

    with Session(engine) as verify, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        assert verify.get(Entity, output_id) is None
        assert (
            verify.exec(
                select(DomainEvent).where(
                    col(DomainEvent.verb) == "ontology.tabular.materialized",
                    col(DomainEvent.asset_id) == output_id,
                )
            ).first()
            is None
        )
        projection = verify.get(OntologyProjectionRun, projection_id)
        assert projection is not None
        assert projection.status == "running"
        assert projection.completed_at is None
        assert (
            verify.exec(
                select(AssetGraphExecution).where(
                    col(AssetGraphExecution.partition_key) == str(project_id),
                    col(AssetGraphExecution.asset_key) == "network_graph_projection",
                )
            ).first()
            is None
        )
        final = verify.get(TabularOntologyMaterializationRun, run_id)
        assert final is not None
        if revocation == "force_fail":
            assert final.status == "failed"
            assert final.failure_kind == FAILURE_DEADLINE_EXCEEDED
            assert final.error == "operator deadline"
        else:
            assert final.status == STATUS_RUNNING
            assert final.lease_token == successor.lease_token
        project_row = verify.get(Project, project_id)
        owner_row = verify.get(User, owner_id)
        assert project_row is not None
        assert owner_row is not None
        verify.delete(project_row)
        verify.commit()
        verify.delete(owner_row)
        verify.commit()


def test_phase_checkpoint_commits_row_outputs_before_a_later_stage_fails(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A late-stage failure now fails the RUN, not the committed row work.

    The projector calls the worker's fenced ``phase_checkpoint`` after the
    row outputs are durable and mutually consistent; a failure in a later
    stage rolls back only that phase. The rerun re-materializes over the
    committed prefix through the ordinary existing-contributions path
    (``_lookup_existing_contributions`` has no run-status filter, so a
    failed run's committed rows are reused, never duplicated).
    """

    import backend.modules.ontology.projection.runner as projection_runner
    import backend.workers.runtime as worker_runtime
    from backend.core.ops import drain_lease

    run = _queued_run(db_session, project)
    run_id = run.id
    output_id = uuid.uuid4()

    def projection_that_fails_after_its_first_phase(
        session: Session,
        *,
        existing_run: TabularOntologyMaterializationRun,
        deferred_terminal_state: MaterializationTerminalState,
        phase_checkpoint,
        **_kwargs,
    ) -> TabularOntologyMaterializationRun:
        assert phase_checkpoint is not None, "the queued worker must provide the checkpoint"
        session.add(
            Entity(
                id=output_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                project_id=project.id,
                entity_type="phase_commit_probe",
                canonical_name="committed by the phase boundary",
            )
        )
        session.flush()
        phase_checkpoint()
        raise RuntimeError("a later stage died after the row outputs committed")

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        projection_that_fails_after_its_first_phase,
    )
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_a, **_k: nullcontext())

    # The actor records the failure and then re-raises so dramatiq's own
    # failure logging sees it (module docstring); the raise is expected.
    with pytest.raises(RuntimeError, match="later stage died"):
        materialization_worker.run_tabular_materialization_actor.fn(str(run_id))

    db_session.expire_all()
    failed = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert failed is not None
    assert failed.status == "failed"
    assert "later stage died" in (failed.error or "")
    # The phase-committed entity SURVIVES the later failure.
    assert db_session.get(Entity, output_id) is not None


def test_phase_checkpoint_fence_refuses_a_revoked_lease(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A zombie cannot phase-commit after force-fail: same fence as terminal."""

    import backend.modules.ontology.projection.runner as projection_runner
    import backend.workers.runtime as worker_runtime
    from backend.core.ops import drain_lease

    owner_id = uuid.uuid4()
    project_id = uuid.uuid4()
    with Session(engine) as setup, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        setup.add(
            User(
                id=owner_id,
                email=f"phase-fence-{uuid.uuid4()}@test.local",
                display_name="Phase fence",
                tenant_id=DEFAULT_TEST_TENANT_ID,
            )
        )
        setup.add(
            Project(
                id=project_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                name=f"Phase fence {uuid.uuid4()}",
                owner_id=owner_id,
            )
        )
        setup.commit()
        fence_project = setup.get(Project, project_id)
        assert fence_project is not None
        run = _queued_run(setup, fence_project, suffix="-phase-fence")
        run_id = run.id

    def session_factory() -> Session:
        return Session(engine)

    output_id = uuid.uuid4()
    projection_flushed = threading.Event()
    allow_checkpoint = threading.Event()

    def projection_that_checkpoints_after_revocation(
        session: Session,
        *,
        existing_run: TabularOntologyMaterializationRun,
        deferred_terminal_state: MaterializationTerminalState,
        phase_checkpoint,
        **_kwargs,
    ) -> TabularOntologyMaterializationRun:
        # End the preceding metadata phase so this test races an uncommitted
        # output, not a transaction already holding the run row lock.
        phase_checkpoint()
        session.add(
            Entity(
                id=output_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                project_id=project_id,
                entity_type="phase_fence_probe",
                canonical_name="must never phase-commit",
            )
        )
        session.flush()
        projection_flushed.set()
        assert allow_checkpoint.wait(timeout=10), "test did not release the worker"
        phase_checkpoint()  # must raise: the lease is gone
        deferred_terminal_state.record("completed")
        return existing_run

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        projection_that_checkpoints_after_revocation,
    )
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_a, **_k: nullcontext())

    worker_errors: list[BaseException] = []

    def run_worker() -> None:
        try:
            with acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
                materialization_worker.run_tabular_materialization_actor.fn(str(run_id))
        except BaseException as exc:  # pragma: no cover - asserted below
            worker_errors.append(exc)

    worker = threading.Thread(target=run_worker, daemon=True)
    worker.start()
    assert projection_flushed.wait(timeout=10), "worker never reached the checkpoint race"

    with session_factory() as revoker, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        assert force_fail_run(
            revoker,
            RUN_KIND,
            run_id,
            error="operator deadline",
            failure_kind=FAILURE_DEADLINE_EXCEEDED,
        )
        revoker.commit()

    allow_checkpoint.set()
    worker.join(timeout=10)
    assert not worker.is_alive(), "worker did not unwind after the fence refused"
    assert worker_errors == []

    with Session(engine) as verify, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        assert verify.get(Entity, output_id) is None, (
            "the phase commit persisted work after the lease was revoked"
        )
        final = verify.get(TabularOntologyMaterializationRun, run_id)
        assert final is not None
        assert final.status == "failed"
        project_row = verify.get(Project, project_id)
        owner_row = verify.get(User, owner_id)
        assert project_row is not None and owner_row is not None
        verify.delete(project_row)
        verify.commit()
        verify.delete(owner_row)
        verify.commit()


def test_cancel_after_a_phase_commit_keeps_the_prefix_and_says_so(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel now has FAILURE's posture: the committed prefix stays, stated.

    Before phase commits, a cancel rolled back the whole run and 'cancelled'
    honestly read as 'nothing happened'. A cancel landing after a phase
    boundary cannot un-commit that phase; pretending otherwise would be the
    silent-partial-state failure this codebase refuses everywhere else. The
    run row's error says the outputs remain, and the next materialization of
    the mapping reconciles them through the ordinary existing-contributions
    path.
    """

    import backend.modules.ontology.projection.runner as projection_runner
    import backend.workers.runtime as worker_runtime
    from backend.core.ops import drain_lease
    from backend.modules.ontology.projection.async_runs import MaterializationCancelled

    run = _queued_run(db_session, project)
    run_id = run.id
    output_id = uuid.uuid4()

    def projection_cancelled_after_its_first_phase(
        session: Session,
        *,
        existing_run: TabularOntologyMaterializationRun,
        deferred_terminal_state: MaterializationTerminalState,
        phase_checkpoint,
        **_kwargs,
    ) -> TabularOntologyMaterializationRun:
        session.add(
            Entity(
                id=output_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                project_id=project.id,
                entity_type="phase_cancel_probe",
                canonical_name="committed before the operator cancelled",
            )
        )
        session.flush()
        phase_checkpoint()
        raise MaterializationCancelled()

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        projection_cancelled_after_its_first_phase,
    )
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_a, **_k: nullcontext())

    materialization_worker.run_tabular_materialization_actor.fn(str(run_id))

    db_session.expire_all()
    cancelled = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert cancelled is not None
    assert cancelled.status == "cancelled"
    assert "phase-committed row outputs" in (cancelled.error or ""), (
        "a cancelled run with durable outputs must say so on its own row"
    )
    assert db_session.get(Entity, output_id) is not None
