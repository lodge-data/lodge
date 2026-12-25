"""A started view-as session is prepared on its own lane, not behind the queue.

"Open the app as them" could wait far longer than its short step takes, because the
step ran only when a governance drain reached it. The lane runs exactly the
named step, leaves older work queued, and writes the same visibility a drain
would.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.admin_access import view_as as view_as_routes
from backend.models.access.view_as import AccessViewSession
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.governance_worker import run_view_as_job
from backend.modules.permissions.view_as import sessions
from backend.tests.integration.access.test_access_change_sets import _as_person, _run
from backend.tests.integration.access.test_access_view_as import _admin, _manager, _row, _staged
from backend.tests.integration.access.test_access_view_as import coached as coached  # noqa: F401
from backend.tests.integration.access.test_access_view_as import world as world  # noqa: F401
from backend.tests.integration.access.test_access_work_claim_order import _queue
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration


def _started(engine, f, subject) -> sessions.Started:
    """Start a session without running any governance work."""
    with _as_person(engine, f) as session:
        started = sessions.start(session, session.get(Project, f.project), _admin(f), subject)
        session.commit()
        session.refresh(started.row)
        session.expunge(started.row)
    return started


def _queued_records(owner_engine, f) -> int:
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT count(*) FROM access_work WHERE project_id=:p AND kind='record' "
                "AND status='queued'"
            ),
            {"p": f.project},
        ).scalar_one()


def test_the_lane_prepares_only_the_named_session_ahead_of_older_work(
    engine, owner_engine, coached
):
    f, ids, _ = coached
    with owner_engine.begin() as connection:
        for n in range(3):
            _queue(connection, f, "record", age_seconds=600 - n, target=str(uuid.uuid4()))
    started = _started(engine, f, _manager(ids))
    try:
        ran = run_view_as_job(lambda: Session(owner_engine), started.job_id)
        again = run_view_as_job(lambda: Session(owner_engine), started.job_id)

        assert ran is True
        assert again is False
        assert _row(owner_engine, started.row.id).status == "ready"
        assert _queued_records(owner_engine, f) == 3
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_work WHERE project_id=:p AND kind='record'"),
                {"p": f.project},
            )


def test_the_lane_writes_exactly_what_a_drain_writes(engine, owner_engine, coached):
    f, ids, _ = coached
    by_lane = _started(engine, f, _manager(ids))
    run_view_as_job(lambda: Session(owner_engine), by_lane.job_id)
    by_drain = _started(engine, f, _manager(ids))
    _run(owner_engine)

    lane_rows = _staged(owner_engine, str(by_lane.row.id))
    drain_rows = _staged(owner_engine, str(by_drain.row.id))
    assert lane_rows
    assert lane_rows == drain_rows


def test_the_lane_never_runs_other_work_it_is_named(engine, owner_engine, coached):
    f, _, _ = coached
    with owner_engine.begin() as connection:
        record = _queue(connection, f, "record", age_seconds=0, target=str(uuid.uuid4()))
    try:
        assert run_view_as_job(lambda: Session(owner_engine), record) is False
        assert _queued_records(owner_engine, f) == 1
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM access_work WHERE id=:id"), {"id": record})


def test_a_session_started_and_never_run_stays_preparing(engine, owner_engine, coached):
    """The control: without the lane or a drain, nothing prepares the session."""
    f, ids, _ = coached
    started = _started(engine, f, _manager(ids))

    with Session(owner_engine) as session:
        row = session.get(AccessViewSession, started.row.id)
        assert row is not None
        assert row.status == "preparing"


def test_a_preparing_session_says_whether_its_step_is_queued(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _started(engine, f, _manager(ids))

    def shown() -> dict:
        with _as_person(engine, f) as session:
            row = session.get(AccessViewSession, started.row.id)
            assert row is not None
            return view_as_routes._session_json(session, row)

    waiting = shown()
    run_view_as_job(lambda: Session(owner_engine), started.job_id)
    ready = shown()

    assert (waiting["status"], waiting["preparation"]) == ("preparing", "queued")
    assert (ready["status"], ready["preparation"]) == ("ready", None)
