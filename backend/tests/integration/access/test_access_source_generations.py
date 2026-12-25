"""Owner-only queue mechanics preserve every independently owned hold."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.fixture
def generation_session(owner_engine, access_fixture):
    with Session(owner_engine) as session:
        yield session
        session.rollback()


def _stage(session, f, root=None):
    return session.scalar(
        text(
            "SELECT lodge_private.stage_access_generation('subject',:root,:tenant,:project,"
            "'{}','{}',:actor,true)"
        ),
        {
            "root": root or uuid.uuid4(),
            "tenant": f.tenant,
            "project": f.project,
            "actor": f.principal.principal_id,
        },
    )


def _hold(session, f, generation, target, operations=None):
    return session.scalar(
        text("SELECT lodge_private.hold_access_generation_targets(:id,CAST(:targets AS jsonb))"),
        {
            "id": generation,
            "targets": json.dumps(
                [
                    {
                        "project_id": str(f.project),
                        "target_kind": "entity",
                        "target_id": str(target),
                        "operations": operations if operations is not None else ["read", "agent"],
                    }
                ]
            ),
        },
    )


def _prepare(session, generation, total):
    session.execute(
        text("SELECT lodge_private.seal_access_generation_preparation(:id,:total)"),
        {"id": generation, "total": total},
    )


def _running(session, generation, attempt=1):
    return session.scalar(
        text(
            "UPDATE access_work SET status='running',attempts=:attempt,"
            "lease_until=clock_timestamp()+interval '5 minutes' WHERE id="
            "(SELECT work_id FROM lodge_private.access_source_generations WHERE id=:id) "
            "RETURNING id"
        ),
        {"id": generation, "attempt": attempt},
    )


def _register(session, generation, job, attempt=1):
    session.execute(
        text("SELECT lodge_private.register_access_generation_writer(:id,:job,:attempt)"),
        {"id": generation, "job": job, "attempt": attempt},
    )


def _finish(session, generation, job, attempt=1):
    session.execute(
        text("SELECT lodge_private.complete_access_generation(:id,:job,:attempt)"),
        {"id": generation, "job": job, "attempt": attempt},
    )


def _holds(session, target):
    return set(
        session.scalars(
            text("SELECT rule_id FROM lodge_private.access_record_holds WHERE target_id=:id"),
            {"id": target},
        )
    )


def test_preparation_is_required_before_transaction_can_commit(generation_session, access_fixture):
    session, f = generation_session, access_fixture
    generation = _stage(session, f)
    with pytest.raises(DBAPIError, match="must be prepared before commit"):
        with session.begin_nested():
            session.execute(
                text("SET CONSTRAINTS lodge_private.access_generation_prepared IMMEDIATE")
            )
    target = uuid.uuid4()
    assert _hold(session, f, generation, target) == 1
    _prepare(session, generation, 1)
    session.execute(text("SET CONSTRAINTS lodge_private.access_generation_prepared IMMEDIATE"))
    assert _holds(session, target) == {generation}
    with pytest.raises(DBAPIError, match="immutable"):
        with session.begin_nested():
            _hold(session, f, generation, target)


@pytest.mark.parametrize("operations", [[], [None], ["read", "unknown"]])
def test_invalid_targets_cannot_disappear_during_aggregation(
    generation_session, access_fixture, operations
):
    session, f = generation_session, access_fixture
    generation = _stage(session, f)
    target = uuid.uuid4()
    with pytest.raises(DBAPIError, match="exact protected operations"):
        with session.begin_nested():
            _hold(session, f, generation, target, operations)
    assert not _holds(session, target)


def test_superseded_and_independent_holds_survive_stale_publication(
    generation_session, access_fixture
):
    session, f = generation_session, access_fixture
    root, first_target, second_target = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    first = _stage(session, f, root)
    _prepare(session, first, _hold(session, f, first, first_target))
    first_job = _running(session, first)
    _register(session, first, first_job)
    independent = _stage(session, f)
    _prepare(session, independent, _hold(session, f, independent, first_target, ["export"]))
    latest = _stage(session, f, root)
    assert _hold(session, f, latest, second_target) == 2
    _prepare(session, latest, 2)
    assert _holds(session, first_target) == {first, independent, latest}
    with pytest.raises(DBAPIError, match="publication changed"):
        with session.begin_nested():
            _finish(session, first, first_job)
    assert _holds(session, first_target) == {first, independent, latest}
    job = _running(session, latest)
    _register(session, latest, job)
    _finish(session, latest, job)
    assert _holds(session, first_target) == {independent}
    assert not _holds(session, second_target)


@pytest.mark.parametrize("change", ["cancel", "lease", "attempt", "payload", "work"])
def test_publication_rechecks_exact_current_work(generation_session, access_fixture, change):
    session, f = generation_session, access_fixture
    target = uuid.uuid4()
    generation = _stage(session, f)
    _prepare(session, generation, _hold(session, f, generation, target))
    job = _running(session, generation)
    _register(session, generation, job)
    updates = {
        "cancel": "status='cancelling'",
        "lease": "lease_until=statement_timestamp()-interval '1 second'",
        "attempt": "attempts=2",
        "payload": "payload=jsonb_set(payload,'{adapter}','\"marking\"')",
    }
    if change == "work":
        other = _stage(session, f)
        _prepare(session, other, 0)
        job = _running(session, other)
    else:
        session.execute(text(f"UPDATE access_work SET {updates[change]} WHERE id=:id"), {"id": job})
    with pytest.raises(DBAPIError, match="publication changed|cancelled or lost its lease"):
        with session.begin_nested():
            _finish(session, generation, job)
    assert _holds(session, target) == {generation}


def test_generation_helpers_have_no_request_role_authority(generation_session):
    session = generation_session
    assert not session.scalar(
        text(
            "SELECT bool_or(has_function_privilege('lodge_app',p.oid,'EXECUTE')) "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='lodge_private' AND p.proname IN "
            "('stage_access_generation','hold_access_generation_targets',"
            "'seal_access_generation_preparation','register_access_generation_writer',"
            "'complete_access_generation','require_prepared_access_generation')"
        )
    )
    with pytest.raises(DBAPIError, match="permission denied"):
        with session.begin_nested():
            session.execute(text("SET LOCAL ROLE lodge_app"))
            session.execute(
                text("SELECT lodge_private.access_generation_writer(gen_random_uuid())")
            )


_STAGE = (
    "SELECT lodge_private.stage_access_generation("
    "'subject',:root,:tenant,:project,'{}','{}',NULL,true)"
)


def test_unprepared_source_change_cannot_commit_but_prepared_one_can(owner_engine, access_fixture):
    scope = {"tenant": access_fixture.tenant, "project": access_fixture.project}
    root = uuid.uuid4()
    target = uuid.uuid4()
    project = access_fixture.project
    with owner_engine.connect() as connection:
        connection.execute(text(_STAGE), {"root": root, **scope})
        with pytest.raises(DBAPIError, match="must be prepared before commit"):
            connection.commit()
    with owner_engine.connect() as connection:
        assert not connection.scalar(
            text(
                "SELECT count(*) FROM lodge_private.access_source_heads WHERE root_source_id=:root"
            ),
            {"root": root},
        )
    with owner_engine.connect() as connection:
        generation = connection.scalar(text(_STAGE), {"root": root, **scope})
        connection.execute(
            text("SELECT lodge_private.hold_access_generation_targets(:id,CAST(:t AS jsonb))"),
            {
                "id": generation,
                "t": json.dumps(
                    [
                        {
                            "project_id": str(project),
                            "target_kind": "entity",
                            "target_id": str(target),
                            "operations": ["read"],
                        }
                    ]
                ),
            },
        )
        connection.execute(
            text("SELECT lodge_private.seal_access_generation_preparation(:id,1)"),
            {"id": generation},
        )
        connection.commit()
    with owner_engine.connect() as connection:
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.access_record_holds "
                    "WHERE target_id=:target AND rule_id=:id"
                ),
                {"target": target, "id": generation},
            )
            == 1
        )


def test_concurrent_generations_serialize_without_losing_updates(owner_engine, access_fixture):
    scope = {"tenant": access_fixture.tenant, "project": access_fixture.project}
    root = uuid.uuid4()
    seal = "SELECT lodge_private.seal_access_generation_preparation(:id,0)"
    first_connection = owner_engine.connect()
    second_connection = owner_engine.connect()
    try:
        first = first_connection.scalar(text(_STAGE), {"root": root, **scope})
        second_connection.execute(text("SET lock_timeout='300ms'"))
        with pytest.raises(DBAPIError, match="lock timeout|could not obtain lock"):
            second_connection.execute(text(_STAGE), {"root": root, **scope})
        second_connection.rollback()
        first_connection.execute(text(seal), {"id": first})
        first_connection.commit()
        second = second_connection.scalar(text(_STAGE), {"root": root, **scope})
        second_connection.execute(text(seal), {"id": second})
        second_connection.commit()
        with owner_engine.connect() as connection:
            head = connection.execute(
                text(
                    "SELECT source_epoch,current_generation FROM lodge_private.access_source_heads "
                    "WHERE root_source_id=:root"
                ),
                {"root": root},
            ).one()
            statuses = dict(
                connection.execute(
                    text(
                        "SELECT g.id,w.status FROM lodge_private.access_source_generations g "
                        "JOIN access_work w ON w.id=g.work_id WHERE g.root_source_id=:root"
                    ),
                    {"root": root},
                ).all()
            )
        assert head == (2, second)
        assert statuses == {first: "cancelled", second: "queued"}
    finally:
        first_connection.close()
        second_connection.close()
