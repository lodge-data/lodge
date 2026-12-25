"""A job a person is waiting on is leased before older background refreshes."""

from __future__ import annotations

import itertools
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.work import claim, claim_held
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.workers.access_hold_loop import HELD_CHECK_QUEUED

pytestmark = pytest.mark.integration


def _queue(connection, f, kind, *, requested_by=None, age_seconds, target=None, payload="{}"):
    work_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO access_work(id, tenant_id, project_id, kind, asset_kind, target_id, "
            "payload, requested_by, created_at) VALUES (:id, :tenant, :project, :kind, "
            ":asset_kind, :target, CAST(:payload AS jsonb), :actor, "
            "now() - make_interval(secs => :age))"
        ),
        {
            "id": work_id,
            "tenant": f.tenant,
            "project": f.project,
            "kind": kind,
            "asset_kind": "entity" if kind == "record" else None,
            "target": target,
            "payload": payload,
            "actor": requested_by,
            "age": age_seconds,
        },
    )
    return work_id


def _claimed(owner_engine):
    with Session(owner_engine) as session:
        items = claim(session, 200)
        session.commit()
    return [(item.id, item.kind) for item in items]


def test_a_job_someone_is_waiting_on_is_leased_before_older_refreshes(owner_engine, access_fixture):
    f = access_fixture
    with owner_engine.begin() as connection:
        records = [
            _queue(connection, f, "record", age_seconds=600 - n, target=str(uuid.uuid4()))
            for n in range(3)
        ]
        scheduled = _queue(
            connection, f, "check_access", age_seconds=300, payload='{"persona_checks": "due"}'
        )
        asked = _queue(
            connection,
            f,
            "check_access",
            requested_by=uuid.uuid4(),
            age_seconds=1,
            payload='{"view_as_session_id": "%s", "step": "prepare"}' % uuid.uuid4(),
        )
    try:
        # The view-as step leases alone, ahead of three older record refreshes.
        assert _claimed(owner_engine) == [(asked, "check_access")]
        # Then the oldest work again: the records, batched, before the
        # scheduled check nobody is watching.
        assert sorted(_claimed(owner_engine)) == sorted((r, "record") for r in records)
        assert _claimed(owner_engine) == [(scheduled, "check_access")]
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_work WHERE project_id = :p"), {"p": f.project}
            )


def _hold(connection, f, record: uuid.UUID) -> None:
    connection.execute(
        text(
            "INSERT INTO lodge_private.access_record_holds(project_id, target_kind, target_id, "
            "source_kind, operations, instance_id) VALUES (:p, 'entity', :id, 'maintenance', "
            "ARRAY['read'], :id)"
        ),
        {"p": f.project, "id": record},
    )


def _claimed_records(owner_engine, limit: int) -> list[str]:
    with Session(owner_engine) as session:
        items = claim(session, limit)
        session.commit()
    return [item.target_id for item in items]


def test_a_held_record_is_classified_before_older_re_checks(owner_engine, access_fixture):
    """Only a held record is hidden while access is recomputed (0888), so it goes first.

    A roster sync's table once waited behind a long queue of
    re-checks of records that stayed readable, and every transform that
    read it failed.
    """
    f = access_fixture
    held = uuid.uuid4()
    with owner_engine.begin() as connection:
        older = [
            _queue(connection, f, "record", age_seconds=600 - n, target=str(uuid.uuid4()))
            for n in range(3)
        ]
        _queue(connection, f, "record", age_seconds=1, target=str(held))
        _hold(connection, f, held)
    try:
        assert _claimed_records(owner_engine, 1) == [str(held)]
        assert len(_claimed_records(owner_engine, 200)) == len(older)
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_work WHERE project_id = :p"), {"p": f.project}
            )
            connection.execute(
                text("DELETE FROM lodge_private.access_record_holds WHERE project_id = :p"),
                {"p": f.project},
            )


def test_grant_and_reached_refreshes_go_before_older_plain_re_checks(owner_engine, access_fixture):
    """A plain re-check follows an update no rule reads; it cannot change access."""
    f = access_fixture
    reached = uuid.uuid4()
    with owner_engine.begin() as connection:
        for n in range(3):
            _queue(connection, f, "record", age_seconds=600 - n, target=str(uuid.uuid4()))
        _queue(
            connection,
            f,
            "record",
            age_seconds=2,
            target=str(reached),
            payload='{"expand": false, "reached": true}',
        )
        principal = _queue(connection, f, "principal", age_seconds=1)
    try:
        with Session(owner_engine) as session:
            items = claim(session, 2)
            session.commit()
        assert {(item.kind, item.target_id or str(item.id)) for item in items} == {
            ("principal", str(principal)),
            ("record", str(reached)),
        }
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_work WHERE project_id = :p"), {"p": f.project}
            )


# The match the held-record lookup replaced. Kept here only to
# prove the rewrite leases exactly the checks it did.
_OR_MATCH = text(
    "SELECT DISTINCT w.id FROM lodge_private.access_record_holds h JOIN access_work w "
    "ON w.project_id = h.project_id AND w.kind = 'record' AND w.status = 'queued' "
    "AND w.asset_kind = h.target_kind "
    "AND w.target_id IN (CAST(h.instance_id AS text), CAST(h.target_id AS text)) "
    "WHERE w.project_id = :p"
)


