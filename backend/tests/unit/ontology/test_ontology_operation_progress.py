"""Out-of-band operation progress: visibility, throttling, activation."""

from __future__ import annotations

import uuid
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session

from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operation_progress import (
    REVISION_ACTIVATION_KIND,
    OperationProgressReporter,
    ProgressReportingTimings,
)


def _reporter(engine, project: Project, operation_id: uuid.UUID):
    return OperationProgressReporter(
        engine,
        operation_kind=REVISION_ACTIVATION_KIND,
        operation_id=operation_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )


def _progress_row(engine, operation_id: uuid.UUID):
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT status, stage, stages_completed, detail "
                "FROM operation_progress WHERE operation_id = :op"
            ),
            {"op": operation_id},
        ).first()


def test_progress_visible_while_main_transaction_is_open(
    db_session: Session, project: Project, engine
) -> None:
    """The whole point: pollers see stages before the operation commits."""

    operation_id = uuid.uuid4()
    reporter = _reporter(engine, project, operation_id)

    # db_session has an OPEN uncommitted transaction (the project row in
    # this test was flushed, not committed). Report a stage through the
    # reporter's own connection and read it back through a THIRD
    # connection — it must already be visible.
    db_session.execute(text("SELECT 1"))  # ensure main txn is active
    reporter.stage("evidence_freshness_preflight")

    row = _progress_row(engine, operation_id)
    assert row is not None
    assert row.status == "running"
    assert row.stage == "evidence_freshness_preflight"

    reporter.complete()
    row = _progress_row(engine, operation_id)
    assert row.status == "completed"
    assert row.stage == "done"


def test_progress_throttles_but_counts_every_stage(
    db_session: Session, project: Project, engine
) -> None:
    operation_id = uuid.uuid4()
    reporter = _reporter(engine, project, operation_id)

    for index in range(10):
        reporter.stage(f"stage-{index}")
    reporter.complete()

    row = _progress_row(engine, operation_id)
    # Writes are throttled, but the completion write carries the true count.
    assert row.stages_completed == 10
    assert row.status == "completed"


def test_progress_isolated_by_project_branch(db_session: Session, project: Project, engine) -> None:
    operation_id = uuid.uuid4()
    project_branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"progress-{uuid.uuid4()}",
    )
    db_session.add(project_branch)
    db_session.flush()

    class _TransactionEngine:
        @contextmanager
        def begin(self):
            with db_session.begin_nested():
                yield db_session.connection()

    transaction_engine = _TransactionEngine()
    main = _reporter(transaction_engine, project, operation_id)
    branch = OperationProgressReporter(
        transaction_engine,  # type: ignore[arg-type]
        operation_kind=REVISION_ACTIVATION_KIND,
        operation_id=operation_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch.id,
    )

    main.stage("main-stage")
    branch.stage("branch-stage")

    rows = db_session.execute(
        text(
            "SELECT project_branch_id, stage FROM operation_progress "
            "WHERE operation_id = :op ORDER BY project_branch_id NULLS FIRST"
        ),
        {"op": operation_id},
    ).all()
    assert rows == [(None, "main-stage"), (project_branch.id, "branch-stage")]


def test_failure_completion_and_write_error_isolation(
    db_session: Session, project: Project, engine
) -> None:
    operation_id = uuid.uuid4()
    reporter = _reporter(engine, project, operation_id)
    reporter.stage("mark_active")
    reporter.complete(failed=True, detail="stale evidence")

    row = _progress_row(engine, operation_id)
    assert row.status == "failed"
    assert row.detail == "stale evidence"

    # A broken engine never raises into the operation.
    class _DeadEngine:
        def begin(self):
            raise RuntimeError("connection pool exhausted")

    dead = OperationProgressReporter(
        _DeadEngine(),  # type: ignore[arg-type]
        operation_kind=REVISION_ACTIVATION_KIND,
        operation_id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    dead.stage("anything")
    assert dead.write_errors == 1


def test_progress_reporting_timings_mirrors_dict_writes(
    db_session: Session, project: Project, engine
) -> None:
    operation_id = uuid.uuid4()
    reporter = _reporter(engine, project, operation_id)
    timings = ProgressReportingTimings(reporter)

    timings["evidence_freshness_preflight"] = 0.12
    timings["mark_active"] = 0.05

    assert timings == {
        "evidence_freshness_preflight": 0.12,
        "mark_active": 0.05,
    }
    row = _progress_row(engine, operation_id)
    assert row is not None  # first stage wrote through; later ones throttle
    assert row.stage == "evidence_freshness_preflight"


def test_real_activation_streams_stage_progress(
    db_session: Session, project: Project, engine
) -> None:
    from sqlmodel import col, select

    import backend.modules.ontology.identity_resolution as ir
    from backend.models.knowledge.identity_resolution import EntityGraphRevision
    from backend.modules.ontology.stress_fixture import (
        STRESS_AUTHOR,
        OntologyStressFixtureConfig,
        create_ontology_stress_fixture,
    )
    from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
        run_and_activate_resolution,
    )

    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-progress",
            author_groups=2,
            author_duplicates=2,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
        ),
    )
    run_and_activate_resolution(db_session, project, STRESS_AUTHOR)
    revision = db_session.exec(
        select(EntityGraphRevision)
        .where(col(EntityGraphRevision.project_id) == project.id)
        .order_by(col(EntityGraphRevision.created_at).desc())
    ).first()
    assert revision is not None
    reporter = _reporter(engine, project, revision.id)

    ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
        force=True,
        progress=reporter,
    )
    reporter.complete()

    row = _progress_row(engine, revision.id)
    assert row.status == "completed"
    assert row.stages_completed >= 5  # activation has many stage boundaries
    assert reporter.write_errors == 0
