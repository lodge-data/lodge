"""Run-node writes serialize per definition, not just per run.

Prod failure: "Test run failed to start: deadlock detected ... while locking
tuple in relation managed_pipeline_nodes". Writing managed_pipeline_run_nodes
takes an implicit FOR KEY SHARE lock on the parent managed_pipeline_nodes row.
Those parents belong to the DEFINITION and are shared by every run of it, so a
scheduler-driven advance and an agent-started test run of the same workflow
deadlocked each other -- each already held its own run-level lock, which is the
wrong scope for the contended rows.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, text

import backend.workers.managed_pipelines as pipeline_worker
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.runs.execution import advance_pipeline_run
from backend.modules.managed_pipelines.runs.execution_helpers import (
    lock_pipeline_definition_for_run_writes,
    try_lock_pipeline_definition_for_run_writes,
)
from backend.modules.managed_pipelines.runs.streaming import CONTENDED_RETRY_SECONDS

pytestmark = pytest.mark.unit


def test_lock_is_transaction_scoped_and_keyed_on_the_definition(
    db_session: Session,
) -> None:
    definition_id = uuid.uuid4()

    lock_pipeline_definition_for_run_writes(db_session, definition_id=definition_id)

    held = db_session.execute(
        text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")
    ).scalar_one()
    assert held == 1

    # Re-entrant within the same transaction: advance() may lock and then call
    # into helpers that lock again without self-deadlocking.
    lock_pipeline_definition_for_run_writes(db_session, definition_id=definition_id)

    db_session.rollback()
    remaining = db_session.execute(
        text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")
    ).scalar_one()
    assert remaining == 0


def test_distinct_definitions_do_not_contend(db_session: Session) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()

    lock_pipeline_definition_for_run_writes(db_session, definition_id=first)
    lock_pipeline_definition_for_run_writes(db_session, definition_id=second)

    keys = db_session.execute(
        text(
            "SELECT count(DISTINCT (classid, objid, objsubid)) FROM pg_locks "
            "WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
        )
    ).scalar_one()
    # Different workflows serialize independently, so one busy workflow cannot
    # stall every other workflow's runs.
    assert keys == 2
    db_session.rollback()


def test_try_lock_takes_a_free_lock_again_and_yields_to_another_holder(
    db_session: Session, engine
) -> None:
    free, held_elsewhere = uuid.uuid4(), uuid.uuid4()
    assert try_lock_pipeline_definition_for_run_writes(db_session, definition_id=free)
    # Re-entrant: a start that advances immediately already holds it.
    assert try_lock_pipeline_definition_for_run_writes(db_session, definition_id=free)

    other = engine.connect()
    other.begin()
    try:
        lock_pipeline_definition_for_run_writes(other, definition_id=held_elsewhere)  # type: ignore[arg-type]
        assert not try_lock_pipeline_definition_for_run_writes(
            db_session, definition_id=held_elsewhere
        )
    finally:
        other.close()
    assert try_lock_pipeline_definition_for_run_writes(db_session, definition_id=held_elsewhere)
    db_session.rollback()


def test_an_advance_that_finds_the_workflow_busy_retries_later_instead_of_waiting(
    db_session: Session, engine, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A duplicate nudge of a live run must not wait on this lock behind the advance
    doing the window: hitting lock_timeout there fails the whole run."""

    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Live gateway {uuid.uuid4().hex}",
        status="active",
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"stream:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="stream",
        status=ManagedPipelineRunStatus.RUNNING.value,
    )
    db_session.add_all([definition, run])
    db_session.commit()
    retries: list[dict] = []
    monkeypatch.setattr(
        pipeline_worker, "enqueue_managed_pipeline_advance", lambda **kw: retries.append(kw)
    )
    db_session.execute(text("SET LOCAL lock_timeout = '300ms'"))

    other_advance = engine.connect()
    other_advance.begin()
    try:
        lock_pipeline_definition_for_run_writes(other_advance, definition_id=definition.id)  # type: ignore[arg-type]
        advanced = advance_pipeline_run(db_session, project=project, run_id=run.id)
    finally:
        other_advance.close()

    assert advanced.status == ManagedPipelineRunStatus.RUNNING.value
    assert [(message["run_id"], message["delay_seconds"]) for message in retries] == [
        (run.id, CONTENDED_RETRY_SECONDS)
    ]
