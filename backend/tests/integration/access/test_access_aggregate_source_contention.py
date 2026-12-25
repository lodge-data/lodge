"""Actual approval and release stop safely when another transaction owns a source."""

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.aggregate_jobs import enqueue_approval, enqueue_release
from backend.modules.permissions.data_access.aggregate_privacy import DisclosureRefused
from backend.tests.integration.access.test_access_aggregate_worker import benchmark as benchmark
from backend.tests.integration.access.test_access_aggregate_worker import run_job, system_scope
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_aggregates as worker

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("kind", ["approve", "release"])
def test_actual_worker_refuses_locked_source_and_can_retry(
    owner_engine, benchmark, monkeypatch, kind
):
    f, actor, rule, sources = benchmark
    if kind == "release":
        run_job(owner_engine, benchmark, "approve")
    enqueue = enqueue_approval if kind == "approve" else enqueue_release
    with Session(owner_engine) as session:
        job = enqueue(session, f.project, rule, 1, actor)
        job_id = job.id
        session.commit()
    original_timeouts = worker.apply_run_timeouts
    original_validation = worker.validate_source_revisions
    refusals = []

    def bounded_timeouts(session, run_kind):
        original_timeouts(session, run_kind)
        # Bound an invalid blocking-lock mutant without releasing the writer's
        # row. The correct path reports lock contention instead of timing out.
        session.execute(text("SET LOCAL statement_timeout='1500ms'"))

    def validate(*args, **kwargs):
        try:
            return original_validation(*args, **kwargs)
        except DisclosureRefused as error:
            refusals.append(str(error))
            raise

    monkeypatch.setattr(worker, "apply_run_timeouts", bounded_timeouts)
    monkeypatch.setattr(worker, "validate_source_revisions", validate)
    with owner_engine.connect() as writer:
        writer.execute(text("SELECT id FROM entities WHERE id=:id FOR UPDATE"), {"id": sources[0]})
        with system_scope():
            worker.execute_aggregate_job(job_id)
        assert refusals == ["A benchmark source is busy; retry after its update"]
        with owner_engine.connect() as observer:
            assert (
                observer.scalar(
                    text("SELECT status FROM access_aggregate_jobs WHERE id=:id"), {"id": job_id}
                )
                == "failed"
            )
            assert (
                observer.scalar(
                    text("SELECT count(*) FROM access_aggregate_releases WHERE rule_id=:id"),
                    {"id": rule},
                )
                == 0
            )
            if kind == "approve":
                assert (
                    observer.scalar(
                        text(
                            "SELECT approved_at FROM access_aggregate_rule_versions "
                            "WHERE rule_id=:id"
                        ),
                        {"id": rule},
                    )
                    is None
                )
        writer.rollback()
    run_job(owner_engine, benchmark, kind)
