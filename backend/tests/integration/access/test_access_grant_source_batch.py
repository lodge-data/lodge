"""Replacing several of one principal's grant sources writes them in one statement each."""

import uuid

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.modules.permissions.data_access.store import (
    replace_principal_grant_sources,
    replace_principal_grants,
)
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _grants(session, f):
    return set(
        session.execute(
            text(
                "SELECT source_kind, source_id, key_id, dimension_id FROM access_principal_grants "
                "WHERE project_id=:p AND principal_kind=:k AND principal_id=:i"
            ),
            {"p": f.project, "k": f.principal.kind, "i": f.principal.principal_id},
        ).all()
    )


def _visible(session, f):
    return set(
        session.scalars(
            text(
                "SELECT tuple_id FROM principal_visible_tuples "
                "WHERE project_id=:p AND principal_kind=:k AND principal_id=:i"
            ),
            {"p": f.project, "k": f.principal.kind, "i": f.principal.principal_id},
        )
    )


def test_batched_sources_equal_one_at_a_time_replacement(owner_engine, access_fixture):
    f = access_fixture
    kept, dropped, added = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with Session(owner_engine) as session:
        for source, keys in ((kept, [f.first]), (dropped, [f.second])):
            replace_principal_grants(
                session,
                f.project,
                f.principal,
                source_kind="direct",
                source_id=source,
                key_ids=keys,
            )
        session.commit()
        changes = {
            ("direct", kept): ([f.second], [f.dimension]),
            ("direct", dropped): ([], []),
            ("direct", added): ([f.first, f.second], []),
        }

        with session.begin_nested():
            for (kind, source), (keys, dimensions) in changes.items():
                replace_principal_grants(
                    session,
                    f.project,
                    f.principal,
                    source_kind=kind,
                    source_id=source,
                    key_ids=keys,
                    dimension_ids=dimensions,
                )
            one_at_a_time = _grants(session, f)
            visible_one_at_a_time = _visible(session, f)
            session.rollback()

        statements = []

        def record(conn, cursor, statement, parameters, context, executemany):
            if "access_principal_grants" in statement and "pg_advisory" not in statement:
                statements.append(statement.split()[0])

        event.listen(Engine, "before_cursor_execute", record)
        try:
            replace_principal_grant_sources(session, f.project, f.principal, changes)
        finally:
            event.remove(Engine, "before_cursor_execute", record)

        assert statements == ["DELETE", "INSERT"]
        assert _grants(session, f) == one_at_a_time
        assert ("direct", dropped, f.second, None) not in one_at_a_time
        assert _visible(session, f) == visible_one_at_a_time
        session.rollback()


def test_removing_every_source_issues_no_insert(owner_engine, access_fixture):
    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        replace_principal_grant_sources(
            session, f.project, f.principal, {("direct", source): ([], [])}
        )

        assert _grants(session, f) == set()
        replace_principal_grant_sources(session, f.project, f.principal, {})
        session.rollback()
