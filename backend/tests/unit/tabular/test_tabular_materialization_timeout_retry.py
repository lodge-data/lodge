"""Bounded SQL timeout retry preserves durable materialization ownership."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import DBAPIError

from backend.core.runtime import Claimed, RunLeaseLost
from backend.models.base import utcnow
from backend.modules.ontology.projection.async_runs import (
    MaterializationCancelled,
    claim_materialization_run,
)
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run
from backend.workers.tabular_materialization_retry import (
    is_statement_timeout,
    preserve_database_retry,
)

pytestmark = pytest.mark.integration


def _timeout_error(message: str) -> DBAPIError:
    original = Exception(message)
    original.sqlstate = "57014"
    original.diag = SimpleNamespace(message_primary="canceling statement due to statement timeout")
    return DBAPIError("SQL", {}, original)


def test_only_database_statement_timeout_is_retryable():
    for state, reason, expected in (
        ("57014", "canceling statement due to statement timeout", True),
        ("57014", "canceling statement due to user request", False),
        ("55P03", "canceling statement due to lock timeout", False),
    ):
        original = Exception(reason)
        original.sqlstate = state
        original.diag = SimpleNamespace(message_primary=reason)
        assert is_statement_timeout(DBAPIError("SQL", {}, original)) is expected
    assert not is_statement_timeout(RuntimeError("canceling statement due to statement timeout"))


def test_timeout_retry_keeps_budget_and_second_timeout_is_terminal(
    db_session, session_factory, project
):
    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    db_session.refresh(run)
    deadline = run.deadline_at
    run.rows_processed = 450000
    run.stage = "cleaning_stale_relationship_outputs"
    heartbeat_before, progress_before = run.heartbeat_at, run.progress_at
    db_session.commit()
    assert preserve_database_retry(
        session_factory,
        run_id=run.id,
        lease_token=claim.lease_token,
        error=_timeout_error("complete original error"),
    )
    db_session.refresh(run)
    assert (run.status, run.attempt_count, run.rows_processed) == ("queued", 1, 450000)
    assert run.deadline_at == deadline
    assert run.heartbeat_at == heartbeat_before
    assert run.progress_at == progress_before
    assert run.lease_token is None
    assert run.error is None
    assert run.failure_kind is None
    assert "complete original error" in run.execution_options["statement_timeout_retry"]["error"]
    assert run.completed_at is None
    assert (
        run.execution_options["statement_timeout_retry"]["stage"]
        == "cleaning_stale_relationship_outputs"
    )
    claim2 = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim2, Claimed)
    db_session.commit()
    assert not preserve_database_retry(
        session_factory,
        run_id=run.id,
        lease_token=claim2.lease_token,
        error=_timeout_error("second original error"),
    )
    db_session.refresh(run)
    assert run.attempt_count == 2
    assert run.deadline_at == deadline


@pytest.mark.parametrize("condition", ["stale", "cancelled", "deadline", "cap"])
@pytest.mark.parametrize("contention", [False, True])
def test_timeout_retry_refuses_invalid_ownership_or_budget(
    db_session, session_factory, project, condition, contention
):
    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    db_session.refresh(run)
    token = claim.lease_token
    retry_error = _timeout_error("complete original error")
    if contention:
        retry_error.orig.sqlstate = "55P03"
    if condition == "stale":
        token = uuid.uuid4()
    elif condition == "cancelled":
        run.cancel_requested_at = utcnow()
    elif condition == "deadline":
        run.deadline_at = utcnow() - timedelta(seconds=1)
    else:
        run.attempt_count = 5
    db_session.commit()
    if condition in ("stale", "cancelled"):
        with pytest.raises(RunLeaseLost if condition == "stale" else MaterializationCancelled):
            preserve_database_retry(
                session_factory, run_id=run.id, lease_token=token, error=retry_error
            )
    else:
        assert not preserve_database_retry(
            session_factory, run_id=run.id, lease_token=token, error=retry_error
        )
    db_session.refresh(run)
    assert run.status == "running"
    assert "statement_timeout_retry" not in (run.execution_options or {})


def test_actor_rolls_back_timeout_before_retry_and_reaper_preserves_checkpoint(
    db_session, session_factory, project, monkeypatch
):
    from contextlib import contextmanager

    from sqlalchemy import text
    from sqlmodel import select

    import backend.workers.runtime as runtime
    from backend.models.knowledge.ontology_projections import OntologyProjectionRun
    from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
    from backend.models.tables.tabular_ontology import TabularMaterializationRunCursor
    from backend.modules.ontology.projection import async_runs
    from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
        delete_terminal_scratch_batch,
    )
    from backend.workers import tabular_materialization as worker

    run = _queued_run(db_session, project)
    projection = OntologyProjectionRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind="data_table",
        source_asset_id=run.datatable_id,
        projector_id="test",
        write_scope="test",
        metadata_json={"tabular_materialization_run_id": str(run.id)},
    )
    db_session.add(projection)
    db_session.commit()
    cursor = TabularMaterializationRunCursor(
        run_id=run.id,
        rows_committed=10,
        batch_seq=1,
        stream_fingerprint="a" * 64,
        head_row_keys_checksum="b" * 64,
        projection_run_id=projection.id,
    )
    db_session.add(cursor)
    db_session.add(
        TabularMaterializationRunKey(
            run_id=run.id,
            generation=cursor.scratch_generation,
            kind="entity",
            key="one",
            is_new=False,
        )
    )
    phase_started = utcnow() - timedelta(minutes=10)
    previous_phase = {
        "stage": "cleaning_stale_relationship_outputs",
        "completed": 45000,
        "total": None,
        "observed_at": utcnow().isoformat(),
        "attempt_steps_seconds": {
            "persisting_entities": 120,
            "cleaning_stale_relationship_outputs": 590,
        },
        "full_nested_evidence": {"values": list(range(200))},
    }
    db_session.commit()
    exited = []

    def timeout_work(**kwargs):
        from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun

        with session_factory() as claimed_session:
            claimed_run = claimed_session.get(TabularOntologyMaterializationRun, run.id)
            if exited:
                assert claimed_run.attempt_count == 2
                assert claimed_run.error is None
                assert claimed_run.failure_kind is None
                assert claimed_run.phase_progress == {}
                assert claimed_run.stage == "starting"
                assert (
                    claimed_run.active_stage_started_at.replace(tzinfo=timezone.utc) > phase_started
                )
                assert claimed_run.active_stage_heartbeat_at is None
            else:
                claimed_run.active_stage_started_at = phase_started
                claimed_run.active_stage_heartbeat_at = phase_started
                claimed_run.phase_progress = previous_phase
                claimed_run.execution_options = {
                    **claimed_run.execution_options,
                    "stage_timings": {"seconds": {"query": 600.0}, "db_calls": {"query": 1}},
                }
                claimed_run.stage = "cleaning_stale_relationship_outputs"
                claimed_session.add(claimed_run)
                claimed_session.commit()
        try:
            with session_factory() as work_session:
                try:
                    work_session.execute(text("SET LOCAL statement_timeout='20ms'"))
                    work_session.execute(text("SELECT pg_sleep(1)"))
                except Exception:
                    work_session.rollback()
                    raise
        finally:
            exited.append("work closed")

    @contextmanager
    def lease(**kwargs):
        try:
            yield None
        finally:
            exited.append("lease closed")

    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(async_runs, "materialization_lease", lease)
    monkeypatch.setattr(worker, "execute_materialization_run", timeout_work)
    worker.run_tabular_materialization_actor.fn(str(run.id))
    assert exited == ["work closed", "lease closed"]
    db_session.refresh(run)
    assert run.status == "queued"
    assert run.phase_progress == {}
    assert run.active_stage_started_at is None
    assert run.active_stage_heartbeat_at is None
    retry_audit = run.execution_options["statement_timeout_retry"]
    assert retry_audit["phase_progress"] == previous_phase
    assert retry_audit["stage_timings"] == {"seconds": {"query": 600.0}, "db_calls": {"query": 1}}
    assert (
        datetime.fromisoformat(retry_audit["active_stage_started_at"]).replace(tzinfo=timezone.utc)
        == phase_started
    )
    assert (
        datetime.fromisoformat(retry_audit["active_stage_heartbeat_at"]).replace(
            tzinfo=timezone.utc
        )
        == phase_started
    )
    assert run.error is None
    assert "SELECT pg_sleep(1)" in retry_audit["error"]
    assert "canceling statement due to statement timeout" in retry_audit["error"]
    delete_terminal_scratch_batch(db_session)
    db_session.commit()
    db_session.refresh(cursor)
    db_session.refresh(projection)
    assert cursor.stream_fingerprint == "a" * 64
    assert cursor.rows_committed == 10
    assert projection.status == "running"
    assert (
        db_session.exec(
            select(TabularMaterializationRunKey).where(
                TabularMaterializationRunKey.run_id == run.id
            )
        )
        .one()
        .key
        == "one"
    )

    original_deadline = run.deadline_at
    first_error = run.execution_options["statement_timeout_retry"]["error"]
    with pytest.raises(DBAPIError):
        worker.run_tabular_materialization_actor.fn(str(run.id))
    db_session.refresh(run)
    assert run.status == "failed"
    assert run.attempt_count == 2
    assert run.deadline_at == original_deadline
    assert "SELECT pg_sleep(1)" in run.error
    assert run.execution_options["statement_timeout_retry"]["error"] == first_error


def test_wrong_branch_cannot_requeue(db_session, session_factory, project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"retry-{uuid.uuid4().hex}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        run = _queued_run(db_session, project, project_branch_id=branch.id)
        claim = claim_materialization_run(db_session, run_id=run.id)
        assert isinstance(claim, Claimed)
        db_session.commit()
        run_id = run.id
    with selected_branch_scope(uuid.uuid4()):
        with pytest.raises(RunLeaseLost):
            preserve_database_retry(
                session_factory,
                run_id=run_id,
                lease_token=claim.lease_token,
                error=_timeout_error("timeout"),
            )


@pytest.mark.parametrize(
    ("state", "wrapped", "retryable"),
    [
        ("55P03", False, True),
        ("55P03", "permission", False),
        ("55P03", "integrity", False),
        ("55P03", "cancel", False),
        ("57014", "permission", False),
        ("57014", "integrity", False),
        ("57014", "cancel", False),
        ("55P03", "aborted-sanitized", True),
        ("40P01", "aborted-sanitized", True),
        ("40001", "aborted-sanitized", True),
        ("40P01", True, True),
        ("40001", True, True),
        ("42501", True, False),
        ("23514", False, False),
        ("57014", False, False),
    ],
)
def test_actor_retries_only_contention_and_retains_one_shared_budget(
    db_session, session_factory, project, monkeypatch, state, wrapped, retryable
):
    from contextlib import nullcontext

    import backend.workers.runtime as runtime
    from backend.modules.ontology.projection import async_runs
    from backend.workers import tabular_materialization as worker

    run = _queued_run(db_session, project)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(async_runs, "materialization_lease", lambda **kwargs: nullcontext())

    def failed_work(**kwargs):
        original = Exception("Database error")
        original.sqlstate = state
        original.diag = SimpleNamespace(
            message_primary=(
                "canceling statement due to statement timeout"
                if state == "57014" and wrapped
                else "canceling statement due to user request"
            )
        )
        initial = DBAPIError("SQL", {}, original)
        assert is_statement_timeout(initial) is (state == "57014" and bool(wrapped))
        try:
            raise initial
        except DBAPIError:
            if wrapped == "permission":
                raise PermissionError("Source access was refused")
            if wrapped == "integrity":
                from sqlalchemy.exc import IntegrityError

                refusal = Exception("Input integrity was refused")
                refusal.sqlstate = "23514"
                raise IntegrityError("SQL", {}, refusal)
            if wrapped == "cancel":
                cancellation = Exception("canceling statement due to user request")
                cancellation.sqlstate = "57014"
                cancellation.diag = SimpleNamespace(message_primary=str(cancellation))
                raise DBAPIError("SQL", {}, cancellation)
            if wrapped == "aborted-sanitized":
                aborted = Exception("current transaction is aborted")
                aborted.sqlstate = "25P02"
                try:
                    raise DBAPIError("SQL", {}, aborted)
                except DBAPIError:
                    raise RuntimeError("Output write was refused") from None
            if wrapped:
                raise RuntimeError("Output write was refused") from None
            raise

    monkeypatch.setattr(worker, "execute_materialization_run", failed_work)
    if retryable:
        worker.run_tabular_materialization_actor.fn(str(run.id))
        db_session.refresh(run)
        assert run.status == "queued" and run.attempt_count == 1
        assert "lock_contention_retry" in run.execution_options
        # A following statement timeout cannot buy another retry; both causes
        # share the existing one-retry bound and unchanged deadline.
        deadline = run.deadline_at

        def second_failure(**kwargs):
            raise _timeout_error("second database failure")

        monkeypatch.setattr(worker, "execute_materialization_run", second_failure)
        with pytest.raises(DBAPIError):
            worker.run_tabular_materialization_actor.fn(str(run.id))
        db_session.refresh(run)
        assert run.status == "failed" and run.attempt_count == 2
        assert run.deadline_at == deadline
        assert "statement_timeout_retry" not in run.execution_options
    else:
        expected = (
            PermissionError
            if wrapped == "permission"
            else DBAPIError
            if wrapped in ("integrity", "cancel") or not wrapped
            else RuntimeError
        )
        with pytest.raises(expected):
            worker.run_tabular_materialization_actor.fn(str(run.id))
        db_session.refresh(run)
        assert run.status == "failed" and run.attempt_count == 1
        assert "lock_contention_retry" not in run.execution_options
