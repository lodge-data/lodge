"""A busy record retains its hold without blocking unrelated classifications."""

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _athlete,
    _authorized_input,
    _classification,
    _direct_grant,
    _review_rule_inputs,
    _visible,
)
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("locked_count", [1, 3])
def test_locked_record_does_not_hold_back_other_records(
    engine, owner_engine, access_fixture, locked_count
):
    f = access_fixture
    with Session(owner_engine) as session:
        rule = create_rule(
            session, f.project, _actor(f), name="Athlete scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, rule.id)
        create_rule(session, f.project, _actor(f), name="Reader", rule=_direct_grant(f, "a1"))
        session.commit()
    drain(lambda: Session(owner_engine))

    identifiers = []
    names = ("First record", "Second record", "Third record")
    with Session(owner_engine) as session:
        for name in names:
            record = _athlete(f, "A1")
            record.canonical_name = name
            identifiers.append(record.id)
            with _authorized_input(session, f, "entity", record.id):
                session.add(record)
                session.flush()
        session.commit()
    assert _visible(engine, f) == set()

    with Session(owner_engine) as writer:
        writer.execute(
            text("SELECT id FROM entities WHERE id=ANY(:ids) FOR UPDATE"),
            {"ids": identifiers[:locked_count]},
        ).all()
        assert drain(lambda: Session(owner_engine), max_batches=1) >= len(names)
        assert _visible(engine, f) == set(names[locked_count:])
        with Session(owner_engine) as session:
            pending = session.execute(
                text(
                    "SELECT target_id,status,retry_attempt_base FROM access_work "
                    "WHERE project_id=:p AND kind='record'"
                ),
                {"p": f.project},
            ).all()
            assert {row.target_id for row in pending} == {
                str(identifier) for identifier in identifiers[:locked_count]
            }
            assert all(row.status == "running" and row.retry_attempt_base == 1 for row in pending)
        writer.rollback()

    # Advance the durable retry deadline after the writer has released its lock.
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_work SET lease_until=now()-interval '1 second' WHERE project_id=:p"
            ),
            {"p": f.project},
        )
        session.commit()
    drain(lambda: Session(owner_engine))
    assert _visible(engine, f) == set(names)