def _bulk_queue(connection, f, rows: list[tuple[uuid.UUID, str, str, str, float]]) -> None:
    """Insert (id, asset_kind, target_id, status, age_seconds) record checks in one statement."""
    ids, kinds, targets, statuses, ages = (list(column) for column in zip(*rows))
    connection.execute(
        text(
            "INSERT INTO access_work(id, tenant_id, project_id, kind, asset_kind, target_id, "
            "status, payload, created_at) SELECT r.id, :tenant, :project, 'record', r.kind, "
            "r.target, r.status, '{}'::jsonb, now() - make_interval(secs => r.age) "
            "FROM unnest(CAST(:ids AS uuid[]), CAST(:kinds AS text[]), "
            "CAST(:targets AS text[]), CAST(:statuses AS text[]), CAST(:ages AS float8[])) "
            "AS r(id, kind, target, status, age)"
        ),
        {
            "tenant": f.tenant,
            "project": f.project,
            "ids": ids,
            "kinds": kinds,
            "targets": targets,
            "statuses": statuses,
            "ages": ages,
        },
    )


def _bulk_hold(connection, f, holds: list[tuple[uuid.UUID, uuid.UUID]]) -> None:
    """Hold each (target_id, instance_id) entity in one statement."""
    targets, instances = (list(column) for column in zip(*holds))
    connection.execute(
        text(
            "INSERT INTO lodge_private.access_record_holds(project_id, target_kind, target_id, "
            "source_kind, operations, instance_id) SELECT :p, 'entity', r.target, 'maintenance', "
            "ARRAY['read'], r.instance FROM unnest(CAST(:targets AS uuid[]), "
            "CAST(:instances AS uuid[])) AS r(target, instance)"
        ),
        {"p": f.project, "targets": targets, "instances": instances},
    )


def _held_ids(session: Session, limit: int) -> list[uuid.UUID]:
    return [item.id for item in claim_held(session, limit)]


def test_held_checks_are_found_by_instance_or_target_at_backlog_scale(owner_engine, access_fixture):
    """Thousands of holds over a deep queue lease exactly the held checks, oldest first.

    On Nov 21 2026 one project held 15.8k records with 44.7k checks queued. The
    lookup walked the queue and re-filtered every hold per row (52 s), so the
    held-record drain hit its time limit on every run and the holds never cleared.
    """
    f = access_fixture
    queued: list[tuple[uuid.UUID, str, str, str, float]] = []
    holds: list[tuple[uuid.UUID, uuid.UUID]] = []
    expected: list[uuid.UUID] = []  # held checks, oldest first
    ages = itertools.count(100_000, -1)

    def check(kind: str, target: str, status: str = "queued") -> uuid.UUID:
        work_id = uuid.uuid4()
        queued.append((work_id, kind, target, status, float(next(ages))))
        return work_id

    for n in range(3_000):
        record, instance = uuid.uuid4(), uuid.uuid4()
        shape = n % 5
        if shape == 1:  # checked by its classification instance
            holds.append((record, instance))
            expected.append(check("entity", str(instance)))
        elif shape == 3:  # held, but its check is already running elsewhere
            holds.append((record, record))
            check("entity", str(record), "running")
        elif shape == 4:  # nothing queued; a same-id check of another kind does not match
            holds.append((record, record))
            check("relationship", str(record))
        else:  # checked by record id; shape 2 is held by two instances, leased once
            holds.append((record, record if shape == 0 else instance))
            if shape == 2:
                holds.append((record, uuid.uuid4()))
            expected.append(check("entity", str(record)))
        # Unheld re-checks interleave, older and newer than the held ones.
        for _ in range(4):
            check("entity", str(uuid.uuid4()))
    with owner_engine.begin() as connection:
        _bulk_queue(connection, f, queued)
        _bulk_hold(connection, f, holds)
        connection.execute(text("ANALYZE access_work"))
        connection.execute(text("ANALYZE lodge_private.access_record_holds"))
    try:
        with owner_engine.connect() as connection:
            assert set(connection.execute(_OR_MATCH, {"p": f.project}).scalars()) == set(expected)
            assert connection.execute(HELD_CHECK_QUEUED).scalar_one() is True

        # Two drains running at once lease disjoint pages, each oldest first.
        with Session(owner_engine) as first, Session(owner_engine) as second:
            assert _held_ids(first, 25) == expected[:25]
            assert _held_ids(second, 25) == expected[25:50]
            first.rollback()
            second.rollback()

        with Session(owner_engine) as session:
            assert _held_ids(session, len(expected) + 100) == expected
            session.commit()
        with owner_engine.connect() as connection:
            # Every held check is leased; only checks the lookup must not match remain.
            assert connection.execute(HELD_CHECK_QUEUED).scalar_one() is False
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_work WHERE project_id = :p"), {"p": f.project}
            )
            connection.execute(
                text("DELETE FROM lodge_private.access_record_holds WHERE project_id = :p"),
                {"p": f.project},
            )
