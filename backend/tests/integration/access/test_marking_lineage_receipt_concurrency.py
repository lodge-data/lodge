"""Expired actor receipts cannot serialize unrelated signed runtime admissions."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.permissions.data_access.marking_lineage import authorize_marking_lineage_inputs
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as


def test_locked_expired_actor_receipt_does_not_block_two_actual_runtime_admissions(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with _as(engine, f) as first, _as(engine, f) as second:
        receipts = [
            session.execute(text("SELECT pg_backend_pid(),pg_current_xact_id()::text")).one()
            for session in (first, second)
        ]
        assert receipts[0][0] != receipts[1][0]
        with Session(owner_engine) as session:
            old_xid = session.scalar(text("SELECT pg_current_xact_id()::text"))
            for pid in (0, receipts[0][0]):
                session.execute(
                    text(
                        "INSERT INTO lodge_private.marking_lineage_actors "
                        "(backend_pid,transaction_id,actor_id,tenant_id,created_at) "
                        "VALUES(:pid,CAST(:xid AS xid8),:actor,:tenant,now()-interval '2 days')"
                    ),
                    {
                        "pid": pid,
                        "xid": old_xid,
                        "actor": f.principal.principal_id,
                        "tenant": f.tenant,
                    },
                )
            session.commit()
        with Session(owner_engine) as blocker:
            blocker.execute(
                text(
                    "SELECT 1 FROM lodge_private.marking_lineage_actors "
                    "WHERE transaction_id=CAST(:xid AS xid8) FOR UPDATE"
                ),
                {"xid": old_xid},
            )
            try:
                for session in (first, second):
                    session.execute(text("SET LOCAL lock_timeout='250ms'"))
                    try:
                        authorize_marking_lineage_inputs(session)
                    except DBAPIError as exc:
                        pytest.fail(
                            "Actual signed actor admission blocked on an expired receipt: "
                            f"{getattr(exc.orig, 'pgcode', None)}"
                        )
                first.commit()
                second.commit()
                with Session(owner_engine) as session:
                    for pid, xid in receipts:
                        assert (
                            session.scalar(
                                text(
                                    "SELECT actor_id::text FROM "
                                    "lodge_private.marking_lineage_actors "
                                    "WHERE backend_pid=:pid AND transaction_id=CAST(:xid AS xid8)"
                                ),
                                {"pid": pid, "xid": xid},
                            )
                            == f.principal.principal_id
                        )
                    assert (
                        session.scalar(
                            text(
                                "SELECT count(*) FROM lodge_private.marking_lineage_actors "
                                "WHERE transaction_id=CAST(:xid AS xid8)"
                            ),
                            {"xid": old_xid},
                        )
                        == 2
                    )
            finally:
                blocker.rollback()
    with _as(engine, f) as session:
        authorize_marking_lineage_inputs(session)
        session.commit()
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.marking_lineage_actors "
                    "WHERE transaction_id=CAST(:xid AS xid8)"
                ),
                {"xid": old_xid},
            )
            == 0
        )
