"""Durable governance jobs lease alone, one application per rule runs at a time,
and progress writes never hold the job row while waiting for the project lock."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.dependents import enqueue_dependent_records
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.tests.integration.access.test_access_rules_engine import _actor, _direct_grant
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _rule(owner_engine, f: AccessFixture, monkeypatch) -> uuid.UUID:
    """An applied rule, with every earlier job in the queue finished."""
    with Session(owner_engine) as session:
        rule = create_rule(session, f.project, _actor(f), name="Reader", rule=_direct_grant(f, "a"))
        session.commit()
    with system(monkeypatch):
        drain(lambda: Session(owner_engine))
    return rule.id


def _records(session: Session, f: AccessFixture, count: int) -> set[uuid.UUID]:
    return set(
        session.scalars(
            text(
                "INSERT INTO access_work(tenant_id, project_id, kind, asset_kind, target_id) "
                "SELECT :t, :p, 'record', 'entity', gen_random_uuid()::text "
                "FROM generate_series(1, :n) RETURNING id"
            ),
            {"t": f.tenant, "p": f.project, "n": count},
        )
    )


def _reapply(session: Session, f: AccessFixture, rule: uuid.UUID) -> uuid.UUID:
    job = work.enqueue_rule_reapply(session, f.project, rule, None, "grant")
    session.commit()
    return job


def _claimed(session: Session) -> list[uuid.UUID]:
    ids = [item.id for item in work.claim(session, 200)]
    session.commit()
    return ids


def test_durable_jobs_lease_alone_and_refreshes_lease_together(
    owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    rule = _rule(owner_engine, f, monkeypatch)
    with Session(owner_engine) as session:
        apply = _reapply(session, f, rule)
        records = _records(session, f, 3)
        assert _reapply(session, f, rule) == apply, "a queued reapplication covers later approvals"

        assert _claimed(session) == [apply]
        assert set(_claimed(session)) == records
        assert _claimed(session) == []


def test_rule_application_waits_for_the_running_one(owner_engine, access_fixture, monkeypatch):
    f = access_fixture
    rule = _rule(owner_engine, f, monkeypatch)
    with Session(owner_engine) as session:
        running = _reapply(session, f, rule)
        assert _claimed(session) == [running]

        queued = _reapply(session, f, rule)
        assert queued != running
        status = session.scalar(
            text("SELECT status FROM access_work WHERE id=:id"), {"id": running}
        )
        assert status == "running", "a reapplication must not cancel the one in progress"
        assert _claimed(session) == []

        session.execute(
            text("UPDATE access_work SET status='succeeded', lease_until=NULL WHERE id=:id"),
            {"id": running},
        )
        session.commit()
        assert _claimed(session) == [queued]


def test_progress_step_does_not_hold_the_job_row(owner_engine, access_fixture, monkeypatch):
    f = access_fixture
    rule = _rule(owner_engine, f, monkeypatch)
    with Session(owner_engine) as session:
        job = _reapply(session, f, rule)
        (item,) = work.claim(session, 200)
        session.commit()
        progress = Progress(
            report=lambda processed: work.heartbeat(
                session, item, processed=processed, cursor=None
            ),
            commit=session.commit,
        )
        assert progress.step(7)
        # The next step starts by waiting for the project lock; another access
        # writer that holds that lock must still be able to update this job.
        with owner_engine.connect() as other:
            try:
                locked = other.scalar(
                    text("SELECT processed FROM access_work WHERE id=:id FOR UPDATE NOWAIT"),
                    {"id": job},
                )
            except DBAPIError as error:  # pragma: no cover - the regression this guards
                pytest.fail(f"progress kept the job row locked: {error.orig}")
            assert locked == 7
            other.rollback()


def test_reapply_releases_an_application_waiting_for_its_approval(
    owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    rule = _rule(owner_engine, f, monkeypatch)
    with Session(owner_engine) as session:
        waiting = _reapply(session, f, rule)
        (item,) = work.claim(session, 200)
        session.commit()
        work.defer(session, item, work.AWAITING_INPUT_APPROVAL)
        session.commit()
        assert _claimed(session) == [], "a deferred application waits out its retry delay"

        assert _reapply(session, f, rule) == waiting
        assert _claimed(session) == [waiting]
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_work WHERE rule_id=:r AND status='queued'"),
                {"r": rule},
            )
            == 0
        )


@pytest.mark.parametrize("deferred_is_trigger_check", [True, False])
def test_a_deferred_record_check_folds_into_the_newer_queued_check(
    owner_engine, access_fixture, monkeypatch, deferred_is_trigger_check
):
    """A trigger check expands; a dependent re-check is `reached` and does not."""
    f = access_fixture
    _rule(owner_engine, f, monkeypatch)
    target = uuid.uuid4()

    def trigger_check() -> None:
        session.execute(
            text("SELECT lodge_private.enqueue_record(:t, :p, 'entity', :id)"),
            {"t": f.tenant, "p": f.project, "id": str(target)},
        )
        session.commit()

    def dependent_check() -> None:
        enqueue_dependent_records(session, f.project, [("entity", target)])
        session.commit()

    def rows():
        return session.execute(
            text("SELECT status, payload FROM access_work WHERE target_id=:id"),
            {"id": str(target)},
        ).all()

    with Session(owner_engine) as session:
        (trigger_check if deferred_is_trigger_check else dependent_check)()
        (busy,) = work.claim(session, 200)
        session.commit()
        (dependent_check if deferred_is_trigger_check else trigger_check)()
        work.defer(session, busy, "Waiting for a data update; retrying shortly.")
        session.commit()

        ((status, payload),) = rows()
        assert status == "queued", "one check remains for the record"
        assert "expand" not in payload, "the trigger check's full expansion survives"
        assert payload.get("reached") is True, "the dependent check's mark survives"

        (queued,) = work.claim(session, 200)
        session.commit()
        work.defer(session, queued, "Waiting for a data update; retrying shortly.")
        session.commit()
        assert [status for status, _ in rows()] == ["running"], (
            "with nothing newer queued the check retries itself"
        )
