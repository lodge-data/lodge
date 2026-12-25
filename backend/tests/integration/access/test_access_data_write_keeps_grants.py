"""A data write that a grant rule reads keeps every person's grants until the refresh.

The write trigger used to delete the rule's grants for every person in the project
and queue a refresh to rebuild them, so each person lost every record those keys
opened until the refresh finished. Each relationship write a "coaches see the
athletes they manage" rule reads did that. Since migration 0888 the write only
queues the refresh, which replaces each person's grants with exactly what the
rules give now.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.tests.integration.access.test_access_input_change_grants import (
    _drain,
    _granted_project,
    _grants,
    _queued_principal_refresh,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration


def _linked_record(session: Session, f: AccessFixture) -> uuid.UUID:
    return session.execute(
        text(
            "SELECT entity_id FROM access_principal_links WHERE project_id=:p "
            "AND principal_kind='user' AND principal_id=:u"
        ),
        {"p": f.project, "u": f.principal.principal_id},
    ).scalar_one()


def _archive_linked_record(owner_engine, f: AccessFixture) -> None:
    with Session(owner_engine) as session:
        record = _linked_record(session, f)
        with grant_input_writer(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            kind="entity",
            target_ids=[record],
        ):
            session.execute(
                text("UPDATE entities SET archived_at = now() WHERE id = :id"), {"id": record}
            )
        session.commit()


def test_archiving_a_linked_record_keeps_the_grant_until_the_refresh_withdraws_it(
    owner_engine, access_fixture
):
    f = access_fixture
    direct, linked = _granted_project(owner_engine, f)
    with Session(owner_engine) as session:
        record = _linked_record(session, f)
        with grant_input_writer(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            kind="entity",
            target_ids=[record],
        ):
            session.execute(
                text("UPDATE entities SET archived_at = now() WHERE id = :id"), {"id": record}
            )
        session.commit()
        assert _grants(session, f) == {(direct, f.first), (linked, f.second)}, (
            "the write leaves every committed grant in force"
        )
        assert _queued_principal_refresh(session, f)

    _drain(owner_engine)

    with Session(owner_engine) as session:
        assert _grants(session, f) == {(direct, f.first)}, "the refresh withdraws the stale grant"


def test_a_refresh_that_gives_up_withdraws_the_grants_it_would_have_rechecked(
    owner_engine, access_fixture
):
    f = access_fixture
    _granted_project(owner_engine, f)
    _archive_linked_record(owner_engine, f)
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_work SET attempts = :last WHERE project_id = :p "
                "AND kind = 'principal' AND status = 'queued'"
            ),
            {"p": f.project, "last": work.MAX_ATTEMPTS - 1},
        )
        session.commit()
        refreshes = [item for item in work.claim(session, 200) if item.kind == "principal"]
        assert refreshes
        for item in refreshes:
            work.fail(session, item, "refresh crashed")
        session.commit()

        assert _grants(session, f) == set(), (
            "a refresh that will not run again leaves no stale rule grant in force"
        )
